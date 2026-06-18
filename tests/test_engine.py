"""Tests for Xoul engine logic — debate sessions, phase transitions, serialization."""

from unittest.mock import AsyncMock, MagicMock
from engine.debate import DebateEngine, DebateSession, Turn, Phase


def test_phase_enum_values():
    assert Phase.INTRO.value == "intro"
    assert Phase.DEFEND.value == "defend"
    assert Phase.REVERSE.value == "reverse"
    assert Phase.SYNTHESIZE.value == "synthesize"


def test_session_serialization_roundtrip():
    session = DebateSession(
        id="abc123",
        topic="Free Speech vs. Harm Reduction",
        user_belief="Free speech is absolute",
        user_side="pro",
        phase=Phase.INTRO.value,
        rounds_defended=0,
        rounds_reversed=0,
    )
    turn = Turn(role="user", content="Hello", phase="intro")
    session.turns.append(turn)

    dct = session.to_dict()
    restored = DebateSession.from_dict(dct)

    assert restored.id == "abc123"
    assert restored.topic == "Free Speech vs. Harm Reduction"
    assert restored.phase == "intro"
    assert len(restored.turns) == 1
    assert restored.turns[0].role == "user"


def test_session_from_dict_with_empty_turns():
    dct = {
        "id": "x",
        "topic": "Test",
        "user_belief": "Yes",
        "user_side": "pro",
        "turns": [],
        "phase": "defend",
        "rounds_defended": 5,
        "rounds_reversed": 2,
        "started_at": "2026-01-01T00:00:00",
        "summary": None,
    }
    s = DebateSession.from_dict(dct)
    assert s.rounds_defended == 5
    assert s.rounds_reversed == 2
    assert s.phase == "defend"


def test_session_to_dict_includes_turns():
    session = DebateSession(id="t", topic="T", user_belief="B", user_side="con")
    session.turns.append(Turn(role="user", content="Hi", phase="intro"))
    session.turns.append(Turn(role="assistant", content="Bye", phase="intro"))
    dct = session.to_dict()
    assert len(dct["turns"]) == 2
    assert dct["turns"][0]["role"] == "user"
    assert dct["turns"][1]["role"] == "assistant"


async def test_auto_advance_intro_to_defend():
    engine = DebateEngine()
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    assert session.phase == "intro"
    advanced = await engine.auto_advance(session)
    assert advanced is True, "INTRO -> DEFEND always advances"
    assert session.phase == "defend"


async def test_auto_advance_defend_after_3_rounds():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="T",
        user_belief="B",
        user_side="pro",
        phase="defend",
        rounds_defended=2,
    )
    advanced = await engine.auto_advance(session)
    assert advanced is True, "3rd round triggers DEFEND -> REVERSE"
    assert session.phase == "reverse"


async def test_auto_advance_defend_not_yet():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="T",
        user_belief="B",
        user_side="pro",
        phase="defend",
        rounds_defended=1,
    )
    advanced = await engine.auto_advance(session)
    assert advanced is False, "2nd round stays in DEFEND"
    assert session.phase == "defend"


async def test_auto_advance_reverse_after_3_rounds():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="T",
        user_belief="B",
        user_side="pro",
        phase="reverse",
        rounds_reversed=2,
    )
    advanced = await engine.auto_advance(session)
    assert advanced is True, "3rd round triggers REVERSE -> SYNTHESIZE"
    assert session.phase == "synthesize"


async def test_auto_advance_synthesize_no_op():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="T",
        user_belief="B",
        user_side="pro",
        phase="synthesize",
    )
    advanced = await engine.auto_advance(session)
    assert advanced is False, "SYNTHESIZE is terminal"
    assert session.phase == "synthesize"


async def test_respond_calls_ollama_with_correct_payload():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="T",
        user_belief="B",
        user_side="pro",
        phase="defend",
    )

    # Mock the _call method so we don't actually hit Ollama
    async def fake_call(system, messages):
        engine._last_system = system
        engine._last_messages = messages
        return "Fake response"

    engine._call = fake_call
    result = await engine.respond(session, "Your argument is weak")
    assert result == "Fake response"
    assert engine._last_system is not None
    assert len(engine._last_messages) >= 1
    assert len(session.turns) == 2  # user turn + assistant turn


async def test_respond_uses_last_10_turns():
    engine = DebateEngine()
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")

    # Add 20 dummy turns
    for i in range(10):
        session.turns.append(Turn(role="user", content=f"U{i}", phase="defend"))
        session.turns.append(Turn(role="assistant", content=f"A{i}", phase="defend"))

    captured_messages = None

    async def fake_call(system, messages):
        nonlocal captured_messages
        captured_messages = messages
        return "OK"

    engine._call = fake_call
    await engine.respond(session, "Final message")

    # Should only pass last 10 existing turns (20 existing + 1 new = 21, last 10 = 10)
    # After append user turn: 21 turns. last 10 = 10.
    assert len(captured_messages) <= 10, (
        f"Expected <=10 messages, got {len(captured_messages)}"
    )


async def test_synthesize_passes_turn_summaries():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="Topic",
        user_belief="Belief",
        user_side="pro",
        phase="synthesize",
    )
    session.turns.append(Turn(role="user", content="Arg1", phase="defend"))
    session.turns.append(Turn(role="assistant", content="Counter1", phase="defend"))

    captured_messages = None

    async def fake_call(system, messages):
        nonlocal captured_messages
        captured_messages = messages
        return "Synthesis done"

    engine._call = fake_call
    result = await engine.synthesize(session)
    assert result == "Synthesis done"
    assert session.summary == "Synthesis done"
    # Messages should include role labels
    any_labeled = any(
        "[You]" in m["content"] or "[Xoul]" in m["content"] for m in captured_messages
    )
    assert any_labeled, "Synthesize should label turns with [You]/[Xoul]"


async def test_score_returns_json():
    engine = DebateEngine()
    session = DebateSession(
        id="1",
        topic="T",
        user_belief="B",
        user_side="pro",
    )

    async def fake_call(system, messages):
        return (
            'Some text\n{"conviction": 80, "fairness": 70, "depth": 90, "surprise": 60}'
        )

    engine._call = fake_call
    result = await engine.score(session)
    assert isinstance(result, dict)
    assert "conviction" in result
    assert result["conviction"] == 80


async def test_score_fallback_on_bad_json():
    engine = DebateEngine()

    async def fake_call(system, messages):
        return "Not a valid response at all"

    engine._call = fake_call
    result = await engine.score(
        DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    )
    assert result == {"conviction": 70, "fairness": 70, "depth": 70, "surprise": 70}


async def test_health_check_returns_false_when_ollama_down():
    engine = DebateEngine()
    # httpx client points to default which may not be up
    # We'll mock the client.get to raise
    engine.client.get = MagicMock(side_effect=Exception("Connection refused"))
    ok = await engine.health_check()
    assert ok is False


async def test_health_check_returns_true_when_ollama_up():
    engine = DebateEngine()
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"models": [{"name": "gemma4:26b"}]}
    engine.client.get = AsyncMock(return_value=fake_resp)
    ok = await engine.health_check()
    assert ok is True


async def test_ollama_connect_error_returns_user_friendly():
    engine = DebateEngine()
    import httpx as hx

    async def raise_connect_error(*a, **kw):
        raise hx.ConnectError("Connection refused")

    engine.client.post = raise_connect_error
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    result = await engine.respond(session, "test")
    assert "can't reach Ollama" in result or "Ollama" in result


async def test_ollama_404_model_not_found():
    engine = DebateEngine()
    fake_resp = MagicMock()
    fake_resp.status_code = 404
    fake_resp.text = "Model not found"
    engine.client.post = AsyncMock(return_value=fake_resp)
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    result = await engine.respond(session, "test")
    assert "not available" in result or "configuration" in result
    # Ensure internal details (model name) are NOT leaked to the user
    assert "gemma4" not in result


async def test_ollama_empty_response():
    engine = DebateEngine()
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"message": {"content": ""}}
    fake_resp.text = ""
    engine.client.post = AsyncMock(return_value=fake_resp)
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    result = await engine.respond(session, "test")
    assert "empty" in result.lower()
    assert "Ollama" in result


async def test_full_phase_flow():
    """Simulate INTRO -> DEFEND(3) -> REVERSE(3) -> SYNTHESIZE."""
    engine = DebateEngine()
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")

    async def fake_call(system, messages):
        return "OK"

    engine._call = fake_call

    # Round 1 — INTRO
    await engine.respond(session, "I believe free speech is absolute")
    await engine.auto_advance(session)
    assert session.phase == "defend"

    # Rounds 2-4 — DEFEND
    for i in range(3):
        await engine.respond(session, f"Point {i}")
        await engine.auto_advance(session)
    assert session.phase == "reverse", (
        f"Expected reverse after 3 defend rounds, got {session.phase}"
    )

    # Rounds 5-7 — REVERSE
    for i in range(3):
        await engine.respond(session, f"Counter {i}")
        await engine.auto_advance(session)
    assert session.phase == "synthesize", (
        f"Expected synthesize after 3 reverse rounds, got {session.phase}"
    )

    # SYNTHESIZE is terminal
    await engine.respond(session, "Final thoughts")
    await engine.auto_advance(session)
    assert session.phase == "synthesize", "SYNTHESIZE should not transition further"
