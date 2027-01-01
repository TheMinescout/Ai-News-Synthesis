/*
 * The only module that talks to the backend.
 *
 * Responsibilities, so no caller has to think about them:
 *   - pick a base URL from config.js, query string or localStorage
 *   - refuse obvious mixed-content requests before they are made
 *   - apply timeouts and turn every failure into a message a person can act on
 *   - distinguish "backend down" from "backend said no" from "CORS blocked it"
 */
(function () {
  'use strict';

  const CFG = window.APP_CONFIG || {};
  const ENVS = CFG.environments || {};
  const TIMEOUTS = CFG.timeouts || {};
  const STORE_KEY = 'ans.env';
  const STORE_API = 'ans.api';

  const STATIC_HOST = /(^|\.)github\.io$|\.pages\.dev$|\.netlify\.app$|\.vercel\.app$/;

  function trimBase(base) {
    return (base || '').replace(/\/+$/, '');
  }

  function envNames() {
    return Object.keys(ENVS);
  }

  function isStaticHost() {
    return STATIC_HOST.test(location.hostname);
  }

  function isHttps() {
    return location.protocol === 'https:';
  }

  /** Would the browser block this request before it left the page? */
  function mixedContent(base) {
    return isHttps() && /^http:\/\//i.test(base || '');
  }

  function stored(key) {
    try {
      return localStorage.getItem(key);
    } catch (err) {
      return null;
    }
  }

  function store(key, value) {
    try {
      if (value) localStorage.setItem(key, value);
      else localStorage.removeItem(key);
    } catch (err) {
      /* Private browsing can refuse writes; the page still works. */
    }
  }

  /**
   * Work out which backend this page should talk to.
   * Returns { base, env, label, source }.
   */
  function resolve() {
    const params = new URLSearchParams(location.search);

    const explicit = params.get('api');
    if (explicit) {
      const base = trimBase(explicit);
      store(STORE_API, base);
      return { base: base, env: 'custom', label: 'custom', source: 'query' };
    }

    const named = params.get('env') || stored(STORE_KEY);
    if (named && ENVS[named]) {
      const base = trimBase(ENVS[named].apiBase) || location.origin;
      if (params.get('env')) store(STORE_KEY, named);
      return { base: base, env: named, label: ENVS[named].label, source: params.get('env') ? 'query' : 'stored' };
    }

    // A remembered custom base applies everywhere, including on GitHub Pages.
    const custom = stored(STORE_API);
    if (custom) return { base: custom, env: 'custom', label: 'custom', source: 'stored' };

    // A visitor on GitHub Pages has no API at their own origin, so fall back to
    // the configured host rather than firing requests into a 404.
    if (isStaticHost()) {
      const remote = CFG.remoteDefault;
      if (remote && ENVS[remote]) {
        return { base: trimBase(ENVS[remote].apiBase), env: remote, label: ENVS[remote].label, source: 'remote-default' };
      }
    }

    return { base: location.origin, env: 'same-origin', label: 'same origin', source: 'same-origin' };
  }

  /** Persist a visitor's choice and drop any earlier custom override. */
  function setEnv(name) {
    if (name === 'same-origin') {
      clearStored();
      return;
    }
    if (name === 'custom') return;
    store(STORE_KEY, name);
    store(STORE_API, null);
  }

  function clearStored() {
    store(STORE_KEY, null);
    store(STORE_API, null);
  }

  class ApiError extends Error {
    constructor(kind, message, detail) {
      super(message);
      this.kind = kind;
      this.detail = detail || null;
    }
  }

  function timeoutFor(kind) {
    if (kind === 'health') return TIMEOUTS.health || 8000;
    if (kind === 'search') return TIMEOUTS.search || 30000;
    return TIMEOUTS.analyze || 120000;
  }

  /**
   * Describe a failed request honestly. The single most common real cause of a
   * "network error" against a remote host is CORS or a dead instance, so say so
   * instead of showing the word "failed".
   */
  function describe(base, err) {
    if (err instanceof ApiError) return err;
    if (mixedContent(base)) {
      return new ApiError('mixed-content',
          'This page is HTTPS but the backend is HTTP, so the browser blocks it. Use an HTTPS backend URL.');
    }
    if (err && err.name === 'AbortError') {
      return new ApiError('timeout',
          'The backend did not respond in time. Article extraction can be slow; try again or use fewer URLs.');
    }
    // A CORS rejection and an unreachable host are indistinguishable to fetch().
    return new ApiError('network',
        'Could not reach the backend at ' + base + '. It may be down, or it may not allow requests from this page (CORS).',
        err && err.message);
  }

  /** One request helper: timeout, JSON parsing and error normalisation. */
  async function request(path, options, kind) {
    const resolved = resolve();
    const base = resolved.base;
    const url = base + path;

    if (mixedContent(base)) throw describe(base, null);

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutFor(kind));

    let res;
    try {
      res = await fetch(url, Object.assign({}, options, { signal: controller.signal }));
    } catch (err) {
      throw describe(base, err);
    } finally {
      clearTimeout(timer);
    }

    const text = await res.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (err) {
        // A reverse proxy or a wrong host usually answers with HTML.
        throw new ApiError('parse',
            'The backend at ' + base + ' returned something that is not JSON. Check that the URL points at the API, not a web page.',
            text.slice(0, 140));
      }
    }

    if (!res.ok) {
      const message = (data && (data.detail || data.error)) || ('The backend returned HTTP ' + res.status + '.');
      throw new ApiError('http', typeof message === 'string' ? message : 'The backend rejected the request.', data);
    }
    return data || {};
  }

  window.ANSApi = {
    resolve: resolve,
    setEnv: setEnv,
    clearStored: clearStored,
    envNames: envNames,
    environments: ENVS,
    isStaticHost: isStaticHost,
    originsDiffer: function () {
      return trimBase(resolve().base) !== trimBase(location.origin);
    },
    health: function () { return request('/api/health', {}, 'health'); },
    runtime: function () { return request('/api/runtime', {}, 'health'); },
    analyze: function (urls, meta) {
      return request('/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign({ urls: urls }, meta || {})),
      }, 'analyze');
    },
    methodologyUrl: function () { return resolve().base + '/api/methodology'; },

    search: function (params) {
      const qs = new URLSearchParams();
      Object.keys(params || {}).forEach(function (key) {
        const value = params[key];
        if (value !== undefined && value !== null && value !== '') qs.set(key, value);
      });
      return request('/api/search?' + qs.toString(), {}, 'search');
    },
    searchSources: function () { return request('/api/search/sources', {}, 'health'); },
  };
})();
