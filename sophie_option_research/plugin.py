"""SOPHIE plugin entry point (`sophie_code.plugins` group): the option research tools, `/options` and a prompt
section. Off when SOPHIE's quant extra is missing (everything here runs on sophie_code.quant)."""

from __future__ import annotations

from sophie_option_research.tools import ASK_BEFORE, make_tools

PROMPT = """## Option research (the option_* tools)
SPX option strategies are researched as **studies**, in a fixed order, so no result is tuned on the data that judges it.
A study is steps 5 to 7 of the nine research steps (`research/rules` in your own wiki): the question, how others did it, the choice and the
data check come before it, in the project's plan and methods pages.
1. `option_data_status`: is the chain (spx_chain), the feature series (spx_features) and the PUT benchmark current?
2. `option_study(action="create")`: the hypothesis and kill criteria come FIRST, with variants and a holdout start.
3. `option_study(action="in_sample")`, then `walk_forward` if there is a grid, then ONE `holdout` (it runs once).
4. Explain with `option_metrics` (premium capture, return on margin, vs PUT, by regime) and `option_sizing`.
The SPX research program (project spx-option-research-program) runs each study's registered grid with `option_grid`
(resumable batches; twins for the tail and stressed-fill gates), judges runs with `option_evaluate` (gates; a gate
"not run" is not a pass; `parent_run` for a layer's increment), keeps several strategies with `option_library` and
combines them with `option_book`. Size campaigns with `stress_budget`.
Engines: `options` (optopsy, closed-trade equity) and `options_roll` (short-put rolls, marked daily); read
`backtest_guide` first. Name a `root` ("SPXW", or ["SPXW", "SPX_UNSPLIT"] to keep 2010-2023). Report every red flag
and caveat with the numbers; never compute results yourself or present an in-sample number as tested."""


def _command(settings):
    from sophie_code.extensions.plugins import list_command

    from sophie_option_research import study

    def base():  # the plugin is rebuilt when a project opens, so this is the open one's folder
        return study.root(settings)

    def rows(arg):
        return [(r["name"], f"{r['name']} · {r['status']} · {r['hypothesis'][:70]}") for r in study.Study.list(base())
                if not arg or arg.lower() in f"{r['name']} {r['status']} {r['hypothesis']}".lower()]

    def card(name):
        f = base() / name / "STRATEGY.md"
        return f.read_text(encoding="utf-8") if f.is_file() else f"no record for {name} yet"

    def status(app):
        app.submit("Check the option research data with option_data_status and tell me what needs refreshing.",
                   shown="/options status")

    return list_command("/options", "[n | status | <words>]", "option research studies: their stage and records",
                        rows=rows, card=card, hint="type a number for a study's record · /options status",
                        empty="no option studies here: ask SOPHIE to set one up (option_study create)",
                        actions={"status": status, "data": status})


def load(ctx):
    from sophie_code.extensions import plugins

    plugins.require_api(3, "sophie-option-research")
    if not plugins.needs("duckdb", "optopsy"):  # the quant extra
        return None
    from sophie_code.quant.home import QuantHome

    home = QuantHome.from_settings(ctx.settings)
    return plugins.Plugin(name="options", tools=make_tools(home, ctx.settings), ask_before=list(ASK_BEFORE),
                          prompt=PROMPT, commands=[_command(ctx.settings)])
