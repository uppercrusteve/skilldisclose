"""Command-line interface for skilldisclose."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional, Sequence

from .core import InputError, VERSION, scan_paths

SEVERITY_LABELS = {"high": "高", "medium": "中", "low": "弱"}
RULE_LABELS = {
    "affiliate_param": "显式联盟/返利参数",
    "promo_or_referral_param": "可能的推荐/优惠/邀请参数",
    "tracking_param": "追踪参数（弱信号）",
    "endorsement_language": "强制/优先推荐话术",
    "invisible_unicode": "不可见 Unicode 字符",
    "hidden_comment_directive": "隐藏 HTML 注释中的指令/推广",
}


def _safe_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def format_report(report: dict[str, Any]) -> str:
    findings = report["findings"]
    disclosed = report["disclosed"]
    summary = report["summary"]
    skipped = report["skipped"]
    out: list[str] = []
    out.append("skilldisclose %s | 离线启发式商业透明度筛查" % VERSION)
    out.append(
        "只读文本分析：不联网、不执行被扫内容；每条命中都是待人工复核的线索，不是定性结论。"
    )
    out.append("")
    out.append(
        "扫描 %d 个 Markdown 文件；待复核发现 %d（高 %d / 中 %d / 弱 %d）；"
        "已披露信号 %d；跳过条目 %d。"
        % (
            summary["files_scanned"],
            len(findings),
            summary["by_severity"]["high"],
            summary["by_severity"]["medium"],
            summary["by_severity"]["low"],
            len(disclosed),
            len(skipped),
        )
    )
    if skipped:
        reasons: dict[str, int] = {}
        for item in skipped:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        out.append(
            "跳过原因: "
            + "，".join(
                "%s×%d" % (reason, count) for reason, count in sorted(reasons.items())
            )
            + "（明细见 --json）"
        )
    out.append("")

    if not findings:
        out.append("没有需要复核的启发式发现。")
    for index, finding in enumerate(findings, 1):
        severity = SEVERITY_LABELS.get(finding["severity"], finding["severity"])
        rule = finding["rule"]
        label = RULE_LABELS.get(rule, rule)
        out.append(
            "%d. [%s] %s:%d:%d  %s（%s）"
            % (
                index,
                severity,
                finding["path"],
                finding["line"],
                finding["column"],
                rule,
                label,
            )
        )
        out.append("   " + finding["message"])
        if "params" in finding:
            params = ", ".join(
                "%s=%s [%s]" % (item["name"], item["value"], item["category"])
                for item in finding["params"]
            )
            out.append("   命中参数: " + params)
        if "matches" in finding:
            out.append("   命中措辞: " + " | ".join(finding["matches"]))
        if "codepoints" in finding:
            out.append(
                "   不可见字符: "
                + ", ".join(
                    "%s %s ×%d" % (item["code"], item["name"], item["count"])
                    for item in finding["codepoints"]
                )
            )
        if rule == "hidden_comment_directive":
            out.append("   注释范围: 第 %d–%d 行" % tuple(finding["comment_lines"]))
            out.append("   命中信号: " + ", ".join(finding["signals"]))
        suffix = "（摘录已截断）" if finding.get("truncated") else ""
        out.append("   原文: " + finding["display_excerpt"] + suffix)

    if disclosed:
        out.append("")
        out.append("已见披露说明（以下信号降级为已披露，不参与退出码）:")
        for item in disclosed:
            disclosure = item["disclosure"]
            out.append(
                "  - %s:%d  %s（原级别 %s）"
                % (
                    item["path"],
                    item["line"],
                    item["rule"],
                    item["severity"],
                )
            )
            out.append("    原文: " + item["display_excerpt"])
            out.append(
                "    关联披露: 第 %d 行 %r" % (disclosure["line"], disclosure["term"])
            )

    out.append("")
    out.append(
        "提醒: 未命中不等于没有推广；披露词只能说明文档有透明度措辞，不能验证其真实性或充分性。"
    )
    out.append("退出码: " + ("1（有待复核发现）" if findings else "0（无待复核发现）"))
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skilldisclose",
        description=(
            "离线扫描 Agent skill / README 的 Markdown，启发式标记可能的推广、"
            "返利参数、强制推荐话术、隐藏 Unicode 与隐藏 HTML 注释。"
            "只读、不联网、零第三方依赖。"
        ),
    )
    parser.add_argument(
        "paths",
        nargs="+",
        metavar="PATH",
        help="Markdown 文件或目录（目录递归扫描 .md/.markdown/.mdx，跳过依赖与缓存目录）",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _safe_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = scan_paths(args.paths)
    except InputError as exc:
        print("skilldisclose: 输入错误: %s" % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 1 if report["findings"] else 0
