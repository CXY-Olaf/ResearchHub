from copy import deepcopy

from backend.app.report_selection import limited_source, select_items
from backend.app.settings import dumps
from .test_archive_retention import archive_app, candidate


def paper(index, source='arxiv', score=90, **extra):
    return {'id':f'p{index}','source':source,'relevance':{'score':score},'event_type':'new_paper',**extra}


def test_combined_arxiv_github_share_is_at_most_half_of_actual_list():
    inputs=[paper(i, 'arxiv' if i%2 else 'github') for i in range(20)]
    selected, diagnostic=select_items(inputs,{'report_limit':25})
    assert selected==[] and diagnostic['source_quota_shortfall']==20
    inputs += [paper(20+i,'CVPR',score=70) for i in range(13)]
    selected, diagnostic=select_items(inputs,{'report_limit':25})
    assert len(selected)==25
    assert sum(limited_source(p) for p in selected)==12
    assert diagnostic['limited_source_percent']==48
    selected, diagnostic=select_items(inputs[:20]+inputs[20:25],{'report_limit':25})
    assert len(selected)==10 and diagnostic['limited_source_percent']==50
    assert diagnostic['shortfall']==15


def test_balance_prefers_high_scores_and_does_not_reward_unverified_venue_claims():
    confirmed=paper(1, 'arxiv',evidence=[{'source_type':'official_proceedings','verified':True}])
    asserted=paper(2,'arxiv',venue='CVPR',venue_status='author_claimed_accepted')
    assert not limited_source(confirmed) and limited_source(asserted)
    inputs=[paper(i,'CVPR',score=100-i) for i in range(10)] + [paper(100,'github',score=30)]
    selected,_=select_items(inputs,{'report_limit':5})
    assert len(selected)==5 and all(p['source']=='CVPR' for p in selected)
    assert len(select_items([confirmed,asserted],{'report_limit':1})[0])==1


def test_shortfall_reasons_distinguish_screening_background_and_unfinished_sources():
    inputs=[paper(i,score=10) for i in range(52)] + [paper(60+i,event_type='old_discovered') for i in range(4)] + [paper(70+i) for i in range(18)]
    selected,diagnostic=select_items(inputs,{'report_limit':25},[{'source':'ICLR','status':'blocked'}],enforce=False)
    assert len(selected)==18 and diagnostic['deduplicated']==74
    assert diagnostic['excluded']=={'below_relevance':52,'background':4}
    assert diagnostic['incomplete_queries']==1
    assert any('不能据此判断' in r for r in diagnostic['reasons'])
    assert any('未应用来源比例规则' in r for r in diagnostic['reasons'])


def test_new_archive_enforces_quota_and_legacy_diagnostics_never_rewrite_saved_report(archive_app):
    h=archive_app
    values=[{**candidate(i),'source':'arxiv'} for i in range(1,5)]
    values += [{**candidate(i),'source':'CVPR'} for i in range(5,7)]
    h.run('2026-11-25',values)
    report=h.store.report('2026-11-25')
    assert len(report['items'])==4
    assert report['selection']['limited_source_selected']==2
    # Simulate a pre-upgrade immutable archive without stored diagnostics.
    old=deepcopy(report);old.pop('selection')
    with h.store.connect(True) as db:
        db.execute('UPDATE reports SET payload=? WHERE revision_id=?',(dumps(old),old['revision_id']))
    response=h.client.get('/api/reports/2026-11-25/selection')
    assert response.status_code==200
    assert response.json()['selected']==4
    assert h.store.report('2026-11-25')==old
    assert h.client.get('/api/reports/2026-11-25').json()==old
