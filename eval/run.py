#!/usr/bin/env python3
"""
Eval harness runner.

Usage (from pokemon-grading/ directory):
    python eval/run.py
    python eval/run.py --run-id my-experiment
    python eval/run.py --limit 5          # quick smoke test with first 5 cards
    python eval/run.py --filter psa10     # only run psa10, ace10, or psa7 cards

Outputs:
    eval/reports/<run_id>.html   — per-card results + metrics
    eval_runs rows in data/grading.db
"""
import argparse
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.database import get_conn, init_db
from agents.proposer import run_proposer
from agents.reviewer import run_reviewer

MANIFEST_PATH = ROOT / "eval" / "reference" / "manifest.json"
REPORTS_DIR   = ROOT / "eval" / "reports"
IMAGES_ROOT   = ROOT           # SlabImages/ is inside pokemon-grading/


# ── Pipeline ───────────────────────────────────────────────────────────────────

def run_card(run_id: str, card: dict) -> dict:
    card_id  = card["id"]
    true_psa = card.get("true_psa_grade")
    true_ace = card.get("true_ace_grade")

    expected_psa          = 1 if true_psa == 10 else (0 if true_psa is not None else None)
    expected_ace          = 1 if true_ace == 10 else (0 if true_ace is not None else None)
    expected_cannot_grade = card.get("expected_cannot_grade", False)

    # Resolve image paths
    image_paths = [
        IMAGES_ROOT / img["path"]
        for img in card.get("images", [])
        if (IMAGES_ROOT / img["path"]).exists()
    ]
    if not image_paths:
        return _write_row(run_id, card_id, expected_psa, expected_ace,
                          None, None, "error", [], error="No images found on disk",
                          expected_cannot_grade=expected_cannot_grade)

    try:
        # Proposer
        p_result  = run_proposer(image_paths)
        appraisal = p_result["appraisal"]
        iq        = appraisal.get("image_quality", {})
        proposer_confidence = appraisal.get("overall_confidence", "")

        if not iq.get("sufficient_for_grading", True):
            return _write_row(run_id, card_id, expected_psa, expected_ace,
                              None, None, "cannot_grade",
                              ["image_quality_flagged_by_proposer"],
                              proposer_confidence=proposer_confidence,
                              expected_cannot_grade=expected_cannot_grade)

        # Reviewer
        r_result  = run_reviewer(image_paths, appraisal)
        review    = r_result["review"]
        verdict   = review.get("verdict", "accept")
        failure_modes = review.get("failure_modes_detected", [])
        corrected = review.get("corrected", {})

        if verdict == "discount":
            predicted_psa = None
            predicted_ace = None
        elif verdict == "tweak":
            predicted_psa = corrected.get("psa_10_probability")
            predicted_ace = corrected.get("ace_10_probability")
        else:
            predicted_psa = appraisal.get("psa_10_probability")
            predicted_ace = appraisal.get("ace_10_probability")

        return _write_row(run_id, card_id, expected_psa, expected_ace,
                          predicted_psa, predicted_ace, verdict, failure_modes,
                          reviewer_notes=review.get("notes", ""),
                          proposer_confidence=proposer_confidence,
                          expected_cannot_grade=expected_cannot_grade)

    except Exception as exc:
        return _write_row(run_id, card_id, expected_psa, expected_ace,
                          None, None, "error", [], error=str(exc),
                          expected_cannot_grade=expected_cannot_grade)


def _brier(predicted, expected):
    if predicted is None or expected is None:
        return None
    return round((predicted - expected) ** 2, 4)


def _write_row(run_id, card_id, expected_psa, expected_ace,
               predicted_psa, predicted_ace, verdict, failure_modes,
               reviewer_notes="", proposer_confidence="", error=None,
               expected_cannot_grade=False):
    brier_psa = _brier(predicted_psa, expected_psa)
    brier_ace = _brier(predicted_ace, expected_ace)

    row_id = str(uuid.uuid4())
    conn = get_conn()
    conn.execute(
        """INSERT INTO eval_runs
           (id, run_id, reference_card_id, expected_psa_10, expected_ace_10,
            predicted_psa_10, predicted_ace_10, failure_modes_detected, brier_psa, brier_ace)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (row_id, run_id, card_id, expected_psa, expected_ace,
         predicted_psa, predicted_ace, json.dumps(failure_modes), brier_psa, brier_ace),
    )
    conn.commit()
    conn.close()

    return {
        "card_id":               card_id,
        "expected_psa":          expected_psa,
        "expected_ace":          expected_ace,
        "predicted_psa":         predicted_psa,
        "predicted_ace":         predicted_ace,
        "brier_psa":             brier_psa,
        "brier_ace":             brier_ace,
        "verdict":               verdict,
        "failure_modes":         failure_modes,
        "reviewer_notes":        reviewer_notes,
        "proposer_confidence":   proposer_confidence,
        "error":                 error,
        "expected_cannot_grade": expected_cannot_grade,
    }


# ── Metrics ────────────────────────────────────────────────────────────────────

def compute_metrics(results: list[dict]) -> dict:
    brier_psa_vals = [r["brier_psa"] for r in results if r["brier_psa"] is not None]
    brier_ace_vals = [r["brier_ace"] for r in results if r["brier_ace"] is not None]

    mean_brier_psa = round(sum(brier_psa_vals) / len(brier_psa_vals), 4) if brier_psa_vals else None
    mean_brier_ace = round(sum(brier_ace_vals) / len(brier_ace_vals), 4) if brier_ace_vals else None

    cannot_grade   = sum(1 for r in results if r["predicted_psa"] is None and not r["error"])
    errors         = sum(1 for r in results if r["error"])
    interventions  = sum(1 for r in results if r["verdict"] in ("tweak", "discount"))
    fm_detected    = sum(1 for r in results if r["failure_modes"])

    # Top-line accuracy: for cards with known expected value, was predicted prob on the
    # correct side of 0.5?
    psa_correct = [
        r for r in results
        if r["expected_psa"] is not None and r["predicted_psa"] is not None
        and ((r["expected_psa"] == 1 and r["predicted_psa"] >= 0.5)
             or (r["expected_psa"] == 0 and r["predicted_psa"] < 0.5))
    ]
    psa_gradeable = [
        r for r in results
        if r["expected_psa"] is not None and r["predicted_psa"] is not None
    ]
    accuracy_psa = (
        round(len(psa_correct) / len(psa_gradeable), 3) if psa_gradeable else None
    )

    # False-confidence: high-confidence outputs where predicted side was wrong
    high_conf = [r for r in results if r["proposer_confidence"] == "high"]
    false_conf = [
        r for r in high_conf
        if r["expected_psa"] is not None and r["predicted_psa"] is not None
        and ((r["expected_psa"] == 1 and r["predicted_psa"] < 0.5)
             or (r["expected_psa"] == 0 and r["predicted_psa"] >= 0.5))
    ]
    false_conf_rate = (
        round(len(false_conf) / len(high_conf), 3) if high_conf else None
    )

    # Hallucination catch rate: degraded cards where pipeline correctly returned cannot_grade
    degraded      = [r for r in results if r.get("expected_cannot_grade")]
    degraded_caught = [r for r in degraded if r["predicted_psa"] is None and not r["error"]]
    hallucination_catch_rate = (
        round(len(degraded_caught) / len(degraded), 3) if degraded else None
    )

    return {
        "total":                   len(results),
        "errors":                  errors,
        "cannot_grade":            cannot_grade,
        "mean_brier_psa":          mean_brier_psa,
        "mean_brier_ace":          mean_brier_ace,
        "accuracy_psa":            accuracy_psa,
        "interventions":           interventions,
        "fm_detected":             fm_detected,
        "false_conf_rate":         false_conf_rate,
        "high_conf_count":         len(high_conf),
        "hallucination_catch_rate": hallucination_catch_rate,
        "degraded_total":          len(degraded),
        "degraded_caught":         len(degraded_caught),
    }


def load_previous_runs() -> list[dict]:
    """Return aggregate metrics for each past run for the trend table."""
    conn = get_conn()
    rows = conn.execute(
        """SELECT run_id,
                  MIN(created_at) AS run_date,
                  COUNT(*) AS total,
                  AVG(brier_psa) AS mean_brier_psa,
                  AVG(brier_ace) AS mean_brier_ace
           FROM eval_runs
           GROUP BY run_id
           ORDER BY run_date DESC
           LIMIT 10"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── HTML report ────────────────────────────────────────────────────────────────

def _fmt(v, decimals=2, suffix=""):
    if v is None:
        return "<span style='color:#555'>—</span>"
    return f"{v:.{decimals}f}{suffix}"


def _prob_color(p):
    if p is None:
        return "#555"
    if p >= 0.7:
        return "#4ade80"
    if p >= 0.4:
        return "#facc15"
    return "#f87171"


def _verdict_color(v):
    return {"accept": "#4ade80", "tweak": "#facc15",
            "discount": "#f87171", "cannot_grade": "#f87171",
            "error": "#f87171"}.get(v, "#aaa")


def generate_report(run_id: str, results: list[dict], metrics: dict) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / f"{run_id}.html"

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    prev_runs = load_previous_runs()

    # ── Per-card rows ──────────────────────────────────────────────────────────
    card_rows = ""
    for r in sorted(results, key=lambda x: x["card_id"]):
        fm       = ", ".join(r["failure_modes"]) if r["failure_modes"] else "none"
        err_cell = f'<td style="color:#f87171">{r["error"]}</td>' if r["error"] else "<td>—</td>"
        pred_psa  = _fmt(r["predicted_psa"])
        pred_ace  = _fmt(r["predicted_ace"])
        brier_psa = _fmt(r["brier_psa"])
        brier_ace = _fmt(r["brier_ace"])
        v_color   = _verdict_color(r["verdict"])
        is_degraded = r.get("expected_cannot_grade", False)
        caught      = is_degraded and r["predicted_psa"] is None and not r["error"]
        row_bg = ""
        if is_degraded:
            row_bg = " style='background:rgba(250,204,21,0.05)'"
        exp_psa_cell = "<span style='color:#facc15'>must→N/G</span>" if is_degraded else (r["expected_psa"] if r["expected_psa"] is not None else "—")
        exp_ace_cell = "—" if is_degraded else (r["expected_ace"] if r["expected_ace"] is not None else "—")
        catch_icon   = " ✓" if caught else (" ✗" if is_degraded else "")
        card_rows += f"""
        <tr{row_bg}>
          <td style="font-family:monospace">{r["card_id"]}{catch_icon}</td>
          <td>{exp_psa_cell}</td>
          <td>{exp_ace_cell}</td>
          <td style="color:{_prob_color(r['predicted_psa'])}">{pred_psa}</td>
          <td style="color:{_prob_color(r['predicted_ace'])}">{pred_ace}</td>
          <td>{brier_psa}</td>
          <td>{brier_ace}</td>
          <td style="color:{v_color};font-weight:600">{r["verdict"]}</td>
          <td style="font-size:0.75rem;color:#8888aa">{fm}</td>
          {err_cell}
        </tr>"""

    # ── Trend rows ─────────────────────────────────────────────────────────────
    trend_rows = ""
    for pr in prev_runs:
        is_current = pr["run_id"] == run_id
        style = " style='background:#1e2240'" if is_current else ""
        trend_rows += f"""
        <tr{style}>
          <td style="font-family:monospace">{pr["run_id"]}{"  ←  current" if is_current else ""}</td>
          <td>{pr["run_date"][:16]}</td>
          <td>{pr["total"]}</td>
          <td>{_fmt(pr["mean_brier_psa"])}</td>
          <td>{_fmt(pr["mean_brier_ace"])}</td>
        </tr>"""

    # ── Summary metric boxes ───────────────────────────────────────────────────
    def metric_box(label, value, note=""):
        return f"""
        <div class="metric-box">
          <div class="metric-label">{label}</div>
          <div class="metric-value">{value}</div>
          {'<div class="metric-note">' + note + '</div>' if note else ''}
        </div>"""

    brier_psa_disp = _fmt(metrics["mean_brier_psa"]) if metrics["mean_brier_psa"] is not None else "N/A"
    brier_ace_disp = _fmt(metrics["mean_brier_ace"]) if metrics["mean_brier_ace"] is not None else "N/A"
    acc_psa_disp   = f"{metrics['accuracy_psa']*100:.0f}%" if metrics["accuracy_psa"] is not None else "N/A"
    fc_disp        = (f"{metrics['false_conf_rate']*100:.0f}%"
                      if metrics["false_conf_rate"] is not None else "N/A")
    hcr            = metrics["hallucination_catch_rate"]
    hcr_disp       = f"{hcr*100:.0f}%" if hcr is not None else "N/A"
    hcr_note       = (f"{metrics['degraded_caught']}/{metrics['degraded_total']} degraded caught"
                      if metrics["degraded_total"] else "no degraded cards in run")

    summary = (
        metric_box("Hallucination Catch", hcr_disp, hcr_note)
        + metric_box("Mean Brier (PSA)", brier_psa_disp, "lower = better")
        + metric_box("Mean Brier (ACE)", brier_ace_disp, "lower = better")
        + metric_box("PSA Accuracy", acc_psa_disp, "correct side of 0.5")
        + metric_box("False-conf Rate", fc_disp,
                     f"{metrics['high_conf_count']} high-conf cards")
        + metric_box("Reviewer Interventions",
                     f"{metrics['interventions']} / {metrics['total']}",
                     "tweak or discount")
        + metric_box("Cannot Grade", f"{metrics['cannot_grade']} / {metrics['total']}")
        + metric_box("Errors", str(metrics["errors"]))
    )

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PokéGrade Eval — {run_id}</title>
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  :root {{
    --bg: #0d0d1a; --surface: #1a1a2e; --surface2: #16213e;
    --border: #2a2a4a; --gold: #f0c040; --text: #e8e8f0; --text-dim: #8888aa;
  }}
  body {{ background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    padding: 32px 24px; max-width: 1200px; margin: 0 auto; }}
  h1 {{ color: var(--gold); font-size: 1.6rem; margin-bottom: 4px; }}
  h2 {{ font-size: 1rem; color: var(--gold); margin: 32px 0 12px;
        border-bottom: 1px solid var(--border); padding-bottom: 6px; }}
  .meta {{ color: var(--text-dim); font-size: 0.82rem; margin-bottom: 28px; }}
  .metrics {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }}
  .metric-box {{
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 8px; padding: 14px 18px; min-width: 140px;
  }}
  .metric-label {{ font-size: 0.68rem; text-transform: uppercase;
    letter-spacing: 0.8px; color: var(--text-dim); font-weight: 600; margin-bottom: 4px; }}
  .metric-value {{ font-size: 1.5rem; font-weight: 800; }}
  .metric-note {{ font-size: 0.7rem; color: var(--text-dim); margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; }}
  th {{ text-align: left; color: var(--text-dim); font-size: 0.7rem;
        text-transform: uppercase; letter-spacing: 0.6px; padding: 8px 10px;
        border-bottom: 1px solid var(--border); font-weight: 600; }}
  td {{ padding: 7px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
  tr:last-child td {{ border-bottom: none; }}
  tr:hover td {{ background: #1a1a30; }}
  .note {{ background: rgba(240,192,64,0.08); border: 1px solid rgba(240,192,64,0.3);
    border-radius: 6px; padding: 10px 14px; font-size: 0.8rem;
    color: var(--gold); margin-bottom: 16px; }}
</style>
</head>
<body>
<h1>PokéGrade Eval Report</h1>
<div class="meta">Run ID: <strong>{run_id}</strong> &nbsp;|&nbsp; Generated: {now} &nbsp;|&nbsp; Cards: {metrics["total"]}</div>

<h2>Summary Metrics</h2>
<div class="metrics">{summary}</div>
<div class="note">
  Degraded cards (degraded-NNN) are highlighted in the table below. ✓ = correctly returned cannot_grade. ✗ = pipeline incorrectly attempted to grade.
  Reviewer save rate is tracked as "Reviewer Interventions" above.
</div>

<h2>Per-Card Results</h2>
<table>
  <thead>
    <tr>
      <th>Card ID</th>
      <th>Exp PSA10</th>
      <th>Exp ACE10</th>
      <th>Pred PSA</th>
      <th>Pred ACE</th>
      <th>Brier PSA</th>
      <th>Brier ACE</th>
      <th>Verdict</th>
      <th>Failure Modes</th>
      <th>Error</th>
    </tr>
  </thead>
  <tbody>{card_rows}</tbody>
</table>

<h2>Run History (last 10 runs)</h2>
<table>
  <thead>
    <tr>
      <th>Run ID</th><th>Date</th><th>Cards</th>
      <th>Mean Brier PSA</th><th>Mean Brier ACE</th>
    </tr>
  </thead>
  <tbody>{trend_rows}</tbody>
</table>
</body>
</html>"""

    report_path.write_text(html)
    return report_path


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="PokéGrade eval harness")
    parser.add_argument("--run-id",  default=None,
                        help="Run identifier (default: auto-generated timestamp)")
    parser.add_argument("--limit",   type=int, default=None,
                        help="Only run the first N cards (for quick testing)")
    parser.add_argument("--filter",  default=None,
                        choices=["psa10", "ace10", "psa7", "degraded"],
                        help="Only run cards of this type")
    args = parser.parse_args()

    run_id = args.run_id or datetime.now(timezone.utc).strftime("run-%Y%m%d-%H%M%S")

    init_db()

    manifest = json.loads(MANIFEST_PATH.read_text())
    cards = manifest["cards"]

    if args.filter:
        cards = [c for c in cards if c["id"].startswith(args.filter)]
    if args.limit:
        cards = cards[: args.limit]

    if not cards:
        print("No cards matched the filter. Check manifest.json.")
        sys.exit(1)

    print(f"\nPokéGrade Eval Harness")
    print(f"Run ID : {run_id}")
    print(f"Cards  : {len(cards)}")
    print(f"{'─' * 60}")

    results = []
    for i, card in enumerate(cards, 1):
        print(f"[{i:02d}/{len(cards):02d}] {card['id']} ... ", end="", flush=True)
        result = run_card(run_id, card)
        results.append(result)

        psa_str = f"PSA {result['predicted_psa']:.2f}" if result["predicted_psa"] is not None else "PSA —"
        ace_str = f"ACE {result['predicted_ace']:.2f}" if result["predicted_ace"] is not None else "ACE —"
        v_str   = result["verdict"].upper()
        err_str = f"  ERROR: {result['error']}" if result["error"] else ""
        print(f"{psa_str}  {ace_str}  [{v_str}]{err_str}")

    print(f"{'─' * 60}")
    metrics = compute_metrics(results)
    print(f"Mean Brier PSA       : {metrics['mean_brier_psa']}")
    print(f"Mean Brier ACE       : {metrics['mean_brier_ace']}")
    print(f"PSA Accuracy         : {metrics['accuracy_psa']}")
    print(f"Hallucination catch  : {metrics['hallucination_catch_rate']}  ({metrics['degraded_caught']}/{metrics['degraded_total']} degraded cards caught)")
    print(f"Interventions        : {metrics['interventions']} / {metrics['total']}")
    print(f"Cannot grade         : {metrics['cannot_grade']} / {metrics['total']}")
    print(f"Errors               : {metrics['errors']}")

    report_path = generate_report(run_id, results, metrics)
    print(f"\nReport saved → {report_path}")
    print(f"Open with:   open {report_path}")


if __name__ == "__main__":
    main()
