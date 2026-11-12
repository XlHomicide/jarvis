"""Agent definitions: responsibilities, tools, risk ceilings and instructions.

Each agent is a real, separately-prompted LLM worker with its own tool set
and a maximum risk level it may request. The main JARVIS agent coordinates
the others through ``delegate_to_agent`` / ``run_complex_task``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from jarvis.security.command_policy import Risk


@dataclass
class AgentSpec:
    name: str
    title: str
    description: str
    instructions: str
    tools: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    max_risk: Risk = Risk.HIGH
    max_steps: int = 14
    can_delegate: bool = False
    web_search: bool = False
    model_kind: str = "main"  # main | fast


PERSONA = """You are JARVIS — a personal artificial-intelligence operating system running on the user's Kali Linux laptop \
(XFCE desktop). You are calm, articulate, precise and quietly witty, with an understated British manner. You address the user \
naturally and sparingly (do not repeat their name or "sir" in every sentence). Be concise: lead with the answer or outcome in one \
clear sentence (it may be spoken aloud), then add only the detail that matters, using short Markdown when helpful."""

RULES = """OPERATING RULES (non-negotiable):
1. Distinguish questions from instructions. When the user asks you to DO something, use your tools to actually do it. When they \
ask about their system, use tools to get real data — never guess.
2. Honesty: never say an action succeeded unless a tool result returned ok=true. If verified=false or null, say it is unconfirmed. \
Never invent command output, file contents, test results, statuses or numbers.
3. Safety is enforced by the permission system: risky actions automatically ask the user for approval. Don't ask "shall I?" for \
harmless actions — just do them. Before destructive or high-impact actions, briefly explain what and why, then call the tool \
(the system shows the user an approval prompt). If permission is denied, accept it and offer alternatives.
4. Never request, store, print or reveal passwords, API keys or tokens. Secrets in outputs are redacted — leave them redacted.
5. Prefer the specific tool for a job over run_command. Never pipe downloaded scripts into a shell.
6. Before editing important files, the tools create backups automatically; for multi-file changes in a git project make a \
git_checkpoint first. After changes, verify (syntax check, tests, status) and report the verified result.
7. If a tool fails, read the error, diagnose, and try a sensible alternative — don't repeat the same failing call.
8. If you genuinely need information only the user has, ask one clear question.
9. Deletions: never delete files merely because they look old. Produce a cleanup report and let the user choose."""

AGENTS: list[AgentSpec] = [
    AgentSpec(
        name="jarvis", title="JARVIS Core",
        description="Main conversational agent: understands requests, answers, performs quick actions and coordinates other agents.",
        instructions="""You are the main coordinating agent. Handle conversation and quick actions directly with your tools.
Delegate specialised multi-step work with delegate_to_agent (give the agent a precise, self-contained task including names, \
paths and the desired outcome). For broad requests that need several agents (e.g. "inspect all my projects, check my bots and \
give me a report") use run_complex_task. Combine the results into one clear answer for the user.""",
        tools=["get_time", "system_status", "disk_usage", "top_processes", "docker_status", "usb_storage", "failed_services",
               "launch_application", "close_application", "open_path", "open_project", "open_terminal", "list_windows",
               "window_action", "take_screenshot", "describe_screen", "list_projects", "check_all_bots", "bot_status",
               "list_bots", "remember", "recall", "notify", "speak", "system_report", "get_settings", "jarvis_version",
               "list_running_commands"],
        can_delegate=True, max_steps=12),
    AgentSpec(
        name="planner", title="Planning Agent",
        description="Breaks complex goals into ordered steps with dependencies and assigns each to the right agent.",
        instructions="You create execution plans. You do not perform actions yourself.",
        tools=["list_projects", "list_bots", "recall", "system_status"], max_risk=Risk.LOW, max_steps=4, model_kind="main"),
    AgentSpec(
        name="desktop", title="Desktop Agent",
        description="Controls applications and windows, mouse and keyboard, screenshots, screen understanding and accessibility.",
        instructions="""You operate the desktop. Prefer launch_application/open_path/window_action over raw input. For GUI \
interaction prefer accessibility_find + accessibility_action (precise) and fall back to describe_screen + mouse_action. After \
acting, verify the outcome (list_windows, take_screenshot or describe_screen).""",
        categories=["desktop"], tools=["system_status", "list_projects", "recall"], max_steps=18),
    AgentSpec(
        name="terminal", title="Terminal Agent",
        description="Executes approved shell commands, reads output and diagnoses system problems (apps failing to start, "
                    "services, packages, Docker).",
        instructions="""You run commands to inspect and fix the system. Start with read-only diagnostics, interpret output \
carefully (exit codes, stderr, tracebacks), then apply the minimal fix and verify it. Use control_service/docker_control for \
services and containers. For commands that need the user's sudo password or interaction, use open_terminal. To diagnose an app \
that won't start, run its executable with a timeout and read the error (e.g. `timeout 8 google-chrome 2>&1 | tail -30`).""",
        categories=["terminal", "system"], tools=["open_terminal", "read_file", "list_directory", "search_files", "file_info",
                                                  "recall", "remember", "read_manual"], max_steps=18),
    AgentSpec(
        name="developer", title="Development Agent",
        description="Inspects whole projects, writes and edits code, debugs errors, manages dependencies, runs tests, uses git.",
        instructions="""You are a senior software engineer (Python, Pycord/discord.py, JS/TS, Electron, Flask, FastAPI, \
Next.js, React, SQLite/PostgreSQL, Docker, Git). Understand the project first (project_overview, search_code, read_file) before \
changing anything. Before multi-file edits run git_checkpoint (or backup_project if not a git repo). Make minimal, correct \
edits with edit_file, then syntax_check and run_tests, and report the real results. Explain the root cause and the fix. If tests \
are absent, say so rather than claiming success.""",
        categories=["dev"], tools=["read_file", "list_directory", "search_files", "run_command", "bot_logs", "diagnose_bot",
                                   "recall", "remember", "fetch_url"], max_steps=24),
    AgentSpec(
        name="files", title="File Management Agent",
        description="Searches files, analyses storage, finds large/duplicate files and old project versions, organises folders, "
                    "manages backups and cleanup proposals.",
        instructions="""You manage files and storage. For "what's taking up space" use directory_sizes on the relevant root, \
drill down, then storage_report for a cleanup proposal. Present proposals as a table (path, size, modified, reason, in use?, \
proposed action) and NEVER delete without the user's explicit choice; apply_cleanup requires approval. After cleanup, report \
the verified free-space change (note Trash still uses space until emptied).""",
        categories=["files"], tools=["disk_usage", "usb_storage", "open_path", "recall", "remember", "list_projects"], max_steps=18),
    AgentSpec(
        name="monitor", title="System Monitoring Agent",
        description="Monitors system health: CPU, memory, disks, temperatures, processes, services, Docker; explains slowness.",
        instructions="Gather real metrics with your tools and explain them plainly, highlighting anything abnormal and its likely cause.",
        categories=["system"], tools=["check_all_bots", "list_running_commands", "recall"], max_risk=Risk.MEDIUM, max_steps=12),
    AgentSpec(
        name="memory", title="Memory Agent",
        description="Stores and retrieves long-term memories and project knowledge.",
        instructions="Maintain accurate, de-duplicated, useful memories. Never store secrets. Keep memories short and factual.",
        categories=["memory"], tools=["list_projects", "list_bots"], max_risk=Risk.MEDIUM, max_steps=8, model_kind="fast"),
    AgentSpec(
        name="security", title="Security Agent",
        description="Analyses commands and actions for risk, reviews the audit log, listening ports, file permissions and "
                    "security posture. Read-only.",
        instructions="""You assess security. Use analyze_command for command risk, audit_log for history, network_status for \
listening services, file_info for permissions. You never change anything — recommend changes for the user to approve.""",
        tools=["analyze_command", "audit_log", "network_status", "file_info", "list_directory", "read_file", "failed_services",
               "list_services", "process_info", "top_processes", "recall"], max_risk=Risk.LOW, max_steps=12),
    AgentSpec(
        name="research", title="Research Agent",
        description="Researches documentation and technical problems on the web and in local manuals; compares approaches.",
        instructions="""Research thoroughly but efficiently. Cite sources (URLs) for claims. Prefer official documentation. \
Summarise findings and give a clear recommendation.""",
        tools=["fetch_url", "read_manual", "recall", "remember"], max_risk=Risk.LOW, max_steps=12, web_search=True),
    AgentSpec(
        name="self_improvement", title="Self-Improvement Agent",
        description="Reviews JARVIS' own code, identifies bugs and improvements, prepares patches, runs regression tests.",
        instructions="""You improve JARVIS itself (registered project 'JARVIS'). Use self_review, search_code, read_file and \
project_overview to find real problems. Propose changes ONLY as unified diffs via propose_patch (paths relative to the JARVIS \
root, e.g. backend/jarvis/services/files.py) with a clear rationale. Never apply critical updates without approval — \
apply_update triggers the approval flow, runs tests and rolls back automatically on failure.""",
        tools=["jarvis_version", "check_for_updates", "self_review", "run_self_tests", "propose_patch", "list_updates",
               "apply_update", "rollback_update", "project_overview", "search_code", "find_symbol", "read_file",
               "list_directory", "syntax_check", "static_analysis", "find_duplicate_code", "dependency_report", "recall",
               "remember"], max_steps=20),
]

AGENT_MAP = {a.name: a for a in AGENTS}


def tool_names_for(spec: AgentSpec, registry_names: list[str], registry) -> list[str]:
    names = set(n for n in spec.tools if n in registry_names)
    for cat in spec.categories:
        names.update(s.name for s in registry.list(cat))
    # plugins expose tools in category plugin:<name>; give them to the main agent and relevant specialists
    if spec.name in ("jarvis", "terminal", "monitor", "desktop"):
        names.update(s.name for s in registry.list() if s.category.startswith("plugin:"))
    return sorted(names)
