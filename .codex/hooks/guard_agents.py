"""Контроль создания именованных специалистов."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import PROFILES, run


def check(event, role, rights):
    target = event["tool_input"].get("agent_type")
    if role != "coordinator" or target not in PROFILES or target not in rights["delegate"]:
        return "Только координатор может вызвать специалиста из списка проекта."


if __name__ == "__main__":
    run("spawn_agent", check)
