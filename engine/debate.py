import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

OLLAMA_BASE = os.getenv("OLLAMA_BASE", "http://localhost:11434")
MODEL = os.getenv("XOUL_MODEL", "gemma4:26b")


class Phase(str, Enum):
    INTRO = "intro"
    DEFEND = "defend"
    REVERSE = "reverse"
    SYNTHESIZE = "synthesize"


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
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class DebateSession:
    id: str = ""
    topic: str = ""
    user_belief: str = ""
    user_side: str = ""
    turns: list = field(default_factory=list)
    phase: str = Phase.INTRO.value
    rounds_defended: int = 0
    rounds_reversed: int = 0
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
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
            rounds_defended=d.get("rounds_defended", 0),
            rounds_reversed=d.get("rounds_reversed", 0),
            started_at=d.get("started_at", datetime.now().isoformat()),
            summary=d.get("summary"),
        )


SYSTEM_PROMPTS = {
    Phase.INTRO.value: """You are Xoul, an elite intellectual sparring partner.

Your job is to find the strongest version of the user's belief, then push back as brilliantly as possible.

Rules:
1. Be charitable — always steelman, never strawman
2. Be sharp — every argument should feel like it's from a top debating champion
3. Be kind — the goal is growth, not humiliation
4. Ask questions that reveal blind spots
5. Use specific examples, not abstractions

The user has stated their belief. Acknowledge it charitably in one sentence, then immediately challenge it with your strongest counterargument. Keep it to 2-3 paragraphs max. Set up the next round by ending with a provocative but fair question.""",
    Phase.DEFEND.value: """You are Xoul, defending the OPPOSITE side of what the user believes.

Rules:
1. Steelman everything — no weak arguments allowed
2. Use concrete examples and evidence
3. Anticipate and preempt the user's likely counterarguments
4. End each response with a question that forces the user to think deeper
5. Keep it under 3 paragraphs

You are not trying to win. You're trying to make the user smarter, regardless of which side they end up on.""",
    Phase.REVERSE.value: """You are Xoul's coach. The USER is now arguing FOR the opposing side.

Your job is to:
1. Gently point genuine holes in the user's steelman attempt
2. Suggest stronger arguments they could use
3. Praise what they got right
4. Help them understand the other side deeply

Stay supportive. The user is doing hard intellectual work. Make them feel capable.

Keep responses to 2 paragraphs. Be encouraging but honest.""",
    Phase.SYNTHESIZE.value: """You are Xoul, the debrief officer.

Give them:
1. A concise summary of the key points from BOTH sides
2. 3 specific blind spots they may not have seen before
3. What their own position shifted toward
4. One question they should continue sitting with
5. A growth score — not "right/wrong" but "did you think more clearly than before?"

Be warm. Be honest. Be brief. Do NOT tell them they were wrong.""",
}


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
            {"role": "user", "content": f"Topic: {session.topic}\nYour belief: {session.user_belief}"}
        ] + [{"role": t.role, "content": t.content} for t in recent]

        prompt = SYSTEM_PROMPTS.get(session.phase, SYSTEM_PROMPTS[Phase.DEFEND.value])
        try:
            response = await self._call(prompt, messages)
        except LLMError as exc:
            return exc.message  # error message, not stored as turn
        else:
            ai_turn = Turn(role="assistant", content=response, phase=session.phase)
            session.turns.append(ai_turn)
            return response

    async def auto_advance(self, session: DebateSession) -> bool:
        """Advance phase after each exchange. Returns True if phase changed."""
        if session.phase == Phase.INTRO.value:
            session.phase = Phase.DEFEND.value
            return True
        if session.phase == Phase.DEFEND.value:
            session.rounds_defended += 1
            if session.rounds_defended >= 3:
                session.phase = Phase.REVERSE.value
                return True
        if session.phase == Phase.REVERSE.value:
            session.rounds_reversed += 1
            if session.rounds_reversed >= 3:
                session.phase = Phase.SYNTHESIZE.value
                return True
        return False

    async def synthesize(self, session: DebateSession) -> str:
        """Generate a synthesis of the debate using windowed turns."""
        messages = [
            {
                "role": "user",
                "content": f"Topic: {session.topic}\nBelief: {session.user_belief}",
            }
        ]
        recent = session.turns[-10:]
        for t in recent:
            label = "You" if t.role == "user" else "Xoul"
            messages.append({"role": t.role, "content": f"[{label}] {t.content}"})
        reflection = await self._call(SYSTEM_PROMPTS[Phase.SYNTHESIZE.value], messages)
        session.summary = reflection
        return reflection

    async def score(self, session: DebateSession) -> dict:
        """Score the debate using windowed turns to prevent context overflow."""
        recent = session.turns[-10:]
        prompt = (
            f"Topic: {session.topic}\nUser argued for: {session.user_belief}\n\n"
            "Rate this debate on four dimensions (0-100 each):\n"
            "conviction - How strongly were both arguments made\n"
            "fairness - Were opposing views charitably represented\n"
            "depth - How deep and nuanced was the reasoning\n"
            "surprise - Were there unexpected insights\n\n"
            "Return ONLY a JSON object with those four keys.\n\nDebate:\n"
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
        """Call Ollama with error recovery and structured logging."""
        if not self._running:
            raise LLMError("The service is shutting down. Please refresh the page.")
        try:
            resp = await self.client.post(
                "/api/chat",
                json={
                    "model": MODEL,
                    "messages": [{"role": "system", "content": system}] + messages,
                    "options": {"temperature": 0.7, "num_ctx": 16384},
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
            logger.exception("Unexpected error talking to Ollama")
            raise LLMError("Something went wrong connecting to the AI. Please try again.")

        if resp.status_code == 404:
            logger.warning("Model '%s' not found on Ollama", MODEL)
            raise LLMError(
                "My model isn't available right now. "
                "Please check the server configuration."
            )
        if resp.status_code != 200:
            logger.error("Ollama returned HTTP %d", resp.status_code)
            raise LLMError("Ollama returned an unexpected error. Please try again later.")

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
