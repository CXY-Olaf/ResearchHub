"""Offline, portable backup/restore. Stop the application before running."""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

from backend.app.settings import DATA, ROOT, APP_HOME, now


def inside_workspace(value: str) -> Path:
    path = Path(value).resolve()
    if not path.is_relative_to(APP_HOME.resolve()):
        raise ValueError('备份/恢复目标必须在项目目录中')
    return path


def main():
    # Windows pipes may default to an ANSI encoding that cannot represent the
    # CLI's Chinese messages or a user's folder names. Emit portable UTF-8.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['backup', 'restore'])
    parser.add_argument('path', help='备份目录（必须在项目目录中）')
    args = parser.parse_args()
    path = inside_workspace(args.path)
    if path == DATA or path.is_relative_to(DATA) or DATA.is_relative_to(path):
        raise SystemExit('备份目录不能包含数据目录，或位于数据目录内部')
    if args.action == 'backup':
        if path.exists():
            raise SystemExit('目标已存在。请使用新目录以保留已有备份。')
        path.mkdir(parents=True)
        with sqlite3.connect(DATA / 'research.db') as source, sqlite3.connect(path / 'research.db') as target:
            source.backup(target)
        for directory in ('papers', 'reports', 'repositories', 'jobs', 'evidence'):
            if (DATA / directory).exists():
                shutil.copytree(DATA / directory, path / directory)
        # Earlier report revisions may still reference HTTP raw paths. These are
        # scholarly evidence, so include them rather than treating them as disposable.
        if (DATA / 'cache' / 'http').exists():
            shutil.copytree(DATA / 'cache' / 'http', path / 'cache' / 'http')
        if (DATA / 'model-config.json').exists():
            shutil.copy2(DATA / 'model-config.json', path / 'model-config.json')
        (path / 'backup-manifest.json').write_text(json.dumps({'schema_version': '1.0', 'created_at': now(), 'raw_http_evidence_included': True, 'rate_limit_cache_included': False}, indent=2), encoding='utf-8')
        print(f'备份已创建：{path}')
    else:
        if not (path / 'backup-manifest.json').exists() or not (path / 'research.db').is_file():
            raise SystemExit('不是有效备份目录')
        if DATA.exists() and any(DATA.iterdir()):
            raise SystemExit('恢复目标不为空。请设置 RESEARCH_DATA_DIR 为项目内新的空目录；不会覆盖已有资料。')
        DATA.mkdir(parents=True, exist_ok=True)
        for file in path.iterdir():
            if file.name == 'backup-manifest.json':
                continue
            if file.is_dir():
                shutil.copytree(file, DATA / file.name)
            else:
                shutil.copy2(file, DATA / file.name)
        print(f'已恢复到：{DATA}')


if __name__ == '__main__':
    main()
