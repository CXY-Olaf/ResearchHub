"""Closing an app window requires the original window and process identity."""
from types import SimpleNamespace

from backend.app import desktop_window as window
from backend.app.settings import atomic_json


def state(root):
    return {'hwnd':100,'pid':200,'identity':{'created':123456789,'image':'c:/synthetic/msedge.exe'},
            'profile':str((root/'browser-profile').resolve()),'url':'http://127.0.0.1:5201','tag':'ResearchHub_fixture'}


def test_quit_closes_only_recorded_window_even_after_parent_restart(tmp_path,monkeypatch):
    monkeypatch.setattr(window,'os',SimpleNamespace(name='nt'))
    record=state(tmp_path)
    atomic_json(tmp_path/window.STATE,record)
    monkeypatch.setattr(window,'_window_pid',lambda hwnd:200 if hwnd==100 else 999)
    monkeypatch.setattr(window,'_identity',lambda pid:record['identity'] if pid==200 else None)
    monkeypatch.setattr(window,'_has_tag',lambda hwnd,token:hwnd==100 and token==record['tag'])
    sent=[]
    class Post:
        def __call__(self,*args):sent.append(args);return 1
    monkeypatch.setattr(window.ctypes,'WinDLL',lambda *_a,**_k:SimpleNamespace(PostMessageW=Post()),raising=False)
    assert window.close_window(tmp_path)
    assert sent==[(100,0x0010,0,0)]
    # A recycled pid or handle must never close a different browser window.
    monkeypatch.setattr(window,'_identity',lambda _:{**record['identity'],'created':987654321})
    assert not window.close_window(tmp_path)
    assert len(sent)==1
    # Window handles can also be reused within the same browser process. A
    # destroyed window loses its property, so that new window is not ours.
    monkeypatch.setattr(window,'_identity',lambda _:record['identity'])
    monkeypatch.setattr(window,'_has_tag',lambda *_:False)
    assert not window.close_window(tmp_path)
    assert len(sent)==1
    monkeypatch.setattr(window,'_window_pid',lambda _:999)
    assert not window.close_window(tmp_path)


def test_missing_or_foreign_profile_is_not_owned(tmp_path,monkeypatch):
    assert not window.close_window(tmp_path)


def test_reopening_app_ignores_existing_document_windows_in_same_browser(tmp_path,monkeypatch):
    browser=tmp_path/'msedge.exe';browser.touch()
    identity={'created':123456,'image':str(browser.resolve()).casefold()}
    previous={**state(tmp_path),'pid':200,'identity':identity,'hwnd':99}
    atomic_json(tmp_path/window.STATE,previous)
    spawned=[];tagged=[]
    monkeypatch.setattr(window,'_browser',lambda:browser)
    monkeypatch.setattr(window,'_profile_pids',lambda *_:[200])
    monkeypatch.setattr(window,'_window_pid',lambda _:None)
    monkeypatch.setattr(window,'_identity',lambda pid:identity if pid==200 else None)
    # Window 111 is another paper the user has open. Only 222 appears after
    # opening the new app window in that already-running isolated browser.
    monkeypatch.setattr(window,'_windows',lambda pid:([111,222] if spawned else [111]) if pid==200 else [])
    monkeypatch.setattr(window.subprocess,'Popen',lambda *a,**k:(spawned.append(a),SimpleNamespace(pid=300))[-1])
    monkeypatch.setattr(window,'_tag',lambda hwnd,token:(tagged.append(hwnd),True)[-1])
    assert window.open_window('http://127.0.0.1:5201',tmp_path)=='app'
    assert tagged==[222]
    assert window._read(tmp_path)['hwnd']==222
    record=state(tmp_path);record['profile']='c:/unrelated/browser'
    atomic_json(tmp_path/window.STATE,record)
    monkeypatch.setattr(window,'_window_pid',lambda _: (_ for _ in ()).throw(AssertionError('must reject foreign profile first')))
    assert not window.close_window(tmp_path)


def test_existing_profile_without_window_record_tracks_only_the_new_window(tmp_path, monkeypatch):
    browser = tmp_path/'msedge.exe'; browser.touch()
    identity = {'created':123456, 'image':str(browser.resolve()).casefold()}
    spawned = []; tagged = []
    monkeypatch.setattr(window, '_browser', lambda: browser)
    monkeypatch.setattr(window, '_profile_pids', lambda *_: [200], raising=False)
    monkeypatch.setattr(window, '_identity', lambda pid: identity if pid == 200 else None)
    monkeypatch.setattr(window, '_windows', lambda pid: ([111,222] if spawned else [111]) if pid == 200 else [])
    monkeypatch.setattr(window.subprocess, 'Popen', lambda *a,**k: (spawned.append(a),SimpleNamespace(pid=300))[-1])
    monkeypatch.setattr(window, '_tag', lambda hwnd,tag: (tagged.append(hwnd),True)[-1])
    # Browser 200 already owns this isolated profile; the delegate process exits.
    monkeypatch.setattr(window.time, 'sleep', lambda *_: None)
    ticks = iter([0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18])
    monkeypatch.setattr(window.time, 'monotonic', lambda: next(ticks, 100))
    assert window.open_window('http://127.0.0.1:5201', tmp_path) == 'app'
    assert tagged == [222]
    assert window._read(tmp_path)['hwnd'] == 222
