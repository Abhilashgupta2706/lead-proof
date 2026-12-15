/**
 * LeadProof, Google-only mode (3A). Runs inside YOUR Google account: a Sheet, this script, and a private web page.
 * Nothing is hosted by anyone else. See docs/modes/google-apps-script.md.
 *
 * Limits you should know about (Gmail accounts): about 6 minutes per run, 90 minutes a day of trigger time,
 * 20,000 URL fetches a day. No headless browser, so pages built by JavaScript are not readable.
 * Rule packs are an engineering summary, not legal advice.
 */
var SCHEMA_VERSION = 1;
var UA = 'LeadProof-AppsScript/0.1 (+https://github.com/Abhilashgupta2706/lead-proof)';
var LEAD_COLS = ['id','email','email_origin','domain','company','name','role_title','url','country','phone','notes','source','segment','status','score','reviewed','created_at','updated_at','fields_updated'];
var EVID_COLS = ['id','lead_id','signal','quote','source_url','fetched_at','snapshot_hash','verified','terms_status'];
var OPT_COLS = ['key_hash','kind','added_at','source','note'];
var TASK_COLS = ['url','type','state','attempts','error'];
var TABS = { leads: LEAD_COLS, evidence: EVID_COLS, optouts: OPT_COLS, tasks: TASK_COLS, meta: ['key','value'], config: ['key','value'], signals: ['name','keywords (comma separated)','weight'], sources: ['type','url or query'] };
var DEFAULT_CONFIG = [
  ['offer.sender_name',''],['offer.sender_company',''],['offer.postal_address',''],['offer.description',''],
  ['icp.keywords',''],['icp.exclude_keywords',''],['compliance.packs','strict'],['compliance.personal_email','review'],
  ['compliance.retention_days','90'],['compliance.default_country',''],['compliance.allow_terms_violating_sources','false'],
  ['budget.max_pages_per_run','40'],['budget.max_new_leads_per_run','100'],['budget.request_delay_seconds','2']
];

function onOpen() {
  SpreadsheetApp.getUi().createMenu('LeadProof')
    .addItem('1. Set up tabs', 'setup').addItem('2. Run now', 'runBatch')
    .addItem('3. Run every hour', 'installTrigger').addItem('Stop scheduled runs', 'removeTriggers').addToUi();
}
function initLib_() {
  LP.setHasher(function (s) {
    return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, s, Utilities.Charset.UTF_8)
      .map(function (b) { return ((b < 0 ? b + 256 : b)).toString(16).padStart(2, '0'); }).join('');
  });
}
function ss_() { return SpreadsheetApp.getActiveSpreadsheet(); }
function tab_(name) {
  var s = ss_().getSheetByName(name);
  if (!s) { s = ss_().insertSheet(name); s.getRange(1, 1, 1, TABS[name].length).setValues([TABS[name]]).setFontWeight('bold'); s.setFrozenRows(1); }
  return s;
}
function setup() {
  Object.keys(TABS).forEach(function (n) { var s = tab_(n); s.getRange(2, 1, Math.max(s.getMaxRows() - 1, 1), TABS[n].length).setNumberFormat('@'); });
  var c = tab_('config'); if (c.getLastRow() < 2) c.getRange(2, 1, DEFAULT_CONFIG.length, 2).setValues(DEFAULT_CONFIG);
  var g = tab_('signals'); if (g.getLastRow() < 2) g.getRange(2, 1, 1, 3).setValues([['example-signal', 'our website is slow, looking for a web developer', '30']]);
  var so = tab_('sources'); if (so.getLastRow() < 2) so.getRange(2, 1, 1, 2).setValues([['web', 'https://example.com/about']]);
  var m = tab_('meta'); if (m.getLastRow() < 2) m.getRange(2, 1, 2, 2).setValues([['schema_version', String(SCHEMA_VERSION)], ['warning', 'CONTAINS PERSONAL DATA']]);
  SpreadsheetApp.getUi().alert('Tabs are ready. Fill in config, signals and sources, then choose LeadProof > Run now.');
}

// ---- storage: whole tabs are read into memory, changed, and written back (fine for thousands of rows)
function read_(name) {
  var s = tab_(name), v = s.getDataRange().getValues(); if (v.length < 2) return [];
  var hdr = v[0].map(String);
  return v.slice(1).filter(function (r) { return r.some(function (x) { return x !== ''; }); })
    .map(function (r) { var o = {}; hdr.forEach(function (h, i) { o[h] = typeof r[i] === 'string' ? LP.unNeutralize(r[i]) : (r[i] == null ? '' : r[i]); }); return o; });
}
function write_(name, cols, rows) {
  var s = tab_(name); var last = s.getLastRow();
  if (last > 1) s.getRange(2, 1, last - 1, s.getMaxColumns()).clearContent();
  if (!rows.length) return;
  var data = rows.map(function (o) { return cols.map(function (c) { var v = o[c]; return v == null ? '' : (typeof v === 'string' ? LP.neutralize(v).slice(0, 49000) : String(v)); }); });
  var r = s.getRange(2, 1, data.length, cols.length); r.setNumberFormat('@'); r.setValues(data);
}
function kv_(name) { var o = {}; read_(name).forEach(function (r) { o[r.key] = String(r.value); }); return o; }
function setMeta_(k, v) { var rows = read_('meta').filter(function (r) { return r.key !== k; }); rows.push({ key: k, value: v }); write_('meta', ['key', 'value'], rows); }
function list_(s) { return (s || '').split(',').map(function (x) { return x.trim(); }).filter(Boolean); }
function now_() { return new Date().toISOString().replace('Z', '000Z'); }
function uuid_() { return Utilities.getUuid().replace(/-/g, ''); }

function loadCfg_() {
  var c = kv_('config');
  var signals = read_('signals').map(function (r) { return { name: r.name, keywords: list_(r['keywords (comma separated)']), weight: +r.weight || 10 }; }).filter(function (s) { return s.name && s.keywords.length; });
  return {
    offer: { sender_name: c['offer.sender_name'], sender_company: c['offer.sender_company'], postal_address: c['offer.postal_address'] },
    icp: { keywords: list_(c['icp.keywords']), exclude: list_(c['icp.exclude_keywords']) },
    comp: { packs: c['compliance.packs'] || 'strict', personal_email: c['compliance.personal_email'] || 'review', retention_days: +c['compliance.retention_days'] || 90,
            default_country: c['compliance.default_country'] || '', allow_terms_violating_sources: c['compliance.allow_terms_violating_sources'] || 'false' },
    cap: +c['budget.max_pages_per_run'] || 40, maxNew: +c['budget.max_new_leads_per_run'] || 100, delay: +c['budget.request_delay_seconds'] || 2,
    signals: signals, sources: read_('sources')
  };
}

// ---- fetching with robots.txt
function get_(url, state) {
  var m = /^(https?:\/\/[^\/]+)(\/[^?#]*)?/.exec(url); if (!m) throw new Error('only http and https');
  var origin = m[1], path = (m[2] || '/') + (url.indexOf('?') > 0 ? url.slice(url.indexOf('?')).split('#')[0] : '');
  if (!state.robots[origin]) {
    var rr = UrlFetchApp.fetch(origin + '/robots.txt', { muteHttpExceptions: true, headers: { 'User-Agent': UA } });
    var code = rr.getResponseCode();
    if (code === 429 || code >= 500) state.robots[origin] = { err: 'could not check crawl rules: HTTP ' + code };   // asked once per run
    else state.robots[origin] = code === 200 ? { txt: rr.getContentText(), all: false } : { txt: '', all: code === 401 || code === 403 };
  }
  var rb = state.robots[origin];
  if (rb.err) throw new Error(rb.err);
  if (rb.all || !LP.robotsAllows(rb.txt, 'leadproof', path)) { var e = new Error('robots.txt disallows ' + url); e.blocked = true; throw e; }
  var last = state.last[origin]; if (last) { var gap = state.delay * 1000 - (Date.now() - last); if (gap > 0) Utilities.sleep(gap); }
  state.last[origin] = Date.now();
  var r = UrlFetchApp.fetch(url, { muteHttpExceptions: true, followRedirects: true, headers: { 'User-Agent': UA } });
  if (r.getResponseCode() >= 400) throw new Error('HTTP ' + r.getResponseCode());
  var ct = (r.getHeaders()['Content-Type'] || '').toLowerCase(); if (ct && !/^(text\/|application\/(xhtml|xml|json|rss|atom))/.test(ct)) { var b = new Error('non-text content'); b.blocked = true; throw b; }
  return r.getContentText();
}

/** Main entry. Safe to run on a timer: resumable, locked, stops before the 6 minute limit. */
function runBatch() {
  initLib_();
  var lock = LockService.getScriptLock(); if (!lock.tryLock(5000)) return;
  var started = Date.now(), stats = { pages: 0, new_leads: 0, evidence_added: 0, dropped_no_evidence: 0, excluded: 0, off_icp: 0, opted_out_skipped: 0, blocked: 0, errors: 0 };
  try {
    var cfg = loadCfg_(), leads = read_('leads'), evid = read_('evidence'), tasks = read_('tasks');
    var optouts = {}; read_('optouts').forEach(function (o) { optouts[o.key_hash] = 1; });
    var isOut = function (l) { return !!((l.email && (optouts[LP.optoutKey('email', l.email)] || optouts[LP.optoutKey('domain', l.email)])) || (l.domain && optouts[LP.optoutKey('domain', l.domain)])); };
    var known = {}; tasks.forEach(function (t) { known[t.url] = 1; });
    cfg.sources.forEach(function (s) {
      var key = s.type === 'hn' ? 'hn:' + s['url or query'] : s['url or query'];
      if (key && !known[key] && ['web', 'feed', 'hn'].indexOf(s.type) >= 0) { tasks.push({ url: key, type: s.type, state: 'pending', attempts: 0, error: '' }); known[key] = 1; }
    });
    var state = { robots: {}, last: {}, delay: cfg.delay };
    for (var i = 0; i < tasks.length && stats.pages < cfg.cap && Date.now() - started < 270000; i++) {
      var t = tasks[i]; if (t.state !== 'pending' || +t.attempts >= 3) continue;
      stats.pages++;
      try {
        var cands = fetchCandidates_(t, state);
        cands.forEach(function (c) { ingest_(c, cfg, leads, evid, stats, isOut); });
        t.state = 'done';
      } catch (e) {
        t.attempts = +t.attempts + 1; t.error = String(e.message || e).slice(0, 200);
        if (e.blocked) { t.state = 'blocked'; stats.blocked++; } else stats.errors++;
      }
    }
    leads.forEach(function (l) {
      var ev = evid.filter(function (e) { return e.lead_id === l.id; });
      l.score = LP.scoreLead(l, ev, cfg.signals, cfg.icp.keywords);
      if (isOut(l)) l.status = 'suppressed';
      else if (l.status === 'new' && ev.length) l.status = 'evidenced';
      var g = LP.gate(l, ev, isOut, cfg.comp);
      if (g.passed && (l.status === 'evidenced')) l.status = 'gated';
      if (!g.passed && l.status === 'gated') l.status = 'evidenced';
    });
    write_('leads', LEAD_COLS, leads); write_('evidence', EVID_COLS, evid); write_('tasks', TASK_COLS, tasks);
    setMeta_('last_success', now_()); setMeta_('last_run_stats', JSON.stringify(stats));
  } finally { lock.releaseLock(); }
  return stats;
}

function fetchCandidates_(t, state) {
  if (t.type === 'hn') {
    var q = t.url.slice(3), body = JSON.parse(UrlFetchApp.fetch('https://hn.algolia.com/api/v1/search_by_date?tags=comment&hitsPerPage=20&query=' + encodeURIComponent(q), { muteHttpExceptions: true }).getContentText() || '{}');
    return (body.hits || []).map(function (h) { return { source: 'hn', url: 'https://news.ycombinator.com/item?id=' + h.objectID, text: LP.htmlToPage(h.comment_text || '').text, title: h.story_title || '', name: h.author || '', company: '', email: '', domain: '', terms: 'official-api' }; });
  }
  var raw = get_(t.url, state);
  if (t.type === 'feed') {
    var out = [], re = /<(item|entry)[\s>][\s\S]*?<\/\1>/gi, m;
    while ((m = re.exec(raw))) {
      var it = m[0], g = function (n) { var x = new RegExp('<' + n + '[^>]*>([\\s\\S]*?)</' + n + '>', 'i').exec(it); return x ? LP.normWs(LP.htmlToPage(x[1].replace(/<!\[CDATA\[|\]\]>/g, '')).text) : ''; };
      var link = g('link') || ((/<link[^>]*href="([^"]+)"/i.exec(it) || [])[1] || '');
      out.push({ source: 'feed', url: link, text: g('title') + '. ' + (g('description') || g('summary') || g('content')), title: g('title'), company: '', name: '', email: '', domain: LP.domainOf(link), terms: 'public-feed' });
    }
    return out;
  }
  var pg = LP.htmlToPage(raw), host = LP.domainOf(t.url);
  var own = pg.emails.filter(function (e) { var d = LP.domainOf(e); return d === host || d.slice(-(host.length + 1)) === '.' + host; });
  var title = pg.title, parts = title.split(/ [|\-–—] /); var company = (parts.length > 1 ? parts[parts.length - 1] : title) || host;
  return [{ source: 'web', url: t.url, text: pg.text, title: pg.title, company: company, name: '', email: own[0] || '', domain: host, terms: 'public-pages' }];
}

function ingest_(c, cfg, leads, evid, stats, isOut) {
  var hay = [c.text, c.title, c.company, c.domain].join(' ');
  if (LP.keywordHit(hay, cfg.icp.exclude)) { stats.excluded++; return; }
  if (cfg.icp.keywords.length && !LP.keywordHit(hay, cfg.icp.keywords)) { stats.off_icp++; return; }
  var found = c.text ? LP.findSignals(c.text, cfg.signals) : [];
  if (!found.length) { stats.dropped_no_evidence++; return; }
  var email = LP.normEmail(c.email), domain = c.domain || LP.domainOf(c.url || email);
  if (isOut({ email: email, domain: domain })) { stats.opted_out_skipped++; return; }
  var lead = null;
  leads.forEach(function (l) { if (!lead && ((email && l.email === email) || (!email && !l.email && domain && l.domain === domain && !c.name))) lead = l; });
  if (!lead && email) leads.forEach(function (l) { if (!lead && !l.email && l.domain === domain) { lead = l; l.email = email; l.email_origin = 'published'; l.updated_at = now_(); } });
  if (!lead) {
    if (stats.new_leads >= cfg.maxNew) return;
    var ts = now_();
    lead = { id: uuid_(), email: email, email_origin: email ? 'published' : 'none', domain: domain, company: c.company, name: c.name, role_title: '', url: c.url, country: cfg.comp.default_country, phone: '', notes: '',
             source: c.source, status: 'new', score: 0, reviewed: 0, created_at: ts, updated_at: ts, fields_updated: '{}' };
    var fu = {}; ['email', 'domain', 'company', 'name', 'url', 'country'].forEach(function (k) { if (lead[k]) fu[k] = ts; }); lead.fields_updated = JSON.stringify(fu);
    leads.push(lead); stats.new_leads++;
  }
  var h = LP.sha256(c.text);
  found.forEach(function (f) {
    if (evid.some(function (e) { return e.lead_id === lead.id && e.snapshot_hash === h && e.quote === f.quote; })) return;
    evid.push({ id: uuid_(), lead_id: lead.id, signal: f.signal, quote: f.quote, source_url: c.url, fetched_at: now_(), snapshot_hash: h, verified: LP.quoteIn(f.quote, c.text) ? 1 : 0, terms_status: c.terms });
    stats.evidence_added++;
  });
}

// ---- triggers
function installTrigger() { removeTriggers(); ScriptApp.newTrigger('runBatch').timeBased().everyHours(1).create(); SpreadsheetApp.getUi().alert('LeadProof will run every hour. Check meta > last_success, or the red banner in the panel.'); }
function removeTriggers() { ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'runBatch') ScriptApp.deleteTrigger(t); }); }

// ---- panel (a private web page; deploy as "Execute as me", access "Only myself")
function doGet() {
  return HtmlService.createHtmlOutputFromFile('Panel').setTitle('LeadProof').addMetaTag('viewport', 'width=device-width, initial-scale=1').setXFrameOptionsMode(HtmlService.XFrameOptionsMode.DEFAULT);
}
function route(path, method, body) {
  initLib_();
  var cfg = loadCfg_();
  var optouts = {}; read_('optouts').forEach(function (o) { optouts[o.key_hash] = 1; });
  var isOut = function (l) { return !!((l.email && (optouts[LP.optoutKey('email', l.email)] || optouts[LP.optoutKey('domain', l.email)])) || (l.domain && optouts[LP.optoutKey('domain', l.domain)])); };
  if (path === '/api/leads') {
    var evid = read_('evidence');
    return read_('leads').sort(function (a, b) { return (+b.score) - (+a.score); }).map(function (l) {
      var ev = evid.filter(function (e) { return e.lead_id === l.id; }), g = LP.gate(l, ev, isOut, cfg.comp);
      return { id: l.id, email: l.email, domain: l.domain, company: l.company, name: l.name, country: l.country, segment: l.segment || '', status: l.status, score: +l.score,
               gate: { passed: g.passed, channel: g.channel, reasons: g.reasons }, evidence: ev.map(function (e) { return { quote: e.quote, source_url: e.source_url, verified: +e.verified }; }) };
    });
  }
  if (path === '/api/report') {
    var meta = kv_('meta'), ls = read_('leads'), ev2 = read_('evidence'), last = meta.last_success || '';
    var hours = last ? (Date.now() - Date.parse(last.replace('000Z', 'Z'))) / 3600000 : null;
    var withEv = {}; ev2.forEach(function (e) { if (+e.verified === 1) withEv[e.lead_id] = 1; });
    var passed = 0, blocked = {}; ls.forEach(function (l) { var g = LP.gate(l, ev2.filter(function (e) { return e.lead_id === l.id; }), isOut, cfg.comp); if (g.passed) passed++; else g.reasons.forEach(function (r) { blocked[r.rule] = (blocked[r.rule] || 0) + 1; }); });
    var n = Object.keys(withEv).length;
    return { leads_total: ls.length, with_verified_evidence: n, evidenced_pct: ls.length ? Math.round(1000 * n / ls.length) / 10 : 0,
             contactable_email: ls.filter(function (l) { return l.email && (l.email_origin === 'published' || l.email_origin === 'provided'); }).length, passed_gate: passed, blocked_by_rule: blocked,
             approved: ls.filter(function (l) { return l.status === 'approved'; }).length, drafts_ready: 0, drafts_blocked: 0, optouts: Object.keys(optouts).length,
             last_success: last || null, hours_since_success: hours == null ? null : Math.round(hours * 10) / 10, stale: hours == null || hours > 48 };
  }
  if (path === '/api/optouts') return { count: Object.keys(optouts).length };
  if (path === '/api/rules') { var r = LP.effectiveRules(LP.packsFor({ country: '' }, cfg.comp), cfg.comp); r.packs = LP.packsFor({ country: '' }, cfg.comp); return r; }
  if (path === '/api/optout' && method === 'POST') {
    var kind = body.kind === 'email' ? 'email' : 'domain', val = String(body.value || '').trim(); if (!val) throw new Error('need a value');
    var rows = read_('optouts'), key = LP.optoutKey(kind, val);
    if (!rows.some(function (o) { return o.key_hash === key; })) rows.push({ key_hash: key, kind: kind, added_at: now_(), source: 'panel', note: '' });
    write_('optouts', OPT_COLS, rows); optouts[key] = 1;
    var all = read_('leads'); all.forEach(function (l) { if (isOut(l)) l.status = 'suppressed'; }); write_('leads', LEAD_COLS, all);
    return { ok: true };
  }
  var m = /^\/api\/lead\/([0-9a-f]{6,32})\/(approve|reject)$/.exec(path);
  if (m && method === 'POST') {
    var all2 = read_('leads'), lead = all2.filter(function (l) { return l.id.indexOf(m[1]) === 0; })[0]; if (!lead) throw new Error('no such lead');
    if (m[2] === 'reject') { lead.status = 'rejected'; write_('leads', LEAD_COLS, all2); return { ok: true }; }
    lead.reviewed = 1; var g2 = LP.gate(lead, read_('evidence').filter(function (e) { return e.lead_id === lead.id; }), isOut, cfg.comp);
    if (!g2.passed) { write_('leads', LEAD_COLS, all2); throw new Error('reviewed, but the gate still blocks it: ' + g2.reasons.map(function (x) { return x.rule; }).join(', ')); }
    lead.status = 'approved'; lead.updated_at = now_(); write_('leads', LEAD_COLS, all2); return { ok: true };
  }
  throw new Error('not found');
}
