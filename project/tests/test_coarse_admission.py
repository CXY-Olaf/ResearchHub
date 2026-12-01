"""Collection and zero priority recommendations must not masquerade as AI reading."""
from backend.app import pipeline
from .test_archive_retention import archive_app, candidate


def enable(h):
    with h.store.connect(True) as db:
        db.execute("UPDATE prompt_bindings SET enabled=1 WHERE feature IN ('screen','classify')")


def result(feature, papers, valid=True):
    items=[]
    if valid:
        for p in papers:
            item={'paper_id':p['id'],'quote':p['abstract'][:40],'reason':'合成摘要依据'}
            item.update({'score':80,'overview':'合成中文粗读介绍，用于验证完整入库流程。'} if feature=='screen'
                        else {'tags':{'domain':['video_streaming'],'task':[],'method':[]}} if feature=='classify'
                        else {'text':'合成摘要证据说明，仅用于离线流程验证。'})
            items.append(item)
    return {'feature':feature,'status':'completed' if valid else 'failed','items':items,
            'model_calls_actual':0,'template':{},'reason':'Synthetic local fixture'}


def test_failed_ai_keeps_search_candidates_out_of_library(archive_app, monkeypatch):
    h=archive_app;enable(h)
    monkeypatch.setattr(pipeline.prompt_analysis,'run_stage',lambda feature,template,papers,*a:result(feature,papers,False))
    h.run('2026-11-25',[candidate(1)])
    report=h.store.report('2026-11-25')
    assert report['reviewed_items']==[] and report['items']==[]
    assert report['selection']['pending_review_count']==1
    assert h.client.get('/api/papers').json()['total']==0


def test_batches_review_all_selected_papers_even_with_zero_priority(archive_app, monkeypatch):
    h=archive_app;enable(h);h.preferences['report_limit']=12
    calls=[]
    def stage(feature,template,papers,*args):
        calls.append((feature,len(papers)))
        return result(feature,papers)
    monkeypatch.setattr(pipeline.prompt_analysis,'run_stage',stage)
    finished=h.run('2026-11-25',[{**candidate(i), 'source':'arxiv'} for i in range(1,14)])
    assert finished['status'] in ('completed','partial'), finished.get('error')
    report=h.store.report('2026-11-25')
    assert report['items']==[]  # Existing 50% priority recommendation rule still applies.
    assert len(report['reviewed_items'])==12
    assert h.client.get('/api/papers').json()['total']==12
    assert [size for feature,size in calls if feature=='screen']==[8,4]
    assert [size for feature,size in calls if feature=='classify']==[8,4]
    assert all(p['ai_suggestions']['screen']['overview'] for p in report['reviewed_items'])


def test_unchanged_candidate_gets_another_chance_after_analysis_failure(archive_app, monkeypatch):
    h=archive_app;enable(h)
    monkeypatch.setattr(pipeline.prompt_analysis,'run_stage',lambda feature,template,papers,*a:result(feature,papers,False))
    h.run('2026-11-25',[candidate(1)])
    monkeypatch.setattr(pipeline.prompt_analysis,'run_stage',lambda feature,template,papers,*a:result(feature,papers))
    finished=h.run('2026-11-25',[candidate(1)],refresh=True)
    assert finished['status'] in ('completed','partial'), finished.get('error')
    assert h.client.get('/api/papers').json()['total']==1
    assert len(h.store.report('2026-11-25')['reviewed_items'])==1


def test_historical_admission_also_has_a_saved_coarse_report(archive_app, monkeypatch):
    h=archive_app;enable(h)
    monkeypatch.setattr(pipeline.prompt_analysis,'run_stage',lambda feature,template,papers,*a:result(feature,papers))
    h.next_collection={'papers':[candidate(1)],'coverage':[]}
    task=h.store.create_job({'report_date':'2026-11-25','kind':'historical','paper_id':None,
                            'refresh':True,'idempotency_key':'historical-review-proof'})[0]
    claimed=h.store.claim('archive-fixture-worker')
    pipeline.run(h.store,claimed,'archive-fixture-worker')
    library=h.client.get('/api/papers').json()['items']
    assert len(library)==1
    assert h.store.report('2026-11-25') is None
    report=h.client.get('/api/history-reports/'+task['id']).json()
    assert report['job_id']==task['id']
    assert library[0]['id'] in {p['id'] for p in report['reviewed_items']}
    assert library[0]['coarse_review']['job_id']==report['job_id']
