"""Локальная сверка и репетиции решений. Не выдаёт разрешений и не выполняет выпуск."""

import json
import re
import stat
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MOSCOW = timezone(timedelta(hours=3))


def todo_due(last, today, requested=False):
    if requested or not isinstance(last, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", last):
        return True
    try:
        age = today - date.fromisoformat(last)
    except (ValueError, TypeError):
        return True
    return not timedelta(0) <= age <= timedelta(days=7)


def health_due(last, now, requested=False):
    if requested or not isinstance(last, str):
        return True
    try:
        checked = datetime.fromisoformat(last)
        if checked.utcoffset() is None or now.utcoffset() is None:
            return True
        age = now.astimezone(timezone.utc) - checked.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return True
    return not timedelta(0) <= age <= timedelta(hours=24)


def health_result(ssh, services):
    if ssh is not True:
        return "ssh_error"
    return "ok" if services is True else "service_error"


def rollback(*, environment, compatible, verified, attempted):
    if environment == "dev" and compatible is True and verified is True and attempted is False:
        return "review_rollback"
    return "stop"


def resource_check(known, risk):
    if risk is not False:
        return "ask"
    return "ok" if known is True else "unknown"


def _directory(path):
    return (path.is_dir() and not path.is_symlink()
            and not getattr(path, "is_junction", lambda: False)())


def _read(path):
    """Читать только обычный локальный файл, без вывода его содержимого или ошибок."""
    meta = path.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > 2**20:
        raise ValueError("Invalid local file")
    return path.read_text(encoding="utf-8-sig")


def _record(path):
    try:
        data = json.loads(_read(path))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def checkpoints(root):
    """Не выполнять содержимое записей. Даже корректные записи требуют сверки с Git."""
    result = {"active": [], "invalid": 0}
    tasks = root / ".codex-local" / "tasks"
    try:
        for directory in (tasks.parent, tasks):
            if not _directory(directory):
                if directory.exists() or directory.is_symlink():
                    result["invalid"] += 1
                return result
        for entry in sorted(tasks.iterdir()):
            if not re.fullmatch(r"[0-9]+", entry.name) or not _directory(entry):
                result["invalid"] += 1
                continue
            status = _record(entry / "checkpoint.json").get("status")
            if status in ("active", "paused", "blocked"):
                result["active"].append(entry.name)
            elif status != "completed":
                result["invalid"] += 1
    except OSError:
        result["invalid"] += 1
    return result


def startup(root, now):
    try:
        dates = re.findall(r"^Последняя полная ревизия: (.+)$", _read(root / "TODO.md"), re.M)
    except (OSError, ValueError):
        dates = []
    reports = root / "infrastructure_reports"
    report = _record(reports / "last_check.json") if _directory(reports) else {}
    return {
        "todo_due": todo_due(dates[0] if len(dates) == 1 else None, now.astimezone(MOSCOW).date()),
        "health_due": (health_due(report.get("last_success"), now)
                       and health_due(report.get("last_attempt"), now)),
        "checkpoints": checkpoints(root),
        "limits": resource_check(known=False, risk=False),
    }


if __name__ == "__main__":
    print(json.dumps(startup(ROOT, datetime.now(timezone.utc))))
