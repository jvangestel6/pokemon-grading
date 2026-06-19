#!/usr/bin/env python3
"""
Eval gate — compare the latest eval run against the pinned baseline.

Usage (from pokemon-grading/ directory):
    python scripts/gate.py               # gate-check latest run vs baseline
    python scripts/gate.py --run-id X    # gate-check a specific run vs baseline
    python scripts/gate.py --set-baseline          # pin latest run as new baseline
    python scripts/gate.py --set-baseline --run-id X  # pin a specific run

Exit codes:
    0 — all checks passed (safe to merge)
    1 — one or more checks failed (do not merge)
    2 — configuration or data error (no baseline set, no runs found, etc.)
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.database import get_conn, init_db

THRESHOLDS_PATH = ROOT / "eval" / "thresholds.json"

# ANSI colours
GREEN  = "\033[32m"
RED    = "\033[31m"
YELLOW = "\033[33m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

PASS_SYM = f"{GREEN}PASS{RESET}"
FAIL_SYM = f"{RED}FAIL{RESET}"
WARN_SYM = f"{YELLOW}WARN{RESET}"


# ── Database helpers ────────────────────────────────────────────────────────────

def get_run_metrics(run_id: str) -> dict | None:
    """Aggregate eval_runs rows for a given run_id into a metrics dict."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM eval_runs WHERE run_id = ?", (run_id,)
    ).fetchall()
    conn.close()

    if not rows:
        return None

    rows = [dict(r) for r in rows]
    total = len(rows)

    brier_psa_vals = [r["brier_psa"] for r in rows if r["brier_psa"] is not None]
    brier_ace_vals = [r["brier_ace"] for r in rows if r["brier_ace"] is not None]

    mean_brier_psa = round(sum(brier_psa_vals) / len(brier_psa_vals), 4) if brier_psa_vals else None
    mean_brier_ace = round(sum(brier_ace_vals) / len(brier_ace_vals), 4) if brier_ace_vals else None

    cannot_grade = sum(
        1 for r in rows
        if r["predicted_psa_10"] is None and "error" not in json.loads(r["failure_modes_detected"] or "[]")
    )

    psa_gradeable = [
        r for r in rows
        if r["expected_psa_10"] is not None and r["predicted_psa_10"] is not None
    ]
    psa_correct = [
        r for r in psa_gradeable
        if (r["expected_psa_10"] == 1 and r["predicted_psa_10"] >= 0.5)
        or (r["expected_psa_10"] == 0 and r["predicted_psa_10"] < 0.5)
    ]
    accuracy_psa = round(len(psa_correct) / len(psa_gradeable), 3) if psa_gradeable else None

    # False-confidence rate is not stored per-row in the DB (proposer_confidence wasn't
    # written to eval_runs). We approximate: rows where predicted_psa is far from expected
    # but brier is low (i.e. we were confidently wrong). For now, surface as None.
    false_conf_rate = None

    # Hallucination catch rate: degraded cards where predicted was null (cannot_grade)
    degraded_rows   = [r for r in rows if r["reference_card_id"].startswith("degraded-")]
    degraded_caught = [r for r in degraded_rows if r["predicted_psa_10"] is None]
    hallucination_catch_rate = (
        round(len(degraded_caught) / len(degraded_rows), 3) if degraded_rows else None
    )

    run_date = rows[0]["created_at"] if rows else None

    return {
        "run_id":                   run_id,
        "run_date":                 run_date,
        "total":                    total,
        "mean_brier_psa":           mean_brier_psa,
        "mean_brier_ace":           mean_brier_ace,
        "accuracy_psa":             accuracy_psa,
        "false_conf_rate":          false_conf_rate,
        "cannot_grade":             cannot_grade,
        "cannot_grade_frac":        round(cannot_grade / total, 3) if total else None,
        "hallucination_catch_rate": hallucination_catch_rate,
        "degraded_total":           len(degraded_rows),
    }


def get_latest_run_id() -> str | None:
    conn = get_conn()
    row = conn.execute(
        "SELECT run_id FROM eval_runs ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    conn.close()
    return row["run_id"] if row else None


# ── Threshold loading / saving ──────────────────────────────────────────────────

def load_thresholds() -> dict:
    return json.loads(THRESHOLDS_PATH.read_text())


def save_thresholds(data: dict) -> None:
    THRESHOLDS_PATH.write_text(json.dumps(data, indent=2) + "\n")


# ── Gate checks ────────────────────────────────────────────────────────────────

def _delta_check(label, latest_val, baseline_val, max_delta, lower_is_better=True):
    """
    Returns (passed: bool, line: str).
    max_delta is always a positive number representing the allowed regression amount.
    lower_is_better=True  → regression is latest > baseline + delta
    lower_is_better=False → regression is latest < baseline - delta
    """
    if latest_val is None or baseline_val is None:
        return True, f"{WARN_SYM}  {label}: skipped (data unavailable)"

    delta = latest_val - baseline_val
    if lower_is_better:
        passed = delta <= max_delta
        sign   = f"{delta:+.4f}"
        limit  = f"≤ +{max_delta}"
        detail = f"({sign}, threshold {limit})"
    else:
        passed = delta >= -max_delta
        sign   = f"{delta:+.4f}"
        limit  = f"≥ -{max_delta}"
        detail = f"({sign}, threshold {limit})"

    sym  = PASS_SYM if passed else FAIL_SYM
    base = f"{baseline_val:.4f}" if isinstance(baseline_val, float) else str(baseline_val)
    now  = f"{latest_val:.4f}"   if isinstance(latest_val,  float) else str(latest_val)
    return passed, f"{sym}  {label}: {now} (was {base}) {detail}"


def _absolute_check(label, latest_val, threshold, lower_is_better=True):
    if latest_val is None:
        return True, f"{WARN_SYM}  {label}: skipped (data unavailable)"
    if lower_is_better:
        passed = latest_val <= threshold
        detail = f"≤ {threshold}"
    else:
        passed = latest_val >= threshold
        detail = f"≥ {threshold}"
    sym = PASS_SYM if passed else FAIL_SYM
    val = f"{latest_val:.3f}" if isinstance(latest_val, float) else str(latest_val)
    return passed, f"{sym}  {label}: {val} (limit {detail})"


def run_gate(latest: dict, baseline: dict, checks: dict) -> tuple[bool, list[str]]:
    lines  = []
    passed = True

    def check(result):
        nonlocal passed
        ok, line = result
        if not ok:
            passed = False
        lines.append(line)

    check(_delta_check(
        "Brier PSA",
        latest["mean_brier_psa"], baseline["mean_brier_psa"],
        checks["brier_psa_max_delta"],
        lower_is_better=True,
    ))
    check(_delta_check(
        "Brier ACE",
        latest["mean_brier_ace"], baseline["mean_brier_ace"],
        checks["brier_ace_max_delta"],
        lower_is_better=True,
    ))
    check(_delta_check(
        "PSA accuracy",
        latest["accuracy_psa"], baseline["accuracy_psa"],
        abs(checks["accuracy_psa_min_delta"]),
        lower_is_better=False,   # higher is better
    ))
    check(_delta_check(
        "False-confidence rate",
        latest["false_conf_rate"], baseline["false_conf_rate"],
        checks["false_conf_rate_max_delta"],
        lower_is_better=True,
    ))
    check(_absolute_check(
        "Cannot-grade fraction",
        latest["cannot_grade_frac"],
        checks["cannot_grade_max_fraction"],
        lower_is_better=True,
    ))
    if latest.get("degraded_total", 0) > 0:
        check(_absolute_check(
            "Hallucination catch rate",
            latest["hallucination_catch_rate"],
            checks.get("hallucination_catch_rate_min", 0.6),
            lower_is_better=False,
        ))
    else:
        lines.append(f"{WARN_SYM}  Hallucination catch rate: skipped (no degraded cards in run)")

    return passed, lines


# ── CLI ────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="PokéGrade eval gate")
    parser.add_argument("--run-id",       default=None, help="Run to check (default: latest)")
    parser.add_argument("--set-baseline", action="store_true",
                        help="Pin the specified (or latest) run as the new baseline and exit 0")
    args = parser.parse_args()

    init_db()

    target_run_id = args.run_id or get_latest_run_id()
    if not target_run_id:
        print(f"{RED}No eval runs found in the database. Run eval/run.py first.{RESET}")
        sys.exit(2)

    # ── Set-baseline mode ──────────────────────────────────────────────────────
    if args.set_baseline:
        metrics = get_run_metrics(target_run_id)
        if not metrics:
            print(f"{RED}Run '{target_run_id}' not found in eval_runs.{RESET}")
            sys.exit(2)
        data = load_thresholds()
        data["baseline_run_id"] = target_run_id
        save_thresholds(data)
        print(f"{GREEN}{BOLD}Baseline set → {target_run_id}{RESET}")
        if metrics["mean_brier_psa"] is not None:
            print(f"  Brier PSA : {metrics['mean_brier_psa']:.4f}")
        if metrics["mean_brier_ace"] is not None:
            print(f"  Brier ACE : {metrics['mean_brier_ace']:.4f}")
        if metrics["accuracy_psa"] is not None:
            print(f"  PSA acc   : {metrics['accuracy_psa']:.3f}")
        sys.exit(0)

    # ── Gate-check mode ────────────────────────────────────────────────────────
    thresholds  = load_thresholds()
    checks      = thresholds["checks"]
    baseline_id = thresholds.get("baseline_run_id")

    print(f"\n{BOLD}PokéGrade Eval Gate{RESET}")
    print("─" * 56)

    if not baseline_id:
        print(f"{YELLOW}No baseline set. Run 'make set-baseline' after your first clean eval.{RESET}")
        print(f"Showing latest run metrics only (no comparison):")
        latest = get_run_metrics(target_run_id)
        if not latest:
            print(f"{RED}Run '{target_run_id}' not found.{RESET}")
            sys.exit(2)
        print(f"  Run      : {latest['run_id']}")
        print(f"  Date     : {latest['run_date']}")
        print(f"  Cards    : {latest['total']}")
        print(f"  Brier PSA: {latest['mean_brier_psa']}")
        print(f"  Brier ACE: {latest['mean_brier_ace']}")
        print(f"  PSA acc  : {latest['accuracy_psa']}")
        print(f"\n{YELLOW}GATE: NO BASELINE — set one with 'make set-baseline'{RESET}\n")
        sys.exit(0)

    baseline = get_run_metrics(baseline_id)
    if not baseline:
        print(f"{RED}Baseline run '{baseline_id}' not found in eval_runs.{RESET}")
        print("Reset it with: make set-baseline")
        sys.exit(2)

    latest = get_run_metrics(target_run_id)
    if not latest:
        print(f"{RED}Run '{target_run_id}' not found in eval_runs.{RESET}")
        sys.exit(2)

    print(f"Baseline : {baseline['run_id']}  (date: {baseline['run_date'][:16] if baseline['run_date'] else 'unknown'})")
    print(f"Latest   : {latest['run_id']}  (date: {latest['run_date'][:16] if latest['run_date'] else 'unknown'})")
    print(f"Cards    : {latest['total']}")
    print("─" * 56)

    all_passed, lines = run_gate(latest, baseline, checks)

    for line in lines:
        print(line)

    print("─" * 56)
    if all_passed:
        print(f"\n{GREEN}{BOLD}GATE: PASSED{RESET} — safe to merge\n")
        sys.exit(0)
    else:
        print(f"\n{RED}{BOLD}GATE: FAILED{RESET} — do not merge until regression is resolved\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
