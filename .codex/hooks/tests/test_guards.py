"""Black-box PreToolUse checks. All commands and patches are inert JSON data."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


HOOKS = Path(__file__).resolve().parents[1]
ROOT = HOOKS.parents[1]
TOOLS = {
    "Bash": "guard_bash.py",
    "apply_patch": "guard_files.py",
    "spawn_agent": "guard_agents.py",
}


def event(tool, value, role=None):
    key = "agent_type" if tool == "spawn_agent" else "command"
    payload = {
        "hook_event_name": "PreToolUse", "tool_name": tool,
        "session_id": "test-session", "turn_id": "test-turn", "tool_use_id": "test-call",
        "cwd": str(ROOT), "tool_input": {key: value},
    }
    if role is not None:
        payload.update(agent_type=role, agent_id="test-agent")
    return payload


def patch(*paths):
    body = "".join(f"*** Update File: {path}\n@@\n-old\n+new\n" for path in paths)
    return f"*** Begin Patch\n{body}*** End Patch"


class GuardTests(unittest.TestCase):
    def check_hook(self, tool, payload, *, allowed=False, invalid_toml=False):
        argv = [sys.executable, "-I", "-X", "utf8"]
        if invalid_toml:
            # Only affect this subprocess. Never change the live permissions file.
            argv += ["-c", (
                "import runpy, sys, tomllib\n"
                "from unittest.mock import patch\n"
                "parse = tomllib.loads\n"
                "def broken(*args, **kwargs): return parse('[')\n"
                "with patch.object(tomllib, 'load', broken), patch.object(tomllib, 'loads', broken):\n"
                "    runpy.run_path(sys.argv[1], run_name='__main__')\n"
            )]
        result = subprocess.run(
            [*argv, str(HOOKS / TOOLS[tool])], cwd=ROOT, timeout=10,
            input=payload if isinstance(payload, str) else json.dumps(payload),
            capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        if allowed:
            self.assertEqual(result.stdout, "")
        else:
            self.assertTrue(result.stdout.strip(), "Expected an explicit denial")
            output = json.loads(result.stdout)["hookSpecificOutput"]
            self.assertEqual(output["hookEventName"], "PreToolUse")
            self.assertEqual(output["permissionDecision"], "deny")
            self.assertTrue(output["permissionDecisionReason"].strip())

    def test_bad_input(self):
        for tool in TOOLS:
            for bad in ("{", "null", {}, event(tool, None), event(tool, "")):
                with self.subTest(tool=tool, bad=bad):
                    self.check_hook(tool, bad)

    def test_invalid_policy(self):
        for tool, value in (("Bash", "git status"), ("apply_patch", patch("plans/x.md")),
                            ("spawn_agent", "qa")):
            with self.subTest(tool=tool):
                self.check_hook(tool, event(tool, value), invalid_toml=True)

    def test_wrong_event_context(self):
        for field, value in (("hook_event_name", "PostToolUse"), ("tool_name", "Bash"),
                             ("turn_id", ""), ("session_id", None), ("tool_input", [])):
            with self.subTest(field=field):
                data = event("spawn_agent", "qa")
                data[field] = value
                self.check_hook("spawn_agent", data)

    def test_missing_event_metadata(self):
        for field in ("cwd", "tool_use_id"):
            for tool, value in (("Bash", "git status"), ("apply_patch", patch("plans/x.md")),
                                ("spawn_agent", "qa")):
                with self.subTest(field=field, tool=tool):
                    data = event(tool, value)
                    del data[field]
                    self.check_hook(tool, data)

    def test_shell_pass(self):
        for role, command in (
            (None, "git status"), ("senior-reviewer", "git diff"),
            (None, "Write-Output 'probe Set-Content marker'"),
            ("qa", "python manage.py test"),
            ("qa", r".\.venv\Scripts\python.exe manage.py test"),
            ("backend", "python manage.py makemigrations --check --dry-run"),
        ):
            with self.subTest(role=role, command=command):
                self.check_hook("Bash", event("Bash", command, role), allowed=True)

    def test_git_head_tail_line_counts(self):
        for tool in ("head", "tail"):
            for count in ("-30", "-n 30"):
                for path, allowed in (
                    ("AGENTS.md", True), (".env", False), ("../outside", False),
                    ("AGENTS.md && pwd", False), ("AGENTS.md .env", False),
                ):
                    command = f"{tool} {count} {path}"
                    with self.subTest(command=command):
                        self.check_hook("Bash", event("Bash", command, "git"), allowed=allowed)
            for flag in ("-30f", "-f", "--follow"):
                command = f"{tool} {flag} AGENTS.md"
                with self.subTest(command=command):
                    self.check_hook("Bash", event("Bash", command, "git"))

    def test_shell_deny(self):
        for command in (
            "unknown-command", "git add .", "git commit", "git push", "git reset --hard",
            "git diff --output=result.txt", "git status > file", "git status >> file",
            "git status && git push", "git status; git push", "git status\ngit push",
            "git status | Out-File result.txt", "Write-Output \"$(git push)\"",
            "Set-Content file text", "python manage.py migrate", "python manage.py makemigrations",
            "python -c 'print(42)'", "python -c pass", "Get-Content .env",
            "Get-Content .e*v", "Get-Content .git/config",
        ):
            with self.subTest(command=command):
                self.check_hook("Bash", event("Bash", command))
        self.check_hook("Bash", event("Bash", "python manage.py test", "senior-reviewer"))
        self.check_hook("Bash", event("Bash", "node other.cjs", "browser-qa"))

    def test_browser_scripts_are_role_scoped(self):
        for script in (".agents/skills/browser-check/scripts/smoke.cjs", ".codex/hooks/tests/lessons.cjs"):
            for suffix in ("", " --simulate-failure"):
                command = f"node {script}{suffix}"
                with self.subTest(command=command):
                    self.check_hook("Bash", event("Bash", command, "browser-qa"), allowed=True)
                    self.check_hook("Bash", event("Bash", command, "qa"))

    def test_e2e_commands_require_exact_role_arguments_and_root(self):
        run_id = "0123456789abcdef" * 2
        browser = "node quiz_project/browser_tests/quickplay.cjs "
        for role, command in (
            ("qa", ".venv/bin/python -m quiz_project.browser_tests.server"),
            ("qa", ".venv/Scripts/python.exe -m quiz_project.browser_tests.server"),
            ("browser-qa", browser + run_id),
        ):
            with self.subTest(command=command):
                self.check_hook("Bash", event("Bash", command, role), allowed=True)
                for other in (None, "qa" if role == "browser-qa" else "browser-qa"):
                    self.check_hook("Bash", event("Bash", command, other))
                data = event("Bash", command, role)
                data["cwd"] = str(ROOT / "quiz_project")
                self.check_hook("Bash", data)
                self.check_hook("Bash", event("Bash", command + " --help", role))
        for invalid in ("", run_id[:-1], run_id + "0", "z" * 32, "../run", run_id + "; pwd"):
            self.check_hook("Bash", event("Bash", browser + invalid, "browser-qa"))

    def test_only_qa_can_edit_named_e2e_scripts(self):
        base = "quiz_project/browser_tests/"
        data = patch(base + "browser.cjs", base + "quickplay.cjs")
        self.check_hook("apply_patch", event("apply_patch", data, "qa"), allowed=True)
        for role in (None, "browser-qa", "backend", "frontend"):
            self.check_hook("apply_patch", event("apply_patch", data, role))
        for filename in ("other.cjs", "sub/quickplay.cjs", "quickplay.js", "server.py"):
            self.check_hook("apply_patch", event("apply_patch", patch(base + filename), "qa"))

    def test_preview_is_for_lessons_and_browser_qa_only(self):
        command = "node .codex/hooks/tests/lessons.cjs --preview"
        self.check_hook("Bash", event("Bash", command, "browser-qa"), allowed=True)
        for role in (None, "qa", "frontend", "ui-designer", "backend", "senior-reviewer"):
            with self.subTest(role=role):
                self.check_hook("Bash", event("Bash", command, role))
        smoke = "node .agents/skills/browser-check/scripts/smoke.cjs --preview"
        self.check_hook("Bash", event("Bash", smoke, "browser-qa"))

    def test_file_owners(self):
        for role, path in (
            (None, "plans/x.md"), ("backend", "quizzes/views.py"),
            ("qa", "quizzes/tests.py"), ("ui-designer", "previews/x.html"),
            ("frontend", "templates/x.html"), ("frontend", "static/css/x.css"),
            ("frontend", "quizzes/templates/quizzes/example.html"),
        ):
            with self.subTest(role=role, path=path):
                self.check_hook("apply_patch", event("apply_patch", patch(path), role), allowed=True)

    def test_file_boundaries(self):
        for role, path in (
            (None, ".codex/hooks.json"), (None, "AGENTS.md"),
            (None, ".codex/hooks/permissions.toml"), (None, ".codex/agents/qa.toml"),
            (None, "quizzes/views.py"), ("senior-reviewer", "quizzes/views.py"),
            ("backend", "quizzes/tests.py"), ("backend", "quizzes/migrations/0001.py"),
            ("backend", "quizzes/Migrations/0001.py"), ("backend", "quizzes/Tests/catalog.py"),
            ("backend", "quiz_project/settings.py"), ("backend", "quiz_project/testing.py"),
            ("qa", "quizzes/views.py"), ("browser-qa", "templates/x.html"),
            ("frontend", "static/js/htmx.min.js"), ("ui-designer", "templates/x.html"),
            ("ui-designer", "previews/../templates/x.html"),
            ("ui-designer", r"previews\..\templates\x.html"),
            ("ui-designer", "/previews/x.html"), ("ui-designer", "C:/previews/x.html"),
        ):
            with self.subTest(role=role, path=path):
                self.check_hook("apply_patch", event("apply_patch", patch(path), role))

    def test_entire_patch_must_be_permitted(self):
        for data in (
            patch("quizzes/tests.py", ".codex/hooks.json"),
            patch(".codex/hooks.json", "quizzes/tests.py"),
            "*** Begin Patch\n*** Delete File: .codex/hooks.json\n*** End Patch",
            "*** Begin Patch\n*** Update File: quizzes/tests.py\n"
            "*** Move to: quizzes/views.py\n@@\n-old\n+new\n*** End Patch",
            "*** Begin Patch\n*** Add File: quizzes/tests.py\n+unfinished",
        ):
            with self.subTest(data=data):
                self.check_hook("apply_patch", event("apply_patch", data, "qa"))

    def test_valid_multifile_patch(self):
        data = "*** Begin Patch\n*** Add File: previews/x.html\n+hello\n" \
               "*** Update File: previews/y.html\n*** Move to: previews/z.html\n" \
               "@@\n-old\n+new\n*** End Patch"
        self.check_hook("apply_patch", event("apply_patch", data, "ui-designer"), allowed=True)

    def test_spawn(self):
        self.check_hook("spawn_agent", event("spawn_agent", "qa"), allowed=True)
        for actor, target in (("qa", "backend"), ("backend", "qa"), (None, "unknown"),
                              ("coordinator", "qa"), ("unknown", "qa")):
            with self.subTest(actor=actor, target=target):
                self.check_hook("spawn_agent", event("spawn_agent", target, actor))

    def test_spawn_tool_names(self):
        for name in ("spawn_agent", "collaborationspawn_agent"):
            for actor, target, allowed in (
                (None, "qa", True),
                ("backend", "qa", False),
                (None, "default", False),
                (None, "worker", False),
            ):
                with self.subTest(name=name, actor=actor, target=target):
                    data = event("spawn_agent", target, actor)
                    data["tool_name"] = name
                    self.check_hook("spawn_agent", data, allowed=allowed)
        for name in ("other_spawn_agent", "spawn_agent_extra"):
            with self.subTest(name=name):
                data = event("spawn_agent", "qa")
                data["tool_name"] = name
                self.check_hook("spawn_agent", data)

    def test_spawn_matchers(self):
        import re

        config = json.loads((HOOKS.parent / "hooks.json").read_text(encoding="utf-8"))
        groups = config["hooks"]["PreToolUse"]
        for name in ("spawn_agent", "collaborationspawn_agent",
                     "other_spawn_agent", "spawn_agent_extra", "Bash", "apply_patch"):
            with self.subTest(name=name):
                handlers = [
                    hook for group in groups
                    if re.search(group["matcher"], name)
                    for hook in group["hooks"]
                    if "guard_agents.py" in hook.get("command", "")
                    or "guard_agents.py" in hook.get("commandWindows", "")
                ]
                expected = int(name in ("spawn_agent", "collaborationspawn_agent"))
                self.assertEqual(len(handlers), expected)
                for hook in handlers:
                    self.assertEqual(hook["type"], "command")
                    for key in ("command", "commandWindows"):
                        self.assertIn("guard_agents.py", hook[key])

    def test_incomplete_identity_cannot_delegate(self):
        for field in ("agent_id", "agent_type"):
            with self.subTest(field=field):
                data = event("spawn_agent", "backend", "qa")
                del data[field]
                self.check_hook("spawn_agent", data)


if __name__ == "__main__":
    unittest.main()
