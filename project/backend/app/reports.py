from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from .db import decode
from .settings import atomic_json, dumps, now
from .preferences import daily_preferences


def select_daily_papers(papers, preferences):
    from .report_selection import select_items
    return select_items(papers, daily_preferences(preferences))[0]


def safe_text(value):
    return str(value or '').replace('\r', ' ').replace('\n', ' ').replace('[', '(').replace(']', ')')


def render(report: dict) -> str:
    s = report['summary']
    coarse = report.get('reading_mode') == 'coarse'
    detailed = report.get('reviewed_items', report['items']) if coarse else report['items']
    overview = (f"新增论文 {s['new_papers']} 篇；实质更新 {s['updates']} 项；粗读记录 {len(detailed)} 篇，优先推荐 {len(report['items'])} 篇。" if coarse else
                f"新增论文 {s['new_papers']} 篇；实质更新 {s['updates']} 项；完成精读 {s['deep_reads']} 篇；待精读 {s['deferred']} 篇。")
    lines = [f"# {'上传论文粗读' if report.get('report_kind') == 'import' else '历史回查粗读汇报' if report.get('report_kind') == 'historical' else '研究日报'} · {report['report_date']}", '',
             f"版本 `{report['revision_id']}` · 生成于 {report['created_at']} · 状态：{report['status']}", '',
             '## 今日概览', '',
             overview, '',
             '这是本次实际检索范围内的资料日报，不代表穷尽全网。摘要分类为候选判断，未知能力保留未知。', '',
             '## 值得关注的发现', '']
    lines += ['- ' + h for h in report['highlights']] or ['本次没有发现符合筛选条件的新增内容。']
    if report.get('ai_summary', {}).get('items'):
        lines += ['', '### 摘要级综合依据', '']
        by_id = {p['id']: p for p in detailed}
        for item in report['ai_summary']['items']:
            paper = by_id.get(item['paper_id'], {})
            lines += [f"- [{safe_text(paper.get('title', item['paper_id']))}]({paper.get('url', '')})：{safe_text(item['text'])}",
                      f"  原文摘要摘录：{safe_text(item['quote'])}"]
    lines += ['', '## 本轮粗读记录' if coarse else '## 重点论文', '']
    for index, p in enumerate(detailed):
        if not coarse and index == report.get('featured_count', 8):
            lines += ['## 其他相关条目（按推荐顺序）', '']
        tags = p.get('tags', {})
        lines += [f"### {safe_text(p['title'])}", '',
                  f"[原文]({p.get('url', '')}) · {safe_text(p.get('venue_status', 'unknown'))} · 阅读等级：{p.get('reading_level', 'abstract_screened')}", '',
                  f"事件：{p.get('event_type', 'background')}；首次发表：{p.get('published', '未知')}；最新修订：{p.get('updated', '未知')}。", '',
                  f"候选领域：{', '.join(tags.get('domain', [])) or '待分类'}；任务：{', '.join(tags.get('task', [])) or '待分类'}；方法：{', '.join(tags.get('method', [])) or '待分类'}。", '',
                  str(p.get('relevance', {}).get('reason', '待核验相关性')), '',
                  '**原文摘要（未经模型精读）**', '', str(p.get('abstract') or '来源未提供摘要。'), '',
                  f"固定论文快照：`{p.get('version_id', '')}`；资源状态：{safe_text(dumps(p.get('resources', {})))}", '']
        note = p.get('ai_suggestions', {}).get('verify', {})
        if note.get('text'):
            lines += ['**AI 证据解读与疑点（待核验）**', '', safe_text(note['text']), '',
                      '摘要依据：' + safe_text(note.get('quote', '')), '']
    lines += ['## 新代码、新权重与重要修订', '']
    updates = [p for p in report['items'] if p.get('event_type') not in ('new_paper', 'old_discovered', 'unchanged')]
    lines += [f"- {safe_text(p['title'])}：{p.get('event_type')}（见对应来源证据）" for p in updates] or ['本次没有已核验的实质更新。']
    lines += ['', '## 按需精读' if coarse else '## 当日精读', '']
    if coarse:
        lines += ['本日报保存摘要粗读。请在论文库主动选择正文精读，成功后再生成解读、译文和汇报演示稿。', '']
    elif not report['readings']:
        lines += ['尚无完成的全文精读。论文库可提交追加精读；模型未配置时保留待处理状态。', '']
    for reading in report['readings']:
        lines += [f"### 分析 `{reading['id']}`", '', reading.get('markdown', ''), '',
                  '阅读覆盖：' + dumps(reading.get('coverage', {})), '',
                  '阅读缺口：' + '；'.join(reading.get('gaps', [])), '', '证据索引：', '']
        for e in reading.get('evidence', []):
            lines.append(f"- `{e['id']}` [{safe_text(e.get('locator', '来源'))}]({e.get('source_url', '')})：{e.get('excerpt', '')}")
    lines += ['', '## 资料库索引', '', f"本次处理 {s['total']} 篇去重资料；完整元数据和候选分类保存在论文库。", '',
              '## 待验证的研究问题', '', '仅在实际完成精读且有可追溯依据后提出实验建议；本报告不补写无来源的研究结论。', '',
              '## 检索覆盖与缺口', '']
    for c in report['coverage']:
        lines.append(f"- **{safe_text(c.get('source'))} / {safe_text(c.get('query'))}**：{c['status']}；命中 {c.get('count', 0)}；窗口 {c.get('window_start', '')} 至 {c.get('window_end', '')}；{safe_text(c.get('error', ''))}")
    if report.get('prompt_runs'):
        lines += ['', '## 本次模板执行', '']
        for run in report['prompt_runs']:
            template = run.get('template') or {}
            lines.append(f"- {run['feature']}：{run['status']}；模板 {safe_text(template.get('name'))} v{template.get('version', '')}；{safe_text(run.get('reason'))}")
    lines += ['', *('- ' + gap for gap in report['gaps']), '',
              f"任务：`{report['job_id']}`。原始材料、来源检查和固定版本见配套 manifest.json。", '']
    return '\n'.join(lines)


def snapshot_daily_papers(store, job, papers):
    """Use the same cumulative, dated inputs for synthesis and the archive."""
    daily = {}
    with store.connect() as db:
        previous_jobs = db.execute("SELECT checkpoint FROM jobs j JOIN reports r ON r.job_id=j.id WHERE j.report_date=? AND j.kind='daily' AND j.status IN ('completed','partial') AND j.id<>? ORDER BY j.created_at", (job['report_date'], job['id'])).fetchall()
        trashed = {r['paper_id'] for r in db.execute('SELECT paper_id FROM paper_trash UNION SELECT paper_id FROM paper_purges').fetchall()}
    def add_paper(p):
        p = dict(p)
        previous = daily.get(p['id'])
        if previous and p.get('event_type') == 'unchanged':
            p['event_type'] = previous.get('event_type', 'unchanged')
        daily[p['id']] = p
    for prior in previous_jobs:
        for p in decode(prior['checkpoint']).get('papers', []):
            add_paper(p)
    for p in papers:
        add_paper(p)
    papers = list(daily.values())
    cutoff = job['checkpoint'].get('window_start', '')
    for p in papers:
        if p.get('event_type') == 'new_paper' and (not p.get('published') or p['published'][:10] < cutoff[:10]):
            p['event_type'] = 'old_discovered'
    return [p for p in papers if p['id'] not in trashed]


def archive(store, job, papers, coverage, readings):
    historical = job.get('kind') in ('historical', 'import')
    with store.connect() as db:
        if db.execute('SELECT 1 FROM deleted_report_revisions WHERE job_id=?', (job['id'],)).fetchone():
            raise RuntimeError('该任务的归档已由用户删除，请创建新任务。')
        old = db.execute('SELECT payload FROM reports WHERE job_id=?', (job['id'],)).fetchone()
        previous_reports = [] if historical else db.execute("SELECT r.payload FROM reports r JOIN jobs j ON j.id=r.job_id WHERE r.report_date=? AND j.kind='daily' ORDER BY r.created_at", (job['report_date'],)).fetchall()
        purged = {row['paper_id'] for row in db.execute('SELECT paper_id FROM paper_purges')}
    if old:
        report = decode(old['payload'])
        materialize_committed(store, report)
        return report
    processed_this_run = len(papers)
    if not historical:
        papers = snapshot_daily_papers(store, job, papers)
    else:
        papers = [p for p in papers if p['id'] not in purged and not p.get('in_trash')]
    previous_readings = {}
    for prior in previous_reports:
        for reading in decode(prior['payload']).get('readings', []):
            previous_readings[reading['id']] = reading
    for reading in readings:
        previous_readings[reading['id']] = reading
    readings = [reading for reading in previous_readings.values() if reading.get('paper_id') not in purged]
    rid = 'rev_' + job['id'].removeprefix('job_')
    preference = daily_preferences(job['checkpoint'].get('preferences', {}))
    if job.get('kind') == 'import':
        preference = {**preference, 'min_relevance': 0}
    relevant = [p for p in papers if p.get('relevance', {}).get('score', 0) >= int(preference.get('min_relevance', 25)) and p.get('annotation', {}).get('reading_status') != 'irrelevant']
    relevant.sort(key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True)
    limit = int(preference.get('report_limit', 23))
    from .report_selection import select_items
    coarse = job['checkpoint'].get('workflow') == 'coarse'
    bindings = job['checkpoint'].get('prompt_bindings', {})
    from .coarse_reading import needs_review, pending_reason
    eligible_reviews = [p for p in papers if not needs_review(p, bindings)] if coarse else papers
    selected, selection = select_items(eligible_reviews, preference, coverage, enforce=coarse)
    from .report_selection import review_items
    reviewed = review_items(papers, preference, bindings) if coarse else list(selected)
    if historical:
        selected = list(reviewed)
        selection.update(selected=len(selected), reviewed_count=len(reviewed), source_policy_applied=False,
                         source_quota_shortfall=0, reasons=[])
    selected_ids = {p['id'] for p in selected}
    reviewed = selected + [p for p in reviewed if p['id'] not in selected_ids]
    selection['reviewed_count'] = len(reviewed)
    reading_order = {p['id']: index for index, p in enumerate(selected[:preference['deep_read_limit']])}
    by_paper = {reading.get('paper_id'): reading for reading in readings if reading.get('paper_id') in reading_order}
    readings = sorted(by_paper.values(), key=lambda reading: reading_order[reading['paper_id']])
    if coarse:
        readings = []
    backgrounds = [p for p in reviewed if p.get('event_type') == 'old_discovered']
    if backgrounds:
        gaps_background = f'首次发现 {len(backgrounds)} 篇窗口外或发表日期未知的背景资料，已纳入本轮粗读记录和论文库；未计入今日新论文。'
    else:
        gaps_background = ''
    completed = [r for r in readings if r.get('status') == 'completed']
    failures = [c for c in coverage if c['status'] not in ('success', 'empty')]
    prompt_runs = job['checkpoint'].get('prompt_runs', [])
    prompt_bindings = job['checkpoint'].get('prompt_bindings', {})
    optional_gaps = [r for r in prompt_runs if r['feature'] != 'deep_read' and r.get('status') not in ('completed', 'disabled')]
    ai_summary = next((r for r in prompt_runs if r['feature'] == 'synthesize' and r['status'] == 'completed'), {'items': []})
    summary = {'new_papers': sum(p.get('event_type') == 'new_paper' for p in relevant),
               'updates': sum(p.get('event_type') not in ('new_paper', 'old_discovered', 'unchanged', 'merge_pending') for p in relevant),
               'deep_reads': len(completed), 'deferred': max(0, len(relevant) - len(completed)), 'total': len(papers), 'processed_this_run': processed_this_run,
               'reviewed_count': len(reviewed)}
    gaps = ['规则分类仅依据已抓取摘要，等待人工或全文分析确认。']
    target_ids = set(job['checkpoint'].get('coarse_review_target_ids', [p['id'] for p in relevant]))
    review_targets = [p for p in papers if p['id'] in target_ids]
    review_gap = pending_reason(review_targets, bindings) if coarse else ''
    if review_gap:
        gaps.append(review_gap)
    selection['pending_review_count'] = sum(needs_review(p, bindings) for p in review_targets) if coarse else 0
    if gaps_background:
        gaps.append(gaps_background)
    if failures:
        gaps.append(f'{len(failures)} 个来源/查询失败、未配置或结果截断，不能据此断言没有论文。')
    if not completed and not coarse:
        gaps.append('本次未完成模型全文精读，未生成伪造中文分析。')
    gaps += [r.get('error') for r in readings if r.get('error')]
    gaps += [f"{r['feature']} 模板阶段 {r['status']}：{r.get('reason', '')}" for r in optional_gaps]
    if len(relevant) > limit:
        gaps.append(f'本轮最多选择 {limit} 篇进行粗读；未完成粗读的候选不会自动进入论文库。')
    report = {'schema_version': '1.0', 'id': rid, 'report_date': job['report_date'], 'revision_id': rid,
              'reading_mode': 'coarse' if coarse else 'legacy',
              'status': 'partial' if failures or optional_gaps or review_gap else 'completed', 'created_at': now(), 'job_id': job['id'],
              'summary': summary, 'selection': selection, 'highlights': [], 'items': selected, 'featured_count': min(int(preference.get('highlight_limit', 8)), 8, len(selected)), 'readings': completed,
              'coverage': coverage, 'gaps': list(dict.fromkeys(gaps)),
              'prompt_bindings': prompt_bindings, 'prompt_runs': prompt_runs, 'ai_summary': ai_summary,
              'research_plan': job['checkpoint'].get('research_plan')}
    if coarse:
        report.update(reviewed_items=reviewed, reviewed_count=len(reviewed))
    if historical:
        report.update(report_kind=job['kind'], history_days=preference.get('history_days', 90),
                      window_start=job['checkpoint'].get('window_start'), window_end=job['checkpoint'].get('window_end'))
    for p in selected[:5]:
        report['highlights'].append(f"{safe_text(p['title'])}：{p.get('event_type')}。{p.get('relevance', {}).get('reason', '')}")
    if not selected:
        report['highlights'] = ([f'已完成 {len(reviewed)} 篇粗读；本次没有符合日期与来源比例要求的优先推荐。'] if reviewed else
                                [review_gap or '本次没有符合条件且完成粗读的论文；请结合来源覆盖与缺口查看原因。'])
    report['manifest'] = {'schema_version': '1.0', 'report_date': job['report_date'], 'revision_id': rid,
                          'research_plan_revision': job['checkpoint'].get('research_plan_revision', 0),
                          'job_id': job['id'], 'created_at': report['created_at'],
                          'papers': [{'paper_id': p['id'], 'version_id': p['version_id'], 'content_hash': p['content_hash'], 'source_url': p.get('url'), 'evidence_ids': [e.get('id') for e in p.get('evidence', [])]} for p in (reviewed if coarse else selected)],
                          'analyses': [{'analysis_id': r['id'], 'paper_id': r.get('paper_id'), 'content_hash': r.get('content_hash')} for r in completed],
                          'prompt_templates': [{key: value.get(key) for key in ('feature', 'template_id', 'version', 'name', 'content_hash', 'enabled')} for value in prompt_bindings.values()],
                          'analysis_templates': [{'analysis_id': r['id'], 'prompt_template': r.get('prompt_template')} for r in completed],
                          'coverage_sha256': hashlib.sha256(dumps(coverage).encode()).hexdigest()}
    report['markdown'] = render(report)
    # Commit the immutable DB revision first. If filesystem materialization is interrupted,
    # retry and startup reconciliation reproduce exactly the committed revision.
    with store.connect(True) as db:
        if job.get('owner') is not None:
            row = db.execute('SELECT owner,cancel_requested FROM jobs WHERE id=?', (job['id'],)).fetchone()
            if not row or row['owner'] != job['owner'] or row['cancel_requested']:
                raise RuntimeError('归档前任务所有权已丢失或用户取消')
        db.execute('INSERT OR IGNORE INTO reports VALUES(?,?,?,?,?,?)', (rid, job['report_date'], rid, job['id'], dumps(report), report['created_at']))
        if coarse and reviewed:
            store.admit_papers([p['id'] for p in reviewed], job['id'], owner=job.get('owner'), db=db)
    materialize_committed(store, report)
    return report


def materialize(root: Path, report: dict, update_latest=True):
    date = report['report_date']
    folder = root / 'reports' / 'history' / report['job_id'] if report.get('report_kind') in ('historical', 'import') else root / 'reports' / date[:4] / date[5:7] / date
    revision = folder / 'revisions' / report['revision_id']
    revision.mkdir(parents=True, exist_ok=True)
    for target in ((revision, folder) if update_latest else (revision,)):
        atomic_json(target / 'report.json', report)
        atomic_json(target / 'manifest.json', report['manifest'])
        tmp = target / 'report.md.tmp'
        tmp.write_text(report['markdown'], encoding='utf-8')
        tmp.replace(target / 'report.md')


def materialize_committed(store, report):
    with store.connect(True) as db:
        if not db.execute('SELECT 1 FROM reports WHERE revision_id=?', (report['revision_id'],)).fetchone():
            return
        latest = store.report(report['report_date'], db=db)
        materialize(store.root, report, update_latest=bool(latest and latest['revision_id'] == report['revision_id']))


def cleanup_deleted_reports(store, db):
    root = (store.root / 'reports').resolve()
    rows = db.execute('SELECT report_date,revision_id,job_id FROM deleted_report_revisions').fetchall()
    dates = set()
    for row in rows:
        day, rid = row['report_date'], row['revision_id']
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or not re.fullmatch(r'rev_[A-Za-z0-9_-]+', rid):
            continue
        folder = (root / day[:4] / day[5:7] / day).resolve()
        target = (folder / 'revisions' / rid).resolve()
        if not target.is_relative_to(root) or target == root:
            raise OSError('Invalid report cleanup path')
        if target.exists():
            shutil.rmtree(target)
        history = (root / 'history' / row['job_id']).resolve()
        if history.is_relative_to(root / 'history') and history != root / 'history' and history.exists():
            shutil.rmtree(history)
        dates.add(day)
    for day in dates:
        folder = (root / day[:4] / day[5:7] / day).resolve()
        latest = store.report(day, db=db)
        if latest:
            materialize(store.root, latest)
        elif not db.execute('SELECT 1 FROM reports WHERE report_date=?', (day,)).fetchone() and folder.exists() and folder.is_relative_to(root) and folder != root:
            shutil.rmtree(folder)


def reconcile(store):
    with store.connect(True) as db:
        cleanup_deleted_reports(store, db)
    with store.connect() as db:
        reports = [decode(r['payload']) for r in db.execute('SELECT payload FROM reports ORDER BY created_at').fetchall()]
    for report in reports:
        materialize_committed(store, report)
