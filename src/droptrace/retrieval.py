"""Search the change log with keywords (BM25) and meaning (embeddings), then merge the two lists."""
import re
from functools import lru_cache

import numpy as np
from rank_bm25 import BM25Okapi

EMBED_MODEL = "BAAI/bge-small-en-v1.5"


@lru_cache(maxsize=1)
def _embedder():
    from fastembed import TextEmbedding
    return TextEmbedding(EMBED_MODEL)


@lru_cache(maxsize=4096)
def embed(text: str) -> np.ndarray:
    v = next(iter(_embedder().embed([text])))
    return v / np.linalg.norm(v)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def hybrid_search(query: str, docs: list[dict], k: int = 5) -> list[dict]:
    """Reciprocal rank fusion of BM25 and dense search over change-log entries."""
    if not docs or not query.strip():
        return []
    texts = [f"{d['title']}. {d['body']}" for d in docs]
    bm = BM25Okapi([_tokens(t) for t in texts]).get_scores(_tokens(query))
    dense = np.array([embed(t) @ embed(query) for t in texts])
    score = np.zeros(len(docs))
    for s in (bm, dense):
        for rank, i in enumerate(np.argsort(-s, kind="stable")):
            score[i] += 1 / (60 + rank)
    return [docs[i] for i in np.argsort(-score, kind="stable")[:k]]
