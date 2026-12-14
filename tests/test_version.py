import json

import leadproof
from leadproof import cli


def test_build_info_has_version_and_source():
    i = leadproof.build_info()
    assert i["version"] == leadproof.__version__ and i["source"]
    assert len(i["short"]) in (0, 7) and leadproof.build_label().startswith("LeadProof " + leadproof.__version__)


def test_version_command_prints_the_build(capsys, tmp_path):
    assert cli.main(["-c", str(tmp_path), "version"]) == 0
    assert capsys.readouterr().out.startswith("LeadProof " + leadproof.__version__)
    assert cli.main(["-c", str(tmp_path), "version", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == leadproof.__version__


def test_package_summary_matches_the_new_behaviour():
    import pathlib
    t = (pathlib.Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert "or it is dropped" not in t and f'version = "{leadproof.__version__}"' in t
