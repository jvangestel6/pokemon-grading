#!/usr/bin/env python3
"""
Build the RAG index from rag/corpus/ documents.

Run once after any corpus change:
    python scripts/ingest_rubric.py

Outputs:
    rag/chunks.jsonl         — parsed, tagged chunks
    rag/index/embeddings.npy — normalized bge-small embeddings
    rag/index/metadata.json  — chunk metadata (id, rubric, pillar, rubric_ref)
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
CORPUS_DIR = ROOT / "rag" / "corpus"
CHUNKS_PATH = ROOT / "rag" / "chunks.jsonl"
INDEX_DIR = ROOT / "rag" / "index"


def parse_document(path: Path) -> list[dict]:
    """
    Split a markdown document into chunks at H2 boundaries.
    Extracts rubric_ref from heading text: '## Title (rubric_ref: ID)'.
    Tags each chunk with rubric (PSA|ACE) and pillar.
    """
    text = path.read_text()
    rubric = "PSA" if "psa" in path.name.lower() else "ACE"

    # Split on H2 headings (keeping the heading in each section)
    raw_sections = re.split(r"\n(?=## )", text)

    chunks = []
    for section in raw_sections:
        section = section.strip()
        if not section:
            continue
        lines = section.split("\n")
        heading_line = lines[0].lstrip("#").strip()
        body = "\n".join(lines[1:]).strip()

        # Extract rubric_ref from parenthetical
        ref_match = re.search(r"\(rubric_ref:\s*([\w-]+)\)", heading_line)
        rubric_ref = ref_match.group(1) if ref_match else None

        # Strip the rubric_ref annotation from the display heading
        clean_heading = re.sub(r"\s*\(rubric_ref:[^)]+\)", "", heading_line).strip()

        # Detect pillar from heading text
        h = heading_line.lower()
        if "centering" in h:
            pillar = "centering"
        elif "corner" in h:
            pillar = "corners"
        elif "edge" in h:
            pillar = "edges"
        elif "surface" in h:
            pillar = "surface"
        else:
            pillar = "overview"

        chunks.append(
            {
                "rubric_ref": rubric_ref,
                "rubric": rubric,
                "pillar": pillar,
                "heading": clean_heading,
                "text": f"{clean_heading}\n\n{body}",
                "source": path.name,
            }
        )
    return chunks


def main() -> None:
    try:
        import numpy as np
        from sentence_transformers import SentenceTransformer
    except ImportError:
        print("Missing dependencies. Run: pip install sentence-transformers numpy")
        sys.exit(1)

    print("Parsing corpus documents...")
    all_chunks: list[dict] = []
    for doc in sorted(CORPUS_DIR.glob("*.md")):
        if doc.name == "SOURCES.md":
            continue
        chunks = parse_document(doc)
        print(f"  {doc.name}: {len(chunks)} chunks")
        all_chunks.extend(chunks)

    if not all_chunks:
        print("No chunks found — check rag/corpus/ for .md files.")
        sys.exit(1)

    for i, chunk in enumerate(all_chunks):
        chunk["id"] = f"chunk-{i:04d}"

    print(f"\nTotal chunks: {len(all_chunks)}")
    print("Loading embedding model (BAAI/bge-small-en-v1.5) — downloads ~90 MB on first run...")
    model = SentenceTransformer("BAAI/bge-small-en-v1.5")

    texts = [c["text"] for c in all_chunks]
    print("Embedding chunks...")
    embeddings = model.encode(texts, show_progress_bar=True, normalize_embeddings=True)

    # Save chunks
    CHUNKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CHUNKS_PATH, "w") as f:
        for chunk in all_chunks:
            f.write(json.dumps(chunk) + "\n")
    print(f"\nSaved {len(all_chunks)} chunks → {CHUNKS_PATH.relative_to(ROOT)}")

    # Save index
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    np.save(INDEX_DIR / "embeddings.npy", embeddings)
    metadata = [
        {
            "id": c["id"],
            "rubric": c["rubric"],
            "pillar": c["pillar"],
            "rubric_ref": c["rubric_ref"],
            "heading": c["heading"],
        }
        for c in all_chunks
    ]
    (INDEX_DIR / "metadata.json").write_text(json.dumps(metadata, indent=2))
    print(f"Saved index → {INDEX_DIR.relative_to(ROOT)}/")
    print("\nDone. Start the server to use RAG retrieval automatically.")


if __name__ == "__main__":
    main()
