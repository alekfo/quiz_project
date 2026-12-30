"""Build a clean static release. Only --publish writes to the shared volume."""

import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.conf import settings
from django.core.management import call_command
from django.template.base import Lexer, TokenType
from django.test import override_settings

MANIFEST = 'staticfiles.json'
RETENTION = 30 * 24 * 60 * 60
VERSION = re.compile(r'\.[0-9a-f]{12}\.[^./]+$')


def verify(build, templates):
    paths = json.loads((build / MANIFEST).read_text(encoding='utf-8'))['paths']
    if not paths:
        raise ValueError('Empty static manifest')
    for name in paths.values():
        if not (build / name).is_file():
            raise ValueError(f'Missing static file: {name}')
    for template in templates:
        for token in Lexer(template.read_text(encoding='utf-8')).tokenize():
            if token.token_type != TokenType.BLOCK:
                continue
            parts = token.split_contents()
            if len(parts) < 2 or parts[0] != 'static' or parts[1][0] not in "'\"":
                continue
            name = parts[1][1:-1]
            if name not in paths:
                raise ValueError(f'{template}:{token.lineno}: missing static file {name}')
    return paths


def publish(build, root, paths, now):
    root = root.resolve()
    meta = root / '.release'
    meta.mkdir(parents=True, exist_ok=True)
    manifest = root / MANIFEST
    previous = json.loads(manifest.read_text(encoding='utf-8'))['paths'] if manifest.exists() else {}
    index = meta / 'retired.json'
    retired = json.loads(index.read_text(encoding='utf-8')) if index.exists() else {}
    active = set(paths) | set(paths.values())
    # Start the grace period when a version is replaced, even if it was built years ago.
    for name in previous.values():
        if name not in active and VERSION.search(name):
            retired[name] = now
    for name in active:
        retired.pop(name, None)

    with TemporaryDirectory(dir=meta) as work:
        staging = Path(work) / 'pending'
        for name in sorted(active):
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build / name, staging)
            staging.replace(target)
        staging.write_text(json.dumps(retired), encoding='utf-8')
        staging.replace(index)
        shutil.copyfile(build / MANIFEST, staging)
        staging.replace(manifest)

    for name, since in list(retired.items()):
        if now - since < RETENTION:
            continue
        target = root / name
        if not VERSION.search(name) or not target.resolve().is_relative_to(root) or target.is_symlink():
            raise ValueError('Invalid retired static path')
        target.unlink(missing_ok=True)
        del retired[name]
    pending = meta / 'retired.tmp'
    pending.write_text(json.dumps(retired), encoding='utf-8')
    pending.replace(index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'quiz_project.settings')
    django.setup()
    if settings.DEBUG:
        parser.error('Static releases require DEBUG=False')
    root = settings.STATIC_ROOT
    with TemporaryDirectory() as work:
        build = Path(work)
        with override_settings(STATIC_ROOT=build):
            call_command('collectstatic', interactive=False, verbosity=0)
        base = settings.BASE_DIR
        folders = [base / 'templates', *base.glob('*/templates')]
        paths = verify(build, (file for folder in folders for file in folder.rglob('*.html')))
        if args.publish:
            publish(build, root, paths, time.time())
        print(f'Checked {len(paths)} static files.')


if __name__ == '__main__':
    main()
