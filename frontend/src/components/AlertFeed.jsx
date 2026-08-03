import React, { useEffect, useRef } from 'react';
import { cn } from '@/lib/utils';
import { Badge, Card, CardBody, CardHeader, StatusDot } from './primitives/index.jsx';

/**
 * The raw alert stream, terminal style.
 *
 * Structure follows 21st.dev's "Data Stream" pattern — timestamped rows, a
 * type-coloured status dot, a live header count.
 *
 * One deliberate departure: that component staggers entries onto the screen with
 * a 300 ms timer. Here the entries ARE the real arrival order, streamed by the
 * backend at the incident's own pace, so an artificial reveal timer would
 * decouple what you see from when the alert actually landed. Each row animates
 * once as it arrives and never again.
 *
 * This panel exists because `new_alert` was being sent on every frame and
 * rendered nowhere — the alerts driving every ranking were invisible.
 */
/**
 * @param {{
 *   alerts?: import('../incident/types').Alert[],
 *   total?: number,
 *   streaming?: boolean,
 *   tall?: boolean,
 * }} props
 */
export default function AlertFeed({ alerts = [], total, streaming = false, tall = false }) {
  const scrollRef = useRef(null);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [alerts.length]);

  const injectedCount = alerts.filter((a) => a.is_injected).length;

  return (
    <Card
      className={cn('feed min-h-0', tall && 'feed--tall')}
      data-state={alerts.length ? 'ready' : 'idle'}
    >
      <CardHeader
        title="Alert stream"
        aside={
          <>
            {injectedCount > 0 && <Badge tone="injected">{injectedCount} injected</Badge>}
            <StatusDot state={streaming ? 'live' : 'idle'} pulse={streaming} />
            <span className="feed__count num text-[11.5px] text-muted-foreground">
              {alerts.length}/{total ?? '?'}
            </span>
          </>
        }
      />
      <CardBody className="flex min-h-0 flex-col px-0 pb-0">
        {alerts.length === 0 ? (
          <p className="feed__empty px-5 py-10 text-center text-[12px] text-subtle">
            Waiting for the first alert…
          </p>
        ) : (
          <ul
            className={cn(
              'feed__scroll min-h-0 flex-1 overflow-y-auto border-t border-border',
              tall ? 'max-h-[calc(100vh-19rem)]' : 'max-h-[280px]'
            )}
            ref={scrollRef}
            aria-label="Alert stream"
            aria-live="polite"
          >
            {alerts.map((alert, i) => (
              <li
                key={`${alert.service}-${alert.timestamp}-${i}`}
                className={cn(
                  'feed__row flex animate-rowin items-baseline gap-2.5 border-b border-border/70 px-5 py-2 text-[11.5px] last:border-b-0',
                  alert.is_injected && 'feed__row--injected tone-injected tone-edge bg-injected-bg/40',
                  alert.severity === 'critical' && 'feed__row--critical'
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    'feed__dot mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full',
                    alert.is_injected
                      ? 'bg-injected'
                      : alert.severity === 'critical'
                        ? 'bg-alerting'
                        : 'bg-subtle'
                  )}
                />
                <span className="feed__time num shrink-0 text-subtle">
                  {formatTime(alert.timestamp)}
                </span>
                <span
                  className={cn(
                    'feed__service num w-[13ch] shrink-0 truncate',
                    alert.is_injected ? 'text-injected' : 'text-foreground'
                  )}
                >
                  {alert.service}
                </span>
                <span className="feed__msg min-w-0 flex-1 text-muted-foreground">
                  {alert.is_injected && <Badge tone="injected">INJ</Badge>}{' '}
                  {alert.message}
                </span>
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  );
}

function formatTime(ts) {
  if (!ts) return '--:--:--';
  // Backend sends ISO-8601; show wall-clock only — the incident clock lives in
  // the replay controls and duplicating a full timestamp per row is noise.
  const match = String(ts).match(/T(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] : String(ts).slice(0, 8);
}
