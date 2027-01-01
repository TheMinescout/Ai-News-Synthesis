'use strict';

const $ = (sel) => document.querySelector(sel);

const el = {
  urls: $('#urls'),
  analyze: $('#analyze'),
  clear: $('#clear'),
  status: $('#status'),
  results: $('#results'),
  empty: $('#empty-state'),
  instance: $('#instance-badge'),
  runtime: $('#runtime-line'),
  envSelect: $('#env-select'),
  banner: $('#backend-banner'),
  methodology: $('#methodology-link'),
};

const STATUS_LABEL = {
  contested: 'Contested',
  established: 'Established',
  corroborated: 'Corroborated',
  single_source: 'Single source',
  opinion: 'Interpretation',
};

const STATUS_NOTE = {
  contested: 'These outlets describe the same event but disagree on a detail. Both versions are shown; this tool does not decide between them.',
  established: 'Reported consistently by three or more outlets, with no detected conflict.',
  corroborated: 'Reported by two outlets. That is the minimum for corroboration, not proof.',
  single_source: 'Reported by one outlet only. Nothing here confirms it.',
  opinion: 'Interpretation rather than a reported fact.',
};

function esc(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function pct(score) {
  return Math.max(0, Math.min(100, Math.round((score || 0) * 100)));
}

/* ---------- backend selection ---------- */
const Api = window.ANSApi;

function fillEnvSelect() {
  const active = Api.resolve();
  const names = Api.envNames();
  const options = names.map((name) => {
    const meta = Api.environments[name];
    return `<option value="${esc(name)}"${name === active.env ? ' selected' : ''}>` +
      `${esc(meta.label || name)}</option>`;
  });
  // Same-origin only makes sense while the backend is serving this page.
  if (active.source === 'same-origin' || active.env === 'same-origin') {
    options.unshift(`<option value="same-origin" selected>Same origin (local dev)</option>`);
  }
  if (active.env === 'custom') {
    options.unshift(`<option value="custom" selected>Custom: ${esc(active.base)}</option>`);
  }
  el.envSelect.innerHTML = options.join('');
}

function showBanner(html) {
  el.banner.innerHTML = html;
  el.banner.hidden = false;
}

function hideBanner() {
  el.banner.hidden = true;
  el.banner.innerHTML = '';
}

function setBackendDown(message, detail) {
  el.instance.textContent = 'backend unavailable';
  el.instance.className = 'badge badge-bad';
  el.analyze.disabled = true;
  el.methodology.hidden = true;
  const resolved = Api.resolve();
  showBanner(`
    <p><strong>No backend is answering.</strong> ${esc(message)}</p>
    <p class="banner-detail">Target: <span class="mono">${esc(resolved.base)}</span></p>
    ${detail ? `<p class="banner-detail mono">${esc(detail)}</p>` : ''}
    <p class="banner-actions">
      <button id="retry" class="secondary" type="button">Retry</button>
      <span class="banner-hint">If this page is served from GitHub Pages, pick a backend in the
      header, or open <span class="mono">?env=work-2</span> to try the other instance.</span>
    </p>`);
  const retry = $('#retry');
  if (retry) retry.addEventListener('click', boot);
  document.dispatchEvent(new CustomEvent('backend-state', { detail: { up: false, message: message } }));
}

function setBackendUp() {
  el.instance.className = 'badge';
  el.analyze.disabled = false;
  hideBanner();
  el.methodology.hidden = false;
  el.methodology.href = Api.methodologyUrl();
  el.methodology.target = '_blank';
  el.methodology.rel = 'noopener';
  document.dispatchEvent(new CustomEvent('backend-state', { detail: { up: true } }));
}

/* ---------- boot ---------- */
async function boot() {
  fillEnvSelect();
  el.instance.textContent = 'connecting…';
  el.instance.className = 'badge';

  const resolved = Api.resolve();
  if (window.location.protocol === 'https:' && /^http:\/\//i.test(resolved.base)) {
    setBackendDown(
      'This page is HTTPS and the configured backend is HTTP, so the browser will block every request. Use an HTTPS backend URL.',
      resolved.base);
    return;
  }

  try {
    const [health, rt] = await Promise.all([Api.health(), Api.runtime()]);
    setBackendUp();
    el.instance.textContent = `${rt.instance_id} :${rt.port}`;
    // Phones get the two facts that matter; the full diagnostic line returns on
    // wider screens (see .rt-full in the stylesheet).
    el.runtime.innerHTML =
      `<span class="rt-short">${esc(rt.instance_id)} :${esc(rt.port)} · ` +
      `provider ${esc(rt.provider.name)} · ${esc(resolved.base)}</span>` +
      `<span class="rt-full">instance=${esc(rt.instance_id)} pid=${esc(rt.pid)} ` +
      `port=${esc(rt.port)} py=${esc(rt.python)} provider=${esc(rt.provider.name)} ` +
      `db=${esc(rt.db.journal_mode)} host=${esc(resolved.base)}</span>`;
    if (health && health.ok === false) {
      setBackendDown('The backend answered but reports itself unhealthy.', null);
    }
  } catch (err) {
    setBackendDown(err.message, err.detail ? String(err.detail).slice(0, 160) : null);
  }
}

/* ---------- submit ---------- */
async function runAnalysis() {
  const urls = el.urls.value.split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
  if (!urls.length) {
    setStatus('Add at least one article URL.', true);
    return;
  }
  return runAnalysisForUrls(urls, null);
}

/* Shared by both workflows. Search feeds this; so does the URL box. One pipeline,
   one renderer, so the two entry points cannot drift apart. */
async function runAnalysisForUrls(urls, provenance) {
  if (urls.length === 1) {
    setStatus('One URL can still be read, but nothing can be corroborated.', false);
  } else {
    setStatus(`Reading ${urls.length} articles…`, false);
  }
  el.analyze.disabled = true;
  el.analyze.textContent = 'Comparing…';
  document.body.dataset.view = 'analysis';
  showLoading();

  try {
    const result = await Api.analyze(urls, provenance);

    if (!result.ok) {
      renderError(result.error || 'Nothing could be analysed.');
      renderFailures(result.rejected);
      setStatus('Nothing could be read.', true);
      return;
    }
    render(result);
    const n = result.counts.sources;
    setStatus(`Compared ${n} source${n === 1 ? '' : 's'}.`, false);
  } catch (err) {
    if (err.kind === 'network' || err.kind === 'timeout' || err.kind === 'mixed-content') {
      // The backend itself is the problem, not the analysis.
      setBackendDown(err.message, err.detail ? String(err.detail).slice(0, 160) : null);
      el.results.hidden = true;
      el.empty.hidden = false;
      setStatus('Backend unreachable.', true);
    } else {
      renderError(err.message || 'The analysis request failed.');
      setStatus('Request failed.', true);
    }
  } finally {
    el.analyze.disabled = false;
    el.analyze.textContent = 'Compare sources';
  }
}

function setStatus(text, isError) {
  el.status.textContent = text;
  el.status.className = 'status' + (isError ? ' error' : '');
}

function showLoading() {
  el.empty.hidden = true;
  el.results.hidden = false;
  el.results.innerHTML = `
    <div class="certainty">
      <div class="skeleton" style="width:40%"></div>
      <div class="skeleton" style="width:80%"></div>
      <div class="skeleton" style="width:62%"></div>
    </div>
    <div class="section"><div class="skeleton" style="width:100%"></div></div>`;
}

function renderError(message) {
  el.empty.hidden = true;
  el.results.hidden = false;
  el.results.innerHTML = `<div class="section"><div class="finding">
    <p class="claim">${esc(message)}</p>
  </div></div>`;
}

/* ---------- render ---------- */
function render(data) {
  el.empty.hidden = true;
  el.results.hidden = false;

  const parts = [];
  parts.push(renderCertainty(data));
  for (const section of (data.narrative && data.narrative.sections) || []) {
    parts.push(renderSection(section));
  }
  parts.push(renderCoverage(data.coverage));
  parts.push(renderSources(data.sources, data.runtime));
  parts.push(renderFraming(data.framing));
  parts.push(renderLimits(data.narrative && data.narrative.limits));
  parts.push(renderFailures(data.rejected));
  el.results.innerHTML = parts.join('');
}

function renderCertainty(data) {
  const cert = (data.narrative && data.narrative.certainty) || {};
  const counts = data.counts || {};
  const byStatus = counts.by_status || {};
  const items = [
    ['sources', counts.sources || 0],
    ['claims compared', counts.claims || 0],
    ['conflicts found', counts.conflicts || 0],
    ['established', byStatus.established || 0],
    ['single source', byStatus.single_source || 0],
  ];
  return `
    <div class="certainty">
      <div class="certainty-top">
        <h2>${esc((data.narrative && data.narrative.title) || 'Analysis')}</h2>
        <div class="label-row">
          <span class="conf-tag">overall certainty</span>
          <span class="meter" aria-hidden="true"><i style="width:${pct(cert.score)}%"></i></span>
          <span class="conf-tag">${esc(cert.label || 'low')}</span>
        </div>
      </div>
      <p class="statement">${esc(cert.statement || '')}</p>
      <div class="counts">
        ${items.map(([label, value]) =>
          `<div class="count-item"><b>${esc(value)}</b>${esc(label)}</div>`).join('')}
      </div>
    </div>`;
}

function renderSection(section) {
  if (!section.items || !section.items.length) return '';
  const note = STATUS_NOTE[section.kind] || '';
  return `
    <section class="section">
      <h3>${esc(section.title)}</h3>
      <p class="section-note">${esc(note)}</p>
      ${section.items.map(renderFinding).join('')}
    </section>`;
}

function renderFinding(f) {
  const status = esc(f.status);
  const quotes = (f.quotes || []).map((q) => `
    <li>
      <span class="quote-src">${esc(q.source_name || q.source)}
        ${q.attributed ? '· attributed' : ''}${q.hedged ? ' · hedged' : ''}</span>
      ${esc(q.text)}
    </li>`).join('');

  const conflicts = (f.conflicts || []).map((c) => `
    <div class="conflict-box">
      <h4>${esc(c.kind)} disagreement</h4>
      <div class="conflict-vals">${esc(c.value_a || '')} &nbsp;vs&nbsp; ${esc(c.value_b || '')}</div>
      <p class="conflict-pair"><b>${esc(c.source_a_name || c.source_a)}</b>: ${esc(c.claim_a)}</p>
      <p class="conflict-pair"><b>${esc(c.source_b_name || c.source_b)}</b>: ${esc(c.claim_b)}</p>
      <p class="dim-note">${esc(c.detail)}</p>
    </div>`).join('');

  const caveats = (f.caveats || []).length
    ? `<ul class="caveats">${f.caveats.map((c) => `<li>${esc(c)}</li>`).join('')}</ul>` : '';

  const reasons = (f.alignment_reasons || []).length
    ? `<p class="reason">Why these belong together: ${esc(f.alignment_reasons.join('; '))}</p>` : '';

  return `
    <article class="finding s-${status}">
      <div class="finding-head">
        <span class="chip s-${status}">${esc(STATUS_LABEL[f.status] || f.status)}</span>
        <span class="conf-tag">confidence ${esc(f.confidence_label)} · ${pct(f.confidence)}%</span>
        <span class="meter" aria-hidden="true"><i style="width:${pct(f.confidence)}%"></i></span>
      </div>
      <p class="claim">${esc(f.claim)}</p>
      <p class="reason">${esc(f.status_reason || '')}</p>
      ${conflicts}
      ${reasons}
      <ul class="quotes">${quotes}</ul>
      ${caveats}
    </article>`;
}

function renderCoverage(coverage) {
  if (!coverage || !coverage.length) return '';
  const rows = coverage.map((row) => `
    <div class="coverage-row">
      <p class="coverage-claim">${esc(row.claim)}</p>
      <div class="coverage-cell">
        <span class="coverage-label">Covered by</span>
        <span class="coverage-value">${esc(row.covered_by.join(', '))}</span>
      </div>
      <div class="coverage-cell">
        <span class="coverage-label">Not mentioned by</span>
        <span class="coverage-value">${row.missing_from.length ? esc(row.missing_from.join(', ')) : '—'}</span>
      </div>
    </div>`).join('');
  return `
    <section class="section">
      <h3>Coverage across outlets</h3>
      <p class="section-note">Which outlets report each shared event. An omission is
      context, not necessarily intent.</p>
      <div class="coverage">
        <div class="coverage-head" aria-hidden="true">
          <span>Event reported</span><span>Covered by</span><span>Not mentioned by</span>
        </div>
        ${rows}
      </div>
    </section>`;
}

function renderSources(sources, runtime) {
  if (!sources || !sources.length) return '';
  const enrichment = (runtime && runtime.enrichment) || null;
  return `
    <section class="section">
      <h3>Sources: framing and sourcing</h3>
      <p class="section-note">Measured properties of each article. These describe rhetoric
      and sourcing, never accuracy, and never political direction.</p>
      ${sources.map((s) => renderSource(s, enrichment)).join('')}
    </section>`;
}

function renderSource(s, enrichment) {
  const dims = ((s.bias && s.bias.dimensions) || []).map((d) => {
    const evidence = (d.evidence || []).length ? `
      <details>
        <summary>evidence (${d.evidence.length})</summary>
        <ul class="evidence-list">
          ${d.evidence.map((e) => `<li><span class="kind">${esc(e.kind)}</span> ${esc(e.term)}</li>`).join('')}
        </ul>
      </details>` : '';
    return `
      <div class="dim">
        <div class="dim-head">
          <span class="dim-label">${esc(d.label)}</span>
          <span class="dim-value">${esc(d.value)}</span>
        </div>
        <div class="dim-bar"><i style="width:${pct(d.score)}%"></i></div>
        <p class="dim-note">${esc(d.note)} · confidence ${esc(d.confidence)}</p>
        ${evidence}
      </div>`;
  }).join('');

  const stance = enrichment && enrichment.stances && enrichment.stances[s.id];
  let stanceBlock;
  if (stance) {
    stanceBlock = `
      <div class="stance-note">
        <strong>Editorial lean (model-assessed):</strong> ${esc(stance.label)}
        · confidence ${esc(stance.confidence)}
        <p class="dim-note">${esc(stance.reasoning || '')}</p>
        ${(stance.evidence_phrases || []).length
          ? `<ul class="evidence-list">${stance.evidence_phrases.map((p) => `<li>${esc(p)}</li>`).join('')}</ul>`
          : ''}
      </div>`;
  } else {
    stanceBlock = `
      <div class="stance-note">
        <strong>Editorial lean:</strong> not assessed.
        <p class="dim-note">${esc((s.bias && s.bias.stance_basis) || '')}</p>
      </div>`;
  }

  return `
    <div class="source-card">
      <div class="source-head">
        <h4>${esc(s.name)}</h4>
        <a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">open article ↗</a>
      </div>
      <p class="source-title">${esc(s.title)}${s.word_count ? ` · ${esc(s.word_count)} words` : ''}</p>
      ${dims}
      ${stanceBlock}
    </div>`;
}

function renderFraming(framing) {
  if (!framing || !framing.length) return '';
  const items = framing.map((f) => {
    const obs = (f.observations || []).filter((o) => o.direction !== 'similar');
    const body = obs.length
      ? `<ul>${obs.map((o) => `<li>${esc(o.text)} (${esc(o.value)} vs ${esc(o.comparison_mean)} mean)</li>`).join('')}</ul>`
      : '<p class="dim-note">No meaningful framing difference from the comparison set.</p>';
    return `<div class="framing-item">
      <h4>${esc(f.source_name)}</h4>${body}
      <p class="basis">${esc(f.basis)}</p>
    </div>`;
  }).join('');
  return `
    <section class="section">
      <h3>Comparative framing</h3>
      <p class="section-note">How each outlet's measured style differs from the others in
      this specific comparison. Not a political classification.</p>
      ${items}
    </section>`;
}

function renderLimits(limits) {
  if (!limits || !limits.length) return '';
  return `
    <section class="section">
      <h3>What this analysis cannot tell you</h3>
      <div class="limits"><ul>${limits.map((l) => `<li>${esc(l)}</li>`).join('')}</ul></div>
    </section>`;
}

function renderFailures(rejected) {
  if (!rejected || !rejected.length) return '';
  const items = rejected.map((r) => `
    <div class="failure">
      <span class="f-kind">${esc(r.kind || 'rejected')}</span>
      ${esc(r.reason || 'Excluded from the comparison.')}
      <div class="f-url">${esc(r.url)}</div>
    </div>`).join('');
  return `
    <section class="section">
      <h3>Not included</h3>
      <p class="section-note">These URLs were excluded. Reporting them keeps the comparison
      honest about what it did not read.</p>
      ${items}
    </section>`;
}

/* ---------- wiring ---------- */
el.analyze.addEventListener('click', runAnalysis);
el.clear.addEventListener('click', () => {
  el.urls.value = '';
  el.results.hidden = true;
  el.empty.hidden = false;
  setStatus('', false);
});
el.urls.addEventListener('keydown', (evt) => {
  if ((evt.metaKey || evt.ctrlKey) && evt.key === 'Enter') runAnalysis();
});

el.envSelect.addEventListener('change', () => {
  Api.setEnv(el.envSelect.value);
  boot();
});

boot();
