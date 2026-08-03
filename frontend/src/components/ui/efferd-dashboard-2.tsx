import { AppShell } from '@/components/app-shell';
import { Dashboard } from '@/components/dashboard';

/**
 * Efferd Dashboard 2, adapted to the AI Incident Commander data.
 *
 * The registry component is a two-line composition — a shell wrapped around a
 * dense KPI grid — and that composition is preserved exactly. What changed is
 * what the two halves render: `AppShell` carries the investigation nav and the
 * live replay transport instead of a billing sidebar, and `Dashboard` renders
 * the incident's KPI row, score-composition and margin charts, ranked
 * candidates and alert stream in place of revenue, invoices and activity.
 *
 * Standalone (outside the app router) this renders the shell and the dashboard
 * against whatever the surrounding `IncidentProvider` supplies. Inside the app,
 * `AppShell` is mounted once by `App` and this file is the Overview route's
 * content — see pages/Overview.jsx.
 */
export function EfferdDashboard2() {
  return (
    <AppShell>
      <Dashboard />
    </AppShell>
  );
}

export default EfferdDashboard2;
