import re
from pathlib import Path

from leadproof.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
SUBS = set(build_parser()._subparsers._group_actions[0].choices)


def test_skill_frontmatter_follows_the_spec():
    for d in sorted((ROOT / "skills").iterdir()):
        t = (d / "SKILL.md").read_text()
        fm = re.match(r"---\n(.*?)\n---\n", t, re.S).group(1)
        name = re.search(r"^name: (.+)$", fm, re.M).group(1)
        desc = re.search(r"^description: (.+)$", fm, re.M).group(1)
        assert name == d.name and re.fullmatch(r"[a-z0-9-]{1,64}", name)
        assert 20 < len(desc) <= 1024
        assert len(t.splitlines()) < 500


def test_skills_only_call_commands_that_exist():
    for f in (ROOT / "skills").glob("*/SKILL.md"):
        for m in re.finditer(r"`leadproof (?:--json )?([a-z]+)", f.read_text()):
            assert m.group(1) in SUBS, f"{f.parent.name} calls unknown command {m.group(1)}"
