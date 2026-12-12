/* Sign-in for the static panel. Needs config.js (your OAuth client id) and the Google Identity Services script.
 * The access token lives only in memory. The sheet id is kept in localStorage on this device. */
(function () {
  var cfg = window.LP_CONFIG || {};
  var box = document.createElement('div');
  box.style.cssText = 'position:fixed;inset:0;z-index:100;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.55);padding:16px';
  box.innerHTML = '<form id="lpc" style="background:var(--surface);color:var(--text);border:1px solid var(--line);border-radius:14px;padding:20px;max-width:420px;width:100%;display:grid;gap:12px">' +
    '<h2 style="margin:0">Connect your Google Sheet</h2>' +
    '<p class="sub" style="margin:0">This page runs in your browser and reads your own sheet with your own OAuth client. Nothing is sent to anyone else.</p>' +
    '<label style="display:grid;gap:4px;font-size:.85rem">Spreadsheet ID<input id="lpsid" style="min-height:44px;padding:0 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--text)" autocomplete="off"></label>' +
    '<button class="btn primary" type="submit">Sign in with Google</button><p id="lperr" class="why" style="margin:0"></p></form>';
  document.body.appendChild(box);
  var inp = box.querySelector('#lpsid'), err = box.querySelector('#lperr');
  try { inp.value = localStorage.getItem('lp-sheet') || cfg.spreadsheet_id || ''; } catch (e) {}
  box.querySelector('form').addEventListener('submit', function (ev) {
    ev.preventDefault(); err.textContent = '';
    var sid = inp.value.trim().replace(/^.*\/d\//, '').replace(/\/.*$/, '');
    if (!sid) { err.textContent = 'Paste the spreadsheet ID or URL.'; return; }
    if (!cfg.client_id || !window.google || !google.accounts) { err.textContent = 'Missing client_id in config.js, or the Google sign-in script did not load.'; return; }
    google.accounts.oauth2.initTokenClient({ client_id: cfg.client_id, scope: 'https://www.googleapis.com/auth/drive.file', callback: function (r) {
      if (r.error) { err.textContent = 'Google said: ' + r.error; return; }
      try { localStorage.setItem('lp-sheet', sid); } catch (e) {}
      LPConnect(r.access_token, sid, cfg.compliance); box.remove();
      setTimeout(function () { var t = (r.expires_in || 3600) - 120; setTimeout(function () { var b = document.getElementById('banner'); b.textContent = 'Google sign-in is about to expire. Reload and connect again.'; b.classList.add('show'); }, t * 1000); }, 0);
    } }).requestAccessToken();
  });
})();
