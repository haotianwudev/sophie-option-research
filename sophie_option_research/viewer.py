"""The viewer's Options tab (`sophie_code.viewer_tabs` entry point): the research program (its write-ups, read
from the user's wiki, and the strategy library), the studies of every project, and the chain archive's coverage and
freshness. Read-only."""

from __future__ import annotations

import json
import re
from pathlib import Path

from sophie_option_research import program

ID_RE = re.compile(r"^(_|[a-z0-9][a-z0-9_\-]*)/[a-z0-9][a-z0-9_\-]{0,47}$")


def _study_dirs(home: Path):
    """(id, folder): option studies in projects as <project>/<name>, the rest as _/<name> (factor strategies,
    which share the record, belong to the factor plugin's tab)."""
    from sophie_option_research.study import study_dirs

    return study_dirs(home)


def _status(home: Path) -> list[dict]:
    from sophie_code.quant.home import QuantHome

    from sophie_option_research import data

    try:
        qh = QuantHome(root=Path(home) / "quant", data_dir=Path(home), qlib_python=Path(home))
        return data.status(qh)
    except Exception as exc:  # noqa: BLE001 - the tab still shows the studies
        return [{"dataset": "?", "registered": False, "error": str(exc)}]


def api(route: str, qs: dict, home, store) -> tuple[int, object]:
    if home is None:
        return 404, {"error": "no SOPHIE home"}
    one = (qs.get("id") or [""])[0]
    if route == "/api/options":
        studies = []
        for sid, folder in _study_dirs(home):
            d = json.loads((folder / "strategy.json").read_text(encoding="utf-8"))
            studies.append({"id": sid, "project": sid.split("/")[0], "name": d["name"], "status": d["status"],
                            "hypothesis": d["hypothesis"], "updated": d.get("updated", ""),
                            "verdict": (d.get("verdict") or {}).get("pass")})
        for sid, d in program.studies(home):
            studies.append({"id": sid, "project": sid.split("/")[0], "name": d["study"], "status": d.get("status", ""),
                            "hypothesis": d.get("idea") or d.get("hypothesis", ""), "updated": d.get("registered", ""),
                            "line": d.get("line", ""), "verdict": None})
        cov = Path(home) / "options" / "coverage.json"
        return 200, {"studies": studies, "pages": program.pages(store), "library": program.library(home),
                     "data": _status(home),
                     "coverage": json.loads(cov.read_text(encoding="utf-8")) if cov.is_file() else None}
    if route == "/api/options/one":
        if not ID_RE.match(one):
            return 400, {"error": "bad study id"}
        folder = dict(_study_dirs(home)).get(one)
        if folder is None:
            d = dict(program.studies(home)).get(one)
            if d is not None:  # run by script: no stages, its own fields
                return 200, {"study": {"name": d["study"], "status": d.get("status", "")}, "record": program.render(d),
                             "script": True}
            return 404, {"error": "no such study"}
        rec = folder / "STRATEGY.md"
        return 200, {"study": json.loads((folder / "strategy.json").read_text(encoding="utf-8")),
                     "record": rec.read_text(encoding="utf-8") if rec.is_file() else ""}
    if route == "/api/options/page":
        found = program.page(store, (qs.get("path") or [""])[0])
        return (200, found) if found else (404, {"error": "no such research page"})
    return 404, {"error": "unknown options route"}


BODY = r"""<style>
  /* research tables hold sentences: wrap them, never cut them */
  .wraps td { white-space: normal; max-width: 460px; overflow: visible; text-overflow: clip; vertical-align: top; overflow-wrap: break-word; }
  .wraps td.num, .wraps td.id { white-space: nowrap; max-width: none; }
</style>
<div class="layout">
  <aside>
    <div id="research" style="display:none"><div class="label">Research</div><div id="pages"></div></div>
    <div class="label">Studies</div>
    <div id="list" class="muted">Loading…</div>
    <button class="btn ghost sm" id="dataBtn" style="width:100%;margin-top:10px">Chain data and coverage</button>
  </aside>
  <main id="detail"><div class="card muted">Loading…</div></main>
</div>
<script>
__COMMON_JS__
let DATA = null;
const STAGES = ["proposed", "in_sample", "walk_forward", "holdout", "accepted", "rejected"];
// The viewer's shared renderer (run ids link to the Runs tab); a research page opens here, any other in the Wiki tab
const md = text => mdRender(text, {wikilink: (path, t) => {
  const here = DATA.pages.some(p => p.path === path);
  return `<a class="link" href="${here ? "/options?page=" : "/?page="}${encodeURIComponent(path)}">${t || path}</a>`; }});
const mark = el => { document.querySelectorAll("aside .item").forEach(b => b.classList.toggle("active", b === el)); };
const at = q => history.replaceState(null, "", "/options" + q);
const n2 = v => v == null ? "—" : Number(v).toFixed(2), pc = v => v == null ? "—" : (v * 100).toFixed(0) + "%";
function badge(st) {
  const col = st === "accepted" ? "var(--ok, #3fb950)" : st === "rejected" ? "var(--err, #f85149)" : "var(--accent)";
  return `<span style="font-size:11px;font-weight:700;color:${col}">${esc(st)}</span>`;
}
function drawResearch() {
  if (!DATA.pages.length && !DATA.library.length) return;
  document.getElementById("research").style.display = "";
  const el = document.getElementById("pages");
  el.innerHTML = DATA.pages.map(p => `<button class="item" data-page="${esc(p.path)}" title="${esc(p.summary)}"><span class="t">${esc(p.name)}</span></button>`).join("") +
    (DATA.library.length ? `<button class="item" id="libBtn"><span class="t">Strategy library</span><span class="m">${DATA.library.length} strategies</span></button>` : "");
  el.querySelectorAll("[data-page]").forEach(b => b.onclick = () => showPage(b.dataset.page));
  const lib = document.getElementById("libBtn");
  if (lib) lib.onclick = libraryView;
}
async function showPage(path) {
  mark([...document.querySelectorAll("#pages [data-page]")].find(b => b.dataset.page === path));
  at("?page=" + encodeURIComponent(path));
  const r = await fetch(`/api/options/page?path=${encodeURIComponent(path)}`).then(x => x.json());
  document.getElementById("detail").innerHTML = r.error ? `<div class="card err">${esc(r.error)}</div>` :
    `<div class="card"><div class="head"><strong style="font-size:17px">${esc(r.title)}</strong><span class="end"><a class="link" href="/?page=${encodeURIComponent(r.path)}">Open in the wiki</a></span></div></div>` +
    `<div class="card wraps" style="font-size:13.5px;line-height:1.6">${md(r.body)}</div>`;
}
function libraryView() {
  mark(document.getElementById("libBtn")); at("?view=library");
  const rows = DATA.library.map(s => `<tr title="${esc(s.note)}"><td class="id">${esc(s.name)}</td><td>${esc(s.status)}</td><td class="num">${n2(s.sortino)}</td><td class="num">${n2(s.return_on_stress)}</td>` +
    `<td class="num">${pc(s.max_drawdown)}</td><td class="num">${n2(s.dsr)}</td><td>${s.gates_off.length ? esc(s.gates_off.join(", ")) : "none"}</td>` +
    `<td><a class="link" href="/options?id=${encodeURIComponent(s.project + "/" + s.study)}">${esc(s.study)}</a></td><td><a class="link" href="/runs?id=${encodeURIComponent(s.run_id)}"><code>${esc(s.run_id)}</code></a></td></tr>`).join("");
  document.getElementById("detail").innerHTML = `<div class="card wraps"><div class="label">Strategy library</div>` +
    `<div class="muted" style="margin-bottom:8px">Backtest figures, best Sortino first. Candidates for the forward test, not accepted strategies.</div>` +
    `<div class="table-wrap"><table><thead><tr><th>strategy</th><th>status</th><th>Sortino</th><th>return on stress</th><th>max drawdown</th><th>DSR</th><th>gates not passed</th><th>study</th><th>run</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
}
function drawList() {
  const el = document.getElementById("list");
  if (!DATA.studies.length) { el.innerHTML = `<div class="muted">No studies yet. Ask SOPHIE: "set up an option study for …" (option_study create).</div>`; return; }
  el.innerHTML = DATA.studies.map(s => `<button class="item" data-id="${esc(s.id)}" style="display:block;width:100%;text-align:left">` +
    `<strong>${esc(s.name)}</strong> ${badge(s.status)}<div class="muted" style="font-size:12px">${esc(s.line || (s.project === "_" ? "no project" : s.project))} · ${esc(s.hypothesis.slice(0, 90))}</div></button>`).join("");
  el.querySelectorAll(".item").forEach(b => b.onclick = () => show(b.dataset.id));
}
async function show(id) {
  mark([...document.querySelectorAll("#list .item")].find(b => b.dataset.id === id));
  at("?id=" + encodeURIComponent(id));
  const r = await fetch(`/api/options/one?id=${encodeURIComponent(id)}`).then(x => x.json());
  const el = document.getElementById("detail");
  if (r.error) { el.innerHTML = `<div class="card err">${esc(r.error)}</div>`; return; }
  const strip = r.script ? "" : `<div class="card"><div>${stageStrip(STAGES, r.study.status)}</div></div>`;
  el.innerHTML = strip +
    `<div class="card wraps" style="margin-top:12px;font-size:13.5px;line-height:1.6">${r.record ? md(r.record) : '<span class="muted">No record yet.</span>'}</div>`;
}
function dataView() {
  mark(null); at("?view=data");
  const rows = DATA.data.map(d => `<tr><td>${esc(d.dataset)}</td><td>${d.registered ? esc(d.end || "?") : "not registered"}</td>` +
    `<td>${d.status ? (d.status.ok ? "OK" : "<strong>NEEDS ATTENTION</strong>") + " " + esc(d.status.summary || "") : ""}</td></tr>`).join("");
  let cov = '<div class="muted">No coverage yet: ask SOPHIE to run option_data_refresh.</div>';
  if (DATA.coverage) {
    const roots = [...new Set(Object.values(DATA.coverage.years).flatMap(o => Object.keys(o)))].sort();
    cov = `<div class='table-wrap'><table><thead><tr><th>year</th>${roots.map(r => `<th>${esc(r)}</th>`).join("")}</tr></thead><tbody>` +
      Object.entries(DATA.coverage.years).map(([y, o]) => `<tr><td>${esc(y)}</td>${roots.map(r => `<td>${o[r] || ""}</td>`).join("")}</tr>`).join("") +
      "</tbody></table></div>" + (DATA.coverage.sources || []).map(s => `<div class="muted">${esc(s.source)}: ${esc(s.start)} .. ${esc(s.end)} (${s.days} days)</div>`).join("");
  }
  document.getElementById("detail").innerHTML = `<div class="card"><div class="label">Datasets</div><div class='table-wrap'><table><thead><tr><th>dataset</th><th>newest day</th><th>status</th></tr></thead><tbody>${rows}</tbody></table></div></div>` +
    `<div class="card" style="margin-top:12px"><div class="label">Chain coverage: trading days per year and root</div>${cov}</div>`;
}
async function init() {
  DATA = await fetch("/api/options").then(r => r.json());
  if (DATA.error) { document.getElementById("detail").innerHTML = `<div class="card err">${esc(DATA.error)}</div>`; return; }
  drawResearch(); drawList();
  document.getElementById("dataBtn").onclick = dataView;
  const q = new URLSearchParams(location.search), view = q.get("view");
  if (q.get("id")) show(q.get("id"));
  else if (q.get("page")) showPage(q.get("page"));
  else if (view === "library" && DATA.library.length) libraryView();
  else if (view !== "data" && DATA.pages.length) showPage(DATA.pages[0].path);
  else dataView();
}
init();
</script>
</body>
</html>
"""


def tab():
    from sophie_code.extensions.viewer import ViewerTab

    return ViewerTab(name="Options", path="/options", body=lambda: BODY, api_prefix="/api/options", api=api,
                     shared_header=True)
