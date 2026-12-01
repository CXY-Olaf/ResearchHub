"""Versioned task instructions; runtime schemas and evidence rules stay separate.

Binding snapshots are plain JSON values suitable for durable job checkpoints.
Editing a draft never changes an existing feature binding or an older snapshot.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from .settings import ROOT, dumps, now

FEATURES = (
    {'id': 'screen', 'name': '相关性筛选', 'description': '依据摘要判断与研究目标的关联。'},
    {'id': 'classify', 'name': '交叉分类', 'description': '建议领域、任务和方法标签。'},
    {'id': 'deep_read', 'name': '重点精读', 'description': '分析已获取的正文，保留来源证据与阅读缺口。'},
    {'id': 'verify', 'name': '证据解读（辅助）', 'description': '辅助理解已获取证据，不授予资源开放或会议录用状态。'},
    {'id': 'synthesize', 'name': '日报摘要', 'description': '依据校验后的资料整理中文摘要。'},
)
FEATURE_IDS = frozenset(feature['id'] for feature in FEATURES)
MAX_BODY = 12000
MAX_NAME = 60
MAX_DESCRIPTION = 240
_SECRET = re.compile(r'\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{25,})\b')


class TemplateError(ValueError):
    def __init__(self, message, status_code=422):
        super().__init__(message)
        self.status_code = status_code


def _feature(value):
    if value not in FEATURE_IDS:
        raise TemplateError('未知的模板用途。')
    return value


def _body(value):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_BODY or '\x00' in value:
        raise TemplateError(f'模板正文应为非空文本，最多 {MAX_BODY} 字符。')
    if _SECRET.search(value):
        raise TemplateError('模板只写任务指令，请移除 API Key 等凭据。')
    return value


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME or any(ord(c) < 32 for c in value):
        raise TemplateError(f'模板名称应为 1–{MAX_NAME} 字符的单行文本。')
    return value.strip()


def _description(value):
    if not isinstance(value, str) or len(value) > MAX_DESCRIPTION or '\x00' in value:
        raise TemplateError(f'模板说明应为不超过 {MAX_DESCRIPTION} 字符的文本。')
    return value.strip()


def _hash(body):
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def _revision(db, template_id, version=None, include_deleted=False):
    row = db.execute('SELECT * FROM prompt_templates WHERE id=?', (template_id,)).fetchone()
    if not row or (row['deleted_at'] and not include_deleted):
        raise TemplateError('模板不存在或已删除。', 404)
    number = row['latest_version'] if version is None else version
    rev = db.execute('SELECT * FROM prompt_template_versions WHERE template_id=? AND version=?', (template_id, number)).fetchone()
    if not rev:
        raise TemplateError('模板版本不存在。', 404)
    return {'id': template_id, 'template_id': template_id, 'feature': row['feature'],
            'builtin': bool(row['builtin']), 'latest_version': row['latest_version'],
            'version': rev['version'], 'name': rev['name'], 'description': rev['description'],
            'body': rev['body'], 'content_hash': rev['content_hash'], 'created_at': rev['created_at']}


def _insert_revision(db, template_id, version, name, body, description):
    db.execute('INSERT INTO prompt_template_versions VALUES(?,?,?,?,?,?,?)',
               (template_id, version, name, description, body, _hash(body), now()))


def ensure_builtins(store):
    # Validate all builtins before a transaction: an incomplete installation must
    # not silently seed only part of the feature registry.
    bodies = {}
    for feature in FEATURES:
        try:
            path = ROOT / 'prompts' / (feature['id'] + '.md')
            if path.stat().st_size > MAX_BODY * 4:
                raise ValueError()
            body = _body(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, ValueError):
            raise TemplateError(f'内置“{feature["name"]}”模板文件缺失、为空或无效。', 503) from None
        bodies[feature['id']] = body
    with store.connect(True) as db:
        for feature in FEATURES:
            fid, body = feature['id'], bodies[feature['id']]
            tid = 'builtin_' + fid
            existing = db.execute('SELECT latest_version FROM prompt_templates WHERE id=?', (tid,)).fetchone()
            if not existing:
                version = 1
                db.execute('INSERT INTO prompt_templates VALUES(?,?,?,?,?,NULL)', (tid, fid, 1, version, now()))
                _insert_revision(db, tid, version, '内置 · ' + feature['name'], body, feature['description'])
            else:
                version = existing['latest_version']
                current = _revision(db, tid, version)
                if current['content_hash'] != _hash(body):
                    version += 1
                    _insert_revision(db, tid, version, '内置 · ' + feature['name'], body, feature['description'])
                    db.execute('UPDATE prompt_templates SET latest_version=? WHERE id=?', (version, tid))
            # Defaults are inserted only once: upgrades cannot re-enable disabled
            # stages, select a newer revision, or replace a user's chosen template.
            db.execute('INSERT OR IGNORE INTO prompt_bindings VALUES(?,?,?,?,?)',
                       (fid, tid, version, 1, now()))


def _bindings(db):
    result = {}
    for row in db.execute('SELECT * FROM prompt_bindings ORDER BY feature').fetchall():
        value = _revision(db, row['template_id'], row['version'])
        value.pop('latest_version', None)  # A newer draft must not mutate a pinned snapshot.
        result[row['feature']] = {**value, 'feature': row['feature'], 'enabled': bool(row['enabled'])}
    return result


def snapshot_bindings(store):
    ensure_builtins(store)
    with store.connect() as db:
        return _bindings(db)


def catalog(store):
    ensure_builtins(store)
    with store.connect() as db:
        templates = []
        for row in db.execute('SELECT id FROM prompt_templates WHERE deleted_at IS NULL ORDER BY builtin DESC,created_at,id').fetchall():
            item = _revision(db, row['id'])
            item['versions'] = [dict(version) for version in db.execute(
                'SELECT version,name,description,content_hash,created_at FROM prompt_template_versions WHERE template_id=? ORDER BY version DESC',
                (row['id'],)).fetchall()]
            templates.append(item)
        result = {'templates': templates, 'bindings': _bindings(db), 'features': [dict(feature) for feature in FEATURES]}
    from .settings import config
    result['call_budget'] = store.preferences().get('preferences', {}).get('max_model_calls', config().get('preferences', {}).get('max_model_calls', 12))
    return result


def enable_all(store, confirmed=False):
    if confirmed is not True:
        raise TemplateError('请确认启用全部日报步骤。')
    ensure_builtins(store)
    from .settings import config
    default_budget = config().get('preferences', {}).get('max_model_calls', 12)
    with store.connect(True) as db:
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            raise TemplateError('有任务正在运行，请完成或取消后再启用全部步骤。', 409)
        row = db.execute('SELECT payload FROM settings WHERE key=?', ('preferences',)).fetchone()
        preferences = json.loads(row['payload']) if row else {}
        preferences['max_model_calls'] = max(12, preferences.get('max_model_calls', default_budget))
        db.execute('UPDATE prompt_bindings SET enabled=1,updated_at=?', (now(),))
        db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload', ('preferences', dumps(preferences)))
    return catalog(store)


def get_template(store, template_id, version=None):
    ensure_builtins(store)
    with store.connect() as db:
        return _revision(db, template_id, version)


def list_versions(store, template_id):
    ensure_builtins(store)
    with store.connect() as db:
        _revision(db, template_id)
        return {'versions': [_revision(db, template_id, row['version']) for row in db.execute(
            'SELECT version FROM prompt_template_versions WHERE template_id=? ORDER BY version DESC', (template_id,)).fetchall()]}


def create_template(store, *, name, feature, body, description=''):
    name, feature, body, description = _name(name), _feature(feature), _body(body), _description(description)
    ensure_builtins(store)
    tid = 'tpl_' + uuid.uuid4().hex
    with store.connect(True) as db:
        db.execute('INSERT INTO prompt_templates VALUES(?,?,?,?,?,NULL)', (tid, feature, 0, 1, now()))
        _insert_revision(db, tid, 1, name, body, description)
        return _revision(db, tid)


def update_template(store, template_id, *, name, body, expected_version, description=None, feature=None):
    name, body = _name(name), _body(body)
    if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
        raise TemplateError('请提供正在编辑的版本号。')
    ensure_builtins(store)
    with store.connect(True) as db:
        old = _revision(db, template_id)
        if old['builtin']:
            raise TemplateError('内置模板只读，请复制后编辑。', 409)
        if feature is not None and feature != old['feature']:
            raise TemplateError('不能修改模板用途，请新建对应用途的模板。')
        if old['version'] != expected_version:
            raise TemplateError('模板已被更新，请重新打开最新版本后编辑。', 409)
        desc = old['description'] if description is None else _description(description)
        number = old['version'] + 1
        _insert_revision(db, template_id, number, name, body, desc)
        db.execute('UPDATE prompt_templates SET latest_version=? WHERE id=?', (number, template_id))
        return _revision(db, template_id)


def delete_template(store, template_id):
    ensure_builtins(store)
    with store.connect(True) as db:
        item = _revision(db, template_id)
        if item['builtin']:
            raise TemplateError('内置模板不可删除。', 409)
        if db.execute('SELECT feature FROM prompt_bindings WHERE template_id=? LIMIT 1', (template_id,)).fetchone():
            raise TemplateError('模板仍被功能绑定，请先切换到其他模板。', 409)
        db.execute('UPDATE prompt_templates SET deleted_at=? WHERE id=?', (now(), template_id))
    return {'deleted': True, 'id': template_id}


def bind_template(store, feature, *, template_id, version, enabled, confirmed=False):
    feature = _feature(feature)
    if confirmed is not True:
        raise TemplateError('请确认接入此模板版本。')
    if not isinstance(enabled, bool) or not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise TemplateError('启用状态或模板版本无效。')
    ensure_builtins(store)
    with store.connect(True) as db:
        # Job creation uses the same BEGIN IMMEDIATE lock. No check/update race.
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            raise TemplateError('有任务正在排队或运行，请完成或取消后再更改功能绑定。', 409)
        item = _revision(db, template_id, version)
        if item['feature'] != feature:
            raise TemplateError('模板用途与功能不匹配。')
        db.execute('UPDATE prompt_bindings SET template_id=?,version=?,enabled=?,updated_at=? WHERE feature=?',
                   (template_id, version, int(enabled), now(), feature))
    return catalog(store)
