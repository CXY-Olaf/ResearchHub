import hashlib
import json
import uuid

from ..settings import ROOT, dumps, now

KINDS = [{'id': 'explanation', 'name': '论文解读 PDF'}, {'id': 'translation', 'name': '论文译文 PDF'}, {'id': 'slides', 'name': 'LaTeX/Beamer 演示 PDF'}]
IDS = {x['id'] for x in KINDS}
DEFAULT_LAYOUT = {'font_size': 11, 'accent': 'blue', 'aspect_ratio': '169', 'show_outline': True, 'bilingual': False}


class DocumentError(ValueError):
    def __init__(self, message, status_code=422):
        super().__init__(message)
        self.status_code = status_code


def digest(value):
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def validate_layout(value=None):
    if value is not None and not isinstance(value, dict):
        raise DocumentError('排版配置格式无效。')
    if set(value or {}) - set(DEFAULT_LAYOUT):
        raise DocumentError('不支持的排版选项。')
    result = {**DEFAULT_LAYOUT, **(value or {})}
    if type(result['font_size']) is not int or result['font_size'] not in (10, 11, 12) or result['accent'] not in ('blue', 'green', 'slate') or result['aspect_ratio'] not in ('169', '43') or type(result['show_outline']) is not bool or type(result['bilingual']) is not bool:
        raise DocumentError('排版选项无效。')
    return result


def validate(name, kind, prompt, layout, description=''):
    if kind not in IDS or not isinstance(name, str) or not name.strip() or len(name) > 60:
        raise DocumentError('名称或文档类型无效。')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 12000 or '\x00' in prompt:
        raise DocumentError('内容提示词应为1–12000字符的文本。')
    if not isinstance(description, str) or len(description) > 240:
        raise DocumentError('说明最多240字符。')
    return {'name': name.strip(), 'kind': kind, 'prompt': prompt, 'layout': validate_layout(layout), 'description': description}


def _revision(db, template_id, version=None):
    row = db.execute('SELECT * FROM document_templates WHERE id=? AND deleted_at IS NULL', (template_id,)).fetchone()
    if not row:
        raise DocumentError('文档模板不存在。', 404)
    v = version if version is not None else row['latest_version']
    record = db.execute('SELECT payload FROM document_template_versions WHERE template_id=? AND version=?', (template_id, v)).fetchone()
    if not record:
        raise DocumentError('文档模板版本不存在。', 404)
    return json.loads(record['payload'])


def _insert(db, tid, version, values, builtin):
    item = {**values, 'id': tid, 'template_id': tid, 'version': version, 'builtin': builtin,
            'content_hash': digest(values), 'created_at': now()}
    db.execute('INSERT INTO document_template_versions VALUES(?,?,?)', (tid, version, dumps(item)))
    return item


def ensure(store):
    try:
        defaults = json.loads((ROOT / 'backend' / 'latex' / 'defaults.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise DocumentError('内置文档模板缺失或无效。', 503) from None
    with store.connect(True) as db:
        for kind in KINDS:
            k = kind['id']
            if defaults[k].get('prompt_file'):
                folder = (ROOT / 'backend' / 'latex').resolve()
                path = (folder / defaults[k]['prompt_file']).resolve()
                if not path.is_relative_to(folder): raise DocumentError('内置提示词路径无效。', 503)
                prompt = path.read_text(encoding='utf-8')
            else: prompt = defaults[k]['prompt']
            values = validate(defaults[k]['name'], k, prompt, DEFAULT_LAYOUT)
            tid = 'builtin_document_' + k
            row = db.execute('SELECT latest_version FROM document_templates WHERE id=?', (tid,)).fetchone()
            v = row['latest_version'] if row else 1
            if not row:
                db.execute('INSERT INTO document_templates VALUES(?,?,?,?,NULL)', (tid, k, 1, v))
                _insert(db, tid, v, values, True)
            elif _revision(db, tid)['content_hash'] != digest(values):
                previous_version = v
                v += 1
                _insert(db, tid, v, values, True)
                db.execute('UPDATE document_templates SET latest_version=? WHERE id=?', (v, tid))
                db.execute('UPDATE document_bindings SET version=? WHERE kind=? AND template_id=? AND version=?', (v, k, tid, previous_version))
            db.execute('INSERT OR IGNORE INTO document_bindings VALUES(?,?,?)', (k, tid, v))


def catalog(store):
    ensure(store)
    with store.connect() as db:
        items = []
        for row in db.execute('SELECT id FROM document_templates WHERE deleted_at IS NULL ORDER BY builtin DESC,id').fetchall():
            item = _revision(db, row['id'])
            item['versions'] = [json.loads(v['payload']) for v in db.execute('SELECT payload FROM document_template_versions WHERE template_id=? ORDER BY version DESC', (row['id'],)).fetchall()]
            items.append(item)
        bindings = {row['kind']: _revision(db, row['template_id'], row['version']) for row in db.execute('SELECT * FROM document_bindings').fetchall()}
    return {'templates': items, 'bindings': bindings, 'kinds': KINDS}


def snapshot(store, kind, template_id=None, version=None):
    if kind not in IDS:
        raise DocumentError('未知文档类型。')
    ensure(store)
    with store.connect() as db:
        if template_id is None:
            row = db.execute('SELECT * FROM document_bindings WHERE kind=?', (kind,)).fetchone()
            template_id, version = row['template_id'], row['version']
        item = _revision(db, template_id, version)
        if item['kind'] != kind:
            raise DocumentError('模板与文档类型不匹配。')
        return item


def create(store, **payload):
    values = validate(**payload)
    ensure(store)
    tid = 'dtpl_' + uuid.uuid4().hex
    with store.connect(True) as db:
        db.execute('INSERT INTO document_templates VALUES(?,?,?,?,NULL)', (tid, values['kind'], 0, 1))
        return _insert(db, tid, 1, values, False)


def update(store, tid, *, expected_version, name, prompt, layout=None, description=None):
    ensure(store)
    with store.connect(True) as db:
        old = _revision(db, tid)
        if old['builtin']:
            raise DocumentError('内置模板只读，请复制后编辑。', 409)
        if old['version'] != expected_version:
            raise DocumentError('模板已更新，请重新打开。', 409)
        values = validate(name, old['kind'], prompt, old['layout'] if layout is None else layout, old['description'] if description is None else description)
        v = old['version'] + 1
        item = _insert(db, tid, v, values, False)
        db.execute('UPDATE document_templates SET latest_version=? WHERE id=?', (v, tid))
        return item


def bind(store, kind, *, template_id, version, confirmed):
    ensure(store)
    with store.connect(True) as db:
        if confirmed is not True:
            raise DocumentError('请确认接入此文档模板。')
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            raise DocumentError('有活动任务，请完成后再修改绑定。', 409)
        item = _revision(db, template_id, version)
        if item['kind'] != kind:
            raise DocumentError('模板与文档类型不匹配。')
        db.execute('UPDATE document_bindings SET template_id=?,version=? WHERE kind=?', (template_id, version, kind))
    return catalog(store)


def delete(store, tid):
    ensure(store)
    with store.connect(True) as db:
        item = _revision(db, tid)
        if item['builtin'] or db.execute('SELECT 1 FROM document_bindings WHERE template_id=?', (tid,)).fetchone():
            raise DocumentError('内置或已绑定模板不能删除。', 409)
        db.execute('UPDATE document_templates SET deleted_at=? WHERE id=?', (now(), tid))
    return {'deleted': True, 'id': tid}
