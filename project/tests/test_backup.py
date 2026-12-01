import os
import subprocess
import sys

import pytest

from backend.app.db import Store
from backend.app.settings import ROOT


@pytest.mark.parametrize('output_encoding', ['utf-8', 'cp1252'])
def test_backup_restores_annotations_and_unique_evidence_without_overwrite(tmp_path, output_encoding):
    source = tmp_path / 'source'
    db = Store(source)
    p, _ = db.upsert_paper({'title': 'Synthetic backup fixture', 'authors': ['Fixture'], 'arxiv_id': '2601.00001', 'abstract': ''})
    db.annotation(p['id'], {'notes': 'Synthetic backup note, not real research'})
    db.engine.dispose()
    evidence = source / 'evidence' / 'fixture.txt'
    evidence.parent.mkdir(parents=True)
    evidence.write_text('Synthetic unique source evidence', encoding='utf-8')
    (source / 'model-config.json').write_text('{"synthetic_ciphertext_fixture":true}', encoding='utf-8')
    snapshot = tmp_path / 'snapshot'
    restored = tmp_path / 'restored'
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(source), 'PYTHONIOENCODING': output_encoding}
    result = subprocess.run([sys.executable, '-m', 'scripts.backup', 'backup', str(snapshot)], cwd=ROOT, env=env, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert '备份已创建' in result.stdout.decode('utf-8')
    env['RESEARCH_DATA_DIR'] = str(restored)
    result = subprocess.run([sys.executable, '-m', 'scripts.backup', 'restore', str(snapshot)], cwd=ROOT, env=env, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert '已恢复到' in result.stdout.decode('utf-8')
    db = Store(restored)
    assert db.paper(p['id'])['annotation']['notes'] == 'Synthetic backup note, not real research'
    assert (restored / 'evidence' / 'fixture.txt').read_text(encoding='utf-8') == 'Synthetic unique source evidence'
    assert (restored / 'model-config.json').read_bytes() == (source / 'model-config.json').read_bytes()
    db.engine.dispose()
    result = subprocess.run([sys.executable, '-m', 'scripts.backup', 'restore', str(snapshot)], cwd=ROOT, env=env, capture_output=True)
    assert result.returncode != 0
