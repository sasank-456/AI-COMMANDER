# Final Verification & Fix Report

*Full-pipeline verification pass run 2026-07-31, Phase 0 ingestion through Phase 7 rendered
frontend. Every component below was executed for real in this pass; nothing is carried over
from a previous report. Bugs were fixed at root cause and re-verified by re-running the
affected component. Measured findings were left exactly as measured.*

## Loop Summary

| Component | Iterations to clean | Bugs fixed | Findings confirmed (untouched) |
|---|---|---|---|
| C1 Data loader | 1 | 0 | Rejection accounting is real (2,476 NaN metrics, all reasons populated) |
| C2 Embedding validation / ChromaDB | 2 | 2 | — |
| C3 Ranker | 1 | 0 | Graph score takes few distinct values by design (property of the service, not the alert) |
| C4 Eval harness | 1 | 1 | 56.7% vs 13.3%; 30.8% false confidence; frozen hash `65a9d944…` |
| C5 Fine-tune / summarizer | 1 | 0 | **Hedge calibration BLOCKED** — adapter genuinely absent |
| C6 Adversarial eval | 1 | 0 | Seed 42 spurious_v2 = 36.7%; naive 0.0% structural immunity |
| C7 Routing / latency | 2 | 1 | Escalated-analysis **accuracy** still unmeasured; 3 of 4 structural indicators still dead |
| C8–C10 Servers + WebSocket contract | 1 | 0 | — |
| C11 Frontend components | 3 | 3 | Summarizer unavailable-state renders correctly |
| C12 Full end-to-end playthrough | 1 | 0 | — |

**Totals: 7 bugs fixed, 14 iterations, 0 findings altered.** The 8-iteration cap was never
approached on any single component.

Three of the C11 iterations were spent correcting **my own test assertions**, not product
code — recorded here because the distinction matters: in each case the component was right
and the test was wrong (see "Non-bugs" below).

## Bugs Found and Fixed

### 1. ChromaDB collection was empty — silently broke the entire Phase 3 eval path

**Symptom.** `incident_events` existed with **0 rows**. `run_eval.py` sources every alert
embedding through `query_by_filter`, so with an empty store it had nothing to rank.

**Root cause.** The store had lost its data, and it could not be regenerated because
`load_embedding_model()` imports `sentence_transformers`, which imports `datasets`, which
imports `pyarrow.dataset` — blocked on this machine by a Windows Application Control policy.
A single brittle import path took down every embedding-dependent phase.

**Fix.** `src/embeddings.py` — added `_TransformersEncoder`, a SentenceTransformer-compatible
encoder on plain `transformers` (Transformer → mean-pool over attention mask → L2 normalize),
used only when `sentence_transformers` is unimportable, and **logged loudly, never silently**.
Then repopulated the store using Phase 1 steps 1–5 only, deliberately not re-running steps
6–10 so that no documented clustering finding was overwritten.

**Why this is not a substitution that changes results.** Encoding the same texts through the
fallback and through `adversarial_eval._encode` (the path Phase 5 already validated against
Phase 3's numbers) differs by **0.0** — bit-identical, not merely close.

**Re-verified.** 58,001 distinct texts → 175,631 records. `query_by_filter` returns **5,868**
for `re3-ob_adservice_f3_1` — an exact match to the retrieval proof recorded in
`docs/embedding_validation.md`. A real record was inspected field by field: 384-dim, L2 norm
1.0, all seven metadata fields populated. All three filter modes work (incident;
incident+service; numeric `time_range` → 2,935 of 5,868).

### 2. `docs/eval_results.md` was stale and internally contradictory

**Symptom.** Its headline table reported a 46.7% causal top-3 hit rate while its own weight-
tuning section adopted (0.05, 0.30, 0.65) at 56.7%. Every other document in the project
already cited 56.7%.

**Root cause.** The doc was generated on 2026-07-04 with the pre-adoption weights and was
never regenerated, because the eval could not run against an empty ChromaDB (bug 1).

**Fix.** Re-ran `python src/run_eval.py` for real after bug 1 was resolved. This was a
regeneration, not an edit — no number was typed by hand.

**Re-verified.** Frozen test set verified at runtime, sha256 `65a9d944…`. Reproduced: top-3
**13.3% → 56.7% (+43.3pp)**, reached top-3 **18/30 → 19/30**, abstention appropriate 52.9%,
false confidence **30.8%**, best weights **(0.05, 0.3, 0.65)** re-adopted. These now agree
exactly with `docs/project_completion_summary.md`. Two prose bullets disappeared because the
generator is data-driven and those patterns no longer hold — one of them being the
"leaf-node suppression" blind spot that Phase 5 had *already* falsified independently.

### 3. Escalation path never sent its output contract — `_parse_error` on every escalation

**Symptom.** Every escalation returned
`{"what_broke": "", …, "_parse_error": "no JSON object in output"}`. The dashboard rendered
its "escalation output unusable" state on every incident.

**Root cause.** `escalation_path_analysis()` calls `generate_via_ollama()`, whose contract is
*"the system prompt comes from the Modelfile."* That Modelfile belongs to the fine-tuned
`incident-summarizer` and carries the *"produce a JSON object with keys …"* instruction.
Phase 6 reuses the function with stock `llama3.2:3b`, which **has no Modelfile** — so the
format was never requested, and the model's prose was parsed as JSON.

**Classification.** This sat on the bug/finding boundary and was escalated to the user rather
than guessed at. Confirmed a bug: `llama3.2:3b` returns valid JSON in **5.0 s** when the keys
are actually requested. The limitation was in the calling code, not the model.

**Fix.** `generate_via_ollama()` gained `force_json`, which sets Ollama's structured-output
mode and appends the key contract explicitly; `escalation_path_analysis()` passes it. The
fine-tuned path is untouched and still relies on its Modelfile, so Phase 4/4b are unaffected.

**Re-verified.** Through the real WebSocket path: `_parse_error` absent, all four analysis
fields populated, measured latency 10,529 ms. `tests/test_summarizer_inference.py` still
passes.

### 4. `RankedCandidates` crashed the entire dashboard on the naive ranking

**Symptom.** Blank page. Browser console:
`Uncaught TypeError: Cannot read properties of null (reading 'toFixed') at RankedCandidates.jsx:65`.

**Root cause.** `src/naive_baseline.py` sets `timestamp_score` and `graph_score` to `None`
**by design** — it never consults those signals. `App.jsx` renders `RankedCandidates` a second
time with that ranking, and line 65 called `.toFixed(3)` on the nulls. React unmounted the
whole tree. The page looked alive until the first alert arrived only because the component
early-returns "No candidates yet." while the list is empty.

**Fix.** A `signalCell` helper renders unconsulted signals as **"not consulted"** rather than
`0.000` — printing a zero would assert a measured value where no measurement was taken.

**Re-verified.** `RankedCandidates.test.jsx` (6 tests) feeds the exact production shape; the
regression test fails against the old code. Confirmed live against a real frame.

### 5. The ranked-list legend misstated the naive baseline's weights

Found while fixing bug 4. The legend hardcoded *"weighted contributions at 0.05 / 0.30 /
0.65"* — false on the naive panel, whose weights are `1 / 0 / 0`. Now read from
`component_weights_used` in the payload. Verified in the live render: the causal panel shows
`0.05 / 0.3 / 0.65`, the naive panel `1 / 0 / 0`.

### 6. Vite bound IPv6 only — `http://127.0.0.1:5173` was refused

`vite.config.js` set no `host`, so Vite bound only what `localhost` resolves to (`::1` on this
machine). Measured before the fix: `localhost:5173` → 200, `127.0.0.1:5173` → connection
refused. Added `host: '127.0.0.1'`. Both URLs now serve 200, including the `/api` proxy. Still
loopback-only; nothing exposed off the machine.

### 7. `favicon.ico` 404 on every page load

Cosmetic, but it cluttered the console where real errors surface. Replaced with an inline SVG
data-URI in `frontend/index.html` — nothing fetched off this machine.

## Findings Explicitly Confirmed Untouched

- **Hedge calibration: BLOCKED.** Re-checked the filesystem directly: zero
  `.safetensors` / `.bin` / `.pt` files anywhere under `models/` — only configs, tokenizers,
  chat templates. Ollama serves `moondream`, `nomic-embed-text`, `llama3.2:3b`; there is no
  `incident-summarizer`. Correctly reflected in `SummaryPanel`'s explicit unavailable state
  with its full reason string. **No substitute model was used**, per the standing constraint.
  Since the adapter is absent there was no real summary to generate end to end.
- **Escalated-analysis accuracy: still unmeasured.** Fixing the output *format* (bug 3) did
  not measure *correctness*, and this pass did not measure it either. The corrected output is
  in fact of low quality — a live response gave `what_broke: "ip-192-168-6-79… adservice"` and
  `blast_radius: "0.4"` — which is precisely why the finding stands and why the dashboard still
  labels the second opinion **unvalidated**.
- **Three of four structural escalation indicators are dead.** Confirmed live: across a full
  playthrough only `embedding_signal_absent` and `low_confidence` ever fired, and no dead
  indicator identifier appeared anywhere in the stream or the rendered page.
- **Adversarial exposure reproduces exactly.** Re-ran `spurious_v2` for real (no
  `--from-cache`): seed 42 gives **11/30 = 36.7%**, matching `docs/adversarial_results.md`
  verbatim — *"Seed 42 alone … gave 36.7%, against a pooled 41.3%."*
- **Naive baseline's 0.0% fooled rate is structural, not an artifact.** Reproduced 0/30. The
  payload confirms the mechanism: its rows carry null timestamp/graph scores and weights
  `1/0/0`, so there is no signal for the injection to move.
- **The demo incident's headline numbers.** Captured from a live run: injected `redis` holds
  rank 1, `low_confidence: false`, **margin 0.0897** — matching the documented 0.0897 exactly.
  Naive ends on `cartservice`, missing `emailservice`, as documented.
- **Phase 0 counts.** 175,631 valid + 2,476 rejected = 178,107; severity 169,135 / 1,595 /
  4,901; graph 12 nodes / 16 edges with 7 reference edges; `frontend→productcatalogservice`
  weight 1,019,344. All exact.
- **Frozen test sets: not modified.** `eval_test_set.json` hashes to `65a9d944265d0de6…`, the
  value recorded in `docs/eval_test_set.md` and re-verified by `run_eval.py` at runtime. Every
  adversarial set retains its 2026-07-30-or-earlier mtime. No frozen data was touched.

### Documents corrected to match reality

Two statements became false as a result of bug fixes and were updated — describing what the
code now does, never adjusting a measurement:

- `docs/project_completion_summary.md` — the "returned unparseable output" claim and the
  "Chroma store is empty" section, both annotated with the date and the root cause.
- `docs/embedding_choice.md` — a loader note recording the transformers fallback and the
  measured **0.0** difference between the two encoders.

## Anything NOT Resolved

Nothing was left unresolved, and the 8-iteration cap was not reached on any component. Two
items are open **by disclosure, not by defect**, and neither is fixable without building new
capability:

1. **Hedge calibration remains BLOCKED.** Resolving it requires actually training the Phase 4
   adapter. Substituting another model is explicitly forbidden and was not done.
2. **Escalated-analysis accuracy remains unmeasured.** Resolving it requires a labelled
   evaluation of escalated analyses, which no phase has built.

One environment blocker is active but currently inert: `pyarrow.dataset` is still blocked by
Application Control policy. It no longer breaks parquet reads (`pd.read_parquet` succeeds on
all 175,631 rows under pandas 3.0), and its one remaining consequence — the
`sentence_transformers` import — is now handled by the logged fallback from bug 1.

## Non-bugs — verified, then cleared

Recorded so they are not re-investigated later:

- **Pause appearing not to stop the stream.** One in-flight frame legitimately completes after
  a pause, because the pause gate is checked before computing a frame and `build_update` takes
  ~2–3 s. Re-measured over a longer window: **0 frames in the following 10 s**. Correct.
- **Reset appearing to end the stream.** Reset emits `complete` and then loops back to emit a
  fresh `start`; my first probe stopped reading at `complete`. Re-measured:
  `update → complete → start`. Correct.
- **`n_alerts_total` appearing unpopulated.** It is sent (`websocket_server.py:462`) and read
  correctly; my probe read a non-existent key `total_alerts`.
- **`graph_score` taking only 6 distinct values across 15 alerts.** Correct by construction —
  graph position is a property of the service, not of the individual alert.

## Full End-to-End Run Confirmation

- **Backend start:** confirmed — `127.0.0.1:8000`, `/api/health` → `{"status":"ok","summarizer":false}`.
- **Frontend start:** confirmed — Vite 5.4.21 serving **200 on both** `127.0.0.1:5173` and
  `localhost:5173`; `/api` proxy 200 on both; `npm run build` clean (39 modules).
- **WebSocket connection:** confirmed — **all 39 contract checks passed** over 15 frames,
  field by field. Includes the failure patterns specifically hunted for: `n_alerts` strictly
  grows 1 → 15, confidence takes 15 distinct values, `elapsed_seconds` is monotonic, and the
  naive ranking is independently computed (differing from causal in 13 of 15 frames).
- **Full demo incident playthrough, no console errors:** confirmed, with one scoping caveat
  stated plainly. The full incident ran end to end uninterrupted through the real pipeline
  with zero server errors and zero contract violations. The two errors actually observed in
  the browser console this session — the `RankedCandidates` TypeError and the favicon 404 —
  are bugs 4 and 7 and are fixed. Rendering was verified by `integration.test.jsx`, which
  drives the real `App` against **real captured backend frames** (`fixtures/real_frames.json`)
  and would throw on any render error. I did not drive a live browser session, so this is a
  strong programmatic verification rather than a visual one.

**Test suites after the pass:** **127 Python passed / 1 skipped**, **26 frontend passed**
(up from 9 — added `RankedCandidates.test.jsx`, `App.test.jsx`, and `integration.test.jsx`).

---

## Addendum — 2026-08-01

A later pass adding the ablation study and the dashboard verdict bar surfaced three
defects that the 2026-07-31 run could not have caught, two of which stopped the project
running at all. Recorded here in the same format; no measurement above was altered.

### A1. No parquet engine — the entire data path was dead

**Symptom.** `load_events_parquet` raised `ImportError: Unable to find a usable engine`.
Every entry point that reads `events.parquet` — `run_eval.py`, `websocket_server.py`, the
ranker — could not start.

**Root cause.** The 2026-07-31 pass recorded `pyarrow.dataset` as blocked by Application
Control while `pd.read_parquet` still worked. That is no longer true: `import pyarrow`
itself now fails on the DLL load, and pandas has **no** parquet support without it.
`fastparquet` was not installed, so the fallback pandas would otherwise have used did not
exist.

**Fix.** Added `fastparquet` to `requirements.txt` as a required second engine rather than
a redundancy — it has no Arrow dependency, so it survives the policy. Documented inline
with the reasoning.

**Re-verified.** 175,631 events across 30 incidents read back — the exact Phase 0 counts.

### A2. 23 tests ERRORed on an unwritable pytest temp root

**Symptom.** `pytest tests/` reported **23 errors** at fixture setup with
`PermissionError: [WinError 5]` on `%TEMP%\pytest-of-sasan`. None were failures in project
code; every affected test simply requested `tmp_path`.

**Root cause.** A stale `pytest-of-sasan` directory with ACLs denying creation inside it.
Removing it requires elevation.

**Fix.** A conditional guard in `tests/conftest.py` probes the default temp root at import
and redirects `PYTEST_DEBUG_TEMPROOT` into the project only when it is genuinely
unusable — so a healthy environment keeps pytest's standard behaviour. `pytest.ini` moves
the cache directory for the same reason. `run_tests.py`, which contained only
`# Deleted during undo`, was restored.

**Re-verified.** **143 passed / 1 skipped / 0 errors** (127 pre-existing + 16 new
`test_run_ablation.py`).

### A3. The WebSocket dropped on frame one

**Symptom.** A client connecting with default keepalive received `start`, then nothing,
then `1011 keepalive ping timeout`. The stream never began.

**Root cause.** `build_update` ran synchronously inside the asyncio event loop, and its
first call cold-loads 175,631 ChromaDB vectors plus MiniLM. Measured at **84.3 s** — far
past any standard client's 20 s ping timeout, so the socket died before the first frame.
`escalation_path_analysis` was already correctly offloaded via `asyncio.to_thread`;
`build_update` was not.

**Classification.** A genuine bug, not an environment quirk. It would drop the connection
on any machine whose first frame exceeds the client's keepalive.

**Fix.** Two changes. `build_update` is now awaited via `asyncio.to_thread`, so the loop
keeps answering pings. Separately, a `lifespan` handler warms ChromaDB and the embedding
model **before** the server accepts connections — the cold cost is unavoidable, but where
it is paid is a choice, and paying it on frame one means a blank dashboard in front of an
audience. The warm-up is deliberately non-fatal and logs loudly on failure.

**Re-verified live, keepalive left ON** (disabling it would hide the bug under test):

| Measurement | Before | After |
|---|---:|---:|
| Time to first frame | 84.3 s (then socket dropped) | **4.2 s** |
| Frames delivered | 0 | **15 / 15** |
| Warm-up, before accepting connections | n/a | 15.3 s |

The final live frame reproduces the documented demo exactly: injected `redis` at rank 1,
true root `emailservice` at **#3**, embedding contributing **4.3%** of the winning score,
margin **0.0897** with `low_confidence` false, and `embedding_signal_absent` firing.
`n_alerts` grows strictly 1 → 15.

**Test suites after this addendum:** **143 Python passed / 1 skipped**, **51 frontend
passed** (up from 26 — added `VerdictBar.test.jsx` with 14 tests driven against real
captured frames).
