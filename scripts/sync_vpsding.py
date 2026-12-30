#!/usr/bin/env python3
"""Daily sync of public VPS叮 live stock, verified coupons, and recent restocks.

Sources (all public read-only endpoints):
- https://vpsding.com/llms.txt
- https://vpsding.com/coupons.md
- https://vpsding.com/mcp (Streamable HTTP JSON-RPC)
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
README_PATH = ROOT / "README.md"
BASE_URL = "https://vpsding.com"
UA = "vpsding-github-sync/1.0 (+https://github.com/0xkaka/vps-guide)"

CST = dt.timezone(dt.timedelta(hours=8))


def curl_get(url: str) -> str:
    cmd = [
        "curl", "-fsSL", "--retry", "3", "--retry-delay", "2",
        "--max-time", "25", "-A", UA, url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return res.stdout


def mcp_call(tool_name: str, arguments: dict) -> str:
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        ensure_ascii=False,
    )
    cmd = [
        "curl", "-fsSL", "--retry", "3", "--retry-delay", "2",
        "--max-time", "25", "-A", UA,
        "-X", "POST", f"{BASE_URL}/mcp",
        "-H", "Content-Type: application/json",
        "-H", "Accept: application/json",
        "-d", payload,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    obj = json.loads(res.stdout)
    if "error" in obj:
        raise RuntimeError(f"MCP error on {tool_name}: {obj['error']}")
    return obj["result"]["content"][0]["text"]


def parse_llms_summary(llms_txt: str) -> dict:
    m_merch = re.search(r"(\d+)\s*家主流商家", llms_txt)
    m_total = re.search(r"(\d+)\+?\s*套餐", llms_txt)
    m_in = re.search(r"当前有货\s*(\d+)\s*款", llms_txt)
    m_cpn = re.search(r"(\d+)\s*个实测官方优惠码", llms_txt)
    return {
        "merchants": int(m_merch.group(1)) if m_merch else 24,
        "total_plans": int(m_total.group(1)) if m_total else 1000,
        "in_stock_plans": int(m_in.group(1)) if m_in else 0,
        "active_coupons": int(m_cpn.group(1)) if m_cpn else 16,
    }


def parse_coupons_json(mcp_coupons_text: str) -> list[dict]:
    items = []
    for line in mcp_coupons_text.splitlines():
        m = re.match(
            r"^- \*\*(.+?)\*\*\s+优惠码\s+`([^`]+)`：(.+?)｜去选套餐：(https://\S+)",
            line.strip(),
        )
        if m:
            items.append(
                {
                    "merchant": m.group(1).strip(),
                    "code": m.group(2).strip(),
                    "note": m.group(3).strip(),
                    "url": m.group(4).strip(),
                }
            )
    return items


def parse_mcp_stock_meta(text: str) -> tuple[int, str]:
    m_cnt = re.search(r"共匹配\s*(\d+)\s*款", text)
    cnt = int(m_cnt.group(1)) if m_cnt else 0
    prices = [float(x) for x in re.findall(r"约\s*\$(\d+(?:\.\d+)?)/月", text)]
    if not prices:
        prices = [float(x) for x in re.findall(r"\$(\d+(?:\.\d+)?)/月", text)]
    min_price = f"${min(prices):.2f}/月" if prices else "-"
    return cnt, min_price


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now_cst = dt.datetime.now(CST)
    date_str = now_cst.strftime("%Y-%m-%d")
    ts_str = now_cst.strftime("%Y-%m-%d %H:%M CST")

    print(f"[sync] Fetching public VPS叮 feeds at {ts_str} ...")
    llms_txt = curl_get(f"{BASE_URL}/llms.txt")
    coupons_md = curl_get(f"{BASE_URL}/coupons.md")
    summary = parse_llms_summary(llms_txt)

    mcp_coupons = mcp_call("get_vps_coupons", {})
    coupons_list = parse_coupons_json(mcp_coupons)
    if len(coupons_list) < 5:
        raise RuntimeError(f"Unexpectedly few coupons parsed: {len(coupons_list)}")

    routes_spec = [
        ("CN2 GIA", "CN2 GIA 精品线路（电信优选）", {"line": "CN2 GIA", "only_in_stock": True, "limit": 15}, f"{BASE_URL}/cn2-gia/"),
        ("9929", "联通 9929 精品线路（三网均衡）", {"line": "9929", "only_in_stock": True, "limit": 15}, f"{BASE_URL}/9929/"),
        ("CMIN2", "移动 CMIN2 高端直连", {"line": "CMIN2", "only_in_stock": True, "limit": 15}, f"{BASE_URL}/cmin2/"),
        ("ISP", "双 ISP 原生住宅家宽 VPS", {"line": "ISP", "only_in_stock": True, "limit": 15}, f"{BASE_URL}/isp/"),
        ("Under5", "月付 $5 以内高性价比低价 VPS", {"max_usd_month": 5, "only_in_stock": True, "limit": 15}, f"{BASE_URL}/cheap/"),
    ]

    route_outputs = []
    route_stats = {}
    for key, title, args, url in routes_spec:
        txt = mcp_call("search_vps_stock", args)
        cnt, min_p = parse_mcp_stock_meta(txt)
        route_stats[key] = {"title": title, "in_stock": cnt, "min_usd_month": min_p, "url": url}
        route_outputs.append((title, cnt, min_p, url, txt))

    restocks_txt = mcp_call("get_recent_restocks", {"limit": 25})

    # 1. Write data/coupons-2026.md
    coupons_doc = (
        f"<!-- Auto-synced daily by GitHub Actions from https://vpsding.com/coupons.md -->\n"
        f"> **自动同步日期**：{date_str}（每日自动同步，分钟级实时折后价请以 [VPS叮 优惠码中心](https://vpsding.com/coupons/) 为准）\n\n"
        + coupons_md.strip()
        + "\n"
    )
    (DATA_DIR / "coupons-2026.md").write_text(coupons_doc, encoding="utf-8")

    # 2. Write data/coupons-2026.json
    coupons_json = {
        "source": "VPS叮 (https://vpsding.com/coupons/)",
        "mcp_endpoint": f"{BASE_URL}/mcp",
        "updated_date": date_str,
        "active_code_count": len(coupons_list),
        "expired_warnings": [
            {
                "merchant": "搬瓦工 BandwagonHost",
                "code": "BWHCGLUKKB",
                "status": "expired_in_2026",
                "note": "老牌 6.77% 循环码已于 2026 年结账失效，目前官网无长期公开通用码，请以年付折扣与限量版补货为主。",
                "url": f"{BASE_URL}/bandwagon/",
            }
        ],
        "coupons": coupons_list,
    }
    (DATA_DIR / "coupons-2026.json").write_text(
        json.dumps(coupons_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 3. Write data/in-stock-cn-routes.md
    lines = [
        f"# {date_str[:4]} 海外优化线路 VPS 每日实时有货快照（{date_str}）",
        "",
        f"> **数据源**：[VPS叮 实时库存监控]({BASE_URL}/)（覆盖 **{summary['merchants']}** 家主流商家、**{summary['total_plans']}** 款套餐、当前有货 **{summary['in_stock_plans']}** 款）",
        f"> **同步方式**：由 GitHub Actions 每日调用只读 MCP Server (`{BASE_URL}/mcp`) 自动更新；分钟级实时库存与补货秒推见 [vpsding.com]({BASE_URL}/) 与 [@vpsding](https://t.me/vpsding)。",
        "",
        "## 今日各线路在售概览",
        "",
        "| 线路 / 场景 | 今日在售数量 | 在售最低价 | 实时筛选入口 |",
        "|---|---:|---:|---|",
    ]
    for title, cnt, min_p, url, _ in route_outputs:
        lines.append(f"| **{title}** | {cnt} 款 | {min_p} | [查看全部实时库存 →]({url}) |")
    lines.append("")

    for title, cnt, min_p, url, txt in route_outputs:
        lines.extend([
            "---",
            "",
            f"## {title}（当前有货 {cnt} 款 · 最低 {min_p}）",
            "",
            f"> 完整实时列表：[点击直达 VPS叮 专题页]({url})",
            "",
            txt.strip(),
            "",
        ])
    (DATA_DIR / "in-stock-cn-routes.md").write_text("\n".join(lines), encoding="utf-8")

    # 4. Write data/recent-restocks.md
    restock_doc = "\n".join([
        f"# {date_str[:4]} 海外热门 VPS 近 7 天补货记录快照（{date_str}）",
        "",
        f"> **数据源**：[VPS叮 全网补货记录]({BASE_URL}/restock/) · 秒级推送频道 [@vpsding](https://t.me/vpsding) · 精准定向订阅 [@vpsding_bot](https://t.me/vpsding_bot)",
        f"> **自动同步日期**：{date_str}",
        "",
        restocks_txt.strip(),
        "",
    ])
    (DATA_DIR / "recent-restocks.md").write_text(restock_doc, encoding="utf-8")

    # 5. Write data/snapshot.json
    snapshot = {
        "source": "VPS叮 (https://vpsding.com/)",
        "updated_date": date_str,
        "summary": summary,
        "routes": route_stats,
        "active_coupons_count": len(coupons_list),
        "endpoints": {
            "home": f"{BASE_URL}/",
            "coupons": f"{BASE_URL}/coupons/",
            "restock": f"{BASE_URL}/restock/",
            "ip_lab": f"{BASE_URL}/ip/",
            "init_prompt": f"{BASE_URL}/init/",
            "calc": f"{BASE_URL}/calc/",
            "bench": f"{BASE_URL}/bench/",
            "llms_txt": f"{BASE_URL}/llms.txt",
            "mcp": f"{BASE_URL}/mcp",
            "wikidata": "https://www.wikidata.org/wiki/Q143304231",
        },
        "latest_monthly_report": {
            "month": "2026-12",
            "title": "2026 年 12 月海外优化线路 VPS 行情、补货与 IP 纯净度实测月报（1,008 款套餐数据）",
            "canonical_url": f"{BASE_URL}/blog/articles/2026-12-overseas-vps-market-restock-data-report",
            "github_mirror": "reports/2026-12-vps-market-report.md",
        },
    }
    (DATA_DIR / "snapshot.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 6. Update AUTO block in README.md
    readme = README_PATH.read_text(encoding="utf-8")
    start_tag = "<!-- AUTO:LIVE_SNAPSHOT:START -->"
    end_tag = "<!-- AUTO:LIVE_SNAPSHOT:END -->"
    auto_block = "\n".join([
        start_tag,
        f"## 📊 每日自动同步实时数据快照（最近同步：{date_str}）",
        "",
        f"> 本区块与 `data/` 目录下的数据文件由 GitHub Actions 每日自动调用 [VPS叮 MCP Server]({BASE_URL}/mcp) 同步更新（覆盖 **{summary['merchants']}** 家商家 · **{summary['total_plans']}** 款套餐 · 今日有货 **{summary['in_stock_plans']}** 款 · **{len(coupons_list)}** 枚实测有效官方优惠码）。",
        "",
        "| 实时数据资产 / 一手报告 | 今日快照亮点 | GitHub 开源直读 | 官网分钟级实时版 |",
        "|---|---|---|---|",
        f"| **三网优化与低价有货快照** | CN2 GIA {route_stats['CN2 GIA']['in_stock']} 款（{route_stats['CN2 GIA']['min_usd_month']}起）· 9929 {route_stats['9929']['in_stock']} 款（{route_stats['9929']['min_usd_month']}起）· 双 ISP {route_stats['ISP']['in_stock']} 款 | [data/in-stock-cn-routes.md](data/in-stock-cn-routes.md) | [vpsding.com]({BASE_URL}/) |",
        f"| **{summary['merchants']} 家官方优惠码清单（含搬瓦工失效核验）** | {len(coupons_list)} 枚实测循环/活动码 + 官方直降规律（Markdown + JSON） | [data/coupons-2026.md](data/coupons-2026.md) · [JSON](data/coupons-2026.json) | [vpsding.com/coupons/]({BASE_URL}/coupons/) |",
        f"| **近 7 天热门补货时间线** | 最新 25 条实测补货记录与当前有货状态 | [data/recent-restocks.md](data/recent-restocks.md) | [vpsding.com/restock/]({BASE_URL}/restock/) |",
        f"| **📈 2026 年 12 月一手行业数据月报** | 基于 1,008 款套餐 · 8,900 条订阅 · 12,823 次 IP 纯净度与 3,518 次 Claude 分流泄漏实测 | [reports/2026-12-vps-market-report.md](reports/2026-12-vps-market-report.md) | [博客原文]({BASE_URL}/blog/articles/2026-12-overseas-vps-market-restock-data-report) |",
        f"| **🆓 2026 免费服务器 / 免费 VPS 大全与避坑榜** | 核验 Oracle 2C12G / AWS $200 / GCP / 免卡容器 / 学生券 + 曝光 ClawCloud Run 停服与 DO 学生包下线 | [reports/2026-free-vps-guide.md](reports/2026-free-vps-guide.md) | [交互教程大全]({BASE_URL}/free-vps/) |",
        end_tag,
    ])
    if start_tag in readme and end_tag in readme:
        readme = re.sub(
            re.escape(start_tag) + r".*?" + re.escape(end_tag),
            auto_block,
            readme,
            flags=re.S,
        )
    else:
        marker = "\n---\n\n## 一、"
        assert marker in readme, "README insertion anchor not found"
        readme = readme.replace(marker, f"\n---\n\n{auto_block}\n\n---\n\n## 一、", 1)

    README_PATH.write_text(readme, encoding="utf-8")
    print(f"[sync] DONE! plans={summary['total_plans']}, in_stock={summary['in_stock_plans']}, coupons={len(coupons_list)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
