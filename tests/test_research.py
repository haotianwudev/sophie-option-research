"""Analysis, walk-forward, meta-labeling, the study record, publishing, the viewer tab and the plugin as SOPHIE
loads it. Offline: a fake sweep, a fake Postgres connection, synthetic data."""

from __future__ import annotations

import json

import pytest

from conftest import pd

from sophie_option_research import analysis, study, validate

OPT = {"name": "short put", "engine": "options", "data": "spx_chain", "start": "2021-01-04", "end": "2021-11-30",
       "params": {"strategy": "short_puts", "max_entry_dte": 45, "exit_dte": 21, "root": "SPXW",
                  "leg1_delta": {"min": 0.2, "target": 0.3, "max": 0.4}}}


def _features(home):
    from sophie_code.quant import datasets

    return datasets.load(datasets.get(home, "spx_features"), home=home)


def test_option_metrics_regimes_and_sizing(home):
    from sophie_code.quant import runner
    from sophie_code.quant.store import RunStore

    r = runner.run_spec(home, OPT)
    s = RunStore(home)
    t, eq = s.trades(r["run_id"]), s.equity(r["run_id"])
    f = _features(home)
    put = f.set_index("date")["spx_close"]
    m = analysis.option_metrics(t, eq, f, put, "spx")
    assert m["trades"] == len(t) and -5 < m["premium_capture"] < 1 and 0 < m["exposure"] <= 1
    assert "avg_return_on_margin" in m and "beta_spx" in m and "worst_trade_over_avg_credit" in m
    g = analysis.regimes(t, f, "vix")
    assert len(g) >= 1 and g["trades"].sum() <= len(t)
    sz = analysis.sizing(t, f)
    assert list(sz.index) == ["fixed_1lot", "vix_scaled", "half_kelly"] and sz.loc["fixed_1lot", "avg_contracts"] == 1


def test_walk_forward_windows_and_stitching(home):
    assert validate.windows("2010-01-04", "2013-01-20", 2, 1) == [("2010-01-04", "2012-01-01", "2012-12-31")]  # stub dropped
    assert validate.windows("2010-01-04", "2013-06-30", 2, 1) == [
        ("2010-01-04", "2012-01-01", "2012-12-31"), ("2011-01-01", "2013-01-01", "2013-06-30")]
    from sophie_code.quant import runner

    calls = []

    def fake_sweep(home_, spec, grid, oos_start=None, **kw):  # stands in for the core sweep: one "winner" run
        calls.append((spec["start"], oos_start, spec["end"]))
        final = runner.run_spec(home_, {**spec, "start": oos_start, "oos_start": None,
                                        "params": {**spec["params"], "exit_dte": 21}})
        return {"best_params": {"exit_dte": 21}, "dsr": 0.5, "final_run": final}

    spec = {**OPT, "start": "2020-01-02", "end": "2021-12-31"}
    res = validate.walk_forward(home, spec, {"exit_dte": [14, 21]}, train_years=1, test_years=1, sweep=fake_sweep)
    assert calls == [("2020-01-02", "2021-01-01", "2021-12-31")]
    assert res["windows"][0]["train"] == "2020" and res["windows"][0]["test"] == "2021"
    assert res["oos"]["trades"] == len(res["oos_trades"]) > 0 and res["stable"]["distinct_winners"] == 1


def test_metalabel_finds_a_planted_signal_and_no_leak():
    import numpy as np

    rng = np.random.default_rng(1)
    n = 600
    d = pd.DataFrame({"entry_date": pd.bdate_range("2015-01-01", periods=n)})
    d["exit_date"] = d["entry_date"] + pd.Timedelta(days=20)
    for c in validate.TRADE_FEATURES + ["vix", "rsi14"]:
        d[c] = rng.normal(size=n)
    d["win"] = (d["vix"] + 0.3 * rng.normal(size=n) > 0).astype(int)  # vix decides
    d["pct_change"] = np.where(d["win"] == 1, 0.5, -1.0)
    res = validate.metalabel(d, validate.TRADE_FEATURES + ["vix", "rsi14"])
    assert res["mean_auc"] > 0.8 and abs(res["shuffled_auc"] - 0.5) < 0.12
    assert next(iter(res["importance"])) == "vix" and res["filtered"]["win_rate"] > res["baseline"]["win_rate"]
    with pytest.raises(ValueError, match="few hundred"):
        validate.metalabel(d.head(50), ["vix"])


def test_purged_splits_never_train_on_an_overlapping_trade():
    d = pd.DataFrame({"entry_date": pd.bdate_range("2020-01-01", periods=300)})
    d["exit_date"] = d["entry_date"] + pd.Timedelta(days=30)
    for tr, te in validate.purged_splits(d, 4, 5):
        assert d["exit_date"].iloc[tr].max() < d["entry_date"].iloc[te].min()


# ---- the study ------------------------------------------------------------------------------------

KILL = [{"metric": "sharpe", "op": ">", "value": -10}, {"metric": "trades", "op": ">=", "value": 1}]


def _study(tmp_path, **over):
    args = dict(name="put-vix", hypothesis="Selling puts after a VIX spike earns more than selling every month.",
                base_spec={**OPT, "end": "2021-12-31"}, variants={"all": {}, "vix_high": {"features": "spx_features",
                                                                                         "entry_filter": "vix > 20"}},
                kill=KILL, holdout_start="2021-09-01")
    args.update(over)
    return study.Study.create(tmp_path / "studies", **args)


def test_study_refuses_a_missing_hypothesis_or_kill_criteria(tmp_path):
    with pytest.raises(study.StudyError, match="hypothesis"):
        _study(tmp_path, hypothesis="short")
    with pytest.raises(study.StudyError, match="kill criteria"):
        _study(tmp_path, kill=[])
    with pytest.raises(study.StudyError, match="kill criterion"):
        _study(tmp_path, kill=[{"metric": "luck", "op": ">", "value": 1}])
    with pytest.raises(study.StudyError, match="holdout_start"):
        _study(tmp_path, holdout_start="2030-01-01")


def test_study_runs_in_order_and_the_holdout_runs_once(home, tmp_path):
    from sophie_code.quant import runner
    from sophie_code.quant.store import RunStore

    from sophie_option_research import report

    st = _study(tmp_path)
    run = lambda s: runner.run_spec(home, s)  # noqa: E731
    with pytest.raises(study.StudyError, match="in-sample stage first"):
        st.run_holdout("all", run, lambda *a: None)
    ids = st.run_in_sample(run)
    assert set(ids) == {"all", "vix_high"} and st.data["status"] == "in_sample"
    assert RunStore(home).get(ids["all"])["spec"]["end"] == "2021-08-31"  # nothing from the holdout
    v = st.run_holdout("all", run, lambda *a: 0.1)
    assert st.data["status"] in ("accepted", "rejected") and len(v["criteria"]) == 2
    with pytest.raises(study.StudyError, match="scored once"):
        st.run_holdout("vix_high", run, lambda *a: 0.1)
    with pytest.raises(study.StudyError, match="holdout has run"):
        st.run_in_sample(run)
    text = report.render(study.Study.load(tmp_path / "studies", "put-vix"), RunStore(home))
    for part in ("## Hypothesis", "## Kill criteria", "## In-sample (to 2021-08-31)", "## Holdout", "## Caveats", "## Changelog"):
        assert part in text
    assert "closed-trade" in text and ids["all"] in text


def test_kill_criteria_against_a_benchmark(tmp_path):
    st = _study(tmp_path, kill=[{"metric": "sharpe", "op": ">", "vs": "cboe_put"}])
    j = st._judge(st.data["kill"][0], {"sharpe": 0.4}, lambda name, a, b: 0.9)
    assert j == {"criterion": "sharpe > cboe_put", "value": 0.4, "target": 0.9, "pass": False}


# ---- publishing, the viewer tab, the plugin ---------------------------------------------------------

class FakeCursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append((" ".join(sql.split())[:60], params))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn(FakeCursor):
    def cursor(self):
        return FakeCursor(self.log)

    def close(self):
        pass


def test_publish_writes_the_three_tables(home, tmp_path, monkeypatch):
    import psycopg2.extras
    from sophie_code.quant import runner
    from sophie_code.quant.store import RunStore

    from sophie_option_research import publish

    st = _study(tmp_path)
    st.run_in_sample(lambda s: runner.run_spec(home, s))
    log = []
    monkeypatch.setattr(psycopg2.extras, "execute_values", lambda cur, sql, rows: log.append(("values", len(rows))))
    n = publish.publish(st, RunStore(home), narrative="n", conn=FakeConn(log))
    sqls = [s for s, _ in log if isinstance(s, str)]
    assert n == 2 and sum("INSERT INTO option_research_run" in s for s in sqls) == 2
    assert any("option_research_evaluation" in s for s in sqls) and ("values", 0) not in log
    run_params = next(p for s, p in log if isinstance(s, str) and "option_research_run" in s)
    metrics = json.loads(run_params[9])
    assert metrics["sharpe_ratio"] == metrics["sharpe"] and metrics["total_trades"] == metrics["trades"]


def test_viewer_lists_studies_and_refuses_bad_ids(home, settings, tmp_path):
    from sophie_option_research import viewer

    st = study.Study.create(study.root(settings), "v-one", "A hypothesis long enough to be written down.",
                            {**OPT, "end": "2021-12-31"}, {}, KILL, "2021-09-01")
    (st.folder / "STRATEGY.md").write_text("# v-one\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", encoding="utf-8")
    code, body = viewer.api("/api/options", {}, settings.home, None)
    assert code == 200 and [s["id"] for s in body["studies"]] == ["_/v-one"]
    assert {r["dataset"] for r in body["data"]} >= {"spx_chain", "spx_features"}
    code, one = viewer.api("/api/options/one", {"id": ["_/v-one"]}, settings.home, None)
    assert code == 200 and one["record"].startswith("# v-one")
    assert viewer.api("/api/options/one", {"id": ["../etc"]}, settings.home, None)[0] == 400
    assert "/api/options" in viewer.BODY and viewer.tab().path == "/options"
    # SOPHIE's kit draws the header and renders records: the tab sends only its content
    from sophie_code.extensions.viewer import COMMON_JS, tab_html

    tab = viewer.tab()
    page = tab_html(tab.name, tab.body(), active=tab.path, kind=tab.kind)
    assert tab.kind == "options" and 'data-kind="options"' in page
    assert tab.shared_header and "<header>" not in viewer.BODY and page.count("<header>") == 1
    assert '<a class="active"' not in page or 'class="active" href="/options"' in page
    assert "function md(" not in viewer.BODY and "mdRender(" in viewer.BODY and "stageStrip(" in viewer.BODY
    assert "function mdRender(" in COMMON_JS


def test_viewer_shows_the_research_program(home, settings, tmp_path):
    from sophie_option_research import viewer

    proj = settings.home / "projects" / "prog"
    for sub in ("studies/results", "library"):
        (proj / sub).mkdir(parents=True)
    rec = {"study": "s01-map", "line": "L1", "families": ["short_put"], "idea": "Map it.", "verdict": "Puts | earn.",
           "status": "done", "results": {"n": 3}, "sources": [{"kind": "paper", "slug": "options-vol/x", "claim": "a|b"}]}
    (proj / "studies" / "s01-map.json").write_text(json.dumps(rec), encoding="utf-8")
    (proj / "studies" / "broken.json").write_text("{", encoding="utf-8")
    (proj / "studies" / "results" / "s01.json").write_text(json.dumps(rec), encoding="utf-8")  # not a record
    for name, sortino in (("low", 0.5), ("none", None), ("high", 1.2)):
        (proj / "library" / f"{name}.json").write_text(json.dumps(
            {"name": name, "status": "candidate", "study": "s01-map", "evaluation": {"sortino": sortino},
             "gates": {"a": True, "b": False}}), encoding="utf-8")

    code, body = viewer.api("/api/options", {}, settings.home, None)
    assert code == 200 and [s["id"] for s in body["studies"]] == ["prog/s01-map"]
    assert [x["name"] for x in body["library"]] == ["high", "low", "none"] and body["library"][0]["gates_off"] == ["b"]
    code, one = viewer.api("/api/options/one", {"id": ["prog/s01-map"]}, settings.home, None)
    assert code == 200 and one["script"] and "## Verdict\nPuts | earn." in one["record"]
    assert "| [[options-vol/x]] |  | a/b | no |" in one["record"] and "- **n:** 3" in one["record"]
    # one project's own: its studies and library, and the rows its page in the Projects tab shows
    other = viewer.api("/api/options", {"project": ["another"]}, settings.home, None)[1]
    assert other["studies"] == [] and other["library"] == []
    assert len(viewer.api("/api/options", {"project": ["prog"]}, settings.home, None)[1]["library"]) == 3
    assert viewer.api("/api/options", {"project": ["../x"]}, settings.home, None)[0] == 400
    assert viewer.project_studies(settings.home, "prog") == [
        {"name": "s01-map", "status": "done", "note": "Map it.", "href": "/options?project=prog&id=prog/s01-map"}]


def test_plugin_loads_with_its_tools_and_replies_with_next_steps(home, settings):
    from sophie_code.extensions.plugins import PluginContext

    from sophie_option_research import plugin

    p = plugin.load(PluginContext(settings=settings, llm=None, cwd=settings.home))
    names = {t.name for t in p.tools}
    assert names == {"option_data_status", "option_data_refresh", "option_metrics", "option_sizing",
                     "option_walk_forward", "option_metalabel", "option_study", "option_publish", "option_evaluate",
                     "option_register", "option_grid", "option_book", "option_library", "option_monitor"}
    assert set(p.ask_before) == {"option_data_refresh", "option_publish"} and p.commands[0].name == "/options"
    assert p.name == "options"  # the same name as its entry point and SOPHIE's extra
    tools = {t.name: t for t in p.tools}
    assert "Next:" in tools["option_data_status"].invoke({})
    refused = tools["option_study"].invoke({"action": "create", "name": "s0", "hypothesis": "Puts sold monthly earn the premium.",
                                            "base": {**OPT, "end": "2021-12-31"}, "kill": KILL, "holdout_start": "2021-10-01"})
    assert refused.startswith("Error: write the idea first") and "sources are required" in refused
    own = [{"kind": "own", "reason": "the plain monthly put is the bar every layer must beat"}]
    out = tools["option_study"].invoke({"action": "create", "name": "s1", "hypothesis": "Puts sold monthly earn the premium.",
                                        "base": {**OPT, "end": "2021-12-31"}, "kill": KILL, "holdout_start": "2021-10-01",
                                        "idea": "The unconditional monthly put as the baseline.", "sources": own,
                                        "family": "short_put", "line": "L1"})
    assert "Next: option_study(action='in_sample'" in out
    assert "| all |" not in out and "s1 [proposed]" in tools["option_study"].invoke({"action": "list"})
    assert "Error" in tools["option_study"].invoke({"action": "holdout", "name": "s1"})
    child = tools["option_study"].invoke({"action": "create", "name": "s1b", "hypothesis": "A tighter exit keeps more of it.",
                                          "base": {"params": {"exit_dte": 5}}, "kill": KILL, "holdout_start": "2021-10-01",
                                          "idea": "One layer on s1: exit nearer expiry.", "sources": own, "parent": "s1",
                                          "line": "L4"})
    assert "Next: option_study" in child
    rec = study.Study.load(study.root(settings), "s1b").data
    assert rec["parent"] == "s1" and rec["base"]["params"]["exit_dte"] == 5 and rec["base"]["engine"] == OPT["engine"]
    assert rec["sources"] == own and "Builds on study **s1**" in tools["option_study"].invoke({"action": "report", "name": "s1b"})
    wrong = tools["option_study"].invoke({"action": "create", "name": "s2", "hypothesis": "Reversal earns a spread in large caps.",
                                          "base": {**OPT, "engine": "qlib_ls", "end": "2021-12-31"}, "kill": KILL,
                                          "holdout_start": "2021-10-01"})
    assert wrong.startswith("Error: an option study") and "factor_strategy" in wrong


def test_options_command_lists_studies_and_shows_a_record(settings, tmp_path):
    from sophie_option_research import plugin

    st = study.Study.create(study.root(settings), "cmd-one", "A hypothesis long enough to be written down.",
                            {**OPT, "end": "2021-12-31"}, {}, KILL, "2021-09-01")
    (st.folder / "STRATEGY.md").write_text("# cmd-one record", encoding="utf-8")

    class App:
        def __init__(self):
            self.shown, self.sent = [], []

        def plain(self, text):
            self.shown.append(text)

        info = markdown = plain

        def submit(self, text, shown=None):
            self.sent.append(shown)

    cmd = plugin._command(settings)
    app = App()
    cmd.run(app, "")
    assert "cmd-one" in app.shown[-1] and app.options_listing == ["cmd-one"] and app.pick_command == "/options"
    cmd.run(app, "1")
    assert app.shown[-1] == "# cmd-one record"
    cmd.run(app, "status")
    assert app.sent == ["/options status"]

def test_a_study_waits_for_the_research_steps_before_it(tmp_path):
    from types import SimpleNamespace

    from sophie_code.projects.store import ProjectStore
    from sophie_code.quant.home import QuantHome

    from sophie_option_research.tools import make_tools

    home = tmp_path / "home"
    ps = ProjectStore(home)
    ps.create("idea")
    ps.update("idea", kind="options", step=2)
    settings = SimpleNamespace(home=home, project="idea", wiki_dir=None, self_wiki_dir=None)
    qhome = QuantHome(root=home / "quant", data_dir=home / "quant" / "data", qlib_python=home)
    tool = {t.name: t for t in make_tools(qhome, settings)}["option_study"]
    assert "is at step 2 of" in tool.invoke({"action": "create", "name": "early"})
    ps.update("idea", step=5)
    assert "is at step" not in tool.invoke({"action": "create", "name": "early"})  # refused for other reasons, not for the step
