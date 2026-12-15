/**
 * LeadProof for Google Apps Script: pure logic (no Apps Script globals), so it can be unit-tested in Node.
 * Mirrors the Python engine: same opt-out hashing, same rule packs, same neutralisation.
 * Rule packs are an engineering summary, not legal advice.
 */
var LP = (function () {
  var FORMULA = ['=', '+', '-', '@', '\t', '\r'];
  var ROLES = ['info','contact','hello','sales','support','admin','office','team','enquiries','inquiries','help','marketing','hr','careers','jobs','billing','accounts','mail','press','media','service'];
  var EU_UK = 'AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE GB UK IS LI NO'.split(' ');
  var COUNTRY_PACK = { US: 'can-spam', CA: 'casl', IN: 'dpdp' };
  EU_UK.forEach(function (c) { COUNTRY_PACK[c] = 'gdpr'; });
  var RANK = { allow: 0, review: 1, block: 2 };
  var PACKS = {
    'strict':   { require_published_email: false, personal_email: 'review', require_opt_out_line: true, require_postal_address: true,  require_source_disclosure: true,  require_sender_identity: true, max_retention_days: 90 },
    'can-spam': { require_published_email: false, personal_email: 'allow',  require_opt_out_line: true, require_postal_address: true,  require_source_disclosure: false, require_sender_identity: true, max_retention_days: 180 },
    'casl':     { require_published_email: true,  personal_email: 'review', require_opt_out_line: true, require_postal_address: true,  require_source_disclosure: true,  require_sender_identity: true, max_retention_days: 90 },
    'gdpr':     { require_published_email: false, personal_email: 'review', require_opt_out_line: true, require_postal_address: false, require_source_disclosure: true,  require_sender_identity: true, max_retention_days: 90 },
    'dpdp':     { require_published_email: false, personal_email: 'review', require_opt_out_line: true, require_postal_address: false, require_source_disclosure: true,  require_sender_identity: true, max_retention_days: 90 }
  };
  var hasher = null;

  function setHasher(fn) { hasher = fn; }
  function sha256(s) { if (!hasher) throw new Error('hasher not set'); return hasher(s); }
  function normEmail(e) { return (e || '').toString().trim().toLowerCase(); }
  function validEmail(e) { return /^[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/.test(e || ''); }
  function domainOf(v) {
    v = (v || '').toString().trim().toLowerCase();
    if (!v) return '';
    if (v.indexOf('@') >= 0 && v.indexOf('/') < 0) v = v.split('@').pop();
    v = v.replace(/^[a-z][a-z0-9+.\-]*:\/\//, '').split(/[\/?#]/)[0].split(':')[0];
    return v.indexOf('www.') === 0 ? v.slice(4) : v;
  }
  function isRole(email) {
    var local = normEmail(email).split('@')[0];
    return ROLES.indexOf(local) >= 0 || ROLES.indexOf(local.split('+')[0]) >= 0;
  }
  function neutralize(v) {
    if (typeof v === 'string' && v.length && FORMULA.indexOf(v.charAt(0)) >= 0) return "'" + v;
    return v;
  }
  function unNeutralize(v) {
    if (typeof v === 'string' && v.charAt(0) === "'" && v.length > 1 && FORMULA.indexOf(v.charAt(1)) >= 0) return v.slice(1);
    return v;
  }
  function normWs(t) { return (t || '').replace(/\s+/g, ' ').trim(); }
  function quoteIn(q, text) { q = normWs(q).toLowerCase(); return q.length >= 12 && normWs(text).toLowerCase().indexOf(q) >= 0; }
  function optoutKey(kind, value) { return sha256(kind + ':' + (kind === 'email' ? normEmail(value) : domainOf(value))); }

  function decode(s) {
    return s.replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;|&apos;/g, "'")
      .replace(/&#(\d+);/g, function (m, n) { return String.fromCharCode(+n); });
  }
  function htmlToPage(html) {
    var title = ((/<title[^>]*>([\s\S]*?)<\/title>/i.exec(html) || [])[1] || '');
    var emails = [], m, re = /mailto:([^"'?\s>]+)/gi;
    while ((m = re.exec(html))) { var a = decode(m[1]).trim().toLowerCase(); if (validEmail(a) && emails.indexOf(a) < 0) emails.push(a); }
    var t = html.replace(/<(script|style|noscript|template|svg)[\s\S]*?<\/\1>/gi, ' ').replace(/<!--[\s\S]*?-->/g, ' ')
      .replace(/<\/?(p|div|br|li|h[1-6]|tr|section|article|blockquote)[^>]*>/gi, '\n').replace(/<[^>]+>/g, ' ');
    t = decode(t).replace(/[ \t\r\f\v]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
    (t.match(/[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}/g) || []).forEach(function (x) { x = x.toLowerCase(); if (emails.indexOf(x) < 0) emails.push(x); });
    return { title: normWs(decode(title)), text: t, emails: emails };
  }
  function sentences(text) {
    return (text || '').split(/(?<=[.!?])\s+|\n+/).map(normWs).filter(function (s) { return s.length >= 12; }).map(function (s) { return s.slice(0, 400); });
  }
  function kwRe(k) { return new RegExp('(?<![A-Za-z0-9_])' + normWs(k).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/ /g, '\\s+') + '(?![A-Za-z0-9_])', 'i'); }
  function keywordHit(hay, kws) { for (var i = 0; i < (kws || []).length; i++) if (kws[i] && kwRe(kws[i]).test(hay || '')) return kws[i]; return null; }
  function findSignals(text, signals, perSignal) {
    perSignal = perSignal || 2; var out = [], ss = sentences(text);
    signals.forEach(function (sig) {
      var pats = sig.keywords.map(kwRe), n = 0;
      for (var i = 0; i < ss.length && n < perSignal; i++) {
        if (pats.some(function (p) { return p.test(ss[i]); })) { out.push({ signal: sig.name, weight: sig.weight || 10, quote: ss[i] }); n++; }
      }
    });
    return out;
  }
  /** robots.txt: longest matching rule wins, Allow beats Disallow on a tie, 401/403 means disallow all (handled by caller). */
  function robotsAllows(txt, ua, path) {
    var groups = [], cur = null, lastWasUA = false;
    (txt || '').split(/\r?\n/).forEach(function (line) {
      line = line.replace(/#.*/, '').trim(); var i = line.indexOf(':'); if (i < 0) return;
      var k = line.slice(0, i).trim().toLowerCase(), v = line.slice(i + 1).trim();
      if (k === 'user-agent') { if (!lastWasUA) { cur = { agents: [], rules: [] }; groups.push(cur); } cur.agents.push(v.toLowerCase()); lastWasUA = true; }
      else if ((k === 'allow' || k === 'disallow') && cur) { lastWasUA = false; if (v) cur.rules.push({ allow: k === 'allow', path: v }); }
      else lastWasUA = false;
    });
    var mine = groups.filter(function (g) { return g.agents.some(function (a) { return a !== '*' && ua.toLowerCase().indexOf(a) >= 0; }); });
    if (!mine.length) mine = groups.filter(function (g) { return g.agents.indexOf('*') >= 0; });
    var best = null;
    mine.forEach(function (g) { g.rules.forEach(function (r) {
      var rx = new RegExp('^' + r.path.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\\\$$/, '$'));
      if (rx.test(path) && (!best || r.path.length > best.path.length || (r.path.length === best.path.length && r.allow))) best = r;
    }); });
    return !best || best.allow;
  }
  function effectiveRules(packIds, comp) {
    var eff = { require_published_email: false, personal_email: 'allow', require_opt_out_line: false, require_postal_address: false, require_source_disclosure: false, require_sender_identity: false, max_retention_days: 3650 };
    packIds.forEach(function (id) {
      var p = PACKS[id]; if (!p) throw new Error('Unknown rule pack ' + id);
      ['require_published_email','require_opt_out_line','require_postal_address','require_source_disclosure','require_sender_identity'].forEach(function (k) { eff[k] = eff[k] || p[k]; });
      if (RANK[p.personal_email] > RANK[eff.personal_email]) eff.personal_email = p.personal_email;
      eff.max_retention_days = Math.min(eff.max_retention_days, p.max_retention_days);
    });
    var cp = (comp && comp.personal_email) || 'review';
    if (RANK[cp] > RANK[eff.personal_email]) eff.personal_email = cp;
    eff.max_retention_days = Math.min(eff.max_retention_days, +(comp && comp.retention_days) || 90);
    return eff;
  }
  function packsFor(lead, comp) {
    var packs = ((comp && comp.packs) || 'strict').toString().split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    var c = (lead.country || (comp && comp.default_country) || '').toUpperCase();
    if (COUNTRY_PACK[c] && packs.indexOf(COUNTRY_PACK[c]) < 0) packs.push(COUNTRY_PACK[c]);
    return packs;
  }
  /** evidence: [{verified, terms_status}], isOptedOut(lead) -> bool, nowMs for retention, isContacted(lead) -> bool (optional). */
  function gate(lead, evidence, isOptedOut, comp, nowMs, isContacted) {
    var reasons = [], rules = effectiveRules(packsFor(lead, comp), comp);
    var fail = function (rule, detail) { reasons.push({ rule: rule, detail: detail }); };
    if (isOptedOut(lead) || lead.status === 'suppressed') fail('opt_out', 'on the opt-out ledger');
    if (lead.email && lead.status !== 'contacted' && isContacted && isContacted(lead)) fail('already_contacted', 'this address was already emailed (kept in the already-contacted ledger, which a reset does not clear)');
    var good = evidence.filter(function (e) { return String(e.verified) === '1' || e.verified === true; });
    if (!good.length && !(String(lead.manual_use) === '1' && (lead.manual_use_email || '') === (lead.email || ''))) fail('evidence', 'no verified quote with a source URL');
    if (good.some(function (e) { return e.terms_status === 'terms-violating'; }) && String(comp.allow_terms_violating_sources) !== 'true') fail('source_terms', 'evidence came from a source marked as breaching its terms');
    if (lead.email && (lead.mail_dns === 'nxdomain' || lead.mail_dns === 'no_mail')) fail('email_domain', lead.mail_dns === 'nxdomain' ? 'domain does not exist: email will bounce' : 'the domain has no mail server: email will bounce');
    if (lead.email) {
      if (lead.email_origin === 'guess') fail('guessed_email', 'guessed addresses never pass');
      else if (lead.email_origin === 'none' || !lead.email_origin) fail('email_origin', 'address has no recorded origin');
      if (rules.require_published_email && lead.email_origin !== 'published') fail('published_email', 'this pack accepts only publicly published addresses');
      if (!isRole(lead.email)) {
        if (rules.personal_email === 'block') fail('personal_email', 'named personal addresses are blocked');
        else if (rules.personal_email === 'review' && !(String(lead.reviewed) === '1' || lead.reviewed === true)) fail('personal_email', 'named personal address needs human review (approve it first)');
      }
    }
    var created = Date.parse(lead.created_at);
    if (!isNaN(created) && lead.status !== 'contacted' && ((nowMs || Date.now()) - created) / 86400000 > rules.max_retention_days) fail('retention', 'older than ' + rules.max_retention_days + ' days; purge or refresh');
    var ok = reasons.length === 0;
    return { passed: ok, channel: ok ? (lead.email ? 'email' : 'public-post') : '', reasons: reasons, rules: rules };
  }
  function scoreLead(lead, evidence, signals, icpKeywords) {
    var weights = {}; signals.forEach(function (s) { weights[s.name] = s.weight || 10; });
    var ev = evidence.filter(function (e) { return String(e.verified) === '1'; }), seen = {}, total = 0;
    ev.forEach(function (e) { var s = e.signal || 'evidence'; if (!seen[s]) { seen[s] = 1; total += +(weights[s] || 10); } });
    if (icpKeywords && icpKeywords.length && ev.length && keywordHit([lead.company, lead.notes].concat(ev.map(function (e) { return e.quote; })).join(' '), icpKeywords)) total += 10;
    if (lead.email && (lead.email_origin === 'published' || lead.email_origin === 'provided') && ev.length) total += 10;
    return Math.min(total, 100);
  }
  return { PACKS: PACKS, setHasher: setHasher, sha256: sha256, normEmail: normEmail, validEmail: validEmail, domainOf: domainOf, isRole: isRole,
    neutralize: neutralize, unNeutralize: unNeutralize, normWs: normWs, quoteIn: quoteIn, optoutKey: optoutKey, htmlToPage: htmlToPage,
    sentences: sentences, findSignals: findSignals, keywordHit: keywordHit, robotsAllows: robotsAllows, effectiveRules: effectiveRules,
    packsFor: packsFor, gate: gate, scoreLead: scoreLead };
})();
