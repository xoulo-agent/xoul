# Xoul — The Argument Gym

> *Train your mind to think more clearly, disagree more kindly, and believe less dogmatically.*

## Mission

Xoul is an AI-powered debate training ground that makes people intellectually humbler and more empathetic by forcing them to confront their own blind spots — and then argue the other side.

**Core loop:**
1. **Choose a belief** — any controversial topic
2. **Defend it** against an elite AI opponent playing against you brilliantly
3. **Reverse roles** — you must now steelman the opposing view
4. **Synthesize** — what changed? what stayed the same? what did you learn?

## The Problem We Solve

People think they're open-minded but they live in epistemic bubbles. They've never actually heard a *good* argument against their beliefs — just a cartoon version designed to make them feel smarter for disagreeing.

**The science:**
- Intellectual humility correlates with empathy and reduced polarization
- Steelmanning (charitably representing opposing views) reduces affective polarization
- The gap between thought and examined thought is where growth happens

## Architecture

```
┌──────────────┐     ┌───────────────┐     ┌──────────────┐
│   Web UI     │────▶│  FastAPI      │────▶│  Ollama      │
│  (Jinja2)    │◀────│  (main.py)    │◀────│  (gemma4)    │
└──────────────┘     └───────────────┘     └──────────────┘
                        │
                        │ imports
                        ▼
                  ┌───────────────┐
                  │  engine/      │
                  │  debate.py    │
                  └───────────────┘

data/
  topics.py         20+ built-in debate topics
  sessions/         User debate history (JSON)
```

**Module breakdown:**
- `main.py` — FastAPI app, routes, session I/O, Jinja2 rendering
- `engine/debate.py` — Core debate engine: `DebateEngine`, `DebateSession`, `Phase`, `Turn`, system prompts, Ollama integration
- `data/topics.py` — Built-in topic database
- `tests/test_engine.py` — 20 tests covering phase transitions, serialization, error handling, scoring

## Constraints

- **Zero cost** — Ollama local inference, no API keys needed
- **Open source** — MIT license
- **Privacy-first** — all data stays local
- **No dogma** — Xoul doesn't tell you what to believe. It helps you examine what you believe
- **Charitable by default** — AI always steelmanns, never strawmanns

## Roadmap

### Phase 1: Core Engine (✅ Shipped)
- [x] Project scaffold
- [x] Debate engine with role reversal (4 phases: INTRO → DEFEND → REVERSE → SYNTHESIZE)
- [x] Web UI with chat interface
- [x] Built-in topics (20 topics across politics, science, ethics)
- [x] Post-debate synthesis and reflection
- [x] Docker support

### Phase 2: Growth
- [ ] Personality traits tracking (openness, humility, bias detection)
- [ ] Topic tree — related topics, depth progression
- [ ] Debate replay and review (basic /review page exists)
- [ ] Export/share summaries

### Phase 3: Community
- [ ] Leaderboard for "most changed mind"
- [ ] Topic submissions
- [ ] Debate transcription with argument mapping
- [ ] API for educators and institutions

## Tech Stack

- **Backend:** FastAPI + Ollama (gemma4:26b or gemma4:31b)
- **Frontend:** Jinja2 templates + vanilla JS
- **Storage:** JSON files for sessions and topics
- **Deployment:** Docker

## Running

### Direct (dev)
```bash
source .venv/bin/activate
uvicorn main:app --reload --port 8080
# Open http://localhost:8080
```

### Docker
```bash
docker build -t xoul .
docker run -p 8080:8080 --name xoul --network host xoul
# Open http://localhost:8080
```

**Requirements:** Ollama running locally with `gemma4:26b` or `gemma4:31b` loaded.

## Environment

| Variable | Default | Description |
|---|---|---|
| `OLLAMA_BASE` | `http://localhost:11434` | Ollama API endpoint |
| `XOUL_MODEL` | `gemma4:26b` | Model name for debate |

## Testing

```bash
source .venv/bin/activate
python -m pytest tests/ -v
```

## Why This Exists

Every time someone enters Xoul, they leave slightly less certain and slightly more curious. That's not a feature — it's the entire product.

If we make intellectual humility trainable and accessible, we make empathy scalable. Everything else that's broken in the world runs on the same bug: people who confuse confidence with correctness.

This fixes the bug.
