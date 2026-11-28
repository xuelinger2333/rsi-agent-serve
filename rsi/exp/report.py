"""由各次运行的 manifest.json 和 metrics.json 重新生成 results/INDEX.md。"""
from __future__ import annotations

import json

from rsi.paths import RESULTS_DIR


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3g}" if abs(v) < 100 else f"{v:.1f}"
    return "" if v is None else str(v)


def collect() -> list[dict]:
    rows = []
    for mf in sorted(RESULTS_DIR.glob("*/runs/*/manifest.json")):
        if mf.parts[-4] == "_scratch":
            continue
        man = json.loads(mf.read_text(encoding="utf-8"))
        met_f = mf.with_name("metrics.json")
        head = json.loads(met_f.read_text(encoding="utf-8")).get("headline", {}) if met_f.exists() else {}
        rows.append({"man": man, "head": head, "rel": mf.parent.relative_to(RESULTS_DIR).as_posix()})
    return rows


def write_index() -> str:
    rows = collect()
    out = ["# 实验结果索引", "",
           "由 `./run.sh report` 自动生成，不要手改。每个实验的问题和当前结论见各目录下的 README.md。", ""]
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["man"]["exp_id"], []).append(r)
    if not rows:
        out.append("还没有运行记录。")
    for exp_id in sorted(by):
        rs = sorted(by[exp_id], key=lambda r: r["man"]["started"], reverse=True)
        out += [f"## {exp_id} — {rs[0]['man'].get('title', '')}", "",
                "| 开始时间 | 机器 | 提交 | 种子 | 改动的配置 | 标定 | 状态 | 主指标 | 数值 | 对照 | 对照值 | 相对变化 | 结论 | 目录 |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rs:
            m, h = r["man"], r["head"]
            cal = m["calibration"]["name"] + ("（占位）" if m["calibration"].get("placeholder") else "")
            delta = h.get("delta_pct")
            out.append("| " + " | ".join([
                m["started"].replace("T", " "), m["machine"],
                m["git_sha"] + ("*" if m.get("git_dirty") else ""), str(m["seed"]), " ".join(f"{k}={v}" for k, v in (m.get("overrides") or {}).items()), cal, m["status"],
                _fmt(h.get("metric")), _fmt(h.get("value")), _fmt(h.get("baseline")),
                _fmt(h.get("baseline_value")), f"{delta:+.1f}%" if isinstance(delta, (int, float)) else "",
                _fmt(h.get("verdict")), f"[打开]({r['rel']}/summary.md)"]) + " |")
        out.append("")
    text = "\n".join(out) + "\n"
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "INDEX.md").write_text(text, encoding="utf-8", newline="\n")
    return text
