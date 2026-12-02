import base64
import json
from backend.app import paper_metadata as metadata

TITLE = 'Synthetic Streaming Perception with Memory Retrieval'
FEED = f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2401.00001v2</id><title>{TITLE}</title><summary>We study streaming perception. Code: https://github.com/example/streaming-memory</summary><published>2024-01-02T00:00:00Z</published><updated>2024-02-03T00:00:00Z</updated><author><name>Alice Synthetic</name></author></entry></feed>'''


def setup(monkeypatch, replies):
    calls = []
    class FakeHTTP:
        def __init__(self, *_): pass
        def get(self, url, params=None, **kwargs):
            calls.append((url, params))
            value = replies.get(url)
            if value is None: raise ValueError('Synthetic unavailable source')
            return value if isinstance(value, str) else json.dumps(value), {'checked_at': '2026-12-02'}
    monkeypatch.setattr(metadata.collectors, 'SourceHTTP', FakeHTTP)
    return calls


def test_arxiv_crossref_dates_and_paper_linked_repository(monkeypatch, tmp_path):
    calls = setup(monkeypatch, {
        'https://export.arxiv.org/api/query': FEED,
        'https://arxiv.org/abs/2401.00001v2': '<blockquote class="abstract">Synthetic abstract</blockquote><footer>https://github.com/unrelated/site</footer>',
        'https://api.crossref.org/works': {'message': {'items': [{'title': [TITLE], 'DOI': '10.1234/synthetic', 'container-title': ['Synthetic Conference'], 'type': 'proceedings-article', 'published': {'date-parts': [[2025]]}}]}},
        'https://api.github.com/repos/example/streaming-memory': {'id': 1, 'full_name': 'example/streaming-memory', 'language': 'Python'},
    })
    result = metadata.enrich({'title': TITLE, 'source': 'uploaded'}, tmp_path)
    assert result['published'] == '2025' and result['publication_year'] == 2025
    assert result['submitted_at'].startswith('2024-01-02')
    assert result['venue'] == 'Synthetic Conference' and result['venue_status'] == 'published'
    assert result['url'] == 'https://doi.org/10.1234/synthetic'
    assert result['code_url'] == 'https://github.com/example/streaming-memory'
    assert result['metadata_lookup']['matched']
    assert not any('unrelated' in url for url, _ in calls)


def test_github_search_hits_require_paper_reference(monkeypatch, tmp_path):
    setup(monkeypatch, {
        'https://export.arxiv.org/api/query': '<feed xmlns="http://www.w3.org/2005/Atom"/>',
        'https://api.crossref.org/works': {'message': {'items': [{'title': ['Different Work'], 'DOI': '10.1234/wrong', 'published': {'date-parts': [[2026]]}}]}},
        'https://api.github.com/search/repositories': {'items': [
            {'full_name': 'example/unrelated', 'html_url': 'https://github.com/example/unrelated', 'language': 'Python'},
            {'full_name': 'example/implementation', 'html_url': 'https://github.com/example/implementation', 'language': 'Python'}]},
        'https://api.github.com/repos/example/unrelated/readme': {'content': base64.b64encode(b'Completely different research').decode()},
        'https://api.github.com/repos/example/implementation/readme': {'content': base64.b64encode(('# ' + TITLE + '\nCode implementation.').encode()).decode()},
    })
    result = metadata.enrich({'title': TITLE}, tmp_path)
    assert 'published' not in result and 'doi' not in result
    assert result['code_url'] == 'https://github.com/example/implementation'
    assert result['repositories'][0]['relation'] == 'readme_references_paper'


def test_filename_fallback_resolves_pdf_identifier(monkeypatch, tmp_path):
    calls = setup(monkeypatch, {'https://export.arxiv.org/api/query': FEED, 'https://api.crossref.org/works': {'message': {'items': []}}})
    result = metadata.enrich({'title': 'download (1)', 'title_origin': 'filename', 'pdf_identifiers': {'arxiv': ['2401.00001v2']}}, tmp_path)
    assert calls[0][1] == {'id_list': '2401.00001v2'}
    assert result['title'] == TITLE and result['published'].startswith('2024')


def test_failed_sources_do_not_invent_dates(monkeypatch, tmp_path):
    setup(monkeypatch, {})
    result = metadata.enrich({'title': TITLE}, tmp_path)
    assert result['metadata_lookup']['status'] == 'partial' and result['metadata_lookup']['errors']
    assert not any(k in result for k in ('published', 'venue', 'code_url'))
    assert metadata.publication_date({'created': {'date-parts': [[2026, 1, 1]]}}) is None
    assert metadata.publication_date({'published': {'date-parts': [[2024, 6]]}}) == '2024-06'


def test_paper_provided_code_url_survives_repository_api_failure(monkeypatch, tmp_path):
    setup(monkeypatch, {})
    url = 'https://github.com/example/paper-implementation'
    result = metadata.enrich({'title': TITLE, 'pdf_identifiers': {'links': [url]}}, tmp_path)
    assert result['code_url'] == url
    assert result['repositories'][0]['verification'] == 'paper_link_provided_access_unverified'
    assert 'resources' not in result


def test_datacite_fallback_when_arxiv_api_is_unavailable(monkeypatch, tmp_path):
    setup(monkeypatch, {
        'https://api.datacite.org/dois': {'data': [{'id': '10.48550/arxiv.2401.00001', 'attributes': {
            'titles': [{'title': TITLE}], 'publicationYear': 2024,
            'creators': [{'name': 'Alice Synthetic'}],
            'descriptions': [{'descriptionType': 'Abstract', 'description': 'Synthetic registered abstract.'}],
        }}]},
        'https://api.crossref.org/works': {'message': {'items': []}},
    })
    result = metadata.enrich({'title': TITLE}, tmp_path)
    assert result['published'] == '2024'
    assert result['url'] == 'https://arxiv.org/abs/2401.00001'
    assert result['metadata_lookup']['matched']
    assert any(e['source_type'] == 'datacite_metadata' for e in result['evidence'])
