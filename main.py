"""Xoul — Main Application"""
import asyncio
import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import jinja2
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from engine.debate import DebateEngine, DebateSession, Phase, get_stats, SESSION_TTL_HOURS
from data.topics import STARTING_TOPICS

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
SESSIONS_DIR = DATA_DIR / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

# Per-session locks to prevent race conditions on file I/O
_session_locks: dict[str, asyncio.Lock] = {}
_locks_guard: asyncio.Lock = asyncio.Lock()


async def _acquire_lock(session_id: str) -> tuple[asyncio.Lock, bool]:
    """Get or create an asyncio.Lock for a specific session and acquire it.

    Returns the lock and a flag indicating if it was a new lock.
    Caller is responsible for releasing.
    """
    async with _locks_guard:
        if session_id not in _session_locks:
            _session_locks[session_id] = asyncio.Lock()
        lock = _session_locks[session_id]
    await lock.acquire()
    return lock, True


async def _release_lock(lock: asyncio.Lock) -> None:
    """Release a session lock."""
    try:
        lock.release()
    except RuntimeError:
        # Lock was already released
        pass


# Engine singleton
_engine: Optional["DebateEngine"] = None


def get_engine() -> "DebateEngine":
    """Return the DebateEngine singleton initialized by lifespan."""
    if _engine is None:
        raise RuntimeError("Engine not initialized. Is the server running?")
    return _engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage the engine lifecycle."""
    global _engine
    _engine = DebateEngine()
    yield
    if _engine:
        await _engine.close()
        _engine = None


# Jinja2 setup
jinja_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(BASE_DIR / "templates")),
    autoescape=True,
)
jinja_env.cache = {}  # plain dict avoids the LRU cache hash bug on Python 3.11


async def render(template_name: str, context: dict) -> HTMLResponse:
    """Render a template with the given context."""
    template = jinja_env.get_template(template_name)
    html = template.render(**context)
    return HTMLResponse(html)


def load_topics() -> list:
    """Return topics — imports from data.topics module."""
    from data.topics import STARTING_TOPICS

    return STARTING_TOPICS


def save_session(session: "DebateSession") -> None:
    """Persist a session to disk."""
    path = SESSIONS_DIR / f"{session.id}.json"
    with open(path, "w") as f:
        json.dump(session.to_dict(), f, indent=2)


def get_session(session_id: str) -> Optional["DebateSession"]:
    """Load a session from disk."""
    path = SESSIONS_DIR / f"{session_id}.json"
    if not path.exists():
        return None
    with open(path) as f:
        return DebateSession.from_dict(json.load(f))


def create_session(
    topic: str, belief: str, side: str, difficulty: str = "steel"
) -> "DebateSession":
    """Create a new debate session with a unique ID."""
    session = DebateSession(
        id=str(uuid.uuid4())[:12],
        topic=topic,
        user_belief=belief,
        user_side=side,
        difficulty=difficulty,
    )
    save_session(session)
    return session


app = FastAPI(title="Xoul", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


# ── Security headers middleware ──


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add standard security headers to every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers[
        "Content-Security-Policy"
    ] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'"
    return response


# ── Pages ──


@app.get("/")
async def home(request: Request):
    """Render the home page with available topics."""
    topics = load_topics()
    return await render("home.html", {"request": request, "topics": topics})


@app.get("/debate/{session_id}")
async def debate_page(request: Request, session_id: str):
    """Render a debate page for a specific session."""
    session = get_session(session_id)
    if session is None:
        return JSONResponse({"error": "Session not found"}, status_code=404)
    return await render("debate.html", {"request": request, "session": session})


@app.get("/replay/{session_id}")
async def replay_page(request: Request, session_id: str):
    """Render a read-only replay view of a completed or in-progress debate."""
    session = get_session(session_id)
    if session is None:
        return JSONResponse({"error": "Session not found"}, status_code=404)
    return await render("replay.html", {"request": request, "session": session})


@app.get("/review")
async def review_page(request: Request):
    """Render the review page with recent sessions."""
    sessions = []
    for p in sorted(SESSIONS_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)[
        :20
    ]:
        with open(p) as f:
            sessions.append(json.load(f))
    return await render("review.html", {"request": request, "sessions": sessions})


# ── API ──


@app.post("/api/new-session")
async def new_session(
    topic: str = Form(...),
    belief: str = Form(...),
    side: str = Form(...),
    difficulty: str = Form("steel"),
) -> JSONResponse:
    """Create a new debate session and start with an initial response."""
    # Input validation
    side_val = side.lower().strip()
    if side_val not in ("pro", "con"):
        return JSONResponse({"error": "side must be 'pro' or 'con'"}, status_code=400)
    difficulty_val = difficulty.lower().strip()
    from engine.debate import Difficulty

    if difficulty_val not in (
        Difficulty.CASUAL.value,
        Difficulty.STEEL.value,
        Difficulty.CHAMPION.value,
    ):
        difficulty_val = Difficulty.STEEL.value
    topic_val = topic.strip()
    belief_val = belief.strip()
    if not topic_val:
        return JSONResponse({"error": "topic cannot be empty"}, status_code=400)
    if not belief_val:
        return JSONResponse({"error": "belief cannot be empty"}, status_code=400)
    if len(topic_val) > 500:
        return JSONResponse(
            {"error": "topic too long (max 500 characters)"}, status_code=400
        )
    if len(belief_val) > 2000:
        return JSONResponse(
            {"error": "belief too long (max 2000 characters)"}, status_code=400
        )

    session = create_session(topic_val, belief_val, side_val, difficulty_val)
    engine = get_engine()

    # Wrap in session lock to prevent race conditions
    lock, _ = await _acquire_lock(session.id)
    try:
        response = await engine.respond(session, belief_val)
        save_session(session)
    finally:
        await _release_lock(lock)

    return JSONResponse(
        {"session_id": session.id, "phase": session.phase, "response": response}
    )


@app.post("/api/send")
async def send_message(request: Request) -> JSONResponse:
    """Send a message in an ongoing debate session."""
    form = await request.form()
    session_id = form.get("session_id", "")  # type: ignore[assignment]
    message = form.get("message", "")  # type: ignore[assignment]

    if not session_id or not message:
        return JSONResponse(
            {"error": "session_id and message are required"}, status_code=400
        )
    message_str = str(message)
    session_id_str = str(session_id)
    if len(message_str) > 5000:
        return JSONResponse(
            {"error": "message too long (max 5000 characters)"}, status_code=400
        )

    # Wrap entire read→mutate→write cycle in a per-session lock
    lock, _ = await _acquire_lock(session_id_str)
    try:
        session = get_session(session_id_str)
        if session is None:
            return JSONResponse({"error": "Session not found"}, status_code=404)

        engine = get_engine()
        response = await engine.respond(session, message_str)
        advanced = await engine.auto_advance(session)

        if advanced:
            if session.phase == Phase.REVERSE.value:
                response = (
                    "### Role Reversal Activated\n\n"
                    "Now here's the real test. For the next few rounds, argue the opposite side — "
                    "the view you disagree with. This is where the real growth happens.\n\n"
                    "What would the best version of the opposing argument look like?"
                )
            elif session.phase == Phase.SYNTHESIZE.value:
                response = "Let me pull together what we learned...\n\n"
                reflection = await engine.synthesize(session)
                response += reflection

        save_session(session)
    finally:
        await _release_lock(lock)

    return JSONResponse(
        {"session_id": session.id, "phase": session.phase, "response": response}
    )


@app.post("/api/send/stream")
async def send_message_stream(request: Request):
    """Send a message with SSE streaming response."""
    form = await request.form()
    session_id = form.get("session_id", "")  # type: ignore[assignment]
    message = form.get("message", "")  # type: ignore[assignment]

    if not session_id or not message:
        return JSONResponse(
            {"error": "session_id and message are required"}, status_code=400
        )
    message_str = str(message)
    session_id_str = str(session_id)
    if len(message_str) > 5000:
        return JSONResponse(
            {"error": "message too long (max 5000 characters)"}, status_code=400
        )

    lock, _ = await _acquire_lock(session_id_str)
    try:
        session = get_session(session_id_str)
        if session is None:
            await _release_lock(lock)
            return JSONResponse({"error": "Session not found"}, status_code=404)

        # Append user turn inside lock
        turn = Turn(role="user", content=message_str, phase=session.phase)
        session.turns.append(turn)
        recent = session.turns[-10:]
        messages: list[dict[str, str]] = [
            {
                "role": "user",
                "content": (
                    f"Topic: {session.topic}\\nYour belief: {session.user_belief}"
                ),
            }
        ] + [
            {"role": t.role, "content": t.content} for t in recent
        ]

        phase_before = session.phase
        difficulty = session.difficulty

        # Create copy of session data for the generator
        session_data = session.to_dict()
        await _release_lock(lock)
    except Exception:
        await _release_lock(lock)
        raise

    engine = get_engine()

    async def stream_generator():
        try:
            phase_changed = False
            new_turns = []

            async for chunk in engine.stream_call(
                "", messages
            ):
                yield chunk

                # Parse data chunks for phase changes
                if chunk.startswith("event: phase_change\n"):
                    phase_changed = True

            # After streaming, acquire lock and update session
            lock, _ = await _acquire_lock(session_id_str)
            try:
                # Reload session
                session = get_session(session_id_str)
                if session is None:
                    yield "event: error\ndata: {\"error\": \"Session lost\"}\n\n"
                    return

                advanced = await engine.auto_advance(session)
                if advanced:
                    if session.phase == Phase.REVERSE.value:
                        yield (
                            "event: phase_change\n"
                            'data: {"phase": "reverse"}\n\n'
                        )
                    elif session.phase == Phase.SYNTHESIZE.value:
                        yield (
                            "event: phase_change\n"
                            'data: {"phase": "synthesizing"}\n\n'
                        )
                        reflection = await engine.synthesize(session)
                        yield f"data: {json.dumps(reflection)}\n\n"

                save_session(session)
                yield "event: done\ndata: {\"phase\": \"" + session.phase + '"}\n\n'
            finally:
                await _release_lock(lock)

        except Exception:
            logger.exception("Streaming error for session %s", session_id_str)
            yield "event: error\n"
            yield 'data: {"error": "Streaming failed."}\n\n'

    return StreamingResponse(
        stream_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/score/{session_id}")
async def score_session(session_id: str) -> JSONResponse:
    """Score a completed debate session."""
    lock, _ = await _acquire_lock(session_id)
    try:
        session = get_session(session_id)
        if session is None:
            return JSONResponse({"error": "Session not found"}, status_code=404)
        engine = get_engine()
        return JSONResponse(await engine.score(session))
    finally:
        await _release_lock(lock)


@app.get("/api/health")
async def health() -> JSONResponse:
    """Check engine and Ollama status."""
    engine = None
    try:
        engine = get_engine()
    except RuntimeError:
        return JSONResponse(
            {"status": "unhealthy", "detail": "Engine not initialized"}, status_code=503
        )
    ollama_ok = await engine.health_check()
    return JSONResponse(
        {
            "status": "healthy" if ollama_ok else "degraded",
            "ollama_ok": ollama_ok,
            "model": os.getenv("XOUL_MODEL", "gemma4:26b"),
        }
    )


@app.get("/api/stats")
async def stats() -> JSONResponse:
    """Return server statistics for observability."""
    session_files = list(SESSIONS_DIR.glob("*.json"))
    now = datetime.now(timezone.utc)
    expired = 0
    for f in session_files:
        age_hours = (now.timestamp() - f.stat().st_mtime) / 3600
        if age_hours > SESSION_TTL_HOURS:
            expired += 1
    return JSONResponse(
        {
            **get_stats(),
            "total_sessions": len(session_files),
            "expired_sessions": expired,
            "ttl_hours": SESSION_TTL_HOURS,
        }
    )


@app.post("/api/cleanup-sessions")
async def cleanup_sessions() -> JSONResponse:
    """Remove expired session files older than TTL."""
    now = datetime.now(timezone.utc)
    cleaned = 0
    for f in SESSIONS_DIR.glob("*.json"):
        age_hours = (now.timestamp() - f.stat().st_mtime) / 3600
        if age_hours > SESSION_TTL_HOURS:
            try:
                f.unlink()
                cleaned += 1
            except OSError:
                logger.warning("Failed to remove expired session %s", f.name)
    return JSONResponse({"cleaned": cleaned, "remaining": len(list(SESSIONS_DIR.glob("*.json")))})
