"""Bounded bibliographic lookup and evidence-checked repository discovery."""
import base64
from difflib import SequenceMatcher
import json
import re
import time
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from . import collectors


def normalized(value):
    return re.sub(r'[^\w]', '', str(value).casefold())


def same_title(left, right):
    a, b = normalized(left), normalized(right)
    return len(a) >= 12 and (a == b or SequenceMatcher(None, a, b).ratio() >= .94)


def compatible_authors(known, candidate):
    def tokens(authors):
        text = ' '.join(a if isinstance(a, str) else ' '.join(str(a.get(k) or '') for k in ('name', 'given', 'family')) for a in authors)
        return {word for word in re.findall(r'\w+', text.casefold()) if len(word) > 2 and word not in ('anonymous', 'unknown', 'author', 'authors')}
    left, right = tokens(known or []), tokens(candidate or [])
    return not left or not right or bool(left & right)


def repo_urls(text):
    return list(dict.fromkeys('https://github.com/' + match.rstrip('.,;:') for match in
        re.findall(r'https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+)', str(text), re.I)))[:4]


def publication_date(record):
    for field in ('published-print', 'published-online', 'published', 'issued'):
        parts = (record.get(field) or {}).get('date-parts') or []
        if parts and parts[0] and 1900 <= parts[0][0] <= 2200:
            return '-'.join(str(n).zfill(4 if i == 0 else 2) for i, n in enumerate(parts[0][:3]))
    return None


def enrich(paper, root, cancelled=lambda: False, emit=lambda *_: None):
    http = collectors.SourceHTTP(root / 'cache', {'http_timeout': 10, 'http_retries': 0, 'max_response_mb': 4}, cancelled)
    result, errors, checks, evidence = {}, [], [], []
    started = time.monotonic()

    def get(url, params=None, headers=None):
        collectors._cancel(cancelled)
        if time.monotonic() - started > 75:
            errors.append({'source': urlparse(url).hostname, 'reason': '本次来源补全达到时间上限'})
            return None
        try:
            text, meta = http.get(url, params, headers=headers, ttl=86400)
            checks.append({'url': url, 'status': 'success', 'checked_at': meta.get('checked_at')})
            return text, meta
        except InterruptedError:
            raise
        except Exception as exc:
            errors.append({'source': urlparse(url).hostname, 'reason': str(exc)[:180]})
            return None

    def proof(url, locator, excerpt, kind):
        evidence.append(collectors._evidence(url, locator, str(excerpt)[:700], '上传论文的来源或代码关联依据', kind))

    def arxiv_page(identifier):
        identifier = re.sub(r'v\d+$', '', identifier)
        if not re.fullmatch(r'\d{4}\.\d{4,5}', identifier): return False
        url = 'https://arxiv.org/abs/' + identifier
        response = get(url)
        if not response: return False
        soup = BeautifulSoup(response[0], 'html.parser')
        def field(name):
            node = soup.find('meta', attrs={'name': name})
            return str(node.get('content', '')) if node else ''
        found_title = field('citation_title')
        if not same_title(paper.get('title'), found_title) and paper.get('title_origin') != 'filename': return False
        if not found_title: return False
        result.update(title=found_title, arxiv_id=identifier, url=url, venue_status='arxiv_preprint')
        authors = [node.get('content') for node in soup.find_all('meta', attrs={'name': 'citation_author'}) if node.get('content')]
        if authors: result['authors'] = authors
        date = field('citation_date').replace('/', '-')
        if re.fullmatch(r'\d{4}(?:-\d{2}){0,2}', date):
            result.update(published=date, submitted_at=date, submission_source='arxiv', publication_year=int(date[:4]))
        abstract = soup.select_one('blockquote.abstract')
        if abstract:
            result.update(abstract=re.sub(r'^Abstract:\s*', '', abstract.get_text(' ', strip=True)), abstract_origin='arxiv_abstract')
            linked.extend(repo_urls(str(abstract)))
        proof(url, 'arXiv citation metadata', found_title, 'arxiv_metadata')
        return True

    title = paper.get('title', '')
    hint = paper.get('pdf_identifiers') or {}
    linked = repo_urls(' '.join(hint.get('links', [])) + ' ' + paper.get('abstract', ''))
    arxiv_ids = hint.get('arxiv', [])[:1]
    params = {'id_list': arxiv_ids[0]} if arxiv_ids else {'search_query': 'ti:"' + re.sub(r'["\\]', ' ', title)[:300] + '"', 'max_results': 4}
    response = get('https://export.arxiv.org/api/query', params)
    if response:
        try:
            candidates, _ = collectors._parse_arxiv(*response, 'uploaded-paper')
            found = next((p for p in candidates if (same_title(title, p['title']) and compatible_authors(paper.get('authors'), p.get('authors'))) or
                (arxiv_ids and paper.get('title_origin') == 'filename' and p['arxiv_id'] == re.sub(r'v\d+$', '', arxiv_ids[0]))), None)
            if found:
                fields = ('title', 'authors', 'abstract', 'published', 'submitted_at', 'submission_source', 'arxiv_id', 'doi', 'venue_status', 'journal_reference', 'comment', 'url')
                result.update({k: found[k] for k in fields if found.get(k)})
                result['abstract_origin'] = 'arxiv_abstract'
                claim = ' '.join(str(found.get(k) or '') for k in ('journal_reference', 'comment'))
                venue = re.search(r'\b(CVPR|ICCV|ECCV|ICLR|ICML|NeurIPS|AAAI|ACL|EMNLP|NAACL|ICRA|IROS)\b[\s\W]{0,5}(20\d{2})?', claim, re.I)
                if venue and re.search(r'accepted|published', claim, re.I):
                    result.update(venue=venue[1], venue_status='author_claimed_accepted')
                    if venue[2]: result['venue_year'] = int(venue[2])
                title = found['title']
                proof(found['url'], 'arXiv Atom entry', title, 'arxiv_metadata')
                linked += repo_urls((found.get('abstract') or '') + ' ' + (found.get('comment') or ''))
                # Abstract pages frequently contain project/code URLs omitted
                # from the API summary. Only the matched paper page is fetched.
                page = get(found['url'])
                if page:
                    soup = BeautifulSoup(page[0], 'html.parser')
                    linked += repo_urls(' '.join(str(node) for node in soup.select('blockquote.abstract, td.tablecell.comments')))
        except (ValueError, KeyError) as exc:
            errors.append({'source': 'arxiv', 'reason': str(exc)[:180]})

    if not result.get('arxiv_id') and arxiv_ids:
        arxiv_page(arxiv_ids[0])

    # arXiv's API is sometimes unavailable while its registered DOI metadata
    # remains available through DataCite. Neither needs a model call.
    if not result.get('arxiv_id'):
        response = get('https://api.datacite.org/dois', {'query': 'titles.title:"' + re.sub(r'["\\]', ' ', title)[:300] + '"', 'prefix': '10.48550', 'page[size]': 5})
        if response:
            try:
                for record in json.loads(response[0]).get('data', []):
                    attrs = record.get('attributes') or {}
                    identifier = re.fullmatch(r'10\.48550/arxiv\.(\d{4}\.\d{4,5})', record.get('id', ''), re.I)
                    candidate_title = ((attrs.get('titles') or [{}])[0]).get('title', '')
                    if not identifier or not same_title(title, candidate_title) or not compatible_authors(paper.get('authors'), attrs.get('creators')):
                        continue
                    url = 'https://arxiv.org/abs/' + identifier[1]
                    result.update(title=candidate_title, arxiv_id=identifier[1], url=url, venue_status='arxiv_preprint')
                    title = candidate_title
                    authors = [a.get('name', '') for a in attrs.get('creators', []) if a.get('name')]
                    if authors: result['authors'] = authors
                    date = next((d['date'] for d in attrs.get('dates', []) if d.get('dateType') in ('Issued', 'Submitted') and re.fullmatch(r'\d{4}(?:-\d{2}){0,2}', d.get('date', ''))), None)
                    if not date and isinstance(attrs.get('publicationYear'), int): date = str(attrs['publicationYear'])
                    if date:
                        result.update(published=date, submitted_at=date, submission_source='arxiv', publication_year=int(date[:4]))
                    abstract = next((d.get('description') for d in attrs.get('descriptions', []) if d.get('descriptionType') == 'Abstract'), None)
                    if abstract:
                        result.update(abstract=BeautifulSoup(abstract, 'html.parser').get_text(' ', strip=True), abstract_origin='arxiv_registered_abstract')
                        linked += repo_urls(abstract)
                    proof(url, 'DataCite arXiv DOI registration', candidate_title, 'datacite_metadata')
                    break
            except (ValueError, KeyError, TypeError) as exc:
                errors.append({'source': 'datacite', 'reason': str(exc)[:180]})

    # Crossref's title query also finds the published version of a preprint.
    response = get('https://api.crossref.org/works', {'query.title': title[:300], 'rows': 5})
    if response:
        try:
            items = json.loads(response[0]).get('message', {}).get('items', [])
            found = next((p for p in items if same_title(title, (p.get('title') or [''])[0]) and compatible_authors(result.get('authors') or paper.get('authors'), p.get('author'))), None)
            if found and found.get('DOI'):
                url = 'https://doi.org/' + found['DOI']
                result.update(doi=found['DOI'], url=url, title=found['title'][0])
                authors = [' '.join(filter(None, [a.get('given'), a.get('family')])) for a in found.get('author', [])]
                if authors: result['authors'] = authors
                published = publication_date(found)
                if published: result.update(published=published, publication_year=int(published[:4]))
                container = (found.get('container-title') or [''])[0]
                if container and found.get('type') in ('proceedings-article', 'journal-article', 'book-chapter'):
                    result.update(venue=container, venue_status='published')
                    if published: result['venue_year'] = int(published[:4])
                if found.get('abstract') and not result.get('abstract'):
                    result.update(abstract=BeautifulSoup(found['abstract'], 'html.parser').get_text(' ', strip=True), abstract_origin='crossref_abstract')
                proof(url, 'Crossref bibliographic record', found['title'][0], 'crossref_metadata')
        except (ValueError, KeyError, TypeError) as exc:
            errors.append({'source': 'crossref', 'reason': str(exc)[:180]})

    combined = {**paper, **result}
    headers = collectors._github_headers()
    repos = []
    linked = list(dict.fromkeys(linked))[:3]
    if not linked:
        # A search hit is only a candidate. Its README must explicitly name
        # this paper or its identifier before it can become a code link.
        response = get('https://api.github.com/search/repositories',
            {'q': '"' + re.sub(r'["\\]', ' ', title)[:180] + '" in:readme fork:false is:public', 'per_page': 3}, headers)
        if response:
            try:
                repos = json.loads(response[0]).get('items', [])[:3]
            except ValueError: pass
    candidates = [(url, True, None) for url in linked]
    candidates += [(repo.get('html_url', ''), False, repo) for repo in repos]
    verified = []
    for url, paper_linked, repo in candidates:
        slug = urlparse(url).path.strip('/')
        if not re.fullmatch(r'[\w.-]+/[\w.-]+', slug): continue
        if repo is None:
            response = get('https://api.github.com/repos/' + slug, headers=headers)
            if not response:
                if paper_linked:
                    # Network failure cannot erase a URL explicitly supplied
                    # by the paper. Preserve the link without claiming access,
                    # authorship or executable code has been verified.
                    verified.append({'url': url, 'full_name': slug, 'relation': 'paper_linked_unverified_authorship',
                                     'verification': 'paper_link_provided_access_unverified'})
                    proof(combined.get('url') or url, 'Paper-provided code URL', url, 'paper_code_link')
                continue
            try: repo = json.loads(response[0])
            except ValueError: continue
        if repo.get('full_name', '').lower() != slug.lower() or repo.get('fork') or repo.get('private'):
            continue
        relation = 'paper_linked_unverified_authorship'
        if not paper_linked:
            if re.search(r'awesome|reading.?list|paper.?list|collection', slug, re.I) or not repo.get('language'):
                continue
            response = get('https://api.github.com/repos/' + slug + '/readme', headers=headers)
            if not response: continue
            try:
                readme = base64.b64decode(json.loads(response[0]).get('content', '')).decode('utf-8', errors='replace')
            except (ValueError, TypeError): continue
            readme = readme[:6000]
            identifiers = [combined.get('arxiv_id'), combined.get('doi')]
            if not (normalized(title) in normalized(readme) or any(value and value.casefold() in readme.casefold() for value in identifiers)):
                continue
            relation = 'readme_references_paper'
            proof(url + '/blob/HEAD/README.md', 'README paper reference', title, 'github_readme')
            if not result.get('published'):
                identifiers = re.findall(r'arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5}(?:v\d+)?)', readme)
                if identifiers: arxiv_page(identifiers[0])
        else:
            proof(url, 'Paper PDF or matched paper page link', title, 'paper_code_link')
        verified.append({'id': str(repo.get('id', '')), 'url': url, 'full_name': slug, 'relation': relation,
                         'verification': 'paper_reference_checked_not_run', 'license': (repo.get('license') or {}).get('spdx_id')})
    if verified:
        result['repositories'] = verified
        result['code_url'] = verified[0]['url']
    if evidence: result['evidence'] = list(paper.get('evidence', [])) + evidence
    matched = bool(result.get('published') or result.get('arxiv_id') or result.get('doi'))
    result['metadata_lookup'] = {'status': 'partial' if errors else 'matched' if matched else 'not_found',
                                 'matched': matched, 'checks': checks, 'errors': errors, 'version': 1}
    emit('来源补全完成', {'matched': matched, 'repositories': len(verified), 'incomplete_sources': len(errors)})
    return result
