import * as React from 'react';
import { cn } from '@/lib/utils';

interface ProgressProps extends React.HTMLAttributes<HTMLDivElement> {
  value: number;
  max?: number;
  /** Tailwind class for the fill. Defaults to the theme's brand mint. */
  indicatorClassName?: string;
}

/**
 * A 2px meter. Hand-rolled rather than @radix-ui/react-progress because the only
 * thing it ever reports is "alerts consumed / alerts total", and a real
 * `role="progressbar"` with the right aria values is the whole requirement.
 */
const Progress = React.forwardRef<HTMLDivElement, ProgressProps>(
  ({ className, indicatorClassName, value, max = 100, ...props }, ref) => {
    const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
    return (
      <div
        ref={ref}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value}
        className={cn('h-[3px] w-full overflow-hidden bg-secondary', className)}
        {...props}
      >
        <div
          className={cn('h-full bg-brand transition-[width] duration-500 ease-out', indicatorClassName)}
          style={{ width: `${pct}%` }}
        />
      </div>
    );
  }
);
Progress.displayName = 'Progress';

export { Progress };
