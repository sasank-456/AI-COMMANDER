# Project Completion Summary

*AI Incident Commander — Phases 0 through 7. Every figure below is measured by a script in
this repository and traceable to the document named beside it. Where a number carries a
confidence interval, it is a Wilson 95% interval; where a component is unbuilt or unmeasured,
it is listed as such rather than omitted.*

## Headline Numbers

| Phase | Metric | Value | Source |
|---|---|---|---|
| 1 | Root-cause category cluster overlap (all pairs) | ≥ 98% | `docs/embedding_validation.md` |
| 3 | Top-3 hit rate, causal ranker vs naive baseline | **56.7% vs 13.3%** | `docs/eval_results.md` |
| 3 | Clean false-confidence rate (tuned weights) | 30.8% (CI 12.7–57.6%) | `docs/adversarial_results.md` |
| 4 | Summarizer hedge rate when the ranker flags low confidence | 30% | `docs/finetune_results.md` |
| 5 | Adversarial fooled rate — flapping | 37.3% (CI 30.0–45.3%) | `docs/adversarial_results.md` |
| 5 | Adversarial fooled rate — spurious v1 | 42.0% (CI 34.4–50.0%) | `docs/adversarial_results.md` |
| 5 | Adversarial fooled rate — **spurious v2** | **41.3% (CI 33.8–49.3%)** | `docs/adversarial_results.md` |
| 5 | Naive baseline fooled rate, all conditions | 0.0% (CI 0.0–2.5%) | `docs/adversarial_results.md` |
| 5 | **Natural-timing accidental fooling** | **0.0–0.7%** | `docs/adversarial_results.md` |
| 5 | Embedding attack strength achieved (v2) | 0.4757 cosine = 77% of the 0.6217 genuine ceiling | `docs/adversarial_results.md` |
| 5 | Clean-accuracy vs robustness correlation across 231 weight vectors | r = +0.512 to +0.534 | `docs/adversarial_results.md` |
| 6 | Structural escalation capture — flapping | **8/8** | `docs/latency_report.md` |
| 6 | Structural escalation capture — spurious | **10/11 (90.9%)** | `docs/latency_report.md` |
| 6 | Escalation rate, clean vs adversarial | 66.7% → 83.3–93.3% | `docs/latency_report.md` |
| 6 | Escalation rate on committed incidents, clean vs adversarial | 23.1% → 50.0–60.0% | `docs/latency_report.md` |
| 6 | Ranker leg latency (p50) | 7.9 ms | `docs/latency_report.md` |
| 6 | **Escalation latency p50 (warm model)** | **6.6–7.9 s** | `docs/latency_report.md` |
| 7 | Escalation latency observed live — first call of a session | 21.25 s | this document, §Live run |
| 7 | Escalation latency observed live — warm | 7.42 s | this document, §Live run |

## What Was Genuinely Solved

**A causal ranker that substantially beats the embedding-only baseline.** 56.7% vs 13.3%
top-3 hit rate on 30 frozen, hash-verified incidents. The gap is not an artifact of
measurement: Phase 5 re-derived both numbers through a single shared code path and reproduced
them exactly, which also proves the locally computed MiniLM vectors occupy the same space as
Phase 2's stored centroids.

**Transparent scoring.** Every ranked candidate carries its full component breakdown
(`component_contributions`, `component_weights_used`) at runtime. No ranked output is ever a
bare number — which is what made the adversarial mechanism diagnosable at all.

**An adversarial evaluation that survives scrutiny.** Frozen, SHA-256-hashed test sets built
by augmenting — never resampling — the same 30 incidents, five seeds, Wilson intervals on
every published rate, and a control arm that separates exploitability from incidence. The
hardening pass overturned two of its own earlier numbers: the published single-seed flapping
figure of 26.7% understated exposure by 10.7pp and fell outside the pooled interval, and the
published 80.0% flapping false-confidence rate overstated it (pooled: 63.4%, CI 48.1–76.4%).

**A measured escalation trigger.** `embedding_signal_absent` fires on 0/30 clean incidents
while catching 8/8 flapping-fooled and 10/11 spurious-fooled ones. It came from Phase 5's own
margin decomposition — the embedding term was negative for every injected winner — rather than
from intuition, which matters given that the intuitive indicators failed (below).

**Falsification of the project's own prior claims, by measurement.** Three separate times a
documented conclusion did not survive a harder test, and in each case the measurement won:

- The Phase 3 "leaf-node suppression" blind spot does not reproduce (emailservice reaches
  top-3 in 60.0% of its incidents vs 56.7% overall — at or above average).
- The "0.65 graph weight amplifies the error" assertion was never measured; the 231-point
  sweep now shows mean exposure rising from 0.5% at graph weight 0.00 to 17.7% at 0.80, with
  the adopted 0.65 at 11.6%.
- Two of the three structural escalation indicators Phase 5 recommended are dead (below).

## What Remains Open, By Design Disclosure Not Oversight

**Hedge calibration: BLOCKED.** Phase 4's LoRA adapter weights are absent from
`models/incident_summarizer_lora/` — no `adapter_model.safetensors`. The third leg of the
compounded risk (does a confidently-wrong ranking get written up in confident prose?) could
not be measured in Phase 5 and cannot be measured now. No substitute model was used, because
another model's hedging behaviour is not comparable to the fine-tune Phase 4 measured.

**Fast-path summarizer: still absent as of Phase 7 completion.** Verified at Phase 7 start and
again during the live run: the adapter weights do not exist and `incident-summarizer` is not
served by Ollama. The dashboard renders an explicit *"Summarization unavailable — LoRA adapter
not yet trained (Phase 4 gap)"* state. This is the expected final state for this phase, not a
defect introduced by it.

**Two of three originally-proposed structural escalation indicators: confirmed dead.** The
first Phase 6 implementation escalated 100% of every condition including clean, which is no
cost control at all. Measurement explained why, and the replacements were chosen from data:

| Indicator | Measured behaviour | Status |
|---|---|---|
| `flapping_signature_detected` (any service ≥ 3 criticals) | fired on **30/30 clean** incidents — real streams have services emitting a median of 28 criticals | recalibrated to the top-1 service at the p90 threshold; still captures nothing the working trigger misses |
| `graph_position_contradiction` | **never fires** — the graph has 12 nodes, so "> 2 hops from other alerting services" is unreachable | dead |
| `single_signal_dominance` | fires **4/30 clean vs 2/30 injected** — backwards | dead; injections win on *two* signals (timestamp AND graph), not one |
| `embedding_signal_absent` | **0/30 clean, 8/8 and 10/11 capture** | the working replacement |

**Embedding-attack ceiling: tested to 77%, not 100%.** The v2 attack reached 0.4757 cosine
against a 0.6217 genuine ceiling. The embedding signal still resisted (margin −0.00887, still
negative), but "embedding resisted a materially stronger attack" is a weaker claim than
"embedding cannot be exploited", and only the weaker one is supported. Closing the gap needs an
injector drawing from the same incident, or text optimised against the centroid directly —
neither was built.

**Escalated-analysis accuracy: unmeasured.** Phase 6 measured how often escalation correctly
*fires*, never whether the larger model's analysis is *right*. This remains true and is the
open item; nothing in the verification pass measured it.

*Corrected 2026-07-31.* This section previously reported that `llama3.2:3b` returned
unparseable output with every field empty. That was a code defect, not a property of the
model. `escalation_path_analysis` called `generate_via_ollama`, which relies on the
Modelfile for its system prompt — but that Modelfile belongs to the fine-tuned
`incident-summarizer`, and the stock escalation model has none, so the JSON contract was
never sent and the model's prose was parsed as JSON. `generate_via_ollama` now takes
`force_json` and the escalation caller passes it. Escalation output parses on every run.
The output is nonetheless of low quality — a representative live response gave
`what_broke: "ip-192-168-6-79… adservice"` and `blast_radius: "0.4"` — which is exactly why
"accuracy is unmeasured" is the standing finding, and why the dashboard still labels the
second opinion **unvalidated**. The "escalation output unusable" state remains in the UI as
a guard for genuine parse failures.

**Chroma store repopulated (was empty).** `data/processed/chroma_store` held 0 embedding
rows, which silently broke `run_eval.py` — it sources alert embeddings via
`query_by_filter`. Restored on 2026-07-31 to **175,631** records; `query_by_filter` returns
5,868 for `re3-ob_adservice_f3_1`, matching Phase 1's recorded retrieval proof exactly. The
LoRA checkpoints still contain configs and tokenizers but no weights, so Phase 4/4b remain
unreproducible for the separate reason recorded above.

## Live Run — Phase 7 Verification

A real end-to-end run against `re3-ob_emailservice_f4_3`, streamed through the WebSocket
server to a client that recorded every frame:

| Observation | Result |
|---|---|
| Graph topology served | 12 nodes, 16 edges (the measured Phase 0 topology, unpadded) |
| Injected services in the incident | `adservice`, `redis` |
| Escalation triggers observed across all frames | `embedding_signal_absent`, `low_confidence` |
| Dead triggers observed | **none** |
| Escalation latency, first call of the session | **21,250 ms** |
| Escalation latency, warm | **7,420 ms** |
| Summary panel state | `available: false` with the Phase 4 reason |
| Escalation analysis content | *(at the time)* unparseable — `_parse_error: "no JSON object in output"`; root-caused to a prompt-contract defect and fixed 2026-07-31, see above |

The 21.25 s first call is roughly 3× Phase 6's 6.6–7.9 s p50 because it includes loading
`llama3.2:3b` into memory; the warm 7.42 s lands inside the measured band. Both are reported
because a demo's first escalation is the one an audience actually sees, and quoting only the
warm figure would understate it.

## What The Dashboard Demonstrates vs. What It Cannot Yet Claim

**It demonstrates:**

- The full pipeline catching a deliberately-constructed worst-case attack: the naive baseline
  fails, the causal fast path is confidently fooled by an injected alert on `redis`
  (margin 0.0897, `low_confidence` false — Phase 3's gate would have passed it), and Phase 6's
  `embedding_signal_absent` trigger escalates it anyway.
- Real per-candidate score breakdowns, so a viewer can see the winner won on graph and
  timestamp with the embedding term contributing almost nothing.
- Real escalation latency, ticking in real seconds, never scaled by the replay speed control.
- The true dependency topology at its real 12-node size, with injected nodes visually
  distinguished from genuinely alerting ones.

**It cannot claim:**

- **Confidence-calibrated summarization.** That component is unbuilt. The summary panel is
  empty by design and says why.
- **That escalation corrects the answer.** It flags. Whether the larger model then produces
  the right answer was never evaluated, and in the live run its output was unusable. The panel
  labels the second opinion unvalidated.
- **That this failure rate is typical.** The demo incident is a deliberately-constructed worst
  case. Under natural timing the same injections fool the ranker 0.0–0.7% of the time versus
  41.3% here, and the dashboard states this on screen.
- **Generalisation beyond this dataset.** Every number comes from 30 incidents of RCAEval
  RE3-OB. n = 30 means one incident moves any rate by 3.3pp, which is why intervals are
  mandatory throughout and why the weight-frontier trade was declined as unresolvable.

## Running It

```
python src/run_adversarial_eval.py      # Phase 5 (writes docs/adversarial_results.md)
python src/run_latency_bench.py         # Phase 6 (writes docs/latency_report.md)
python src/demo_incident_selector.py    # Phase 7 selection
python src/websocket_server.py          # backend on 127.0.0.1:8000
cd frontend && npm install && npm run dev
```

Both eval scripts cache their measurements and accept `--from-cache` to regenerate their
documents without re-running the sweeps. Nothing in this project calls a hosted API; the
escalation path is a local Ollama model.
