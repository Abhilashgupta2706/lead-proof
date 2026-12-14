"""The Leads filters: score bands, contact kind and website, with a dead mail domain counting as no email. Runs the panel's own `facets` function in Node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
HTML = (Path(__file__).resolve().parents[1] / "src/leadproof/panel/index.html").read_text(encoding="utf-8")


def run(leads):
    m = re.search(r"const FREE_HOST=.*?\nconst facets=.*?\}\};", HTML, re.S)
    assert m, "facets helper not found"
    out = subprocess.run(["node", "-e", m.group(0) + f"\nconsole.log(JSON.stringify({json.dumps(leads)}.map(facets)))"], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_bands_contact_and_site():
    r = run([
        {"score": 72, "email": "a@x.example", "phone": "+91 1", "domain": "x.example"},
        {"score": 35, "email": "", "phone": "+91 2", "domain": ""},
        {"score": 25, "email": "b@y.example", "phone": "", "domain": "gmail.com"},
        {"score": 10, "email": "", "phone": "", "domain": "not a host"},
    ])
    assert r[0] == {"score": "best", "contact": "both", "site": "yes"}
    assert r[1] == {"score": "medium", "contact": "phone", "site": "no"}
    assert r[2] == {"score": "weak", "contact": "email", "site": "no"}           # a free-mail domain is not a website
    assert r[3] == {"score": "weak", "contact": "none", "site": "no"}


def test_a_dead_mail_domain_counts_as_no_email():
    r = run([{"score": 40, "email": "a@dead.example", "phone": "+91 1", "domain": "dead.example", "mail_dns": "nxdomain"},
             {"score": 40, "email": "a@dead.example", "phone": "", "domain": "dead.example", "mail_dns": "no_mail"}])
    assert [x["contact"] for x in r] == ["phone", "none"]
