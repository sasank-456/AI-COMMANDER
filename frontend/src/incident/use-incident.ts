import { useIncident as useIncidentUntyped } from './IncidentContext.jsx';
import type { IncidentContextValue } from './types';

/**
 * Typed view of the incident stream, for the .tsx shell.
 *
 * `IncidentContext.jsx` stays untyped JavaScript — it is shared with the JSX
 * panels and their tests, and converting it would drag the whole suite along.
 * The context is created with `createContext(null)`, so TypeScript narrows the
 * hook's return to `never` after its own null-guard and every field access
 * fails. This is the one place that assertion is made, against the schema in
 * ./types.ts, rather than a cast at each call site.
 */
export function useIncident(): IncidentContextValue {
  return useIncidentUntyped() as IncidentContextValue;
}

export default useIncident;
