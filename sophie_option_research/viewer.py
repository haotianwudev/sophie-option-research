"""The viewer's Options tab (`sophie_code.viewer_tabs` entry point): option research studies (stage, record, runs)
across every project, and the chain archive's coverage and freshness. Read-only."""

from __future__ import annotations

import json
import re
from pathlib import Path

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
        cov = Path(home) / "options" / "coverage.json"
        return 200, {"studies": studies, "data": _status(home),
                     "coverage": json.loads(cov.read_text(encoding="utf-8")) if cov.is_file() else None}
    if route == "/api/options/one":
        if not ID_RE.match(one):
            return 400, {"error": "bad study id"}
        folder = dict(_study_dirs(home)).get(one)
        if folder is None:
            return 404, {"error": "no such study"}
        rec = folder / "STRATEGY.md"
        return 200, {"study": json.loads((folder / "strategy.json").read_text(encoding="utf-8")),
                     "record": rec.read_text(encoding="utf-8") if rec.is_file() else ""}
    return 404, {"error": "unknown options route"}


BODY = r"""<div class="layout">
  <aside>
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
const md = text => mdRender(text);  // the record: the viewer's shared renderer (run ids link to the Runs tab)
function badge(st) {
  const col = st === "accepted" ? "var(--ok, #3fb950)" : st === "rejected" ? "var(--err, #f85149)" : "var(--accent)";
  return `<span style="font-size:11px;font-weight:700;color:${col}">${esc(st)}</span>`;
}
function drawList() {
  const el = document.getElementById("list");
  if (!DATA.studies.length) { el.innerHTML = `<div class="muted">No studies yet. Ask SOPHIE: "set up an option study for …" (option_study create).</div>`; return; }
  el.innerHTML = DATA.studies.map(s => `<button class="item" data-id="${esc(s.id)}" style="display:block;width:100%;text-align:left">` +
    `<strong>${esc(s.name)}</strong> ${badge(s.status)}<div class="muted" style="font-size:12px">${esc(s.project === "_" ? "no project" : s.project)} · ${esc(s.hypothesis.slice(0, 90))}</div></button>`).join("");
  el.querySelectorAll(".item").forEach(b => b.onclick = () => show(b.dataset.id));
}
async function show(id) {
  document.querySelectorAll("#list .item").forEach(b => b.classList.toggle("active", b.dataset.id === id));
  history.replaceState(null, "", "/options?id=" + encodeURIComponent(id));
  const r = await fetch(`/api/options/one?id=${encodeURIComponent(id)}`).then(x => x.json());
  const el = document.getElementById("detail");
  if (r.error) { el.innerHTML = `<div class="card err">${esc(r.error)}</div>`; return; }
  const strip = stageStrip(STAGES, r.study.status);
  el.innerHTML = `<div class="card"><div>${strip}</div></div>` +
    `<div class="card" style="margin-top:12px;font-size:13.5px;line-height:1.6">${r.record ? md(r.record) : '<span class="muted">No record yet.</span>'}</div>`;
}
function dataView() {
  document.querySelectorAll("#list .item").forEach(b => b.classList.remove("active"));
  history.replaceState(null, "", "/options");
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
  drawList();
  document.getElementById("dataBtn").onclick = dataView;
  const want = new URLSearchParams(location.search).get("id");
  if (want) show(want); else dataView();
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
