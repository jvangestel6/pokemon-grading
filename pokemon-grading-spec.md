# Pokémon Card Grading Pipeline — Specification

A two-agent vision pipeline that estimates the probability a Pokémon card photo would receive **PSA 10** and **ACE 10** grades, grounded in the official PSA and ACE grading frameworks via RAG, with a reviewer agent whose explicit job is to catch known failure modes.

---

## 1. Goals & non-goals

**Goals**
- Given one or more photos of a single card, output calibrated probabilities for PSA 10 and ACE 10.
- Refuse (or visibly downgrade confidence) when image quality is insufficient to grade.
- Never go off-topic: all reasoning must be traceable to the retrieved PSA/ACE rubric.
- Be runnable locally on a Mac with a browser-based UI.
- Every appraisal — successful or refused — is persisted for later review and for eval replay.
- A versioned eval harness (10 PSA 10 + 10 ACE 10 reference cards) gates any change to prompts, models, or the RAG corpus.

**Non-goals**
- Not a replacement for human grading — output is probabilistic, advisory.
- No marketplace integration (e.g. eBay scraping). Images are user-supplied.
- No multi-card detection in a single photo (one card per submission).

---

## 2. User flow

1. User opens the local web app in a browser (e.g. `http://localhost:7777`).
2. User drags one or more photos of a single card onto the drop zone (front, back, optional angled shots).
3. App stores images and creates a `submission` record.
4. **Proposer** agent runs: returns structured appraisal + grade probabilities + image-quality assessment.
5. Proposer output is stored as an `appraisal` row with `role = proposer`.
6. **Reviewer** agent runs against the same images + the proposer output + the same RAG context.
7. Reviewer outputs a verdict: `accept`, `tweak`, or `discount`, plus corrected probabilities and reasoning.
8. Final probabilities (after reviewer adjustment) are written to `final_grade` and shown to the user.
9. The submission, both agent outputs, retrieved RAG snippets, and final grade are visible in the web UI history view.

---

## 3. Architecture

```mermaid
flowchart TD
    U[User drops card images] --> WEB[Local web app]
    WEB --> SUB[(submissions table)]
    WEB --> IMG[Image store on disk]

    SUB --> P[Agent 1: Proposer<br/>Claude vision model]
    RAG[(RAG corpus:<br/>PSA + ACE rubrics)] -->|retrieve top-k| P
    IMG --> P

    P --> A1[(appraisals table:<br/>role=proposer)]

    A1 --> R[Agent 2: Reviewer<br/>Claude vision model]
    IMG --> R
    RAG -->|retrieve top-k| R
    FAILMODES[Failure-mode checklist] --> R

    R --> A2[(appraisals table:<br/>role=reviewer)]
    A2 --> FG[(final_grades table)]
    FG --> WEB

    WEB --> HIST[History / detail view]

    subgraph eval[Eval harness]
        REF[20 reference cards<br/>10 PSA 10 + 10 ACE 10]
        REF --> RUNNER[Eval runner]
        RUNNER --> P
        RUNNER --> METRICS[(eval_runs table)]
        METRICS --> REPORT[HTML report]
    end
```

> The Mermaid source above lives at `docs/architecture.md` in the repo and is the **single source of truth** for the diagram. Any architectural change must update this file in the same PR.

---

## 4. Components

### 4.1 Proposer agent (Agent 1)

**Role.** Perform a full appraisal of the card from the supplied images, strictly using the retrieved PSA/ACE rubric excerpts. Estimate PSA 10 and ACE 10 probability, and self-assess image quality.

**Inputs**
- All submitted images (base64 or file references, depending on SDK).
- Top-k retrieved rubric snippets for PSA and ACE (k≈4 each).
- Structured output schema (see below).

**Output schema (strict JSON)**
```json
{
  "image_quality": {
    "overall": "sufficient | borderline | insufficient",
    "issues": ["blurry_back", "glare_top_right", "missing_back_photo"],
    "sufficient_for_grading": true
  },
  "per_criterion": {
    "centering":  { "score": 9.5, "evidence": "...", "rubric_ref": "PSA-centering-1" },
    "corners":    { "score": 9.0, "evidence": "...", "rubric_ref": "PSA-corners-2" },
    "edges":      { "score": 9.0, "evidence": "...", "rubric_ref": "PSA-edges-1" },
    "surface":    { "score": 8.5, "evidence": "...", "rubric_ref": "PSA-surface-3" }
  },
  "psa_10_probability": 0.42,
  "ace_10_probability": 0.18,
  "overall_confidence": "low | medium | high",
  "reasoning": "free text, must cite rubric_ref values"
}
```

**Hard rules in the system prompt**
- If `image_quality.sufficient_for_grading` is `false`, both probabilities **must** be `null` and `overall_confidence` must be `low`.
- Every claim in `reasoning` must reference a `rubric_ref` from the retrieved snippets. Claims not grounded in retrieved text are forbidden.
- Do not invent rubric criteria. Only use the four PSA pillars (centering, corners, edges, surface) and the ACE equivalents.

---

### 4.2 Reviewer agent (Agent 2)

**Role.** Audit the proposer's output for the three known failure modes and either accept, tweak, or discount.

**Inputs**
- Same images.
- Proposer's full output.
- Same RAG snippets (re-retrieved, not passed through, so the reviewer's grounding is independent).
- Explicit failure-mode checklist (below).

**Failure-mode checklist** (the reviewer must answer each)
1. **Image-quality hallucination.** Did the proposer assign concrete per-criterion scores despite images being too blurry, dark, glared, or incomplete to support them?
2. **False-confidence grading.** Did the proposer report `high` confidence on a probability below 0.5, or assign a probability above 0.8 without rubric evidence covering all four pillars?
3. **Process violation.** Did the proposer skip a pillar, invent a criterion, cite a `rubric_ref` not present in retrieved snippets, or contradict its own evidence?

**Output schema**
```json
{
  "verdict": "accept | tweak | discount",
  "failure_modes_detected": ["image_quality_hallucination"],
  "corrected": {
    "psa_10_probability": 0.0,
    "ace_10_probability": 0.0,
    "overall_confidence": "low",
    "reason": "Back of card not provided; centering cannot be verified."
  },
  "notes": "free text"
}
```

**Verdict semantics**
- `accept` — proposer output stands; `corrected` mirrors proposer values.
- `tweak` — minor adjustment to probabilities or confidence; reviewer fills `corrected`.
- `discount` — appraisal is unreliable; probabilities set to `null`, status surfaced to user as "Cannot grade — see notes".

---

### 4.3 RAG corpus

**Sources** (the friend must acquire these legitimately — links may move; treat as a starting point):
- PSA grading standards — the official PSA grading scale and per-criterion descriptions for centering, corners, edges, surface.
- ACE (Authentic Card Evaluations) grading standards — official ACE rubric.
- Any official addenda for modern Pokémon (e.g. holofoil scratch tolerances).

**Pre-processing**
- Split each document into chunks of ~300–500 tokens by heading/sub-heading.
- Tag each chunk with `{rubric: "PSA"|"ACE", pillar: "centering"|"corners"|"edges"|"surface"|"overall", rubric_ref: "stable-id"}`.
- Embed with any modern embedding model (e.g. OpenAI `text-embedding-3-small`, Voyage, or local `bge-small`). Choice is not load-bearing — swap freely.

**Retrieval**
- Per agent call, retrieve top-4 chunks per rubric (PSA + ACE = 8 total).
- Query construction: a concatenation of `"centering corners edges surface Pokémon card"` plus any image-quality-derived terms (e.g. `"holofoil scratch"` if proposer flagged a holo).
- Persist retrieved chunk IDs alongside each appraisal so eval failures are debuggable.

**Hard rule.** The system prompt for both agents includes: *"You may only reason about grading criteria that appear verbatim in the retrieved rubric snippets below. If a concept isn't in the snippets, it doesn't exist for the purposes of this appraisal."*

---

### 4.4 Storage (SQLite)

```sql
CREATE TABLE submissions (
  id TEXT PRIMARY KEY,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  card_name TEXT,
  set_name TEXT,
  notes TEXT
);

CREATE TABLE images (
  id TEXT PRIMARY KEY,
  submission_id TEXT REFERENCES submissions(id),
  path TEXT NOT NULL,
  role TEXT,  -- 'front' | 'back' | 'angled' | 'unspecified'
  width INT, height INT, bytes INT
);

CREATE TABLE appraisals (
  id TEXT PRIMARY KEY,
  submission_id TEXT REFERENCES submissions(id),
  role TEXT NOT NULL,  -- 'proposer' | 'reviewer'
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  rag_chunk_ids TEXT,  -- JSON array
  raw_response TEXT,   -- full JSON
  psa_10_probability REAL,
  ace_10_probability REAL,
  confidence TEXT,
  image_quality TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE final_grades (
  submission_id TEXT PRIMARY KEY REFERENCES submissions(id),
  status TEXT NOT NULL,  -- 'graded' | 'cannot_grade'
  psa_10_probability REAL,
  ace_10_probability REAL,
  reviewer_verdict TEXT,
  failure_modes TEXT,    -- JSON array
  notes TEXT
);

CREATE TABLE eval_runs (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,           -- groups one full harness execution
  reference_card_id TEXT NOT NULL,
  expected_psa_10 INT,            -- 1 if true PSA 10
  expected_ace_10 INT,
  predicted_psa_10 REAL,
  predicted_ace_10 REAL,
  failure_modes_detected TEXT,
  brier_psa REAL,
  brier_ace REAL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

---

### 4.5 Local web app

- Single binary or single-process server bound to `localhost`.
- **Drop zone** for new submissions.
- **Live progress** view (proposer running → reviewer running → done).
- **Result card** showing final probabilities, reviewer verdict, and reasoning.
- **History list** of all past submissions, filterable by status (`graded` / `cannot_grade`) and reviewer verdict.
- **Detail view** per submission: original images, both agent outputs side by side, retrieved RAG snippets, final grade.
- **Eval dashboard** at `/eval` showing latest harness run with per-metric trend over time.

No auth needed — local-only.

---

## 5. Failure modes & mitigations

| # | Failure mode | Where it's caught | How |
|---|---|---|---|
| 1 | Hallucinated grade despite poor image quality | Proposer (self-check) + Reviewer (audit) | Proposer's schema forces `sufficient_for_grading` boolean; if false, probabilities are nulled. Reviewer re-checks. |
| 2 | High confidence on low probability, or high probability without full-pillar evidence | Reviewer | Explicit checklist item; reviewer downgrades to `tweak` or `discount`. |
| 3 | Process violation (skipped pillar, invented criterion, off-rubric reasoning) | Reviewer | Checklist item; reviewer enforces that every claim cites a retrieved `rubric_ref`. |
| 4 | Off-topic reasoning (model drift away from grading) | RAG grounding rule | Both agents constrained: "You may only reason about criteria present in retrieved snippets." |
| 5 | Silent regression after a prompt or model change | Eval harness | Runs on every change; PR cannot merge if calibration or failure-catch rates regress beyond threshold. |

---

## 6. Eval harness

**Reference set.** Twenty cards with known true grades:
- 10 cards known to have received PSA 10 (provide both the raw photo and the slabbed cert).
- 10 cards known to have received ACE 10.
- Plus a small **negative set** of 5–10 lower-grade cards (e.g. PSA 7, ACE 8) — required to measure false-positive rate. *Recommend extending the spec to include these even though the brief specified 20.*

For each reference card, store: `card_id`, raw images, true PSA grade, true ACE grade, source/cert link.

**Metrics**
- **Brier score** for PSA 10 probability and ACE 10 probability (lower = better calibration).
- **Hallucination catch rate** = fraction of deliberately blurred/incomplete submissions where the pipeline correctly returned `cannot_grade`. Build this subset by intentionally degrading 5 of the 20 reference images.
- **Reviewer save rate** = fraction of proposer failures (per the three failure modes) that the reviewer corrected to the right verdict.
- **False-confidence rate** = fraction of `high` confidence outputs whose true grade differed from the predicted modal grade.
- **Top-line accuracy** = fraction of cards where the assigned probability for the true grade was the highest among all candidate grades.

**Runner**
- `eval/run.py` (or equivalent) loads the reference set, runs the full proposer + reviewer pipeline against each card, writes rows to `eval_runs`, and emits an HTML report (`eval/reports/<run_id>.html`).
- Reports must be diffable across runs — keep deterministic ordering.

**Gating**
- Treat the harness like a test suite. After **any** change to:
  - agent system prompts,
  - output schemas,
  - the model used,
  - RAG chunking, embedding model, or `k`,
  - the rubric corpus,
  ...re-run the harness. A PR cannot land if Brier worsens beyond a configurable delta (e.g. 0.05) or if hallucination catch rate drops.

---

## 7. Repository layout

```
pokemon-grading/
├── README.md
├── docs/
│   └── architecture.md            # the Mermaid diagram lives here, single source of truth
├── agents/
│   ├── proposer.<ext>             # prompt + invocation
│   └── reviewer.<ext>
├── prompts/
│   ├── proposer.system.md         # versioned prompt text
│   ├── reviewer.system.md
│   └── VERSIONS.md                # changelog of prompt versions
├── rag/
│   ├── corpus/                    # PSA + ACE source documents
│   ├── chunks.jsonl
│   └── index/                     # vector index files
├── app/
│   ├── server.<ext>               # local web server
│   └── ui/                        # frontend assets
├── db/
│   ├── schema.sql
│   └── migrations/
├── eval/
│   ├── reference/                 # 20+ cards, JSON manifest + images
│   ├── run.<ext>
│   └── reports/
└── scripts/
    └── ingest_rubric.<ext>        # rebuilds the RAG index from corpus/
```

---

## 8. Implementation phases

1. **Phase 1 — single-agent baseline.** Proposer only, no reviewer, no RAG. Hard-code one PSA rubric summary in the system prompt. Build the web drop zone and SQLite persistence. Get end-to-end image → JSON → DB → UI working.
2. **Phase 2 — RAG.** Ingest PSA + ACE corpora, swap hardcoded rubric for retrieved snippets. Add `rag_chunk_ids` to appraisals.
3. **Phase 3 — reviewer agent.** Add reviewer with failure-mode checklist. UI shows both agent outputs and final reconciled grade.
4. **Phase 4 — eval harness.** Build reference set, eval runner, HTML reports. Start tracking metrics in `eval_runs`.
5. **Phase 5 — gating.** Wire eval into the developer loop (Makefile target, pre-merge check, etc.). Set regression thresholds.
6. **Phase 6 — hardening.** Add the negative reference set, deliberately degraded images, and any failure modes discovered in real use.

---

## 9. Open questions for the implementer

- **Model choice.** Anthropic Claude with vision is the obvious fit (Sonnet for cost, Opus for hardest cases). Both agents can use the same model initially; consider an asymmetric setup (cheaper proposer, stronger reviewer) once eval baselines exist.
- **Embedding model.** Any modern embedding model works; the rubric is small enough that a local model (e.g. `bge-small`) avoids a second API dependency.
- **Should the reviewer ever see the proposer's reasoning, or only its scores?** Default in this spec: yes, sees everything. An alternative is a blind reviewer (sees only images + RAG) followed by a reconciliation step — worth A/B-ing via the eval harness.
- **Multi-image handling.** This spec assumes one card, multiple photos. If the friend wants bulk eBay listing ingestion later, add an upstream segmentation step rather than complicating the agent prompts.
- **Acquiring the rubric corpus.** PSA and ACE publish grading standards on their official sites; download the canonical PDFs/pages and check provenance into `rag/corpus/` with a `SOURCES.md` noting URL + retrieval date.

---

## 10. Definition of done (v1)

- Drag-and-drop submission works end-to-end with both agents and RAG.
- 20-card reference set checked in with manifest.
- Eval harness produces a report and writes to `eval_runs`.
- `cannot_grade` outcome is reachable and tested via at least one deliberately degraded reference image.
- Architecture diagram in `docs/architecture.md` matches the implementation.
- README explains how to run the app, run the eval, and add a new reference card.
