import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.http import HttpResponse, JsonResponse
from django.test import RequestFactory, override_settings
from django.templatetags.static import static

from .middleware import ResponseCacheMiddleware
from .static_release import MANIFEST, RETENTION, publish, verify
from .testing import BaseTestCase


class StaticReleaseTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.live = base / 'live'
        self.source = base / 'source'
        self.source.mkdir()
        self.template = base / 'page.html'
        self.template.write_text("{% load static %}{% static 'main.css' %}", encoding='utf-8')

    def build(self, color):
        (self.source / 'main.css').write_text(f'body {{color:{color}}}', encoding='utf-8')
        (self.source / 'app.js').write_text('void 0;', encoding='utf-8')
        root = self.source.parent / color
        with override_settings(
            DEBUG=False, STATIC_ROOT=root, STATICFILES_DIRS=[self.source],
            STATICFILES_FINDERS=['django.contrib.staticfiles.finders.FileSystemFinder'],
            STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.ManifestStaticFilesStorage'}},
        ):
            call_command('collectstatic', interactive=False, verbosity=0)
            paths = verify(root, [self.template])
            self.assertEqual(static('main.css'), '/static/' + paths['main.css'])
        return root, paths

    def test_release_rollback_and_retirement(self):
        first, a = self.build('red')
        second, b = self.build('blue')
        self.assertNotEqual(a['main.css'], b['main.css'])
        self.assertEqual(a['app.js'], b['app.js'])
        publish(first, self.live, a, 0)
        publish(second, self.live, b, RETENTION * 2)
        self.assertTrue((self.live / a['main.css']).exists())
        publish(first, self.live, a, RETENTION * 2 + 1)
        publish(first, self.live, a, RETENTION * 3)
        self.assertTrue((self.live / b['main.css']).exists())
        publish(first, self.live, a, RETENTION * 3 + 1)
        self.assertFalse((self.live / b['main.css']).exists())
        self.assertTrue((self.live / a['main.css']).exists())
        self.assertEqual(json.loads((self.live / MANIFEST).read_text())['paths'], a)

    def test_missing_template_reference_and_missing_output(self):
        build, paths = self.build('red')
        self.template.write_text('{% static "missing.js" as url %}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'missing.js'):
            verify(build, [self.template])
        (build / paths['main.css']).unlink()
        with self.assertRaisesRegex(ValueError, 'main'):
            verify(build, [])

    def test_failed_copy_keeps_previous_manifest(self):
        first, a = self.build('red')
        second, b = self.build('blue')
        publish(first, self.live, a, 0)
        with patch('quiz_project.static_release.shutil.copyfile', side_effect=OSError):
            with self.assertRaises(OSError):
                publish(second, self.live, b, 1)
        self.assertEqual(json.loads((self.live / MANIFEST).read_text())['paths'], a)


class ResponseCacheTests(BaseTestCase):
    def test_game_responses_are_private(self):
        for prefix in ('quickplay', 'gameplay', 'multiplayer'):
            for response in (HttpResponse(), JsonResponse({})):
                request = RequestFactory().get(f'/{prefix}/state/')
                result = ResponseCacheMiddleware(lambda _: response)(request)
                self.assertIn('private', result['Cache-Control'])
                self.assertIn('no-store', result['Cache-Control'])

    def test_html_requires_revalidation_and_preserves_no_store(self):
        request = RequestFactory().get('/quizzes/')
        response = HttpResponse(headers={'Cache-Control': 'no-store'})
        result = ResponseCacheMiddleware(lambda _: response)(request)
        self.assertIn('no-cache', result['Cache-Control'])
        self.assertIn('no-store', result['Cache-Control'])
        self.assertIn('private', result['Cache-Control'])
