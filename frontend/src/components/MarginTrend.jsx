import React, { useMemo } from 'react';
import { Badge, Card, CardBody, CardFooter, CardHeader } from './primitives/index.jsx';

/**
 * The rank-1/rank-2 margin over the life of the incident.
 *
 * This is the single most important shape in the demo and it was previously
 * invisible: the hook collected `history` on every frame and no component ever
 * read it. Phase 3's abstention gate fires below 0.05, and Phase 5's finding is
 * that injection *widens* the margin rather than narrowing it — so a viewer
 * needs to see the margin dip under the gate and then climb back above it while
 * the top candidate is an injected alert. A single current number cannot show
 * that; the trajectory can.
 *
 * Everything drawn here is measured: one point per received frame, the real
 * 0.05 threshold, and a marker on every frame whose rank-1 was injected.
 * No smoothing, no interpolation, no synthetic points.
 *
 * Hand-drawn SVG rather than the recharts line used elsewhere in this build.
 * The series is short and irregular, the gate is a hard reference the eye has to
 * land on, and every frame with an injected rank-1 needs its own marker — three
 * requirements that cost more in chart-library configuration than the ~30 lines
 * of path arithmetic below, and that this way stay exactly as measured.
 */
const W = 460;
const H = 132;
const PAD = { top: 12, right: 10, bottom: 18, left: 32 };
const GATE = 0.05;

/** @param {{ history?: import('../incident/types').IncidentUpdate[] }} props */
export default function MarginTrend({ history = [] }) {
  const model = useMemo(() => {
    const points = history
      .map((frame) => ({
        margin: frame?.confidence?.confidence,
        injected: Boolean(frame?.truth?.causal_top1_is_injected),
        low: Boolean(frame?.confidence?.low_confidence),
        n: frame?.n_alerts,
      }))
      .filter((p) => typeof p.margin === 'number');
    if (points.length < 2) return null;

    const max = Math.max(GATE * 1.4, ...points.map((p) => p.margin));
    const innerW = W - PAD.left - PAD.right;
    const innerH = H - PAD.top - PAD.bottom;
    const x = (i) => PAD.left + (innerW * i) / (points.length - 1);
    const y = (v) => PAD.top + innerH - (innerH * v) / max;

    return {
      points,
      max,
      x,
      y,
      gateY: y(GATE),
      line: points.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(p.margin).toFixed(1)}`).join(' '),
      area:
        `M${x(0).toFixed(1)},${(H - PAD.bottom).toFixed(1)} ` +
        points.map((p, i) => `L${x(i).toFixed(1)},${y(p.margin).toFixed(1)}`).join(' ') +
        ` L${x(points.length - 1).toFixed(1)},${(H - PAD.bottom).toFixed(1)} Z`,
    };
  }, [history]);

  const latest = model?.points[model.points.length - 1];
  const dipped = model?.points.some((p) => p.low);
  const injectedNow = latest?.injected;

  return (
    <Card className="trend" data-state={model ? 'ready' : 'idle'} tone={injectedNow ? 'injected' : undefined}>
      <CardHeader
        title="Confidence margin over time"
        aside={
          model ? (
            <Badge tone={latest.low ? 'warn' : injectedNow ? 'injected' : 'accent'}>
              {latest.margin.toFixed(4)}
            </Badge>
          ) : null
        }
      />
      <CardBody>
        {!model ? (
          <p className="trend__empty py-8 text-center text-[12px] text-subtle">
            Collecting frames… the trend needs at least two.
          </p>
        ) : (
          <>
            <svg
              viewBox={`0 0 ${W} ${H}`}
              className="trend__svg w-full"
              role="img"
              aria-label={
                `Rank-1 to rank-2 margin across ${model.points.length} frames, ` +
                `currently ${latest.margin.toFixed(4)}, abstention gate at ${GATE}`
              }
            >
              <defs>
                <linearGradient id="trendFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--color-brand)" stopOpacity="0.28" />
                  <stop offset="100%" stopColor="var(--color-brand)" stopOpacity="0" />
                </linearGradient>
                {/* The Efferd reference gives its chart lines a soft bloom. It is
                    the one purely atmospheric effect in this panel; the geometry
                    underneath is untouched. */}
                <filter id="trendGlow" x="-20%" y="-40%" width="140%" height="180%">
                  <feGaussianBlur stdDeviation="2.5" result="blur" />
                  <feMerge>
                    <feMergeNode in="blur" />
                    <feMergeNode in="SourceGraphic" />
                  </feMerge>
                </filter>
              </defs>

              {/* Abstention gate — the line Phase 3 decides on. */}
              <line
                x1={PAD.left}
                y1={model.gateY}
                x2={W - PAD.right}
                y2={model.gateY}
                className="trend__gate stroke-warn"
                strokeWidth="1"
                strokeDasharray="3 3"
                opacity="0.65"
              />
              <text
                x={2}
                y={model.gateY + 3}
                className="fill-warn font-mono"
                fontSize="8.5"
              >
                {GATE.toFixed(2)}
              </text>
              <text x={2} y={PAD.top + 4} className="fill-[color:var(--color-subtle)] font-mono" fontSize="8.5">
                {model.max.toFixed(2)}
              </text>

              <path d={model.area} className="trend__area" fill="url(#trendFill)" />
              <path
                d={model.line}
                className="trend__line stroke-brand"
                fill="none"
                strokeWidth="1.75"
                strokeLinejoin="round"
                strokeLinecap="round"
                filter="url(#trendGlow)"
              />

              {/* One marker per frame whose rank-1 was an injected alert. */}
              {model.points.map((p, i) =>
                p.injected ? (
                  <circle
                    key={i}
                    cx={model.x(i)}
                    cy={model.y(p.margin)}
                    r="2.6"
                    className="trend__mark fill-injected"
                    stroke="var(--color-background)"
                    strokeWidth="1"
                  />
                ) : null
              )}
            </svg>

            <div className="trend__meta mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-muted-foreground">
              <span className="trend__legend flex items-center gap-1.5">
                <span aria-hidden="true" className="trend__swatch h-0.5 w-3 rounded-full bg-brand" />
                margin
              </span>
              <span className="trend__legend flex items-center gap-1.5">
                <span aria-hidden="true" className="trend__swatch h-0.5 w-3 rounded-full bg-warn" />
                gate {GATE}
              </span>
              <span className="trend__legend flex items-center gap-1.5">
                <span aria-hidden="true" className="trend__swatch h-1.5 w-1.5 rounded-full bg-injected" />
                injected at rank 1
              </span>
              <span className="num ml-auto text-subtle">{model.points.length} frames</span>
            </div>
          </>
        )}
      </CardBody>
      {model && (
        <CardFooter>
          {dipped
            ? 'The margin dipped below the gate and recovered. Note what that means: the gate ' +
              'only objects while the margin is low — it goes quiet again as the ranking ' +
              'hardens, whether or not the winner is the right one.'
            : 'The margin has stayed above the abstention gate for the whole incident, so ' +
              "Phase 3's gate never objected."}
        </CardFooter>
      )}
    </Card>
  );
}
