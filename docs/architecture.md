# Architecture

> This file is the single source of truth for the system diagram. Any architectural change must update this diagram in the same PR.

## Phase 3 (current) — Proposer + Reviewer with RAG

```mermaid
flowchart TD
    U[User drops card images] --> WEB[Local web app<br/>localhost:7777]
    WEB --> SUB[(submissions table)]
    WEB --> IMG[Image store on disk<br/>data/images/]

    CORPUS[(rag/corpus/<br/>PSA + ACE rubric docs)] --> INGEST[scripts/ingest_rubric.py]
    INGEST --> IDX[(rag/index/<br/>bge-small-en-v1.5 embeddings)]

    SUB --> P[Agent 1: Proposer<br/>claude-sonnet-4-6]
    IDX -->|top-4 PSA + top-4 ACE chunks| P
    IMG --> P
    P --> A1[(appraisals table:<br/>role=proposer)]

    A1 --> R[Agent 2: Reviewer<br/>claude-sonnet-4-6]
    IMG --> R
    IDX -->|top-4 PSA + top-4 ACE chunks<br/>re-retrieved independently| R
    FAILMODES[Failure-mode checklist<br/>1. image-quality hallucination<br/>2. false-confidence<br/>3. process violation] --> R

    R --> A2[(appraisals table:<br/>role=reviewer)]
    A2 --> FG[(final_grades table<br/>verdict: accept/tweak/discount)]
    FG --> WEB

    WEB --> HIST[History / detail view<br/>both agent outputs shown]
```

## Phase 6 (current) — Hardened eval harness

The core pipeline (Phase 3 diagram above) is unchanged. The eval harness runs alongside it.

```mermaid
flowchart TD
    subgraph eval[Eval harness — eval/run.py]
        REF[(eval/reference/<br/>manifest.json<br/>35 cards total)] --> RUNNER[eval/run.py]
        DEG[(eval/reference/degraded/<br/>5 deliberately degraded images<br/>scripts/degrade_images.py)] --> RUNNER
        RUNNER -->|run_proposer + run_reviewer<br/>for each card| PIPELINE[Phase 3 pipeline]
        PIPELINE --> METRICS[(eval_runs table)]
        METRICS --> REPORT[eval/reports/run-id.html<br/>Brier · accuracy · catch rate · trend]
        METRICS --> GATE[scripts/gate.py<br/>exit 0 = pass · exit 1 = fail]
        THRESH[(eval/thresholds.json<br/>baseline_run_id<br/>+ 6 check thresholds)] --> GATE
    end
```

**Degradation types (Phase 6):**
| ID | Transform | What it tests |
|----|-----------|--------------|
| degraded-001 | heavy_blur | Severely out-of-focus camera |
| degraded-002 | near_black | Severe underexposure + missing back |
| degraded-003 | heavy_glare | White glare covering 75% of surface |
| degraded-004 | crop_top | Only top 20% of card visible |
| degraded-005 | low_res | Downsampled to 40×56 pixels |

**Usage:**
```
python eval/run.py                        # full 35-card run (30 real + 5 degraded)
python eval/run.py --filter degraded     # hallucination check only
python eval/run.py --limit 5             # smoke test
make eval                                # run + gate check
make set-baseline                        # pin passing run as baseline
```
