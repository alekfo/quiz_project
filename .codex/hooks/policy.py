"""Контракт PreToolUse. Отсутствие возражений не выдаёт разрешений клиента."""
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILES = {
    "backend", "qa", "senior-reviewer", "frontend", "ui-designer", "browser-qa",
    "git", "documentation", "backlog-manager", "architect", "database",
    "performance", "security", "devops",
}


def identify(event):
    # В проверенном клиенте только у корневого вызова нет обеих меток.
    # Это соглашение клиента, а не доказательство права менять защиту.
    if "agent_id" not in event and "agent_type" not in event:
        return "coordinator"
    if (event.get("agent_type") in PROFILES and isinstance(event.get("agent_id"), str)
            and event["agent_id"].strip()):
        return event["agent_type"]
    raise ValueError("unrecognized agent")


def evaluate(event, tool, check):
    name = event.get("tool_name")
    if name == "collaborationspawn_agent":
        name = "spawn_agent"
    if (event.get("hook_event_name") != "PreToolUse" or name != tool
            or not all(isinstance(event.get(k), str) and event[k].strip()
                       for k in ("session_id", "turn_id", "tool_use_id", "cwd"))
            or not Path(event["cwd"]).is_absolute()
            or not Path(event["cwd"]).resolve().is_relative_to(ROOT)
            or any(p.casefold() in {".git", ".aws"} for p in
                   Path(event["cwd"]).resolve().relative_to(ROOT).parts)):
        raise ValueError("invalid event")
    role = identify(event)
    with Path(__file__).with_name("permissions.toml").open("rb") as stream:
        roles = tomllib.load(stream)["roles"]
    if set(roles) != PROFILES | {"coordinator"}:
        raise ValueError("incomplete role table")
    rights = roles[role]
    for key in ("shell", "files", "delegate"):
        items = rights.get(key, [])
        if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
            raise ValueError("invalid permissions")
    if not isinstance(event["tool_input"], dict):
        raise ValueError("invalid arguments")
    return check(event, role, rights)


def run(tool, check):
    try:
        reason = evaluate(json.load(sys.stdin), tool, check)
        if reason is None:
            return
    except Exception:
        reason = "Не удалось проверить событие, роль или правила доступа."
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
