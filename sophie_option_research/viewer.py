"""The viewer's Options tab (`sophie_code.viewer_tabs` entry point): for the project chosen in the viewer's
bar, or all of them, its wiki pages, the strategy library and the studies; and the chain archive's coverage and freshness.
Read-only."""

from __future__ import annotations

import json
from pathlib import Path

from sophie_option_research import program


def _study_dirs(home: Path):
    """(id, folder): option studies in projects as <project>/<name>, the rest as _/<name> (factor strategies,
    which share the record, belong to the factor plugin's tab)."""
    from sophie_option_research.study import study_dirs

    return study_dirs(home)


def _studies(home: Path, project: str = "") -> list[dict]:
    from sophie_option_research.study import study_rows

    return study_rows(home, project) + [
        {"id": sid, "project": sid.split("/")[0], "name": d["study"], "status": d.get("status", ""), "hypothesis": d.get("idea") or d.get("hypothesis", ""),
         "updated": d.get("registered", ""), "line": d.get("line", ""), "verdict": None} for sid, d in program.studies(home, project)]


def project_studies(home: Path, project: str) -> list[dict]:
    """For the project's own page in the viewer."""
    return [{"name": s["name"], "status": s["status"], "note": s["hypothesis"], "href": f"/options?project={project}&id={s['id']}"} for s in _studies(home, project)]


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
    from sophie_code.quant.study import ID_RE

    one, project = (qs.get("id") or [""])[0], (qs.get("project") or [""])[0]
    if project and not ID_RE.match(project + "/x"):
        return 400, {"error": "bad project"}
    if route == "/api/options":
        cov = Path(home) / "options" / "coverage.json"
        return 200, {"studies": _studies(home, project), "library": program.library(home, project),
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
    return 404, {"error": "unknown options route"}


BODY = r"""<div class="layout">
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
let DATA = null, P = null;  // P: the chosen project, or null for all
const STAGES = ["proposed", "in_sample", "walk_forward", "holdout", "accepted", "rejected"];
// a research page of this project opens here, any other in the Wiki tab
const here = path => { const p = P && P.pages.find(x => x.path === path); return p ? tabUrl("/options", "page=" + encodeURIComponent(path), P.slug) : ""; };
const md = text => mdRender(text, {wikilink: (path, t) => `<a class="link" href="${here(path) || pageUrl({path})}">${t || path}</a>`});
const mark = el => { document.querySelectorAll("aside .item").forEach(b => b.classList.toggle("active", b === el)); };
const at = q => history.replaceState(null, "", tabUrl("/options", q, P && P.slug));
const n2 = v => v == null ? "—" : Number(v).toFixed(2), pc = v => v == null ? "—" : (v * 100).toFixed(0) + "%";
function drawResearch() {
  const pages = P ? P.pages : [];
  if (!pages.length && !DATA.library.length) return;
  document.getElementById("research").style.display = "";
  const el = document.getElementById("pages");
  researchList(el, pages, showPage);
  if (DATA.library.length) el.insertAdjacentHTML("beforeend", `<button class="item" id="libBtn"><span class="t">Strategy library</span><span class="m">${DATA.library.length} strategies</span></button>`);
  const lib = document.getElementById("libBtn");
  if (lib) lib.onclick = libraryView;
}
async function showPage(p) {
  mark([...document.querySelectorAll("#pages [data-page]")].find(b => b.dataset.page === p.path));
  at("page=" + encodeURIComponent(p.path));
  document.getElementById("detail").innerHTML = await wikiPageHtml(p, here);
}
const LIBRARY_COLUMNS = [  // a new figure is one more line (the fields: program.library_rows)
  {name: "strategy", id: true, html: s => `<span title="${esc(s.note)}">${esc(s.name)}</span>`},
  {name: "status", html: s => esc(s.status)},
  {name: "Sortino", num: true, html: s => n2(s.sortino)},
  {name: "return on stress", num: true, html: s => n2(s.return_on_stress)},
  {name: "max drawdown", num: true, html: s => pc(s.max_drawdown)},
  {name: "DSR", num: true, html: s => n2(s.dsr)},
  {name: "gates not passed", html: s => s.gates_off.length ? esc(s.gates_off.join(", ")) : "none"},
  {name: "study", html: s => `<a class="link" href="${tabUrl("/options", "id=" + encodeURIComponent(s.project + "/" + s.study), P && P.slug)}">${esc(s.study)}</a>`},
  {name: "run", html: s => `<a class="link" href="/runs?id=${encodeURIComponent(s.run_id)}"><code>${esc(s.run_id)}</code></a>`},
];
function libraryView() {
  mark(document.getElementById("libBtn")); at("view=library");
  document.getElementById("detail").innerHTML = `<div class="card wraps"><div class="label">Strategy library</div>` +
    `<div class="muted" style="margin-bottom:8px">Backtest figures, best Sortino first. Candidates for the forward test, not accepted strategies.</div>` +
    tableHtml(LIBRARY_COLUMNS, DATA.library) + `</div>`;
}
function drawList() {
  const el = document.getElementById("list");
  if (!DATA.studies.length) { el.innerHTML = `<div class="muted">No studies yet. Ask SOPHIE: "set up an option study for …" (option_study create).</div>`; return; }
  el.innerHTML = DATA.studies.map(s => `<button class="item" data-id="${esc(s.id)}" style="display:block;width:100%;text-align:left">` +
    `<strong>${esc(s.name)}</strong> ${statusBadge(s.status)}<div class="muted" style="font-size:12px">${esc(s.line || (s.project === "_" ? "no project" : s.project))} · ${esc(s.hypothesis.slice(0, 90))}</div></button>`).join("");
  el.querySelectorAll(".item").forEach(b => b.onclick = () => show(b.dataset.id));
}
async function show(id) {
  mark([...document.querySelectorAll("#list .item")].find(b => b.dataset.id === id));
  at("id=" + encodeURIComponent(id));
  const r = await fetch(`/api/options/one?id=${encodeURIComponent(id)}`).then(x => x.json());
  const el = document.getElementById("detail");
  if (r.error) { el.innerHTML = `<div class="card err">${esc(r.error)}</div>`; return; }
  const strip = r.script ? "" : `<div class="card"><div>${stageStrip(STAGES, r.study.status)}</div></div>`;
  el.innerHTML = strip +
    `<div class="card wraps text">${r.record ? md(r.record) : '<span class="muted">No record yet.</span>'}</div>`;
}
function dataView() {
  mark(null); at("view=data");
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
  P = (await window.PROJECTS).project;
  DATA = await fetch("/api/options" + (P ? "?project=" + encodeURIComponent(P.slug) : "")).then(r => r.json());
  if (DATA.error) { document.getElementById("detail").innerHTML = `<div class="card err">${esc(DATA.error)}</div>`; return; }
  drawResearch(); drawList();
  document.getElementById("dataBtn").onclick = dataView;
  const q = new URLSearchParams(location.search), view = q.get("view");
  if (q.get("id")) show(q.get("id"));
  else if (P && P.pages.find(p => p.path === q.get("page"))) showPage(P.pages.find(p => p.path === q.get("page")));
  else if (view === "library" && DATA.library.length) libraryView();
  else if (view !== "data" && P && P.pages.length) showPage(P.pages[0]);
  else if (view !== "data" && DATA.studies.length) show(DATA.studies[0].id);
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
                     shared_header=True, kind="options", studies=project_studies)
