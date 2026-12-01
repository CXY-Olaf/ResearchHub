from concurrent.futures import ThreadPoolExecutor
import threading

import pytest
from backend.app import report_pdf
from backend.app.documents.templates import DocumentError
from .test_archive_retention import archive_app, candidate


def compiler(calls):
    def compile(folder, cancelled):
        calls.append((folder / 'document.tex').read_text(encoding='utf-8'))
        target = folder / 'document.pdf'
        target.write_bytes(b'%PDF-1.4\nSynthetic export fixture only\n%%EOF')
        return target
    return compile


def test_saved_report_pdf_download_reuses_cache_and_preserves_snapshot(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    frozen = h.store.report('2026-11-25')
    calls = []
    monkeypatch.setattr(report_pdf, 'compile_pdf', compiler(calls))
    for _ in range(2):
        response = h.client.get('/api/reports/2026-11-25/export?format=pdf')
        assert response.status_code == 200, response.text
        assert response.headers['content-type'] == 'application/pdf'
        assert response.content.startswith(b'%PDF')
    assert len(calls) == 1
    assert h.store.report('2026-11-25') == frozen
    assert h.client.get('/api/reports').json()['items'][0]['recommendation_count'] == 1
    h.run('2026-11-25', [candidate(2)], refresh=True, clock='2026-11-25T09:00:00+00:00')
    old = h.client.get('/api/reports/2026-11-25/export', params={'format':'pdf','revision':frozen['revision_id']})
    assert old.status_code == 200 and len(calls) == 1
    assert h.client.get('/api/reports/2026-11-25/export?format=pdf').status_code == 200
    assert len(calls) == 2


def test_pdf_compile_failure_is_visible_without_fake_download(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    frozen = h.store.report('2026-11-25')
    def fail(folder, _):
        (folder / 'compile-0.log').write_text('Synthetic compiler failure')
        raise DocumentError('Synthetic failure', 503)
    monkeypatch.setattr(report_pdf, 'compile_pdf', fail)
    response = h.client.get('/api/reports/2026-11-25/export?format=pdf')
    assert response.status_code == 503
    assert '已归档' in response.json()['detail']
    folder = h.folder('2026-11-25') / 'revisions' / frozen['revision_id']
    assert not (folder / 'report.pdf').exists()
    assert (folder / 'pdf-compile-0.log').exists()
    assert h.store.report('2026-11-25') == frozen
    assert not report_pdf.is_busy(h.store.root)


def test_parallel_download_compiles_once_and_delete_during_compile_stays_deleted(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    started, finish = threading.Event(), threading.Event()
    calls = []
    stub = compiler(calls)
    def wait_compile(folder, cancelled):
        started.set()
        assert finish.wait(5)
        return stub(folder, cancelled)
    monkeypatch.setattr(report_pdf, 'compile_pdf', wait_compile)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(report_pdf.export_pdf, h.store, '2026-11-25')
        assert started.wait(3)
        assert report_pdf.is_busy(h.store.root)
        second = pool.submit(report_pdf.export_pdf, h.store, '2026-11-25')
        finish.set()
        assert first.result() == second.result()
    assert len(calls) == 1
    assert not report_pdf.is_busy(h.store.root)
    # Invalidate the layout cache, then delete the archive while it is compiling.
    folder = h.folder('2026-11-25') / 'revisions' / h.store.report('2026-11-25')['revision_id']
    (folder / 'report.pdf').unlink()
    started.clear(); finish.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(report_pdf.export_pdf, h.store, '2026-11-25')
        assert started.wait(3)
        assert h.client.request('DELETE', '/api/reports/2026-11-25', json={'confirmed':True}).status_code == 200
        finish.set()
        with pytest.raises(DocumentError, match='已被删除'):
            future.result()
    assert not folder.exists()


def test_tex_escapes_model_and_source_text_and_includes_intro_labels():
    paper = candidate(1, title=r'Paper \input{secret} & 100%')
    paper['id'] = 'p1'
    paper['ai_suggestions'] = {'screen': {'overview': '中文简介：研究问题、方法与局限。'}}
    report = {'report_date':'2026-11-25','items':[paper], 'summary':{}, 'coverage':[]}
    tex = report_pdf.render_tex(report, '@@BODY@@', {'domain':[{'id':'video_streaming','name':'流式视频'}]})
    assert r'\input{secret}' not in tex
    assert r'\textbackslash{}input\{secret\}' in tex
    assert '中文简介' in tex and '流式视频' in tex


def test_separate_cover_contents_and_one_article_page_with_honest_metadata():
    from backend.app.briefing_latex import render_tex
    papers=[]
    for i in range(3):
        p={**candidate(i+1),'id':f'p{i}','submitted_at':'2026-10-21','venue':'CVPR','venue_year':2026,'venue_status':'published',
           'keywords':['流式视频','记忆'],'repositories':[{'url':'https://github.com/synthetic/demo','relation':'paper_linked_unverified_authorship'}]}
        papers.append(p)
    report={'report_date':'2026-11-25','items':papers}
    tex=render_tex(report,'@@BODY@@')
    assert tex.count(r'\clearpage')==4
    assert tex.count(r'\begin{BriefFit}{paper-')==3
    assert tex.index('目录') < tex.index(r'\begin{BriefFit}{paper-1}')
    for text in ('2026-10','CVPR 2026','原文摘要','关键词','领域标签','来源网址','作者身份待核验'):
        assert text in tex
    # A publication date must not be passed off as a submission date.
    papers[0].pop('submitted_at')
    assert r'\textbf{投稿年月：}未公开' in render_tex(report,'@@BODY@@')
    papers[0]['abstract'] = 'Code: https://github.com/synthetic/actual-code.'
    papers[0]['repositories'] = []
    rendered = render_tex(report,'@@BODY@@')
    assert '摘要中的代码链接（待核验）' in rendered
    assert 'https://github.com/synthetic/actual-code' in rendered


def test_editable_template_refreshes_pdf_cache_and_missing_content_slot_is_rejected(archive_app,monkeypatch,tmp_path):
    h=archive_app;h.run('2026-11-25',[candidate(1)])
    monkeypatch.setattr(report_pdf,'APP_HOME',tmp_path/'app-home')
    editable=report_pdf.APP_HOME/'project/backend/latex/brief-report.tex'
    editable.parent.mkdir(parents=True)
    editable.write_text('% style one\n@@BODY@@',encoding='utf-8')
    calls=[];monkeypatch.setattr(report_pdf,'compile_pdf',compiler(calls))
    assert h.client.get('/api/reports/2026-11-25/export?format=pdf').status_code==200
    editable.write_text('% style two\n@@BODY@@',encoding='utf-8')
    assert h.client.get('/api/reports/2026-11-25/export?format=pdf').status_code==200
    assert len(calls)==2
    editable.write_text('Missing article body slot',encoding='utf-8')
    response=h.client.get('/api/reports/2026-11-25/export?format=pdf')
    assert response.status_code==422 and '@@BODY@@' in response.json()['detail']
    assert len(calls)==2
