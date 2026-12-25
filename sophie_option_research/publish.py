"""Publish a study to the Sophie platform's Postgres: the same three tables sophie-option-research wrote
(`option_research.sql`), which sophie-pipeline's data agent reads (`option_research_run`).

Connection: DATABASE_URL (or DB_USER / DB_PASSWORD / DB_HOST / DB_NAME / DB_SSLMODE) from the environment, else
from sophie-pipeline's .env (SOPHIE_PIPELINE_ENV, default F:/workspace/sophie-pipeline/.env). Upserts only.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

SQL = Path(__file__).with_name("option_research.sql")
PIPELINE_ENV = os.environ.get("SOPHIE_PIPELINE_ENV", r"F:\workspace\sophie-pipeline\.env")
# names the old research store used, kept alongside SOPHIE's own so old and new rows read alike
ALIASES = {"sharpe": "sharpe_ratio", "trades": "total_trades", "psr": "probabilistic_sharpe"}


def connect():
    import psycopg2
    from dotenv import dotenv_values

    env = dict(os.environ)
    if not env.get("DATABASE_URL") and not env.get("DB_HOST") and Path(PIPELINE_ENV).is_file():
        env.update({k: v for k, v in dotenv_values(PIPELINE_ENV).items() if v})
    url = env.get("DATABASE_URL") or (
        f"postgresql://{env.get('DB_USER', '')}:{env.get('DB_PASSWORD', '')}@{env.get('DB_HOST', '')}/"
        f"{env.get('DB_NAME', '')}?sslmode={env.get('DB_SSLMODE', 'require')}")
    return psycopg2.connect(url)


def _clean(d: dict) -> str:
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, float) and v != v:
            v = None
        out[k] = v
        if k in ALIASES:
            out[ALIASES[k]] = v
    return json.dumps(out, default=str)


def rows_for(study, store) -> list[dict]:
    """The study's runs as publishable rows: in-sample variants and the holdout."""
    ids = dict(study.data["runs"]["in_sample"] or {})
    if study.data["runs"]["holdout"]:
        ids[f"holdout:{study.data['runs']['holdout']['variant']}"] = study.data["runs"]["holdout"]["run_id"]
    rows = []
    for label, rid in ids.items():
        r = store.get(rid)
        if not r:
            continue
        spec = r["spec"]
        params = spec.get("params", {})
        rows.append({"run_id": rid, "name": f"{study.data['name']}|{label}",
                     "strategy": str(params.get("strategy") or ("short_puts_roll" if spec.get("engine") == "options_roll"
                                                                else spec.get("engine")))[:50],
                     "entry_filter": params.get("entry_filter") or "", "start": spec.get("start"), "end": spec.get("end"),
                     "params": params, "metrics": r["metrics"], "featured": label.startswith("holdout:"),
                     "equity": store.equity(rid)})
    return rows


def publish(study, store, narrative: str = "", model: str = "", conn=None) -> int:
    from psycopg2.extras import execute_values

    rows = rows_for(study, store)
    own = conn is None
    conn = conn or connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(SQL.read_text(encoding="utf-8"))
            for r in rows:
                cur.execute(
                    """INSERT INTO option_research_run (config_hash, biz_date, name, strategy, study_tag, entry_filter,
                           window_start, window_end, params, metrics, is_featured, updated_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,CURRENT_TIMESTAMP)
                       ON CONFLICT (config_hash) DO UPDATE SET biz_date = EXCLUDED.biz_date, name = EXCLUDED.name,
                           study_tag = EXCLUDED.study_tag, entry_filter = EXCLUDED.entry_filter, params = EXCLUDED.params,
                           metrics = EXCLUDED.metrics, is_featured = EXCLUDED.is_featured, updated_at = CURRENT_TIMESTAMP""",
                    (r["run_id"], date.today(), r["name"], r["strategy"], study.data["name"][:50], r["entry_filter"],
                     r["start"], r["end"], json.dumps(r["params"], default=str), _clean(r["metrics"]), r["featured"]))
                eq = r["equity"]
                if eq is not None and len(eq):
                    execute_values(cur, """INSERT INTO option_research_equity (config_hash, biz_date, equity) VALUES %s
                                           ON CONFLICT (config_hash, biz_date) DO UPDATE SET equity = EXCLUDED.equity""",
                                   [(r["run_id"], d.date() if hasattr(d, "date") else d, float(v)) for d, v in eq.items()])
            memo = {"study": study.data, "published_runs": [r["run_id"] for r in rows]}
            cur.execute(
                """INSERT INTO option_research_evaluation (study_key, biz_date, memo, narrative, model, updated_at)
                   VALUES (%s,%s,%s::jsonb,%s,%s,CURRENT_TIMESTAMP)
                   ON CONFLICT (study_key, biz_date) DO UPDATE SET memo = EXCLUDED.memo, narrative = EXCLUDED.narrative,
                       model = EXCLUDED.model, updated_at = CURRENT_TIMESTAMP""",
                (study.data["name"][:50], date.today(), json.dumps(memo, default=str), narrative, model[:50]))
    finally:
        if own:
            conn.close()
    return len(rows)
