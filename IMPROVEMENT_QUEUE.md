# Xoul — Improvement Queue

Future enhancements organized by priority and domain.

---

## 🔥 High Priority

### 1. Multi-User Live Debates (WebSocket)
**What:** Real-time multiplayer debates where two users argue opposing sides while Xoul moderates.
**Why:** Transforms Xoul from solo practice into a social learning tool.
**Scope:**
- WebSocket connection layer per session
- Spectator mode for observation
- Moderator AI tracks argument quality for both sides
- Vote system for audiences

### 2. AI Moderation / Content Safety Layer
**What:** Filter or flag harmful, biased, or toxic content before it reaches users.
**Why:** Responsible deployment, especially if Xoul is public-facing.
**Scope:**
- Toxicity classifier or guardrail model
- PII detection in sessions
- Optional "safe mode" toggle
- Logging for moderation events

### 3. Export Sessions to PDF
**What:** One-click export of completed debates as formatted PDF.
**Why:** Users want shareable, permanent records of their growth.
**Scope:**
- Markdown-to-PDF conversion (pymupdf/marked)
- Styled templates with branding
- Include scoring breakdown and reflection

---

## ⚡ Medium Priority

### 4. Leaderboard System
**What:** Track and rank users by debate scores and improvement trajectory.
**Why:** Gamification drives retention and healthy competition.
**Scope:**
- Persistent user profiles (opt-in)
- Per-user score history with trend charts
- Weekly/monthly rankings
- Achievement badges (First Steel, Champion Mode, etc.)

### 5. Docker Health Check Probe
**What:** Proper `HEALTHCHECK` in Dockerfile and `healthcheck` in docker-compose.
**Why:** Orchestrators can detect unhealthy containers and restart automatically.
**Scope:**
- Dockerfile `HEALTHCHECK` directive
- docker-compose `healthcheck` config
- Liveness + readiness probes

### 6. Topic Discovery & Recommendations
**What:** AI-curated topic suggestions based on user interests, trending topics, or difficulty.
**Why:** Reduces friction for users who don't know what to debate about.
**Scope:**
- "Surprise me" button on home page
- Topic difficulty tagging
- Trending topics feed (optional RSS/News API)
- Topic history per user

### 7. Session Import/Share Links
**What:** Generate shareable URLs or import sessions via JSON export.
**Why:** Users want to revisit or discuss past debates with others.
**Scope:**
- Share link with session ID
- JSON export/import functionality
- Replay embed for sharing

---

## 💡 Stretch Goals

### 8. Voice Mode
**What:** Speech-to-text and text-to-speech for hands-free debate.
**Why:** Accessibility and a more conversational experience.
**Scope:**
- WebSpeech API or Whisper for speech input
- TTS for AI responses
- Mobile-responsive voice UI

### 9. Custom AI Personas
**What:** Users choose debate styles: Socratic, Devil's Advocate, Friendly Coach, Intellectual Adversary.
**Why:** Different learning styles, different outcomes.
**Scope:**
- Persona config with distinct system prompts
- Difficulty per persona
- Persona presets in frontend

### 10. Plugin Architecture
**What:** Extensible backend for third-party debate logic, scoring metrics, or output formats.
**Why:** Community-driven features without core code changes.
**Scope:**
- Plugin registration via entry points
- Score plugin interface
- Hook system for debate lifecycle
- Plugin marketplace concept

---

## 📋 Technical Debt

### 11. Migrate Away from File-Based Sessions
**What:** SQLite or PostgreSQL backend instead of JSON files on disk.
**Why:** Concurrency, queryability, durability, proper locking.
**Scope:**
- SQLAlchemy models
- Migration scripts
- Connection pooling
- Backup strategy

### 12. Request Rate Limiting
**What:** Protect against abuse and ensure fair resource use.
**Why:** Prevents Ollama overload from rapid-fire requests.
**Scope:**
- Per-IP and per-session rate limits
- Exponential backoff on errors
- Configurable limits via env vars

### 13. Structured Logging (JSON)
**What:** Machine-readable log output for observability pipelines.
**Why:** Proper logging enables monitoring, alerting, and debugging at scale.
**Scope:**
- Structlog or json-logger integration
- Correlation IDs per request
- Log levels configurable via env

### 14. Comprehensive Integration Tests
**What:** E2E tests that cover the full request lifecycle including LLM mocking.
**Why:** Regression safety for complex session flows.
**Scope:**
- Playwright or pytest-asyncio integration
- Mock Ollama with realistic responses
- Smoke tests for streaming + non-streaming paths

---

*Last updated: 2026-06-20*  
*Maintained by: GSTACK Engineering Team*
