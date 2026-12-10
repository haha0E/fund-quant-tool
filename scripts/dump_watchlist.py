#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读输出 FQT 持仓基金与最新报告期前十大重仓股名单（供量化每周新闻哨兵使用，不含份额/成本）。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "workbench.db"


def main() -> int:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        holdings = [dict(r) for r in conn.execute(
            "SELECT code, name, domain_tags FROM fund WHERE pool_type='holding' ORDER BY code"
        )]
        stocks: dict[str, list[str]] = {}
        for f in holdings:
            rd_row = conn.execute(
                "SELECT MAX(report_date) AS rd FROM fund_holding WHERE code=?", (f["code"],)
            ).fetchone()
            rd = rd_row["rd"] if rd_row and rd_row["rd"] else ""
            f["report_date"] = rd
            rows = [dict(r) for r in conn.execute(
                "SELECT stock_code, stock_name, weight FROM fund_holding WHERE code=? AND report_date=? ORDER BY weight DESC",
                (f["code"], rd),
            )] if rd else []
            f["top_holdings"] = rows
            for r in rows:
                sn = r["stock_name"] or r["stock_code"]
                stocks.setdefault(sn, []).append(f["code"])
        print(json.dumps({"holding_funds": holdings, "unique_stocks": sorted(stocks.keys())}, ensure_ascii=False, indent=2))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
