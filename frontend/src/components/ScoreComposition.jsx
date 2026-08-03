import React, { useMemo } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Badge } from '@/components/ui/badge';
import { AXIS, ChartHeading, ChartTooltip, GRID, LegendKey, SIGNAL_COLOR } from './charts/chart-parts.jsx';

/**
 * What each candidate's score is actually made of.
 *
 * The single most important claim in this project is that a final score cannot
 * be read on its own: Phase 5 showed injection produces a high, clearly
 * separated, WRONG winner. So this chart never draws a final score as one bar —
 * it draws the three weighted contributions stacked, which makes a candidate
 * that won on timestamp and graph with almost no embedding term visually obvious
 * rather than something you have to compute.
 *
 * Horizontal rather than vertical bars, departing from the Efferd reference:
 * the categories here are service names like `currencyservice`, and vertical
 * bars would either truncate them or turn the axis into rotated text. The
 * reference's own rule — labels stay quiet and readable — is better served by
 * turning the chart on its side.
 */
const SIGNALS = ['embedding', 'timestamp', 'graph'];

/**
 * Axis labels are service names, and this dataset contains real EC2 hostnames
 * like `ip-192-168-6-79.ap-southeast-2.compute.internal`. Left unhandled the
 * axis clips them from the LEFT, which is the worst possible end to lose: every
 * long name collapses to `-2.compute.internal` and they stop being
 * distinguishable from each other. Truncating from the right keeps the part
 * that identifies the host, and the tooltip still carries the full name.
 */
const MAX_LABEL = 17;

function shortenService(name) {
  const s = String(name ?? '');
  return s.length > MAX_LABEL ? `${s.slice(0, MAX_LABEL - 1)}…` : s;
}

function TooltipContent({ active, payload }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  return (
    <ChartTooltip
      title={row.service}
      subtitle={`rank #${row.rank} · final score ${row.total.toFixed(4)}${
        row.injected ? ' · injected' : row.isTruth ? ' · ground truth' : ''
      }`}
      rows={SIGNALS.map((signal) => ({
        label: signal,
        color: SIGNAL_COLOR[signal],
        value:
          row.raw[signal] === null || row.raw[signal] === undefined
            ? 'not consulted'
            : `${row[signal].toFixed(4)} (${((row.share[signal] ?? 0) * 100).toFixed(0)}%)`,
      }))}
    />
  );
}

/**
 * @param {{
 *   ranking?: import('../incident/types').RankedCandidate[],
 *   trueRootCause?: string | null,
 *   limit?: number,
 *   title?: string,
 *   caption?: string,
 *   height?: number,
 * }} props
 */
export default function ScoreComposition({
  ranking = [],
  trueRootCause = null,
  limit = 7,
  title = 'Score composition',
  caption = 'Weighted signal contributions per candidate — never a bare final score.',
  height = 260,
}) {
  const data = useMemo(
    () =>
      ranking.slice(0, limit).map((row) => {
        const c = row.component_contributions ?? {};
        const total =
          Math.abs(c.embedding ?? 0) + Math.abs(c.timestamp ?? 0) + Math.abs(c.graph ?? 0);
        return {
          service: row.service,
          rank: row.rank,
          injected: Boolean(row.is_injected),
          isTruth: row.service === trueRootCause,
          embedding: c.embedding ?? 0,
          timestamp: c.timestamp ?? 0,
          graph: c.graph ?? 0,
          total: row.final_score ?? 0,
          raw: {
            embedding: row.embedding_score,
            timestamp: row.timestamp_score,
            graph: row.graph_score,
          },
          share: {
            embedding: total > 0 ? (c.embedding ?? 0) / total : null,
            timestamp: total > 0 ? (c.timestamp ?? 0) / total : null,
            graph: total > 0 ? (c.graph ?? 0) / total : null,
          },
        };
      }),
    [ranking, limit, trueRootCause]
  );

  const weights = ranking[0]?.component_weights_used;

  return (
    <div className="flex h-full flex-col">
      <ChartHeading
        title={title}
        pill={
          weights ? (
            <Badge tone="outline">
              {weights.embedding} / {weights.timestamp} / {weights.graph}
            </Badge>
          ) : null
        }
        caption={caption}
      />

      <div className="flex-1 px-2 pb-1">
        {data.length === 0 ? (
          <p className="px-3 py-10 text-center text-[12px] text-subtle">
            No candidates yet — waiting for the first alert.
          </p>
        ) : (
          <ResponsiveContainer width="100%" height={height}>
            <BarChart
              layout="vertical"
              data={data}
              margin={{ top: 4, right: 16, bottom: 4, left: 4 }}
              barCategoryGap={9}
            >
              <CartesianGrid {...GRID} horizontal={false} vertical />
              <XAxis type="number" {...AXIS} />
              <YAxis
                type="category"
                dataKey="service"
                width={118}
                tickFormatter={shortenService}
                {...AXIS}
                tick={{ fill: 'var(--color-muted-foreground)', fontSize: 10.5 }}
              />
              <Tooltip content={<TooltipContent />} cursor={{ fill: 'var(--color-muted)' }} />
              {SIGNALS.map((signal, i) => (
                <Bar
                  key={signal}
                  dataKey={signal}
                  stackId="score"
                  fill={SIGNAL_COLOR[signal]}
                  radius={i === SIGNALS.length - 1 ? [0, 2, 2, 0] : 0}
                  isAnimationActive={false}
                >
                  {/* Rank 1 is drawn at full strength and everything below it is
                      dimmed, so the winner reads first without changing hue —
                      the hues are already spoken for by the three signals. */}
                  {data.map((row) => (
                    <Cell key={row.service} fillOpacity={row.rank === 1 ? 0.95 : 0.42} />
                  ))}
                </Bar>
              ))}
            </BarChart>
          </ResponsiveContainer>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-border px-5 py-3">
        {SIGNALS.map((signal) => (
          <LegendKey key={signal} color={SIGNAL_COLOR[signal]}>
            {signal}
          </LegendKey>
        ))}
        <span className="ml-auto text-[11px] text-subtle">rank 1 solid · others dimmed</span>
      </div>
    </div>
  );
}
