"""Приёмка локальной команды на синтетических событиях, без сети и рабочих данных."""
import json
import sys
import tomllib
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import team_checks as checks
import test_guards as guards
import policy
import guard_bash


PROFILES = {
    'backend', 'senior-reviewer', 'qa', 'frontend', 'ui-designer', 'browser-qa',
    'git', 'documentation', 'backlog-manager', 'architect', 'database',
    'performance', 'security', 'devops',
}


class TeamPermissions(unittest.TestCase):
    check_hook = guards.GuardTests.check_hook

    def test_checkpoint_commands(self):
        for command in ('git check-ignore .codex-local/tasks/42/checkpoint.json',
                        'cat .dockerignore', 'date -Iseconds'):
            self.check_hook('Bash', guards.event('Bash', command), allowed=True)
        self.check_hook('Bash', guards.event('Bash', 'date -Iseconds', 'devops'))
        self.check_hook('Bash', guards.event('Bash', 'date -Iseconds -s now'))

    def test_report_listing_scope(self):
        for path in ('infrastructure_reports', './infrastructure_reports/',
                     'infrastructure_reports/', './infrastructure_reports'):
            event = guards.event('Bash', 'ls -la ' + path, 'devops')
            self.check_hook('Bash', event, allowed=True)
            self.assertTrue(guard_bash.check(event, 'devops', {'shell': []}))
            self.check_hook('Bash', dict(event, cwd=str(HERE)))
        for path in ('/infrastructure_reports/', '../infrastructure_reports', '.aws',
                     'infrastructure_reports && pwd'):
            self.check_hook('Bash', guards.event('Bash', 'ls -la ' + path, 'devops'))
        for role in (None, 'qa'):
            self.check_hook('Bash', guards.event('Bash', 'ls -la infrastructure_reports', role))

    def test_e2e_commands_require_unrevoked_permission(self):
        for role, right, command in (
            ('qa', 'test', '.venv/bin/python -m quiz_project.browser_tests.server'),
            ('qa', 'test', '.venv/Scripts/python.exe -m quiz_project.browser_tests.server'),
            ('browser-qa', 'browser', 'node quiz_project/browser_tests/quickplay.cjs ' + 'a' * 32),
        ):
            with self.subTest(role=role, command=command):
                event = guards.event('Bash', command, role)
                self.assertIsNone(guard_bash.check(event, role, {'shell': ['read', right]}))
                self.assertTrue(guard_bash.check(event, role, {'shell': ['read']}))

    def test_project_review_profiles(self):
        agents = guards.HOOKS.parent / 'agents'
        expected = {'senior-reviewer', 'security'}
        self.assertEqual({p.stem for p in agents.glob('*.toml')}, expected)
        for role in sorted(expected):
            with self.subTest(role=role):
                profile = tomllib.loads((agents / f'{role}.toml').read_text(encoding='utf-8'))
                self.assertEqual(profile['name'], role)
                self.assertTrue(profile['description'].strip())
                self.assertTrue(profile['developer_instructions'].strip())

    def test_legacy_hook_roles_can_read_but_not_delegate(self):
        roles = tomllib.loads((guards.HOOKS / 'permissions.toml').read_text(encoding='utf-8'))['roles']
        self.assertEqual(set(roles), PROFILES | {'coordinator'})
        self.assertEqual(set(roles['coordinator']['delegate']), PROFILES)
        self.assertEqual(policy.PROFILES, PROFILES)
        for role in sorted(PROFILES):
            with self.subTest(role=role):
                request = guards.event('spawn_agent', role)
                request['tool_name'] = 'collaborationspawn_agent'
                self.check_hook('spawn_agent', request, allowed=True)
                self.check_hook('spawn_agent', guards.event('spawn_agent', 'qa', role))
                self.check_hook('Bash', guards.event('Bash', 'git status -sb', role), allowed=True)
                self.check_hook('Bash', guards.event('Bash', 'git push', role))
                self.check_hook('apply_patch', guards.event(
                    'apply_patch', guards.patch('.codex/hooks/permissions.toml'), role))

    def test_privileged_commands_remain_closed(self):
        for owner, command in (('git', 'gh --version'), ('devops', 'docker compose version'),
                               (None, 'python3 -I .codex/hooks/team_checks.py')):
            for role in (owner, 'security', 'qa'):
                with self.subTest(role=role, command=command):
                    self.check_hook('Bash', guards.event('Bash', command, role), allowed=role == owner)
            self.check_hook('Bash', guards.event('Bash', command + ' --help', owner))
        for role, command in (
            ('git', 'gh auth status'), ('git', 'gh pr merge'), ('git', 'git commit'),
            ('git', 'gh --version && git push'), ('devops', 'ssh dev'),
            ('devops', 'docker compose restart'), ('database', 'python manage.py migrate'),
            ('performance', 'python load_tests/run.py'), ('security', 'cat .env'),
        ):
            with self.subTest(role=role, command=command):
                self.check_hook('Bash', guards.event('Bash', command, role))

    def test_write_scopes(self):
        for role, paths in (
            ('documentation', ['FRONTEND.md', 'PROJECT_HISTORY.md', 'docs/operations/notes.md']),
            ('backlog-manager', ['TODO.md', 'docs/backlog/ideas.md']),
            (None, ['.codex-local/tasks/42/checkpoint.json']),
            ('devops', ['infrastructure_reports/last_check.json', 'infrastructure_reports/health_2026-12-25.html']),
        ):
            with self.subTest(role=role):
                self.check_hook('apply_patch', guards.event('apply_patch', guards.patch(*paths), role),
                                allowed=True)
                self.check_hook('apply_patch', guards.event('apply_patch', guards.patch(*paths, 'AGENTS.md'), role))

    def test_backlog_case_variants_are_never_writable(self):
        for role in (None, 'documentation', 'backlog-manager'):
            for path in ('docs/Backlog/ideas.md', 'docs/BACKLOG/a.md'):
                with self.subTest(role=role, path=path):
                    self.check_hook('apply_patch', guards.event('apply_patch', guards.patch(path), role))

    def test_disallowed_paths(self):
        for role, path in (
            ('documentation', 'TODO.md'), ('documentation', 'CLAUDE.md'),
            ('backlog-manager', 'docs/operations/notes.md'), ('devops', 'docker-compose.yml'),
            ('devops', 'infrastructure_reports/health_recent.html'),
            ('devops', 'infrastructure_reports/../last_check.json'),
            ('qa', '.codex-local/tasks/1/checkpoint.json'),
            (None, '.codex-local/tasks/abc/checkpoint.json'),
            (None, '.codex-local/tasks/1/other.json'), (None, '.codex-local/../AGENTS.md'),
            ('security', 'quizzes/views.py'), ('architect', 'docs/example.md'),
            ('database', 'users/models.py'), ('performance', 'quickplay/services.py'),
            ('git', '.github/workflows/ci.yml'),
        ):
            with self.subTest(role=role, path=path):
                self.check_hook('apply_patch', guards.event('apply_patch', guards.patch(path), role))


class LocalChecks(unittest.TestCase):
    def test_health_retry_without_success(self):
        now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            reports = root / 'infrastructure_reports'
            reports.mkdir()
            record = reports / 'last_check.json'
            self.assertTrue(checks.startup(root, now)['health_due'])
            for attempt, due in (
                (now.isoformat(), False),
                ('2026-12-24T15:00:00+03:00', False),
                ('2026-12-24T14:59:59+03:00', True),
                ('2026-12-25T12:00:01+00:00', True),
                ('2026-12-25T12:00:00', True),
                ('broken', True),
            ):
                with self.subTest(attempt=attempt):
                    data = dict(last_attempt=attempt, outcome='ssh_error', last_success=None)
                    record.write_text(json.dumps(data), encoding='utf-8')
                    self.assertEqual(checks.startup(root, now)['health_due'], due)
                    self.assertEqual(json.loads(record.read_text(encoding='utf-8')), data)

    def test_backlog_seven_day_boundary(self):
        today = date(2026, 12, 25)
        for last in (None, 'invalid', '2026-12-17', '2026-12-26'):
            self.assertTrue(checks.todo_due(last, today))
        self.assertFalse(checks.todo_due('2026-12-18', today))
        self.assertFalse(checks.todo_due('2026-12-25', today))
        self.assertTrue(checks.todo_due('2026-12-25', today, requested=True))

    def test_health_boundary_and_failures(self):
        now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
        for last in (None, 'bad', '2026-12-25T10:00:00', '2026-12-26T00:00:00+00:00',
                     (now - timedelta(hours=24, seconds=1)).isoformat()):
            self.assertTrue(checks.health_due(last, now))
        self.assertFalse(checks.health_due('2026-12-24T15:00:00+03:00', now))
        self.assertFalse(checks.health_due(now.isoformat(), now))
        self.assertTrue(checks.health_due(now.isoformat(), now, requested=True))
        self.assertEqual(checks.health_result(False, False), 'ssh_error')
        self.assertEqual(checks.health_result(True, False), 'service_error')
        self.assertEqual(checks.health_result(True, True), 'ok')

    def test_only_verified_compatible_dev_rollback_once(self):
        values = dict(environment='dev', compatible=True, verified=True, attempted=False)
        self.assertEqual(checks.rollback(**values), 'review_rollback')
        for change in (dict(environment='prod'), dict(compatible=False), dict(verified=False),
                       dict(attempted=True)):
            self.assertEqual(checks.rollback(**(values | change)), 'stop')

    def test_resource_risk_requires_decision(self):
        for known in (True, False):
            self.assertEqual(checks.resource_check(known, True), 'ask')
        self.assertEqual(checks.resource_check(False, False), 'unknown')
        self.assertEqual(checks.resource_check(True, False), 'ok')

    def test_startup_discovers_incomplete_work_without_replaying_it(self):
        now = datetime(2026, 12, 25, 22, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(checks.startup(root, now), {
                'todo_due': True, 'health_due': True,
                'checkpoints': {'active': [], 'invalid': 0}, 'limits': 'unknown',
            })
            tasks = root / '.codex-local' / 'tasks'
            for index, status in enumerate(('paused', 'completed', 'active', 'blocked', 'unknown')):
                folder = tasks / str(index)
                folder.mkdir(parents=True)
                (folder / 'checkpoint.json').write_text(json.dumps({'status': status}), encoding='utf-8')
            (tasks / '5').mkdir()
            (tasks / '5' / 'checkpoint.json').write_text('{', encoding='utf-8')
            (tasks / 'ignored').mkdir()
            reports = root / 'infrastructure_reports'
            reports.mkdir()
            (reports / 'last_check.json').write_text(
                json.dumps({'last_success': now.isoformat()}), encoding='utf-8')
            todo = root / 'TODO.md'
            todo.write_text('Последняя полная ревизия: 2026-12-19\n', encoding='utf-8')
            result = checks.startup(root, now)
            self.assertEqual(result['checkpoints'], {'active': ['0', '2', '3'], 'invalid': 3})
            self.assertFalse(result['todo_due'])
            self.assertFalse(result['health_due'])
            self.assertEqual(checks.startup(root, now), result)
            # В Москве уже 26 декабря. Частичная сверка не сдвигает полную.
            todo.write_text('Последняя полная ревизия: 2026-12-18\nЧастичная ревизия: 2026-12-25\n',
                            encoding='utf-8')
            self.assertTrue(checks.startup(root, now)['todo_due'])


if __name__ == '__main__':
    # Keep unittest discovery independent of this combined command.
    import test_access

    def load_tests(loader, tests, pattern):
        tests.addTests(loader.loadTestsFromModule(test_access))
        return tests

    unittest.main()
