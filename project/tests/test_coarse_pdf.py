"""Full coarse-reading coverage is independent of the recommendation shortlist."""
from copy import deepcopy

from backend.app.briefing_latex import render_tex


def paper(number, event='new_paper'):
    return {'id': f'paper-{number}', 'title': f'Reviewed paper {number}',
            'abstract': f'Original abstract for reviewed paper {number}.',
            'event_type': event, 'source': 'arxiv', 'published': '2025-10-01',
            'authors': ['Synthetic Author'], 'tags': {},
            'url': f'https://example.org/paper/{number}',
            'repositories': [{'url': f'https://github.com/synthetic/review-{number}'}]}


def report(items=(), reviewed=None):
    value = {'report_date': '2026-12-01', 'items': list(items), 'summary': {'new_papers': 0, 'updates': 0},
             'selection': {'target': 23, 'selected': len(items)}, 'coverage': []}
    if reviewed is not None:
        value['reviewed_items'] = list(reviewed)
    return value


def test_background_papers_are_in_pdf_when_new_recommendations_are_empty():
    value = report(reviewed=[paper(1, 'old_discovered'), paper(2, 'unchanged')])
    before = deepcopy(value)
    tex = render_tex(value, '@@BODY@@')
    assert tex.count(r'\begin{BriefFit}{paper-') == 2
    assert 'Reviewed paper 1' in tex and 'Reviewed paper 2' in tex
    assert '完整粗读 2 篇' in tex and '优先推荐 0 篇' in tex
    assert '补录旧文' in tex and '已收录复查' in tex
    assert '新增 0 篇' in tex
    assert r'\href{https://example.org/paper/1}' in tex
    assert r'\href{https://github.com/synthetic/review-1}' in tex
    assert value == before


def test_recommendation_limit_never_truncates_full_coarse_pdf():
    reviewed = [paper(index, 'old_discovered' if index >= 23 else 'new_paper') for index in range(100)]
    value = report(items=reviewed[:23], reviewed=reviewed)
    tex = render_tex(value, '@@BODY@@')
    assert tex.count(r'\begin{BriefFit}{paper-') == 100
    assert 'Original abstract for reviewed paper 99.' in tex
    assert '完整粗读 100 篇' in tex and '优先推荐 23 篇' in tex


def test_legacy_pdf_uses_its_saved_items_without_reading_current_library():
    value = report(items=[paper(9)])
    tex = render_tex(value, '@@BODY@@')
    assert tex.count(r'\begin{BriefFit}{paper-') == 1
    assert 'Reviewed paper 9' in tex
    assert '完整粗读 1 篇' in tex


def test_explicit_empty_reviewed_snapshot_is_authoritative():
    tex = render_tex(report(items=[paper(9)], reviewed=[]), '@@BODY@@')
    assert r'\begin{BriefFit}{paper-' not in tex
    assert 'Reviewed paper 9' not in tex
    assert '本次没有完成粗读的论文' in tex
