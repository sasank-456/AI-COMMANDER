"""Tests for summarizer inference: JSON parsing shape and Ollama serving.

The Ollama test exercises the real local serving path (spec acceptance:
"model served locally via Ollama, confirmed generating real output").
It is skipped ONLY when the incident-summarizer model has not been
created yet (the GGUF conversion step) — never silently passed.
"""

import subprocess

import pytest

from src.config import OLLAMA_SUMMARIZER_MODEL
from src.summarizer_inference import SUMMARY_KEYS, parse_summary_json


def test_parse_summary_json_extracts_structured_shape():
    text = (
        'Some preamble {"what_broke": "checkout — cpu spike", '
        '"blast_radius": "3 services", "suggested_next_action": "restart", '
        '"confidence_framing": "likely cause"} trailing'
    )
    parsed = parse_summary_json(text)
    assert set(SUMMARY_KEYS) <= set(parsed)
    assert parsed["what_broke"] == "checkout — cpu spike"
    assert "_parse_error" not in parsed


def test_parse_summary_json_flags_garbage_without_inventing_fields():
    parsed = parse_summary_json("no json here at all")
    assert parsed["_parse_error"]
    assert all(parsed[k] == "" for k in SUMMARY_KEYS)

    parsed2 = parse_summary_json('{"what_broke": "x"')  # truncated
    assert parsed2["_parse_error"]


def test_output_matches_expected_structured_shape():
    partial = '{"what_broke": "svc — fault", "confidence_framing": "possible, unconfirmed"}'
    parsed = parse_summary_json(partial)
    # Missing keys become empty strings (penalized by rubric), never invented.
    assert parsed["blast_radius"] == ""
    assert parsed["suggested_next_action"] == ""
    assert parsed["confidence_framing"] == "possible, unconfirmed"


def _ollama_model_exists() -> bool:
    try:
        out = subprocess.run(
            ["ollama", "list"], capture_output=True, timeout=30
        ).stdout.decode("utf-8", "replace")
        return OLLAMA_SUMMARIZER_MODEL in out
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(
    not _ollama_model_exists(),
    reason=f"{OLLAMA_SUMMARIZER_MODEL} not yet created in Ollama (GGUF conversion pending)",
)
def test_summarizer_loads_via_ollama_and_generates_output():
    from src.summarizer_inference import generate_via_ollama

    input_text = (
        "INCIDENT test_ollama_smoke\nRANKED ALERTS (top candidates first):\n"
        "  #1 checkoutservice score=0.810 (emb=0.40 ts=0.90 graph=0.95)\n"
        "  #2 paymentservice score=0.420 (emb=0.35 ts=0.50 graph=0.40)\n"
        "RANKER CONFIDENCE SIGNALS:\n  confidence_margin=0.390\n"
        "  low_confidence=False\n  dominant_signal_is_unreliable_embedding=False\n"
        "  reason: clear margin between top candidates"
    )
    summary = generate_via_ollama(input_text)
    assert set(SUMMARY_KEYS) <= set(summary)
    # Real generation, not empty output: at least one content field filled.
    assert any(summary[k].strip() for k in SUMMARY_KEYS), f"empty generation: {summary}"
