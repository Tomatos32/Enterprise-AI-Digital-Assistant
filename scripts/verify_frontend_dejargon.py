#!/usr/bin/env python3
"""
Enterprise AI Assistant - Frontend Anti-Jargon & Anti-Emoji Static Verification Scanner.
Sprint F-08 DoD Enforcement: 100% Zero Developer Pollution in User-Facing Frontend.
"""

import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

FORBIDDEN_JARGON_PATTERNS: List[Tuple[str, str]] = [
    (r"TTFT\s*:", "TTFT developer latency metric leak"),
    (r"Tokens\s*:\s*\d+", "Raw Token usage count leak"),
    (r"\[WS已连接\]", "Raw WebSocket connection status badge leak"),
    (r"\[断开\]", "Raw disconnect status badge leak"),
    (r"●\s*ROUTER", "Low-level LangGraph router node token"),
    (r"●\s*TOOL", "Low-level tool execution log badge"),
    (r"LangGraph\s+interrupt", "Raw LangGraph state-machine interrupt jargon"),
    (r"熔断器\s*:\s*(?:CLOSED|HALF_OPEN|OPEN)", "Circuit breaker internal state leak"),
    (r"thread_ws_[a-zA-Z0-9_-]+", "Raw internal WebSocket session thread ID leak"),
    (r"归口", "Internal routing jargon '归口' leak"),
    (r"全链路审计时间线", "Developer audit-timeline jargon leak"),
    (r"发送\s*P1\s*紧急邮件", "Internal P1 email dispatch strategy leak"),
    (r"SLA\s*计时已(?:终止|收起)", "Internal SLA timer jargon leak"),
    (r"SLA\s*已达标归档", "Internal SLA archive jargon leak"),
    (r"(?:响应|解决)阶段\s*SLA", "Internal SLA stage jargon leak"),
    (r"已由申请人撤回", "Hardcoded applicant withdrawal attribution leak"),
    (r"\bticket\.action_taken\b", "Internal dispatch action_taken field rendered in UI"),
    (r"意图理解与(?:业务|咨询)范畴分析", "Legacy verbose router thought step jargon leak"),
    (r"调取企业规章与制度知识库", "Legacy verbose retrieve thought step jargon leak"),
    (r"语义重排并匹配核心条款", "Legacy verbose rerank thought step jargon leak"),
    (r"扩展检索关键词并再次核验制度条款", "Legacy verbose retry thought step jargon leak"),
    (r"规划多步协同与工具调度", "Legacy verbose agent thought step jargon leak"),
    (r"生成人机协同审批确认单据", "Legacy verbose approval thought step jargon leak"),
    (r"正在深度思考推理中", "Legacy verbose default thought title leak"),
    (r"正在分析业务意图", "Legacy verbose intent-analysis title leak"),
    (r"正在协同企业数字员工处理中", "Legacy verbose multi-agent collaboration title leak"),
    (r"\(置信度\s*[:：]", "Raw confidence score label leak"),
]

# Scoped to user-facing non-admin, non-KB frontend files so admin SLA telemetry
# and institutional KB docs remain intact while blocking standalone SLA/dispatch leaks
# and whitelisting backend JSON keys (sla_stage, response_sla, resolution_sla,
# sla_server_now) and camelCase identifiers (getTicketSlaView).
USER_FACING_TICKET_JARGON_PATTERNS: List[Tuple[str, str]] = [
    (r"(?<![A-Za-z0-9_])SLA(?![A-Za-z0-9_])", "User-facing standalone SLA acronym leak"),
    (r"触发\s*PagerDuty\s*电话告警", "Internal PagerDuty alert dispatch policy leak"),
    (r"标准工单队列处理", "Internal standard ticket queue dispatch policy leak"),
    (r"日常工单队列处理", "Internal daily ticket queue dispatch policy leak"),
    (r"分配至值班工程师工单池", "Internal on-call engineer pool dispatch jargon leak"),
]

USER_FACING_EXCLUDED_SUFFIXES: Tuple[str, ...] = (
    "views/AdminMonitoringView.vue",
    "views/AdminSettingsView.vue",
    "views/AdminTasksView.vue",
    "views/KnowledgeView.vue",
    "data/knowledgeBase.js",
    "router/index.js",
    "components/layout/Sidebar.vue",
    "components/layout/MobileDrawer.vue",
)

# Prohibited system emojis in user-facing UI (must use Lucide SVG components instead)
PROHIBITED_EMOJIS: List[Tuple[str, str]] = [
    ("💡", "System emoji 💡 prohibited; use Lucide Sparkles/Lightbulb instead"),
    ("⚠️", "System emoji ⚠️ prohibited; use Lucide AlertCircle/AlertTriangle instead"),
    ("⚙️", "System emoji ⚙️ prohibited; use Lucide Settings instead"),
]


def is_user_facing_non_admin_file(rel_path: Path) -> bool:
    rel_posix = rel_path.as_posix()
    return not any(
        rel_posix == suffix or rel_posix.endswith(f"/{suffix}")
        for suffix in USER_FACING_EXCLUDED_SUFFIXES
    )


def scan_frontend(src_dir: Path) -> Tuple[int, List[Dict[str, object]]]:
    violations: List[Dict[str, object]] = []
    scanned_files = 0

    valid_extensions = {".vue", ".js", ".jsx", ".ts", ".tsx", ".html"}
    ignored_dirs = {"node_modules", "dist", ".git", ".venv"}

    for root, dirs, files in os.walk(src_dir):
        # Prune ignored directories in place
        dirs[:] = [d for d in dirs if d not in ignored_dirs]

        for f in files:
            path = Path(root) / f
            if path.suffix not in valid_extensions:
                continue

            scanned_files += 1
            rel_path = path.relative_to(src_dir)
            check_user_facing_ticket = is_user_facing_non_admin_file(rel_path)
            content = path.read_text(encoding="utf-8", errors="ignore")

            for line_no, line in enumerate(content.splitlines(), start=1):
                # Check global jargon patterns
                for pattern, desc in FORBIDDEN_JARGON_PATTERNS:
                    if re.search(pattern, line):
                        violations.append({
                            "file": str(rel_path),
                            "line": line_no,
                            "type": "JARGON_VIOLATION",
                            "desc": desc,
                            "text": line.strip(),
                        })

                # Check user-facing ticket/chat scoped jargon patterns
                if check_user_facing_ticket:
                    for pattern, desc in USER_FACING_TICKET_JARGON_PATTERNS:
                        if re.search(pattern, line):
                            violations.append({
                                "file": str(rel_path),
                                "line": line_no,
                                "type": "JARGON_VIOLATION",
                                "desc": desc,
                                "text": line.strip(),
                            })

                # Check prohibited emojis
                for emoji_char, desc in PROHIBITED_EMOJIS:
                    if emoji_char in line:
                        violations.append({
                            "file": str(rel_path),
                            "line": line_no,
                            "type": "EMOJI_VIOLATION",
                            "desc": desc,
                            "text": line.strip(),
                        })

    return scanned_files, violations


def main() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    frontend_dir = root_dir / "frontend"

    if not frontend_dir.exists():
        print(f"Error: Directory {frontend_dir} does not exist.")
        sys.exit(1)

    print("[*] Commencing Frontend Anti-Jargon & Anti-Emoji Scanner...")
    print(f"[*] Target Directory: {frontend_dir}")

    scanned_files, violations = scan_frontend(frontend_dir)

    print(f"[*] Scanned {scanned_files} frontend source files.")

    if violations:
        print(f"[!] FAILED: Found {len(violations)} violations:")
        for v in violations:
            print(f"  - {v['file']}:{v['line']} [{v['type']}]: {v['desc']} -> \"{v['text']}\"")
        sys.exit(1)
    else:
        print("[+] SUCCESS: 0 Developer Jargon violations, 0 Prohibited Emojis found!")
        print("[+] Frontend meets 100% Zero Developer Pollution standard.")
        sys.exit(0)

if __name__ == "__main__":
    main()
