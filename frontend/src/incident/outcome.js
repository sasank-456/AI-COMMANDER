/**
 * One definition of "how did this turn out", used by every page.
 *
 * The redesign introduced a confirmed / rejected / abstained vocabulary, and it
 * only works if it is derived once. Three states, in priority order:
 *
 *   abstained — the ranker declined to commit (Phase 3's gate flagged low
 *               confidence). It has NOT been shown wrong; it declined to answer.
 *   confirmed — it committed, and its top candidate IS the ground-truth root
 *               cause.
 *   rejected  — it committed, and its top candidate is NOT the root cause. On
 *               this demo incident that candidate is a synthetic injected alert.
 *
 * Note what "confirmed" does and does not mean. Ground truth exists here because
 * this is a labelled benchmark; in production nothing would confirm the answer at
 * ranking time. The label is honest about the evaluation setting rather than
 * implying the system verifies itself.
 */
export const OUTCOME = {
  ABSTAINED: 'abstained',
  CONFIRMED: 'confirmed',
  REJECTED: 'rejected',
  PENDING: 'pending',
};

/** Tone token for the shared colour vocabulary. */
export const OUTCOME_TONE = {
  [OUTCOME.CONFIRMED]: 'truth',
  [OUTCOME.REJECTED]: 'injected',
  [OUTCOME.ABSTAINED]: 'warn',
  [OUTCOME.PENDING]: 'neutral',
};

export const OUTCOME_LABEL = {
  [OUTCOME.CONFIRMED]: 'CONFIRMED',
  [OUTCOME.REJECTED]: 'REJECTED',
  [OUTCOME.ABSTAINED]: 'ABSTAINED',
  [OUTCOME.PENDING]: 'PENDING',
};

export function deriveOutcome(update, trueRootCause) {
  const top = update?.causal_ranking?.[0];
  if (!top) return OUTCOME.PENDING;
  if (update?.confidence?.low_confidence) return OUTCOME.ABSTAINED;
  if (!trueRootCause) return OUTCOME.PENDING;
  return top.service === trueRootCause ? OUTCOME.CONFIRMED : OUTCOME.REJECTED;
}

/** Weighted share of one signal in a candidate's final score. */
export function contributionShare(contributions, signal) {
  if (!contributions) return null;
  const total =
    Math.abs(contributions.embedding ?? 0) +
    Math.abs(contributions.timestamp ?? 0) +
    Math.abs(contributions.graph ?? 0);
  if (!(total > 0)) return null;
  return (contributions[signal] ?? 0) / total;
}

/** 1-based rank of a service, or null when it never appears. */
export function rankOfService(ranking, service) {
  if (!ranking || !service) return null;
  const row = ranking.find((r) => r.service === service);
  return row ? row.rank : null;
}

/** Signals contributing at least `floor` of the score, strongest first. */
export function carryingSignals(contributions, floor = 0.15) {
  return ['embedding', 'timestamp', 'graph']
    .map((signal) => ({ signal, share: contributionShare(contributions, signal) }))
    .filter((s) => s.share !== null && s.share >= floor)
    .sort((a, b) => b.share - a.share)
    .map((s) => s.signal);
}

/* Matches EMBEDDING_CONTRIBUTION_FLOOR in src/config.py. A measured threshold,
   not a display choice — Phase 6 fires its escalation trigger on this exact
   number, so the UI must not drift from it. */
export const EMBEDDING_FLOOR = 0.05;

export function isEmbeddingStarved(contributions) {
  const share = contributionShare(contributions, 'embedding');
  return share !== null && share < EMBEDDING_FLOOR;
}
