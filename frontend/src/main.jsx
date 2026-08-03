import React from 'react';
import { createRoot } from 'react-dom/client';
// Self-hosted webfonts. Imported as npm packages rather than linked from Google
// Fonts on purpose: nothing in this project may fetch from off the machine, and
// a CDN font request would be exactly that.
//
// `latin-` subsets, not the bare weight files. The bare imports pull every
// subset Inter ships — Cyrillic, Greek, Vietnamese, latin-ext — which measured
// 40 font files and took the CSS bundle from 24 kB to 82 kB to render a
// dashboard whose entire vocabulary is ASCII service names and numbers.
import '@fontsource/inter/latin-400.css';
import '@fontsource/inter/latin-500.css';
import '@fontsource/inter/latin-600.css';
import '@fontsource/inter/latin-700.css';
import '@fontsource/jetbrains-mono/latin-400.css';
import '@fontsource/jetbrains-mono/latin-500.css';
import '@fontsource/jetbrains-mono/latin-700.css';
import App from './App.jsx';
// Tailwind v4 + the Efferd theme tokens. This single file replaces the previous
// hand-written styles.css: the design tokens live in its `@theme` block and the
// panels carry their own utilities.
import './index.css';

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
