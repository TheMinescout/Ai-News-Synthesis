/*
 * Search-first interface.
 *
 * This module discovers articles and hands selected URLs to the analysis
 * pipeline in app.js. It deliberately performs no analysis of its own: search
 * and the URL box converge on runAnalysisForUrls(), so neither can drift into
 * a different notion of what a synthesis is.
 */
(function () {
  'use strict';

  const Api = window.ANSApi;
  const MAX_SELECT = 8;
  const $ = (sel) => document.querySelector(sel);

  const state = {
    query: '',
    scope: 'web',
    days: 0,
    page: 1,
    selected: new Map(), // url -> row payload
    last: null,
    busy: false,
    sources: null,
    backendUp: true,
    searchAvailable: true,
  };

  const ui = {};

  function cache() {
    ui.form = $('#search-form');
    ui.input = $('#q');
    ui.button = $('#search-btn');
    ui.days = $('#days');
    ui.status = $('#search-status');
    ui.scopeNote = $('#scope-note');
    ui.scopePanel = $('#scope-panel');
    ui.scopeList = $('#scope-list');
    ui.scopeToggle = $('#scope-toggle');
    ui.section = $('#search-results');
    ui.meta = $('#results-meta');
    ui.list = $('#result-list');
    ui.moreWrap = $('#more-wrap');
    ui.more = $('#more');
    ui.bar = $('#selection-bar');
    ui.count = $('#selection-count');
    ui.investigate = $('#investigate');
    ui.analysis = $('#results');
    ui.empty = $('#empty-state');
    ui.nav = $('#analysis-nav');
    ui.back = $('#back-to-results');
  }

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function setStatus(text, kind) {
    ui.status.textContent = text || '';
    ui.status.className = 'status' + (kind ? ' ' + kind : '');
  }

  /* The button is only live when both the backend and its search provider work. */
  function syncSearchButton() {
    const usable = state.backendUp && state.searchAvailable;
    ui.button.disabled = !usable || state.busy;
    ui.button.title = usable ? 'Search' : (state.backendUp
      ? 'Search is unavailable on this backend'
      : 'The backend is unreachable');
  }

  function currentScope() {
    const checked = document.querySelector('input[name="scope"]:checked');
    return checked ? checked.value : 'web';
  }

  /* ---------- scope disclosure ---------- */

  async function loadSources() {
    try {
      state.sources = await Api.searchSources();
      renderScopeNote();
      renderScopePanel();
    } catch (err) {
      state.sources = null;
      renderScopeNote();
    }
  }

  function activeProviderName() {
    const info = state.sources && state.sources.search;
    return info && info.active ? info.active.label || info.active.name : 'unknown provider';
  }

  function renderScopeNote() {
    const scope = currentScope();
    if (!state.sources) {
      ui.scopeNote.textContent = '';
      return;
    }
    const info = state.sources.search || {};
    state.searchAvailable = !!info.available;
    syncSearchButton();
    if (!info.available) {
      ui.scopeNote.textContent = info.reason || 'Search is unavailable on this backend.';
      return;
    }
    if (scope === 'curated') {
      const count = (state.sources.curated || {}).count || 0;
      ui.scopeNote.textContent =
        `Searching ${count} recognised publishers via ${activeProviderName()}. ` +
        'Inclusion is not an endorsement of accuracy.';
    } else {
      ui.scopeNote.textContent =
        `Searching the wider web via ${activeProviderName()}, including publishers outside the curated collection.`;
    }
  }

  function renderScopePanel() {
    if (!state.sources) {
      ui.scopeList.innerHTML = '<p class="muted">Could not load the source collection.</p>';
      return;
    }
    const curated = state.sources.curated || {};
    const groups = curated.by_category || {};
    const blocks = Object.keys(groups).sort().map((cat) => `
      <div class="scope-group">
        <h4>${esc(cat)}</h4>
        <ul>${groups[cat].map((s) => `<li><a href="https://${esc(s.domain)}" target="_blank" rel="noopener">${esc(s.label)}</a></li>`).join('')}</ul>
      </div>`).join('');
    const exclusions = (curated.excluded_domains || []).length
      ? `<p class="muted">Excluded by configuration: ${esc(curated.excluded_domains.join(', '))}</p>`
      : '';
    ui.scopeList.innerHTML = `
      <p class="scope-intro"><strong>${esc(curated.name || 'Curated collection')}</strong> — ${esc(curated.note || '')}</p>
      <div class="scope-groups">${blocks || '<p class="muted">The collection is empty.</p>'}</div>
      ${exclusions}
      <p class="muted">Wider web excludes no publisher for being off this list.</p>`;
  }

  /* ---------- search ---------- */

  async function runSearch(reset) {
    const query = ui.input.value.trim();
    if (!query) {
      setStatus('Enter a topic, question, event, person or organisation.', 'error');
      return;
    }
    if (state.busy) return;

    if (reset) {
      state.page = 1;
      state.selected.clear();
      updateSelectionBar();
    }
    state.query = query;
    state.scope = currentScope();
    state.days = Number(ui.days.value) || 0;

    state.busy = true;
    ui.button.disabled = true;
    ui.button.textContent = 'Searching…';
    setStatus(`Searching ${state.scope === 'curated' ? 'curated publishers' : 'the wider web'}…`);

    try {
      const payload = await Api.search({
        q: state.query,
        scope: state.scope,
        days: state.days || '',
        page: state.page,
        page_size: 20,
      });
      state.last = payload;

      if (!payload.ok) {
        handleSearchFailure(payload);
        return;
      }
      renderResults(payload, !reset);
      setStatus(payload.counts.matched ? '' : 'No stories matched.');
    } catch (err) {
      handleSearchError(err);
    } finally {
      state.busy = false;
      ui.button.textContent = 'Research';
      syncSearchButton();
    }
  }

  function handleSearchFailure(payload) {
    ui.section.hidden = false;
    ui.list.innerHTML = '';
    ui.moreWrap.hidden = true;
    ui.meta.innerHTML = `
      <div class="search-failure">
        <p><strong>Search is not available.</strong> ${esc(payload.error || '')}</p>
        <p class="muted">URL analysis still works — paste article links in the panel below.</p>
      </div>`;
    setStatus('Search unavailable.', 'error');
    if (payload.error_kind === 'not_configured') {
      state.searchAvailable = false;
      syncSearchButton();
    }
  }

  function handleSearchError(err) {
    ui.section.hidden = false;
    ui.list.innerHTML = '';
    ui.moreWrap.hidden = true;
    const isBackend = err.kind === 'network' || err.kind === 'timeout' || err.kind === 'mixed-content';
    ui.meta.innerHTML = `
      <div class="search-failure">
        <p><strong>${isBackend ? 'Could not reach the backend.' : 'The search request failed.'}</strong>
        ${esc(err.message || '')}</p>
        ${isBackend ? '<p class="muted">Check the backend selector in the header, or paste article URLs below.</p>' : ''}
      </div>`;
    setStatus('Search failed.', 'error');
  }

  function relevanceBar(score) {
    const width = Math.max(0, Math.min(100, Math.round((score || 0) * 100)));
    return `<span class="rel" title="Relevance to the query">
      <span class="rel-track"><span class="rel-fill" style="width:${width}%"></span></span>
      <span class="rel-label">${width}%</span></span>`;
  }

  function badges(row) {
    const out = [];
    if (row.syndication.wire) {
      out.push(`<span class="tag tag-wire" title="Wire copy republished by other outlets">${esc(row.syndication.wire)} copy</span>`);
    }
    const others = row.syndication.also_reported_by || [];
    if (others.length) {
      out.push(`<span class="tag tag-synd" title="Same story on other hosts">also carried by ${others.length}</span>`);
    }
    if (row.is_aggregator) {
      out.push('<span class="tag tag-agg" title="Aggregator: republishes other outlets">aggregator</span>');
    }
    if (row.curated && row.curated_category) {
      out.push(`<span class="tag">${esc(row.curated_category)}</span>`);
    }
    if (row.date_unknown) {
      out.push('<span class="tag tag-date" title="No publication date in the feed">date unknown</span>');
    }
    return out.join('');
  }

  function card(row, index) {
    const checked = state.selected.has(row.url) ? ' checked' : '';
    const disabled = !state.selected.has(row.url) && state.selected.size >= MAX_SELECT ? ' disabled' : '';
    const others = row.syndication.also_reported_by || [];
    const hosts = row.syndication.independent_sources === 0
      ? 'aggregator copy only'
      : `${row.syndication.independent_sources} independent ${row.syndication.independent_sources === 1 ? 'host' : 'hosts'}`;
    const tags = badges(row);
    const also = others.length
      ? `<details class="also"><summary>Also carried by ${others.length}
           ${others.length === 1 ? 'host' : 'hosts'}</summary>
           <ul>${others.map((o) => `<li><a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.publisher)}</a>
             ${o.is_aggregator ? '<span class="tag tag-agg">aggregator</span>' : ''}</li>`).join('')}</ul>
           <p class="muted">Same report, not independent confirmation.</p>
         </details>`
      : '';
    return `
      <li class="result${checked ? ' is-selected' : ''}" data-url="${esc(row.url)}">
        <label class="result-pick" for="pick-${index}">
          <input type="checkbox" id="pick-${index}" data-url="${esc(row.url)}"${checked}${disabled}
                 aria-label="Select ${esc(row.title || 'Untitled')}">
          <span class="result-meta">
            <span class="publisher">${esc(row.publisher || row.domain)}</span>
            <span class="meta-rest">${row.published_display ? `<time>${esc(row.published_display)}</time><span class="dot" aria-hidden="true">·</span>` : ''}<span class="domain">${esc(row.domain)}</span></span>
          </span>
          <span class="pick-hint" aria-hidden="true">${checked ? 'Selected' : 'Select'}</span>
        </label>
        <h4 class="result-title"><a href="${esc(row.url)}" target="_blank" rel="noopener">${esc(row.title || 'Untitled')}</a></h4>
        ${row.description ? `<p class="result-desc">${esc(row.description)}</p>` : ''}
        ${tags ? `<div class="result-tags">${tags}</div>` : ''}
        <div class="result-foot">
          ${relevanceBar(row.relevance)}
          <span class="src-count" title="Distinct non-aggregator hosts carrying this story">
            ${hosts}
          </span>
          <a class="result-open" href="${esc(row.url)}" target="_blank" rel="noopener">Open<span aria-hidden="true"> ↗</span><span class="visually-hidden"> article in a new tab</span></a>
        </div>
        ${also}
      </li>`;
  }

  function renderResults(payload, append) {
    if (!append) {
      ui.list.innerHTML = '';
      ui.analysis.hidden = true;
      ui.empty.hidden = true;
    }
    ui.section.hidden = false;
    document.body.dataset.view = 'results';

    const rows = payload.results || [];
    const html = rows.map((row, i) => card(row, ui.list.children.length + i)).join('');
    if (append) ui.list.insertAdjacentHTML('beforeend', html);
    else ui.list.innerHTML = html;

    const c = payload.counts || {};
    const notes = (payload.notes || []).map((n) => `<li>${esc(n)}</li>`).join('');
    ui.meta.innerHTML = `
      <div class="results-summary">
        <p><strong>${c.matched || 0}</strong> ${c.matched === 1 ? 'story' : 'stories'} for
          “${esc(payload.query)}” in <strong>${esc(payload.scope_label)}</strong></p>
        <p class="muted">
          ${c.raw_results || 0} raw results · ${(c.duplicate_urls_collapsed || 0) + (c.syndicated_copies_collapsed || 0)} copies collapsed
          ${c.out_of_scope ? ` · ${c.out_of_scope} outside scope` : ''}
          ${c.out_of_date_window ? ` · ${c.out_of_date_window} outside date window` : ''}
        </p>
      </div>
      ${notes ? `<ul class="result-notes">${notes}</ul>` : ''}`;

    ui.moreWrap.hidden = !payload.has_more;
    bindCards();
    updateSelectionBar();

    // On a phone the hero chrome sits between the query and the answers.
    if (!append && window.matchMedia("(max-width: 767px)").matches) {
      ui.section.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function bindCards() {
    ui.list.querySelectorAll('input[type="checkbox"]').forEach((box) => {
      box.onchange = () => {
        const url = box.dataset.url;
        const item = box.closest('.result');
        const hint = item && item.querySelector('.pick-hint');
        if (box.checked) {
          if (state.selected.size >= MAX_SELECT) {
            box.checked = false;
            setStatus(`Up to ${MAX_SELECT} articles can be compared at once.`, 'error');
            return;
          }
          const row = (state.last.results || []).find((r) => r.url === url);
          if (row) state.selected.set(url, row);
        } else {
          state.selected.delete(url);
        }
        if (item) item.classList.toggle('is-selected', box.checked);
        if (hint) hint.textContent = box.checked ? 'Selected' : 'Select';
        updateSelectionBar();
      };
    });
  }

  function updateSelectionBar() {
    const n = state.selected.size;
    ui.bar.hidden = n === 0;
    ui.count.textContent = `${n} / ${MAX_SELECT} selected`;
    ui.investigate.disabled = n === 0;
    ui.investigate.textContent = n ? `Investigate ${n} selected` : 'Investigate selected';
  }

  async function investigate() {
    const rows = Array.from(state.selected.values());
    if (!rows.length) return;
    if (rows.length === 1) {
      setStatus('One article cannot corroborate anything; the synthesis will say so.', 'warn');
    } else {
      setStatus('');
    }
    document.body.dataset.view = 'analysis';
    ui.section.hidden = true;
    ui.nav.hidden = false;
    ui.analysis.hidden = false;
    ui.analysis.scrollIntoView({ behavior: 'smooth', block: 'start' });
    await window.runAnalysisForUrls(rows.map((r) => r.url), {
      query: state.query,
      scope: state.scope,
    });
  }

  /* ---------- wiring ---------- */

  function wire() {
    cache();
    document.body.dataset.view = 'home';
    ui.form.addEventListener('submit', (evt) => {
      evt.preventDefault();
      runSearch(true);
    });
    ui.more.addEventListener('click', () => {
      state.page += 1;
      runSearch(false);
    });
    ui.investigate.addEventListener('click', investigate);
    ui.back.addEventListener('click', () => {
      document.body.dataset.view = 'results';
      ui.analysis.hidden = true;
      ui.nav.hidden = true;
      ui.section.hidden = false;
      ui.section.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    ui.scopeToggle.addEventListener('click', () => {
      const open = ui.scopePanel.hidden;
      ui.scopePanel.hidden = !open;
      ui.scopeToggle.setAttribute('aria-expanded', String(open));
    });
    document.querySelectorAll('input[name="scope"]').forEach((radio) => {
      radio.addEventListener('change', renderScopeNote);
    });
    ui.days.addEventListener('change', () => {
      if (state.query) runSearch(true);
    });

    // The backend banner in app.js knows first whether anything is reachable.
    document.addEventListener('backend-state', (evt) => {
      state.backendUp = !!evt.detail.up;
      syncSearchButton();
      if (state.backendUp) loadSources();
    });

    loadSources();
  }

  wire();
})();
