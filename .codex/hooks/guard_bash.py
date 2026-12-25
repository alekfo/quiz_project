"""Поддерживаем ограниченный набор команд, без исполнения входной строки."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import ROOT, run

GIT = {
    "status": {"-s", "-b", "-sb", "--short", "--branch", "--porcelain"},
    "diff": {"--cached", "--staged", "--stat", "--check", "--name-only", "--numstat"},
    "log": {"--oneline", "--stat", "--decorate"},
    "ls-files": set(), "check-ignore": set(), "show": {"--stat", "--oneline"},
}
PYTHON = {"python", "python3", ".venv/Scripts/python.exe", ".venv/bin/python"}


def safe_path(text, cwd):
    parts = text.replace("\\", "/").split("/")
    if (text.startswith("-") or not re.fullmatch(r"[\w./\\-]+", text)
            or any(p in {"..", ""} or p.casefold().startswith(".env")
                   or p.rstrip(".").casefold() in {".git", ".aws"} for p in parts)):
        return False
    target = cwd / text
    return target.resolve() == target and target.is_relative_to(ROOT)


def git_read(args, cwd):
    if args in (["--version"], ["rev-parse", "--show-toplevel"],
                ["rev-parse", "HEAD"], ["rev-parse", "--short", "HEAD"],
                ["branch", "--show-current"]):
        return True
    if not args or args[0] not in GIT:
        return False
    paths = False
    for arg in args[1:]:
        if not paths and arg == "--":
            paths = True
        elif not paths and (arg in GIT[args[0]] or
                            (args[0] == "log" and re.fullmatch(r"-[0-9]+", arg))):
            continue
        elif not safe_path(arg, cwd):
            return False
    return True


def operation(command, cwd):
    if not isinstance(command, str) or not command.isprintable():
        return None
    command = command.strip()
    # Исключение для вывода одного простого литерала без подстановок.
    if re.fullmatch(r"Write-Output '[\w .,-]+'", command):
        return "read"
    if cwd == ROOT and command.startswith(("python3 -I .codex/hooks/release.py ", "python -I .codex/hooks/release.py ")):
        from release import allowed_command
        if allowed_command(command):
            return "release"
    if cwd == ROOT and command in {"python3 -I .codex/hooks/dev_health.py", "python -I .codex/hooks/dev_health.py"}:
        return "dev-health"
    if not re.fullmatch(r"[\w ./\\-]+", command):
        return None
    name, *args = command.split()
    if name == "git" and git_read(args, cwd):
        return "read"
    if name in {"pwd", "Get-Location", "Get-Date"} and not args:
        return "read"
    if name in {"cat", "ls", "Get-Content", "Get-ChildItem", "Test-Path", "Get-Item",
                "Get-FileHash", "rg", "head", "tail", "Select-String"}:
        flags = {"-Name", "-File", "-Directory", "-LiteralPath", "-Path", "-Pattern",
                 "-Encoding", "-TotalCount", "-Tail", "-Raw", "-n", "--files", "-l", "-i"}
        if all(a in flags or safe_path(a, cwd) for a in args):
            return "read"
    if cwd != ROOT:
        return None
    if command == "gh --version":
        return "github-version"
    if command == "docker compose version":
        return "docker-version"
    executable = name.replace("\\", "/").removeprefix("./")
    if executable in PYTHON:
        if args in (["--version"], ["-m", "django", "--version"], ["-m", "pip", "check"]):
            return "diagnostics"
        if args in (["manage.py", "check"], ["manage.py", "makemigrations", "--check", "--dry-run"]):
            return "check"
        if args == ["-I", ".codex/hooks/team_checks.py"]:
            return "diagnostics"
        if args in (["manage.py", "test"], ["-I", ".codex/hooks/tests/test_guards.py"],
                    ["-I", ".codex/hooks/tests/test_team.py"]):
            return "test"
    if name == "node" and args in ([".codex/hooks/tests/lessons.cjs"],
                                    [".codex/hooks/tests/lessons.cjs", "--preview"],
                                    [".codex/hooks/tests/lessons.cjs", "--simulate-failure"],
                                    [".agents/skills/browser-check/scripts/smoke.cjs"],
                                    [".agents/skills/browser-check/scripts/smoke.cjs", "--simulate-failure"]):
        return "browser"
    if name in {"node", "codex"} and args == ["--version"]:
        return "diagnostics"
    return None


def check(event, role, rights):
    cwd = Path(event.get("cwd", ROOT)).resolve()
    if not cwd.is_relative_to(ROOT):
        return "Рабочий каталог вне проекта."
    command = event["tool_input"]["command"]
    if cwd == ROOT and isinstance(command, str):
        if role == "qa" and "test" in rights["shell"] and command in {
            ".venv/bin/python -m quiz_project.browser_tests.server",
            ".venv/Scripts/python.exe -m quiz_project.browser_tests.server",
        }:
            return None
        if role == "browser-qa" and "browser" in rights["shell"] and re.fullmatch(
            r"node quiz_project/browser_tests/quickplay\.cjs [0-9a-f]{32}", command
        ):
            return None
    action = operation(command, cwd)
    if action not in rights["shell"]:
        return "Команда вне разрешённого набора роли. Выполните одну поддерживаемую операцию."


if __name__ == "__main__":
    run("Bash", check)
