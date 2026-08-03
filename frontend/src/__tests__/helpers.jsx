import React from 'react';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

/**
 * Render a component that contains router-aware children (Link, NavLink).
 *
 * Several panels now deep-link into other pages, so rendering them bare throws
 * on a missing router context. Wrapping in MemoryRouter keeps the component
 * tests genuinely isolated — no App, no provider, no socket — while still
 * letting the links exist.
 */
export function renderWithRouter(ui, { route = '/' } = {}) {
  return render(<MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>);
}

/**
 * Point HashRouter at a route before mounting <App />.
 *
 * App owns its own HashRouter (so the real thing is under test rather than a
 * substitute), which means the only way in is the URL hash.
 */
export function setRoute(path) {
  window.location.hash = path.startsWith('#') ? path : `#${path}`;
}

export default renderWithRouter;
