/* ModelSaar admin console. No dependencies. Every value from the server is placed with textContent,
   never as markup: decision records carry strings chosen by clients (model names, tool names). */
(function () {
  'use strict';
  const KEY = 'modelsaar_admin_key';
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  let key = '';
  try { key = sessionStorage.getItem(KEY) || ''; } catch (e) { key = ''; }
  const state = { classes: {}, list: { rows: [], next: null, more: false }, settings: null, preview: null };

  // ---- small DOM helpers -------------------------------------------------
  function el(tag, attrs, children) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = String(v);
      else if (k === 'on') for (const [ev, fn] of Object.entries(v)) n.addEventListener(ev, fn);
      else if (k === 'dataset') Object.assign(n.dataset, v);
      else if (v === true) n.setAttribute(k, '');
      else n.setAttribute(k, String(v));
    }
    for (const c of [].concat(children || [])) {
      if (c === null || c === undefined || c === false) continue;
      n.append(c.nodeType ? c : document.createTextNode(String(c)));
    }
    return n;
  }
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); return n; };
  const show = (n, on) => { n.hidden = !on; };
  const say = (msg) => { const l = $('#live'); l.textContent = ''; window.setTimeout(() => { l.textContent = msg; }, 30); };
  const dash = '—';
  const fmtNum = (v, digits) => (v === null || v === undefined || Number.isNaN(v)) ? dash : Number(v).toLocaleString(undefined, { maximumFractionDigits: digits === undefined ? 0 : digits });
  function fmtMs(v) {
    if (v === null || v === undefined) return dash;
    if (v < 1000) return Math.round(v) + ' ms';
    if (v < 60000) return (v / 1000).toFixed(v < 10000 ? 2 : 1) + ' s';
    return (v / 60000).toFixed(1) + ' min';
  }
  function fmtDuration(s) {
    if (s === null || s === undefined) return dash;
    if (s < 90) return Math.round(s) + ' s';
    if (s < 5400) return Math.round(s / 60) + ' min';
    if (s < 172800) return (s / 3600).toFixed(1) + ' h';
    return (s / 86400).toFixed(1) + ' days';
  }
  function timeEl(epoch) {
    if (!epoch) return el('span', { text: dash });
    const d = new Date(epoch * 1000);
    return el('time', { datetime: d.toISOString(), title: d.toISOString(), text: d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' }) });
  }
  const pct = (v) => (v === null || v === undefined) ? dash : (v * 100).toFixed(v < 0.1 ? 1 : 0) + ' %';
  const CLASS_TONE = { answered: 'ok', refused: 'warn', backend_failed: 'bad', gateway_error: 'bad', uncertain: 'warn', client_left: '', in_progress: '', dry_run: 'info', other: '' };
  const pill = (text, tone) => el('span', { class: 'pill ' + (tone || ''), text });
  const kindBadge = (kind) => el('span', { class: 'kind ' + kind, text: ({ measured: 'measured', learned: 'learned', borrowed: 'borrowed', prior: 'prior (assumption)', heuristic: 'heuristic', unknown: 'not recorded', estimate: 'estimate' })[kind] || kind });
  function kv(pairs) {
    const dl = el('dl', { class: 'kv' });
    for (const [k, v] of pairs) { if (v === null || v === undefined || v === '') continue; dl.append(el('dt', { text: k }), el('dd', {}, v)); }
    return dl;
  }
  function table(caption, heads, rows, opts) {
    const t = el('table', { class: (opts && opts.stack) ? 'stack' : '' }, [el('caption', { class: 'sr-only', text: caption })]);
    t.append(el('thead', {}, el('tr', {}, heads.map((h) => el('th', { scope: 'col', class: h.num ? 'num' : '', text: h.label })))));
    const body = el('tbody');
    for (const r of rows) {
      body.append(el('tr', {}, r.map((c, i) => {
        const tag = (i === 0 && !(opts && opts.noRowHead)) ? 'th' : 'td';
        return el(tag, { scope: tag === 'th' ? 'row' : null, class: heads[i].num ? 'num' : '', 'data-label': heads[i].label }, c);
      })));
    }
    if (!rows.length) body.append(el('tr', {}, el('td', { colspan: heads.length, class: 'muted', text: (opts && opts.empty) || 'Nothing to show.' })));
    t.append(body);
    return el('div', { class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': caption }, t);
  }
  const list = (items, cls) => el('ul', { class: cls || 'plain-list' }, items.map((i) => el('li', {}, i)));
  // local_first_burst (WO 4.7): cap use against the limit, and redaction counts. Read-only: no control changes a cap.
  const CAP_LABEL = { monthly_spend_cap: 'Monthly spend', daily_spend_cap: 'Daily spend', daily_request_cap: 'Daily requests' };
  function capRows(caps) {
    return (caps || []).map((c) => [CAP_LABEL[c.cap] || c.cap, c.used === undefined ? dash : fmtNum(c.used, 6), c.reserved === undefined ? dash : fmtNum(c.reserved, 6),
      c.requested === undefined ? null : fmtNum(c.requested, 6), fmtNum(c.limit, 6), c.resets_at ? String(c.resets_at) : dash]);
  }
  function capTable(caption, caps, withRequest) {
    const heads = [{ label: 'Cap' }, { label: 'Used', num: true }, { label: 'Reserved', num: true }];
    if (withRequest) heads.push({ label: 'This request', num: true });
    heads.push({ label: 'Limit', num: true }, { label: 'Resets at (UTC)' });
    return table(caption, heads, capRows(caps).map((r) => withRequest ? r : r.filter((_, i) => i !== 3)));
  }
  // A request's recorded cap use (a snapshot of the moment its cap was reserved or checked; never current use).
  function capSnapshot(cu) {
    if (!cu || !cu.caps || !cu.caps.length) return null;
    const head = cu.when === 'refused' ? 'Caps when checked (snapshot, not current): ' : 'Caps when reserved (snapshot, not current): ';
    return el('span', { class: 'sub-line', title: cu.basis, text: head + cu.caps.map((c) => (CAP_LABEL[c.cap] || c.cap) + ' ' + fmtNum(c.used, 6) + ' used + '
      + fmtNum(c.reserved, 6) + ' reserved' + (c.requested === undefined ? '' : ' + ' + fmtNum(c.requested, 6) + ' this request') + ' of limit ' + fmtNum(c.limit, 6)
      + (c.resets_at ? ' (resets ' + c.resets_at + ')' : '')).join('; ') });
  }
  const countsText = (counts) => { const e = Object.entries(counts || {}); return e.length ? e.map(([k, n]) => n + ' ' + k.replace(/_/g, ' ')).join(', ') : 'nothing matched'; };

  // ---- API ----------------------------------------------------------------
  class ApiError extends Error { constructor(status, body) { super((body && body.error && body.error.message) || ('HTTP ' + status)); this.status = status; this.body = body || {}; } }
  async function api(path, opts) {
    const init = Object.assign({ headers: { Authorization: 'Bearer ' + key }, cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer' }, opts || {});
    if (init.body !== undefined) { init.headers['Content-Type'] = 'application/json'; if (typeof init.body !== 'string') init.body = JSON.stringify(init.body); }
    let r;
    try { r = await fetch(path, init); } catch (e) { throw new ApiError(0, { error: { message: 'The gateway did not answer. Is it running?' } }); }
    let body = null;
    try { body = await r.json(); } catch (e) { body = null; }
    if (r.status === 401 || r.status === 403) {
      if (!(body && body.error && body.error.code === 'cross_site_request')) { signOut('That key was not accepted. Enter the admin key again.'); }
      throw new ApiError(r.status, body);
    }
    if (!r.ok) throw new ApiError(r.status, body);
    return body;
  }

  // ---- sign in / out ------------------------------------------------------
  function signOut(message) {
    key = '';
    try { sessionStorage.removeItem(KEY); } catch (e) { /* nothing stored */ }
    for (const v of $$('main > section')) show(v, false);
    show($('#nav'), false); show($('#signout'), false); show($('#signin'), true);
    $('#key').value = '';
    $('#key-error').textContent = message || '';
    $('#key').focus();
    document.title = 'Sign in · ModelSaar admin console';
  }
  $('#signin-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    key = $('#key').value.trim();
    if (!key) { $('#key-error').textContent = 'Enter the admin key.'; return; }
    try {
      await api('/admin/console/settings');
      try { sessionStorage.setItem(KEY, key); } catch (e) { /* private mode: the key lives in this page only */ }
      $('#key').value = '';
      enter();
    } catch (e) { if (e.status !== 403 && e.status !== 401) $('#key-error').textContent = e.message; }
  });
  $('#signout').addEventListener('click', () => signOut('The key was removed from this tab.'));

  // ---- routing between views ---------------------------------------------
  const VIEWS = { dashboard: 'Dashboard', requests: 'Requests & Logs', settings: 'Settings' };
  function route() {
    if (!key) { signOut(''); return; }
    const parts = (location.hash || '#/dashboard').replace(/^#\/?/, '').split('/');
    const view = VIEWS[parts[0]] ? parts[0] : 'dashboard';
    show($('#signin'), false); show($('#nav'), true); show($('#signout'), true); show($('#fatal'), false);
    for (const name of Object.keys(VIEWS)) show($('#view-' + name), name === view);
    for (const a of $$('#nav a')) { if (a.dataset.view === view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); }
    document.title = VIEWS[view] + ' · ModelSaar admin console';
    if (view === 'dashboard') loadDashboard();
    else if (view === 'settings') loadSettings();
    else if (parts[1]) loadDetail(decodeURIComponent(parts.slice(1).join('/')));
    else { show($('#req-detail'), false); show($('#req-list'), true); if (!state.list.loaded) loadRequests(true); }
    const h = $('#view-' + view + ' h1');
    if (h && state.navigated) h.focus();
    state.navigated = true;
  }
  function enter() { if (!location.hash) location.hash = '#/dashboard'; route(); }
  window.addEventListener('hashchange', route);
  function fail(where, e) {
    if (e.status === 401 || e.status === 403) return;
    clear(where).append(el('p', { class: 'notice bad', role: 'alert', text: e.message }));
  }

  // ---- Dashboard ----------------------------------------------------------
  function bars(entries, total, toneOf) {
    return el('ul', { class: 'bars' }, entries.map(([label, n]) => el('li', {}, [
      el('span', { text: label }),
      el('span', { class: 'track', 'aria-hidden': 'true' }, el('span', { class: 'fill ' + (toneOf ? toneOf(label) : ''), style: null, dataset: { w: String(total ? Math.max(1, Math.round(100 * n / total)) : 0) } })),
      el('span', { class: 'mono', text: fmtNum(n) + (total ? ' · ' + pct(n / total) : '') }),
    ])));
  }
  function applyBarWidths(root) { for (const f of $$('.fill', root)) f.style.width = f.dataset.w + '%'; }
  function stat(label, value, foot, textual) {
    return el('div', { class: 'card stat' }, [el('div', { class: 'label', text: label }), el('div', { class: 'value' + (textual ? ' text' : '') }, value), foot ? el('div', { class: 'stat-foot' }, foot) : null]);
  }
  async function loadDashboard() {
    const body = $('#dash-body');
    const win = ($('#dash-window input:checked') || {}).value || '24h';
    $('#dash-refresh').disabled = true;
    try {
      const d = await api('/admin/console/dashboard?window=' + encodeURIComponent(win));
      state.classes = d.classes || {};
      renderDashboard(d);
      $('#dash-updated').textContent = 'Updated ' + new Date(d.generated_at * 1000).toLocaleTimeString() + '. Figures do not refresh by themselves.';
      say('Dashboard updated');
    } catch (e) { fail(body, e); } finally { $('#dash-refresh').disabled = false; }
  }
  $('#dash-refresh').addEventListener('click', loadDashboard);
  $('#dash-window').addEventListener('change', loadDashboard);

  function queueText(q) {
    if (!q) return dash;
    return fmtNum(q.active) + ' of ' + fmtNum(q.limit) + ' busy' + (q.waiting ? ', ' + q.waiting + ' waiting' : '') + (q.uncertain ? ', ' + q.uncertain + ' uncertain' : '');
  }
  function renderDashboard(d) {
    const root = clear($('#dash-body'));
    const g = d.gateway, h = d.health, t = d.traffic, rev = g.revision;
    $('#version').textContent = 'v' + rev.version;
    const tone = { ok: 'ok', degraded: 'warn', down: 'bad' }[h.status] || '';
    const label = { ok: 'Healthy', degraded: 'Degraded', down: 'Not serving' }[h.status] || h.status;
    const healthCard = el('div', { class: 'card' }, [
      el('h2', { text: 'Health', style: null }), el('p', {}, pill(label, tone)),
      h.reasons.length ? list(h.reasons) : el('p', { text: h.generative.healthy + ' of ' + h.generative.total + ' generative deployments are healthy; the last discovery reported no error.' }),
      el('p', { class: 'muted small', text: 'How this is known: ' + h.basis + '.' }),
    ]);
    const gwCard = el('div', { class: 'card' }, [
      el('h2', { text: 'Running build' }),
      kv([
        ['Version', rev.version],
        ['Commit', rev.commit ? el('code', { text: rev.commit }) : 'not provable'],
        ['Basis', rev.basis],
        ['Up for', fmtDuration(g.uptime_s)],
        ['Configuration', el('span', {}, [el('code', { text: g.config_hash || dash }), ' ', el('span', { class: 'muted', text: g.config_path || '' })])],
        ['Listening on', el('code', { text: g.bind })],
        ['Locality', g.locality_mode === 'local_only' ? 'local deployments only' : g.locality_mode === 'local_first_burst' ? 'local first; cloud only by escalation (burst)' : 'remote deployments allowed'],
        ['Prompt logging', g.log_prompts ? 'ON (security.log_prompts)' : 'off'],
      ]),
    ]);
    root.append(el('div', { class: 'grid two' }, [healthCard, gwCard]));
    for (const hd of $$('h2', root)) hd.style.marginTop = '0';

    // traffic
    root.append(el('h2', { text: 'Requests in the last ' + ({ '1h': 'hour', '24h': '24 hours', '7d': '7 days' })[t.window] }));
    const cov = [];
    cov.push('Source: ' + t.source + '. ' + (t.decision_log_enabled ? 'Records are kept for ' + t.retention_days + ' days.' : 'Recording is off, so there is nothing to count.'));
    if (t.oldest_record) cov.push('Oldest record read: ' + new Date(t.oldest_record * 1000).toLocaleString() + '.');
    for (const n of t.notes) cov.push(n);
    cov.push('Since this process started (' + fmtDuration(g.uptime_s) + ' ago) it has handled ' + fmtNum(g.since_start.requests_total) + ' requests, ' + fmtNum(g.since_start.requests_failed) + ' of them failed; those two counters reset on restart.');
    const lat = t.latency || {};
    root.append(el('div', { class: 'grid' }, [
      stat('Requests with a final outcome', fmtNum(t.counted), 'of ' + fmtNum(t.records) + ' records in the window' + (t.truncated ? ' (newest ' + fmtNum(t.scanned) + ' read)' : '')),
      stat('Failures', t.failure_rate === null ? dash : pct(t.failure_rate), fmtNum(t.failures) + ' requests: backend failed, gateway error or outcome uncertain'),
      stat('Answer time, median', lat.answer_ms ? fmtMs(lat.answer_ms.p50) : dash, lat.answer_ms ? 'dispatch to complete answer, ' + fmtNum(lat.answer_ms.n) + ' requests; 95th percentile ' + fmtMs(lat.answer_ms.p95) : 'no answered request with timing in this window'),
      stat('First byte, median', lat.first_byte_ms ? fmtMs(lat.first_byte_ms.p50) : dash, lat.first_byte_ms ? 'streams, ' + fmtNum(lat.first_byte_ms.n) + ' requests; 95th percentile ' + fmtMs(lat.first_byte_ms.p95) : 'no stream with timing in this window'),
    ]));
    if (d.burst) {
      const bt = t.burst || {};
      root.append(el('h2', { text: 'Cloud burst' }));
      root.append(el('div', { class: 'grid' }, [
        stat('Escalated to cloud', fmtNum(bt.escalated), 'of ' + fmtNum(bt.records) + ' burst-mode records read in this window'),
        stat('Refused by a cap', fmtNum(bt.cap_refused), 'requests a hard cap kept off the cloud'),
        stat('Redacted before sending', countsText(bt.redaction_counts), 'counts per kind; the matched text is never recorded', true),
        stat('Redaction refused', fmtNum(bt.redaction_refused), 'required redaction could not be applied; nothing was sent'),
      ]));
      if (d.burst.note) root.append(el('p', { class: 'notice warn', text: d.burst.note }));
      root.append(capTable('Cap use now against each limit', d.burst.caps || [], false));
      const reasons = Object.entries(bt.by_reason || {}).sort((a, b) => b[1] - a[1]);
      if (reasons.length) root.append(el('h3', { text: 'Why requests did or did not escalate' }), bars(reasons, reasons.reduce((s2, e) => s2 + e[1], 0)));
      root.append(el('p', { class: 'muted small', text: 'Cap use: ' + d.burst.basis + '. Caps are changed only in the configuration file; there is no control for them here.' }));
    }
    root.append(el('details', { class: 'card' }, [el('summary', { text: 'What these figures cover' }), list(cov), list(Object.entries(t.definitions || {}).map(([k, v]) => el('span', {}, [el('strong', { text: k.replace(/_/g, ' ') + ': ' }), v])))]));

    const classEntries = Object.entries(t.by_class || {}).sort((a, b) => b[1] - a[1]).map(([c, n]) => [d.classes[c] || c, n]);
    const toneByLabel = {}; for (const [c, l] of Object.entries(d.classes)) toneByLabel[l] = CLASS_TONE[c] || '';
    const total = classEntries.reduce((s, e) => s + e[1], 0);
    const outcomes = el('div', { class: 'card' }, [el('h3', { text: 'By outcome' }), classEntries.length ? bars(classEntries, total, (l) => toneByLabel[l]) : el('p', { class: 'muted', text: 'No records in this window.' })]);
    const tasks = Object.entries(t.by_task || {}).sort((a, b) => b[1] - a[1]);
    const taskCard = el('div', { class: 'card' }, [el('h3', { text: 'By task' }), tasks.length ? bars(tasks, tasks.reduce((s, e) => s + e[1], 0)) : el('p', { class: 'muted', text: 'No records in this window.' })]);
    root.append(el('div', { class: 'grid two' }, [outcomes, taskCard]));
    for (const hd of $$('.grid.two h3', root)) hd.style.marginTop = '0';

    const latRows = [['Complete answer', lat.answer_ms], ['First byte (streams)', lat.first_byte_ms], ['Wait for a slot', lat.admission_wait_ms], ['Routing decision', lat.routing_ms]]
      .map(([name, s]) => [name, s ? fmtNum(s.n) : '0', s ? fmtMs(s.p50) : dash, s ? fmtMs(s.p95) : dash, s ? fmtMs(s.max) : dash]);
    root.append(el('h3', { text: 'Latency' }), table('Latency in the window', [{ label: 'Measure' }, { label: 'Requests', num: true }, { label: 'Median', num: true }, { label: '95th percentile', num: true }, { label: 'Slowest', num: true }], latRows));
    const lc = t.latency_coverage;
    if (lc) root.append(el('p', { class: 'muted small', text: fmtNum(lc.with_timing) + ' of ' + fmtNum(lc.answered) + ' answered requests in the records read carry a time. ' + lc.note + ' Times are measured by the gateway; they include the backend and exclude the caller\'s network.' }));

    const depRows = Object.entries(t.by_deployment || {}).sort((a, b) => b[1].requests - a[1].requests).map(([id, s]) => [el('code', { text: id }), fmtNum(s.requests), fmtNum(s.answered), fmtNum(s.failed)]);
    root.append(el('h3', { text: 'By deployment' }), table('Requests per deployment in the window', [{ label: 'Deployment' }, { label: 'Requests', num: true }, { label: 'Answered', num: true }, { label: 'Failed', num: true }], depRows, { empty: 'No request reached a deployment in this window.' }));

    // deployments
    root.append(el('h2', { text: 'Deployments now' }));
    const rows = d.deployments.map((x) => {
      const stateCell = el('span', {}, [
        !x.enabled ? pill('disabled', '') : pill(x.healthy ? 'healthy' : 'unhealthy', x.healthy ? 'ok' : 'bad'), ' ',
        el('span', { class: 'sub-line', text: x.residency.loaded ? 'model loaded' + (x.residency.observed_age_s !== null ? ' (seen ' + fmtDuration(x.residency.observed_age_s) + ' ago)' : '') : 'model not loaded' + (x.residency.observed_age_s === null ? ' (' + x.residency.basis + ')' : '') }),
        x.last_error ? el('span', { class: 'sub-line', text: x.last_error }) : null,
      ]);
      const ol = x.observed_latency;
      const latCell = ol ? el('span', {}, [
        ol.total_samples ? el('span', { class: 'sub-line', text: 'answer ~' + fmtMs(ol.total_ms) + ' (' + ol.total_samples + ')' }) : null,
        ol.ttft_samples ? el('span', { class: 'sub-line', text: 'first byte ~' + fmtMs(ol.ttft_ms) + ' (' + ol.ttft_samples + ')' }) : null,
      ]) : el('span', { class: 'muted', text: d.latency_mode === 'off' ? 'not measured (load mode off)' : 'nothing observed yet' });
      const qe = x.quality_evidence;
      const evCell = el('span', {}, [
        qe.measured_tasks.length ? el('span', {}, [kindBadge('measured'), ' ', qe.measured_tasks.join(', ')]) : null,
        el('span', { class: qe.measured_tasks.length ? 'sub-line' : '' }, [qe.measured_tasks.length ? 'other tasks: ' : '', kindBadge(qe.prior ? 'prior' : 'heuristic'), qe.prior ? ' ' + (qe.prior_source || '') : '']),
        x.research ? el('span', { class: 'sub-line', text: 'research: ' + (x.research.used_for_ranking
          ? 'searched ' + x.research.search_execution.executed + '/' + x.research.search_execution.trials + ', claims ' + x.research.citation_accuracy.supported + '/' + x.research.citation_accuracy.checked + ', joint ' + x.research.joint.score + ' (' + x.research.age_days + ' d old)'
          : x.research.status + (x.research.trials ? ' (' + x.research.trials + ' trials)' : '')) }) : null,
      ]);
      return [
        el('span', {}, [el('code', { text: x.id }), el('span', { class: 'sub-line', text: [x.role, x.parameter_size, x.locality].filter(Boolean).join(' · ') })]),
        stateCell,
        el('span', {}, [x.context.tokens ? fmtNum(x.context.tokens) + ' tokens' : dash, el('span', { class: 'sub-line', text: x.context.source })]),
        el('span', {}, [queueText(x.queue.pool), el('span', { class: 'sub-line', text: 'pool ' + (x.pool || dash) + ' · backend ' + queueText(x.queue.backend) })]),
        latCell, evCell,
      ];
    });
    root.append(table('Deployments: state, context, queue, observed latency and quality evidence', [{ label: 'Deployment' }, { label: 'State' }, { label: 'Context' }, { label: 'Queue now' }, { label: 'Observed latency' }, { label: 'Quality evidence' }], rows, { stack: true, empty: 'No deployments discovered.' }));
    root.append(el('p', { class: 'muted small', text: 'Queue: requests in flight against the slot limit of the resource pool, with those waiting and those whose backend may still be generating after a cut ("uncertain"). Observed latency: recent requests through this gateway, with sample counts; not a benchmark. Research: counts the operator imported from their own trials.' }));

    const bRows = h.backends.map((b) => [el('code', { text: b.id }), b.type, b.healthy + ' of ' + b.deployments, b.circuit || dash, b.last_error || dash]);
    root.append(el('h3', { text: 'Backends' }), table('Backends', [{ label: 'Backend' }, { label: 'Type' }, { label: 'Healthy deployments' }, { label: 'Circuit breaker' }, { label: 'Last error' }], bRows));

    const aRows = Object.entries(d.aliases || {}).map(([name, c]) => c
      ? [el('code', { text: name }), c.profile, (c.deployments || []).join(', '), (c.context_length_min || dash) + ' – ' + (c.context_length_max || dash), c.tools, c.vision, c.json_schema]
      : [el('code', { text: name }), 'not advertised: no usable deployment', '', '', '', '', '']);
    root.append(el('h3', { text: 'Aliases' }), table('Aliases and what they guarantee', [{ label: 'Alias' }, { label: 'Profile' }, { label: 'Members' }, { label: 'Context (min – max)' }, { label: 'Tools' }, { label: 'Vision' }, { label: 'JSON schema' }], aRows, { stack: true }));
    applyBarWidths(root);
  }

  // ---- Requests & Logs ----------------------------------------------------
  function filterParams() {
    const p = new URLSearchParams();
    const w = $('#f-window').value; if (w) p.set('window', w);
    for (const [id, name] of [['f-class', 'class'], ['f-task', 'task'], ['f-deployment', 'deployment'], ['f-q', 'q']]) { const v = $('#' + id).value.trim(); if (v) p.set(name, v); }
    return p;
  }
  function durationCell(r) {
    const parts = [];
    if (r.answer_ms !== null) parts.push('answer ' + fmtMs(r.answer_ms));
    if (r.first_byte_ms !== null) parts.push('first byte ' + fmtMs(r.first_byte_ms));
    if (r.admission_wait_ms) parts.push('waited ' + fmtMs(r.admission_wait_ms));
    return parts.length ? parts.join(' · ') : el('span', { class: 'muted', text: 'not recorded' });
  }
  function requestRow(r) {
    const link = el('a', { href: '#/requests/' + encodeURIComponent(r.request_id), text: r.request_id });
    const cls = state.classes[r.outcome_class] || r.outcome_class;
    const cells = [
      ['Time', timeEl(r.created_at)],
      ['Request', el('span', {}, [el('code', {}, link), r.endpoint && r.endpoint !== 'chat' ? el('span', { class: 'sub-line', text: r.endpoint }) : null])],
      ['Asked for → answered by', el('span', {}, [el('code', { text: r.requested_model || dash }), ' → ', r.chosen ? el('code', { text: r.chosen }) : el('span', { class: 'muted', text: 'no deployment' })])],
      ['Task', r.task || dash],
      ['Outcome', el('span', {}, [pill(cls, CLASS_TONE[r.outcome_class] || ''), el('span', { class: 'sub-line mono', text: String(r.outcome) })])],
      ['Time taken', durationCell(r)],
      ['Notes', el('span', {}, [
        r.flags.length ? el('span', {}, r.flags.map((f) => el('span', { class: 'tag', text: f }))) : null,
        r.burst ? el('span', { class: 'sub-line', text: (r.burst.escalated_to_cloud ? 'cloud: ' : 'local: ') + (r.burst.escalation_reason || 'reason not recorded').replace(/_/g, ' ')
          + (r.burst.redaction && !r.burst.redaction.refused ? '; redacted ' + countsText(r.burst.redaction.counts) : '')
          + (r.burst.redaction && r.burst.redaction.refused ? '; redaction refused' : '')
          + (r.burst.cap_exhausted ? '; refused by ' + r.burst.cap_exhausted.replace(/_/g, ' ') : '') }) : null,
        r.burst ? capSnapshot(r.burst.cap_use) : null,
      ])],
    ];
    return el('tr', {}, cells.map(([label, c], i) => el(i === 1 ? 'th' : 'td', { scope: i === 1 ? 'row' : null, 'data-label': label }, c)));
  }
  async function loadRequests(reset) {
    const tbody = $('#req-table tbody');
    const p = filterParams();
    if (!reset && state.list.next) p.set('before', String(state.list.next));
    p.set('limit', '50');
    try {
      const d = await api('/admin/console/requests?' + p.toString());
      state.classes = d.classes || state.classes;
      const sel = $('#f-class');
      if (sel.options.length <= 1) for (const [c, l] of Object.entries(d.classes)) sel.append(el('option', { value: c, text: l }));
      if (reset) { clear(tbody); state.list.rows = []; }
      for (const r of d.requests) { state.list.rows.push(r); tbody.append(requestRow(r)); }
      if (!state.list.rows.length) tbody.append(el('tr', {}, el('td', { colspan: 7, class: 'muted', text: d.decision_log.enabled ? 'No request matches.' : 'Requests are not being recorded (observability.decision_log is off, or there is no state database).' })));
      state.list.next = d.next_before; state.list.loaded = true;
      show($('#req-more'), !!d.more);
      const active = Object.keys(d.filters).length || d.window !== 'all';
      $('#req-coverage').textContent = 'Showing ' + state.list.rows.length + (active ? ' matching' : '') + ' request' + (state.list.rows.length === 1 ? '' : 's') + ', newest first'
        + (d.more ? '; older ones can be loaded below' : '') + '. Records are kept for ' + d.decision_log.retention_days + ' days and hold routing metadata only.';
      for (const [id, field] of [['f-task-list', 'task'], ['f-deployment-list', 'chosen']]) {
        const dl = clear($('#' + id));
        for (const v of Array.from(new Set(state.list.rows.map((r) => r[field]).filter(Boolean))).sort()) dl.append(el('option', { value: v }));
      }
      say(state.list.rows.length + ' requests listed');
    } catch (e) { if (e.status !== 403 && e.status !== 401) { clear(tbody).append(el('tr', {}, el('td', { colspan: 7, class: 'error', text: e.message }))); } }
  }
  $('#filters').addEventListener('submit', (ev) => { ev.preventDefault(); state.list.next = null; loadRequests(true); });
  $('#f-clear').addEventListener('click', () => { $('#filters').reset(); state.list.next = null; loadRequests(true); });
  $('#req-more').addEventListener('click', () => loadRequests(false));
  $('#lookup').addEventListener('submit', (ev) => { ev.preventDefault(); const id = $('#lookup-id').value.trim(); if (id) location.hash = '#/requests/' + encodeURIComponent(id); });

  function estimatesTable(v) {
    const e = v.estimates || {};
    const rows = [['Latency cost', e.latency_cost], ['Loading cost', e.residency_cost], ['Memory overhead', e.overhead_cost], ['Continuity adjustment', e.affinity_adjust]]
      .filter(([, x]) => x && x.value !== null).map(([name, x]) => [name, fmtNum(x.value, 3), x.basis]);
    return table('Operational estimates for ' + v.deployment, [{ label: 'Estimate' }, { label: 'Value (0–1, relative)', num: true }, { label: 'What it rests on' }], rows, { empty: 'No estimates were recorded.' });
  }
  function researchTable(views) {
    const rows = views.filter((v) => v.research).map((v) => {
      const r = v.research, se = r.search_execution, ca = r.citation_accuracy, j = r.joint;
      return [
        el('code', { text: v.deployment }),
        el('span', {}, [r.status, r.used_for_ranking ? null : el('span', { class: 'sub-line', text: r.why })]),
        r.trials !== undefined ? fmtNum(r.trials) : dash,
        se ? se.executed + ' of ' + se.trials + ' (' + pct(se.rate) + ')' : dash,
        ca ? (ca.checked ? ca.supported + ' of ' + ca.checked + ' (' + pct(ca.rate) + ')' : 'not measured') : dash,
        j ? j.score + ' — ' + j.method.replace(/_/g, ' ') + (j.interval95 ? ', 95 % interval ' + j.interval95[0] + '–' + j.interval95[1] : '') : dash,
        r.age_days !== undefined && r.age_days !== null ? r.age_days + ' days' : dash,
      ];
    });
    if (!rows.length) return null;
    return table('Imported research trial counts per candidate', [{ label: 'Deployment' }, { label: 'Usable for ranking' }, { label: 'Trials', num: true }, { label: 'Fresh search executed' }, { label: 'Checked claims supported' }, { label: 'Joint score' }, { label: 'Age at this request' }], rows, { stack: true });
  }
  // Required capabilities with the kind of evidence behind each value; "not recorded" for older records.
  function capsText(c) {
    if (!c || typeof c === 'string') return c || 'not recorded';
    const e = Object.entries(c);
    return e.length ? e.map(([k, x]) => k + ' ' + x.value + ' (' + x.evidence + ')').join(', ') : 'none required';
  }
  function candidateCard(v, chosen) {
    const q = v.quality;
    const head = el('h3', {}, [el('code', { text: v.deployment }), chosen ? pill('chosen', 'info') : el('span', { class: 'tag', text: 'ranked ' + v.rank }), v.score !== null ? el('span', { class: 'muted small', text: 'score ' + fmtNum(v.score, 3) }) : null]);
    const body = [
      head,
      v.summary ? el('p', { text: v.summary }) : null,
      v.tie ? el('p', { class: 'tie', text: v.tie }) : null,
      el('p', {}, ['Quality ', el('strong', { text: fmtNum(q.value, 3) }), q.uncertainty !== null ? ' ± ' + fmtNum(q.uncertainty, 2) + ' ' : ' ', kindBadge(q.kind), el('span', { class: 'sub-line', text: q.basis })]),
    ];
    const te = v.time_estimate;
    if (te) body.push(el('p', {}, [kindBadge('estimate'), ' Time to answer ~' + fmtMs(te.eta_ms) + ': wait ' + fmtMs(te.expected_wait_ms) + (te.load_ms ? ', load ' + fmtMs(te.load_ms) : '') + ', service ' + fmtMs(te.service_ms) + (te.queue ? ' (' + te.queue + ')' : ''), el('span', { class: 'sub-line', text: te.basis })]));
    const det = el('details', {}, [el('summary', { text: 'Operational estimates and notes' }), estimatesTable(v), v.notes.length ? list(v.notes) : null, q.evidence ? el('p', { class: 'muted small' }, ['Recorded evidence label: ', el('code', { text: q.evidence })]) : null]);
    if (v.locality !== undefined) det.append(el('p', { class: 'muted small', text: 'Locality: ' + v.locality + '. Required capabilities: ' + capsText(v.capabilities) + '.' }));
    body.push(det);
    return el('div', { class: 'cand' + (chosen ? ' chosen' : '') }, body);
  }
  // A dry run is shown without changing the address, so the link back may point at the address the page
  // already has; no hashchange fires then, and the list is brought back directly.
  function backLink() {
    return el('a', { class: 'back', href: '#/requests', text: '← All requests', on: { click: (ev) => { if (location.hash === '#/requests') { ev.preventDefault(); route(); } } } });
  }
  function renderDetail(x, target, dry) {
    const root = clear(target);
    const a = x.asked, hp = x.happened;
    root.append(backLink());
    root.append(el('h2', { id: 'detail-h', tabindex: '-1', text: x.headline }));
    root.append(kv([
      ['Request id', x.request_id ? el('code', { text: x.request_id }) : null],
      ['When', x.created_at ? timeEl(x.created_at) : null],
      ['Outcome', el('span', {}, [pill(hp.class_label, CLASS_TONE[hp.class] || ''), ' ', el('code', { text: String(hp.outcome) }), el('span', { class: 'sub-line', text: hp.meaning + (hp.detail ? ' (' + hp.detail + ')' : '') })])],
    ]));
    if (dry || x.dry_run) {
      const d = x.dry_run || {};
      root.append(el('div', { class: 'notice info' }, [
        el('p', {}, [el('strong', { text: 'Dry run: this is what routing would do with that body right now. ' }), d.note || 'Nothing was sent to a model.']),
        (d.differences || []).length ? el('div', {}, [el('p', { text: 'A live request would also do the following, so its decision may differ:' }), list(d.differences)]) : null,
      ]));
    }

    root.append(el('h3', { text: 'What was asked' }));
    root.append(kv([
      ['Asked for', el('span', {}, [el('code', { text: a.requested_model || dash }), a.explicit ? ' — a specific deployment, not an alias' : (a.alias ? ' — an alias; the gateway chooses' : '')])],
      ['Endpoint', a.endpoint + (a.stream ? ', streamed' : '')],
      ['Ranking profile', a.profile],
      ['Task', a.task ? el('span', {}, [el('strong', { text: a.task }), a.ambiguous ? ' (ambiguous)' : ' (clear)', el('span', { class: 'sub-line', text: Object.entries(a.task_labels).map(([k, v]) => k + ' ' + v).join(', ') })]) : null],
      ['Must have', a.needs.length ? a.needs.join(', ') : 'nothing beyond text'],
      ['Context needed', a.context_tokens ? '~' + fmtNum(a.context_tokens) + ' tokens (estimate)' : null],
    ]));
    if (a.signals.length) root.append(el('details', {}, [el('summary', { text: 'Why that task (signals; kinds of evidence, never text from the request)' }), list(a.signals)]));

    root.append(el('h3', { text: 'Why this deployment' }));
    root.append(el('ul', { class: 'plain-list why' }, x.why.map((s) => el('li', { text: s }))));
    if (x.chosen) root.append(candidateCard(x.chosen, true));
    const mem = x.memory;
    if (mem && typeof mem === 'object') {
      const b = mem.budget, gb = (v) => (typeof v === 'number' ? fmtNum(v, 2) + ' GB' : String(v));
      root.append(el('h3', { text: 'Memory and residency at decision time' }));
      root.append(kv([
        ['Resident', mem.resident + ' (' + mem.residency_basis + ')'],
        ['Resident in ' + mem.scope, Array.isArray(mem.resident_set) ? (mem.resident_set.length ? mem.resident_set.join(', ') : 'none') : 'unknown'],
        ['Residency not reported', mem.residency_not_reported.length ? mem.residency_not_reported.join(', ') : null],
        ['Memory budget', b && typeof b === 'object' ? gb(b.memory_gb) + ' (' + b.kind + ', margin ' + gb(b.margin_gb) + ', fits ' + b.fits + ')' : String(b)],
        ['In use / with this model', b && typeof b === 'object' ? gb(b.in_use_gb) + ' / ' + gb(b.with_choice_gb) : null],
        ['This model', b && typeof b === 'object' ? gb(b.this_model_gb) + ' (' + b.this_model_source + ')' : null],
        ['Estimated load', el('span', {}, [kindBadge('estimate'), ' ' + (typeof mem.load_estimate.ms === 'number' ? fmtMs(mem.load_estimate.ms) : String(mem.load_estimate.ms)) + ' (' + mem.load_estimate.basis + ')'])],
        ['Would evict', mem.would_evict + (mem.evict.length ? ': ' + mem.evict.join(', ') : '') + ' (' + mem.evict_basis + ')'],
      ]));
    } else if (mem) root.append(el('p', { class: 'muted small', text: 'Memory and residency: ' + mem + ' (a record from before they were recorded).' }));
    const rt = researchTable([x.chosen].concat(x.alternatives).filter(Boolean));
    if (rt) root.append(el('h3', { text: 'Research trial counts (imported by the operator)' }), rt, el('p', { class: 'muted small', text: 'Counts from earlier trials, bound to each deployment\'s fingerprint. They are not a check of this request\'s answer.' }));

    root.append(el('h3', { text: 'Alternatives that qualified (' + x.alternatives.length + ')' }));
    if (x.alternatives.length) for (const v of x.alternatives) root.append(candidateCard(v, false));
    else root.append(el('p', { class: 'muted', text: x.chosen ? 'No other deployment qualified.' : 'No deployment qualified.' }));

    root.append(el('h3', { text: 'Not eligible (' + x.excluded.length + ')' }));
    if (x.excluded.length) root.append(table('Deployments that did not qualify, with the reasons and remedies', [{ label: 'Deployment' }, { label: 'Why it could not take this request' }, { label: 'What would help' }, { label: 'Locality' }, { label: 'Required capabilities (evidence)' }],
      x.excluded.map((e) => [el('code', { text: e.deployment }), list(e.reasons), typeof e.remedies === 'string' ? e.remedies : (e.remedies.length ? list(e.remedies) : 'no deployment-specific remedy'), e.locality, capsText(e.capabilities)]), { stack: true }));
    else root.append(el('p', { class: 'muted', text: 'Every known deployment passed the hard requirements, or none were recorded as excluded.' }));
    if (x.remedies.length) root.append(el('p', { text: 'What would make more deployments eligible:' }), list(x.remedies));

    const bu = x.burst;
    if (bu && typeof bu === 'object') {
      root.append(el('h3', { text: 'Cloud escalation' }));
      root.append(list(bu.sentences));
      root.append(kv([
        ['Escalated to cloud', bu.escalated_to_cloud ? 'yes' : 'no'],
        ['Reason', el('span', {}, [el('code', { text: String(bu.escalation_reason) }), el('span', { class: 'sub-line', text: bu.reason_words })])],
        ['Cloud deployment', bu.cloud_deployment ? el('code', { text: bu.cloud_deployment }) : null],
        ['Local candidates', Object.keys(bu.local_classification).length ? Object.entries(bu.local_classification).map(([k, v]) => k + ' ' + v.class).join(', ') : 'none'],
        ['Redaction', typeof bu.redaction === 'string' ? bu.redaction : bu.redaction.mode + ': ' + (bu.redaction.refused ? 'refused (' + bu.redaction.refused + ')' : countsText(bu.redaction.counts))],
        ['Sent through', typeof bu.dispatch === 'object' && bu.dispatch.provider ? bu.dispatch.provider + ' at ' + bu.dispatch.host + ' (credential from ' + bu.dispatch.credential_reference + ')' : null],
      ]));
      if (Array.isArray(bu.cap_use)) root.append(capTable('Cap use against each limit for this request, as recorded then (snapshot, not current)', bu.cap_use, true), el('p', { class: 'muted small', text: bu.cap_use_basis + '.' }));
    } else if (typeof bu === 'string') root.append(el('p', { class: 'muted small', text: 'Cloud escalation: ' + bu + '.' }));  // a burst-mode record older than these fields

    root.append(el('h3', { text: 'Pins, moves and failures' }));
    const pn = x.pinning || {}, pr = pn.pin_reason;
    root.append(kv([
      ['Failover to another model', pn.failover_allowed === true ? 'allowed' : pn.failover_allowed === false ? 'not allowed' : String(pn.failover_allowed)],
      ['Failover note', pn.failover_note || null],
      ['Pinned because', pr ? ((pn.reasons && pn.reasons[pr]) ? pr.replace(/_/g, ' ') + ': ' + pn.reasons[pr] : pr) : null],
      ['Pinned to', pn.pinned_deployment ? el('code', { text: pn.pinned_deployment }) : null],
      ['Locality mode', x.locality ? x.locality.mode : null],
    ]));
    if (x.continuity.length) root.append(list(x.continuity));

    root.append(el('h3', { text: 'What happened' }));
    const m = hp.measured || {};
    root.append(kv([
      ['Answered by', hp.served_by ? el('code', { text: hp.served_by }) : 'nothing was answered'],
      ['Waited for a slot', m.admission_wait_ms !== undefined ? el('span', {}, [fmtMs(m.admission_wait_ms), ' ', kindBadge('measured')]) : null],
      ['Answer time', m.service_ms !== undefined ? el('span', {}, [fmtMs(m.service_ms), ' ', kindBadge('measured')]) : null],
      ['First byte', m.ttft_ms !== undefined ? el('span', {}, [fmtMs(m.ttft_ms), ' ', kindBadge('measured')]) : null],
      ['Routing decision', hp.routing_ms !== null ? fmtMs(hp.routing_ms) : null],
    ]));
    root.append(el('p', { class: 'muted small', text: hp.timing_note }));
    for (const s of hp.response) root.append(el('p', { text: s }));
    if (hp.budget && Object.keys(hp.budget).length) root.append(el('p', {}, ['Time budget: ', el('code', { text: JSON.stringify(hp.budget) })]));

    if (x.recorded_reasons.length) root.append(el('details', {}, [el('summary', { text: 'Reasons as the gateway recorded them' }), list(x.recorded_reasons)]));
    root.append(el('details', {}, [el('summary', { text: 'What the labels mean' }), kv(Object.entries(x.legend).map(([k, v]) => [kindBadge(k), v])),
      x.capability_evidence ? el('p', { text: 'Evidence behind a capability value:' }) : null, x.capability_evidence ? kv(Object.entries(x.capability_evidence)) : null]));
    root.append(el('details', {}, [el('summary', { text: 'Raw record (JSON)' }), el('p', { class: 'muted small', text: x.privacy + (x.config_hash ? ' Decided under configuration ' + x.config_hash + '.' : '') }), el('pre', { tabindex: '0', text: JSON.stringify(x.record, null, 2) })]));
    const h = $('#detail-h', root); if (h) h.focus();
  }
  async function loadDetail(id) {
    const target = $('#req-detail');
    show($('#req-list'), false); show(target, true);
    clear(target).append(el('p', { class: 'muted', text: 'Loading ' + id + ' …' }));
    try { renderDetail(await api('/admin/console/requests/' + encodeURIComponent(id)), target, false); say('Request ' + id + ' explained'); }
    catch (e) {
      if (e.status === 401 || e.status === 403) return;
      clear(target).append(backLink(), el('p', { class: 'notice bad', role: 'alert', text: e.message }));
    }
  }
  $('#dry-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    $('#dry-error').textContent = '';
    let body;
    try { body = sampleBody($('#dry-body').value); } catch (e) { $('#dry-error').textContent = 'That is not valid JSON: ' + e.message; return; }
    if (!body) { $('#dry-error').textContent = 'Enter a request body or a message.'; return; }
    try {
      const x = await api('/admin/console/explain', { method: 'POST', body });
      show($('#req-list'), false); show($('#req-detail'), true);
      renderDetail(x, $('#req-detail'), true);
    } catch (e) { if (e.status !== 403 && e.status !== 401) $('#dry-error').textContent = e.message; }
  });

  // A sample request: a JSON chat body, or just the words of a user message (sent to the alias "auto").
  function sampleBody(text) {
    const t = text.trim();
    if (!t) return null;
    if (t[0] !== '{') return { model: 'auto', messages: [{ role: 'user', content: t }] };
    return JSON.parse(t);
  }

  // ---- Settings -----------------------------------------------------------
  const fmtVal = (v, unit) => (v === true ? 'on' : v === false ? 'off' : v === null || v === undefined ? 'not set' : String(v)) + (unit && typeof v === 'number' ? ' ' + unit : '');
  function control(it, n) {
    const id = 'set-' + n;  // by position: a key may hold any characters an alias name may
    const help = id + '-help';
    let input;
    if (it.type === 'bool') {
      input = el('input', { type: 'checkbox', id, 'aria-describedby': help });
      input.checked = !!it.value;
    } else if (it.type === 'enum') {
      input = el('select', { id, 'aria-describedby': help }, it.choices.map((c) => el('option', { value: c, text: c })));
      input.value = it.value;
    } else {
      input = el('input', { type: 'number', id, min: it.min, max: it.max, step: it.type === 'int' ? 1 : 'any', inputmode: it.type === 'int' ? 'numeric' : 'decimal', 'aria-describedby': help });
      input.value = it.value;
    }
    input.dataset.key = it.key; input.dataset.type = it.type;
    const was = el('div', { class: 'was' });
    const left = it.type === 'bool'
      ? el('div', {}, [el('div', { class: 'check' }, [input, el('label', { for: id, text: it.label })]), el('p', { class: 'help', id: help, text: it.help })])
      : el('div', {}, [el('label', { for: id, text: it.label + (it.unit ? ' (' + it.unit + ')' : '') }), el('p', { class: 'help', id: help, text: it.help })]);
    const right = it.type === 'bool' ? el('div', { class: 'muted small', text: 'Default: ' + fmtVal(it.default) }) : el('div', {}, [input, el('div', { class: 'muted small', text: (it.default !== undefined ? 'Default: ' + fmtVal(it.default, it.unit) + '. ' : '') + (it.min !== undefined ? 'Allowed: ' + it.min + ' to ' + it.max + '.' : '') })]);
    const row = el('div', { class: 'field' }, [left, right, was]);
    input.addEventListener('input', () => markChanged(row, input, it, was));
    input.addEventListener('change', () => markChanged(row, input, it, was));
    return row;
  }
  function readControl(input) {
    if (input.dataset.type === 'bool') return input.checked;
    if (input.dataset.type === 'enum') return input.value;
    if (input.value.trim() === '') return null;
    return Number(input.value);
  }
  function markChanged(row, input, it, was) {
    const v = readControl(input);
    const changed = v !== it.value;
    row.classList.toggle('changed', changed);
    was.textContent = changed ? 'Changed. Running value: ' + fmtVal(it.value, it.unit) + '.' : '';
    dropPreview();
  }
  function pendingChanges() {
    const out = {};
    for (const it of state.settings.editable) {
      const input = $$('#set-form [data-key]').find((n) => n.dataset.key === it.key);
      if (!input) continue;
      const v = readControl(input);
      if (v !== it.value) out[it.key] = v;
    }
    return out;
  }
  function dropPreview() { state.preview = null; const p = $('#set-preview'); if (p) clear(p); }
  async function loadSettings(message, tone) {
    const root = $('#set-body');
    try { state.settings = await api('/admin/console/settings'); renderSettings(state.settings, message, tone); }
    catch (e) { fail(root, e); }
  }
  function renderSettings(s, message, tone) {
    const root = clear($('#set-body'));
    if (message) root.append(el('p', { class: 'notice ' + (tone || 'ok'), id: 'set-message', tabindex: '-1', role: tone ? 'alert' : 'status', text: message }));
    root.append(el('div', { class: 'card' }, [kv([
      ['Configuration file', el('code', { text: s.config_path || 'none' })],
      ['Running configuration', el('span', {}, [el('code', { text: s.config_hash || dash }), ' ', s.in_sync ? pill('same as the file on disk', 'ok') : pill('differs from the file on disk', 'warn')])],
      ['Changes here', s.can_apply ? 'can be applied' : 'cannot be applied right now'],
    ])]));
    if (s.blockers.length) root.append(el('div', { class: 'notice warn', role: 'status' }, [el('strong', { text: 'Settings are read-only right now.' }), list(s.blockers)]));
    root.append(el('div', { class: 'notice info' }, list(s.semantics)));

    root.append(el('h2', { text: 'Routing settings you can change here' }));
    const form = el('form', { id: 'set-form', autocomplete: 'off', novalidate: true });
    const groups = {};
    for (const it of s.editable) (groups[it.group] = groups[it.group] || []).push(it);
    for (const [name, items] of Object.entries(groups)) form.append(el('fieldset', { class: 'group' }, [el('legend', { text: name })].concat(items.map((it) => control(it, s.editable.indexOf(it))))));
    form.append(el('details', { class: 'group', id: 'sample' }, [
      el('summary', { text: 'Optional: try a sample request against the change' }),
      el('label', { for: 'sample-body', text: 'A message, or a chat completions request body (JSON)' }),
      el('textarea', { id: 'sample-body', rows: '4', spellcheck: 'false', 'aria-describedby': 'sample-help', on: { input: dropPreview } }),
      el('p', { class: 'help', id: 'sample-help', text: 'The preview routes this request twice, under the running settings and under the proposed ones, and shows both decisions. Dry runs on a separate copy of the configuration: nothing is sent to a model, a tokenizer or a classifier, nothing is stored, and the running configuration is not touched.' }),
    ]));
    const errors = el('p', { class: 'error', id: 'set-error', role: 'alert' });
    form.append(errors, el('div', { class: 'btn-row' }, [
      el('button', { type: 'submit', class: 'primary', text: 'Preview changes' }),
      el('button', { type: 'button', text: 'Discard edits', on: { click: () => renderSettings(state.settings) } }),
    ]));
    form.addEventListener('submit', previewSettings);
    root.append(form, el('div', { id: 'set-preview', 'aria-live': 'polite' }));

    root.append(el('h2', { text: 'Recent changes' }));
    if (s.history.length) {
      root.append(table('Settings changed through this console', [{ label: 'When' }, { label: 'What' }, { label: 'Changes' }, { label: 'Backup of the previous file' }, { label: 'Admin key (id)' }], s.history.map((h) => [
        timeEl(h.at), h.kind === 'undo' ? 'undo' : 'apply', list(h.changes.map((c) => c.label + ': ' + fmtVal(c.from) + ' → ' + fmtVal(c.to))), el('code', { text: h.backup }), el('code', { text: h.by }),
      ]), { stack: true, noRowHead: true }));
      const undoBox = el('div', { id: 'undo-box' });
      const last = s.history[0];
      root.append(el('div', { class: 'btn-row' }, [el('button', { type: 'button', class: 'danger', id: 'undo', text: 'Undo the most recent change…', disabled: !(s.can_undo && s.can_apply), on: { click: () => {
        clear(undoBox).append(el('div', { class: 'notice warn' }, [
          el('p', {}, [el('strong', { text: 'Undo will set these back:' })]), list(last.changes.map((c) => c.label + ': ' + fmtVal(c.to) + ' → ' + fmtVal(c.from))),
          el('div', { class: 'btn-row' }, [el('button', { type: 'button', class: 'primary', id: 'undo-confirm', text: 'Undo now', on: { click: undoSettings } }), el('button', { type: 'button', text: 'Cancel', on: { click: () => clear(undoBox) } })]),
        ]));
        $('#undo-confirm').focus();
      } } })]), undoBox);
      if (!s.can_undo) root.append(el('p', { class: 'muted small', text: 'Undo is available while the settings still have the values the most recent change gave them.' }));
    } else root.append(el('p', { class: 'muted', text: 'No setting has been changed through this console.' }));

    root.append(el('h2', { text: 'Effective configuration (read-only)' }), el('p', { class: 'muted', text: s.effective_note }));
    for (const [section, value] of Object.entries(s.effective)) {
      root.append(el('details', { class: 'card' }, [el('summary', {}, el('code', { text: section })), el('pre', { tabindex: '0', text: JSON.stringify(value, null, 2) })]));
    }
  }
  async function previewSettings(ev) {
    ev.preventDefault();
    const err = $('#set-error'); err.textContent = '';
    const box = clear($('#set-preview'));
    const changes = pendingChanges();
    if (!Object.keys(changes).length) { err.textContent = 'Nothing is changed yet.'; return; }
    if (Object.values(changes).some((v) => v === null || Number.isNaN(v))) { err.textContent = 'A number field is empty or not a number.'; return; }
    let sample = null;
    try { sample = sampleBody($('#sample-body').value); } catch (e) { err.textContent = 'The sample request is not valid JSON: ' + e.message; return; }
    try {
      const p = await api('/admin/console/settings/preview', { method: 'POST', body: sample ? { changes, sample } : { changes } });
      state.preview = { changes, base_hash: p.base_hash };
      const rows = p.changes.map((c) => [c.label, fmtVal(c.from, c.unit), fmtVal(c.to, c.unit), el('code', { text: c.key })]);
      box.append(el('div', { class: 'card', id: 'preview-card' }, [
        el('h2', { id: 'preview-h', tabindex: '-1', text: 'Preview — nothing has been changed yet' }),
        table('Changes that would be applied', [{ label: 'Setting' }, { label: 'Now' }, { label: 'After' }, { label: 'Key in config.yaml' }], rows, { stack: true }),
        p.effects.length ? el('div', {}, [el('h3', { text: 'What will be different' }), list(p.effects)]) : null,
        el('p', {}, [el('strong', { text: 'Takes effect: ' }), p.applies + '. The previous config.yaml is saved as a backup first.']),
        p.sample ? sampleView(p.sample) : null,
        p.valid ? null : el('p', { class: 'notice bad', role: 'alert', text: 'The resulting configuration would not be valid: ' + p.problem }),
        p.blockers.length ? el('div', { class: 'notice warn' }, list(p.blockers)) : null,
        el('div', { class: 'btn-row' }, [
          el('button', { type: 'button', class: 'primary', id: 'apply', text: 'Apply ' + p.changes.length + ' change' + (p.changes.length === 1 ? '' : 's'), disabled: !p.can_apply, on: { click: applySettings } }),
          el('button', { type: 'button', text: 'Cancel', on: { click: dropPreview } }),
        ]),
      ]));
      $('#preview-h').focus();
    } catch (e) {
      if (e.status === 401 || e.status === 403) return;
      const fields = e.body && e.body.fields;
      err.textContent = e.message + (fields ? ' ' + Object.entries(fields).map(([k, v]) => k + ' ' + v).join('; ') : '');
    }
  }
  function sampleSide(title, r) {
    return el('div', {}, [
      el('h4', { text: title }),
      el('p', {}, [r.chosen ? el('code', { text: r.chosen }) : 'No deployment', ' ', pill(r.class === 'dry_run' ? 'would be routed' : 'would be refused', r.class === 'dry_run' ? 'ok' : 'warn')]),
      el('p', { class: 'muted small', text: 'Task ' + (r.task || 'not determined') + ' · profile ' + (r.profile || dash) + ' · ' + r.candidates.length + ' eligible, ' + r.excluded + ' not eligible' }),
      list(r.why),
      r.candidates.length ? el('p', { class: 'small', text: 'Scores: ' + r.candidates.map((c) => c.deployment + ' ' + (c.score === null ? dash : c.score.toFixed(3)) + ' (quality ' + c.quality + ', ' + c.kind + ')').join('; ') }) : null,
      el('details', {}, [el('summary', { text: 'Recorded reasons' }), list(r.reasons)]),
    ]);
  }
  function sampleView(sm) {
    if (!sm.available) return el('div', {}, [el('h3', { text: 'Sample request' }), el('p', { class: 'notice warn', text: sm.why })]);
    const diffs = Array.from(new Set(sm.current.differences.concat(sm.proposed.differences)));
    return el('div', { id: 'sample-result' }, [
      el('h3', { text: 'Sample request: now and after' }),
      el('p', {}, [pill(sm.changed ? 'different deployment' : 'same deployment', sm.changed ? 'warn' : 'ok'), ' ', el('strong', { text: sm.summary })]),
      el('div', { class: 'compare' }, [sampleSide('Running settings', sm.current), sampleSide('Proposed settings', sm.proposed)]),
      el('p', { class: 'muted small', text: sm.note }),
      diffs.length ? el('div', { class: 'muted small' }, [el('p', { text: 'A live request would also do the following, so its decision may differ:' }), list(diffs)]) : null,
    ]);
  }
  async function applySettings() {
    if (!state.preview) return;
    $('#apply').disabled = true;
    try {
      const r = await api('/admin/console/settings/apply', { method: 'POST', body: { changes: state.preview.changes, base_hash: state.preview.base_hash, confirm: true } });
      state.preview = null;
      await loadSettings('Applied ' + r.applied.length + ' change' + (r.applied.length === 1 ? '' : 's') + '. New requests use the new values now; no restart is needed. Previous file saved as ' + r.backup + '.');
      say('Settings applied');
    } catch (e) {
      if (e.status === 401 || e.status === 403) return;
      dropPreview();
      // A conflict means the settings on this page are stale: reload them, and keep the reason in view.
      if (e.status === 409) { await loadSettings(e.message + ' Nothing was applied; the settings below are the current ones.', 'warn'); const m = $('#set-message'); if (m) m.focus(); } else $('#set-error').textContent = e.message;
    }
  }
  async function undoSettings() {
    try {
      const r = await api('/admin/console/settings/undo', { method: 'POST', body: { base_hash: state.settings.config_hash, history_id: state.settings.history[0].id, confirm: true } });
      await loadSettings('Undone: ' + r.applied.length + ' setting' + (r.applied.length === 1 ? '' : 's') + ' set back. Previous file saved as ' + r.backup + '.');
      say('Change undone');
    } catch (e) { if (e.status !== 401 && e.status !== 403) { clear($('#undo-box')).append(el('p', { class: 'notice bad', role: 'alert', text: e.message })); } }
  }

  // ---- start --------------------------------------------------------------
  if (key) enter(); else signOut('');
})();
