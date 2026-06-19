"""
RAG retriever. Loads the bge-small embedding index on first call.
The model (~90 MB) is downloaded from HuggingFace on first use.
"""
import json
import numpy as np
from pathlib import Path

ROOT = Path(__file__).parent.parent
CHUNKS_PATH = ROOT / "rag" / "chunks.jsonl"
INDEX_DIR = ROOT / "rag" / "index"

_chunks: list[dict] | None = None
_embeddings: "np.ndarray | None" = None
_model = None


def _load() -> None:
    global _chunks, _embeddings, _model
    if _chunks is not None:
        return
    if not is_available():
        raise RuntimeError(
            "RAG index not built. Run: python scripts/ingest_rubric.py"
        )
    from sentence_transformers import SentenceTransformer

    _model = SentenceTransformer("BAAI/bge-small-en-v1.5")
    _embeddings = np.load(INDEX_DIR / "embeddings.npy")
    _chunks = [
        json.loads(line)
        for line in CHUNKS_PATH.read_text().splitlines()
        if line.strip()
    ]


def is_available() -> bool:
    return CHUNKS_PATH.exists() and (INDEX_DIR / "embeddings.npy").exists()


def retrieve(query: str, k: int = 4, rubric: str | None = None) -> list[dict]:
    """
    Return the top-k chunks most similar to query.
    If rubric is "PSA" or "ACE", restrict results to that rubric only.
    Each returned chunk contains: id, rubric, pillar, rubric_ref, heading, text.
    """
    _load()
    q_emb = _model.encode([query], normalize_embeddings=True)[0]

    if rubric:
        indices = [i for i, c in enumerate(_chunks) if c.get("rubric") == rubric]
        if not indices:
            return []
        sub_emb = _embeddings[indices]
        scores = sub_emb @ q_emb
        top_local = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]
        return [_chunks[indices[i]] for i in top_local]

    scores = _embeddings @ q_emb
    top_indices = np.argsort(scores)[::-1][:k]
    return [_chunks[int(i)] for i in top_indices]
