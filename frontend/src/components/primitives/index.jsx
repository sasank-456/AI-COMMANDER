import React from 'react';
import { cn } from '@/lib/utils';
import { Badge as UiBadge } from '@/components/ui/badge';
import { Button as UiButton } from '@/components/ui/button';

/**
 * Composable primitives for the dashboard.
 *
 * These predate the Efferd theme and are now a thin adaptation layer over
 * `@/components/ui/*`: the shadcn primitives supply the styling, while the
 * legacy BEM class names (`card`, `card__header`, `badge--injected`…) stay on
 * the elements as structural hooks. Two reasons they stay. The test suite
 * addresses panels through them, and — more importantly — they are the only
 * place the incident colour vocabulary is named in the markup, so a reviewer can
 * still read "this element is tone `injected`" without decoding a utility
 * string.
 *
 * The `tone` prop maps to the load-bearing vocabulary defined in index.css:
 * injected / truth / escalate / alerting / warn each mean exactly one thing
 * across the whole app.
 */

/* ---------------------------------------------------------------- Card -- */

/**
 * Deliberately borderless. Panels sit inside a `.hair-grid`, which supplies the
 * 1px rules between cells; a border here as well would double every seam and
 * lose the flush, single-instrument look the theme is built on.
 */
export function Card({ tone, className = '', children, ...rest }) {
  const accent = tone ? ` card--accent card--accent-${tone} tone-${tone} tone-edge` : '';
  return (
    <section
      className={cn('card flex min-w-0 flex-col bg-card text-card-foreground', accent, className)}
      {...rest}
    >
      {children}
    </section>
  );
}

export function CardHeader({ title, aside, id }) {
  return (
    <header className="card__header flex items-start justify-between gap-3 px-5 pb-3 pt-4">
      <h2 className="card__title text-[13.5px] font-semibold leading-tight tracking-tight" id={id}>
        {title}
      </h2>
      {aside && <div className="card__aside flex shrink-0 items-center gap-1.5">{aside}</div>}
    </header>
  );
}

export function CardBody({ className = '', children }) {
  return <div className={cn('card__body flex-1 px-5 pb-4 text-[12.5px]', className)}>{children}</div>;
}

export function CardFooter({ children }) {
  return (
    <div className="card__footer mt-auto border-t border-border px-5 py-3 text-[11.5px] leading-relaxed text-muted-foreground">
      {children}
    </div>
  );
}

/* --------------------------------------------------------------- Badge -- */

export function Badge({ tone = 'neutral', className, children, ...rest }) {
  return (
    <UiBadge tone={tone} className={cn(`badge badge--${tone}`, className)} {...rest}>
      {children}
    </UiBadge>
  );
}

/* ----------------------------------------------------------- StatusDot -- */

const DOT_TONE = {
  live: 'bg-brand',
  pending: 'bg-warn',
  error: 'bg-injected',
  idle: 'bg-subtle',
};

export function StatusDot({ state = 'idle', pulse = false, label }) {
  return (
    <span
      className={cn(
        `dot dot--${state}`,
        'inline-block h-1.5 w-1.5 shrink-0 rounded-full',
        DOT_TONE[state] ?? DOT_TONE.idle,
        pulse && 'animate-pip'
      )}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    />
  );
}

/* -------------------------------------------------------------- Button -- */

export function Button({ active = false, size, className = '', children, ...rest }) {
  return (
    <UiButton
      variant={active ? 'active' : 'outline'}
      size={size === 'sm' ? 'sm' : 'default'}
      className={cn('btn', active && 'btn--active', size === 'sm' && 'btn--sm', className)}
      aria-pressed={active || undefined}
      {...rest}
    >
      {children}
    </UiButton>
  );
}

/* ------------------------------------------------------------ Skeleton -- */

const SK_VARIANT = {
  line: 'h-3 rounded',
  text: 'h-2.5 rounded',
  value: 'h-7 rounded',
};

export function Skeleton({ variant = 'line', width, style, className, ...rest }) {
  return (
    <span
      className={cn(
        `sk sk--${variant}`,
        'block animate-pulse bg-secondary',
        SK_VARIANT[variant] ?? SK_VARIANT.line,
        className
      )}
      style={{ width, display: 'block', ...style }}
      aria-hidden="true"
      {...rest}
    />
  );
}

/**
 * A loading placeholder shaped like the panel it replaces, so content landing
 * causes no layout shift. `lines` is a list of widths, read top to bottom.
 */
export function SkeletonPanel({ lines = ['70%', '100%', '45%'], value = false, label }) {
  return (
    <div
      className="sk-stack flex flex-col gap-2"
      role="status"
      aria-live="polite"
      aria-label={label || 'Loading'}
    >
      {value && <Skeleton variant="value" width="40%" />}
      {lines.map((w, i) => (
        <Skeleton key={i} variant={i === 0 ? 'line' : 'text'} width={w} />
      ))}
      <span className="sr-only" style={SR_ONLY}>
        {label || 'Loading'}
      </span>
    </div>
  );
}

const SR_ONLY = {
  position: 'absolute',
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: 'hidden',
  clip: 'rect(0,0,0,0)',
  whiteSpace: 'nowrap',
  border: 0,
};

export function SrOnly({ children }) {
  return <span style={SR_ONLY}>{children}</span>;
}

/* ---------------------------------------------------------------- Stat -- */

export function Stat({ label, value, hint, large = false, title }) {
  return (
    <div className="stat" title={title}>
      <p className="stat__label eyebrow">{label}</p>
      <p
        className={cn(
          'stat__value mt-2 truncate font-semibold tracking-tight text-foreground',
          large ? 'stat__value--lg text-[30px] leading-none' : 'text-[24px] leading-none'
        )}
      >
        {value}
      </p>
      {hint && <p className="stat__hint mt-2 text-[11.5px] leading-snug text-muted-foreground">{hint}</p>}
    </div>
  );
}

/* ------------------------------------------------------------- Tooltip -- */

/** CSS-only tooltip. Focusable so keyboard users reach it, not hover-only. */
export function Tooltip({ children, content }) {
  return (
    <span className="tip group relative inline-flex cursor-help border-b border-dotted border-border-strong" tabIndex={0}>
      {children}
      <span
        role="tooltip"
        className="tip__body pointer-events-none absolute bottom-full left-0 z-40 mb-1.5 w-56 rounded-md border border-border-strong bg-popover px-2.5 py-2 text-[11px] font-normal leading-relaxed text-muted-foreground opacity-0 shadow-lg shadow-black/70 transition-opacity group-hover:opacity-100 group-focus:opacity-100"
      >
        {content}
      </span>
    </span>
  );
}

/* ------------------------------------------------------------- Callout -- */

export function Callout({ tone, dashed = false, className, children, ...rest }) {
  return (
    <div
      className={cn(
        'callout rounded-md border p-3 text-[12px] leading-relaxed',
        tone ? `callout--${tone} tone-${tone}` : '',
        tone ? 'border-[color:var(--tone-line)] bg-[color:var(--tone-bg)] text-[color:var(--tone)]' : 'border-border bg-muted text-muted-foreground',
        dashed && 'callout--dashed border-dashed',
        className
      )}
      {...rest}
    >
      {children}
    </div>
  );
}
