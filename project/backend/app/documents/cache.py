"""Reuse validated source work across explicit retries, including new task IDs."""
import json
import re
import jsonschema
from .. import analysis

from ..settings import atomic_json, dumps
from . import templates
from .content import SCHEMA, validate_result


def content_key(template, source, model, schema=SCHEMA):
    return templates.digest({'schema': schema, 'template': template['content_hash'], 'source': source, 'model': model})[:32]


def load_content(root, work, previous_job, template, source, model, kind):
    keys = []
    for paragraph_min, quote_min in ((1, 1), (1, 20), (20, 20)):
        schema = json.loads(dumps(SCHEMA))
        schema['properties']['paragraphs']['items']['properties']['text']['minLength'] = paragraph_min
        schema['properties']['citations']['items']['properties']['quote']['minLength'] = quote_min
        keys.append(content_key(template, source, model, schema))
    folders = [work / 'chunks', root / 'cache' / 'document-content']
    if re.fullmatch(r'job_[a-f0-9]{32}', str(previous_job or '')):
        folders.insert(1, root / 'documents' / previous_job / 'work' / 'chunks')
    for folder in folders:
        for key in keys:
            for suffix in ('.json', '.response.json', '.transport.json'):
                path = folder / (key + suffix)
                if not path.is_file(): continue
                try:
                    value = json.loads(path.read_text(encoding='utf-8'))
                    if suffix == '.transport.json':
                        if value.get('context') != key: continue
                        value = analysis._compatible_json(value['response'])
                    if isinstance(value, dict) and 'result' in value and 'paragraphs' not in value:
                        value = value['result']
                    return validate_result(value, source, kind)
                except (ValueError, KeyError, TypeError, templates.DocumentError):
                    continue
                except jsonschema.ValidationError:
                    continue
    return None


def save_content(root, work, key, value):
    atomic_json(work / 'chunks' / (key + '.json'), value)
    atomic_json(root / 'cache' / 'document-content' / (key + '.json'), value)
