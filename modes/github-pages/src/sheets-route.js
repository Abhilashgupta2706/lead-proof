/* Browser-side data layer for the GitHub Pages / Netlify panel (mode 3B).
 * Talks to YOUR Google Sheet with YOUR OAuth client, scope drive.file. No server of ours is involved.
 * Uses LP from lib.js (a copy of Lib.gs) so the gate here matches the runner. */
(function () {
  var API = 'https://sheets.googleapis.com/v4/spreadsheets/';
  var LEAD_COLS = ['id','email','email_origin','domain','company','name','role_title','url','country','phone','notes','source','segment','status','score','reviewed','created_at','updated_at','fields_updated'];
  var EVID_COLS = ['id','lead_id','signal','quote','source_url','fetched_at','snapshot_hash','verified','terms_status'];
  var OPT_COLS = ['key_hash','kind','added_at','source','note'];
  var state = { token: null, sheet: null, comp: { packs: 'strict', personal_email: 'review', retention_days: 90, default_country: '', allow_terms_violating_sources: 'false' } };
  var ready; var resolveReady; ready = new Promise(function (r) { resolveReady = r; });
  LP.setHasher(function (s) { return window.__sha256(s); });

  function colLetter(i) { var s = ''; i++; while (i > 0) { var m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); } return s; }
  function call(method, path, body) {
    return fetch(API + state.sheet + path, { method: method, headers: { Authorization: 'Bearer ' + state.token, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
      .then(function (r) { return r.json().then(function (j) { if (r.status === 401) throw new Error('Google sign-in expired. Reload and connect again.'); if (!r.ok) throw new Error((j.error && j.error.message) || ('Sheets API ' + r.status)); return j; }); });
  }
  function read(tab) {
    return call('GET', '/values/' + tab + '?valueRenderOption=UNFORMATTED_VALUE').then(function (d) {
      var v = d.values || []; if (v.length < 2) return [];
      var hdr = v[0].map(String);
      return v.slice(1).map(function (r, i) { var o = { _row: i + 2 }; hdr.forEach(function (h, k) { var x = r[k]; o[h] = typeof x === 'string' ? LP.unNeutralize(x) : (x == null ? '' : x); }); return o; });
    });
  }
  function setCells(tab, row, cols, vals) { // one row, several adjacent-or-not cells
    var data = cols.map(function (c, i) { return { range: tab + '!' + colLetter(LEAD_COLS.indexOf(c)) + row, values: [[vals[i]]] }; });
    return call('POST', '/values:batchUpdate', { valueInputOption: 'RAW', data: data });
  }
  function optoutSet() { return read('optouts').then(function (rows) { var o = {}; rows.forEach(function (r) { o[r.key_hash] = 1; }); return o; }); }
  function isOutFn(o) { return function (l) { return !!((l.email && (o[LP.optoutKey('email', l.email)] || o[LP.optoutKey('domain', l.email)])) || (l.domain && o[LP.optoutKey('domain', l.domain)])); }; }
  function now() { return new Date().toISOString().replace('Z', '000Z'); }

  window.LPRoute = function (path, method, body) {
    return ready.then(function () { return Promise.all([read('leads'), read('evidence'), optoutSet(), read('meta')]); }).then(function (all) {
      var leads = all[0], evid = all[1], out = all[2], meta = {}, isOut = isOutFn(all[2]);
      all[3].forEach(function (r) { meta[r.key] = String(r.value); });
      var evFor = function (l) { return evid.filter(function (e) { return e.lead_id === l.id; }); };
      if (path === '/api/leads') return leads.sort(function (a, b) { return (+b.score) - (+a.score); }).map(function (l) {
        var ev = evFor(l), g = LP.gate(l, ev, isOut, state.comp);
        return { id: l.id, email: l.email, domain: l.domain, company: l.company, name: l.name, country: l.country, segment: l.segment || '', status: l.status, score: +l.score,
          gate: { passed: g.passed, channel: g.channel, reasons: g.reasons }, evidence: ev.map(function (e) { return { quote: e.quote, source_url: e.source_url, verified: +e.verified }; }) };
      });
      if (path === '/api/report') {
        var last = meta.last_success || '', hours = last ? (Date.now() - Date.parse(last.replace('000Z', 'Z'))) / 3600000 : null, withEv = {}, blocked = {}, passed = 0;
        evid.forEach(function (e) { if (+e.verified === 1) withEv[e.lead_id] = 1; });
        leads.forEach(function (l) { var g = LP.gate(l, evFor(l), isOut, state.comp); if (g.passed) passed++; else g.reasons.forEach(function (r) { blocked[r.rule] = (blocked[r.rule] || 0) + 1; }); });
        var n = Object.keys(withEv).length;
        return { leads_total: leads.length, with_verified_evidence: n, evidenced_pct: leads.length ? Math.round(1000 * n / leads.length) / 10 : 0,
          contactable_email: leads.filter(function (l) { return l.email && (l.email_origin === 'published' || l.email_origin === 'provided'); }).length, passed_gate: passed, blocked_by_rule: blocked,
          approved: leads.filter(function (l) { return l.status === 'approved'; }).length, drafts_ready: 0, drafts_blocked: 0, optouts: Object.keys(out).length,
          last_success: last || null, hours_since_success: hours == null ? null : Math.round(hours * 10) / 10, stale: hours == null || hours > 48 };
      }
      if (path === '/api/optouts') return { count: Object.keys(out).length };
      if (path === '/api/rules') { var packs = LP.packsFor({ country: '' }, state.comp), r = LP.effectiveRules(packs, state.comp); r.packs = packs; return r; }
      if (path === '/api/optout' && method === 'POST') {
        var kind = body.kind === 'email' ? 'email' : 'domain', val = String(body.value || '').trim(); if (!val) throw new Error('need a value');
        var key = LP.optoutKey(kind, val);
        if (out[key]) return { ok: true };
        return call('POST', '/values/optouts!A1:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS', { values: [[key, kind, now(), 'panel', '']] }).then(function () {
          out[key] = 1; var io = isOutFn(out), jobs = [];
          leads.forEach(function (l) { if (io(l) && l.status !== 'suppressed') jobs.push(setCells('leads', l._row, ['status', 'updated_at'], ['suppressed', now()])); });
          return Promise.all(jobs).then(function () { return { ok: true }; });
        });
      }
      var m = /^\/api\/lead\/([0-9a-f]{6,32})\/(approve|reject)$/.exec(path);
      if (m && method === 'POST') {
        var lead = leads.filter(function (l) { return l.id.indexOf(m[1]) === 0; })[0]; if (!lead) throw new Error('no such lead');
        if (m[2] === 'reject') return setCells('leads', lead._row, ['status', 'updated_at'], ['rejected', now()]).then(function () { return { ok: true }; });
        lead.reviewed = 1; var g = LP.gate(lead, evFor(lead), isOut, state.comp);
        if (!g.passed) return setCells('leads', lead._row, ['reviewed'], ['1']).then(function () { throw new Error('reviewed, but the gate still blocks it: ' + g.reasons.map(function (x) { return x.rule; }).join(', ')); });
        return setCells('leads', lead._row, ['status', 'reviewed', 'updated_at'], ['approved', '1', now()]).then(function () { return { ok: true }; });
      }
      throw new Error('not found');
    });
  };
  window.LPConnect = function (token, sheet, comp) { state.token = token; state.sheet = sheet; if (comp) state.comp = comp; resolveReady(); };
})();
