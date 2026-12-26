"""Ideas and sources on every study, and the program's idea register (plan release 9).

A study records, before it runs, its `idea` (the angle in a sentence or two), its `family` and study `line` (L1-L9), and
its `sources`: [{"kind": "paper" | "book" | "own", "slug": <wiki page>, "where": "Table 4.3" / "p. 229",
"claim": the number or rule tested, "checked": true | false}]. A paper or book source must name an existing page in the
user's wiki; "own" needs a `reason`. `check_sources` enforces it; `render_register` writes the register table from every
study record of a project: `<project>/strategies/*/strategy.json` (option_study) and `<project>/studies/*.json`
(program studies run by script), and `write_register` puts it on the quant-wiki hub page.
"""

from __future__ import annotations

import json
from pathlib import Path

KINDS = ("paper", "book", "own")
LINES = tuple(f"L{i}" for i in range(1, 10))
HUB = "synthesis/spx-option-research-program"


def wiki_store(settings):
    from sophie_code.extensions.wiki import WikiStore

    root = getattr(settings, "wiki_dir", None)
    return WikiStore(Path(root)) if root else None


def check_sources(idea: str, sources, store=None, line: str = "") -> list[str]:
    """Problems with a study's idea and sources (empty: fine). `store`: the user's WikiStore, to check page slugs."""
    errors = []
    if len((idea or "").strip()) < 20:
        errors.append("write the idea first: the angle being tested, in a sentence or two")
    if line and line not in LINES:
        errors.append(f"line is one of {', '.join(LINES)} (the program's study lines)")
    if not sources:
        errors.append('sources are required: [{"kind": "paper", "slug": "options-vol/...", "where": "Table 2", '
                      '"claim": "...", "checked": false}], or kind "own" with a reason')
        return errors
    for i, s in enumerate(sources):
        if not isinstance(s, dict) or s.get("kind") not in KINDS:
            errors.append(f"source {i + 1}: kind is one of {', '.join(KINDS)}")
            continue
        if s["kind"] == "own":
            if len(str(s.get("reason", "")).strip()) < 15:
                errors.append(f"source {i + 1}: an own idea needs its reasoning in `reason`")
            continue
        if not s.get("slug") or not s.get("claim"):
            errors.append(f"source {i + 1}: a {s['kind']} source needs `slug` (its wiki page) and `claim`")
            continue
        if store is not None and store.get_page(str(s["slug"])) is None:
            errors.append(f"source {i + 1}: no wiki page {s['slug']!r}")
    return errors


def records(project_dir: Path) -> list[dict]:
    out = []
    for f in sorted(project_dir.glob("strategies/*/strategy.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        out.append({"study": d.get("name"), "line": d.get("line", ""), "family": d.get("family", ""),
                    "idea": d.get("idea") or d.get("hypothesis", ""), "sources": d.get("sources", []),
                    "status": d.get("status", ""), "verdict": (d.get("holdout") or {}).get("verdict", ""),
                    "parent": d.get("parent", "")})
    for f in sorted(project_dir.glob("studies/*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        out.append({"study": d.get("study"), "line": d.get("line", ""), "family": ", ".join(d.get("families", []))
                    if isinstance(d.get("families"), list) else d.get("family", ""), "idea": d.get("idea", ""),
                    "sources": d.get("sources", []), "status": d.get("status", ""), "verdict": d.get("verdict", ""),
                    "parent": d.get("parent", ""), "trials": d.get("trials")})
    return out


def render_register(rows: list[dict]) -> str:
    def src(s):
        if s.get("kind") == "own":
            return "own"
        tick = "checked" if s.get("checked") else "not rechecked"
        return f"[[{s['slug']}]] ({s.get('where', '')}; {tick})"

    lines = ["| study | line | family | idea | sources | status | verdict |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        idea = " ".join(str(r["idea"]).split())
        lines.append(f"| {r['study']}{' (from ' + r['parent'] + ')' if r.get('parent') else ''} | {r['line']} | "
                     f"{r['family']} | {idea[:220]}{'…' if len(idea) > 220 else ''} | "
                     f"{'; '.join(src(s) for s in r['sources'])} | {r['status']} | {r['verdict']} |")
    return "\n".join(lines)


def write_register(store, project_dir: Path, hub: str = HUB, library: str | None = None) -> int:
    """Replace the hub page's "Idea register" section (and "Strategy library" when `library` is given)."""
    import re

    page = store.get_page(hub)
    if page is None:
        raise ValueError(f"no hub page {hub}")
    rows = records(project_dir)
    body = page.body
    reg = ("Written by the option plugin from the study records (`register.write_register`); every study states its "
           "idea and sources before it runs.\n\n" + render_register(rows) + "\n")
    body = re.sub(r"(## Idea register\n).*?(?=\n## )", lambda m: m.group(1) + reg, body, flags=re.S)
    if library is not None:
        body = re.sub(r"(## Strategy library\n).*?(?=\n## )", lambda m: m.group(1) + library.strip() + "\n", body,
                      flags=re.S)
    store.write_page(path=page.path, title=page.title, body=body, page_type=page.page_type, summary=page.summary,
                     labels=page.labels, topics=page.topics, related=page.related, sources=page.sources,
                     log_note=f"{hub}: idea register rewritten ({len(rows)} studies)")
    return len(rows)
