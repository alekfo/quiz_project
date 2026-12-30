"""Запуск отдельным процессом: python -m quiz_project.browser_tests.server."""

import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile


BASE = Path(__file__).resolve().parents[2]
LOOPBACK = "127.0.0.1"
MAX_SECONDS = 300


def build_settings(root: Path):
    """Не импортируем рабочие настройки, даже при наличии переменных окружения."""
    if not root.is_absolute() or root.is_symlink() or not root.is_dir() or any(root.iterdir()):
        raise RuntimeError("Нужен новый пустой каталог стенда.")
    return {
        "BASE_DIR": BASE,
        "SECRET_KEY": secrets.token_urlsafe(48),
        "DEBUG": False,
        "ALLOWED_HOSTS": [LOOPBACK],
        "ROOT_URLCONF": "quiz_project.urls",
        "AUTH_USER_MODEL": "users.User",
        "LANGUAGE_CODE": "ru",
        "TIME_ZONE": "Europe/Moscow",
        "LOGIN_URL": "/users/login/",
        "LOGIN_REDIRECT_URL": "/quizzes/menu/",
        "LOGOUT_REDIRECT_URL": "/users/login/",
        "INSTALLED_APPS": [
            "daphne", "django.contrib.admin", "django.contrib.auth",
            "django.contrib.contenttypes", "django.contrib.sessions",
            "django.contrib.messages", "django.contrib.staticfiles", "channels",
            "quizzes", "ai_generator", "users", "gameplay", "multiplayer",
            "social", "quiz_statistics", "quickplay",
        ],
        "MIDDLEWARE": [
            "django.middleware.security.SecurityMiddleware",
            "django.contrib.sessions.middleware.SessionMiddleware",
            "django.middleware.common.CommonMiddleware",
            "django.middleware.csrf.CsrfViewMiddleware",
            "django.contrib.auth.middleware.AuthenticationMiddleware",
            "django.contrib.messages.middleware.MessageMiddleware",
            "django.middleware.clickjacking.XFrameOptionsMiddleware",
            "quiz_project.middleware.HtmxLoginRedirectMiddleware",
        ],
        "TEMPLATES": [{
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "DIRS": [BASE / "templates"],
            "APP_DIRS": True,
            "OPTIONS": {"context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "quiz_statistics.context_processors.notification_counts",
            ]},
        }],
        "DATABASES": {"default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(root / "bootstrap.sqlite3"),
            "TEST": {"NAME": str(root / "test.sqlite3")},
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 10},
        }},
        "CACHES": {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
        "CHANNEL_LAYERS": {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
        "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        "SUPPORT_EMAIL": "support@example.invalid",
        "STATIC_URL": "/static/",
        "STATICFILES_DIRS": [BASE / "static"],
        "STATIC_ROOT": root / "staticfiles",
        "MEDIA_URL": "/media/",
        "MEDIA_ROOT": root / "media",
        "QUESTION_MEDIA_ROOT": root / "private_media",
        "QUESTION_MEDIA_USE_NGINX": False,
        "FILE_UPLOAD_TEMP_DIR": str(root),
    }


class TestEndpoint:
    """Проверка адреса и служебные маршруты только внутри временного процесса."""

    def __init__(self, application, origin, run_id, stop_token, stop):
        self.application = application
        self.origin = origin
        self.run_id = run_id
        self.stop_token = stop_token
        self.stop = stop

    async def __call__(self, scope, receive, send):
        headers = dict(scope["headers"])
        client = scope.get("client")
        origin = self.origin.encode("ascii")
        local = (
            client and client[0] == LOOPBACK
            and headers.get(b"host") == origin.removeprefix(b"http://")
            and headers.get(b"origin", origin) == origin
        )
        if scope["type"] == "websocket":
            if not local:
                await send({"type": "websocket.close", "code": 1008})
                return
            return await self.application(scope, receive, send)

        path = scope["path"]
        method = scope["method"]
        status, body = 403, b""
        if local and not path.startswith("/ai_generator"):
            if path == "/__browser_tests__/ready/" and method == "GET":
                status = 200
                body = json.dumps({"runId": self.run_id}).encode()
            elif path == "/__browser_tests__/stop/" and method == "POST":
                if secrets.compare_digest(
                    headers.get(b"x-browser-test-token", b""), self.stop_token.encode()
                ):
                    status = 204
            elif not path.startswith("/__browser_tests__/"):
                return await self.application(scope, receive, send)

        await send({
            "type": "http.response.start", "status": status,
            "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")],
        })
        await send({"type": "http.response.body", "body": body})
        if status == 204:
            self.stop()


def serve(root, run_id, *, awards=False):
    from daphne.server import Server, reactor
    from django.conf import settings
    from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
    from django.test import Client
    from django.urls import reverse

    from quiz_project.asgi import application
    from .fixtures import add_quickplay_media, make_quickplay

    host, series = make_quickplay(questions=3)
    add_quickplay_media(series)
    if awards:
        from .fixtures import make_awards
        make_awards(host)
    question = series.rounds.get().questions.get(order=0)
    correct_text = question.options.get(is_correct=True).text
    client = Client()
    client.force_login(host)
    cookie = settings.SESSION_COOKIE_NAME
    stop_token = secrets.token_hex(32)
    endpoint = TestEndpoint(
        ASGIStaticFilesHandler(application), "", run_id, stop_token,
        lambda: reactor.callLater(0.1, server.stop),
    )

    def ready():
        [(address, port)] = server.listening_addresses
        if address != LOOPBACK or not port:
            raise RuntimeError("Daphne не получил локальный адрес.")
        endpoint.origin = f"http://{address}:{port}"
        manifest = {
            "origin": endpoint.origin, "runId": run_id, "stopToken": stop_token,
            "editorPath": reverse("quizzes:round_update", args=[question.quiz_id]),
            "previewPath": reverse("quizzes:quizzes_preview", args=[series.pk]),
            "correctText": correct_text,
            "sessionCookie": {"name": cookie, "value": client.cookies[cookie].value},
        }
        pending = root / "ready.tmp"
        fd = os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream)
        pending.replace(root / "ready.json")
        reactor.callLater(MAX_SECONDS, server.stop)
        print(f"READY {run_id}", flush=True)

    server = Server(endpoint, endpoints=[f"tcp:port=0:interface={LOOPBACK}"], ready_callable=ready)
    server.run()
    if server.abort_start:
        raise RuntimeError("Не удалось запустить Daphne.")


def main(*, awards=False):
    import django
    from django.conf import settings
    from django.db import connections

    if settings.configured:
        raise RuntimeError("Запускайте стенд отдельным процессом.")
    run_id = secrets.token_hex(16)
    root = Path(tempfile.gettempdir()) / f"quizcrowd-e2e-{run_id}"
    root.mkdir(mode=0o700)
    try:
        settings.configure(**build_settings(root))
        django.setup()
        db = connections["default"]
        try:
            db.creation.create_test_db(verbosity=0, autoclobber=False, serialize=False)
            if db.settings_dict["NAME"] != str(root / "test.sqlite3"):
                raise RuntimeError("Не удалось изолировать тестовую БД.")
            serve(root, run_id, awards=awards)
        finally:
            connections.close_all()
    finally:
        shutil.rmtree(root)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--awards", action="store_true")
    main(**vars(parser.parse_args()))
