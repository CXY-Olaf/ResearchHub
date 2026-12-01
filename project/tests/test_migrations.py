"""Migration acceptance with throwaway databases, never production data."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time
import json
import subprocess
import sys

import pytest

from backend.app import db as database
from backend.app.migrations import apply_migrations, MigrationError


def seed_scripts(root):
    directory = root / 'backend' / 'migrations'
    directory.mkdir(parents=True)
    (directory / '001.sql').write_text('''
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample(id INTEGER PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO sample(id,value) VALUES(1,'before');
INSERT OR IGNORE INTO schema_migrations VALUES(1,datetime('now'));
''', encoding='utf-8')
    (directory / '002_alter.sql').write_text('''
ALTER TABLE sample ADD COLUMN detail TEXT;
UPDATE sample SET value=value || '-migrated', detail='backfilled';
INSERT OR IGNORE INTO schema_migrations VALUES(2,datetime('now'));
''', encoding='utf-8')
    return directory


def test_store_restart_does_not_replay_recorded_non_idempotent_alter(tmp_path, monkeypatch):
    seed_scripts(tmp_path)
    monkeypatch.setattr(database, 'ROOT', tmp_path)
    first = database.Store(tmp_path / 'data')
    first.engine.dispose()
    second = database.Store(tmp_path / 'data')
    try:
        with second.connect() as connection:
            row = connection.execute('SELECT value,detail FROM sample').fetchone()
            assert tuple(row) == ('before-migrated', 'backfilled')
    finally:
        second.engine.dispose()


def test_only_new_file_executes_and_backfill_never_repeats(tmp_path):
    directory = seed_scripts(tmp_path)
    with sqlite3.connect(tmp_path / 'fixture.db') as connection:
        assert apply_migrations(connection, directory) == [1, 2]
        assert apply_migrations(connection, directory) == []
        (directory / '003_new_backfill.sql').write_text("UPDATE sample SET detail=detail || '-new';", encoding='utf-8')
        assert apply_migrations(connection, directory) == [3]
        assert apply_migrations(connection, directory) == []
        assert connection.execute('SELECT value,detail FROM sample').fetchone() == ('before-migrated', 'backfilled-new')
        assert [row[0] for row in connection.execute('SELECT version FROM schema_migrations ORDER BY version')] == [1, 2, 3]


def test_current_numbered_sql_files_upgrade_legacy_database_without_replay(tmp_path):
    directory = database.ROOT / 'backend' / 'migrations'
    files = sorted(directory.glob('*.sql'))
    with sqlite3.connect(tmp_path / 'legacy.db') as connection:
        # Simulate a database created by the old runner, using the existing
        # 001/002 scripts and their own version INSERTs.
        for path in files[:2]:
            connection.executescript(path.read_text(encoding='utf-8'))
        before = list(connection.execute('SELECT version,applied_at FROM schema_migrations ORDER BY version'))
        expected = [int(path.name.split('_')[0].split('.')[0]) for path in files[2:]]
        assert apply_migrations(connection, directory) == expected
        assert list(connection.execute('SELECT version,applied_at FROM schema_migrations WHERE version<=2 ORDER BY version')) == before
        assert apply_migrations(connection, directory) == []


def test_failure_rolls_back_ddl_backfill_and_version_record_then_can_retry(tmp_path):
    directory = seed_scripts(tmp_path)
    second = directory / '002_alter.sql'
    second.write_text("""
ALTER TABLE sample ADD COLUMN detail TEXT;
UPDATE sample SET value='should roll back';
INSERT INTO schema_migrations VALUES(2,datetime('now'));
INSERT INTO nonexistent_table VALUES(1);
""", encoding='utf-8')
    with sqlite3.connect(tmp_path / 'atomic.db') as connection:
        with pytest.raises(MigrationError, match='002_alter.sql'):
            apply_migrations(connection, directory)
        assert not connection.in_transaction
        assert [row[1] for row in connection.execute('PRAGMA table_info(sample)')] == ['id', 'value']
        assert connection.execute('SELECT value FROM sample').fetchone()[0] == 'before'
        assert list(connection.execute('SELECT version FROM schema_migrations')) == [(1,)]
        second.write_text("ALTER TABLE sample ADD COLUMN detail TEXT; UPDATE sample SET detail='retry succeeded';", encoding='utf-8')
        assert apply_migrations(connection, directory) == [2]
        assert connection.execute('SELECT detail FROM sample').fetchone()[0] == 'retry succeeded'
        assert apply_migrations(connection, directory) == []


def test_trigger_bodies_comments_quoted_semicolons_and_unterminated_final_statement(tmp_path):
    directory = tmp_path / 'migrations'
    directory.mkdir()
    (directory / '1_triggers.sql').write_text("""-- comment containing a semicolon ;
CREATE TABLE sample(id INTEGER);
CREATE TABLE audit(value TEXT);
CREATE TRIGGER sample_audit AFTER INSERT ON sample BEGIN
 INSERT INTO audit VALUES('quoted; semicolon');
 INSERT INTO audit VALUES('second trigger statement');
END;
INSERT INTO sample VALUES(1); INSERT INTO sample VALUES(2);
-- trailing comment with ; and no terminal statement semicolon
""", encoding='utf-8')
    (directory / '2_final.sql').write_text("UPDATE sample SET id=id+10", encoding='utf-8')
    (directory / '10_numeric_order.sql').write_text("UPDATE sample SET id=id*2;", encoding='utf-8')
    with sqlite3.connect(tmp_path / 'triggers.db') as connection:
        assert apply_migrations(connection, directory) == [1, 2, 10]
        assert list(connection.execute('SELECT id FROM sample ORDER BY id')) == [(22,), (24,)]
        assert connection.execute('SELECT COUNT(*) FROM audit').fetchone()[0] == 4
        assert connection.execute('SELECT value FROM audit LIMIT 1').fetchone()[0] == 'quoted; semicolon'


def test_concurrent_initializers_apply_each_file_and_non_idempotent_backfill_once(tmp_path):
    directory = seed_scripts(tmp_path)
    second = directory / '002_alter.sql'
    second.write_text(second.read_text(encoding='utf-8') + '\nSELECT migration_pause();', encoding='utf-8')
    barrier = threading.Barrier(6)
    database_path = tmp_path / 'concurrent.db'
    def initialize(_number):
        # Separate DBAPI connections model separate API/worker processes. A
        # timeout of zero exercises the runner's bounded lock-wait path.
        connection = sqlite3.connect(database_path, timeout=0)
        connection.create_function('migration_pause', 0, lambda: time.sleep(.08) or 1)
        try:
            barrier.wait(timeout=10)
            return apply_migrations(connection, directory)
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=6) as executor:
        results = list(executor.map(initialize, range(6)))
    assert sorted(version for versions in results for version in versions) == [1, 2]
    with sqlite3.connect(database_path) as connection:
        assert connection.execute('SELECT value,detail FROM sample').fetchone() == ('before-migrated', 'backfilled')
        assert connection.execute('SELECT COUNT(*) FROM schema_migrations').fetchone()[0] == 2


def test_reject_duplicate_number_before_mutating_database(tmp_path):
    directory = seed_scripts(tmp_path)
    (directory / '002_duplicate.sql').write_text('SELECT 1;', encoding='utf-8')
    with sqlite3.connect(tmp_path / 'duplicate.db') as connection:
        with pytest.raises(MigrationError, match='重复'):
            apply_migrations(connection, directory)
        assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] == 0


def test_embedded_commit_cannot_escape_atomic_transaction(tmp_path):
    directory = seed_scripts(tmp_path)
    (directory / '002_alter.sql').write_text("ALTER TABLE sample ADD COLUMN leaked TEXT; COMMIT;", encoding='utf-8')
    with sqlite3.connect(tmp_path / 'commit.db') as connection:
        with pytest.raises(MigrationError):
            apply_migrations(connection, directory)
        assert 'leaked' not in {row[1] for row in connection.execute('PRAGMA table_info(sample)')}
        assert list(connection.execute('SELECT version FROM schema_migrations')) == [(1,)]


def test_requires_fresh_connection_without_committing_callers_work(tmp_path):
    directory = seed_scripts(tmp_path)
    with sqlite3.connect(tmp_path / 'existing-transaction.db') as connection:
        connection.execute('CREATE TABLE unrelated(value TEXT)')
        connection.execute("INSERT INTO unrelated VALUES('uncommitted')")
        with pytest.raises(MigrationError, match='已有事务'):
            apply_migrations(connection, directory)
        assert connection.in_transaction
        connection.rollback()
        assert connection.execute('SELECT COUNT(*) FROM unrelated').fetchone()[0] == 0


def test_separate_api_worker_processes_cannot_repeat_non_idempotent_migration(tmp_path):
    directory = seed_scripts(tmp_path)
    second = directory / '002_alter.sql'
    second.write_text(second.read_text(encoding='utf-8') + '\nSELECT migration_pause();', encoding='utf-8')
    code = '''
import json, sqlite3, sys, time
from pathlib import Path
from backend.app.migrations import apply_migrations
connection = sqlite3.connect(sys.argv[1], timeout=0)
connection.create_function('migration_pause', 0, lambda: time.sleep(.15) or 1)
try:
    print(json.dumps(apply_migrations(connection, Path(sys.argv[2]))))
finally:
    connection.close()
'''
    processes = [subprocess.Popen([sys.executable, '-c', code, str(tmp_path / 'processes.db'), str(directory)],
                                 cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True) for _ in range(4)]
    results = []
    try:
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            assert process.returncode == 0, stderr
            results.extend(json.loads(stdout))
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    assert sorted(results) == [1, 2]
    with sqlite3.connect(tmp_path / 'processes.db') as connection:
        assert connection.execute('SELECT value FROM sample').fetchone()[0] == 'before-migrated'
