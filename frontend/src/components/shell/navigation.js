/**
 * The investigation, as an ordered route table.
 *
 * Order is the argument, not alphabetical convenience: a viewer moves from the
 * answer (Overview) to why the system believes it (Causal Analysis), to where it
 * sits in the topology (Service Graph), to the raw input (Alert Stream), to what
 * a weaker system would have said (Baselines), and finally to what happened when
 * the system distrusted itself (Escalation).
 *
 * `blurb` is the one-line "what question does this page answer" shown in the
 * page header, so no page is ever an unlabelled wall of panels.
 *
 * `group` sorts the routes into the three sidebar sections. The Efferd shell
 * labels its nav groups, and labelling them by the STAGE of the investigation —
 * finding, evidence, adjudication — makes the sidebar itself state the argument
 * rather than being six flat links.
 */
export const NAV_GROUPS = [
  { id: 'finding', label: 'The finding' },
  { id: 'evidence', label: 'The evidence' },
  { id: 'adjudication', label: 'Adjudication' },
];

export const NAV_ITEMS = [
  {
    to: '/',
    label: 'Overview',
    eyebrow: 'The answer',
    blurb: 'What broke, what the system concluded, and whether it can be trusted.',
    icon: 'target',
    group: 'finding',
  },
  {
    to: '/causal',
    label: 'Causal Analysis',
    eyebrow: 'The reasoning',
    blurb:
      'Every candidate with its full signal breakdown, and the confidence margin over time.',
    icon: 'layers',
    group: 'finding',
  },
  {
    to: '/graph',
    label: 'Service Graph',
    eyebrow: 'The topology',
    blurb:
      'The measured dependency graph, and where each candidate sits inside it.',
    icon: 'graph',
    group: 'evidence',
  },
  {
    to: '/alerts',
    label: 'Alert Stream',
    eyebrow: 'The raw input',
    blurb: 'Every alert as it arrived, including the synthetic ones.',
    icon: 'stream',
    group: 'evidence',
  },
  {
    to: '/baselines',
    label: 'Baselines',
    eyebrow: 'The comparison',
    blurb: 'What an embedding-only ranker would have said instead.',
    icon: 'compare',
    group: 'evidence',
  },
  {
    to: '/escalation',
    label: 'Escalation',
    eyebrow: 'The second opinion',
    blurb:
      'Which trigger fired, what the larger model said, and the incident summary.',
    icon: 'escalate',
    group: 'adjudication',
  },
];

export default NAV_ITEMS;
