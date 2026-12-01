"""Deterministic report eligibility and source balance, independent of prompts."""
from collections import Counter

LIMITED_SOURCES = {'arxiv', 'github'}
OFFICIAL_EVIDENCE = {'official_proceedings', 'official_acceptance'}
POLICY_VERSION = 'source-balance-1'


def review_items(papers, preferences, bindings=None):
    """Full coarse record; recommendation dates, quotas and UI limits do not apply.

    Unadmitted search candidates must pass the relevance gate. Existing library
    works keep their review record even if a later score is lower.
    """
    minimum = preferences.get('min_relevance', 25)
    from .coarse_reading import needs_review
    result = {}
    for paper in papers:
        if paper.get('in_trash') or paper.get('event_type') == 'merge_pending':
            continue
        if paper.get('annotation', {}).get('reading_status') == 'irrelevant':
            continue
        if bindings is not None and needs_review(paper, bindings):
            continue
        if paper.get('library_state') == 'candidate' and paper.get('relevance', {}).get('score', 0) < minimum:
            continue
        result[paper['id']] = paper
    return sorted(result.values(), key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True)


def limited_source(paper):
    # A paper verified in official proceedings remains one paper when its PDF
    # or code also lives on arXiv/GitHub. A venue name alone is not that proof.
    if any(e.get('verified') is True and e.get('source_type') in OFFICIAL_EVIDENCE
           for e in paper.get('evidence', []) or [] if isinstance(e, dict)):
        return False
    sources = {str(paper.get('source', '')).casefold(), str(paper.get('discovery_source', '')).casefold()}
    extra = paper.get('sources') or []
    if isinstance(extra, str):
        extra = [extra]
    sources.update(str(s).casefold() for s in extra)
    return bool(sources & LIMITED_SOURCES)


def select_items(papers, preferences, coverage=(), *, enforce=True):
    target = max(1, int(preferences.get('report_limit', 23)))
    minimum = preferences.get('min_relevance', 25)
    excluded = Counter()
    eligible = []
    for paper in papers:
        if paper.get('annotation', {}).get('reading_status') == 'irrelevant':
            excluded['marked_irrelevant'] += 1
        elif paper.get('relevance', {}).get('score', 0) < minimum:
            excluded['below_relevance'] += 1
        elif paper.get('event_type') == 'old_discovered':
            excluded['background'] += 1
        elif paper.get('event_type') in ('unchanged', 'merge_pending'):
            excluded[paper['event_type']] += 1
        else:
            eligible.append(paper)
    ranked = sorted(eligible, key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True)
    limited = [p for p in ranked if limited_source(p)]
    other = [p for p in ranked if not limited_source(p)]
    if enforce:
        size = min(target, len(other) + min(len(limited), len(other)))
        required = (size + 1) // 2
        chosen = {p['id'] for p in other[:required]}
        limited_count = 0
        for paper in ranked:
            if len(chosen) >= size:
                break
            if paper['id'] in chosen:
                continue
            is_limited = limited_source(paper)
            if is_limited and limited_count >= size // 2:
                continue
            chosen.add(paper['id'])
            limited_count += int(is_limited)
        selected = [p for p in ranked if p['id'] in chosen]
    else:
        selected = ranked[:target]
    limited_count = sum(limited_source(p) for p in selected)
    incomplete = [c for c in coverage if c.get('enabled') is not False and c.get('status') not in ('success', 'empty', 'disabled')]
    statuses = Counter(c.get('status', 'unknown') for c in incomplete)
    quota_shortfall = max(0, min(target, len(ranked)) - len(selected)) if enforce else 0
    reasons = []
    for key, message in (('below_relevance', '篇未达到相关性门槛'), ('background', '篇为较早发表或日期未知的背景资料'),
                         ('unchanged', '篇没有新增或实质更新'), ('merge_pending', '篇尚待确认是否重复'),
                         ('marked_irrelevant', '篇被标记为不相关')):
        if excluded[key]:
            reasons.append(f'{excluded[key]} {message}')
    if quota_shortfall:
        reasons.append(f'其他来源仅有 {len(other)} 篇符合条件；按 arXiv 与 GitHub 合计不超过最终推荐的 50%，本次最多推荐 {len(selected)} 篇')
    if incomplete:
        reasons.append(f'{len(incomplete)} 项来源/查询尚未检索完整，不能据此判断近期论文或项目总量不足')
    elif len(ranked) < target:
        reasons.append('本次已完成的检索范围内，符合条件的近期新增或更新资料不足设定数量')
    if not enforce and limited_count * 2 > len(selected):
        reasons.append('这份旧归档未应用来源比例规则；新生成的汇报将执行 50% 限制')
    return selected, {
        'target': target, 'selected': len(selected), 'deduplicated': len(papers), 'eligible': len(ranked),
        'excluded': dict(excluded), 'shortfall': max(0, target - len(selected)),
        'limited_source_candidates': len(limited), 'other_source_candidates': len(other),
        'limited_source_selected': limited_count, 'other_source_selected': len(selected) - limited_count,
        'limited_source_percent': round(100 * limited_count / len(selected), 1) if selected else 0,
        'max_limited_source_percent': 50, 'source_policy_applied': enforce,
        'source_policy_version': POLICY_VERSION if enforce else None,
        'source_quota_shortfall': quota_shortfall, 'incomplete_queries': len(incomplete),
        'incomplete_statuses': dict(statuses), 'reasons': reasons,
    }


def report_diagnostics(store, report):
    if report.get('selection'):
        return report['selection']
    from .db import decode
    from .preferences import daily_preferences
    with store.connect() as db:
        row = db.execute('SELECT checkpoint FROM jobs WHERE id=?', (report.get('job_id'),)).fetchone()
    if row:
        checkpoint = decode(row['checkpoint'])
        by_id = {p['id']: dict(p) for p in checkpoint.get('papers', [])}
        by_id.update({p['id']: dict(p) for p in report.get('items', [])})
        papers = list(by_id.values())
        for paper in papers:
            if paper.get('event_type') == 'new_paper' and (not paper.get('published') or paper['published'][:10] < checkpoint.get('window_start', '')[:10]):
                paper['event_type'] = 'old_discovered'
        preferences = daily_preferences(checkpoint.get('preferences', {}))
    else:
        papers = report.get('items', [])
        preferences = {'report_limit': max(len(papers), 1)}
    _, result = select_items(papers, preferences, report.get('coverage', []), enforce=False)
    # The actual saved list is authoritative, even if old task records were purged.
    selected = report.get('items', [])
    result.update(selected=len(selected), shortfall=max(0, result['target']-len(selected)),
                  limited_source_selected=sum(limited_source(p) for p in selected),
                  other_source_selected=sum(not limited_source(p) for p in selected))
    result['limited_source_percent'] = round(100*result['limited_source_selected']/len(selected),1) if selected else 0
    result['statistics_complete'] = bool(row and len(papers) >= report.get('summary', {}).get('total', 0))
    return result
