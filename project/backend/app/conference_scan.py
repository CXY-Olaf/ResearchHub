"""Edition-based official discovery, independent of the rolling arXiv window."""
import hashlib
import json
import time

from bs4 import BeautifulSoup
from urllib.parse import urljoin


def scan_html(config, venue, until, http, coverage, cancelled, emit):
    from . import collectors as c
    prefs = config['preferences']
    deadline = time.monotonic() + int(prefs.get('conference_scan_seconds', 60))
    text, meta = http.get(venue['root'], ttl=86400)
    soup = BeautifulSoup(text, 'html.parser')
    pages = c._discover_pages(venue, soup, meta['final_url'], c._date(until).year,
                              int(prefs.get('conference_year_limit', 3)))
    pages.sort(key=lambda page: (-page['year'], page['url']))
    coverage['records'].append(meta)
    coverage.update(range_kind='conference_editions', edition_years=sorted({p['year'] for p in pages}, reverse=True))
    if not pages:
        raise ValueError('官方目录可访问，但未发现可核验的年度论文集入口。')
    # The fingerprint invalidates offsets when scope, ordering or matching changes.
    scope = hashlib.sha256(json.dumps(['edition-scan-v2', pages, config.get('queries', {})], sort_keys=True).encode()).hexdigest()[:16]
    saved = config.get('checkpoints', {}).get(venue['id'] + '|official_registry', {}).get('next_cursor')
    cursor = saved if isinstance(saved, dict) and saved.get('scope') == scope else {}
    page_index = int(cursor.get('page_offset', 0))
    start = int(cursor.get('detail_offset', 0))
    if page_index >= len(pages):
        page_index, start = 0, 0
    detail_limit = int(prefs.get('conference_detail_limit', 0))
    papers, errors = [], []
    titles = candidates = checked = page_count = 0
    next_cursor = None
    for index in range(page_index, len(pages)):
        page = pages[index]
        offset = start if index == page_index else 0
        checkpoint = {'scope': scope, 'page_offset': index, 'detail_offset': offset}
        c._cancel(cancelled)
        if time.monotonic() >= deadline:
            next_cursor = checkpoint
            break
        try:
            if page.get('inline'):
                listing_soup = soup
            else:
                listing, listing_meta = http.get(page['url'], ttl=86400)
                coverage['records'].append(listing_meta)
                listing_soup = BeautifulSoup(listing, 'html.parser')
                if venue['parser'] == 'cvf':
                    all_link = next((a for a in listing_soup.select('a[href]') if 'day=all' in a['href']), None)
                    if all_link:
                        listing, listing_meta = http.get(urljoin(page['url'], all_link['href']), ttl=86400)
                        coverage['records'].append(listing_meta)
                        listing_soup = BeautifulSoup(listing, 'html.parser')
            links = c._candidate_links(listing_soup, page['url'], venue['parser'], page['year'])
            if page['track'] == 'findings':
                for item in links:
                    item['track'] = 'findings'
            links = [p for p in links if p['track'] in venue.get('tracks', ['main'])]
            if not links:
                raise ValueError('该论文集未解析到论文链接，不能视为检索完成。')
            page_count += 1
            titles += len(links)
            # Broad title matching is only a discovery prefilter. The abstract
            # still passes the normal relevance and AI review gates before admission.
            ranked = [(c.classify({'title': item['title'], 'abstract': ''})['relevance']['score'], item) for item in links]
            ranked = sorted([(score, item) for score, item in ranked if score > 0], key=lambda pair: (-pair[0], pair[1]['url']))
            candidates += len(ranked)
            for position in range(offset, len(ranked)):
                c._cancel(cancelled)
                checkpoint = {'scope': scope, 'page_offset': index, 'detail_offset': position}
                if time.monotonic() >= deadline or (detail_limit > 0 and checked >= detail_limit):
                    next_cursor = checkpoint
                    break
                item = ranked[position][1]
                detail, detail_meta = http.get(item['url'], ttl=86400)
                paper = c._parse_official_detail(detail, item['url'], venue['id'], item['year'], item['track'], detail_meta, item['title'])
                if not paper.get('title') or not paper.get('abstract'):
                    raise ValueError('详情缺少标题或摘要，尚未完成资料获取。')
                checked += 1
                papers.append(paper)
            if next_cursor is not None:
                break
        except InterruptedError:
            raise
        except Exception as exc:
            errors.append({'url': page['url'], 'error': f'{type(exc).__name__}: {str(exc)[:200]}'})
            next_cursor = checkpoint
            break
        emit(f"{venue['id']} {page['year']}：累计读取 {checked} 篇摘要", {'source': venue['id'], 'count': checked})
    more = next_cursor is not None
    coverage.update(status='truncated' if more else 'success' if papers else 'empty', count=len(papers),
                    total_results=titles, relevant_candidates=candidates, details_checked=checked,
                    page_count=page_count, total_pages=len(pages), next_cursor=next_cursor, detail_errors=errors,
                    coverage_scope='official editions; broad title matching then abstract retrieval; not exhaustive full-text search')
    coverage['error'] = (f"读取 {len(papers)} 篇摘要；部分论文集或详情未读取成功，下次从保存位置继续。" if errors else
                         f"已读取 {len(papers)} 篇摘要；本轮检索时长或自定数量已到，下次继续剩余论文集。" if more else None)
    emit(f"{venue['id']}：检查 {page_count}/{len(pages)} 个论文集，读取 {len(papers)} 篇摘要", {'source': venue['id'], 'count': len(papers), 'status': coverage['status']})
    return papers, coverage


def scan_openreview(config, years, http, coverage, cancelled, deadline):
    from . import collectors as c
    from datetime import datetime, timezone
    import re
    years = years[:int(config['preferences'].get('conference_year_limit', 3))]
    coverage.update(range_kind='conference_editions', edition_years=years)
    scope = hashlib.sha256(json.dumps(['openreview-editions-v2', years, config.get('queries', {})], sort_keys=True).encode()).hexdigest()[:16]
    saved = config.get('checkpoints', {}).get('ICLR|official_registry', {}).get('next_cursor')
    cursor = saved if isinstance(saved, dict) and saved.get('scope') == scope else {}
    first = int(cursor.get('year_index', 0))
    size = min(100, max(10, int(config['preferences'].get('conference_candidate_limit', 60))))
    papers, errors, scanned = [], [], 0
    next_cursor = None
    for index in range(first, len(years)):
        offset = int(cursor.get('offset', 0)) if index == first else 0
        position = {'scope': scope, 'year_index': index, 'offset': offset}
        if time.monotonic() >= deadline:
            next_cursor = position
            break
        year = years[index]
        try:
            group_id = f'ICLR.cc/{year}/Conference'
            text, meta = http.get('https://api2.openreview.net/groups', {'id': group_id}, ttl=86400)
            coverage['records'].append(meta)
            groups = json.loads(text).get('groups', [])
            if not groups or not groups[0].get('domain'):
                raise ValueError(f'{year} 届尚未取得可核验的 API v2 录用组；不能以投稿代替录用。')
            group = groups[0]
            content = group.get('content', {})
            def value(key):
                v = content.get(key)
                return v.get('value') if isinstance(v, dict) else v
            accepted_id = value('venue_id') or value('accepted_venue_id') or group['id']
            while True:
                c._cancel(cancelled)
                position = {'scope': scope, 'year_index': index, 'offset': offset}
                if time.monotonic() >= deadline:
                    next_cursor = position
                    break
                text, meta = http.get('https://api2.openreview.net/notes', {'content.venueid': accepted_id, 'limit': size, 'offset': offset}, ttl=86400)
                coverage['records'].append(meta)
                data = json.loads(text)
                notes = data.get('notes', [])
                scanned += len(notes)
                for note in notes:
                    c._cancel(cancelled)
                    nc = note.get('content', {})
                    def nv(key, default=''):
                        v = nc.get(key, default)
                        return v.get('value', default) if isinstance(v, dict) else v
                    label = str(nv('venue'))
                    if nv('venueid') != accepted_id or re.search(r'submitted|submission|withdraw|reject', label, re.I):
                        continue
                    url = 'https://openreview.net/forum?id=' + note['id']
                    stamp = note.get('tmdate') or note.get('mdate')
                    paper = {'title': c._clean(nv('title')), 'authors': nv('authors', []), 'abstract': c._clean(nv('abstract')),
                             'published': None, 'updated': datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat() if stamp else None,
                             'url': url, 'pdf_url': urljoin('https://openreview.net', nv('pdf')) if nv('pdf') else None,
                             'arxiv_id': None, 'version': stamp, 'doi': None, 'source': 'ICLR', 'venue': 'ICLR', 'venue_year': year,
                             'venue_status': 'officially_accepted', 'track': 'main', 'source_ids': {'openreview': note['id']},
                             'submission_source': 'openreview', 'keywords': nv('keywords', []), 'source_record': meta,
                             'evidence': [c._evidence(url, 'OpenReview content.venueid and content.venue', f'venueid={accepted_id}; venue={label}',
                                                        '官方公开录用组中的记录；不从投稿页面推断录用', 'official_acceptance')]}
                    if paper['abstract'] and c.classify(paper)['relevance']['score'] >= int(config['preferences'].get('min_relevance', 25)):
                        papers.append(paper)
                total = int(data.get('count', offset + len(notes)))
                offset += len(notes)
                if offset >= total:
                    break
                if not notes:
                    raise ValueError('官方 API 返回空页但仍有未读取记录，保留进度重试。')
            if next_cursor:
                break
        except InterruptedError:
            raise
        except Exception as exc:
            errors.append({'year': year, 'error': f'{type(exc).__name__}: {str(exc)[:200]}'})
            next_cursor = position
            break
    coverage.update(status='truncated' if next_cursor else 'success' if papers else 'empty', count=len(papers),
                    total_results=scanned, details_checked=scanned, next_cursor=next_cursor, detail_errors=errors,
                    coverage_scope='official accepted submissions across configured conference editions; no rolling date cutoff')
    if next_cursor:
        coverage['error'] = '部分录用记录尚未读取成功，下次继续。' if errors else '本轮检索时长已到，下次从已保存的位置继续。'
    return papers, coverage
