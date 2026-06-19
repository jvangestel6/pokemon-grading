import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse

ROOT = Path(__file__).parent.parent
DATA_DIR = ROOT / "data" / "images"
UI_DIR = Path(__file__).parent / "ui"

from app.database import (
    create_appraisal,
    create_final_grade,
    create_image_record,
    create_submission,
    get_submission,
    init_db,
    list_submissions,
)
from agents.proposer import run_proposer
from agents.reviewer import run_reviewer


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(title="PokéGrade", lifespan=lifespan)


def grade_submission(submission_id: str, image_paths: list[Path]):
    try:
        # Step 1: Proposer
        p_result = run_proposer(image_paths)
        appraisal = p_result["appraisal"]
        create_appraisal(
            submission_id=submission_id,
            role="proposer",
            model=p_result["model"],
            prompt_version=p_result["prompt_version"],
            raw_response=p_result["raw_response"],
            appraisal_data=appraisal,
            rag_chunk_ids=p_result.get("rag_chunk_ids", []),
        )

        # If proposer flags image quality as insufficient, skip reviewer
        iq = appraisal.get("image_quality", {})
        if not iq.get("sufficient_for_grading", True):
            create_final_grade(
                submission_id, "cannot_grade", None, None,
                notes="Image quality insufficient for grading.",
            )
            return

        # Step 2: Reviewer
        r_result = run_reviewer(image_paths, appraisal)
        review = r_result["review"]
        corrected = review.get("corrected", {})
        create_appraisal(
            submission_id=submission_id,
            role="reviewer",
            model=r_result["model"],
            prompt_version=r_result["prompt_version"],
            raw_response=r_result["raw_response"],
            appraisal_data={
                "image_quality": {},
                "psa_10_probability": corrected.get("psa_10_probability"),
                "ace_10_probability": corrected.get("ace_10_probability"),
                "overall_confidence": corrected.get("overall_confidence"),
            },
            rag_chunk_ids=r_result.get("rag_chunk_ids", []),
        )

        # Step 3: Derive final grade from reviewer verdict
        verdict = review.get("verdict", "accept")
        failure_modes = review.get("failure_modes_detected", [])

        if verdict == "discount":
            create_final_grade(
                submission_id, "cannot_grade", None, None,
                reviewer_verdict=verdict,
                failure_modes=failure_modes,
                notes=review.get("notes", "Reviewer discounted the appraisal."),
            )
        elif verdict == "tweak":
            create_final_grade(
                submission_id, "graded",
                corrected.get("psa_10_probability"),
                corrected.get("ace_10_probability"),
                reviewer_verdict=verdict,
                failure_modes=failure_modes,
                notes=corrected.get("reason"),
            )
        else:  # accept
            create_final_grade(
                submission_id, "graded",
                appraisal.get("psa_10_probability"),
                appraisal.get("ace_10_probability"),
                reviewer_verdict="accept",
                failure_modes=[],
            )

    except Exception as e:
        create_final_grade(submission_id, "error", None, None, notes=str(e))


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse((UI_DIR / "index.html").read_text())


@app.post("/api/submissions")
async def create(
    background_tasks: BackgroundTasks,
    images: list[UploadFile] = File(...),
    card_name: str = Form(None),
    set_name: str = Form(None),
    notes: str = Form(None),
):
    sub_id = create_submission(card_name=card_name, set_name=set_name, notes=notes)
    img_dir = DATA_DIR / sub_id
    img_dir.mkdir(parents=True)
    saved_paths = []
    roles = ["front", "back", "angled"]
    for i, upload in enumerate(images):
        role = roles[i] if i < len(roles) else "angled"
        safe_name = Path(upload.filename).name if upload.filename else f"image_{i}"
        filename = f"{role}_{i}_{safe_name}"
        dest = img_dir / filename
        content = await upload.read()
        dest.write_bytes(content)
        rel_path = f"{sub_id}/{filename}"
        create_image_record(sub_id, rel_path, role, bytes_=len(content))
        saved_paths.append(dest)
    background_tasks.add_task(grade_submission, sub_id, saved_paths)
    return {"submission_id": sub_id, "status": "processing"}


@app.get("/api/submissions")
def get_submissions():
    return list_submissions()


@app.get("/api/submissions/{sub_id}")
def get_sub(sub_id: str):
    sub = get_submission(sub_id)
    if not sub:
        raise HTTPException(404, "Not found")
    # Attach image URLs
    for img in sub.get("images", []):
        parts = img["path"].split("/", 1)
        if len(parts) == 2:
            img["url"] = f"/api/images/{parts[0]}/{parts[1]}"
    return sub


@app.get("/api/images/{sub_id}/{filename}")
def serve_image(sub_id: str, filename: str):
    p = DATA_DIR / sub_id / filename
    if not p.exists():
        raise HTTPException(404, "Image not found")
    return FileResponse(p)
