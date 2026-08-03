import * as React from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '@/lib/utils';

/**
 * Badge variants map 1:1 onto the incident colour vocabulary defined in
 * index.css. There is no "primary" or "success" here on purpose — a badge in
 * this dashboard always names something measured (injected, ground truth, the
 * gate, the escalation path), never a generic status.
 */
const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-[0.08em] whitespace-nowrap',
  {
    variants: {
      tone: {
        neutral: 'border-border-strong bg-muted text-muted-foreground',
        injected: 'border-injected-line bg-injected-bg text-injected',
        truth: 'border-truth-line bg-truth-bg text-truth',
        escalate: 'border-escalate-line bg-escalate-bg text-escalate',
        warn: 'border-warn-line bg-warn-bg text-warn',
        alerting: 'border-alerting-line bg-alerting-bg text-alerting',
        accent: 'border-brand/30 bg-brand/10 text-brand',
        outline: 'border-border-strong bg-transparent text-muted-foreground',
      },
    },
    defaultVariants: { tone: 'neutral' },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, tone, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />;
}

export { Badge, badgeVariants };
