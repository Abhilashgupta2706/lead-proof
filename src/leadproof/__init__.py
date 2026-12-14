"""LeadProof: evidence-first lead finder with a local compliance gate."""
from __future__ import annotations

__version__ = "0.5.1"
SCHEMA_VERSION = 1


def build_info() -> dict:
    """Which engine is actually running: version plus the git commit it was installed or checked out from.
    pip records the commit for `git+https` installs (direct_url.json); a source checkout is asked via git."""
    import json
    import subprocess
    from pathlib import Path
    commit, source = "", "unknown"
    try:
        from importlib import metadata
        raw = metadata.distribution("leadproof").read_text("direct_url.json")
        if raw:
            d = json.loads(raw)
            commit = (d.get("vcs_info") or {}).get("commit_id", "")
            source = "git install" if commit else ("editable install" if (d.get("dir_info") or {}).get("editable") else "local install")
    except Exception:
        pass
    if not commit:
        try:
            here = Path(__file__).resolve().parent
            out = subprocess.run(["git", "-C", str(here), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
            if out.returncode == 0:
                commit, source = out.stdout.strip(), "source checkout"
        except Exception:
            pass
    return {"version": __version__, "commit": commit, "short": commit[:7], "source": source}


def build_label() -> str:
    i = build_info()
    return f"LeadProof {i['version']}" + (f" ({i['short']}, {i['source']})" if i["short"] else f" ({i['source']})")
