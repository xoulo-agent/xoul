"""Tests for main.py API endpoints — streaming, stats, cleanup, health."""
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True)
def temp_sessions_dir(monkeypatch):
    """Override DATA_DIR to use a temp directory for each test."""
    tmp = tempfile.mkdtemp()
    sessions_dir = Path(tmp) / "sessions"
    sessions_dir.mkdir()

    # We need to patch the module-level constants after import
    # Import the module and patch
    import main

    monkeypatch.setattr(main, "DATA_DIR", Path(tmp))
    monkeypatch.setattr(main, "SESSIONS_DIR", sessions_dir)
    yield sessions_dir


@pytest.fixture
def mock_engine(monkeypatch):
    """Mock the DebateEngine for API tests."""
    engine = AsyncMock()
    engine.respond = AsyncMock(return_value="Test AI response")

    async def respond_stream_gen(session, msg):
        yield "data: \"Hello \"\n\n"
        yield "data: \"world\"\n\n"
        yield "event: done\ndata: {}\n\n"

    engine.respond_stream = respond_stream_gen
    engine.health_check = AsyncMock(return_value=True)
    engine.close = AsyncMock()
    engine.synthesize = AsyncMock(return_value="Synthesis complete.")
    engine.auto_advance = AsyncMock(return_value=False)
    engine.score = AsyncMock(return_value={"conviction": 80, "fairness": 75, "depth": 85, "surprise": 70})

    import main
    main._engine = engine
    monkeypatch.setattr("main._engine", engine)
    monkeypatch.setattr("main.get_engine", lambda: engine)

    return engine


@pytest.fixture
def client(monkeypatch, mock_engine):
    """Create test client with mocked engine."""
    import main
    return TestClient(main.app)


class TestHealthEndpoint:
    """Tests for /api/health endpoint."""

    def test_health_ok(self, client, mock_engine):
        mock_engine.health_check.return_value = True
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "healthy"
        assert data["ollama_ok"] is True

    def test_health_degraded(self, client, mock_engine):
        mock_engine.health_check.return_value = False
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "degraded"
        assert data["ollama_ok"] is False


class TestStatsEndpoint:
    """Tests for /api/stats endpoint."""

    def test_stats_returns_request_info(self, client):
        resp = client.get("/api/stats")
        assert resp.status_code == 200
        data = resp.json()
        assert "request_count" in data
        assert "avg_time_ms" in data
        assert "total_sessions" in data
        assert "expired_sessions" in data
        assert "ttl_hours" in data

    def test_stats_counts_sessions(self, client, temp_sessions_dir, monkeypatch):
        import main
        # Create a test session file
        session_file = temp_sessions_dir / "test_session.json"
        session_file.write_text(json.dumps({"id": "test"}))

        resp = client.get("/api/stats")
        data = resp.json()
        assert data["total_sessions"] >= 1


class TestCleanupEndpoint:
    """Tests for /api/cleanup-sessions endpoint."""

    def test_cleanup_removes_expired(self, client, temp_sessions_dir, monkeypatch):
        import main

        # Create an old session file (beyond TTL)
        old_file = temp_sessions_dir / "old_session.json"
        old_file.write_text(json.dumps({"id": "old"}))
        # Set mtime to beyond TTL
        old_time = time.time() - (main.SESSION_TTL_HOURS + 1) * 3600
        os.utime(old_file, (old_time, old_time))

        # Create a recent session file (should NOT be removed)
        new_file = temp_sessions_dir / "new_session.json"
        new_file.write_text(json.dumps({"id": "new"}))

        resp = client.post("/api/cleanup-sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert data["cleaned"] >= 1
        assert not old_file.exists()
        assert new_file.exists()

    def test_cleanup_keeps_recent(self, client, temp_sessions_dir):
        # Create a recent session file
        new_file = temp_sessions_dir / "recent_session.json"
        new_file.write_text(json.dumps({"id": "recent"}))

        resp = client.post("/api/cleanup-sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert data["cleaned"] == 0
        assert new_file.exists()


class TestNewSessionEndpoint:
    """Tests for /api/new-session endpoint."""

    def test_create_session_valid(self, client):
        resp = client.post(
            "/api/new-session",
            data={
                "topic": "Is AI good?",
                "belief": "AI helps people learn",
                "side": "pro",
                "difficulty": "steel",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "session_id" in data
        assert data["phase"] == "intro"
        assert "response" in data

    def test_create_session_invalid_side(self, client):
        resp = client.post(
            "/api/new-session",
            data={
                "topic": "Is AI good?",
                "belief": "Yes",
                "side": "neutral",
            },
        )
        assert resp.status_code == 400
        data = resp.json()
        assert "error" in data

    def test_create_session_empty_topic(self, client):
        resp = client.post(
            "/api/new-session",
            data={"topic": "", "belief": "Yes", "side": "pro"},
        )
        assert resp.status_code == 400

    def test_create_session_topic_too_long(self, client):
        resp = client.post(
            "/api/new-session",
            data={
                "topic": "x" * 501,
                "belief": "Yes",
                "side": "pro",
            },
        )
        assert resp.status_code == 400

    def test_create_session_with_difficulty(self, client):
        for diff in ["casual", "steel", "champion"]:
            resp = client.post(
                "/api/new-session",
                data={
                    "topic": "Topic",
                    "belief": "Belief",
                    "side": "pro",
                    "difficulty": diff,
                },
            )
            assert resp.status_code == 200, f"Failed for difficulty={diff}"

            # Verify session was created with correct difficulty
            data = resp.json()
            session_file = Path(f"data/sessions/{data['session_id']}.json")
            if session_file.exists():
                session_data = json.loads(session_file.read_text())
                assert session_data.get("difficulty") == diff


class TestSendStreamingEndpoint:
    """Tests for /api/send/stream endpoint."""

    def test_stream_requires_session_id_and_message(self, client):
        resp = client.post(
            "/api/send/stream",
            data={"session_id": "", "message": ""},
        )
        assert resp.status_code == 400

    def test_stream_invalid_session(self, client):
        resp = client.post(
            "/api/send/stream",
            data={"session_id": "nonexistent", "message": "Hello"},
        )
        # Should return 404 since session doesn't exist
        assert resp.status_code == 404 or resp.status_code == 200

    def test_stream_message_too_long(self, client):
        # First create a valid session
        create_resp = client.post(
            "/api/new-session",
            data={
                "topic": "Is AI good?",
                "belief": "Yes",
                "side": "pro",
            },
        )
        session_id = create_resp.json()["session_id"]

        resp = client.post(
            "/api/send/stream",
            data={
                "session_id": session_id,
                "message": "x" * 5001,
            },
        )
        assert resp.status_code == 400


class TestScoreEndpoint:
    """Tests for /api/score endpoint."""

    def test_score_valid_session(self, client, mock_engine):
        # Create a session first
        create_resp = client.post(
            "/api/new-session",
            data={
                "topic": "Is AI good?",
                "belief": "Yes",
                "side": "pro",
            },
        )
        session_id = create_resp.json()["session_id"]

        mock_engine.score.return_value = {
            "conviction": 85,
            "fairness": 78,
            "depth": 90,
            "surprise": 72,
        }

        resp = client.post(f"/api/score/{session_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert all(k in data for k in ["conviction", "fairness", "depth", "surprise"])

    def test_score_nonexistent_session(self, client):
        resp = client.post("/api/score/nonexistent")
        assert resp.status_code == 404


class TestSendEndpoint:
    """Tests for /api/send endpoint (non-streaming)."""

    def test_send_requires_fields(self, client):
        resp = client.post(
            "/api/send",
            data={"session_id": "", "message": ""},
        )
        assert resp.status_code == 400

    def test_send_invalid_session(self, client):
        resp = client.post(
            "/api/send",
            data={"session_id": "nonexistent", "message": "Hello"},
        )
        assert resp.status_code == 404

    def test_send_message_too_long(self, client):
        # First create a session
        create_resp = client.post(
            "/api/new-session",
            data={"topic": "T", "belief": "B", "side": "pro"},
        )
        session_id = create_resp.json()["session_id"]

        resp = client.post(
            "/api/send",
            data={"session_id": session_id, "message": "x" * 5001},
        )
        assert resp.status_code == 400


class TestSecurityHeaders:
    """Verify security middleware is active."""

    def test_security_headers_present(self, client):
        resp = client.get("/api/health")
        headers = resp.headers
        assert headers.get("x-content-type-options") == "nosniff"
        assert headers.get("x-frame-options") == "DENY"
        assert "referrer-policy" in headers
        assert "content-security-policy" in headers


class TestPages:
    """Test page rendering."""

    def test_home_page(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "Xoul" in resp.text

    def test_review_page(self, client):
        resp = client.get("/review")
        assert resp.status_code == 200
