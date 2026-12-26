from sophie_option_research.monitor import select, status


def _row(name, gates, sortino, design, cell="c", layers=(), days=100):
    return {"name": name, "run_id": name, "gates": gates, "sortino": sortino, "design": design, "cell": cell,
            "layers": list(layers), "days": days}


def test_select_applies_the_written_rule():
    rows = [
        _row("a", {"beats_put_stress": False, "dsr_ok": True}, 1.4, "A", "c1", ["rsi"]),
        _row("a_short", {"beats_put_stress": False}, 1.6, "A", "c1", ["rsi"], days=50),   # duplicate design
        _row("b", {"regimes_ok": False}, 2.0, "B", "c2"),                                   # robustness gate
        _row("c", {"beats_put_stress": False, "beats_spy_sortino": False}, 1.5, "C", "c3"),  # two gates
        _row("d", {"beats_spy_sortino": False}, 1.0, "D", "c4", ["sizing"]),               # rejected layer
        _row("e", {}, 0.9, "E", "c5"),
        _row("f", {"beats_put_stress": False, "stressed_fills_positive": None}, 1.45, "F", "c6"),  # twin not run
    ]
    w = select(rows, {"rsi": True, "sizing": False}, diversifiers=[{"name": "call", "run_id": "x", "skill_claim": True}])
    assert [r["name"] for r in w["strategies"]] == ["a", "e"]
    assert w["why"]["a_short"].startswith("out: duplicate") and "robustness" in w["why"]["b"]
    assert "not run" in w["why"]["f"]
    assert "2 gates" in w["why"]["c"] and "layer" in w["why"]["d"]
    assert [r["name"] for r in w["diversifiers"]] == ["call"]
    many = [_row(f"r{i}", {}, 2 - i / 10, f"D{i}", f"c{i}", ["rsi"]) for i in range(4)]
    w2 = select(many, {"rsi": True})
    assert [r["name"] for r in w2["strategies"]] == ["r0", "r1"] and "filter already in" in w2["why"]["r2"]


def test_status_levels():
    f = {"days": 100, "sortino": 0.5, "max_drawdown": -0.05}
    assert status(f, -0.10)[0] == "ok"
    assert status({**f, "max_drawdown": -0.14}, -0.20)[0] == "watch"
    assert status({**f, "max_drawdown": -0.14}, -0.10)[0] == "breach"
    assert status({**f, "max_drawdown": -0.30}, None)[0] == "breach"
    assert status({**f, "sortino": -0.2}, -0.10)[0] == "watch"
