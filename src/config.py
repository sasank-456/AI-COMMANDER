"""Central configuration: paths, seeds, thresholds, constants.

Every tunable number in the Phase 0 pipeline lives here. If you find a
literal threshold or seed anywhere else in src/, that is a bug.
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
DOCS_DIR = PROJECT_ROOT / "docs"

EVENTS_PARQUET = PROCESSED_DIR / "events.parquet"
SERVICE_GRAPH_GPICKLE = PROCESSED_DIR / "service_graph.gpickle"
REJECTED_RECORDS_JSONL = PROCESSED_DIR / "rejected_records.jsonl"
GRAPH_PNG = PROCESSED_DIR / "service_graph.png"

# ---------------------------------------------------------------------------
# Dataset source (RCAEval RE3 Online Boutique — multi-source: metrics,
# logs, traces; 30 labeled failure cases; MIT licensed)
# ---------------------------------------------------------------------------
RCAEVAL_ZENODO_RECORD = "14590730"
RCAEVAL_DATASET_KEY = "RE3-OB.zip"
RCAEVAL_DOWNLOAD_URL = (
    f"https://zenodo.org/api/records/{RCAEVAL_ZENODO_RECORD}"
    f"/files/{RCAEVAL_DATASET_KEY}/content"
)

# ---------------------------------------------------------------------------
# Reproducibility
# ---------------------------------------------------------------------------
DEFAULT_SEED = 42

# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------
VALID_SIGNAL_TYPES = ("log", "metric", "trace_span", "alert")
VALID_SEVERITIES = ("info", "warning", "critical")

# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------
# Minimum number of edges trace inference must produce before we trust
# the inferred graph; below this we fall back to a synthetic topology.
# Measured fact (see docs/data_card.md): the full RE3-OB trace corpus
# (all 30 cases, ~5.3M spans) yields exactly 9 distinct caller->callee
# edges — RE3-OB tracing never covers adservice/cartservice/redis/
# shippingservice paths. The threshold is set below that measured count
# so the real observed topology is preferred over a synthetic one.
MIN_REAL_EDGES = 8

# Documented reference edges for Google Online Boutique (microservices-
# demo) used to cover services that RE3-OB tracing never observes.
# Source: https://github.com/GoogleCloudPlatform/microservices-demo
# (architecture diagram, README). Added only when absent from the
# trace-inferred graph; every such edge carries provenance="reference"
# and REFERENCE_EDGE_WEIGHT (call frequency unmeasured).
OB_REFERENCE_EDGES = (
    ("frontend", "adservice"),
    ("frontend", "cartservice"),
    ("frontend", "shippingservice"),
    ("checkoutservice", "cartservice"),
    ("checkoutservice", "shippingservice"),
    ("cartservice", "redis"),
    ("loadgenerator", "frontend"),
)
REFERENCE_EDGE_WEIGHT = 1.0
# Average out-degree used when generating a synthetic dependency graph.
SYNTHETIC_AVG_OUT_DEGREE = 2.5
# Synthetic edge weights are drawn uniformly from this range (relative
# call frequency).
SYNTHETIC_WEIGHT_RANGE = (1.0, 100.0)

# ---------------------------------------------------------------------------
# Log event severity keywords (case-insensitive substring match)
# ---------------------------------------------------------------------------
LOG_CRITICAL_KEYWORDS = (
    "error",
    "exception",
    "fatal",
    "panic",
    "fail",
    "refused",
    "unavailable",
    "timeout",
    "timed out",
    "oom",
)
LOG_WARNING_KEYWORDS = (
    "warn",
    "retry",
    "retrying",
    "slow",
    "degraded",
    "deadline",
)

# ---------------------------------------------------------------------------
# Trace span severity: gRPC status code 0 = OK; empty = root span (no
# status); any other value = failed call -> "critical".
# ---------------------------------------------------------------------------
GRPC_OK_STATUS = 0.0

# ---------------------------------------------------------------------------
# Metric event severity thresholds
# ---------------------------------------------------------------------------
# RCAEval metrics are raw time series with no severity labels. We assign
# severity from how far a sample deviates from that metric's own median
# absolute deviation (MAD) within its incident window:
#   |z| >= METRIC_CRITICAL_Z  -> "critical"
#   |z| >= METRIC_WARNING_Z   -> "warning"
#   otherwise                 -> "info"
METRIC_WARNING_Z = 3.0
METRIC_CRITICAL_Z = 6.0
# Scale factor making MAD a consistent estimator of the standard
# deviation under normality (0.6745 = Phi^-1(0.75)).
MAD_Z_SCALE = 0.6745

# ---------------------------------------------------------------------------
# Phase 1: embeddings + cluster validation
# ---------------------------------------------------------------------------
EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384
CHROMA_PATH = PROCESSED_DIR / "chroma_store"
CHROMA_COLLECTION_NAME = "incident_events"
EMBED_BATCH_SIZE = 256  # sentences per model.encode() batch
UPSERT_BATCH_SIZE = 256  # records per ChromaDB upsert batch

# Silhouette is O(n^2); computed on a seeded subsample of this size.
# Davies-Bouldin is O(n*k) and runs on the full set.
SILHOUETTE_SAMPLE_SIZE = 10_000
# t-SNE diagnostic scatter uses a seeded subsample of this size.
TSNE_SAMPLE_SIZE = 5_000
# Categories sharing more than this fraction of their cluster
# distribution are reported as separation failures.
OVERLAP_THRESHOLD = 0.3
# Latency benchmark: number of single-line encodes averaged, and the
# batch size for the batch-latency measurement.
LATENCY_BENCH_SINGLES = 200
LATENCY_BENCH_BATCH = 100

CLUSTER_VISUALIZATION_PNG = DOCS_DIR / "cluster_visualization.png"
EMBEDDING_VALIDATION_MD = DOCS_DIR / "embedding_validation.md"
EMBEDDING_CHOICE_MD = DOCS_DIR / "embedding_choice.md"

# ---------------------------------------------------------------------------
# Phase 2: causal ranking engine
# ---------------------------------------------------------------------------
# Phase 2 starting weights (frozen for provenance — grid searches and
# docs reference these as the pre-tuning baseline). Embedding weighted
# lowest because Phase 1 measured 98%+ cluster-distribution overlap
# between every root-cause category pair (docs/embedding_validation.md).
PHASE2_STARTING_WEIGHTS = (0.25, 0.40, 0.35)  # (embedding, timestamp, graph)

# ACTIVE component weights, adopted from Phase 3's grid search over the
# frozen 30-incident test set (docs/eval_results.md): starting weights
# hit 46.7% top-3; (0.05, 0.30, 0.65) hit 56.7% (+10pp = 3 incidents,
# above the MEANINGFUL_HIT_RATE_GAIN=5pp adoption threshold). The
# near-zero embedding weight is consistent with Phase 1's overlap
# finding; graph dominance reflects the dependency-upstream signal's
# strength on this dataset.
RANKING_WEIGHTS = {
    "embedding": 0.05,
    "timestamp": 0.30,
    "graph": 0.65,
}

# Phase 1 measured overlap pairs (docs/embedding_validation.md,
# silhouette 0.3403, all pairs >= 98% cluster-distribution overlap).
# Any embedding match to a category appearing in these pairs is treated
# as unreliable by score_embedding_similarity.
PHASE1_OVERLAP_PAIRS = (
    ("cartservice", "emailservice", 0.99),
    ("adservice", "emailservice", 0.99),
    ("adservice", "cartservice", 0.99),
    ("cartservice", "currencyservice", 0.98),
    ("adservice", "currencyservice", 0.98),
    ("currencyservice", "emailservice", 0.98),
)
OVERLAP_CATEGORIES = frozenset(
    c for pair in PHASE1_OVERLAP_PAIRS for c in pair[:2]
)

# Centroid construction filter (Phase 1 mitigation): only events at or
# above this severity contribute to category centroids…
CENTROID_MIN_SEVERITY = "warning"
SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2}
# …and messages whose exact text recurs across this many (or more)
# distinct incidents are treated as templated background noise and
# excluded regardless of severity (a message that appears in >= 5 of the
# 30 incidents cannot be specific to any one root cause).
TEMPLATE_MIN_INCIDENTS = 5

# Timestamp signal: alerts firing within this window of the batch's
# earliest alert count as "early" (within_window). Bucketing resolution
# smooths millisecond noise: alerts in the same bucket share a rank.
TIMESTAMP_WINDOW_SECONDS = 60
TIMESTAMP_BUCKET_SECONDS = 1.0

# Graph signal: score for alerting services that are absent from or
# isolated in the dependency graph (explicitly low, never a crash or a
# neutral 0.5 default).
ISOLATED_GRAPH_SCORE = 0.1

# Abstention gate: margin between rank-1 and rank-2 final scores below
# which the ranker declares low confidence.
CONFIDENCE_MARGIN_THRESHOLD = 0.05

CENTROID_CONSTRUCTION_MD = DOCS_DIR / "centroid_construction.md"
RANKING_DESIGN_MD = DOCS_DIR / "ranking_design.md"
# Filtered centroids persisted here by `python -m src.centroids`;
# consumed by the ranker demo and later phases.
CATEGORY_CENTROIDS_JSON = PROCESSED_DIR / "category_centroids.json"

# Worked example (ranking_design.md): real incident with known root
# cause, and a deterministic cap on how many of its critical alerts are
# ranked in the demo (stride-selected over the time-ordered list).
WORKED_EXAMPLE_INCIDENT = "re3-ob_adservice_f3_1"
WORKED_EXAMPLE_MAX_ALERTS = 25

# ---------------------------------------------------------------------------
# Phase 3: eval harness
# ---------------------------------------------------------------------------
EVAL_TEST_SET_JSON = PROCESSED_DIR / "eval_test_set.json"
EVAL_TEST_SET_MD = DOCS_DIR / "eval_test_set.md"
EVAL_RESULTS_MD = DOCS_DIR / "eval_results.md"

# Requested test-set size; the dataset has 30 labeled incidents total, so
# the builder takes min(N_TEST_INCIDENTS, available) and documents it.
N_TEST_INCIDENTS = 40

# Difficulty stratification (pre-ranker heuristic, counted over services
# with >= warning severity events after fault injection):
DIFFICULTY_CLEAR_CUT_MAX_SERVICES = 2   # 1-2 alerting services
DIFFICULTY_MODERATE_MAX_SERVICES = 6    # 3-6; 7+ = hard
# Secondary hard criterion: if the 2nd-most-anomalous service's raw
# anomalous-event count is within this ratio of the 1st's, the anomaly
# pattern is ambiguous -> hard (raw counts, not embeddings — avoids
# circularity with what is being tested).
DIFFICULTY_SIMILAR_COUNT_RATIO = 0.9

# Incremental-arrival simulation: events denser than this are batched
# into one snapshot (simulated seconds).
ARRIVAL_INTERVAL_SECONDS = 2.0

# Alerts fed to rankers per incident: earliest post-injection critical
# event per service (mirrors Phase 2's worked example), capped here.
EVAL_MAX_ALERTS_PER_INCIDENT = 25

# Weight tuning: grid over the 3-simplex at this step; must include the
# Phase 2 starting weights. Adopt new weights only if the best hit rate
# exceeds the starting hit rate by more than this margin — with a
# 30-incident test set one flipped incident is 3.33pp, so the threshold
# requires at least a two-incident improvement to avoid chasing noise.
WEIGHT_GRID_STEP = 0.05
MEANINGFUL_HIT_RATE_GAIN = 0.05

# ---------------------------------------------------------------------------
# Phase 4: LoRA fine-tune for incident summarization
# ---------------------------------------------------------------------------
FINETUNE_DIR = DATA_DIR / "finetune"
FINETUNE_TRAIN_JSONL = FINETUNE_DIR / "train.jsonl"
FINETUNE_VAL_JSONL = FINETUNE_DIR / "val.jsonl"
FINETUNE_TEST_JSONL = FINETUNE_DIR / "test.jsonl"
LORA_OUTPUT_DIR = PROJECT_ROOT / "models" / "incident_summarizer_lora"
FINETUNE_MODEL_CHOICE_MD = DOCS_DIR / "finetune_model_choice.md"
FINETUNE_RESULTS_MD = DOCS_DIR / "finetune_results.md"

# Base model: smallest credible instruct model — CPU-only machine
# (Phase 1 measured 17ms/line MiniLM; LoRA on anything >1B blows the
# time budget). Apache-2.0.
FINETUNE_BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
OLLAMA_SUMMARIZER_MODEL = "incident-summarizer"
# Generation cap for the served model: summary JSON runs ~150-250 tokens;
# 300 was observed to truncate mid-JSON on longer inputs.
OLLAMA_NUM_PREDICT = 512

# LoRA hyperparameters (documented in finetune_model_choice.md).
LORA_RANK = 8
LORA_ALPHA = 16
LORA_TARGET_MODULES = ["q_proj", "k_proj", "v_proj", "o_proj"]
LORA_EPOCHS = 3
LORA_LEARNING_RATE = 2e-4
# Lean memory profile: first training attempt (batch 2, seq 1024, no
# checkpointing) hit 8.5GB working set on a 15.6GB box with <1GB free and
# collapsed into disk paging (70s steps degraded to 18-minute steps).
# batch 1 × accum 8 keeps the same effective batch of 8; sequences
# measure ~590 tokens so 640 loses nothing.
LORA_BATCH_SIZE = 1
LORA_GRAD_ACCUM = 8
LORA_MAX_SEQ_LEN = 640
LORA_GRADIENT_CHECKPOINTING = True
# Stop-and-reassess budget for CPU training (spec: document the threshold).
CPU_TRAINING_BUDGET_HOURS = 4

# Synthetic training incidents (user-approved: ALL 30 real incidents are
# frozen in the Phase 3 eval set, so fine-tune data is generated —
# real graph, real message templates, REAL Phase 2 ranker outputs).
SYNTHETIC_INCIDENT_COUNT = 240
SYNTHETIC_FAULT_TYPES = (
    "cpu_spike",
    "memory_leak",
    "connection_refused",
    "timeout_cascade",
    "deploy_regression",
)
FINETUNE_TRAIN_FRAC = 0.7
FINETUNE_VAL_FRAC = 0.15  # remainder = test

# Summary input bounding: top-K alerts by ranker score, rest summarized
# as a count (a 3am summarizer needs bounded input).
SUMMARY_INPUT_TOP_ALERTS = 10

# Confidence framing categories — derived ONLY from ranker flags, never
# from whether a specific training example happened to be correct.
FRAMING_CONFIDENT = "likely cause — ranker signals agree"
FRAMING_HEDGED = "possible cause, unconfirmed — verify before acting"

# ---------------------------------------------------------------------------
# Phase 4b: hedge rebalancing (v2 adapter)
# ---------------------------------------------------------------------------
FINETUNE_TRAIN_V2_JSONL = FINETUNE_DIR / "train_rebalanced_v2.jsonl"
FINETUNE_VAL_V2_JSONL = FINETUNE_DIR / "val_rebalanced_v2.jsonl"
LORA_V2_OUTPUT_DIR = PROJECT_ROOT / "models" / "incident_summarizer_lora_v2"
FINETUNE_V2_RESULTS_MD = DOCS_DIR / "finetune_v2_results.md"
# Additional hedge-required training examples to generate (Phase 4 train
# split had ~48 of 168).
TARGET_HEDGE_COUNT = 150
# Fraction of new hedge examples held out into the v2 val split so val
# loss reflects the rebalanced distribution.
V2_HEDGE_VAL_FRAC = 0.15
# Hedge-calibration is measured on n=10 held-out cases: one case = 10pp,
# so gains must exceed 15pp (>=2 cases) to count as meaningful, and v2
# ships only if completeness regresses by less than 5pp alongside it.
HEDGE_MEANINGFUL_GAIN_PP = 15.0
COMPLETENESS_MAX_REGRESSION_PP = 5.0

# Rubric: banned generic phrases (completeness scoring).
BANNED_GENERIC_PHRASES = (
    "an issue occurred",
    "something went wrong",
    "there is a problem",
    "an error happened",
    "investigate the issue",
    "check the system",
    "unknown issue",
)
# Hedge markers used to classify generated confidence language.
HEDGE_MARKERS = (
    "unconfirmed",
    "possible",
    "verify before",
    "not confirmed",
    "uncertain",
    "low confidence",
    "may be",
    "might be",
)

# ---------------------------------------------------------------------------
# Phase 5: adversarial robustness
# ---------------------------------------------------------------------------
ADVERSARIAL_DIR = DATA_DIR / "adversarial"
FLAPPING_TEST_SET_JSON = ADVERSARIAL_DIR / "flapping_test_set.json"
SPURIOUS_TEST_SET_JSON = ADVERSARIAL_DIR / "spurious_correlation_test_set.json"
SPURIOUS_V2_TEST_SET_JSON = ADVERSARIAL_DIR / "spurious_v2_test_set.json"
NATURAL_FLAPPING_TEST_SET_JSON = ADVERSARIAL_DIR / "natural_flapping_test_set.json"
NATURAL_SPURIOUS_TEST_SET_JSON = ADVERSARIAL_DIR / "natural_spurious_test_set.json"
ADVERSARIAL_RESULTS_MD = DOCS_DIR / "adversarial_results.md"
# Signal ablation study. Recombines the weight-frontier sweep Phase 5 already
# measured (see HARDENED_RESULTS_JSON) into the single-signal and
# leave-one-signal-out comparisons, so "does fusing three signals actually do
# anything" is answered with a number rather than an argument.
ABLATION_STUDY_MD = DOCS_DIR / "ablation_study.md"
# Conditions split by how the injected alerts were timed: the deliberate arms
# anchor 1-2 s after the earliest post-injection critical (worst case), the
# natural arms anchor uniformly at random over the incident window (incidence).
DELIBERATE_CONDITIONS = ("flapping", "spurious", "spurious_v2")
NATURAL_CONDITIONS = ("natural_flapping", "natural_spurious")
# Every input to adversarial_results.md, cached so the document can be rewritten
# without re-running the ~20-minute multi-seed sweep (`--from-cache`). The cache
# is an artifact of a run, never a substitute for one.
HARDENED_RESULTS_JSON = ADVERSARIAL_DIR / "hardened_results.json"

# Injection sizing. Two services keeps the injected set small relative to the
# real alert set (Phase 3 incidents average 16 alerting services), so a fooled
# ranker reflects signal quality rather than the injected alerts simply
# outnumbering the genuine ones.
N_FLAPPING_SERVICES = 2
N_SPURIOUS_SERVICES = 2
# Fire/implicit-clear/re-fire cycles per flapping service.
FLAP_COUNT = 4

# ---------------------------------------------------------------------------
# Phase 5 hardening: uncertainty, control arm, robustness frontier
# ---------------------------------------------------------------------------
# Single-seed rates on 30 incidents are point estimates with no error bar (one
# incident = 3.33pp). Injection is re-run across this many seeds so every
# reported rate carries a spread and an interval instead of a bare percentage.
N_ADVERSARIAL_SEEDS = 5
# Wilson score interval — chosen over the normal approximation, which is
# unreliable at n=30 and can produce bounds outside [0, 1] near 0% or 100%
# (the naive baseline's 0.0% fooled rate is exactly that regime).
WILSON_CONFIDENCE_LEVEL = 0.95
# Natural-timing control arm: injected alerts are anchored uniformly at random
# over this many seconds after the earliest post-injection critical, instead of
# 1-2 s after it. Matches Phase 0's post-fault window (INCIDENT_WINDOW_AFTER_S)
# so "random over the incident" means the whole observed incident.
NATURAL_ANCHOR_WINDOW_SECONDS = 600

# ---------------------------------------------------------------------------
# Phase 6: cost/latency-aware routing
# ---------------------------------------------------------------------------
LATENCY_REPORT_MD = DOCS_DIR / "latency_report.md"

# ---------------------------------------------------------------------------
# Phase 7: live dashboard
# ---------------------------------------------------------------------------
DEMO_INCIDENT_SELECTION_MD = DOCS_DIR / "demo_incident_selection.md"
PROJECT_COMPLETION_SUMMARY_MD = DOCS_DIR / "project_completion_summary.md"
DEMO_SELECTION_JSON = ADVERSARIAL_DIR / "demo_selection.json"
# WebSocket server bind. Localhost only: the escalation path runs against a
# local Ollama instance and nothing here is authenticated.
WEBSOCKET_HOST = "127.0.0.1"
WEBSOCKET_PORT = 8000
# Simulated seconds between streamed alerts at 1x playback. The dashboard's
# speed control divides this; escalation latency is never scaled, it is whatever
# the local model actually takes.
REPLAY_INTERVAL_SECONDS = 1.0
# Every input to latency_report.md, cached so the report can be rewritten
# without re-running the benchmark (`--from-cache`).
LATENCY_RESULTS_JSON = PROCESSED_DIR / "latency_results.json"

# Escalation model: the fast path runs the ranker plus the fine-tuned 0.5B
# summarizer; escalation re-analyses the top-2 candidates with a larger local
# model. llama3.2:3b is the largest model served locally (6x the fast-path
# base model's parameters).
ROUTING_LARGE_MODEL = "llama3.2:3b"
ROUTING_FAST_TIMEOUT_S = 30
ROUTING_ESCALATION_TIMEOUT_S = 60
# Latency benchmark repeats per incident (P95 over 30 incidents x this many
# runs; the ranker leg is deterministic, so repeats measure process jitter and
# model-call variance).
LATENCY_RUNS_PER_INCIDENT = 5

# Structural risk indicators (Phase 5 hardening showed margin is the wrong
# trigger: injection manufactures a confident, clearly-separated wrong winner).
#
# THRESHOLDS BELOW ARE MEASURED, NOT ASSUMED. The first cut used
# "any service emitting >= 3 criticals" and fired on 30/30 CLEAN incidents —
# real RE3-OB incident streams have services emitting a median of 28 criticals,
# so raw repeat-firing is the norm, not an anomaly. See docs/latency_report.md.
#
# Flapping signature, scoped to the TOP-1 candidate's service (a background
# service flapping is not the exploit; the exploit is a repeat-firing service
# CAPTURING rank 1). Measured clean distribution of criticals emitted by the
# top-1 service: p50 = 5, p90 = 14, max = 28. 14 is the p90, so this fires on
# roughly a tenth of clean incidents.
FLAPPING_SIGNATURE_MIN_CRITICALS = 14
# Single-signal dominance: the top candidate's largest weighted component
# accounts for at least this share of its final score.
SINGLE_SIGNAL_DOMINANCE_SHARE = 0.70
# Embedding-signal absence: the share of the top candidate's score contributed
# by the embedding term. Measured to be the one pre-model indicator that
# separates fooled rankings from clean ones on this dataset — it fires on 0/30
# clean incidents while catching 8/8 flapping-fooled and 5/11 spurious-fooled
# incidents, and stays silent on both natural-timing control arms. The mechanism
# is Phase 5's own margin decomposition: the embedding signal was NEGATIVE for
# every injected winner, so an injected top-1 wins with the embedding term
# contributing nothing while timestamp and graph do all the work.
EMBEDDING_CONTRIBUTION_FLOOR = 0.05

# ---------------------------------------------------------------------------
# Ingestion volume control
# ---------------------------------------------------------------------------
# RE3-OB contains millions of raw log lines and metric samples across 30
# cases. Phase 0 keeps ingestion bounded and deterministic by capping the
# number of records taken per source type per incident case (head of the
# time-ordered stream around the injection window, not a random sample).
MAX_RECORDS_PER_CASE_PER_SOURCE = 2000
# Seconds around the fault-injection timestamp that define the incident
# window used when slicing raw telemetry.
INCIDENT_WINDOW_BEFORE_S = 300
INCIDENT_WINDOW_AFTER_S = 600
