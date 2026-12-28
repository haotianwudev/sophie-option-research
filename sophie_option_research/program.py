"""The research program as the viewer's Options tab shows it: its write-ups (pages of the user's wiki, one copy, read
there), the study records run by script (`<project>/studies/*.json`) and the strategy library
(`<project>/library/*.json`). Read-only; `register.py` writes the hub page, `tools.py` the library."""

from __future__ import annotations

import json
from pathlib import Path

from sophie_option_research.register import HUB

PAGE_PREFIX = HUB.rsplit("-", 1)[0] + "-"  # synthesis/spx-option-research-: the hub, conclusions, debates, ...
FIRST = ("conclusions", "program", "debates")  # reading order; any later page follows
HEAD = ("study", "line", "parent", "registered", "families", "status")  # shown in the record's first lines
SECTIONS = ("idea", "hypothesis", "kill_criteria", "verdict")  # first, in this order; the rest as recorded


def _load(path: Path) -> dict | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # one broken file must not hide the others
    return d if isinstance(d, dict) else None


def pages(store) -> list[dict]:
    if store is None:
        return []
    found = {p.removeprefix(PAGE_PREFIX): page for p, page in store.load_pages().items() if p.startswith(PAGE_PREFIX)}
    order = sorted(found, key=lambda k: (FIRST.index(k) if k in FIRST else len(FIRST), k))
    return [{"path": found[k].path, "name": k.replace("-", " ").capitalize(), "title": found[k].title,
             "summary": found[k].summary} for k in order]


def page(store, path: str) -> dict | None:
    """One of the program's pages; any other wiki page belongs to the Wiki tab."""
    p = store.get_page(path) if store is not None and path.startswith(PAGE_PREFIX) else None
    return {"path": p.path, "title": p.title, "body": p.body} if p else None


def studies(home: Path):
    """(id, record) of every study run by script, as <project>/<file name>."""
    for f in sorted((Path(home) / "projects").glob("*/studies/*.json")):
        d = _load(f)
        if d and d.get("study"):
            yield f"{f.parents[1].name}/{f.stem}", d


def library(home: Path) -> list[dict]:
    out = []
    for f in sorted((Path(home) / "projects").glob("*/library/*.json")):
        d = _load(f)
        if not d or not d.get("name"):
            continue
        ev = d.get("evaluation") or {}
        out.append({"project": f.parents[1].name, "name": d["name"], "status": d.get("status", ""),
                    "study": d.get("study", ""), "run_id": d.get("run_id", ""), "note": d.get("note", ""),
                    "sortino": ev.get("sortino"), "return_on_stress": ev.get("return_on_stress"),
                    "max_drawdown": ev.get("max_drawdown"), "dsr": ev.get("dsr"),
                    "gates_off": [k for k, v in (d.get("gates") or {}).items() if v is not True]})
    return sorted(out, key=lambda r: -(r["sortino"] if r["sortino"] is not None else float("-inf")))


def _text(value) -> str:
    if isinstance(value, dict):
        return "\n".join(f"- **{k}:** {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
                         for k, v in value.items())
    if isinstance(value, list):
        return "\n".join(f"- {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for v in value)
    return str(value)


def render(d: dict) -> str:
    """A script study's record as Markdown: every field it holds, sources last."""
    def cell(x):
        return " ".join(str(x or "").split()).replace("|", "/")

    head = [f"**{k.capitalize()}:** {', '.join(map(str, d[k])) if isinstance(d[k], list) else d[k]}"
            for k in HEAD[1:] if d.get(k)]
    out = [f"# {d['study']}", " · ".join(head)]
    keys = [k for k in SECTIONS if k in d] + [k for k in d if k not in (*HEAD, *SECTIONS, "sources")]
    for k in keys:
        if d[k] not in (None, "", [], {}):
            out += ["", f"## {k.replace('_', ' ').capitalize()}", _text(d[k])]
    if d.get("sources"):
        out += ["", "## Sources", "| source | where | claim | checked |", "|---|---|---|---|"]
        for s in d["sources"]:
            name = f"[[{s['slug']}]]" if s.get("slug") else "own idea"
            out.append(f"| {name} | {cell(s.get('where'))} | {cell(s.get('claim') or s.get('reason'))} | "
                       f"{'yes' if s.get('checked') else 'no'} |")
    return "\n".join(out) + "\n"
