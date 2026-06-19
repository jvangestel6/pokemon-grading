import base64
import json
import re
from pathlib import Path

import anthropic

PROMPT_VERSION = "v3.0-phase3-reviewer"
MODEL = "claude-sonnet-4-6"

_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _load_system_prompt_template() -> str:
    p = Path(__file__).parent.parent / "prompts" / "reviewer.system.md"
    return p.read_text()


def _format_snippets(chunks: list[dict]) -> str:
    lines = []
    for i, chunk in enumerate(chunks, 1):
        ref = chunk.get("rubric_ref") or "N/A"
        rubric = chunk.get("rubric", "")
        pillar = chunk.get("pillar", "")
        lines.append(f"### [{i}] rubric_ref: {ref} | rubric: {rubric} | pillar: {pillar}")
        lines.append(chunk["text"])
        lines.append("")
    return "\n".join(lines)


def _fallback_snippets() -> tuple[str, str]:
    text = """### [1] rubric_ref: PSA-centering-1 | rubric: PSA | pillar: centering
Centering: Front 55/45 or better both axes. Back 75/25 or better.

### [2] rubric_ref: PSA-corners-1 | rubric: PSA | pillar: corners
Corners: All four corners perfectly sharp, no fraying or wear under magnification.

### [3] rubric_ref: PSA-edges-1 | rubric: PSA | pillar: edges
Edges: All four edges clean and smooth, no chips, nicks, or notches.

### [4] rubric_ref: PSA-surface-1 | rubric: PSA | pillar: surface
Surface: Free of scratches, print defects, stains, creases, or gloss loss. No holo scratches.

### [5] rubric_ref: ACE-centering-1 | rubric: ACE | pillar: centering
ACE Centering: Front 55/45, back 75/25. Same threshold as PSA 10.

### [6] rubric_ref: ACE-corners-1 | rubric: ACE | pillar: corners
ACE Corners: Sharp crisp tips, zero corner wear permitted.

### [7] rubric_ref: ACE-edges-1 | rubric: ACE | pillar: edges
ACE Edges: Completely clean edges, no roughness or damage.

### [8] rubric_ref: ACE-surface-1 | rubric: ACE | pillar: surface
ACE Surface: Pristine surface. Hairline holo scratches visible under raking light are disqualifying."""
    return text, "v1.0-phase1-fallback"


def run_reviewer(image_paths: list[Path], proposer_appraisal: dict) -> dict:
    """
    Run the reviewer agent against the same images and the proposer's output.
    RAG snippets are retrieved independently (not reused from the proposer).
    Returns parsed review dict plus model, prompt_version, rag_chunk_ids.
    """
    rag_chunk_ids: list[str] = []
    prompt_version = PROMPT_VERSION

    try:
        from rag.retriever import retrieve, is_available
        if is_available():
            query = (
                "centering corners edges surface Pokémon card grading criteria "
                "gem mint perfect condition PSA ACE 10"
            )
            psa_chunks = retrieve(query, k=4, rubric="PSA")
            ace_chunks = retrieve(query, k=4, rubric="ACE")
            all_chunks = psa_chunks + ace_chunks
            rubric_snippets = _format_snippets(all_chunks)
            rag_chunk_ids = [c["id"] for c in all_chunks]
        else:
            rubric_snippets, prompt_version = _fallback_snippets()
    except Exception:
        rubric_snippets, prompt_version = _fallback_snippets()

    template = _load_system_prompt_template()
    system = template.replace("{rubric_snippets}", rubric_snippets)

    client = anthropic.Anthropic()

    # Images first, then the proposer output as structured text
    content: list[dict] = []
    for img_path in image_paths:
        data = img_path.read_bytes()
        b64 = base64.standard_b64encode(data).decode()
        media_type = _MEDIA_TYPES.get(img_path.suffix.lower(), "image/jpeg")
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        })

    content.append({
        "type": "text",
        "text": (
            "Here is the proposer agent's full output for the card shown above:\n\n"
            f"```json\n{json.dumps(proposer_appraisal, indent=2)}\n```\n\n"
            "Please audit this appraisal against the three failure-mode checks in your instructions "
            "and return your verdict as a single JSON object. Return only the JSON, no other text."
        ),
    })

    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        system=system,
        messages=[{"role": "user", "content": content}],
    )

    raw = response.content[0].text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    if match:
        raw = match.group(1)

    parsed = json.loads(raw)
    return {
        "review": parsed,
        "model": MODEL,
        "prompt_version": prompt_version,
        "raw_response": raw,
        "rag_chunk_ids": rag_chunk_ids,
    }
