import React from 'react';
import { Dashboard } from '@/components/dashboard';

/**
 * The front door. PRIMARY content only.
 *
 * The page itself is now a one-liner: the composition lives in
 * `components/dashboard.tsx`, which is the `Dashboard` half of the Efferd
 * `AppShell` + `Dashboard` pairing. Keeping it there rather than here means the
 * registry component (`components/ui/efferd-dashboard-2.tsx`) and this route
 * render the same thing rather than two arrangements that can drift.
 */
export default function Overview() {
  return <Dashboard />;
}
