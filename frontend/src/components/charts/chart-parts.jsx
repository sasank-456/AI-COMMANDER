import React from 'react';

/**
 * Shared chart furniture.
 *
 * Recharts defaults — white grid, boxed tooltip, axis lines and ticks — fight
 * the Efferd look, which uses one faint horizontal rule set, no axis chrome at
 * all, and small wide-tracked labels. Rather than repeat eight override props on
 * every chart, the shared bits live here.
 */

export const AXIS = {
  stroke: 'transparent',
  tickLine: false,
  axisLine: false,
  tick: { fill: 'var(--color-subtle)', fontSize: 10.5 },
};

export const GRID = {
  stroke: 'var(--color-border)',
  strokeDasharray: '0',
  vertical: false,
};

export const SIGNAL_COLOR = {
  embedding: 'var(--color-embedding)',
  timestamp: 'var(--color-timestamp)',
  graph: 'var(--color-graph)',
};

/** Dark, hairline-bordered tooltip. `rows` is [{label, value, color}]. */
export function ChartTooltip({ title, subtitle, rows = [] }) {
  return (
    <div className="min-w-[168px] rounded-lg border border-border-strong bg-popover px-3 py-2 shadow-lg shadow-black/70">
      <p className="text-[12px] font-medium text-foreground">{title}</p>
      {subtitle && <p className="mt-0.5 text-[10.5px] text-subtle">{subtitle}</p>}
      {rows.length > 0 && (
        <ul className="mt-2 space-y-1">
          {rows.map((row) => (
            <li key={row.label} className="flex items-center gap-2 text-[11px]">
              {row.color && (
                <span
                  aria-hidden="true"
                  className="h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ background: row.color }}
                />
              )}
              <span className="text-muted-foreground">{row.label}</span>
              <span className="num ml-auto text-foreground">{row.value}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The header row every chart panel shares: title, trend pill, one-line caption. */
export function ChartHeading({ title, pill, caption }) {
  return (
    <div className="px-5 pb-4 pt-4">
      <div className="flex items-center gap-2">
        <h3 className="text-[13.5px] font-semibold tracking-tight">{title}</h3>
        {pill}
      </div>
      {caption && <p className="mt-1 text-[12px] text-muted-foreground">{caption}</p>}
    </div>
  );
}

/** Legend swatch + label, used under both charts. */
export function LegendKey({ color, children, shape = 'bar' }) {
  return (
    <span className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
      <span
        aria-hidden="true"
        className={shape === 'dot' ? 'h-1.5 w-1.5 rounded-full' : 'h-2 w-2 rounded-[2px]'}
        style={{ background: color }}
      />
      {children}
    </span>
  );
}
