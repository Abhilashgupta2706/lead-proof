#!/usr/bin/env python3
"""Build the static panel (GitHub Pages or Netlify) into modes/github-pages/dist/.

Single UI source: src/leadproof/panel/index.html. This swaps the data layer for the browser-side Sheets client
and copies Lib.gs (the shared gate) as lib.js. Set LEADPROOF_CLIENT_ID to bake your public OAuth client id in.
"""
import os
import pathlib
import re
import shutil
import sys

here = pathlib.Path(__file__).resolve().parent
root = here.parents[1]
dist = here / "dist"
dist.mkdir(exist_ok=True)
html = (root / "src/leadproof/panel/index.html").read_text(encoding="utf-8")
html = re.sub(r"/\*SEND-BEGIN\*/.*?/\*SEND-END\*/\n", "", html, flags=re.S)   # sending exists only in the local panel server
html = re.sub(r"/\*RUN-BEGIN\*/.*?/\*RUN-END\*/\n", "", html, flags=re.S)   # the Home, Replies and Advanced tabs run local commands: local panel only
pat = re.compile(r"const api=\(p,o=\{\}\)=>fetch\(.*?\n", re.S)
adapter = "const api=(p,o={})=>window.LPRoute(p,o.method||'GET',o.body?JSON.parse(o.body):{});\n"
html, n = pat.subn(lambda m: adapter, html, count=1)
if n != 1:
    sys.exit("panel source changed: could not find the api() helper to replace")
scripts = ('<script src="https://accounts.google.com/gsi/client" async defer></script>\n<script src="sha256.js"></script>\n'
           '<script src="lib.js"></script>\n<script src="config.js"></script>\n<script src="sheets-route.js"></script>\n')
html = html.replace("<script>\n'use strict';", scripts + "<script>\n'use strict';", 1)
html = html.replace("drawTabs();render();\n</script>", "drawTabs();render();\n</script>\n<script src=\"connect.js\"></script>", 1)
html = html.replace("default-src 'self'", "default-src 'self'")
(dist / "index.html").write_text(html, encoding="utf-8")
shutil.copy(root / "modes/google-apps-script/Lib.gs", dist / "lib.js")
for f in ("sheets-route.js", "connect.js", "sha256.js"):
    shutil.copy(here / "src" / f, dist / f)
cid = os.environ.get("LEADPROOF_CLIENT_ID", "")
cfg = (here / "src/config.example.js").read_text()
if cid:
    cfg = cfg.replace("YOUR-CLIENT-ID.apps.googleusercontent.com", cid)
elif (here / "config.js").exists():
    cfg = (here / "config.js").read_text()
(dist / "config.js").write_text(cfg, encoding="utf-8")
(dist / "_headers").write_text("/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: no-referrer\n  X-Robots-Tag: noindex, nofollow\n")
(dist / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
print("built", dist)
