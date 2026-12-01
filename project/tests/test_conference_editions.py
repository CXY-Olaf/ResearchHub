"""Official editions must not inherit the rolling preprint date window."""
import json
import pytest
from backend.app import collectors as c
from backend.app import conference_scan


def metadata(url):
    return {'url': url, 'final_url': url, 'sha256': 'synthetic', 'raw_path': 'fixture.html'}


class CVF:
    def __init__(self):
        self.calls=[]
    def get(self, url, **kwargs):
        self.calls.append(url)
        if url.endswith('.html'):
            return '<meta name="citation_title" content="Synthetic streaming video memory"><div id="abstract">Streaming memory methods for continuous video understanding.</div>', metadata(url)
        if url.endswith('.com/'):
            return ''.join(f'<a href="/CVPR{year}">CVPR {year}</a>' for year in (2026,2025,2024,2023)), metadata(url)
        year=url[-4:]
        return ''.join(f'<a href="/content/CVPR{year}/html/Synthetic_{i}.html">Synthetic streaming video memory method {i}</a>' for i in range(8)), metadata(url)


def config():
    cfg=c._config()
    cfg['sources']['conferences']['venues']=[{'id':'CVPR','parser':'cvf','root':'https://openaccess.thecvf.com/','tracks':['main']}]
    cfg['preferences'].update(conference_year_limit=3,conference_detail_limit=0,conference_scan_seconds=60)
    return cfg


def scan(cfg,http):
    return c._collect_conferences(cfg,'2026-11-30','2026-12-01',http,lambda *_:None,lambda:False)


def test_three_editions_and_more_than_three_abstracts_with_broad_title_gate(monkeypatch):
    # A weak title match must reach the abstract, not be rejected at score 25.
    monkeypatch.setattr(c,'classify',lambda _: {'relevance':{'score':1}})
    papers,coverage=scan(config(),CVF())
    assert len(papers)==24
    assert {p['venue_year'] for p in papers}=={2024,2025,2026}
    assert coverage[0]['edition_years']==[2026,2025,2024]
    assert coverage[0]['status']=='success'
    assert coverage[0]['next_cursor'] is None


def test_detail_continuation_does_not_repeat_or_skip_candidates():
    cfg=config();cfg['preferences']['conference_detail_limit']=5
    first,cov=scan(cfg,CVF())
    cfg['checkpoints']={'CVPR|official_registry':{'next_cursor':cov[0]['next_cursor']}}
    second,cov2=scan(cfg,CVF())
    assert len(first)==len(second)==5
    assert not {p['url'] for p in first}&{p['url'] for p in second}
    assert cov2[0]['next_cursor']['page_offset']==1
    assert cov2[0]['next_cursor']['detail_offset']==2
    # A changed edition range restarts discovery instead of reusing invalid offsets.
    cfg['preferences']['conference_year_limit']=1
    restarted,_=scan(cfg,CVF())
    assert restarted[0]['url']==first[0]['url']


def test_failure_after_success_keeps_acquired_papers_and_retry_position():
    class Failing(CVF):
        def get(self,url,**kwargs):
            if url.endswith('Synthetic_2.html'):
                raise PermissionError('Synthetic challenge')
            return super().get(url,**kwargs)
    papers,cov=scan(config(),Failing())
    assert len(papers)==2
    assert cov[0]['status']=='truncated'
    assert cov[0]['next_cursor']['detail_offset']==2


def test_openreview_paginates_multiple_verified_editions():
    cfg=config();cfg['preferences']['conference_candidate_limit']=10
    cfg['sources']['conferences']['venues']=[{'id':'ICLR','parser':'openreview','root':'https://api2.openreview.net/groups?id=ICLR.cc','tracks':['main']}]
    class HTTP:
        def get(self,url,params=None,**kwargs):
            if params is None:
                body={'groups':[{'members':[f'ICLR.cc/{y}/Conference' for y in (2026,2025,2024)]}]}
            elif url.endswith('/groups'):
                body={'groups':[{'id':params['id'],'domain':params['id'],'content':{'venue_id':params['id']}}]}
            else:
                offset=params['offset'];venue=params['content.venueid']
                body={'count':12,'notes':[{'id':venue.replace('/','_')+str(i),'content':{'title':{'value':'Streaming video memory'},'abstract':{'value':'Streaming video understanding with hierarchical memory for continuous perception.'},'venueid':{'value':venue},'venue':{'value':'ICLR Poster'}}} for i in range(offset,min(offset+10,12))]}
            return json.dumps(body),metadata(url)
    papers,cov=scan(cfg,HTTP())
    assert len(papers)==36
    assert cov[0]['edition_years']==[2026,2025,2024]
    assert cov[0]['status']=='success'
