"""Только точные решения владельца. Текст прочих сообщений не сохраняется."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release


def handle(event):
    if (event.get("hook_event_name") != "UserPromptSubmit" or not event.get("session_id")
            or "agent_id" in event or "agent_type" in event
            or Path(event["cwd"]).resolve() != release.ROOT):
        return
    match = re.fullmatch(r"(подтверждаю|отменяю) ([123]) ([0-9a-f]{32})( копия проверена)?",
                         event.get("prompt", ""))
    if not match:
        return
    verb, number, uid, backup = match.groups()
    record = release.pending(uid)
    if record["stage"] != release.STAGES[int(number) - 1]:
        return
    if verb == "подтверждаю":
        if bool(backup) != (number == "3" and bool(record["snapshot"].get("migrations"))):
            return
        release.approve(uid, "approve")
    else:
        release.approve(uid, "cancel")
    return "Решение Git зарегистрировано для запроса " + uid


if __name__ == "__main__":
    try:
        result = handle(json.load(sys.stdin))
        if result:
            print(result)
    except Exception:
        print("Не удалось зарегистрировать решение. Не выполняйте действие без проверки.")
