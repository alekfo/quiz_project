"""Проверки Git и SSH на синтетических событиях, без сети и доступа к рабочему Git."""
import json
import shlex
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import guard_bash
import test_guards as guards
import dev_health
import owner_decision
import release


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

    def test_direct_writes_are_not_release_operations(self):
        for command in (
            'git add .', 'git commit -m test', 'git push origin release', 'git push origin main',
            'git push --force origin fix/example', 'git reset --hard origin/release',
            'gh pr create --base release', 'gh pr merge 42 --admin', 'git branch -D release',
        ):
            with self.subTest(command=command):
                self.check_hook('Bash', guards.event('Bash', command, 'git'))

    def test_release_wrapper_only_for_git(self):
        prefix = 'python3 -I .codex/hooks/release.py '
        for action in ('status', 'fetch', 'start feature/demo', 'switch fix/demo', 'prepare publish 7',
                       'prepare pr 7', 'prepare merge 7', 'execute ' + 'c' * 32, 'cleanup 42'):
            with self.subTest(action=action):
                self.assert_restricted('git', prefix + action)
                self.assertTrue(release.allowed_command('python -I .codex/hooks/release.py ' + action))
        for action in ('start main', 'switch release', 'execute bad', 'execute ' + 'a' * 33,
                       'prepare push 7', 'prepare merge ../7', 'prepare publish 3 --force',
                       'approve ' + 'a' * 32, 'cancel ' + 'a' * 32, 'cleanup release',
                       'fetch && git push', 'status\npwd'):
            with self.subTest(action=action):
                self.assertFalse(release.allowed_command(prefix + action))
                self.check_hook('Bash', guards.event('Bash', prefix + action, 'git'))

    def test_only_git_can_edit_release_input_and_no_role_can_forge_approval(self):
        path = '.codex-local/tasks/7/release.json'
        for role in ('git', None, 'devops', 'backend', 'qa'):
            self.check_hook('apply_patch', guards.event('apply_patch', guards.patch(path), role),
                            allowed=role == 'git')
            for other in ('.codex-local/tasks/abc/release.json', '.codex-local/approvals/1.json'):
                data = guards.patch(path, other)
                self.check_hook('apply_patch', guards.event('apply_patch', data, role))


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


class ReleaseGateTests(unittest.TestCase):
    def test_branch_scope(self):
        for name in ('feature/one', 'fix/two', 'perf/three', 'infra/four'):
            self.assertTrue(release.safe_branch(name))
        for name in ('release', 'main', 'other/foo', '-f', 'fix/', 'fix/..', 'fix/.hidden',
                     'feature/a.lock', 'fix/a b', 'fix/a;pwd', 'fix/a..b', 'fix/test/'):
            with self.subTest(name=name):
                self.assertFalse(release.safe_branch(name))

    def test_only_clean_approved_pr_with_successful_ci_can_merge(self):
        check = dict(name='test', status='COMPLETED', conclusion='SUCCESS')
        pr = dict(baseRefName='release', headRefName='fix/example', headRefOid='a' * 40,
                  mergeStateStatus='CLEAN', state='OPEN', isDraft=False, reviewDecision='APPROVED',
                  statusCheckRollup=[check], migrations=[])
        self.assertTrue(release.merge_ready(pr, False))
        for changes in (
            dict(baseRefName='main'), dict(headRefName='release'), dict(headRefOid='abc'),
            dict(mergeStateStatus='DIRTY'), dict(state='CLOSED'), dict(isDraft=True),
            dict(reviewDecision='CHANGES_REQUESTED'), dict(statusCheckRollup=[]),
            dict(statusCheckRollup=[dict(check, status='IN_PROGRESS')]),
            dict(statusCheckRollup=[dict(check, conclusion='FAILURE')]),
            dict(statusCheckRollup=[dict(check, name='other')]),
        ):
            with self.subTest(changes=changes):
                self.assertFalse(release.merge_ready(pr | changes, True))
        migration = dict(pr, migrations=['quickplay/migrations/0003_demo.py'])
        self.assertFalse(release.merge_ready(migration, False))
        self.assertTrue(release.merge_ready(migration, True))


class GitActionsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(subprocess, 'Popen', side_effect=AssertionError('unexpected process')))
        self.git = self.enterContext(patch.object(release, 'git'))
        self.api = self.enterContext(patch.object(release, 'api'))
        self.data = dict(task='7', repo=release.REPO, branch='fix/demo', target='release',
                         head='a' * 40, base='b' * 40, remote=None, pr=42,
                         message='fix: demo', title='Demo', body='Test', files={'demo.py': ['c' * 40, False]})

    def test_protected_branch_or_wrong_target_stops_before_external_action(self):
        for stage in release.STAGES:
            for change in (dict(branch='release'), dict(branch='main'), dict(target='main'),
                           dict(repo='other/project')):
                with self.subTest(stage=stage, change=change), self.assertRaises(RuntimeError):
                    release.perform(stage, self.data | change)
        self.git.assert_not_called()
        self.api.assert_not_called()

    def test_publish_stages_exact_files_and_pushes_verified_commit_only(self):
        commit, tree = 'd' * 40, 'e' * 40
        head = self.data['head']
        heads = iter([head, commit])
        responses = {
            ('add', '--', 'demo.py'): '',
            ('diff', '--cached', '--no-renames', '--name-only', '-z'): 'demo.py\0',
            ('ls-files', '-s', '--', 'demo.py'): '100644 ' + 'c' * 40 + ' 0\tdemo.py',
            ('branch', '--show-current'): 'fix/demo',
            ('write-tree',): tree,
            ('commit', '-m', 'fix: demo'): '',
            ('rev-parse', 'HEAD^{tree}'): tree,
            ('rev-parse', 'HEAD^'): head,
            ('push', 'origin', commit + ':refs/heads/fix/demo'): '',
        }
        self.git.side_effect = lambda *a: next(heads) if a == ('rev-parse', 'HEAD') else responses[a]
        with patch.object(release, 'remote_sha', side_effect=[None, self.data['base'], commit]):
            self.assertEqual(release.perform('publish', self.data), {'commit': commit})
        writes = [c for c in self.git.call_args_list if c.args[0] in ('add', 'commit', 'push')]
        self.assertEqual(writes, [call('add', '--', 'demo.py'), call('commit', '-m', 'fix: demo'),
                                  call('push', 'origin', commit + ':refs/heads/fix/demo')])
        self.api.assert_not_called()

    def test_unexpected_staged_files_stop_before_commit(self):
        self.git.side_effect = ['', 'demo.py\0other.py\0']
        with self.assertRaises(RuntimeError):
            release.perform('publish', self.data)
        self.assertEqual(self.git.call_count, 2)

    def test_create_pr_and_merge_are_distinct_api_calls_pinned_to_reviewed_head(self):
        head = self.data['head']
        self.api.return_value = dict(head={'sha': head}, base={'sha': self.data['base']}, number=42)
        self.assertEqual(release.perform('pr', self.data), {'pr': 42})
        self.api.assert_called_once_with('/pulls', '-X', 'POST', '-f', 'base=release', '-f',
                                         'head=fix/demo', '-f', 'title=Demo', '-f', 'body=Test')
        self.api.reset_mock()
        self.api.return_value = dict(merged=True, sha='f' * 40)
        with patch.object(release, "snapshot", return_value=self.data):
            self.assertEqual(release.perform('merge', self.data), {'merge': 'f' * 40})
        self.api.assert_called_once_with('/pulls/42/merge', '-X', 'PUT', '-f', 'sha=' + head,
                                         '-f', 'merge_method=merge')
        self.git.assert_not_called()


class OwnerDecisionTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(release, 'STATE', Path(temp) / 'approvals'))
        self.enterContext(patch.object(subprocess, 'Popen', side_effect=AssertionError('unexpected process')))
        self.original = {'branch': 'fix/demo', 'head': 'a' * 40, 'base': 'b' * 40}
        self.snapshot = self.enterContext(patch.object(release, 'snapshot', return_value=self.original))
        self.perform = self.enterContext(patch.object(release, 'perform'))

    def prompt(self, text, **overrides):
        event = dict(hook_event_name='UserPromptSubmit', session_id='owner-session',
                     cwd=str(guards.ROOT), prompt=text)
        owner_decision.handle(event | overrides)

    def test_three_separate_decisions_cannot_be_replayed(self):
        ids = set()
        for number, stage in enumerate(('publish', 'pr', 'merge'), 1):
            with self.subTest(stage=stage):
                request = release.prepare(stage, '7')
                uid = request['id']
                self.assertRegex(uid, r'^[0-9a-f]{32}$')
                self.assertNotIn(uid, ids)
                ids.add(uid)
                with self.assertRaises(RuntimeError):
                    release.execute(uid)
                self.prompt(f'подтверждаю {number} {uid}')
                with self.assertRaises(RuntimeError):
                    release.approve(uid, 'approve')
                release.execute(uid)
                self.perform.assert_called_once_with(stage, self.original)
                with self.assertRaises(RuntimeError):
                    release.execute(uid)
                self.perform.assert_called_once()
                self.perform.reset_mock()

    def test_only_exact_owner_prompt_for_this_action_is_accepted(self):
        uid = release.prepare('pr', '7')['id']
        text = f'подтверждаю 2 {uid}'
        for value, metadata in (
            (f'подтверждаю 1 {uid}', {}), (f'подтверждаю 3 {uid}', {}),
            ('да', {}), ('текст ' + text, {}), (text + ' да', {}),
            (text, {'agent_type': 'git', 'agent_id': 'subagent'}),
            (text, {'session_id': ''}), (text, {'hook_event_name': 'PreToolUse'}),
            (text, {'cwd': str(guards.ROOT.parent)}),
        ):
            with self.subTest(metadata=metadata, text=value):
                self.prompt(value, **metadata)
                with self.assertRaises(RuntimeError):
                    release.execute(uid)
        self.perform.assert_not_called()

    def test_cancelled_decision_stays_closed(self):
        uid = release.prepare('merge', '7')['id']
        self.prompt(f'отменяю 3 {uid}')
        with self.assertRaises(RuntimeError):
            release.approve(uid, 'approve')
        with self.assertRaises(RuntimeError):
            release.execute(uid)
        self.perform.assert_not_called()

    def test_owner_can_cancel_after_approval_before_execution(self):
        uid = release.prepare('publish', '7')['id']
        self.prompt(f'подтверждаю 1 {uid}')
        self.prompt(f'отменяю 1 {uid}')
        with self.assertRaises(RuntimeError):
            release.execute(uid)
        self.perform.assert_not_called()

    def test_migrations_require_explicit_backup_confirmation_for_merge(self):
        self.original['migrations'] = ['quickplay/migrations/0003_demo.py']
        uid = release.prepare('merge', '7')['id']
        self.prompt(f'подтверждаю 3 {uid}')
        with self.assertRaises(RuntimeError):
            release.execute(uid)
        self.perform.assert_not_called()
        self.prompt(f'подтверждаю 3 {uid} копия проверена')
        release.execute(uid)
        self.perform.assert_called_once_with('merge', self.original)

    def test_changed_head_invalidates_even_if_restored(self):
        uid = release.prepare('merge', '7')['id']
        release.approve(uid, 'approve')
        self.snapshot.return_value = dict(self.original, head='c' * 40)
        with self.assertRaises(RuntimeError):
            release.execute(uid)
        self.snapshot.return_value = self.original
        with self.assertRaises(RuntimeError):
            release.execute(uid)
        self.perform.assert_not_called()

    def test_approval_expires(self):
        uid = release.prepare('publish', '7')['id']
        release.approve(uid, 'approve')
        with patch.object(time, 'time', return_value=time.time() + 1801):
            with self.assertRaises(RuntimeError):
                release.execute(uid)
        self.perform.assert_not_called()

    def test_unknown_external_result_does_not_trigger_retry(self):
        uid = release.prepare('pr', '7')['id']
        release.approve(uid, 'approve')
        self.perform.side_effect = RuntimeError('lost connection')
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                release.execute(uid)
        self.perform.assert_called_once()


if __name__ == '__main__':
    unittest.main()
