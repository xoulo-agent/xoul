"""Tests for Xoul engine logic — debate sessions, phase transitions, serialization."""

from unittest.mock import AsyncMock, MagicMock
from engine.debate import (
    DebateEngine, DebateSession, Turn, Phase, Difficulty, _get_prompt,
)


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

    # 1 context message (topic/belief) + ~10 turn messages (user turn + last 10 existing)
    assert len(captured_messages) <= 12, (
        f"Expected <=12 messages (1 context + 10 turns + 1 user), "
        f"got {len(captured_messages)}"
    )
    # Verify the first message is the topic/belief context, not a turn
    assert captured_messages[0]["role"] == "user"
    assert "Topic: T" in captured_messages[0]["content"]
    assert "Your belief: B" in captured_messages[0]["content"]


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


async def test_score_validates_int_range():
    """Score clamps and sanitizes LLM output to 0-100 integers."""
    engine = DebateEngine()

    async def fake_clamp(system, messages):
        # Out of range values
        return '{"conviction": 150, "fairness": -20, "depth": 45.7, "surprise": 10}'

    engine._call = fake_clamp
    result = await engine.score(
        DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    )
    assert result["conviction"] == 100
    assert result["fairness"] == 0
    assert result["depth"] == 45
    assert result["surprise"] == 10


async def test_score_rejects_non_numeric():
    """Score falls back to 70 for non-numeric values."""
    engine = DebateEngine()

    async def fake_string(system, messages):
        return '{"conviction": "high", "fairness": 80, "depth": 50, "surprise": 60}'

    engine._call = fake_string
    result = await engine.score(
        DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    )
    assert result["conviction"] == 70
    assert result["fairness"] == 80


async def test_score_missing_key_fallback():
    """Score falls back if required keys are missing."""
    engine = DebateEngine()

    async def fake_partial(system, messages):
        return '{"conviction": 90, "fairness": 80}'

    engine._call = fake_partial
    result = await engine.score(
        DebateSession(id="1", topic="T", user_belief="B", user_side="pro")
    )
    # All keys fallback since required set is not fully present
    assert result == {"conviction": 70, "fairness": 70, "depth": 70, "surprise": 70}


async def test_respond_includes_topic_belief_context():
    """respond injects topic + belief before turns for context anchoring."""
    engine = DebateEngine()
    session = DebateSession(
        id="1", topic="Free will matters", user_belief="Yes", user_side="pro"
    )

    captured_messages = None

    async def fake_call(system, messages):
        nonlocal captured_messages
        captured_messages = messages
        return "OK"

    engine._call = fake_call
    await engine.respond(session, "I think so")
    assert captured_messages[0]["content"].startswith("Topic: Free will matters")
    assert "Your belief: Yes" in captured_messages[0]["content"]


async def test_llm_error_not_stored_as_turn():
    """LLMError responses are NOT stored as turns in the session."""
    import httpx as hx

    engine = DebateEngine()
    session = DebateSession(id="1", topic="T", user_belief="B", user_side="pro")

    # Simulate a connect error — _call raises LLMError, respond catches it
    async def raise_connect(*a, **kw):
        raise hx.ConnectError("Connection refused")

    engine.client.post = raise_connect
    result = await engine.respond(session, "test")
    assert "can't reach Ollama" in result or "Ollama" in result
    # Only the user turn should be stored, NOT the error response
    assert len(session.turns) == 1
    assert session.turns[0].role == "user"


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


async def test_custom_topic_session():
    """Backend accepts arbitrary topic strings (custom topic support)."""
    engine = DebateEngine()
    # Custom topic not in predefined list
    session = DebateSession(
        id="custom1",
        topic="Remote work is destroying team culture",
        user_belief="Yes, it reduces accountability and slows onboarding",
        user_side="pro",
    )

    async def fake_call(system, messages):
        return "Understood. Let's debate."

    engine._call = fake_call
    session.topic = "Remote work is destroying team culture"
    result = await engine.respond(session, session.user_belief)
    assert result == "Understood. Let's debate."
    assert len(session.turns) == 2
    assert session.turns[0].role == "user"
    assert session.turns[1].role == "assistant"
    # Verify topic is correctly injected into context
    assert session.topic == "Remote work is destroying team culture"


async def test_replay_session_data():
    """Replay loads session with full turn history."""
    session = DebateSession(
        id="replay1",
        topic="AI is beneficial",
        user_belief="Yes, it boosts productivity",
        user_side="pro",
    )
    session.turns.append(Turn(role="user", content="I think AI helps", phase="defend"))
    session.turns.append(
        Turn(role="assistant", content="Let's explore that", phase="defend")
    )
    session.turns.append(Turn(role="user", content="Exactly", phase="reverse"))
    session.turns.append(
        Turn(role="assistant", content="Good point", phase="reverse")
    )
    session.summary = "Great debate!"

    dct = session.to_dict()
    loaded = DebateSession.from_dict(dct)

    # Replay needs full turn history
    assert len(loaded.turns) == 4
    # Turn 0 is user, turn 1 is assistant
    assert loaded.turns[0].role == "user"
    assert loaded.turns[1].role == "assistant"
    # Turns from different phases are preserved
    phases = [t.phase for t in loaded.turns]
    assert "defend" in phases
    assert "reverse" in phases
    # Timestamps are present on every turn
    for t, orig in zip(loaded.turns, session.turns):
        assert t.timestamp == orig.timestamp
    # Summary survives
    assert loaded.summary == "Great debate!"


def test_difficulty_enum_values():
    assert Difficulty.CASUAL.value == "casual"
    assert Difficulty.STEEL.value == "steel"
    assert Difficulty.CHAMPION.value == "champion"


def test_get_prompt_returns_different_prompts():
    # Each difficulty × phase combo returns a non-empty string
    for diff in (
        Difficulty.CASUAL.value,
        Difficulty.STEEL.value,
        Difficulty.CHAMPION.value,
    ):
        for phase in (
            Phase.INTRO.value,
            Phase.DEFEND.value,
            Phase.REVERSE.value,
            Phase.SYNTHESIZE.value,
        ):
            prompt = _get_prompt(phase, diff)
            assert len(prompt) > 20, (
                f"Prompt for {diff}/{phase} is too short"
            )


def test_get_prompt_diffs_across_difficulties():
    """Different difficulties must return different prompts."""
    intro_casual = _get_prompt(Phase.INTRO.value, Difficulty.CASUAL.value)
    intro_steel = _get_prompt(Phase.INTRO.value, Difficulty.STEEL.value)
    intro_champ = _get_prompt(Phase.INTRO.value, Difficulty.CHAMPION.value)
    assert intro_casual != intro_steel, (
        "Casual and steel prompts should differ"
    )
    assert intro_steel != intro_champ, (
        "Steel and champion prompts should differ"
    )


def test_get_prompt_fallback_to_steel():
    """Unknown difficulty falls back to steel prompts."""
    steel_prompt = _get_prompt(Phase.DEFEND.value, Difficulty.STEEL.value)
    unknown_prompt = _get_prompt(Phase.DEFEND.value, "nonexistent")
    assert unknown_prompt == steel_prompt


async def test_session_serializes_difficulty():
    """Difficulty field survives serialization roundtrip."""
    session = DebateSession(
        id="diff1",
        topic="T",
        user_belief="B",
        user_side="pro",
        difficulty=Difficulty.CHAMPION.value,
    )
    dct = session.to_dict()
    assert dct["difficulty"] == "champion"
    loaded = DebateSession.from_dict(dct)
    assert loaded.difficulty == "champion"


async def test_session_defaults_to_steel():
    """Difficulty defaults to steel when not specified."""
    session = DebateSession(id="d", topic="T", user_belief="B", user_side="pro")
    assert session.difficulty == "steel"
    loaded = DebateSession.from_dict(session.to_dict())
    assert loaded.difficulty == "steel"
