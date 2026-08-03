import React from 'react';
import { Pause, Play, RotateCcw, TriangleAlert } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

const SPEEDS = [1, 5, 10];

const STATUS_TONE = {
  streaming: 'bg-brand',
  connecting: 'bg-warn',
  complete: 'bg-muted-foreground',
  closed: 'bg-muted-foreground',
  error: 'bg-injected',
};

/**
 * Play / pause / reset plus an explicit speed control.
 *
 * The speed setting divides the delay between streamed alerts and NOTHING else.
 * Escalation latency is a real model call measured with perf_counter; it is
 * reported as measured at every speed. Whenever playback is not 1x, that is
 * stated on screen rather than left for the viewer to infer.
 *
 * Sits directly under the top bar as a transport strip, with the alert-progress
 * meter as the strip's own bottom edge — the progress bar and the rule below the
 * controls are the same 3px of screen, so the shell gains a transport without
 * gaining a row of chrome.
 */
export default function ReplayControls({
  status,
  speed,
  paused,
  onSend,
  elapsedSeconds,
  nAlerts,
  nAlertsTotal,
}) {
  const done = nAlerts ?? 0;
  const total = nAlertsTotal ?? 0;
  const pct = total > 0 ? Math.min(100, (done / total) * 100) : 0;

  return (
    <section aria-label="Replay controls" className="shrink-0 border-b border-border bg-background">
      <div className="flex h-11 items-center justify-between gap-4 px-4">
        <div className="flex items-center gap-1.5">
          <Button
            variant="outline"
            size="sm"
            onClick={() => onSend({ action: paused ? 'resume' : 'pause' })}
            disabled={status !== 'streaming'}
          >
            {paused ? <Play className="h-3 w-3" /> : <Pause className="h-3 w-3" />}
            {paused ? 'Play' : 'Pause'}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => onSend({ action: 'reset' })}>
            <RotateCcw className="h-3 w-3" />
            Reset
          </Button>

          <div
            role="group"
            aria-label="Playback speed"
            className="ml-2 flex items-center gap-0.5 rounded-md border border-border p-0.5"
          >
            {SPEEDS.map((value) => (
              <Button
                key={value}
                size="sm"
                variant={value === speed ? 'active' : 'ghost'}
                aria-pressed={value === speed}
                className="h-6 px-2"
                onClick={() => onSend({ action: 'speed', value })}
              >
                {value}x
              </Button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-4 text-[11.5px] text-muted-foreground">
          <span>
            alert <span className="num text-foreground">{nAlerts ?? 0}</span> /{' '}
            <span className="num">{nAlertsTotal ?? '?'}</span>
          </span>
          <span className="hidden sm:inline">
            incident clock{' '}
            <span className="num text-foreground">
              {Number(elapsedSeconds ?? 0).toFixed(1)}s
            </span>
          </span>
          <span className="flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className={cn(
                'inline-block h-1.5 w-1.5 rounded-full',
                STATUS_TONE[status] ?? 'bg-muted-foreground',
                status === 'streaming' && 'animate-pip'
              )}
            />
            {status}
          </span>
        </div>
      </div>

      {/* Progress reflects alerts consumed, which is the only thing speed changes. */}
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={total || 100}
        aria-valuenow={done}
        aria-label="Alerts streamed"
        className="h-[2px] w-full bg-secondary"
      >
        <div
          className="h-full bg-brand transition-[width] duration-500 ease-out"
          style={{ width: `${pct}%` }}
        />
      </div>

      {speed !== 1 && (
        <p
          data-testid="speed-warning"
          className="flex items-start gap-2 border-t border-warn-line bg-warn-bg px-4 py-2 text-[11.5px] leading-relaxed text-warn"
        >
          <TriangleAlert className="mt-px h-3.5 w-3.5 shrink-0" />
          <span>
            Playback compressed to <strong>{speed}x</strong> real time. Alert arrival is sped up;
            escalation latency is <strong>not</strong> — that counter always shows real seconds.
          </span>
        </p>
      )}
    </section>
  );
}
