"""Recorded SQLite migrations with per-file atomicity and concurrent-start safety.

Do not use Connection.executescript here: sqlite3 may commit the open transaction
before executing that script, separating DDL/backfills from their version record.
"""
from __future__ import annotations

from pathlib import Path
import re
import sqlite3
import time


class MigrationError(RuntimeError):
    pass


def _files(directory):
    directory = Path(directory)
    if not directory.is_dir():
        raise MigrationError('数据库迁移目录不存在。')
    versions = {}
    for path in directory.glob('*.sql'):
        match = re.fullmatch(r'(\d+)(?:[_-].*)?\.sql', path.name)
        if not match or int(match[1]) < 1:
            raise MigrationError(f'迁移文件名必须以正整数版本开头：{path.name}')
        version = int(match[1])
        if version in versions:
            raise MigrationError(f'发现重复的数据库迁移版本：{version}')
        versions[version] = path
    return sorted(versions.items())


def _statements(script):
    pending = []
    for character in script:
        pending.append(character)
        if character == ';':
            candidate = ''.join(pending)
            # Understands quoted semicolons, comments and complete CREATE TRIGGER
            # bodies; splitting on ';' or lines alone corrupts valid SQLite SQL.
            if sqlite3.complete_statement(candidate):
                yield candidate
                pending = []
    tail = ''.join(pending).strip()
    if tail:
        yield tail


def _command(statement):
    without_comments = re.sub(r'(?s)^(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)*', '', statement)
    match = re.match(r'[A-Za-z]+', without_comments)
    return match[0].upper() if match else ''


def _wait_for_lock(operation):
    # Store sets busy_timeout=30s. Short-timeout standalone connections still get
    # the same bounded wait during API/worker startup races.
    deadline = time.monotonic() + 30
    while True:
        try:
            operation()
            return
        except sqlite3.OperationalError as exc:
            if not ('locked' in str(exc).lower() or 'busy' in str(exc).lower()) or time.monotonic() >= deadline:
                raise
            time.sleep(.025)


def apply_migrations(connection, directory: Path) -> list[int]:
    """Apply unrecorded numbered SQL files and return the versions applied here.

    Accepts sqlite3.Connection or SQLAlchemy's raw DBAPI connection proxy. The
    caller must supply a connection with no active transaction; this function
    owns each migration transaction. Existing version INSERTs in SQL files are
    supported, and files without such an INSERT are recorded by the runner.
    """
    files = _files(directory)
    if connection.in_transaction:
        raise MigrationError('迁移需要独立连接，不能在已有事务内执行。')
    applied = []
    for version, path in files:
        try:
            _wait_for_lock(lambda: connection.execute('BEGIN IMMEDIATE'))
            connection.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)')
            # Recheck inside the write lock: another process may have completed
            # this migration after this process enumerated the SQL directory.
            before = {row[0] for row in connection.execute('SELECT version FROM schema_migrations').fetchall()}
            if version in before:
                _wait_for_lock(connection.commit)
                continue
            script = path.read_text(encoding='utf-8-sig')
            for statement in _statements(script):
                if _command(statement) in {'BEGIN', 'COMMIT', 'END', 'ROLLBACK', 'SAVEPOINT', 'RELEASE', 'VACUUM', 'ATTACH', 'DETACH'}:
                    raise MigrationError('迁移 SQL 不得自行提交事务或修改其他数据库。')
                connection.execute(statement)
            after = {row[0] for row in connection.execute('SELECT version FROM schema_migrations').fetchall()}
            if not before.issubset(after) or (after - before - {version}):
                raise MigrationError('迁移 SQL 修改了其他版本的执行记录。')
            connection.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,datetime('now'))", (version,))
            _wait_for_lock(connection.commit)
            applied.append(version)
        except Exception as exc:
            connection.rollback()
            raise MigrationError(f'数据库迁移 {path.name} 失败，当前文件已回滚。') from exc
    return applied
