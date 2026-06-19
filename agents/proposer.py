import base64
import json
import re
from pathlib import Path

import anthropic

PROMPT_VERSION = "v2.0-phase2-rag"
MODEL = "claude-sonnet-4-6"

_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _load_system_prompt_template() -> str:
    p = Path(__file__).parent.parent / "prompts" / "proposer.system.md"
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
    """Used when the RAG index hasn't been built yet."""
    text = """### [1] rubric_ref: PSA-centering-1 | rubric: PSA | pillar: centering
Centering

Front: borders must be 55/45 or better in both directions. Back: 75/25 or better. Any worse disqualifies PSA 10.

### [2] rubric_ref: PSA-corners-1 | rubric: PSA | pillar: corners
Corners

All four corners must be perfectly sharp with no fraying, nicking, or wear visible under close inspection. No white corner tips or rounding.

### [3] rubric_ref: PSA-edges-1 | rubric: PSA | pillar: edges
Edges

All four edges must be clean and smooth. No chips, nicks, notches, roughness, or visible wear.

### [4] rubric_ref: PSA-surface-1 | rubric: PSA | pillar: surface
Surface — Front Face

Free of scratches, print defects, stains, creases, dents, or loss of original gloss. Holofoil cards: no holo scratches permitted.

### [5] rubric_ref: ACE-centering-1 | rubric: ACE | pillar: centering
Centering

Front centering within 55/45 on both axes. Back centering within 75/25. Same thresholds as PSA 10.

### [6] rubric_ref: ACE-corners-1 | rubric: ACE | pillar: corners
Corners

All four corners must be sharp with crisp tips. Zero corner wear permitted at ACE 10.

### [7] rubric_ref: ACE-edges-1 | rubric: ACE | pillar: edges
Edges

Edges must be completely clean with no roughness, chips, or damage of any kind.

### [8] rubric_ref: ACE-surface-1 | rubric: ACE | pillar: surface
Surface — Front Face

Surface must be pristine. ACE is particularly strict on holofoil scratches — even hairline holo scratches under direct light are disqualifying."""
    return text, "v1.0-phase1-fallback"


def run_proposer(image_paths: list[Path]) -> dict:
    """
    Run the proposer agent on a list of image files.
    Returns parsed appraisal dict plus model, prompt_version, and rag_chunk_ids.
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
            "Please appraise this Pokémon card and return your assessment as a single JSON "
            "object matching the schema in your instructions. Return only the JSON, no other text."
        ),
    })

    response = client.messages.create(
        model=MODEL,
        max_tokens=2048,
        system=system,
        messages=[{"role": "user", "content": content}],
    )

    raw = response.content[0].text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    if match:
        raw = match.group(1)

    parsed = json.loads(raw)
    return {
        "appraisal": parsed,
        "model": MODEL,
        "prompt_version": prompt_version,
        "raw_response": raw,
        "rag_chunk_ids": rag_chunk_ids,
    }
