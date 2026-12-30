import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from channels.testing import HttpCommunicator, WebsocketCommunicator

from quiz_project.testing import BaseTestCase

from . import server


class BrowserIsolationTests(BaseTestCase):
    def test_only_temporary_databases_and_local_services(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            options = server.build_settings(root)
            self.assertEqual(set(options['DATABASES']), {'default'})
            db = options['DATABASES']['default']
            self.assertEqual(db['ENGINE'], 'django.db.backends.sqlite3')
            self.assertEqual(Path(db['NAME']), root / 'bootstrap.sqlite3')
            self.assertEqual(Path(db['TEST']['NAME']), root / 'test.sqlite3')
            for key in ('MEDIA_ROOT', 'QUESTION_MEDIA_ROOT', 'FILE_UPLOAD_TEMP_DIR', 'STATIC_ROOT'):
                self.assertTrue(Path(options[key]).resolve().is_relative_to(root), key)
            self.assertEqual(options['CACHES']['default']['BACKEND'],
                             'django.core.cache.backends.locmem.LocMemCache')
            self.assertEqual(options['CHANNEL_LAYERS']['default']['BACKEND'],
                             'channels.layers.InMemoryChannelLayer')
            self.assertEqual(options['EMAIL_BACKEND'], 'django.core.mail.backends.locmem.EmailBackend')

    def test_refuses_reuse_of_existing_data(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'existing').mkdir()
            with self.assertRaises(RuntimeError):
                server.build_settings(root)
            self.assertTrue((root / 'existing').is_dir())

    async def test_control_endpoints_accept_only_local_authorized_stop(self):
        application, stop = AsyncMock(), Mock()
        endpoint = server.TestEndpoint(application, 'http://127.0.0.1:8123', 'run-1', 'opaque', stop)

        async def request(path, method='GET', token=None, host=b'127.0.0.1:8123',
                          origin=b'http://127.0.0.1:8123', client='127.0.0.1'):
            headers = [(b'host', host), (b'origin', origin)]
            if token is not None:
                headers.append((b'x-browser-test-token', token))
            http = HttpCommunicator(endpoint, method, path, headers=headers)
            http.scope['client'] = (client, 43210)
            return await http.get_response()

        ready = await request('/__browser_tests__/ready/')
        self.assertEqual(ready['status'], 200)
        self.assertEqual(json.loads(ready['body']), {'runId': 'run-1'})
        stop_path = '/__browser_tests__/stop/'
        for kwargs in (
            {'token': None}, {'token': b'wrong'}, {'origin': b'https://example.invalid'},
            {'host': b'example.invalid'}, {'client': '192.0.2.1'},
        ):
            with self.subTest(kwargs=kwargs):
                response = await request(stop_path, 'POST', **{'token': b'opaque', **kwargs})
                self.assertEqual(response['status'], 403)
                stop.assert_not_called()
        self.assertEqual((await request('/ai_generator/'))['status'], 403)
        self.assertEqual((await request(stop_path, 'POST', token=b'opaque'))['status'], 204)
        stop.assert_called_once_with()
        application.assert_not_awaited()

    async def test_foreign_websocket_origin_is_rejected_before_application(self):
        application = AsyncMock()
        endpoint = server.TestEndpoint(application, 'http://127.0.0.1:8123', 'run-1', 'opaque', Mock())
        ws = WebsocketCommunicator(endpoint, '/ws/quickplay/room/1/', headers=[
            (b'host', b'127.0.0.1:8123'), (b'origin', b'https://example.invalid'),
        ])
        ws.scope['client'] = ('127.0.0.1', 43210)
        self.assertEqual(await ws.connect(), (False, 1008))
        await ws.wait()
        application.assert_not_awaited()
