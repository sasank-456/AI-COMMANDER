import React from 'react';
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { IncidentProvider, useIncident } from './incident/IncidentContext.jsx';
import { AppShell } from '@/components/app-shell';
import Overview from './pages/Overview.jsx';
import CausalAnalysis from './pages/CausalAnalysis.jsx';
import ServiceGraphPage from './pages/ServiceGraphPage.jsx';
import AlertStream from './pages/AlertStream.jsx';
import Baselines from './pages/Baselines.jsx';
import Escalation from './pages/Escalation.jsx';

/**
 * Shell + routes.
 *
 * HashRouter rather than BrowserRouter, deliberately. The built dashboard is
 * served as static files with no rewrite rule in front of it, so a deep link
 * like /causal would 404 on refresh under BrowserRouter. Hash routing costs a
 * `#` in the URL and works from the dev server, from `vite preview`, and from
 * the dist folder opened directly — which is how a demo actually gets shown.
 *
 * `AppShell` (the Efferd shell) owns the sidebar, the top bar and the replay
 * transport. The replay controls live in the shell, not on a page: they drive
 * the single shared socket, so a viewer can pause the incident while reading the
 * graph and resume it from the alert stream without losing the connection.
 */
function Shell() {
  const { metaError, error } = useIncident();

  if (metaError) {
    return (
      <main className="boot boot--error flex min-h-screen items-center justify-center bg-background p-6">
        <div className="boot__card w-full max-w-md rounded-lg border border-border bg-card p-6">
          <h1 className="text-[16px] font-semibold tracking-tight">AI Incident Commander</h1>
          <p className="mt-3 text-[12.5px] leading-relaxed text-injected">
            Could not reach the backend: {metaError}
          </p>
          <p className="mt-3 text-[12.5px] leading-relaxed text-muted-foreground">
            Start it with{' '}
            <code className="rounded border border-border bg-muted px-1.5 py-0.5 text-[11.5px] text-foreground">
              python src/websocket_server.py
            </code>
            , then reload this page.
          </p>
        </div>
      </main>
    );
  }

  return (
    <AppShell>
      {error && (
        <p className="notice notice--error border-b border-injected-line bg-injected-bg px-5 py-2.5 text-[12px] text-injected">
          {error}
        </p>
      )}
      <Routes>
        <Route path="/" element={<Overview />} />
        <Route path="/causal" element={<CausalAnalysis />} />
        <Route path="/graph" element={<ServiceGraphPage />} />
        <Route path="/alerts" element={<AlertStream />} />
        <Route path="/baselines" element={<Baselines />} />
        <Route path="/escalation" element={<Escalation />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  );
}

export default function App() {
  return (
    <HashRouter>
      <IncidentProvider>
        <Shell />
      </IncidentProvider>
    </HashRouter>
  );
}
