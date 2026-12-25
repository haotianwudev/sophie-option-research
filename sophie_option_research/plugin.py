"""SOPHIE plugin entry point (`sophie_code.plugins` group): the option research tools, `/options` and a prompt
section. Off when SOPHIE's quant extra is missing (everything here runs on sophie_code.quant)."""

from __future__ import annotations

from sophie_option_research.tools import ASK_BEFORE, make_tools

PROMPT = """## Option research (the option_* tools)
SPX option strategies are researched as **studies**, in a fixed order, so no result is tuned on the data that judges it:
1. `option_data_status`: is the chain (spx_chain), the feature series (spx_features) and the PUT benchmark current?
2. `option_study(action="create")`: the hypothesis and kill criteria come FIRST, with variants and a holdout start.
3. `option_study(action="in_sample")`, then `walk_forward` if there is a grid, then ONE `holdout` (it runs once).
4. Explain with `option_metrics` (premium capture, return on margin, vs PUT, by regime) and `option_sizing`.
Engines: `options` (optopsy, closed-trade equity) and `options_roll` (short-put rolls, marked daily); read
`backtest_guide` first. Name a `root` ("SPXW", or ["SPXW", "SPX_UNSPLIT"] to keep 2010-2023). Report every red flag
and caveat with the numbers; never compute results yourself or present an in-sample number as tested."""


def _command(settings):
    from sophie_code.extensions.plugins import SlashCommand

    from sophie_option_research import study

    def run(app, arg: str):
        from sophie_code.core.text import numbered
        from sophie_code.ui.commands import listed_item, show_list

        arg = arg.strip()
        base = study.root(settings)  # the plugin is rebuilt when a project opens, so this is the open one
        if arg in ("status", "data"):
            app.submit("Check the option research data with option_data_status and tell me what needs refreshing.",
                       shown=f"/options {arg}")
            return
        name = listed_item(app, "options_listing", arg)
        if name:
            f = base / name / "STRATEGY.md"
            app.markdown(f.read_text(encoding="utf-8") if f.is_file() else f"no record for {name} yet")
            return
        rows = study.Study.list(base)
        app.options_listing = [r["name"] for r in rows]
        app.pick_command = "/options" if rows else None
        if not rows:
            app.info(f"no option studies in {base}: ask SOPHIE to set one up (option_study create)")
            return
        show_list(app, numbered([f"{r['name']} · {r['status']} · {r['hypothesis'][:70]}" for r in rows],
                                "type a number for a study's record · /options status"))

    return SlashCommand("/options", "[n | status]", "option research studies: their stage and records",
                        run, group="Project & knowledge")


def load(ctx):
    try:
        import duckdb  # noqa: F401 - the quant extra
        import optopsy  # noqa: F401
    except ImportError:
        return None
    from sophie_code.extensions.plugins import Plugin
    from sophie_code.quant.home import QuantHome

    home = QuantHome.from_settings(ctx.settings)
    return Plugin(name="option-research", tools=make_tools(home, ctx.settings), ask_before=list(ASK_BEFORE),
                  prompt=PROMPT, commands=[_command(ctx.settings)])
