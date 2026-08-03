# Claims This Project Killed

*Hand-written index. Every number below is quoted from a generated document and
linked to it — nothing here is a fresh measurement, and nothing here is a number
typed from memory.*

Six times during this project a conclusion I had already written down did not
survive a harder test. In each case the measurement won and the claim was
rewritten rather than quietly dropped. This page collects those reversals in one
place, because they are scattered across five documents and are easy to miss —
and because a project that never contradicts itself is usually one that stopped
looking.

Two of the six were *my own recommendations from the previous phase*. That is the
uncomfortable part and the reason this document exists.

| # | Claim | Verdict | Killed by |
|---|---|---|---|
| 1 | Leaf services are suppressed by the graph signal | **False** | Phase 5 sub-group measurement |
| 2 | The 0.65 graph weight amplifies error more than any other configuration | **Partly false** — never measured when asserted | 231-point weight sweep |
| 3 | These three structural indicators will catch adversarial injection | **Two of three dead, one backwards** | Phase 6 per-indicator benchmark |
| 4 | The published single-seed adversarial rates | **Both wrong, in opposite directions** | 5-seed re-run with Wilson intervals |
| 5 | The embedding signal cannot be exploited | **Narrowed** — only tested to 77% of ceiling | Strengthened v2 attack |
| 6 | `llama3.2:3b` returns unparseable output | **False** — it was my bug | Prompt-contract root cause |

---

## 1. "A leaf service is suppressed by the graph signal even when it really is the root cause"

**The claim.** Phase 3 recorded this as a known blind spot: `emailservice` is a leaf
callee, the graph signal carries 0.65 weight, so the ranker should structurally
under-rank it — and `emailservice` is the true root cause in 15 of 30 incidents, so
this looked like a large and serious weakness.

**Why it was believable.** It follows directly from the intuitive reading of a
dependency graph: a leaf has nothing downstream of it, so a "how much is downstream
of this service" score should punish it.

**What killed it.** Phase 5 measured the sub-group directly. `emailservice` reaches
top-3 in **60.0%** of its own incidents against **56.7%** across the whole set — at or
*above* average, not suppressed. The premise was wrong about this code:
`score_graph_position` scores a service by how many other *alerting* services can
reach it (`nx.ancestors`), which is a shared-dependency measure, not a
distance-to-root measure. A leaf callee like `emailservice` is depended on by
`checkoutservice` and `frontend`, so when those alert it scores *well*. The blind spot
described a caller-side graph reading this project deliberately does not use.

**What replaced it.** The inverse, which is worse: because being widely-depended-on
scores highly, an **arbitrary leaf can be promoted over the real root cause**. That is
not a hypothetical — it is the exact mechanism of the spurious-correlation attack, and
of the incident the dashboard demos. Phase 5 also found flapping injection *does* hurt
`emailservice` badly (60.0% → 33.3%), but not for the claimed reason: the injected
alerts arrive earlier and land on widely-depended-on services, displacing it rather
than suppressing it.

**Evidence:** [adversarial_results.md](adversarial_results.md), *emailservice / Leaf-Node Finding*.

---

## 2. "The adopted 0.65 graph weight amplifies that error more than any other configuration would"

**The claim.** Written into the first Phase 5 report as a explanation of why the tuned
weights were adversarially fragile.

**Why it was believable.** The spurious attack wins through the graph term, and 0.65 is
the largest weight in the vector. The inference is natural.

**What killed it.** It had never been measured — it was an assertion sitting in a
document full of measurements, which is the failure mode this project is supposed to
prevent. The hardening pass re-measured clean accuracy and exposure at **all 231 grid
points**, averaged by graph weight. Mean exposure does rise monotonically with the graph
weight in 18 of 20 consecutive steps, from **0.5%** at graph weight 0.00 to **17.7%** at
0.80. But the adopted 0.65 sits at **11.6%** — real exposure, and *not* the worst point
on the curve. Weights 0.70–0.90 are all worse.

**What replaced it.** A narrower, measured statement: the adopted vector is past the
point where exposure grows faster than accuracy (clean accuracy peaks at 38.3% around
graph weight 0.55 and is already declining while exposure is still climbing), but it is
not the maximum-exposure configuration. The stronger original wording was wrong.

**Evidence:** [adversarial_results.md](adversarial_results.md), *The graph weight,
measured rather than asserted*.

---

## 3. "Escalate on these three structural indicators"

**The claim.** Phase 5 closed by recommending three cheap pre-model indicators for
Phase 6 to escalate on: a repeat-firing service (flapping signature), a top-1 candidate
that won on a single signal, and a top-1 that is graph-distant while scoring high on
graph position.

**Why it was believable.** Each came from a real mechanism Phase 5 had observed. This
was not guesswork; it was the previous phase's considered conclusion.

**What killed it.** Phase 6 benchmarked every indicator against all five frozen
conditions instead of implementing them on trust. The first implementation escalated
**100% of every condition including clean**, which is no cost control at all. The
per-indicator table explains why:

| Indicator | Measured behaviour | Status |
|---|---|---|
| `flapping_signature_detected` (any service ≥ 3 criticals) | fired on **30/30 clean** — real RE3-OB streams have services emitting a median of 28 criticals, so repeat-firing is the *norm* | recalibrated to the top-1 service at the p90 threshold (≥ 14); still captures nothing the working trigger misses |
| `graph_position_contradiction` | **never fires** anywhere — the graph has 12 nodes, so "> 2 hops from the other alerting services" is unreachable in practice | dead |
| `single_signal_dominance` | fires **4/30 clean vs 2/30 injected** — more often on clean data than under attack | dead, and pointing the wrong way |

The `single_signal_dominance` failure is the instructive one. Its premise was that
injections win on *one* signal. Phase 5's own margin decomposition shows they win on
*two* — timestamp and graph both favour the injected winner — so the indicator was
built on a misreading of a table in the same document that proposed it.

**What replaced it.** `embedding_signal_absent`, derived from that margin decomposition
rather than from intuition: the embedding margin was **negative for every injected
winner**, so a top-1 whose score owes essentially nothing to the embedding term won on
exactly the two signals injection moves. Measured: **0/30 clean**, **8/8**
flapping-fooled, **10/11** spurious-fooled, and silent on both natural-timing controls.

The dead indicators are still computed and reported, but `should_escalate_live()` can
only ever return a trigger from `LIVE_ESCALATION_TRIGGERS`, enforced by an assertion —
so a discredited indicator can never reach the dashboard and be mistaken for working
machinery.

**Evidence:** [latency_report.md](latency_report.md), *Structural Risk Indicators*;
[../src/routing.py](../src/routing.py) module docstring.

---

## 4. The published single-seed adversarial rates

**The claim.** Two numbers published from a single injection seed: a **26.7%**
flapping fooled rate and an **80.0%** flapping false-confidence rate.

**Why it was believable.** They were real measurements from a real run against a
frozen, hash-verified test set. Nothing about them looked provisional.

**What killed it.** Re-running injection across **5 seeds** and reporting Wilson 95%
intervals instead of bare percentages. Both published figures were wrong, **in opposite
directions**:

- Fooled rate: seed 42 gave 26.7%; pooled gave **37.3% (CI 30.0–45.3%)**. The single
  seed understated exposure by 10.7pp and fell **outside** the pooled interval.
- False confidence: the published 80.0% **overstated** it; pooled gave
  **63.4% (CI 48.1–76.4%)**.

**What replaced it.** Multi-seed pooling with mandatory intervals on every published
rate, plus an explicit note in the document that the direction of a single-seed error is
not knowable from the single run — which is the actual lesson. At n=30 one incident is
3.3pp, so a bare percentage was never sufficient evidence for a design decision.

**Evidence:** [adversarial_results.md](adversarial_results.md), *Multi-Seed Results with
Wilson CIs*.

---

## 5. "The embedding signal resisted the attack, so it cannot be exploited"

**The claim.** The v1 spurious attack borrowed real message text from the root cause's
category corpus, and the embedding term still preferred the true root cause. Read
loosely, that says embedding similarity is attack-proof.

**What killed it.** Measuring the attack's actual strength instead of assuming it was at
full power. v1 reached only **70%** of genuine centroid similarity (0.4354 vs 0.6217),
because a category corpus spans every service that alerted under that label and
therefore several message templates. So the claim rested on a *partial* attack. A v2
injector drawing from the root-cause service's own critical alerts pushed it to
**77%** (0.4757).

**What replaced it.** A deliberately narrower claim. Embedding did still resist at the
stronger strength — the margin stayed negative, and barely moved (−0.00887 vs −0.00896)
— but the ceiling was **still not reached**. The supported statement is "embedding
resisted a materially stronger attack," which is evidence of robustness, not proof of
it. Closing the remaining 23% needs an injector borrowing the root service's criticals
from the *same* incident, or text optimised against the centroid directly. Neither is
built, and the document says so.

**Evidence:** [adversarial_results.md](adversarial_results.md), *Strengthened Embedding
Attack Results*.

---

## 6. "`llama3.2:3b` returns unparseable output"

**The claim.** Every escalation returned `_parse_error: "no JSON object in output"`, and
this was written up as a limitation of the escalation model.

**What killed it.** Root-causing it instead of accepting it. `escalation_path_analysis()`
calls `generate_via_ollama()`, whose contract is *"the system prompt comes from the
Modelfile"* — but that Modelfile belongs to the fine-tuned `incident-summarizer`, and
stock `llama3.2:3b` has none. The JSON key contract was **never sent**. The model's
prose was then parsed as JSON and blamed for not being JSON. Asked properly,
`llama3.2:3b` returns valid JSON in 5.0 s.

**What replaced it.** `generate_via_ollama()` gained `force_json`; the fine-tuned path
is untouched. The corrected finding is *narrower and still unflattering*: the output now
parses on every run but is of **low quality** — a live response gave
`what_broke: "ip-192-168-6-79… adservice"` and `blast_radius: "0.4"`. Escalated-analysis
accuracy remains **unmeasured**, and the dashboard still labels the second opinion
*unvalidated*.

**Evidence:** [final_verification_report.md](final_verification_report.md), bug 3;
[project_completion_summary.md](project_completion_summary.md), *Corrected 2026-07-31*.

---

## What This Cost, And Why It Is Kept

Every reversal above made the project's claims *weaker*. The headline adversarial
exposure went up, one recommended defence turned out to be three-quarters dead, a named
blind spot evaporated and was replaced by a worse one, and "embedding is robust" became
"embedding resisted one harder attack." Nothing here makes the system look better.

That is the point. The alternative was carrying six confident claims that a careful
reader could falsify with the project's own data — which is a far worse position than
having falsified them first.

## Claims Currently Standing That I Expect To Fall Next

Stated in advance, so the list stays honest rather than retrospective:

1. **The 56.7% top-3 hit rate is an in-sample figure.** The weights were grid-searched
   over all 231 vectors against the same 30 incidents the rate is reported on, so some
   of it is selection bias rather than skill. Nested cross-validation plus a
   label-permutation null would measure how much. Not built — see the Limitations
   section of [ablation_study.md](ablation_study.md).
2. **`embedding_signal_absent` has never faced an adversary who knows about it.** Every
   injector in this project is oblivious to the defence. An attacker who keeps the
   injected text's embedding share just above the 5% floor would silence the one trigger
   that works.
3. **Every number here comes from one system.** 30 incidents, one 12-node topology, one
   fault family. The graph signal in particular is measured against a single dependency
   structure.
