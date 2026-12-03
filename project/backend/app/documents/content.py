"""Normalize model content and verify every retained quote against its source."""
import jsonschema
import copy

from .. import analysis
from . import templates

SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['title', 'paragraphs', 'citations', 'notes'], 'properties': {
    'title': {'type': 'string', 'maxLength': 160},
    'paragraphs': {'type': 'array', 'minItems': 1, 'maxItems': 20, 'items': {'type': 'object', 'additionalProperties': False,
        'required': ['source_id', 'text'], 'properties': {'source_id': {'type': 'string'}, 'text': {'type': 'string', 'minLength': 1, 'maxLength': 18000}}}},
    'citations': {'type': 'array', 'minItems': 1, 'maxItems': 20, 'items': {'type': 'object', 'additionalProperties': False,
        'required': ['source_id', 'quote'], 'properties': {'source_id': {'type': 'string'}, 'quote': {'type': 'string', 'minLength': 1, 'maxLength': 240}}}},
    'notes': {'type': 'array', 'maxItems': 12, 'items': {'type': 'string', 'maxLength': 1000}},
}}


def request_schema(kind):
    schema = copy.deepcopy(SCHEMA)
    if kind == 'translation':
        # Translation is attributed to the input chunk by the application; the
        # model need not reproduce a separate quotation just to translate it.
        schema['properties']['citations']['minItems'] = 0
        schema['properties']['paragraphs']['maxItems'] = 128
    return schema


def document_chunks(units, kind):
    """Keep translation granular; group adjacent pages for coherent summaries."""
    limit = {'translation': 6000, 'explanation': 12000, 'slides': 12000}[kind]
    parts = analysis._chunks(units, limit=limit)
    if kind == 'translation': return parts
    groups, current = [], []
    length = 0
    for part in parts:
        if current and length + len(part['text']) + 2 > limit:
            groups.append(current); current = []; length = 0
        current.append(part); length += len(part['text']) + 2
    if current: groups.append(current)
    return [{'id': f'source-{i:03d}', 'heading': f'正文部分 {i}',
             'locator': '；'.join(p['locator'] for p in group),
             'source_url': group[0].get('source_url'), 'text': '\n\n'.join(p['text'] for p in group)}
            for i, group in enumerate(groups, 1)]


def validate_result(value, source, kind):
    # Treat transport metadata as extensible, then enforce the strict canonical
    # contract. Never infer missing paragraph source IDs or invent quotations.
    if isinstance(value, dict) and isinstance(value.get('paragraphs'), list):
        paragraphs = value['paragraphs']
        for paragraph in paragraphs:
            if isinstance(paragraph, dict) and paragraph.get('citations') == []:
                paragraph.pop('citations')
            if isinstance(paragraph, dict):
                for field in ('notes', 'citations'):
                    nested = paragraph.get(field)
                    if isinstance(nested, list) and isinstance(value.get(field), list):
                        if field == 'notes' and all(isinstance(n, str) for n in nested):
                            if nested: value[field].append('\n'.join(nested))
                        else: value[field].extend(nested)
                        paragraph.pop(field)
                for key in set(paragraph) - {'source_id', 'text'}:
                    if key not in ('notes', 'citations'): paragraph.pop(key)
        i = 0
        while i < len(paragraphs):
            paragraph = paragraphs[i]
            if isinstance(paragraph, dict) and isinstance(paragraph.get('text'), str) and 0 < len(paragraph['text']) < 20:
                neighbor = i + 1 if i + 1 < len(paragraphs) else i - 1
                other = paragraphs[neighbor] if neighbor >= 0 else None
                if (isinstance(other, dict) and set(paragraph) == set(other) == {'source_id', 'text'}
                        and paragraph['source_id'] == other['source_id'] == source['id']
                        and isinstance(other['text'], str) and len(other['text']) + len(paragraph['text']) + 2 <= 18000):
                    if neighbor > i: other['text'] = paragraph['text'] + '\n\n' + other['text']
                    else: other['text'] += '\n\n' + paragraph['text']
                    paragraphs.pop(i)
                    i = max(0, i - 1)
                    continue
            i += 1
        if len(paragraphs) > 20 and all(isinstance(p, dict) and set(p) == {'source_id', 'text'} and p['source_id'] == source['id'] and isinstance(p['text'], str) for p in paragraphs):
            packed = []
            for paragraph in paragraphs:
                if packed and len(packed[-1]['text']) + len(paragraph['text']) + 2 <= 18000:
                    packed[-1]['text'] += '\n\n' + paragraph['text']
                else: packed.append(dict(paragraph))
            value['paragraphs'] = packed
    if kind == 'translation' and isinstance(value, dict):
        excerpt = source['text'].strip()[:240]
        if not excerpt: raise templates.DocumentError('没有可供翻译的正文。')
        value['citations'] = [{'source_id': source['id'], 'quote': excerpt}]
        value.setdefault('notes', [])
    if isinstance(value, dict) and isinstance(value.get('citations'), list):
        verified, unmatched = [], []
        for citation in value['citations']:
            if isinstance(citation, dict) and citation.get('source_id') in (None, source['id']) and not citation.get('quote') and not citation.get('text'):
                # An empty optional model citation is not translated content.
                # The canonical contract still requires a real verified quote.
                continue
            if isinstance(citation, dict):
                for key in set(citation) - {'source_id', 'quote'}: citation.pop(key)
            if (isinstance(citation, dict) and set(citation) == {'quote', 'source_id'}
                    and isinstance(citation.get('quote'), str) and 1 <= len(citation['quote']) <= 2000
                    and citation.get('source_id') == source['id']):
                matched = analysis.source_quote(citation['quote'], source['text'])
                if matched is not None:
                    verified.append({**citation, 'quote': matched[:240]})
                else: unmatched.append(citation)
            else: verified.append(citation)  # Invalid shape/source still fails below.
        if unmatched:
            if not verified:
                raise templates.DocumentError('模型证据摘录与原文不匹配。')
            value['citations'] = verified
            if isinstance(value.get('notes'), list) and len(value['notes']) < 12:
                value['notes'].append('无法与原文对应的模型引用已排除，仅保留经正文校验的摘录；解读观点未经独立学术审核。')
        elif verified: value['citations'] = verified
    if isinstance(value, dict) and isinstance(value.get('notes'), list) and all(isinstance(n, str) for n in value['notes']):
        packed = []
        for note in dict.fromkeys(value['notes']):
            if packed and len(packed[-1]) + len(note) + 1 <= 1000:
                packed[-1] += '\n' + note
            else: packed.append(note)
        value['notes'] = packed
    if isinstance(value, dict):
        for key in set(value) - set(SCHEMA['properties']): value.pop(key)
    jsonschema.validate(value, SCHEMA)
    if {p['source_id'] for p in value['paragraphs']} != {source['id']} or {p['source_id'] for p in value['citations']} != {source['id']}:
        raise templates.DocumentError('模型返回未知来源或遗漏已请求的段落。')
    for citation in value['citations']:
        matched = analysis.source_quote(citation['quote'], source['text'])
        if matched is None:
            raise templates.DocumentError('模型证据摘录与原文不匹配。')
        citation['quote'] = matched[:240]
    jsonschema.validate(value, SCHEMA)
    if kind == 'translation' and sum(len(p['text']) for p in value['paragraphs']) < max(1, len(source['text'].strip()) * .22):
        raise templates.DocumentError('译文过短，不能用摘要替代已请求段落。')
    return value
