"""Release 9: sources are checked against the wiki, and the idea register is written to the hub page."""

from __future__ import annotations

import json

from sophie_option_research import register


def _wiki(tmp_path):
    from sophie_code.extensions.wiki import WikiStore

    s = WikiStore(tmp_path / "w")
    s.write_page(path="options-vol/some-paper", title="A paper", body="## Overview\nx")
    s.write_page(path=register.HUB, title="Hub", body="## Overview\nx\n\n## Idea register\nnone\n\n## Strategy library\nEmpty.\n\n## Evidence\n- y\n")
    return s


def test_check_sources(tmp_path):
    s = _wiki(tmp_path)
    ok = [{"kind": "paper", "slug": "options-vol/some-paper", "where": "Table 1", "claim": "a number", "checked": False}]
    assert register.check_sources("An idea long enough to state.", ok, s, "L3") == []
    bad = register.check_sources("short", [{"kind": "paper", "slug": "options-vol/none", "claim": "c"},
                                           {"kind": "own", "reason": "x"}, {"kind": "blog"}], s, "L12")
    assert any("idea first" in e for e in bad) and any("no wiki page" in e for e in bad)
    assert any("reasoning" in e for e in bad) and any("kind is one of" in e for e in bad) and any("line is one" in e for e in bad)


def test_register_written_to_the_hub(tmp_path):
    s = _wiki(tmp_path)
    proj = tmp_path / "proj"
    (proj / "studies").mkdir(parents=True)
    (proj / "studies" / "s01.json").write_text(json.dumps({
        "study": "s01-baseline-map", "line": "L1", "families": ["short_put"], "idea": "Map the unconditional cells.",
        "sources": [{"kind": "paper", "slug": "options-vol/some-paper", "where": "T1", "claim": "c", "checked": True}],
        "status": "done", "verdict": "3 cells pass"}), encoding="utf-8")
    n = register.write_register(s, proj, library="| strategy | ... |")
    body = s.get_page(register.HUB).body
    assert n == 1 and "s01-baseline-map" in body and "[[options-vol/some-paper]] (T1; checked)" in body
    assert "| strategy | ... |" in body and "## Evidence" in body and "none" not in body.split("## Idea register")[1][:30]
