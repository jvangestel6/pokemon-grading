import json
import sqlite3
import uuid
from pathlib import Path

ROOT = Path(__file__).parent.parent
DB_PATH = ROOT / "data" / "grading.db"
SCHEMA_PATH = ROOT / "db" / "schema.sql"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    conn.executescript(SCHEMA_PATH.read_text())
    conn.commit()
    conn.close()


def create_submission(card_name=None, set_name=None, notes=None) -> str:
    sub_id = str(uuid.uuid4())
    conn = get_conn()
    conn.execute(
        "INSERT INTO submissions (id, card_name, set_name, notes) VALUES (?, ?, ?, ?)",
        (sub_id, card_name, set_name, notes),
    )
    conn.commit()
    conn.close()
    return sub_id


def create_image_record(submission_id: str, path: str, role: str, width=None, height=None, bytes_=None) -> str:
    img_id = str(uuid.uuid4())
    conn = get_conn()
    conn.execute(
        "INSERT INTO images (id, submission_id, path, role, width, height, bytes) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (img_id, submission_id, path, role, width, height, bytes_),
    )
    conn.commit()
    conn.close()
    return img_id


def create_appraisal(submission_id, role, model, prompt_version, raw_response, appraisal_data, rag_chunk_ids=None) -> str:
    ap_id = str(uuid.uuid4())
    iq = appraisal_data.get("image_quality", {})
    conn = get_conn()
    conn.execute(
        """INSERT INTO appraisals
           (id, submission_id, role, model, prompt_version, rag_chunk_ids, raw_response,
            psa_10_probability, ace_10_probability, confidence, image_quality)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            ap_id,
            submission_id,
            role,
            model,
            prompt_version,
            json.dumps(rag_chunk_ids or []),
            raw_response,
            appraisal_data.get("psa_10_probability"),
            appraisal_data.get("ace_10_probability"),
            appraisal_data.get("overall_confidence"),
            json.dumps(iq),
        ),
    )
    conn.commit()
    conn.close()
    return ap_id


def create_final_grade(submission_id, status, psa_10_prob, ace_10_prob, reviewer_verdict=None, failure_modes=None, notes=None):
    conn = get_conn()
    conn.execute(
        """INSERT OR REPLACE INTO final_grades
           (submission_id, status, psa_10_probability, ace_10_probability, reviewer_verdict, failure_modes, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (submission_id, status, psa_10_prob, ace_10_prob, reviewer_verdict, json.dumps(failure_modes or []), notes),
    )
    conn.commit()
    conn.close()


def get_submission(submission_id: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
    if not row:
        conn.close()
        return None
    sub = dict(row)
    sub["images"] = [dict(r) for r in conn.execute("SELECT * FROM images WHERE submission_id = ?", (submission_id,)).fetchall()]
    sub["appraisals"] = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM appraisals WHERE submission_id = ? ORDER BY created_at", (submission_id,)
        ).fetchall()
    ]
    fg = conn.execute("SELECT * FROM final_grades WHERE submission_id = ?", (submission_id,)).fetchone()
    sub["final_grade"] = dict(fg) if fg else None
    conn.close()

    for ap in sub["appraisals"]:
        try:
            ap["raw_response"] = json.loads(ap["raw_response"]) if ap["raw_response"] else None
        except (json.JSONDecodeError, TypeError):
            pass
        try:
            ap["image_quality"] = json.loads(ap["image_quality"]) if ap["image_quality"] else None
        except (json.JSONDecodeError, TypeError):
            pass
        try:
            ap["rag_chunk_ids"] = json.loads(ap["rag_chunk_ids"]) if ap["rag_chunk_ids"] else []
        except (json.JSONDecodeError, TypeError):
            ap["rag_chunk_ids"] = []

    if sub["final_grade"]:
        fg_fm = sub["final_grade"].get("failure_modes")
        try:
            sub["final_grade"]["failure_modes"] = json.loads(fg_fm) if fg_fm else []
        except (json.JSONDecodeError, TypeError):
            sub["final_grade"]["failure_modes"] = []

    return sub


def list_submissions() -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        """SELECT s.id, s.created_at, s.card_name, s.set_name,
                  fg.status, fg.psa_10_probability, fg.ace_10_probability, fg.reviewer_verdict
           FROM submissions s
           LEFT JOIN final_grades fg ON s.id = fg.submission_id
           ORDER BY s.created_at DESC"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
