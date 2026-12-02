"""Kill only an isolated launcher; verify no orphan services and restart data."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import socket
import sys
import time
import uuid

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--exe',type=Path);args=parser.parse_args()
    folder=ROOT/'tests/.artifacts'/('forced-exit-'+uuid.uuid4().hex[:8]);folder.mkdir(parents=True)
    env={**os.environ,'RESEARCH_DATA_DIR':str(folder),'ANALYZER_MODE':'disabled'}
    command=[str(args.exe.resolve())] if args.exe else [sys.executable,str(ROOT/'scripts/desktop.py')]
    processes=[];children=[];log=(folder/'qa.log').open('w',encoding='utf-8')
    def start():
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        process=subprocess.Popen(command+['--no-browser','--port',str(port)],cwd=folder,env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        processes.append(process)
        for _ in range(200):
            try:
                runtime=json.loads((folder/'desktop-runtime.json').read_text(encoding='utf-8'))
                client=httpx.Client(base_url=runtime['url'],trust_env=False,timeout=.5)
                if client.get('/api/desktop-instance').json()['instance']==runtime['instance']:return process,client,runtime
                client.close()
            except (OSError,ValueError,httpx.HTTPError):pass
            if process.poll() is not None:raise AssertionError('Isolated launcher failed; inspect '+str(folder))
            time.sleep(.1)
        raise AssertionError('Isolated startup timed out')
    try:
        first,client,runtime=start()
        assert client.post('/api/task-history',json={'title':'Persistent interruption QA note','notes':'Synthetic test only','record_date':'2026-12-01'}).status_code==201
        supervisor=psutil.Process(runtime['pid']);children.extend(supervisor.children(recursive=True))
        assert len(children)>=2
        supervisor.kill();supervisor.wait(timeout=8)
        for _ in range(60):
            if not any(p.is_running() for p in children):break
            time.sleep(.1)
        assert not any(p.is_running() for p in children),'Force-closing the launcher left API/worker children alive'
        try:client.get('/api/status')
        except httpx.HTTPError:pass
        else:raise AssertionError('API survived its owner')
        client.close();first.wait(timeout=10)
        second,client,restarted=start()
        assert restarted['instance']!=runtime['instance']
        response=client.get('/api/task-history',params={'q':'Persistent interruption QA note'})
        assert response.status_code==200 and response.json()['total']==1
        control=client.get('/api/desktop-control').json()
        assert client.post('/api/desktop-control',json={'action':'quit','confirmed':True,'token':control['token']}).status_code==202
        client.close();second.wait(timeout=15)
        print(json.dumps({'forced_exit_no_orphans':True,'restart_data_retained':True,'normal_quit':True,'model_calls':0}))
    finally:
        for process in processes:
            if process.poll() is None:
                try:children.extend(psutil.Process(process.pid).children(recursive=True))
                except psutil.NoSuchProcess:pass
                process.terminate()
        for child in children:
            try:
                if child.is_running():child.kill()
            except psutil.NoSuchProcess:pass
        for process in processes:
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close()


if __name__=='__main__':main()
