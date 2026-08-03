# Frozen Eval Test Set

*Generated ONCE by `python -m src.eval_test_set_builder` on 2026-07-04 14:17 UTC, BEFORE any ranker performance was viewed. Locked thereafter.*

- **SHA-256: `65a9d944265d0de6304d4a8bfe6bd38884dad00804a95de41cd1c3113bc9ba4a`**
- Size: **30** incidents (requested 40; the dataset contains 30 labeled incidents — all of them are used)
- Difficulty distribution: {'hard': 30}
- Difficulty heuristic (pre-ranker, no embeddings, no ranker output):
  services with ≥ warning events **after fault injection** — ≤2 clear-cut,
  3–6 moderate, ≥7 hard; plus any incident whose
  2nd-most-anomalous service has ≥ 90% of the top service's raw anomalous
  event count is escalated to hard (ambiguous anomaly pattern).

Any eval run verifies this file against the hash above via
`load_frozen_test_set()` and refuses to run on mismatch.

| incident_id | difficulty | true_root_cause | alerting services | events |
|---|---|---|---|---|
| re3-ob_adservice_f3_1 | hard | adservice | 16 | 5868 |
| re3-ob_adservice_f3_2 | hard | adservice | 15 | 5455 |
| re3-ob_adservice_f3_3 | hard | adservice | 14 | 5445 |
| re3-ob_adservice_f4_1 | hard | adservice | 16 | 5914 |
| re3-ob_adservice_f4_2 | hard | adservice | 15 | 5917 |
| re3-ob_adservice_f4_3 | hard | adservice | 13 | 5876 |
| re3-ob_adservice_f5_1 | hard | adservice | 15 | 5860 |
| re3-ob_adservice_f5_2 | hard | adservice | 16 | 5847 |
| re3-ob_adservice_f5_3 | hard | adservice | 14 | 5907 |
| re3-ob_cartservice_f1_1 | hard | cartservice | 14 | 5922 |
| re3-ob_cartservice_f1_2 | hard | cartservice | 14 | 5893 |
| re3-ob_cartservice_f1_3 | hard | cartservice | 15 | 5865 |
| re3-ob_currencyservice_f1_1 | hard | currencyservice | 13 | 5825 |
| re3-ob_currencyservice_f1_2 | hard | currencyservice | 15 | 5841 |
| re3-ob_currencyservice_f1_3 | hard | currencyservice | 15 | 5827 |
| re3-ob_emailservice_f1_1 | hard | emailservice | 16 | 5914 |
| re3-ob_emailservice_f1_2 | hard | emailservice | 13 | 5813 |
| re3-ob_emailservice_f1_3 | hard | emailservice | 15 | 5883 |
| re3-ob_emailservice_f2_1 | hard | emailservice | 15 | 5828 |
| re3-ob_emailservice_f2_2 | hard | emailservice | 16 | 5923 |
| re3-ob_emailservice_f2_3 | hard | emailservice | 14 | 5916 |
| re3-ob_emailservice_f3_1 | hard | emailservice | 15 | 5949 |
| re3-ob_emailservice_f3_2 | hard | emailservice | 15 | 5871 |
| re3-ob_emailservice_f3_3 | hard | emailservice | 15 | 5932 |
| re3-ob_emailservice_f4_1 | hard | emailservice | 15 | 5874 |
| re3-ob_emailservice_f4_2 | hard | emailservice | 16 | 5897 |
| re3-ob_emailservice_f4_3 | hard | emailservice | 16 | 5937 |
| re3-ob_emailservice_f5_1 | hard | emailservice | 14 | 5886 |
| re3-ob_emailservice_f5_2 | hard | emailservice | 14 | 5852 |
| re3-ob_emailservice_f5_3 | hard | emailservice | 15 | 5894 |
