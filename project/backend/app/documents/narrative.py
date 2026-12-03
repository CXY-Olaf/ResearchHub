"""Build a paper-level argument from verified source readings, not page concatenation."""
import json
import re
import copy
from decimal import Decimal

import jsonschema

from .. import analysis
from ..settings import atomic_json, dumps
from . import templates

VERSION = 'paper-narrative-v1'
ROLES = ['summary', 'problem', 'method', 'experiments', 'limits', 'reproduction', 'outlook']
REFS = {'type': 'array', 'maxItems': 8, 'items': {'type': 'string'}}
CLAIM = {'type': 'object', 'required': ['text', 'type', 'evidence_ids'], 'properties': {
    'text': {'type': 'string', 'minLength': 1, 'maxLength': 1200},
    'type': {'enum': ['fact', 'interpretation', 'proposal']}, 'evidence_ids': REFS}}
SCHEMA = {'type': 'object', 'required': ['title', 'sections', 'gaps'], 'properties': {
    'title': {'type': 'string', 'maxLength': 160},
    'sections': {'type': 'array', 'minItems': 7, 'maxItems': 64, 'items': {'type': 'object',
        'required': ['role', 'title', 'claims'], 'properties': {
            'role': {'enum': ROLES}, 'title': {'type': 'string', 'minLength': 1, 'maxLength': 100},
            'claims': {'type': 'array', 'minItems': 1, 'maxItems': 32, 'items': CLAIM},
            'flow': {'type': 'array', 'maxItems': 5, 'items': {'type': 'object', 'required': ['label', 'detail', 'evidence_ids'], 'properties': {
                'label': {'type': 'string', 'maxLength': 24}, 'detail': {'type': 'string', 'maxLength': 100}, 'evidence_ids': REFS}}},
            'table': {'anyOf': [{'type': 'null'}, {'type': 'object', 'required': ['columns', 'rows'], 'properties': {
                'columns': {'type': 'array', 'minItems': 2, 'maxItems': 4, 'items': {'type': 'string', 'maxLength': 50}},
                'rows': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {'type': 'object', 'required': ['cells', 'evidence_ids'], 'properties': {
                    'cells': {'type': 'array', 'minItems': 2, 'maxItems': 4, 'items': {'type': 'string', 'maxLength': 140}}, 'evidence_ids': REFS}}}}}]},
            'speaker_notes': {'type': 'string', 'maxLength': 1800}}}},
    'gaps': {'type': 'array', 'maxItems': 64, 'items': {'type': 'string', 'maxLength': 4000}}}}

EVIDENCE_PROMPT = '''你是论文正文证据整理员。本轮不是成稿，也不是演示稿。按正文顺序整理：问题与假设；方法的数据流、模块职责、关键变量与公式；实验设置、对照、指标、成本和消融；作者承认的限制。
每块最多5个说明段落，每段最多500字；最多8条原文摘录，优先保留方法机制、可对齐的实验数字和局限，不要只摘引言。数字必须连同数据集、指标、条件记录。原文提取不可靠时明确未知，不猜公式或图中内容。不重复封面、摘要或通用研究背景。'''

COMPOSE_PROMPT = '''你正在为研究者撰写整篇论文的精读成稿。输入是覆盖全文的逐块阅读材料和经过原文匹配的证据目录。必须跨块整合、去重，重建作者的论证链，不能按source编号或PDF物理页拼接。
逻辑顺序固定为：summary核心判断→problem问题与缺口→method机制与数据流→experiments实验和证据→limits适用边界与批评→reproduction复现路径→outlook迁移思路与下一步实验。允许同一角色连续出现，但不能倒序或遗漏任一角色。
每个claim须明确type：fact是论文事实；interpretation是读者解读；proposal是建议。事实和解读必须给出evidence_ids；只能引用输入目录已有ID。建议可以无引用，但必须可验证、具体且不冒充作者已经做过的实验。不得宣称实际运行过代码或核验过未提供的图。不能以套话代替批评：交代什么证据支持何种范围的结论，还缺什么对照，何种结果会推翻判断。
方法至少给出一条有依据的flow：2至5个步骤，label是模块名，detail说明输入/变换/输出。公式只讲已可靠提取的关系与符号，不编造维度。可比较的定量结果至少整理一张table，列明数据集/设置、指标、方法或对照和数值；条件不同不能混排成排名。每行必须引用原文证据，不得补造数值；缺数据就说明缺口。
解读PDF：7至10节，正文约2500至4000汉字，先结论再解释，重点篇幅给方法、实验、局限。每节1至3个claims，不要把整个摘要重复一遍，不要把每条证据全文重复到正文。
演示稿：12至16页，适合15至20分钟讲述；每个section就是一页，一页一个结论，标题最多24个汉字，不要反复用论文全名。每页2至3条短claims，总计不超过120个汉字，避免长段落。流程图页或表格页最多再放1条短claim。speaker_notes写60至100字自然口语讲稿，解释因果、衔接上一页并引出下一页，不照读要点。必须有核心判断、方法图、实验结果表、消融或边界分析、复现入口和收尾结论。不要添加按块/按页的阅读范围页和逐条原文摘录页。
仅输出符合给定JSON Schema的对象；flow、table、speaker_notes仅在需要时提供，避免无用字段。总输出保持紧凑，保证JSON完整。用户模板约束表达风格和关注点，但最终必须是整篇逻辑成稿。'''


def evidence_catalog(outputs):
    catalog, seen = [], set()
    for item in outputs:
        source = item['source']
        for citation in item['result']['citations']:
            key = (source['id'], citation['quote'])
            if key in seen: continue
            seen.add(key)
            catalog.append({'id': f'ev-{len(catalog) + 1:03d}', 'source_id': source['id'],
                            'quote': citation['quote'], 'locator': source['locator']})
    return catalog


def numbers(text):
    text = re.sub(r'(\d)\s*([.,])\s*(?=\d)', r'\1\2', text)
    return {str(Decimal(match.replace(',', '')).normalize()) for match in re.findall(r'\d+(?:,\d{3})*(?:\.\d+)?', text)}


def validate_plan(value, catalog, sources, kind=None):
    jsonschema.validate(value, SCHEMA)
    refs = {item['id']: item for item in catalog}
    seen_roles = [section['role'] for section in value['sections']]
    ordered_roles = seen_roles[:-1] if kind == 'slides' and seen_roles[-1] == 'summary' else seen_roles
    if set(ordered_roles) != set(ROLES) or [ROLES.index(role) for role in ordered_roles] != sorted(ROLES.index(role) for role in ordered_roles):
        raise templates.DocumentError('整篇结构缺少必要章节或论证顺序错误，已保留全文阅读结果。')
    def verify(ids, text='', required=True, numeric=False):
        if (required and not ids) or any(eid not in refs for eid in ids):
            raise templates.DocumentError('成稿引用了未知证据或缺少事实依据。')
        if numeric and ids:
            raw = '\n'.join(sources[refs[eid]['source_id']]['text'] for eid in ids)
            missing = numbers(text) - numbers(raw)
            if missing:
                raise templates.DocumentError('成稿表格中的数值无法在对应正文找到：' + ', '.join(sorted(missing)) + '。请修正引用或删除无依据数值。')
    for section in value['sections']:
        for claim in section['claims']:
            verify(claim['evidence_ids'], claim['text'], claim['type'] != 'proposal')
        for step in section.get('flow', []): verify(step['evidence_ids'])
        table = section.get('table')
        if table:
            for row in table['rows']:
                if len(row['cells']) != len(table['columns']):
                    raise templates.DocumentError('实验表格的列数不一致。')
                verify(row['evidence_ids'], ' '.join(row['cells']), numeric=True)
    return value


def prepare_plan(value, catalog, sources, kind):
    """Recover harmless nesting and isolate unverifiable comparison rows.

    Never adjust a reported number, invent a reference, or discard prose to fit
    the requested slide count. Rejected rows remain in the immutable manifest.
    """
    plan = copy.deepcopy(value)
    if not isinstance(plan, dict) or not isinstance(plan.get('sections'), list):
        return validate_plan(plan, catalog, sources, kind)
    refs = {item['id']: item for item in catalog}
    issues = plan.setdefault('verification_issues', [])
    for section in plan['sections']:
        table = section.get('table')
        if not isinstance(table, dict): continue
        if 'speaker_notes' in table and 'speaker_notes' not in section:
            section['speaker_notes'] = table.pop('speaker_notes')
        rows = table.get('rows')
        columns = table.get('columns')
        if not isinstance(rows, list) or not isinstance(columns, list): continue
        retained = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('cells'), list) or not isinstance(row.get('evidence_ids'), list):
                retained.append(row); continue
            ids = row['evidence_ids']
            reason = ''
            if len(row['cells']) != len(columns): reason = '表格列不完整'
            elif not ids or any(eid not in refs for eid in ids): reason = '缺少可定位的原文引用'
            elif all(isinstance(cell, str) for cell in row['cells']):
                raw = '\n'.join(sources[refs[eid]['source_id']]['text'] for eid in ids)
                if numbers(' '.join(row['cells'])) - numbers(raw): reason = '引用正文中未找到完整的比较数值'
            if reason:
                issues.append({'section': section.get('title', ''), 'reason': reason, 'row': copy.deepcopy(row)})
            else: retained.append(row)
        table['rows'] = retained
        if not retained: section['table'] = None
    if issues:
        notice = f'{len(issues)} 项量化比较的原文证据不完整，未纳入结果表；相关生成内容保存在来源记录中，不能作为已核实结果。'
        gaps = plan.setdefault('gaps', [])
        if notice not in gaps: gaps.append(notice)
    return validate_plan(plan, catalog, sources, kind)


def compose(paper, template, outputs, model, root, work, mode, cancelled, emit, allow_request=True, reserved_calls=()):
    catalog = evidence_catalog(outputs); sources = {item['source']['id']: item['source'] for item in outputs}
    key = templates.digest({'version': VERSION, 'kind': template['kind'], 'template': template['content_hash'], 'outputs': outputs, 'model': model})
    cached = root / 'cache' / 'document-narratives' / (key + '.json')
    feedback = ''
    if cached.exists():
        try:
            plan = prepare_plan(json.loads(cached.read_text(encoding='utf-8')), catalog, sources, template['kind'])
            return plan, catalog
        except (ValueError, KeyError, jsonschema.ValidationError) as exc: feedback = str(exc)[:500]
    response_path = work / 'narrative.response.json'
    if response_path.exists():
        previous = json.loads(response_path.read_text(encoding='utf-8'))
        if previous.get('key') == key:
            try:
                plan = prepare_plan(previous['result'], catalog, sources, template['kind'])
                atomic_json(cached, plan); return plan, catalog
            except (ValueError, KeyError, jsonschema.ValidationError) as exc: feedback = str(exc)[:500]
    transport_path = work / 'narrative.transport.json'
    if transport_path.exists():
        try:
            saved = json.loads(transport_path.read_text(encoding='utf-8'))
            if saved.get('context') == key:
                plan = prepare_plan(analysis._compatible_json(saved['response']), catalog, sources, template['kind'])
                atomic_json(response_path, {'key': key, 'result': plan, 'usage': saved['response'].get('usage')})
                atomic_json(cached, plan)
                return plan, catalog
        except (ValueError, KeyError, TypeError, jsonschema.ValidationError) as exc: feedback = str(exc)[:500]
    readings = [{'source_id': item['source']['id'], 'locator': item['source']['locator'],
                 'analysis': item['result']['paragraphs'], 'notes': item['result']['notes']} for item in outputs]
    prompt = template['prompt'] + '\n\n' + COMPOSE_PROMPT + '\nJSON Schema:\n' + dumps(SCHEMA)
    if template['kind'] == 'slides':
        prompt += '\n本次唯一交付是演示稿，不能套用解读报告的长段落规则。内容目标：12至16个sections，每页2至3条短claims，图表页优先仅1条；speaker_notes提供解释与衔接。程序负责实际分页，不要为了凑页数遗漏内容。提供有依据的方法图和实验/证据表，无依据则说明未知。表格每行cells数必须与columns完全一致。最后可用summary角色重复一次核心结论收束。'
    else:
        prompt += '\n本次唯一交付是解读报告，不使用演示稿页数和短句限制。必须提供至少一张3至5步方法图及一张2至4列实验/证据对照表。无可靠定量结果时使用定性证据，不补造数字。'
    prompt += '\n输入材料:\n' + dumps({'paper': {k: paper.get(k) for k in ('title','authors','published','venue','url','code_url')},
                                      'document_kind': template['kind'], 'readings': readings, 'evidence_catalog': catalog})
    if feedback: prompt += '\n上次校验未通过，请修正该问题：' + feedback
    schema_path = work / 'narrative.schema.json'; atomic_json(schema_path, SCHEMA)
    if key[:32] in reserved_calls:
        raise templates.DocumentError('上次整篇成稿请求已发出，但未确认结果；为避免自动重复消费，已暂停。全文阅读缓存保留，请明确重试。', 503)
    if not allow_request:
        raise templates.DocumentError('模型调用预算已用完；全文阅读资料已保留，尚未生成整篇成稿。', 503)
    emit('模型调用开始', {'stage': 'paper_composition', 'document_kind': template['kind'], 'call_id': key[:32]})
    try:
        result, usage = analysis._call_cli(prompt, work, cancelled, schema=schema_path) if mode == 'codex_cli' else analysis._call_api(prompt, cancelled, max_output_tokens=16000, response_path=transport_path, response_context=key)
    except ValueError as exc:
        # Transport parsing reports safe, actionable errors without API secrets.
        raise templates.DocumentError(str(exc), 503) from None
    atomic_json(response_path, {'key': key, 'result': result, 'usage': usage})
    plan = prepare_plan(result, catalog, sources, template['kind'])
    atomic_json(cached, plan); atomic_json(work / 'narrative.json', {'plan': plan, 'evidence_catalog': catalog})
    return plan, catalog
