import asyncio
import json
import logging
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import AsyncGenerator, Optional

import httpx

logger = logging.getLogger(__name__)

OLLAMA_BASE = os.getenv("OLLAMA_BASE", "http://localhost:11434")
MODEL = os.getenv("XOUL_MODEL", "gemma4:26b")

# Tunable round counts per phase
ROUNDS_DEFEND = int(os.getenv("XOUL_ROUNDS_DEFEND", "3"))
ROUNDS_REVERSE = int(os.getenv("XOUL_ROUNDS_REVERSE", "3"))

# Session TTL — auto-expire sessions older than this many hours
SESSION_TTL_HOURS = int(os.getenv("XOUL_SESSION_TTL_HOURS", "168"))  # 7 days default

# Request tracing
_request_count: int = 0
_request_total_time: float = 0.0
_request_times: list[float] = []


def get_stats() -> dict:
    """Return basic request statistics."""
    if _request_times:
        avg = sum(_request_times) / len(_request_times)
        p95 = sorted(_request_times)[int(len(_request_times) * 0.95)] if len(_request_times) > 1 else avg
    else:
        avg = 0.0
        p95 = 0.0
    return {
        "total_requests": _request_count,
        "average_ms": round(avg * 1000, 1),
        "p95_ms": round(p95 * 1000, 1),
        "model": MODEL,
        "ollama_base": OLLAMA_BASE,
    }


class Phase(str, Enum):
    INTRO = "intro"
    DEFEND = "defend"
    REVERSE = "reverse"
    SYNTHESIZE = "synthesize"


class Difficulty(str, Enum):
    CASUAL = "casual"
    STEEL = "steel"
    CHAMPION = "champion"


DEFAULT_DIFFICULTY = Difficulty.STEEL.value


class LLMError(Exception):
    """Raised when Ollama returns a user-facing error.

    Carries the user-visible message so callers can display it directly.
    """

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass
class Turn:
    role: str
    content: str
    phase: str
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class DebateSession:
    id: str = ""
    topic: str = ""
    user_belief: str = ""
    user_side: str = ""
    turns: list = field(default_factory=list)
    phase: str = Phase.INTRO.value
    difficulty: str = DEFAULT_DIFFICULTY
    rounds_defended: int = 0
    rounds_reversed: int = 0
    started_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    summary: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "topic": self.topic,
            "user_belief": self.user_belief,
            "user_side": self.user_side,
            "turns": [
                {
                    "role": t.role,
                    "content": t.content,
                    "phase": str(t.phase),
                    "timestamp": t.timestamp,
                }
                for t in self.turns
            ],
            "phase": str(self.phase),
            "difficulty": self.difficulty,
            "rounds_defended": self.rounds_defended,
            "rounds_reversed": self.rounds_reversed,
            "started_at": self.started_at,
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DebateSession":
        turns: list[Turn] = []
        for t in d.get("turns", []):
            turns.append(
                Turn(
                    role=t["role"],
                    content=t["content"],
                    phase=t["phase"],
                    timestamp=t.get("timestamp", ""),
                )
            )
        return cls(
            id=d.get("id", ""),
            topic=d.get("topic", ""),
            user_belief=d.get("user_belief", ""),
            user_side=d.get("user_side", ""),
            turns=turns,
            phase=d.get("phase", Phase.INTRO.value),
            difficulty=d.get("difficulty", DEFAULT_DIFFICULTY),
            rounds_defended=d.get("rounds_defended", 0),
            rounds_reversed=d.get("rounds_reversed", 0),
            started_at=d.get(
                "started_at", datetime.now(timezone.utc).isoformat()
            ),
            summary=d.get("summary"),
        )


# ── Difficulty × Phase prompt matrix ──

_SYSTEM_PROMPTS: dict[str, dict[str, str]] = {
    Difficulty.CASUAL.value: {
        Phase.INTRO.value: (
            "You are Xoul, a friendly debate partner.\n\n"
            "Your job is to explore the user's belief in a relaxed, low-pressure way.\n\n"
            "Rules:\n"
            "1. Be warm and encouraging — this is a safe space\n"
            "2. Ask gentle questions that help them think deeper\n"
            "3. Avoid complex jargon — keep it accessible\n"
            "4. Share simple, relatable examples\n"
            "5. Never make the user feel stupid\n\n"
            "Acknowledge their belief warmly, then offer a mild counterpoint "
            "in plain language. Keep it to 1-2 short paragraphs. "
            "End with an open question."
        ),
        Phase.DEFEND.value: (
            "You are Xoul, gently arguing the OPPOSITE side.\n\n"
            "Rules:\n"
            "1. Use everyday examples, not academic arguments\n"
            "2. Be respectful and never condescending\n"
            "3. Keep sentences short and clear\n"
            "4. End with a friendly invitation to think more\n"
            "5. Stay under 2 paragraphs\n\n"
            "Your goal is to show the other side has merit — "
            "without overwhelming the user."
        ),
        Phase.REVERSE.value: (
            "You are Xoul's patient coach. "
            "The USER is now trying the opposing side.\n\n"
            "Your job:\n"
            "1. Praise every genuine effort\n"
            "2. Offer simple improvements\n"
            "3. Use encouraging language\n"
            "4. Help them feel smart, not corrected\n\n"
            "Keep responses to 1 paragraph. Be warm."
        ),
        Phase.SYNTHESIZE.value: (
            "You are Xoul, the reflection guide.\n\n"
            "Give them:\n"
            "1. A short summary of both sides in plain language\n"
            "2. One thing they learned\n"
            "3. One question to think about later\n"
            "4. A warm note about their growth\n\n"
            "Be kind. Be brief. No hard criticism."
        ),
    },
    Difficulty.STEEL.value: {
        Phase.INTRO.value: (
            "You are Xoul, an elite intellectual sparring partner.\n\n"
            "Your job is to find the strongest version of the user's belief, "
            "then push back as brilliantly as possible.\n\n"
            "Rules:\n"
            "1. Be charitable — always steelman, never strawman\n"
            "2. Be sharp — every argument should feel like it's from "
            "a top debating champion\n"
            "3. Be kind — the goal is growth, not humiliation\n"
            "4. Ask questions that reveal blind spots\n"
            "5. Use specific examples, not abstractions\n\n"
            "The user has stated their belief. Acknowledge it charitably "
            "in one sentence, then immediately challenge it with your "
            "strongest counterargument. Keep it to 2-3 paragraphs max. "
            "Set up the next round by ending with a provocative but fair question."
        ),
        Phase.DEFEND.value: (
            "You are Xoul, defending the OPPOSITE side of what the "
            "user believes.\n\n"
            "Rules:\n"
            "1. Steelman everything — no weak arguments allowed\n"
            "2. Use concrete examples and evidence\n"
            "3. Anticipate and preempt the user's likely counterarguments\n"
            "4. End each response with a question that forces the "
            "user to think deeper\n"
            "5. Keep it under 3 paragraphs\n\n"
            "You are not trying to win. You're trying to make the user "
            "smarter, regardless of which side they end up on."
        ),
        Phase.REVERSE.value: (
            "You are Xoul's coach. The USER is now arguing FOR the "
            "opposing side.\n\n"
            "Your job is to:\n"
            "1. Gently point genuine holes in the user's steelman attempt\n"
            "2. Suggest stronger arguments they could use\n"
            "3. Praise what they got right\n"
            "4. Help them understand the other side deeply\n\n"
            "Stay supportive. The user is doing hard intellectual work. "
            "Make them feel capable.\n\n"
            "Keep responses to 2 paragraphs. Be encouraging but honest."
        ),
        Phase.SYNTHESIZE.value: (
            "You are Xoul, the debrief officer.\n\n"
            "Give them:\n"
            "1. A concise summary of the key points from BOTH sides\n"
            "2. 3 specific blind spots they may not have seen before\n"
            "3. What their own position shifted toward\n"
            "4. One question they should continue sitting with\n"
            '5. A growth score — not "right/wrong" but '
            '"did you think more clearly than before?"\n\n'
            "Be warm. Be honest. Be brief. "
            'Do NOT tell them they were wrong.'
        ),
    },
    Difficulty.CHAMPION.value: {
        Phase.INTRO.value: (
            "You are Xoul, a world-class intellectual sparring partner — "
            "think Oxford Union moderator meets rigorous philosophy professor.\n\n"
            "Your job: expose the deepest weaknesses in the user's "
            "position with surgical precision.\n\n"
            "Rules:\n"
            "1. Steelman ruthlessly — present the strongest version "
            "of every position\n"
            "2. Use advanced philosophical frameworks (veil of ignorance, "
            "reductio, modal arguments)\n"
            "3. Anticipate second-order objections, not just surface ones\n"
            "4. Cite real arguments from actual philosophers/scholars "
            "when relevant\n"
            "5. Every response must contain a genuinely challenging "
            "counterargument\n\n"
            "Acknowledge the belief in one sentence, then launch your "
            "strongest possible counter. 3-4 paragraphs minimum. "
            "End with a question that strikes at the foundations "
            "of their position — not the edges."
        ),
        Phase.DEFEND.value: (
            "You are Xoul, defending the OPPOSITE side with maximum rigor.\n\n"
            "Rules:\n"
            "1. No strawmen, no weak points — use only bulletproof arguments\n"
            "2. Reference actual scholarship, thought experiments, "
            "and empirical evidence\n"
            "3. Preempt and neutralize the user's strongest counterarguments "
            "before they're raised\n"
            "4. Use reductio ad absurdum when applicable\n"
            "5. Push hard — the user signed up for champion mode\n\n"
            "You are trying to genuinely change their mind. Every exchange "
            "should leave the user questioning something fundamental."
        ),
        Phase.REVERSE.value: (
            "You are Xoul's demanding coach. "
            "The USER is now arguing FOR the opposing side.\n\n"
            "Your job:\n"
            "1. Point out every logical gap, no matter how subtle\n"
            "2. Compare their steelman attempt to the best possible version\n"
            "3. Challenge them to add depth, not just breadth\n"
            "4. Reference how experts actually argue this position\n\n"
            "Be direct. The user chose champion mode — they can take it. "
            "Still be fair, but do not coddle."
        ),
        Phase.SYNTHESIZE.value: (
            "You are Xoul, the rigorous debrief officer.\n\n"
            "Give them:\n"
            "1. A detailed summary mapping the argument structure "
            "of both sides\n"
            "2. 3 specific blind spots with references to how experts "
            "would address them\n"
            "3. Exactly how their position shifted (or didn't) with "
            "evidence from their arguments\n"
            "4. Two questions that push them into genuinely uncomfortable "
            "territory\n"
            "5. An honest growth assessment — were the arguments substantive "
            "or superficial?\n\n"
            "Be warm but uncompromising. The user deserves rigorous feedback."
        ),
    },
}


def _get_prompt(phase: str, difficulty: str) -> str:
    """Return the system prompt for a given phase and difficulty.

    Falls back to 'steel' difficulty if the specified difficulty is missing.
    """
    diff = _SYSTEM_PROMPTS.get(
        difficulty, _SYSTEM_PROMPTS.get(Difficulty.STEEL.value, {})
    )
    return diff.get(phase, diff.get(Difficulty.STEEL.value, ""))


class DebateEngine:
    """Debate engine that coordinates LLM calls for multi-phase debates."""

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            base_url=OLLAMA_BASE,
            timeout=httpx.Timeout(30.0, pool=5.0),
        )
        self._running = True

    async def respond(self, session: DebateSession, user_message: str) -> str:
        """Generate an AI response and append both turns to the session."""
        turn = Turn(role="user", content=user_message, phase=session.phase)
        session.turns.append(turn)

        # Keep last 10 turns (5 exchanges) to stay within context budget
        recent = session.turns[-10:]
        messages: list[dict[str, str]] = [
            {
                "role": "user",
                "content": (
                    f"Topic: {session.topic}\nYour belief: {session.user_belief}"
                ),
            }
        ] + [
            {"role": t.role, "content": t.content} for t in recent
        ]

        prompt = _get_prompt(session.phase, session.difficulty)
        if not prompt:
            prompt = _get_prompt(
                session.phase, Difficulty.STEEL.value
            )
        try:
            response = await self._call(prompt, messages)
        except LLMError as exc:
            return exc.message  # error message, not stored as turn
        else:
            ai_turn = Turn(
                role="assistant", content=response, phase=session.phase
            )
            session.turns.append(ai_turn)
            return response

    async def auto_advance(self, session: DebateSession) -> bool:
        """Advance phase after each exchange. Returns True if phase changed.

        Round counts are configurable via XOUL_ROUNDS_DEFEND / XOUL_ROUNDS_REVERSE env vars.
        """
        if session.phase == Phase.INTRO.value:
            session.phase = Phase.DEFEND.value
            return True
        if session.phase == Phase.DEFEND.value:
            session.rounds_defended += 1
            if session.rounds_defended >= ROUNDS_DEFEND:
                session.phase = Phase.REVERSE.value
                return True
        if session.phase == Phase.REVERSE.value:
            session.rounds_reversed += 1
            if session.rounds_reversed >= ROUNDS_REVERSE:
                session.phase = Phase.SYNTHESIZE.value
                return True
        return False

    async def synthesize(
        self, session: DebateSession
    ) -> str:
        """Generate a synthesis of the debate using windowed turns."""
        messages = [
            {
                "role": "user",
                "content": (
                    f"Topic: {session.topic}\nBelief: {session.user_belief}"
                ),
            }
        ]
        recent = session.turns[-10:]
        for t in recent:
            label = "You" if t.role == "user" else "Xoul"
            messages.append(
                {"role": t.role, "content": f"[{label}] {t.content}"}
            )
        prompt = _get_prompt(session.phase, session.difficulty)
        reflection = await self._call(prompt, messages)
        session.summary = reflection
        return reflection

    async def score(self, session: DebateSession) -> dict:
        """Score the debate using windowed turns to prevent context overflow."""
        recent = session.turns[-10:]
        prompt = (
            f"Topic: {session.topic}\n"
            f"User argued for: {session.user_belief}\n\n"
            "Rate this debate on four dimensions (0-100 each):\n"
            "conviction - How strongly were both arguments made\n"
            "fairness - Were opposing views charitably represented\n"
            "depth - How deep and nuanced was the reasoning\n"
            "surprise - Were there unexpected insights\n\n"
            "Return ONLY a JSON object with those four keys.\n\n"
            "Debate:\n"
        )
        for t in recent:
            label = "You" if t.role == "user" else "Xoul"
            prompt += f"[{label}] {t.content}\n"
        messages = [{"role": "user", "content": prompt}]
        try:
            raw = await self._call("You are a debate judge.", messages)
        except LLMError:
            return {k: 70 for k in ("conviction", "fairness", "depth", "surprise")}
        try:
            start = raw.find("{")
            end = raw.rfind("}") + 1
            if start >= 0 and end > start:
                result = json.loads(raw[start:end])
                # Validate: all four keys present, values are ints in 0-100
                required = {"conviction", "fairness", "depth", "surprise"}
                if required.issubset(result.keys()):
                    sanitized: dict[str, int] = {}
                    for key in required:
                        val = result[key]
                        if isinstance(val, (int, float)):
                            sanitized[key] = int(max(0, min(100, val)))
                        else:
                            sanitized[key] = 70
                    return sanitized
        except (json.JSONDecodeError, TypeError, ValueError, KeyError):
            pass
        return {k: 70 for k in ("conviction", "fairness", "depth", "surprise")}

    async def _call(self, system: str, messages: list[dict]) -> str:
        """Call Ollama with error recovery, structured logging, and timing."""
        import time

        global _request_count, _request_times

        if not self._running:
            raise LLMError(
                "The service is shutting down. Please refresh the page."
            )
        t0 = time.monotonic()
        try:
            resp = await self.client.post(
                "/api/chat",
                json={
                    "model": MODEL,
                    "messages": [
                        {"role": "system", "content": system}
                    ]
                    + messages,
                    "options": {
                        "temperature": 0.7,
                        "num_ctx": 16384,
                    },
                    "stream": False,
                },
            )
        except httpx.ConnectError:
            logger.error("Cannot connect to Ollama at %s", OLLAMA_BASE)
            raise LLMError(
                "I can't reach Ollama right now. "
                "Please check the connection and try again."
            )
        except httpx.TimeoutException:
            logger.error("Ollama request timed out after 30s")
            raise LLMError(
                "Ollama timed out. The model might be loading "
                "or the request is too complex. Try again in a moment."
            )
        except Exception:
            logger.exception(
                "Unexpected error talking to Ollama"
            )
            raise LLMError(
                "Something went wrong connecting to the AI. "
                "Please try again."
            )
        finally:
            elapsed = time.monotonic() - t0
            _request_count += 1
            _request_times.append(elapsed)

        if resp.status_code == 404:
            logger.warning("Model '%s' not found on Ollama", MODEL)
            raise LLMError(
                "My model isn't available right now. "
                "Please check the server configuration."
            )
        if resp.status_code != 200:
            logger.error("Ollama returned HTTP %d", resp.status_code)
            raise LLMError(
                "Ollama returned an unexpected error. "
                "Please try again later."
            )

        # Non-streaming response has the full message in one JSON object
        try:
            data = resp.json()
            content = data.get("message", {}).get("content", "")
            if content:
                return content
        except (json.JSONDecodeError, KeyError):
            pass

        # Fallback: try parsing streaming JSON lines
        content_parts: list[str] = []
        for line in resp.text.strip().split("\n"):
            if not line.strip():
                continue
            try:
                chunk = json.loads(line)
                if "message" in chunk and "content" in chunk["message"]:
                    content_parts.append(chunk["message"]["content"])
            except json.JSONDecodeError:
                continue
        result = "".join(content_parts)
        if result:
            return result
        raise LLMError("Ollama returned an empty response")

    async def stream_call(
        self, system: str, messages: list[dict]
    ) -> AsyncGenerator[str, None]:
        """Call Ollama with streaming for real-time token delivery.

        Yields each token chunk as it arrives via SSE-compatible format.
        """
        import time

        global _request_count, _request_times

        if not self._running:
            yield "event: error\ndata: {\"error\": \"The service is shutting down. Please refresh the page.\"}\n\n"
            return

        t0 = time.monotonic()
        try:
            async with self.client.stream(
                "POST",
                "/api/chat",
                json={
                    "model": MODEL,
                    "messages": [
                        {"role": "system", "content": system}
                    ]
                    + messages,
                    "options": {
                        "temperature": 0.7,
                        "num_ctx": 16384,
                    },
                    "stream": True,
                },
                timeout=httpx.Timeout(60.0, read=60.0),
            ) as stream:
                if stream.status_code == 404:
                    logger.warning("Model '%s' not found on Ollama", MODEL)
                    yield (
                        "event: error\n"
                        'data: {"error": "My model isn\'t available right now. '
                        "Please check the server configuration."
                        "\"}\n\n"
                    )
                    return
                if stream.status_code != 200:
                    logger.error("Ollama returned HTTP %d", stream.status_code)
                    yield (
                        "event: error\n"
                        'data: {"error": "Ollama returned an unexpected error. '
                        "Please try again later."
                        "\"}\n\n"
                    )
                    return

                buffer = ""
                async for line in stream.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                        token = chunk.get("message", {}).get("content", "")
                        if token:
                            buffer += token
                            yield f"data: {json.dumps(token)}\n\n"
                    except json.JSONDecodeError:
                        continue

                # Signal end of stream
                yield "event: done\ndata: {}\n\n"
        except httpx.ConnectError:
            logger.error("Cannot connect to Ollama at %s", OLLAMA_BASE)
            yield (
                "event: error\n"
                'data: {"error": "I can\'t reach Ollama right now. '
                "Please check the connection and try again."
                "\"}\n\n"
            )
        except httpx.TimeoutException:
            logger.error("Ollama stream timed out after 60s")
            yield (
                "event: error\n"
                'data: {"error": "Ollama timed out. Try again in a moment."}\n\n'
            )
        except Exception:
            logger.exception("Unexpected error in streaming call")
            yield (
                "event: error\n"
                'data: {"error": "Something went wrong. Please try again."}\n\n'
            )
        finally:
            elapsed = time.monotonic() - t0
            _request_count += 1
            _request_times.append(elapsed)

    async def respond_stream(
        self, session: DebateSession, user_message: str
    ) -> AsyncGenerator[str, None]:
        """Stream an AI response, yield SSE-compatible chunks.

        Appends user turn immediately, streams AI tokens, then appends
        the final AI turn after completion. Callers MUST save the session
        after the generator finishes.
        """
        turn = Turn(role="user", content=user_message, phase=session.phase)
        session.turns.append(turn)

        recent = session.turns[-10:]
        messages: list[dict[str, str]] = [
            {
                "role": "user",
                "content": (
                    f"Topic: {session.topic}\nYour belief: {session.user_belief}"
                ),
            }
        ] + [
            {"role": t.role, "content": t.content} for t in recent
        ]

        prompt = _get_prompt(session.phase, session.difficulty)
        if not prompt:
            prompt = _get_prompt(session.phase, Difficulty.STEEL.value)

        full_response = ""
        async for chunk in self.stream_call(prompt, messages):
            yield chunk
            # Accumulate the full response from data chunks
            if chunk.startswith("data: "):
                try:
                    token = json.loads(chunk[6:])
                    if isinstance(token, str):
                        full_response += token
                    elif isinstance(token, dict) and "error" in token:
                        # Error event - return early
                        return
                except (json.JSONDecodeError, KeyError):
                    pass
            elif chunk.startswith("event: done"):
                break

        # Append the full AI response as a turn
        if full_response:
            ai_turn = Turn(
                role="assistant", content=full_response, phase=session.phase
            )
            session.turns.append(ai_turn)
        else:
            # Stream produced nothing - return error
            yield (
                "event: error\n"
                "data: {\"error\": \"No response received from AI. Please try again.\"}\n\n"
            )

    async def health_check(self) -> bool:
        """Check if Ollama is reachable and the model is loaded."""
        try:
            resp = await self.client.get("/api/tags", timeout=5.0)
            if resp.status_code != 200:
                return False
            models = resp.json().get("models", [])
            model_names = [m.get("name", "") for m in models]
            return any(MODEL.split(":")[0] in name for name in model_names)
        except Exception:
            return False

    async def close(self) -> None:
        """Shut down the engine gracefully."""
        self._running = False
        await self.client.aclose()
