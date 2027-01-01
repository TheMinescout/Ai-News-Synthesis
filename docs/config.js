/*
 * Backend endpoints for AI News Synthesis.
 *
 * This file is the only place a backend URL is written down. Everything in the
 * frontend goes through window.ANSApi, which resolves which entry to use.
 *
 * Being A STATIC FILE in a PUBLIC repository, nothing secret belongs here.
 * These are public API hosts, not credentials.
 *
 * Resolution order (first match wins):
 *   1. ?api=https://host         explicit base URL, also remembered
 *   2. ?env=work-1               named environment, also remembered
 *   3. localStorage              whatever the visitor picked last
 *   4. remoteDefault             used when served from a static host (GitHub Pages)
 *   5. same origin               used when the backend serves this page (local dev)
 *
 * Add or change hosts here; no other file needs editing.
 */
window.APP_CONFIG = {
  // Where the deployed static site should point by default. Visitors on
  // github.io have no backend at their own origin, so an explicit host is required.
  remoteDefault: 'work-1',

  // Shown in the header so a visitor can compare the two backends.
  environments: {
    'work-1': {
      label: 'work-1 (port 12000)',
      apiBase: 'https://work-1-pxbyuyklvlbojqan.prod-runtime.all-hands.dev',
    },
    'work-2': {
      label: 'work-2 (port 12001)',
      apiBase: 'https://work-2-pxbyuyklvlbojqan.prod-runtime.all-hands.dev',
    },
    local: {
      label: 'Local (localhost:12000)',
      apiBase: 'http://localhost:12000',
    },
    local2: {
      label: 'Local (localhost:12001)',
      apiBase: 'http://localhost:12001',
    },
  },

  // Milliseconds. Article fetching across eight sources is slow; a health probe is not.
  timeouts: {
    health: 8000,
    search: 30000,
    analyze: 120000,
  },
};
