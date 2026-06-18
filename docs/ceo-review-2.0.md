# Xoul 2.0 — CEO Strategic Review

**Scope Mode:** Selective (maximum needle-move, minimum effort)
**Framework:** YC Office Hours (6 forcing questions)
**Date:** 2026-06-18

---

## Context Snapshot

| Metric | Value |
|---|---|
| LOC | ~1,108 |
| Tests | 25 |
| Topics | 20 hardcoded |
| Phases | 4 (INTRO → DEFEND×3 → REVERSE×3 → SYNTHESIZE) |
| Session storage | JSON files on disk (turns already persisted) |
| Backend | FastAPI + Ollama (gemma4:26b) |
| Frontend | Jinja2 templates + vanilla JS |
| Review page | Exists, shows session list only (no turn replay) |

---

## YC Office Hours — 6 Forcing Questions per Feature

### 1. Custom Topic Input

**Q1: What problem does this solve?**
Users can't debate topics that matter to *them*. The 20 curated topics are great for discovering intellectual blind spots, but the #1 friction point is arriving at Xoul thinking "I want to debate whether remote work is killing productivity" and finding it's not on the list. This is a demand-reality problem: the product currently gates the core experience behind a pre-approved menu.

**Q2: Who is the first customer?**
The power user who comes back daily — the person who's already debated 5+ topics and is now asking "can I bring my own?" They're the ones converting from novelty to habit.

**Q3: What's the status quo?**
Users are stuck with the 20 topics. The belief textarea is editable, but the topic selector is a locked `<select>` dropdown. The backend already accepts arbitrary topic strings — the constraint is purely frontend.

**Q4: Build cost**
**Low (2/10).** The `/api/new-session` endpoint already accepts `topic: str = Form(...)`. The `create_session()` function just stores whatever string it receives. Changes needed:
- Add a text input to `home.html` alongside the dropdown
- Wire JS to use custom input when populated, fallback to dropdown selection
- ~15 lines of HTML/JS

**Q5: What would observation tell us?**
After shipping this, we'd see if users bring controversial personal beliefs (higher engagement) or trivial ones (lower quality debates). The data would tell us Xoul's audience is exploratory (stays within topics) or opinionated (brings their own).

**Q6: Future-fit?**
Essential for Phase 3 "Topic submissions" roadmap item. Custom topics are the prerequisite for community-generated content. Without this, Xoul is a closed demo, not a platform.

---

### 2. Debate Replay

**Q1: What problem does this solve?**
After a debate, users can see a list of past sessions on /review but can't see *what actually happened*. The turns are stored in JSON on disk (confirmed in `DebateSession.turns`), but the review page only shows topic + phase badge. Users lose the intellectual work they just did.

**Q2: Who is the first customer?**
The reflective learner — someone who finished a debate, read the synthesis, and thought "I want to come back to that argument." They're the ones who value the process, not just the conclusion.

**Q3: What's the status quo?**
The session JSON on disk contains the full turn-by-turn transcript with timestamps, roles, and phases. The `/review` page lists sessions but doesn't render the conversation. The `/debate/{id}` route loads a session but only if it's currently active — there's no replay mode.

**Q4: Build cost**
**Medium (4/10).** Data is already persisted. Need to:
- Add a "Replay" button/link on the review page cards
- Either enhance `/debate/{id}` with a read-only replay mode, or create a `/replay/{id}` route
- Render turns grouped by phase with user/assistant distinction
- ~40-60 lines (template + route enhancement)

**Q5: What would observation tell us?**
Replay rate = retention signal. If users come back to re-read debates, the synthesis is valuable enough to revisit. If they never replay, the experience is "consume and discard" — a weaker product.

**Q6: Future-fit?**
Directly supports the roadmap item "Debate replay and review." Also prerequisite for "Debate transcription with argument mapping" in Phase 3.

---

### 3. Difficulty Scaling

**Q1: What problem does this solve?**
One-size-fits-all AI opponent. A philosophy PhD and a high school student get the same prompt temperature and argument complexity. Beginners feel attacked; experts feel bored.

**Q2: Who is the first customer?**
Nobody in the current zero-user state. This is a retention feature for an existing user base, not an acquisition feature for getting users in the door.

**Q3: What's the status quo?**
Single system prompt per phase. Temperature is hardcoded at 0.7. No concept of user skill level or opponent calibration.

**Q4: Build cost**
**High (7/10).** Difficulty is deceptively complex:
- Need to define what "difficulty" means procedurally (3+ distinct prompt variants per phase?)
- Need a UI for selecting level on the home page
- Need to persist difficulty preference in the session
- Need to calibrate 3 difficulty tiers so they actually feel different (not just word choice)
- Need to test that "casual" mode doesn't produce strawman arguments (violates core mission)
- Engine-level refactoring in `SYSTEM_PROMPTS` dict → `SYSTEM_PROMPTS[difficulty][phase]`
- ~80-120 lines + iterative tuning

**Q5: What would observation tell us?**
Which difficulty level gets picked most. If everyone picks "champion," the feature is theater. If they distribute, there's genuine differentiation needed.

**Q6: Future-fit?**
Supports "Personality traits tracking" in Phase 2. But difficulty scaling without user data is a guess — you don't know who needs casual vs. champion until you've seen them debate.

---

### 4. Reflection Export

**Q1: What problem does this solve?**
Users can't share their post-debate synthesis or score with anyone. The intellectual work happens in a local silo — no external validation, no social proof, no way to say "look what I learned."

**Q2: Who is the first customer?**
The evangelist — someone who had a genuinely transformative debate and wants to show a friend. But in a privacy-first, localhost app, "sharing" is philosophically at odds with the product.

**Q3: What's the status quo?**
The synthesis text is stored in `session.summary`. The scoring API returns 4 scores. Neither is exportable. PDF/image generation requires a new dependency.

**Q4: Build cost**
**Medium-High (6/10).** Options:
- PDF: requires WeasyPrint or ReportLab dependency + HTML template + endpoint
- Image: requires Pillow or html2canvas + canvas rendering + endpoint
- Shareable link: would require a URL shortener or encoded state — breaks privacy-first principle
- ~60-80 lines + dependency + testing

**Q5: What would observation tell us?**
Whether users actually export. In a local app, export is the *only* way content leaves the system — but the mission says "privacy-first, zero cost." Export that produces shareable links undermines the privacy model.

**Q6: Future-fit?**
Tension with the product's identity. "No dogma" and "privacy-first" mean the product is deliberately personal and private. Forcing exportability into a private tool creates category confusion.

---

## Scoring Matrix (1-10)

| Feature | Impact<br>(user value) | Retention<br>(comes back) | Build Cost<br>(1=trivial) | Strategic Fit<br>(mission) | **Weighted Score** |
|---|---|---|---|---|---|
| **1. Custom Topic Input** | 9 | 8 | 2 | 9 | **8.5** |
| **4. Reflection Export** | 6 | 5 | 6 | 5 | **5.5** |
| **2. Debate Replay** | 7 | 7 | 4 | 8 | **6.5** |
| **3. Difficulty Scaling** | 6 | 6 | 7 | 6 | **6.3** |

*Weighted Score = (Impact + Retention + (11 - BuildCost) + StrategicFit) / 4*

---

## Final Ranking

| Rank | Feature | Verdict |
|---|---|---|
| **🥇 #1** | **Custom Topic Input** | **MUST BUILD NOW** — 15 lines, unlocks the entire product |
| **#2** | **Debate Replay** | Build next — data is already there, just needs rendering |
| **#3** | **Difficulty Scaling** | Defer until you have user data to calibrate against |
| **#4** | **Reflection Export** | Park — philosophically misaligned with privacy-first mission |

---

## #1 Recommendation: Custom Topic Input

### Why This Wins (Selective Scope Mode)

**The bottleneck argument:** Right now Xoul is a vending machine — you can only get what's pre-loaded. Custom topics turn it into a kitchen where users cook what they want. That single change transforms Xoul from "a debate demo with 20 topics" into "a personal intellectual sparring platform."

**The leverage argument:** 15 lines of frontend code → infinite topic space. This is the highest ratio of code-changed to value-unlocked of any candidate.

**The platform argument:** Without custom topics, every Phase 2 and Phase 3 roadmap item is constrained. Community submissions? Need custom topics first. Personality tracking? Need diverse topics to measure reactions. It's the foundation, not a feature.

**The selectivity argument:** The other candidates are all "better ways to use the existing 20 topics." Custom topics is the only one that *multiplies* the topic space by infinity. One line of code → 20 → ∞.

### Must Build vs. Nice to Have

- **Custom Topic Input** → MUST BUILD NOW. The current product is functionally capped at 20 debates before it becomes a catalog app.
- **Debate Replay** → Build in Sprint 2. Low hanging fruit after the frontend touch from #1.
- **Difficulty Scaling** → Defer to Phase 3. Requires user behavior data to calibrate meaningfully.
- **Reflection Export** → Park. Revisit only if/when the community feature demands shareability.

---

## Implementation Sketch: Custom Topic Input

Add a text input to `templates/home.html` below the dropdown select, labeled "Or bring your own battle." Wire JavaScript so that when this field has content, it overrides the dropdown selection for the `topic` field in the FormData. On the belief textarea, if a custom topic is entered, clear the pre-filled belief placeholder and let the user write their own belief. The backend requires zero changes — `main.py` already accepts arbitrary topic strings via `Form(...)` and `create_session()` stores whatever it receives. Add one test: POST `/api/new-session` with a topic not in the predefined list, verify the session is created with that custom topic. Estimated: 30 minutes, 15-20 lines of HTML/JS, 1 new test.
