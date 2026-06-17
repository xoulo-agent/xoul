"""Xoul — Main Application"""
import json, uuid, os
from pathlib import Path

from fastapi import FastAPI, Request, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from engine.debate import DebateEngine, DebateSession, Phase

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
SESSIONS_DIR = DATA_DIR / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

_engine = None

def get_engine():
    global _engine
    if _engine is None:
        _engine = DebateEngine()
    return _engine

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app):
    global _engine
    _engine = DebateEngine()
    yield
    await _engine.close()
    _engine = None

# Jinja2 setup — avoid LRU cache bug on Python 3.11
from jinja2 import Environment, FileSystemLoader
jinja_env = Environment(
    loader=FileSystemLoader(str(BASE_DIR / "templates")),
    autoescape=True,
)
jinja_env.cache = {}  # plain dict avoids the LRU cache hash bug

async def render(template_name, context):
    template = jinja_env.get_template(template_name)
    html = template.render(**context)
    return HTMLResponse(html)

def load_topics():
    topics_file = DATA_DIR / "topics.json"
    if topics_file.exists():
        with open(topics_file) as f:
            return json.load(f)
    return []

def save_session(session):
    path = SESSIONS_DIR / f"{session.id}.json"
    with open(path, "w") as f:
        json.dump(session.to_dict(), f, indent=2)

def get_session(session_id):
    path = SESSIONS_DIR / f"{session_id}.json"
    if not path.exists():
        return None
    with open(path) as f:
        return DebateSession.from_dict(json.load(f))

def create_session(topic, belief, side):
    session = DebateSession(
        id=str(uuid.uuid4())[:8],
        topic=topic,
        user_belief=belief,
        user_side=side,
    )
    save_session(session)
    return session

app = FastAPI(title="Xoul", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

# ── Pages ──

@app.get("/")
async def home(request: Request):
    topics = load_topics()
    return await render("home.html", {"request": request, "topics": topics})

@app.get("/debate/{session_id}")
async def debate_page(request: Request, session_id: str):
    session = get_session(session_id)
    if session is None:
        return JSONResponse({"error": "Session not found"}, status_code=404)
    return await render("debate.html", {"request": request, "session": session})

@app.get("/review")
async def review_page(request: Request):
    sessions = []
    for p in sorted(SESSIONS_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)[:20]:
        with open(p) as f:
            sessions.append(json.load(f))
    return await render("review.html", {"request": request, "sessions": sessions})

# ── API ──

@app.post("/api/new-session")
async def new_session(topic: str = Form(...), belief: str = Form(...), side: str = Form(...)):
    session = create_session(topic, belief, side)
    engine = get_engine()
    response = await engine.respond(session, belief)
    save_session(session)
    return JSONResponse({"session_id": session.id, "phase": session.phase, "response": response})

@app.post("/api/send")
async def send_message(request: Request):
    form = await request.form()
    session_id = form["session_id"]
    message = form["message"]
    session = get_session(session_id)
    if session is None:
        return JSONResponse({"error": "Session not found"}, status_code=404)
    engine = get_engine()
    response = await engine.respond(session, message)
    advanced = await engine.auto_advance(session)
    if advanced:
        if session.phase == Phase.REVERSE.value:
            response = ("### Role Reversal Activated\n\n"
                "Now here's the real test. For the next few rounds, argue the opposite side — "
                "the view you disagree with. This is where the real growth happens.\n\n"
                "What would the best version of the opposing argument look like?")
        elif session.phase == Phase.SYNTHESIZE.value:
            response = "Let me pull together what we learned...\n\n"
            reflection = await engine.synthesize(session)
            response += reflection
    save_session(session)
    return JSONResponse({"session_id": session.id, "phase": session.phase, "response": response})

@app.post("/api/score/{session_id}")
async def score_session(session_id: str):
    session = get_session(session_id)
    if session is None:
        return JSONResponse({"error": "Session not found"}, status_code=404)
    engine = get_engine()
    return JSONResponse(await engine.score(session))
