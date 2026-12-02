"""Document CRUD is independent of immutable paper and report evidence."""
from backend.app import document_library
from backend.app.settings import dumps, now
from .test_archive_retention import archive_app, candidate

PDF = b'%PDF-1.4\nSynthetic local document fixture.\n'


def upload(h, name='测试.pdf', content=PDF):
    response = h.client.post('/api/document-library/upload', params={'filename': name}, content=content)
    assert response.status_code == 201, response.text
    return response.json()


def remove(h, ident, permanent=False):
    response = h.client.request('DELETE', '/api/document-library/' + ident, params={'permanent': permanent}, json={'confirmed': True})
    assert response.status_code == 200, response.text


def test_upload_edit_search_download_restore_and_permanent_delete(archive_app):
    h=archive_app;item=upload(h);ident=item['id']
    assert h.client.get('/api/document-library/'+ident+'/download').content==PDF
    edited=h.client.patch('/api/document-library/'+ident,json={'title':'新名称 100%_case','expected_revision':0})
    assert edited.status_code==200
    assert edited.json()['revision']==1
    assert h.client.get('/api/document-library',params={'q':'100%_'}).json()['total']==1
    assert h.client.get('/api/document-library',params={'q':'100XX'}).json()['total']==0
    assert h.client.patch('/api/document-library/'+ident,json={'title':'过期编辑','expected_revision':0}).status_code==409
    assert h.client.request('DELETE','/api/document-library/'+ident,params={'permanent':True},json={'confirmed':True}).status_code==409
    remove(h,ident)
    assert h.client.get('/api/document-library').json()['total']==0
    assert h.client.get('/api/document-library',params={'trash':True}).json()['total']==1
    assert h.client.get('/api/document-library/'+ident+'/download').status_code==404
    assert h.client.post('/api/document-library/'+ident+'/restore').json()['title']=='新名称 100%_case'
    remove(h,ident);remove(h,ident,True)
    assert h.client.get('/api/document-library',params={'trash':True}).json()['total']==0
    assert not list((h.store.root/'documents/imports').glob('*/content.pdf'))
    assert h.client.post('/api/document-library/'+ident+'/restore').status_code==404


def test_batch_selection_across_pages_validation_restore_and_purge(archive_app):
    h = archive_app
    ids = [upload(h, name=f'batch-{i}.pdf')['id'] for i in range(3)]
    selected = h.client.get('/api/document-library', params={'q': 'batch-', 'page_size': 1, 'selection': 'ids'}).json()
    assert set(selected['ids']) == set(ids)
    endpoint = '/api/document-library/batch'
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'trash'}).status_code == 422
    assert h.client.post(endpoint, json={'ids': ids + ['missing'], 'action': 'trash', 'confirmed': True}).status_code == 404
    assert h.client.get('/api/document-library').json()['total'] == 3
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'trash', 'confirmed': True}).json()['updated'] == 3
    assert h.client.get('/api/document-library?trash=true&selection=ids').json()['total'] == 3
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'restore'}).status_code == 200
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'purge', 'confirmed': True}).status_code == 409
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'trash', 'confirmed': True}).status_code == 200
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'purge', 'confirmed': True}).json()['updated'] == 3
    assert h.client.get('/api/document-library?trash=true').json()['total'] == 0
    assert not list((h.store.root / 'documents/imports').glob('*/content.pdf'))


def test_batch_purge_rolls_back_files_and_metadata_if_a_file_is_locked(archive_app, monkeypatch):
    from pathlib import Path
    h = archive_app
    ids = [upload(h, name=f'locked-{i}.pdf')['id'] for i in range(2)]
    endpoint = '/api/document-library/batch'
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'trash', 'confirmed': True}).status_code == 200
    original = Path.replace
    calls = []
    def locked(path, target):
        if path.name == 'content.pdf':
            calls.append(str(path))
            if len(calls) == 2: raise PermissionError('Synthetic file lock')
        return original(path, target)
    monkeypatch.setattr(Path, 'replace', locked)
    assert h.client.post(endpoint, json={'ids': ids, 'action': 'purge', 'confirmed': True}).status_code == 409
    assert h.client.get('/api/document-library?trash=true').json()['total'] == 2
    assert len(list((h.store.root / 'documents/imports').glob('*/content.pdf'))) == 2
    assert not list((h.store.root / 'documents/imports').glob('*/.purge-*'))


def test_coarse_rename_and_delete_keep_the_original_report_and_paper(archive_app,monkeypatch):
    h=archive_app;h.run('2026-11-25',[candidate(1)])
    original=h.store.report('2026-11-25');item=h.client.get('/api/document-library').json()['items'][0]
    response=h.client.patch('/api/document-library/'+item['id'],json={'title':'我的粗读汇报','expected_revision':0})
    assert response.status_code==200
    from backend.app import report_pdf
    monkeypatch.setattr(report_pdf,'export_pdf',lambda *args,**kwargs:PDF)
    response=h.client.get('/api/document-library/'+item['id']+'/download')
    assert response.status_code==200 and response.content==PDF
    assert 'filename*=' in response.headers['content-disposition']
    remove(h,item['id'])
    assert h.store.report('2026-11-25')==original
    assert h.client.get('/api/papers').json()['total']==1
    assert h.client.post('/api/document-library/'+item['id']+'/restore').status_code==200


def test_deep_documents_are_hidden_consistently_and_purge_only_removes_pdf(archive_app):
    h=archive_app;task=h.run('2026-11-25',[candidate(1)])
    paper=h.client.get('/api/papers').json()['items'][0]
    file=h.store.root/'documents'/'fixture.pdf';file.parent.mkdir(exist_ok=True);file.write_bytes(PDF)
    payload={'id':'doc_fixture','job_id':task['id'],'paper_id':paper['id'],'kind':'explanation','status':'completed','files':{'pdf':'documents/fixture.pdf'}}
    with h.store.connect(True) as db:
        db.execute('INSERT INTO document_artifacts VALUES(?,?,?,?,?,?)',('doc_fixture',task['id'],paper['id'],'explanation',dumps(payload),now()))
    assert h.client.get('/api/document-library',params={'kind':'deep'}).json()['total']==1
    assert len(h.client.get('/api/documents').json()['items'])==1
    remove(h,'deep_doc_fixture')
    assert h.client.get('/api/documents').json()['items']==[]
    assert file.is_file()
    assert h.client.post('/api/document-library/deep_doc_fixture/restore').status_code==200
    assert len(h.client.get('/api/documents').json()['items'])==1
    remove(h,'deep_doc_fixture');remove(h,'deep_doc_fixture',True)
    assert not file.exists()
    assert h.client.get('/api/papers/'+paper['id']).status_code==200


def test_upload_rejects_bad_pdf_unsupported_file_and_size_without_residue(archive_app,monkeypatch):
    h=archive_app
    assert h.client.post('/api/document-library/upload?filename=bad.pdf',content=b'not a PDF').status_code==422
    assert h.client.post('/api/document-library/upload?filename=bad.exe',content=b'bad').status_code==422
    monkeypatch.setattr(document_library,'LIMIT',8)
    assert h.client.post('/api/document-library/upload?filename=large.pdf',content=PDF).status_code==413
    assert h.client.get('/api/document-library').json()['total']==0
    assert not list((h.store.root/'documents/imports').glob('*/content*'))


def test_catalog_remains_available_after_task_logs_are_purged(archive_app):
    h=archive_app;task=h.run('2026-11-25',[candidate(1)])
    with h.store.connect(True) as db:
        db.execute('INSERT INTO task_history(job_id,revision,deleted_at,purged_at,updated_at) VALUES(?,1,?,?,?)',(task['id'],now(),now(),now()))
    assert h.client.get('/api/document-library').json()['total']==1
    upload(h,'我的演示稿.pptx',b'Synthetic unexecuted presentation bytes')
    result=h.client.get('/api/document-library',params={'page_size':1}).json()
    assert result['total']==2 and len(result['items'])==1
    assert h.client.get('/api/document-library',params={'kind':'uploaded'}).json()['total']==1
