"""The panel builds its DOM with a tiny helper `$`. A list of [dt, dd] pairs once reached it nested two levels deep and the
Active rules card printed "[object HTMLElement],..." instead of the rules. This runs the real helper from index.html in Node
against a minimal fake DOM and checks that nested lists become real child nodes."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

FAKE = r"""
class Node { }
class El extends Node {
  constructor(t){super();this.tag=t;this.kids=[];this.attrs={}}
  append(c){this.kids.push(c)}
  setAttribute(k,v){this.attrs[k]=v}
  addEventListener(){}
  get text(){return this.kids.map(k=>k.text!==undefined?k.text:String(k)).join('')}
}
class Text extends Node { constructor(s){super();this.text=s} }
const document={createElement:t=>new El(t),createTextNode:s=>new Text(s)};
%s
const pairs=[['a','1'],['b','2']].map(([k,v])=>[$('dt',{},k),$('dd',{},v)]);
const dl=$('dl',{},pairs);
console.log(JSON.stringify({kids:dl.kids.map(k=>k.tag),text:dl.text}));
"""


def test_nested_lists_become_nodes():
    html = (ROOT / "src/leadproof/panel/index.html").read_text(encoding="utf-8")
    m = re.search(r"^const \$=.*$", html, re.M)
    assert m, "helper `$` not found in panel/index.html"
    out = subprocess.run(["node", "-e", FAKE % m.group(0)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["kids"] == ["dt", "dd", "dt", "dd"]
    assert "[object" not in res["text"] and res["text"] == "a1b2"
