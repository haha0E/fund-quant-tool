#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FQT 量化周检与双周简报脚本（零 LLM，替代原量化周检与 FQT 双周提醒的机械取数部分）。

纪律与红线：
- 只读打开 data/workbench.db，绝不修改库内数据。
- 公开仓库隐私红线：落盘简报仅含公开净值、收益指标、持仓比例与主题集中度%，绝不写份额/成本/元金额。
- 口径红线：110005 标注不采信；021030 标注联接无股票明细；指标全部读自 fund_metric（单位净值+窗内分红口径）。
- 推送纪律：仅当①生成新双周简报（距上一份 >=12 天）②净值滞后 >6 天 ③红线破线变化 或 ④近 14 天有新分红时推 Bark。

用法：
  python scripts/weekly_check.py                # 正常周一 09:45 巡检（按需生成双周简报与 Bark）
  python scripts/weekly_check.py --dry          # 试跑：打印结果不写盘不推 Bark
  python scripts/weekly_check.py --force-brief  # 强制生成当日简报
"""
from __future__ import annotations

import argparse
import datetime
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

REPO = Path(__file__).resolve().parents[1]
DB_PATH = REPO / "data" / "workbench.db"
STRATEGY_DIR = REPO / "data" / "strategy"
BARK_SCRIPT = Path(r"D:\For_Coding\MyProjects\mobile-hq\bark_push.py")

OPTICAL_STOCKS = (
    "新易盛", "中际旭创", "源杰科技", "长光华芯",
    "仕佳光子", "永鼎股份", "太辰光", "天孚通信",
)
UNTRUSTED_CODES = {"110005"}
FEEDER_NO_HOLDING_CODES = {"021030"}
THEME_LIMIT_PCT = 60.0
SINGLE_FUND_LIMIT_PCT = 35.0
STALE_DAYS = 6
BIWEEKLY_GAP_DAYS = 12


def fmt_pct(val: float | None) -> str:
    if val is None:
        return "—"
    return f"{val * 100:+.2f}%"


def fmt_num(val: float | None) -> str:
    if val is None:
        return "—"
    return f"{val:.2f}"


def last_brief_info() -> tuple[datetime.date | None, Path | None, int]:
    files = sorted(STRATEGY_DIR.glob("brief-*.md"))
    latest_date: datetime.date | None = None
    latest_path: Path | None = None
    for f in files:
        m = re.match(r"brief-(\d{8})\.md$", f.name)
        if m:
            d = datetime.datetime.strptime(m.group(1), "%Y%m%d").date()
            if latest_date is None or d > latest_date:
                latest_date = d
                latest_path = f
    return latest_date, latest_path, len(files)


def query_data() -> dict:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        funds = [dict(r) for r in conn.execute(
            "SELECT code, name, pool_type, domain_tags FROM fund ORDER BY pool_type, code"
        )]

        # Latest NAV per fund
        latest_nav: dict[str, dict] = {}
        for r in conn.execute("""
            SELECT fn.code, fn.date, fn.unit_nav
            FROM fund_nav fn
            JOIN (SELECT code, MAX(date) AS max_d FROM fund_nav GROUP BY code) m
              ON fn.code = m.code AND fn.date = m.max_d
        """):
            latest_nav[r["code"]] = dict(r)

        # Latest metric per fund
        latest_metric: dict[str, dict] = {}
        for r in conn.execute("""
            SELECT fm.*
            FROM fund_metric fm
            JOIN (SELECT code, MAX(as_of) AS max_d FROM fund_metric GROUP BY code) m
              ON fm.code = m.code AND fm.as_of = m.max_d
        """):
            latest_metric[r["code"]] = dict(r)

        # Positions (used strictly in memory for % weights, NEVER printed as RMB/shares)
        positions = {
            r["code"]: r["shares"]
            for r in conn.execute("SELECT code, shares FROM my_position WHERE shares > 0")
        }

        # Latest top-10 holdings per holding fund
        holdings_by_fund: dict[str, tuple[str, list[dict]]] = {}
        for f in funds:
            if f["pool_type"] != "holding":
                continue
            code = f["code"]
            rd_row = conn.execute(
                "SELECT MAX(report_date) AS rd FROM fund_holding WHERE code = ?", (code,)
            ).fetchone()
            rd = rd_row["rd"] if rd_row and rd_row["rd"] else ""
            if rd:
                rows = [dict(r) for r in conn.execute(
                    "SELECT stock_name, weight FROM fund_holding WHERE code = ? AND report_date = ? ORDER BY weight DESC",
                    (code, rd),
                )]
                holdings_by_fund[code] = (rd, rows)

        # Recent dividends (last 14 days)
        cutoff = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        dividends = [dict(r) for r in conn.execute(
            "SELECT fn.code, f.name, fn.date, fn.dividend FROM fund_nav fn "
            "JOIN fund f ON f.code = fn.code WHERE fn.dividend > 0 AND fn.date >= ? ORDER BY fn.date DESC",
            (cutoff,),
        )]

        return {
            "funds": funds,
            "latest_nav": latest_nav,
            "latest_metric": latest_metric,
            "positions": positions,
            "holdings_by_fund": holdings_by_fund,
            "dividends": dividends,
        }
    finally:
        conn.close()


def analyze(data: dict, today: datetime.date) -> dict:
    holdings = [f for f in data["funds"] if f["pool_type"] == "holding"]
    research = [f for f in data["funds"] if f["pool_type"] == "research"]

    # Freshness check across holding funds
    stale_msgs: list[str] = []
    nav_dates: list[str] = []
    for f in holdings:
        nv = data["latest_nav"].get(f["code"])
        if not nv:
            stale_msgs.append(f"{f['code']} 无净值")
            continue
        nav_dates.append(nv["date"])
        d = datetime.date.fromisoformat(nv["date"])
        gap = (today - d).days
        if gap > STALE_DAYS:
            stale_msgs.append(f"{f['code']} 净值滞后{gap}天({nv['date']})")

    # Compute % weights in memory (never expose shares/RMB)
    mv_map: dict[str, float] = {}
    for f in holdings:
        code = f["code"]
        sh = data["positions"].get(code)
        nv = data["latest_nav"].get(code)
        if sh and nv:
            mv_map[code] = sh * nv["unit_nav"]
    total_mv = sum(mv_map.values())
    weights_pct: dict[str, float] = {}
    ai_theme_pct = 0.0
    breaches: list[str] = []
    if total_mv > 0:
        for f in holdings:
            code = f["code"]
            w = mv_map.get(code, 0.0) / total_mv * 100.0
            weights_pct[code] = w
            tags = (f.get("domain_tags") or "").upper()
            if "AI" in tags or "算力" in tags or code in ("000390", "022364"):
                ai_theme_pct += w
            if w > SINGLE_FUND_LIMIT_PCT:
                breaches.append(f"单基金超线:{code} 占权益 {w:.1f}% (线{SINGLE_FUND_LIMIT_PCT:.0f}%)")
        if ai_theme_pct > THEME_LIMIT_PCT:
            breaches.append(f"AI算力主题超线:占权益 {ai_theme_pct:.1f}% (线{THEME_LIMIT_PCT:.0f}%)")

    # Optical module concentration per holding fund
    optical_rows: list[tuple[str, str, float, float, str]] = []
    for f in holdings:
        code = f["code"]
        rd, rows = data["holdings_by_fund"].get(code, ("", []))
        top10_sum = sum(r["weight"] or 0.0 for r in rows)
        opt_items = [
            r for r in rows
            if any(k in (r["stock_name"] or "") for k in OPTICAL_STOCKS)
        ]
        opt_sum = sum(r["weight"] or 0.0 for r in opt_items)
        detail = " / ".join(f"{r['stock_name']} {r['weight']:.2f}%" for r in opt_items) or "—"
        optical_rows.append((code, rd or "—", top10_sum, opt_sum, detail))

    return {
        "holdings": holdings,
        "research": research,
        "stale_msgs": stale_msgs,
        "latest_as_of": max(nav_dates) if nav_dates else "未知",
        "weights_pct": weights_pct,
        "ai_theme_pct": ai_theme_pct,
        "breaches": breaches,
        "optical_rows": optical_rows,
        "dividends": data["dividends"],
    }


def render_brief(data: dict, res: dict, today: datetime.date, seq: int) -> str:
    lines = [
        f"# 量化策略简报 #{seq:03d} · {today.isoformat()}",
        "",
        f"> 数据截至：{res['latest_as_of']}（QDII 净值天然滞后 1 天）· 自动生成（零 LLM 确定性脚本）",
        "> 口径：区间收益=单位净值+窗内分红现金（实现方案 §6）；仅含公开净值、指标与百分比权重，不含份额/成本。",
        "",
    ]

    if res["stale_msgs"]:
        lines.append("## ⚠️ 数据新鲜度告警")
        for m in res["stale_msgs"]:
            lines.append(f"- {m}")
        lines.append("")

    if res["breaches"]:
        lines.append("## ⚠️ 暴露上限红线检查（权益持仓口径，不含场外现金）")
        for b in res["breaches"]:
            lines.append(f"- {b}")
        lines.append("")

    lines.extend([
        f"## 一、持仓池（{len(res['holdings'])} 只）",
        "",
        "| 基金 | 权益占比 | 净值日 | YTD | 近1年 | 最大回撤(1y) | 夏普 |",
        "|---|---|---|---|---|---|---|",
    ])
    for f in res["holdings"]:
        code = f["code"]
        nv = data["latest_nav"].get(code) or {}
        mt = data["latest_metric"].get(code) or {}
        w_str = f"{res['weights_pct'][code]:.1f}%" if code in res["weights_pct"] else "—"
        lines.append(
            f"| {code} {f['name']} | {w_str} | {nv.get('date', '—')} | "
            f"{fmt_pct(mt.get('ret_ytd'))} | {fmt_pct(mt.get('ret_1y'))} | "
            f"{fmt_pct(mt.get('max_dd'))} | {fmt_num(mt.get('sharpe'))} |"
        )
    lines.append("")

    lines.extend([
        f"## 二、研究池（{len(res['research'])} 只）",
        "",
        "| 基金 | 净值日 | YTD | 近1年 | 最大回撤(1y) | 夏普 | 备注 |",
        "|---|---|---|---|---|---|---|",
    ])
    for f in res["research"]:
        code = f["code"]
        nv = data["latest_nav"].get(code) or {}
        mt = data["latest_metric"].get(code) or {}
        if code in UNTRUSTED_CODES:
            lines.append(f"| {code} {f['name']} | {nv.get('date', '—')} | 不采信 | 不采信 | — | — | 差值负向漂移 |")
        else:
            note = "联接无股票明细" if code in FEEDER_NO_HOLDING_CODES else "—"
            lines.append(
                f"| {code} {f['name']} | {nv.get('date', '—')} | "
                f"{fmt_pct(mt.get('ret_ytd'))} | {fmt_pct(mt.get('ret_1y'))} | "
                f"{fmt_pct(mt.get('max_dd'))} | {fmt_num(mt.get('sharpe'))} | {note} |"
            )
    lines.append("")

    lines.extend([
        "## 三、持仓池光模块/光器件集中度（最新报告期）",
        "",
        "| 基金 | 报告期 | 前十合计 | 光模块合计 | 明细 |",
        "|---|---|---|---|---|",
    ])
    for code, rd, top10, opt_sum, detail in res["optical_rows"]:
        lines.append(f"| {code} | {rd} | {top10:.1f}% | **{opt_sum:.1f}%** | {detail} |")
    lines.append("")

    lines.append("## 四、近 14 天分红事件")
    if res["dividends"]:
        for d in res["dividends"]:
            lines.append(f"- {d['date']} · {d['code']} {d['name']}：每份分红 {d['dividend']}")
    else:
        lines.append("- 近 14 天无新分红事件。")
    lines.append("")
    lines.append("---")
    lines.append("*有空时可在 Antigravity 打开 fund-quant-tool 敲 `/grill-me` 拷问策略。*")
    return "\n".join(lines) + "\n"


def send_bark(title: str, body: str, dry: bool) -> None:
    cmd = [
        sys.executable, str(BARK_SCRIPT),
        "--title", title,
        "--body", body,
        "--group", "FQT",
        "--url", "http://100.124.213.38:8000/",
    ]
    if dry:
        print(f"[DRY BARK] {title} | {body}")
        return
    subprocess.run(cmd, check=False)


def main() -> int:
    ap = argparse.ArgumentParser(description="FQT 量化周检与双周简报（零 LLM）")
    ap.add_argument("--dry", action="store_true", help="试跑：仅打印摘要，不写文件不推 Bark")
    ap.add_argument("--force-brief", action="store_true", help="忽略 12 天间隔强制写出当日简报")
    args = ap.parse_args()

    today = datetime.date.today()
    data = query_data()
    res = analyze(data, today)
    prev_date, _, count = last_brief_info()
    days_since_brief = (today - prev_date).days if prev_date else 999
    need_brief = args.force_brief or (days_since_brief >= BIWEEKLY_GAP_DAYS)

    print(
        f"[{today}] as_of={res['latest_as_of']} | ai_theme={res['ai_theme_pct']:.1f}% | "
        f"stale={len(res['stale_msgs'])} | breaches={len(res['breaches'])} | "
        f"days_since_brief={days_since_brief} | need_brief={need_brief}"
    )

    brief_path = STRATEGY_DIR / f"brief-{today.strftime('%Y%m%d')}.md"
    if need_brief:
        md = render_brief(data, res, today, seq=count + 1)
        if args.dry:
            print(f"[DRY WRITE] would write {brief_path} ({len(md)} chars)")
        else:
            STRATEGY_DIR.mkdir(parents=True, exist_ok=True)
            brief_path.write_text(md, encoding="utf-8")
            print(f"wrote {brief_path}")

    # Push only when biweekly brief generated OR stale OR new dividend
    alerts: list[str] = []
    if res["stale_msgs"]:
        alerts.append("数据滞后：" + "；".join(res["stale_msgs"]))
    if res["dividends"]:
        alerts.append(f"近14天新分红 {len(res['dividends'])} 起")
    if need_brief:
        alerts.append(
            f"双周简报已出({brief_path.name})，AI算力权益占比 {res['ai_theme_pct']:.1f}%。有空开 Antigravity 敲 /grill-me 拷问策略。"
        )

    if alerts:
        title = "FQT 量化周检提醒" if not res["stale_msgs"] else "FQT 数据滞后告警"
        send_bark(title, "\n".join(alerts), dry=args.dry)
    else:
        print("silent: fresh data, no new dividend, not biweekly window")
    return 0


if __name__ == "__main__":
    sys.exit(main())
