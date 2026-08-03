import React from 'react';

/**
 * Inline SVG icon set — no icon library, no emoji.
 *
 * Consistent with the rest of the frontend: this project ships hand-rolled SVG
 * rather than pulling a dependency for twelve glyphs. Every path is drawn on a
 * 24-grid with a 1.7 stroke so weights match across the set, and everything
 * inherits `currentColor` so a nav item's active state colours its icon for
 * free.
 */
const PATHS = {
  target: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <circle cx="12" cy="12" r="3.5" />
    </>
  ),
  layers: (
    <>
      <path d="M12 3.5 3.5 8l8.5 4.5L20.5 8 12 3.5Z" />
      <path d="M3.5 12.5 12 17l8.5-4.5" />
      <path d="M3.5 16.5 12 21l8.5-4.5" />
    </>
  ),
  graph: (
    <>
      <circle cx="12" cy="5" r="2.3" />
      <circle cx="5.5" cy="18" r="2.3" />
      <circle cx="18.5" cy="18" r="2.3" />
      <path d="M10.7 7 6.8 15.9M13.3 7l3.9 8.9M7.8 18h8.4" />
    </>
  ),
  stream: (
    <>
      <path d="M4 7h11M4 12h16M4 17h8" />
      <circle cx="18.5" cy="7" r="1.6" />
    </>
  ),
  compare: (
    <>
      <path d="M12 4v16" />
      <path d="M7.5 8.5 4 13h7l-3.5-4.5ZM16.5 8.5 13 13h7l-3.5-4.5Z" />
    </>
  ),
  escalate: (
    <>
      <path d="M12 3.5 3.5 19h17L12 3.5Z" />
      <path d="M12 10v4M12 16.6v.1" />
    </>
  ),
  shield: (
    <>
      <path d="M12 2 3 6.5v6c0 5 3.8 8.6 9 9.5 5.2-.9 9-4.5 9-9.5v-6L12 2Z" />
      <path d="M8.5 12.2l2.4 2.4 4.6-5" />
    </>
  ),
  arrow: <path d="M5 12h13M13 6.5l5.5 5.5L13 17.5" />,
  external: (
    <>
      <path d="M14 4h6v6" />
      <path d="M20 4 11 13" />
      <path d="M18 14.5V19a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 19V7.5A1.5 1.5 0 0 1 5 6h4.5" />
    </>
  ),
  alert: (
    <>
      <path d="M12 9v4.5M12 17h.01" />
      <path d="M10.3 3.9 1.8 18.4A2 2 0 0 0 3.5 21.4h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
    </>
  ),
};

export default function Icon({ name, size = 16, className = '', ...rest }) {
  const path = PATHS[name];
  if (!path) return null;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`icon ${className}`.trim()}
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {path}
    </svg>
  );
}
