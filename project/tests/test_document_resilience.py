"""Fresh provider-output variations must not destroy a complete document."""
import copy
import json

import pytest

from backend.app import analysis
from backend.app.documents import narrative, service, templates
from tests.test_documents import source, result
from tests.test_document_narrative import material


def envelope(content, finish='stop'):
    return {'choices': [{'finish_reason': finish, 'message': {'content': content}}]}


def test_missing_table_brace_is_repaired_without_changing_any_text_or_numbers():
    content='{"sections":[{"table":{"rows":[{"cells":["A","72.3"]}],"speaker_notes":"Keep these notes"},{"title":"Next"}]}'
    value=analysis._compatible_json(envelope(content))
    assert value['sections'][0]['table']['rows'][0]['cells']==['A','72.3']
    assert '"Next"' in json.dumps(value)
    assert analysis._compatible_json(envelope('{"text":"first\nsecond"}'))['text']=='first\nsecond'


def test_repair_rejects_invented_leaf_values_and_truncated_output(monkeypatch):
    from backend.app import structured_output
    monkeypatch.setattr(structured_output,'repair_json',lambda *_a,**_kw:'{"score":72.4}')
    with pytest.raises(ValueError):analysis._compatible_json(envelope('{"score":72.3,}'))
    with pytest.raises(ValueError):analysis._compatible_json(envelope('{"score":72.3}', 'length'))


def test_translation_keeps_28_paragraphs_and_ignores_one_empty_extra_citation():
    s=source();value=result(s)
    value['paragraphs']=[{'source_id':s['id'],'text':f'Translated paragraph {i} with its complete content.'} for i in range(28)]
    original=[p['text'] for p in value['paragraphs']]
    value['citations'].append({'source_id':s['id'],'text':''})
    normalized=service.validate_result(value,s,'translation')
    combined='\n\n'.join(p['text'] for p in normalized['paragraphs'])
    assert all(text in combined for text in original)
    assert [combined.index(text) for text in original]==sorted(combined.index(text) for text in original)
    assert normalized['citations']==[{'source_id':s['id'],'quote':s['text'].strip()[:240]}]


def test_translation_source_attribution_does_not_depend_on_model_quotations():
    s=source();value=result(s)
    value['citations']=[{'source_id':s['id'],'quote':'An invented paraphrase which is not an original quotation.'}]
    with pytest.raises(templates.DocumentError):service.validate_result(copy.deepcopy(value),s,'explanation')
    translated=service.validate_result(copy.deepcopy(value),s,'translation')
    assert translated['paragraphs']==value['paragraphs']
    assert translated['citations'][0]['quote']==s['text'].strip()[:240]
    value['paragraphs'][0]['source_id']='another-paper'
    with pytest.raises(templates.DocumentError):service.validate_result(value,s,'translation')


def test_seventeen_slide_plan_is_paginated_instead_of_rejected():
    s,_,catalog,plan=material()
    plan['sections'][2:2]=[copy.deepcopy(plan['sections'][1]) for _ in range(10)]
    for section in plan['sections']:
        section['claims'][0]['text']='A longer but fully retained explanation. '*12
    narrative.validate_plan(plan,catalog,{s['id']:s},'slides')
    from backend.app.documents.narrative_render import paginate_sections
    pages=paginate_sections(plan['sections'],True)
    assert len(pages)>17
    assert ''.join(c['text'] for page in pages for c in page['claims'])==''.join(c['text'] for section in plan['sections'] for c in section['claims'])
    assert all(len(page['claims'])<=3 and sum(len(c['text']) for c in page['claims'])<=260 for page in pages)


def test_bad_table_row_is_quarantined_and_cached_without_fabricating_numbers(tmp_path,monkeypatch):
    s,output,catalog,plan=material()
    plan['sections'][3]['table']['rows'].append({'cells':['Unsupported score','99.9%'],'evidence_ids':['ev-001']})
    calls=[]
    def provider(*_a,**_kw):calls.append(1);return copy.deepcopy(plan),{}
    monkeypatch.setattr(analysis,'_call_api',provider)
    work=tmp_path/'work';work.mkdir()
    template={'kind':'explanation','prompt':'Fixture','content_hash':'fixture'}
    actual,_=narrative.compose({'title':'Fixture'},template,[output],{},tmp_path,work,'openai_compatible',lambda:False,lambda *_:None)
    rows=actual['sections'][3]['table']['rows']
    assert len(rows)==1 and rows[0]['cells']==['Accuracy','72.3%']
    assert actual['verification_issues'][0]['row']['cells'][-1]=='99.9%'
    assert actual['gaps']
    narrative.compose({'title':'Fixture'},template,[output],{},tmp_path,work,'openai_compatible',lambda:False,lambda *_:None)
    assert calls==[1]


def test_source_transport_cache_is_reused_only_for_matching_context(tmp_path):
    from backend.app.documents.cache import content_key,load_content
    s=source();template={'content_hash':'fixture'};model={'mode':'fixture'}
    key=content_key(template,s,model);work=tmp_path/'work';(work/'chunks').mkdir(parents=True)
    path=work/'chunks'/(key+'.transport.json')
    payload={'context':key,'response':envelope(json.dumps(result(s)))}
    path.write_text(json.dumps(payload),encoding='utf-8')
    assert load_content(tmp_path,work,None,template,s,model,'translation')['paragraphs']
    payload['context']='different-source';path.write_text(json.dumps(payload),encoding='utf-8')
    assert load_content(tmp_path,work,None,template,s,model,'translation') is None
