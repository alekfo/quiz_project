"""Проверка всех целей apply_patch до выполнения любой части патча."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import ROOT, run

APPS = {"ai_generator", "gameplay", "multiplayer", "quickplay", "quiz_project",
        "quiz_statistics", "quizzes", "social", "users"}


def category(name, cwd):
    # В том числе пути Windows, альтернативные потоки, junction и симлинки.
    name = name.replace("\\", "/")
    if not name or name.strip() != name or ".." in name.split("/") or "\0" in name:
        return None
    path = Path(cwd) / name
    relative = path.relative_to(ROOT)
    checkpoint = re.fullmatch(r"\.codex-local/tasks/[0-9]+/(checkpoint|release)\.json", relative.as_posix())
    current = ROOT
    for part in relative.parts:
        if ((part.startswith(".") and not checkpoint) or part.endswith((" ", ".")) or ":" in part or "~" in part
                or not part.isprintable() or part != part.strip()):
            return None
        current /= part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            return None
    if path.resolve() != path or (path.exists() and (not path.is_file() or path.stat().st_nlink > 1)):
        return None
    first, *rest = relative.parts
    if checkpoint:
        return "checkpoint" if checkpoint[1] == "checkpoint" else "release-request"
    if relative.as_posix() in {"FRONTEND.md", "PROJECT_HISTORY.md"}:
        return "project-doc"
    if first == "docs" and rest and rest[0].casefold() == "backlog" and rest[0] != "backlog":
        return None
    if relative.as_posix() == "TODO.md" or (
        relative.parts[:2] == ("docs", "backlog") and relative.suffix == ".md"
        and relative.name.casefold() != "agents.md"
    ):
        return "backlog"
    if re.fullmatch(r"infrastructure_reports/(last_check\.json|health_[0-9]{4}-[0-9]{2}-[0-9]{2}\.html)", relative.as_posix()):
        return "health-report"
    leaf = relative.name.casefold()
    ext = relative.suffix
    folders = {part.casefold() for part in rest[:-1]}
    if not rest or leaf == "agents.md" or "migrations" in folders:
        return None
    if relative.as_posix() in {
        "quiz_project/browser_tests/browser.cjs",
        "quiz_project/browser_tests/quickplay.cjs",
    }:
        return "tests"
    if first in APPS and ext == ".py":
        if leaf in {"settings.py", "manage.py", "asgi.py", "wsgi.py"}:
            return None
        if leaf == "tests.py" or leaf.startswith("test_") or "tests" in folders:
            return "tests"
        if first == "quiz_project" and leaf == "testing.py":
            return "tests"
        return "python"
    if ext == ".html" and (first == "templates" or (first in APPS and rest[0] == "templates")):
        return "ui"
    if (first == "static" and len(rest) >= 2 and leaf != "htmx.min.js"
            and (rest[0], ext) in {("css", ".css"), ("js", ".js")}):
        return "ui"
    if first == "previews" and ext in {".html", ".css"}:
        return "preview"
    if first in {"plans", "docs", "learning"} and ext == ".md":
        return first
    if first == "learning" and ext == ".html":
        return first
    return None


def check(event, role, rights):
    lines = event["tool_input"]["command"].strip().splitlines()
    if lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        return "Ожидается явный патч."
    count = 0
    for line in lines[1:-1]:
        if not line.lstrip().startswith("***") or line == "*** End of File":
            continue
        match = re.fullmatch(r"\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)", line)
        if not match or category(match[1], event.get("cwd", ROOT)) not in rights["files"]:
            return "Цель патча вне разрешённых файлов роли. Настройки меняет владелец."
        count += 1
    if not count:
        return "Нет проверенных путей в патче."


if __name__ == "__main__":
    run("apply_patch", check)
