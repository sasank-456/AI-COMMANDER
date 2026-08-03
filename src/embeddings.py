"""Embedding generation and ChromaDB persistence for incident events.

Local-only: embeddings come from a sentence-transformers model loaded on
this machine. No hosted embedding APIs.

ID determinism note: the phase contract sketched ids built with Python's
builtin hash(), but hash() of a str is salted per process (PYTHONHASHSEED),
which would break the required cross-run determinism. A truncated SHA-1
of the message is used instead — stable across processes and machines.
"""

import hashlib
import logging
import time
from datetime import datetime, timezone
from functools import lru_cache

import chromadb

from src.config import (
    CHROMA_COLLECTION_NAME,
    EMBED_BATCH_SIZE,
    EMBEDDING_MODEL_NAME,
    LATENCY_BENCH_BATCH,
    LATENCY_BENCH_SINGLES,
    UPSERT_BATCH_SIZE,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


class _TransformersEncoder:
    """A SentenceTransformer-compatible encoder built on plain `transformers`.

    Used only when `sentence_transformers` cannot be imported. On this machine
    it imports `datasets`, which imports `pyarrow.dataset`, which is blocked by
    a Windows Application Control policy — so the dependency is unavailable for
    reasons that have nothing to do with the model itself.

    This reproduces exactly what SentenceTransformer applies for
    all-MiniLM-L6-v2 — Transformer -> mean pooling over the attention mask ->
    L2 normalize — so vectors land in the same space as the stored Phase 1
    embeddings and the Phase 2 centroids. That is the same pipeline
    `src/adversarial_eval.py::_encode` already uses, and Phase 5 verified the
    equivalence empirically by re-deriving Phase 3's clean numbers with it.
    """

    def __init__(self, model_name: str):
        import torch
        from transformers import AutoModel, AutoTokenizer

        self._torch = torch
        self._tokenizer = AutoTokenizer.from_pretrained(model_name)
        self._model = AutoModel.from_pretrained(model_name)
        self._model.eval()
        self.max_seq_length = 256

    def encode(
        self,
        sentences,
        batch_size: int = EMBED_BATCH_SIZE,
        show_progress_bar: bool = False,
        convert_to_numpy: bool = True,
        **_ignored,
    ):
        import numpy as np

        if isinstance(sentences, str):
            sentences = [sentences]
        sentences = list(sentences)

        torch = self._torch
        vectors: list[list[float]] = []
        for start in range(0, len(sentences), batch_size):
            batch = sentences[start : start + batch_size]
            encoded = self._tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=self.max_seq_length,
                return_tensors="pt",
            )
            with torch.no_grad():
                output = self._model(**encoded)
            mask = encoded["attention_mask"].unsqueeze(-1).float()
            pooled = (output.last_hidden_state * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            normalized = torch.nn.functional.normalize(pooled, p=2, dim=1)
            vectors.extend(normalized.tolist())
            if show_progress_bar:
                logger.info("Encoded %d/%d texts", min(start + batch_size, len(sentences)), len(sentences))

        return np.asarray(vectors, dtype=np.float32) if convert_to_numpy else vectors


@lru_cache(maxsize=2)
def load_embedding_model(model_name: str = EMBEDDING_MODEL_NAME):
    """Load and return the local embedding model. lru_cache makes this a
    singleton per model name — downstream calls never reload the model.

    Prefers sentence-transformers; falls back to an equivalent transformers
    pipeline when it is unimportable, so a broken optional dependency cannot
    take down every embedding-dependent phase. The fallback is logged loudly,
    never silent — which encoder produced a vector is an auditable fact.
    """
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:  # ImportError, or a DLL failure raised as OSError
        logger.warning(
            "sentence_transformers unavailable (%s: %s) — falling back to the "
            "equivalent transformers mean-pool pipeline for %s.",
            type(exc).__name__,
            exc,
            model_name,
        )
        return _TransformersEncoder(model_name)

    logger.info("Loading embedding model %s (first call only)…", model_name)
    return SentenceTransformer(model_name)


def _stable_message_hash(message: str) -> str:
    """Process-stable content hash (Python's builtin hash() is salted)."""
    return hashlib.sha1(message.encode("utf-8")).hexdigest()[:16]


def event_id(event: IncidentEvent) -> str:
    """Deterministic unique id: incident + timestamp + message hash."""
    return f"{event.incident_id}_{event.timestamp.isoformat()}_{_stable_message_hash(event.message)}"


def _epoch(ts: datetime) -> float:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.timestamp()


def embed_events(events: list[IncidentEvent], model) -> list[dict]:
    """Embed event.message for each event.

    Returns one dict per unique event id (identical ids — same incident,
    timestamp, and message text — are exact duplicates by construction
    and are collapsed; the collapse count is logged, never silent).
    Metadata carries both ISO timestamp (readable) and timestamp_epoch
    (float, filterable with Chroma's numeric operators).
    """
    unique: dict[str, IncidentEvent] = {}
    collapsed = 0
    for event in events:
        eid = event_id(event)
        if eid in unique:
            collapsed += 1
        else:
            unique[eid] = event
    if collapsed:
        logger.info(
            "Collapsed %d exact-duplicate events (same incident, timestamp, message) "
            "into %d unique ids.",
            collapsed,
            len(unique),
        )

    ids = list(unique.keys())
    # Encode each distinct message text once; identical texts across
    # different events share one vector (embeddings are pure functions
    # of the text).
    distinct_texts = list({unique[eid].message for eid in ids})
    distinct_texts.sort()  # deterministic encode order
    vectors = model.encode(
        distinct_texts,
        batch_size=EMBED_BATCH_SIZE,
        show_progress_bar=len(distinct_texts) > 10_000,
        convert_to_numpy=True,
    )
    vector_by_text = dict(zip(distinct_texts, vectors))
    logger.info(
        "Encoded %d distinct message texts for %d unique events",
        len(distinct_texts),
        len(ids),
    )

    records: list[dict] = []
    for eid in ids:
        event = unique[eid]
        vector = vector_by_text[event.message]
        records.append(
            {
                "id": eid,
                "embedding": vector.tolist(),
                "document": event.message,
                "metadata": {
                    "incident_id": event.incident_id,
                    "service": event.service,
                    "signal_type": event.signal_type,
                    "severity": event.severity,
                    "timestamp": event.timestamp.isoformat(),
                    "timestamp_epoch": _epoch(event.timestamp),
                    "ground_truth_root_cause": event.ground_truth_root_cause or "unknown",
                },
            }
        )
    return records


def get_or_create_collection(
    chroma_path: str,
    collection_name: str = CHROMA_COLLECTION_NAME,
) -> "chromadb.Collection":
    """Open (or create) the named collection in a persistent client.

    Never wipes an existing collection — upsert-safe by construction.
    """
    client = chromadb.PersistentClient(path=chroma_path)
    return client.get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )


def upsert_embeddings(
    collection: "chromadb.Collection",
    embedded_records: list[dict],
    batch_size: int = UPSERT_BATCH_SIZE,
) -> int:
    """Batch-upsert records keyed by their deterministic ids.

    Chroma's upsert overwrites existing ids, so re-running on the same
    input never duplicates entries. Returns the number of records sent.
    """
    total = 0
    for start in range(0, len(embedded_records), batch_size):
        batch = embedded_records[start : start + batch_size]
        collection.upsert(
            ids=[r["id"] for r in batch],
            embeddings=[r["embedding"] for r in batch],
            documents=[r["document"] for r in batch],
            metadatas=[r["metadata"] for r in batch],
        )
        total += len(batch)
    return total


def query_by_filter(
    collection: "chromadb.Collection",
    incident_id: str | None = None,
    service: str | None = None,
    time_range: tuple[str, str] | None = None,
    n_results: int = 50,
) -> list[dict]:
    """Pull records by metadata filter (any single field or combination).

    time_range is a pair of ISO-8601 strings (inclusive bounds), matched
    against the numeric timestamp_epoch metadata field. Returns dicts of
    {id, embedding, document, metadata}.
    """
    clauses: list[dict] = []
    if incident_id is not None:
        clauses.append({"incident_id": incident_id})
    if service is not None:
        clauses.append({"service": service})
    if time_range is not None:
        start_iso, end_iso = time_range
        start = _epoch(datetime.fromisoformat(start_iso))
        end = _epoch(datetime.fromisoformat(end_iso))
        clauses.append({"timestamp_epoch": {"$gte": start}})
        clauses.append({"timestamp_epoch": {"$lte": end}})

    if not clauses:
        where = None
    elif len(clauses) == 1:
        where = clauses[0]
    else:
        where = {"$and": clauses}

    result = collection.get(
        where=where,
        limit=n_results,
        include=["embeddings", "documents", "metadatas"],
    )
    return [
        {
            "id": rid,
            "embedding": list(emb),
            "document": doc,
            "metadata": meta,
        }
        for rid, emb, doc, meta in zip(
            result["ids"], result["embeddings"], result["documents"], result["metadatas"]
        )
    ]


def fetch_all(
    collection: "chromadb.Collection",
    batch_size: int = 10_000,
) -> dict:
    """Paginated full-collection fetch (ids, embeddings, metadatas).

    A single unbounded collection.get() exceeds sqlite's bound-variable
    limit on large collections ("too many SQL variables"), so this pages
    through with limit/offset and concatenates.
    """
    ids: list[str] = []
    embeddings: list = []
    metadatas: list[dict] = []
    offset = 0
    while True:
        page = collection.get(
            limit=batch_size,
            offset=offset,
            include=["embeddings", "metadatas"],
        )
        if not page["ids"]:
            break
        ids.extend(page["ids"])
        embeddings.extend(page["embeddings"])
        metadatas.extend(page["metadatas"])
        offset += len(page["ids"])
    return {"ids": ids, "embeddings": embeddings, "metadatas": metadatas}


def measure_latency(model, sample_messages: list[str]) -> dict:
    """Measured embedding latency on this hardware.

    Returns {"single_mean_ms": float, "batch100_total_ms": float,
    "n_singles": int, "batch_size": int}. Uses real messages from the
    dataset, not synthetic strings.
    """
    singles = sample_messages[:LATENCY_BENCH_SINGLES]
    batch = sample_messages[:LATENCY_BENCH_BATCH]

    model.encode(["warmup"])  # exclude one-time lazy init from timings

    t0 = time.perf_counter()
    for message in singles:
        model.encode([message], convert_to_numpy=True)
    single_mean_ms = (time.perf_counter() - t0) * 1000 / len(singles)

    t0 = time.perf_counter()
    model.encode(batch, batch_size=len(batch), convert_to_numpy=True)
    batch_total_ms = (time.perf_counter() - t0) * 1000

    return {
        "single_mean_ms": single_mean_ms,
        "batch100_total_ms": batch_total_ms,
        "n_singles": len(singles),
        "batch_size": len(batch),
    }
