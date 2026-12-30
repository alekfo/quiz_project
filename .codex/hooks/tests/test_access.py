"""Проверки Git и SSH на синтетических событиях, без сети и доступа к рабочему Git."""
import json
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import guard_bash
import test_guards as guards
import dev_health


class AccessPermissions(unittest.TestCase):
    check_hook = guards.GuardTests.check_hook

    def assert_restricted(self, role, command):
        self.check_hook('Bash', guards.event('Bash', command, role), allowed=True)
        for other in (None, 'qa', 'devops' if role == 'git' else 'git'):
            self.check_hook('Bash', guards.event('Bash', command, other))
        event = guards.event('Bash', command, role)
        self.assertTrue(guard_bash.check(event, role, {'shell': ['read']}))
        event['cwd'] = str(guards.ROOT / 'quiz_project')
        self.check_hook('Bash', event)
        for suffix in (' --help', ' && pwd', '\nwhoami'):
            self.check_hook('Bash', guards.event('Bash', command + suffix, role))

    def test_only_devops_can_start_fixed_diagnostics(self):
        self.assert_restricted('devops', 'python3 -I .codex/hooks/dev_health.py')
        for command in (
            'ssh prepstats', 'ssh prepstats uptime', 'ssh prepstats docker compose restart',
            'python3 .codex/hooks/dev_health.py', 'python3 -I .codex/hooks/dev_health.py other',
            'python3 -I .codex/hooks/dev_health.py --host prepstats',
        ):
            with self.subTest(command=command):
                self.check_hook('Bash', guards.event('Bash', command, 'devops'))

    def test_git_status_includes_individual_untracked_files(self):
        self.check_hook('Bash', guards.event('Bash', 'git status --short -uall', 'git'), allowed=True)

    def test_git_diff_context_is_numeric_and_role_scoped(self):
        for command in (
            'git diff -U0 -- .codex/hooks/guard_bash.py .codex/hooks.json',
            'git diff --cached -U12',
        ):
            for role in ('git', None, 'qa', 'devops'):
                with self.subTest(command=command, role=role):
                    self.check_hook('Bash', guards.event('Bash', command, role), allowed=role == 'git')
        for command in (
            'git diff -U-1', 'git diff -U3x', 'git status -U0', 'git diff -U0 && pwd',
            'git diff -U0 -- ../outside', 'git diff --cached -U12 -- .env',
        ):
            with self.subTest(command=command):
                self.check_hook('Bash', guards.event('Bash', command, 'git'))

    def test_only_git_can_publish_from_project_root(self):
        for command in (
            'git add .', 'git add -- AGENTS.md .codex/hooks/guard_bash.py',
            'git commit -m "Обновить правила Git и DevOps"',
            'git push -u origin fix/notification-center',
            'git push origin feature/example', 'git push origin perf/example',
            'git push origin infra/example',
            'git ls-remote --heads origin fix/example',
            'gh pr create --base release --head fix/example --title "Правка" --body "Описание"',
            'gh pr view 42 --json baseRefName,headRefOid',
            'gh pr checks 42', 'gh pr merge 42 --merge --match-head-commit ' + 'a1' * 20,
        ):
            with self.subTest(command=command):
                self.assert_restricted('git', command)

    def test_git_rejects_unsafe_or_incomplete_operations(self):
        merge = 'gh pr merge 42 --merge --match-head-commit '
        for command in (
            'git add -A', 'git add -- .env', 'git add -- ../outside', 'git add --',
            'git add .; pwd', 'git commit --amend -m "test"', 'git commit -m "$(pwd)"',
            'git commit -m "`pwd`"', 'git commit -m "test" --no-verify',
            'git push origin release', 'git push origin main', 'git push other fix/example',
            'git push origin fix/example:release', 'git push origin +fix/example',
            'git push --force origin fix/example', 'git reset --hard origin/release',
            'gh pr create --base main --head fix/example --title "test" --body "test"',
            'gh pr create --base release --head fix/example --title "test" --body "$(pwd)"',
            'gh pr view 42 --repo other/repo', 'gh pr merge 42 --merge',
            merge + 'a' * 39, merge + 'a' * 41, merge + 'g' * 40, merge + 'a' * 40 + ' --admin',
            'gh pr create --base release', 'gh pr merge 42 --admin', 'git branch -D release',
        ):
            with self.subTest(command=command):
                self.check_hook('Bash', guards.event('Bash', command, 'git'))


class DevHealthTests(unittest.TestCase):
    def test_fixed_target_with_noninteractive_transport(self):
        command = dev_health.ssh_command()
        self.assertEqual(command[0], 'ssh')
        self.assertEqual(command[-2], 'prepstats')
        remote = shlex.split(command[-1])
        self.assertEqual(remote[:-1], ['/usr/bin/python3', '-I', '-B', '-c'])
        compile(remote[-1], '<remote>', 'exec')
        options = ' '.join(command[1:-2])
        for option in ('BatchMode=yes', 'StrictHostKeyChecking=yes', 'ClearAllForwardings=yes'):
            self.assertIn(option, options)
        with patch.object(dev_health.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess(command, 255, b'untrusted', b'untrusted')
            self.assertEqual(dev_health.probe(), {'status': 'ssh_error'})
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], command)
            options = run.call_args.kwargs
            self.assertFalse(options.get('shell'))
            self.assertEqual(options['stdin'], subprocess.DEVNULL)
            self.assertEqual(options['stderr'], subprocess.DEVNULL)
            self.assertEqual(options['stdout'], subprocess.PIPE)
            self.assertGreater(options['timeout'], 0)
            self.assertLessEqual(options['timeout'], 60)

    def test_diagnostics_drop_unrecognized_values(self):
        raw = dict(protocol=1, git_sha='a' * 40, uptime_seconds=15, cpu_percent=1.5,
                   postgres=True, redis=True, nginx=True, private='untrusted')
        with patch.object(dev_health.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(raw).encode())
            result = dev_health.probe()
        self.assertNotIn('untrusted', json.dumps(result))
        self.assertEqual(result['status'], 'partial')
        for field in ('git_sha', 'uptime_seconds', 'cpu_percent', 'postgres', 'redis', 'nginx'):
            self.assertEqual(result['metrics'][field], raw[field])
        raw.update(postgres=False)
        with patch.object(dev_health.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(raw).encode())
            self.assertEqual(dev_health.probe()['status'], 'service_error')

    def test_diagnostics_reject_malformed_metrics(self):
        raw = dict(protocol=1, cpu_percent=101, uptime_seconds=-1, git_sha='untrusted',
                   postgres='untrusted', redis=1, nginx=None, https_code=302)
        result = dev_health.sanitize(json.dumps(raw).encode())
        self.assertEqual(result, {'https_code': 302})

    def test_only_known_container_metrics_are_kept(self):
        raw = dict(protocol=1, containers={
            'db': {'state': 'running', 'ram_percent': 10, 'extra': 'untrusted'},
            'web': {'state': 'untrusted'}, 'unknown': {'state': 'running'},
            'nginx': {'state': 'missing', 'ram_percent': -1},
        })
        self.assertEqual(dev_health.sanitize(json.dumps(raw).encode()), {'containers': {
            'db': {'state': 'running', 'ram_percent': 10}, 'nginx': {'state': 'missing'},
        }})

    def test_ssh_errors_never_return_raw_output(self):
        with patch.object(dev_health.subprocess, 'run') as run:
            for output in (b'untrusted', b'[]', b'{"protocol":2}', b'{}'):
                run.return_value = subprocess.CompletedProcess([], 0, output)
                self.assertEqual(dev_health.probe(), {'status': 'invalid_response'})
            run.side_effect = subprocess.TimeoutExpired(['ssh'], 45, output=b'untrusted')
            self.assertEqual(dev_health.probe(), {'status': 'timeout'})

    def test_extra_arguments_rejected_before_connection(self):
        with patch.object(sys, 'argv', ['dev_health.py', 'other']), \
                patch.object(dev_health.subprocess, 'run') as run:
            self.assertEqual(dev_health.main(), 2)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
