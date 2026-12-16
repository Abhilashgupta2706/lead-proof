#!/usr/bin/env python3
"""Build Panel.html for Apps Script from the single panel source (src/leadproof/panel/index.html).

Only the data layer changes: fetch('/api/...') becomes google.script.run.route(...).
Run from the repo root:  python modes/google-apps-script/build.py
"""
import pathlib
import re
import sys

root = pathlib.Path(__file__).resolve().parents[2]
src = (root / "src/leadproof/panel/index.html").read_text(encoding="utf-8")
src = re.sub(r"/\*SEND-BEGIN\*/.*?/\*SEND-END\*/\n", "", src, flags=re.S)   # sending exists only in the local panel server
src = re.sub(r"/\*RUN-BEGIN\*/.*?/\*RUN-END\*/\n", "", src, flags=re.S)   # the Home, Replies and Advanced tabs run local commands: local panel only
pat = re.compile(r"const api=\(p,o=\{\}\)=>fetch\(.*?\n", re.S)
adapter = ("const api=(p,o={})=>new Promise((res,rej)=>{let b={};try{b=o.body?JSON.parse(o.body):{}}catch(e){}"
           "google.script.run.withSuccessHandler(res).withFailureHandler(e=>rej(new Error((e&&e.message)||String(e)))).route(p,o.method||'GET',b)});\n")
out, n = pat.subn(lambda m: adapter, src, count=1)
if n != 1:
    sys.exit("panel source changed: could not find the api() helper to replace")
(pathlib.Path(__file__).parent / "Panel.html").write_text(out, encoding="utf-8")
print("wrote modes/google-apps-script/Panel.html")
