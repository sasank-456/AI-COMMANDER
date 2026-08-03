"""Tests for embedding generation and ChromaDB persistence."""

from datetime import datetime, timezone

import pytest

from src.config import EMBEDDING_DIM
from src.embeddings import (
    embed_events,
    fetch_all,
    get_or_create_collection,
    load_embedding_model,
    query_by_filter,
    upsert_embeddings,
)
from src.schema import IncidentEvent


@pytest.fixture(scope="module")
def model():
    return load_embedding_model()


def _event(ts_minute: int, service: str, incident: str, message: str) -> IncidentEvent:
    return IncidentEvent(
        timestamp=datetime(2026, 7, 4, 12, ts_minute, 0, tzinfo=timezone.utc),
        service=service,
        signal_type="log",
        severity="warning",
        message=message,
        incident_id=incident,
        ground_truth_root_cause="adservice",
    )


@pytest.fixture()
def sample_events() -> list[IncidentEvent]:
    return [
        _event(0, "frontend", "inc-1", "connection refused to adservice:9555"),
        _event(1, "adservice", "inc-1", "OutOfMemoryError: Java heap space"),
        _event(2, "checkoutservice", "inc-2", "payment call timed out after 5s"),
        _event(3, "cartservice", "inc-2", "redis connection pool exhausted"),
    ]


def test_embed_events_produces_correct_vector_dimension(model, sample_events):
    records = embed_events(sample_events, model)
    assert len(records) == 4
    for r in records:
        assert len(r["embedding"]) == EMBEDDING_DIM


def test_embed_events_generates_deterministic_ids(model, sample_events):
    ids_a = [r["id"] for r in embed_events(sample_events, model)]
    ids_b = [r["id"] for r in embed_events(list(sample_events), model)]
    assert ids_a == ids_b
    assert len(set(ids_a)) == len(ids_a)  # unique
    # Ids embed incident + timestamp + stable content hash — no process salt.
    assert ids_a[0].startswith("inc-1_2026-07-04T12:00:00+00:00_")


def test_embed_events_metadata_fields(model, sample_events):
    record = embed_events(sample_events, model)[0]
    meta = record["metadata"]
    assert meta["incident_id"] == "inc-1"
    assert meta["service"] == "frontend"
    assert meta["signal_type"] == "log"
    assert meta["severity"] == "warning"
    assert meta["timestamp"] == "2026-07-04T12:00:00+00:00"
    assert meta["ground_truth_root_cause"] == "adservice"


def test_upsert_embeddings_is_idempotent_no_duplicates_on_rerun(
    model, sample_events, tmp_path
):
    collection = get_or_create_collection(str(tmp_path / "chroma"), "test_coll")
    records = embed_events(sample_events, model)
    n1 = upsert_embeddings(collection, records, batch_size=2)
    count_after_first = collection.count()
    n2 = upsert_embeddings(collection, records, batch_size=2)
    count_after_second = collection.count()
    assert n1 == n2 == len(records)
    assert count_after_first == count_after_second == len(records)


def test_query_by_filter_returns_only_matching_incident_id(model, sample_events, tmp_path):
    collection = get_or_create_collection(str(tmp_path / "chroma"), "test_coll")
    upsert_embeddings(collection, embed_events(sample_events, model))
    results = query_by_filter(collection, incident_id="inc-1")
    assert len(results) == 2
    assert all(r["metadata"]["incident_id"] == "inc-1" for r in results)
    assert all(len(r["embedding"]) == EMBEDDING_DIM for r in results)


def test_query_by_filter_returns_only_matching_service(model, sample_events, tmp_path):
    collection = get_or_create_collection(str(tmp_path / "chroma"), "test_coll")
    upsert_embeddings(collection, embed_events(sample_events, model))
    results = query_by_filter(collection, service="cartservice")
    assert len(results) == 1
    assert results[0]["metadata"]["service"] == "cartservice"
    assert "redis" in results[0]["document"]


def test_query_by_filter_respects_time_range(model, sample_events, tmp_path):
    collection = get_or_create_collection(str(tmp_path / "chroma"), "test_coll")
    upsert_embeddings(collection, embed_events(sample_events, model))
    results = query_by_filter(
        collection,
        time_range=("2026-07-04T12:01:00+00:00", "2026-07-04T12:02:00+00:00"),
    )
    services = sorted(r["metadata"]["service"] for r in results)
    assert services == ["adservice", "checkoutservice"]  # minutes 1 and 2 inclusive


def test_query_by_filter_combines_filters(model, sample_events, tmp_path):
    collection = get_or_create_collection(str(tmp_path / "chroma"), "test_coll")
    upsert_embeddings(collection, embed_events(sample_events, model))
    results = query_by_filter(
        collection,
        incident_id="inc-2",
        service="cartservice",
        time_range=("2026-07-04T12:00:00+00:00", "2026-07-04T12:59:00+00:00"),
    )
    assert len(results) == 1
    assert results[0]["metadata"]["service"] == "cartservice"


def test_fetch_all_paginates_completely(model, sample_events, tmp_path):
    collection = get_or_create_collection(str(tmp_path / "chroma"), "test_coll")
    upsert_embeddings(collection, embed_events(sample_events, model))
    # batch_size=2 forces pagination across 4 records.
    fetched = fetch_all(collection, batch_size=2)
    assert len(fetched["ids"]) == len(sample_events)
    assert len(set(fetched["ids"])) == len(sample_events)  # no dup pages
    assert len(fetched["embeddings"]) == len(sample_events)
    assert len(fetched["metadatas"]) == len(sample_events)


def test_get_or_create_collection_does_not_wipe_existing(model, sample_events, tmp_path):
    path = str(tmp_path / "chroma")
    collection = get_or_create_collection(path, "test_coll")
    upsert_embeddings(collection, embed_events(sample_events, model))
    # Re-opening must preserve previously stored records.
    reopened = get_or_create_collection(path, "test_coll")
    assert reopened.count() == len(sample_events)
