"""Xoul Debate Engine — Fixed for Ollama streaming JSON + proper phase transitions"""
import json
import httpx
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
from datetime import datetime

OLLAMA_BASE = "http://localhost:11434"
MODEL = "gemma4:26b"


class Phase(str, Enum):
    INTRO = "intro"
    DEFEND = "defend"
    REVERSE = "reverse"
    SYNTHESIZE = "synthesize"


@dataclass
class Turn:
    role: str           # "user" or "assistant"
    content: str
    phase: str          # stored as plain string, not Enum
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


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
    started_at: str = field(default_factory=lambda: datetime.now().isoformat())
    summary: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "topic": self.topic,
            "user_belief": self.user_belief,
            "user_side": self.user_side,
            "turns": [
                {"role": t.role, "content": t.content, "phase": str(t.phase), "timestamp": t.timestamp}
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
        turns = []
        for t in d.get("turns", []):
            turns.append(Turn(role=t["role"], content=t["content"], phase=t["phase"], timestamp=t.get("timestamp", "")))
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
    def __init__(self):
        self.client = httpx.AsyncClient(base_url=OLLAMA_BASE, timeout=180.0)

    async def respond(self, session, user_message):
        turn = Turn(role="user", content=user_message, phase=session.phase)
        session.turns.append(turn)

        messages = [{"role": t.role, "content": t.content} for t in session.turns[:-1]]
        messages.append({"role": "user", "content": user_message})

        prompt = SYSTEM_PROMPTS.get(session.phase, SYSTEM_PROMPTS[Phase.DEFEND.value])
        response = await self._call(prompt, messages)

        ai_turn = Turn(role="assistant", content=response, phase=session.phase)
        session.turns.append(ai_turn)
        return response

    async def auto_advance(self, session):
        if session.phase == Phase.INTRO.value:
            session.phase = Phase.DEFEND.value
            return True
        elif session.phase == Phase.DEFEND.value:
            session.rounds_defended += 1
            return session.rounds_defended >= 3
        elif session.phase == Phase.REVERSE.value:
            session.rounds_reversed += 1
            return session.rounds_reversed >= 3
        return False

    async def synthesize(self, session):
        messages = [{"role": "user", "content": f"Topic: {session.topic}\nBelief: {session.user_belief}"}]
        for t in session.turns:
            label = "You" if t.role == "user" else "Xoul"
            messages.append({"role": t.role, "content": f"[{label}] {t.content}"})
        reflection = await self._call(SYSTEM_PROMPTS[Phase.SYNTHESIZE.value], messages[-10:])
        session.summary = reflection
        return reflection

    async def score(self, session):
        prompt = (
            f"Topic: {session.topic}\nUser argued for: {session.user_belief}\n\n"
            f"Rate this debate on four dimensions (0-100 each):\n"
            f"conviction - How strongly were both arguments made\n"
            f"fairness - Were opposing views charitably represented\n"
            f"depth - How deep and nuanced was the reasoning\n"
            f"surprise - Were there unexpected insights\n\n"
            f"Return ONLY a JSON object with those four keys.\n\nDebate:\n"
        )
        for t in session.turns:
            label = "You" if t.role == "user" else "Xoul"
            prompt += f"[{label}] {t.content}\n"
        messages = [{"role": "user", "content": prompt}]
        raw = await self._call("You are a debate judge.", messages)
        try:
            start = raw.find("{")
            end = raw.rfind("}") + 1
            if start >= 0 and end > start:
                return json.loads(raw[start:end])
        except (json.JSONDecodeError, TypeError):
            pass
        return {"conviction": 70, "fairness": 70, "depth": 70, "surprise": 70}

    async def _call(self, system, messages):
        """Call Ollama — collects streaming SSE chunks into full response"""
        resp = await self.client.post(
            "/api/chat",
            json={
                "model": MODEL,
                "messages": [{"role": "system", "content": system}] + messages,
                "options": {"temperature": 0.7, "num_ctx": 16384},
            }
        )
        if resp.status_code != 200:
            return f"Ollama error: {resp.status_code} - {resp.text[:200]}"
        # Ollama streams JSON lines — collect all content chunks
        content_parts = []
        for line in resp.text.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                chunk = json.loads(line)
                if "message" in chunk and "content" in chunk["message"]:
                    content_parts.append(chunk["message"]["content"])
            except json.JSONDecodeError:
                continue
        return "".join(content_parts) if content_parts else "Ollama returned empty response"

    async def close(self):
        await self.client.aclose()
