import copy
import json
import shutil
import pytest

from backend.app.documents import narrative, render, templates
from tests.test_documents import source, result
from tests.test_documents import documents, seed_reading
from backend.app import analysis, model_config
from backend.app.documents import service


def material():
    s = {**source(), 'text': 'The model achieves 72.3 percent accuracy under an identical compute budget. The memory stores event representations.'}
    output = {'source': s, 'result': {**result(s), 'citations': [{'source_id': s['id'], 'quote': s['text'][:76]}]}}
    catalog = narrative.evidence_catalog([output])
    plan = {'title': 'A mechanism and evidence report', 'gaps': [], 'sections': [
        {'role': role, 'title': role, 'claims': [{'text': 'A grounded claim.', 'type': 'fact', 'evidence_ids': ['ev-001']}]}
        for role in narrative.ROLES]}
    plan['sections'][2]['flow'] = [{'label': 'Input', 'detail': 'Event representation', 'evidence_ids': ['ev-001']}, {'label': 'Memory', 'detail': 'Store events', 'evidence_ids': ['ev-001']}, {'label': 'Output', 'detail': 'Return prediction', 'evidence_ids': ['ev-001']}]
    plan['sections'][3]['table'] = {'columns': ['Metric', 'Result'], 'rows': [{'cells': ['Accuracy', '72.3%'], 'evidence_ids': ['ev-001']}]}
    return s, output, catalog, plan


def test_whole_paper_plan_requires_logical_order_real_sources_and_values():
    s, _, catalog, plan = material()
    narrative.validate_plan(plan, catalog, {s['id']: s})
    for change in ('source', 'number', 'order'):
        bad = copy.deepcopy(plan)
        if change == 'source': bad['sections'][0]['claims'][0]['evidence_ids'] = ['invented']
        if change == 'number': bad['sections'][3]['table']['rows'][0]['cells'][1] = '99.9%'
        if change == 'order': bad['sections'].reverse()
        with pytest.raises(templates.DocumentError): narrative.validate_plan(bad, catalog, {s['id']: s})
    assert narrative.numbers('100.0 / 55.70 / 1,000') == narrative.numbers('100 / 55.7 / 1000.00')


def test_story_rendering_uses_real_diagrams_tables_and_notes_instead_of_chunk_pages():
    s, output, catalog, plan = material()
    plan['sections'][2]['speaker_notes'] = 'Explain why the memory is necessary before presenting the result.'
    for kind in ('explanation', 'slides'):
        template = {'kind': kind, 'layout': templates.DEFAULT_LAYOUT}
        tex = render.render_tex({'title': 'Fixture paper'}, template, [output], {'completed_chunks': 1, 'total_chunks': 1}, narrative=plan, catalog=catalog)
        assert r'\begin{tikzpicture}' in tex and r'\begin{tabularx}' in tex
        assert '正文部分' not in tex and '阅读范围与状态' not in tex
        assert 'source-001' not in tex
        if kind == 'slides': assert 'Explain why the memory' in tex


def test_slide_quality_rejects_long_report_shaped_output_and_missing_notes():
    s, _, catalog, plan = material()
    with pytest.raises(templates.DocumentError, match='12至16'):
        narrative.validate_plan(plan, catalog, {s['id']: s}, 'slides')
    plan['sections'][2:2] = [copy.deepcopy(plan['sections'][1]) for _ in range(5)]
    for section in plan['sections']: section['speaker_notes'] = 'A useful explanation of the evidence and a transition to the next slide.'
    narrative.validate_plan(plan, catalog, {s['id']: s}, 'slides')
    closing = copy.deepcopy(plan)
    closing['sections'].append(copy.deepcopy(plan['sections'][0]))
    narrative.validate_plan(closing, catalog, {s['id']: s}, 'slides')
    for mutation in ('notes', 'length', 'flow', 'table'):
        bad = copy.deepcopy(plan)
        if mutation == 'notes': bad['sections'][0]['speaker_notes'] = ''
        if mutation == 'length': bad['sections'][0]['claims'][0]['text'] = 'x' * 261
        if mutation == 'flow':
            for section in bad['sections']: section.pop('flow', None)
        if mutation == 'table':
            for section in bad['sections']: section.pop('table', None)
        with pytest.raises(templates.DocumentError): narrative.validate_plan(bad, catalog, {s['id']: s}, 'slides')


def test_translation_is_continuous_without_per_chunk_sections_or_quote_dump():
    s, output, _, _ = material()
    tex = render.render_tex({'title': 'Fixture translation'}, {'kind': 'translation', 'layout': templates.DEFAULT_LAYOUT}, [output, output], {'completed_chunks': 2, 'total_chunks': 2})
    assert tex.count(r'\section{') == 1
    assert '来源证据索引' not in tex and '补充说明' not in tex


def test_composition_cache_respects_zero_budget(tmp_path, monkeypatch):
    s, output, _, plan = material()
    monkeypatch.setattr(narrative.analysis, '_call_api', lambda *_: pytest.fail('No paid request allowed'))
    work = tmp_path / 'work'; work.mkdir()
    template = {'kind': 'explanation', 'prompt': 'Fixture prompt', 'content_hash': 'fixture'}
    with pytest.raises(templates.DocumentError):
        narrative.compose({'title': 'Fixture'}, template, [output], {}, tmp_path, work, 'openai_compatible', lambda: False, lambda *_: None, allow_request=False)


def test_complete_report_composes_once_and_retries_without_model_calls(documents, monkeypatch):
    from backend.app.documents.queue import dispatch
    store, client = documents; s, output, _, plan = material()
    paper, _ = store.upsert_paper({'title': 'Whole paper report', 'url': 'https://example.org/whole-paper'})
    seed_reading(store, paper)
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', model='fixture', base_url='https://fixture.invalid/v1', api_key='fixture-not-real'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [s], 'gaps': []})
    calls = []
    def model(prompt, *_, **_kw):
        calls.append(prompt)
        return (copy.deepcopy(plan) if '输入材料:\n' in prompt else copy.deepcopy(output['result'])), {}
    monkeypatch.setattr(analysis, '_call_api', model)
    def compile_fixture(work, *_args, **_kw):
        assert r'\begin{tikzpicture}' in (work/'document.tex').read_text(encoding='utf-8')
        (work/'document.pdf').write_bytes(b'%PDF-1.4\nSynthetic fixture')
    monkeypatch.setattr(service, 'compile_pdf', compile_fixture)
    assert client.post(f'/api/papers/{paper["id"]}/documents/queue', json={'kind': 'explanation', 'idempotency_key': 'whole-report-fixture'}).status_code == 202
    dispatch(store); job = store.claim('whole-report-test')
    service.run_document_job(store, job, 'whole-report-test')
    assert store.job(job['id'])['status'] == 'completed'
    assert len(calls) == 2
    client.post('/api/jobs/'+job['id']+'/retry'); resumed = store.claim('whole-report-test')
    service.run_document_job(store, resumed, 'whole-report-test')
    assert store.job(job['id'])['status'] == 'completed' and len(calls) == 2


def test_builtin_prompt_updates_follow_default_binding_but_preserve_custom(documents, tmp_path, monkeypatch):
    store, _ = documents
    folder = tmp_path/'assets'; (folder/'backend').mkdir(parents=True)
    shutil.copytree(templates.ROOT/'backend/latex', folder/'backend/latex')
    monkeypatch.setattr(templates, 'ROOT', folder)
    original = templates.catalog(store)['bindings']['explanation']
    prompt = folder/'backend/latex/prompts/explanation.md'
    prompt.write_text(prompt.read_text(encoding='utf-8')+'\nUpdated default.', encoding='utf-8')
    revised = templates.catalog(store)['bindings']['explanation']
    assert revised['version'] == original['version']+1
    custom = templates.create(store, name='Custom report', kind='explanation', prompt='Keep this custom prompt', layout={})
    templates.bind(store, 'explanation', template_id=custom['id'], version=1, confirmed=True)
    prompt.write_text(prompt.read_text(encoding='utf-8')+'\nAnother update.', encoding='utf-8')
    bound = templates.catalog(store)['bindings']['explanation']
    assert bound['id'] == custom['id'] and bound['prompt'] == 'Keep this custom prompt'
