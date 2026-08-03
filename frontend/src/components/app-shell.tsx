import * as React from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import {
  Activity,
  ChevronDown,
  Crosshair,
  GitBranch,
  Layers,
  PanelLeft,
  Radio,
  ShieldAlert,
  ShieldCheck,
  SplitSquareHorizontal,
  Waypoints,
} from 'lucide-react';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Progress } from '@/components/ui/progress';
import { NAV_GROUPS, NAV_ITEMS } from '@/components/shell/navigation.js';
import ReplayControls from '@/components/ReplayControls.jsx';
import { useIncident } from '@/incident/use-incident';
import { cn } from '@/lib/utils';

/**
 * The Efferd shell, adapted to an incident console.
 *
 * Three structural decisions carried over from the reference, all of which turn
 * out to matter more here than they did on a billing dashboard:
 *
 *   - Panels are divided by hairlines, not gaps. Nine panels of incident
 *     evidence on one screen only stay legible if they read as one instrument.
 *   - The nav is grouped and each group is labelled. The labels name the stage
 *     of the investigation, so the sidebar states the argument.
 *   - Colour is reserved. The chrome is monochrome; every hue on screen is
 *     carrying a claim about the data.
 *
 * What is NOT carried over: the reference's decorative "billing health" tick and
 * activity avatars. Their slots are given to the connection state and the live
 * alert count, which are the two things a viewer actually needs standing.
 */

const NAV_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  target: Crosshair,
  layers: Layers,
  graph: Waypoints,
  stream: Radio,
  compare: SplitSquareHorizontal,
  escalate: GitBranch,
};

const STATUS_TONE: Record<string, string> = {
  streaming: 'bg-brand',
  connecting: 'bg-warn',
  complete: 'bg-muted-foreground',
  closed: 'bg-muted-foreground',
  error: 'bg-injected',
};

function StatusPip({ status, className }: { status: string; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'inline-block h-1.5 w-1.5 shrink-0 rounded-full',
        STATUS_TONE[status] ?? 'bg-muted-foreground',
        status === 'streaming' && 'animate-pip',
        className
      )}
    />
  );
}

/* ------------------------------------------------------------------ sidebar */

function NavGroup({
  group,
  collapsed,
  escalated,
}: {
  group: { id: string; label: string };
  collapsed: boolean;
  escalated: boolean;
}) {
  const [open, setOpen] = React.useState(true);
  const items = NAV_ITEMS.filter((item) => item.group === group.id);
  if (!items.length) return null;

  return (
    <Collapsible open={collapsed ? true : open} onOpenChange={setOpen}>
      {!collapsed && (
        <CollapsibleTrigger className="group flex w-full items-center justify-between px-4 pb-1.5 pt-5 text-left">
          <span className="eyebrow">{group.label}</span>
          <ChevronDown
            className={cn(
              'h-3 w-3 text-subtle transition-transform duration-200',
              !open && '-rotate-90'
            )}
          />
        </CollapsibleTrigger>
      )}
      <CollapsibleContent className={cn('space-y-0.5 px-2', collapsed && 'pt-3')}>
        {items.map((item) => {
          const NavIcon = NAV_ICONS[item.icon] ?? Activity;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              title={collapsed ? item.label : undefined}
              /* `navitem` / `navitem--active` are structural hooks, not styling:
                 the navigation suite asserts that exactly one item is marked
                 active and that it is the current page. */
              className={({ isActive }) =>
                cn(
                  'navitem group relative flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] transition-colors',
                  collapsed && 'justify-center px-0',
                  isActive
                    ? 'navitem--active bg-secondary text-foreground'
                    : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground'
                )
              }
            >
              <NavIcon className="h-4 w-4 shrink-0" />
              {!collapsed && <span className="truncate">{item.label}</span>}
              {item.to === '/escalation' && escalated && (
                <span
                  className={cn(
                    'ml-auto h-1.5 w-1.5 rounded-full bg-escalate',
                    collapsed && 'absolute right-1.5 top-1.5 ml-0'
                  )}
                  title="Escalation fired"
                  aria-label="Escalation fired"
                />
              )}
            </NavLink>
          );
        })}
      </CollapsibleContent>
    </Collapsible>
  );
}

function Sidebar({ collapsed }: { collapsed: boolean }) {
  const { status, update, startInfo, escalation, largeModel } = useIncident();
  const seen = update?.n_alerts ?? 0;
  const total = startInfo?.n_alerts_total ?? 0;

  return (
    <nav
      aria-label="Investigation sections"
      className={cn(
        'brand-glow flex shrink-0 flex-col border-r border-border transition-[width] duration-200',
        collapsed ? 'w-[60px]' : 'w-[248px]'
      )}
    >
      <div
        className={cn(
          'flex h-14 shrink-0 items-center gap-2.5 border-b border-border px-4',
          collapsed && 'justify-center px-0'
        )}
      >
        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded bg-brand/12 text-brand">
          <ShieldCheck className="h-3.5 w-3.5" />
        </span>
        {!collapsed && (
          <span className="truncate text-[13.5px] font-semibold tracking-tight">
            AI Incident Commander
          </span>
        )}
      </div>

      <div className="flex-1 overflow-y-auto pb-4">
        {NAV_GROUPS.map((group) => (
          <NavGroup
            key={group.id}
            group={group}
            collapsed={collapsed}
            escalated={Boolean(escalation?.triggered)}
          />
        ))}
      </div>

      {/* The reference puts a changelog card here. The equivalent standing fact
          on an incident console is the stream itself: is it live, and how far
          through the incident are we. */}
      {!collapsed && (
        <div className="shrink-0 border-t border-border px-4 py-4">
          <p className="eyebrow">Stream</p>
          <div className="mt-2 flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-[12.5px] text-foreground">
              <StatusPip status={status} />
              {status}
            </span>
            <span className="num text-[12px] text-muted-foreground">
              {seen}
              {total ? ` / ${total}` : ''}
            </span>
          </div>
          <Progress
            className="mt-2.5"
            value={seen}
            max={total || 100}
            aria-label="Alerts streamed"
          />
          <p className="mt-3 text-[11px] leading-relaxed text-subtle">
            Escalation model{' '}
            <code className="text-[10.5px] text-muted-foreground">{largeModel ?? '—'}</code>, run
            locally. Nothing in this build leaves the machine.
          </p>
        </div>
      )}

      {!collapsed && (
        <div className="shrink-0 border-t border-border px-4 py-3">
          <p className="text-[10.5px] text-subtle">Phase 7 build · local demo</p>
        </div>
      )}
    </nav>
  );
}

/* ------------------------------------------------------------------- topbar */

function TopBar({ onToggleSidebar }: { onToggleSidebar: () => void }) {
  const { pathname } = useLocation();
  const { incidentId, trueRootCause, summarizerAvailable, status } = useIncident();

  const active =
    NAV_ITEMS.find((item) => item.to !== '/' && pathname.startsWith(item.to)) ?? NAV_ITEMS[0];
  const ActiveIcon = NAV_ICONS[active.icon] ?? Activity;

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-border bg-background px-4">
      <div className="flex min-w-0 items-center gap-3">
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onToggleSidebar}
          aria-label="Toggle sidebar"
        >
          <PanelLeft className="h-4 w-4" />
        </Button>
        <span className="h-4 w-px bg-border" aria-hidden="true" />
        <div className="flex min-w-0 items-center gap-2">
          <ActiveIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          {/* `shrink-0`, not `truncate`: the page title is the answer to "where
              am I" and must never render as `Causal Ana…`. The blurb beside it
              absorbs the squeeze instead. */}
          <h1 className="shrink-0 text-[13.5px] font-medium">{active.label}</h1>
          <span aria-hidden="true" className="hidden text-subtle lg:inline">
            —
          </span>
          {/* Its own node, holding the blurb and nothing else — the page header
              is what tells a first-time viewer whether this is the page they
              need, and the navigation suite asserts on it verbatim. */}
          <span className="hidden truncate text-[12px] text-subtle lg:inline">{active.blurb}</span>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <div className="hidden items-center gap-2 rounded-md border border-border bg-card px-2.5 py-1.5 md:flex">
          <span className="eyebrow">Incident</span>
          <code className="text-[11.5px] text-foreground">{incidentId ?? 'selecting…'}</code>
          {trueRootCause && (
            <>
              <span className="h-3 w-px bg-border" aria-hidden="true" />
              <span className="text-[11.5px] text-muted-foreground">
                ground truth <strong className="font-medium text-truth">{trueRootCause}</strong>
              </span>
            </>
          )}
        </div>

        <Badge tone={summarizerAvailable ? 'truth' : 'warn'} className="hidden sm:inline-flex">
          {summarizerAvailable ? (
            <ShieldCheck className="h-3 w-3" />
          ) : (
            <ShieldAlert className="h-3 w-3" />
          )}
          summarizer {summarizerAvailable ? 'ready' : 'absent'}
        </Badge>

        <Badge tone={status === 'streaming' ? 'accent' : 'neutral'}>
          <StatusPip status={status} />
          {status}
        </Badge>

        <Avatar>
          <AvatarFallback>OC</AvatarFallback>
        </Avatar>
      </div>
    </header>
  );
}

/* -------------------------------------------------------------------- shell */

function ReplayBar() {
  const { status, speed, paused, sendControl, update, startInfo } = useIncident();
  return (
    <ReplayControls
      status={status}
      speed={speed}
      paused={paused}
      onSend={sendControl}
      elapsedSeconds={update?.elapsed_seconds}
      nAlerts={update?.n_alerts}
      nAlertsTotal={startInfo?.n_alerts_total}
    />
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = React.useState(false);

  return (
    <div className="app flex h-full min-h-screen w-full overflow-hidden bg-background text-foreground">
      <Sidebar collapsed={collapsed} />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onToggleSidebar={() => setCollapsed((v) => !v)} />
        <ReplayBar />
        <main className="flex-1 overflow-y-auto">{children}</main>
      </div>
    </div>
  );
}

export default AppShell;
