from __future__ import annotations

import time
import copy
from datetime import datetime, timedelta, timezone

from . import analysis, collectors, prompt_analysis, prompt_templates
from .reports import archive, snapshot_daily_papers, select_daily_papers
from .preferences import daily_preferences
from .settings import atomic_json, config, now
from .research_plan import effective_config, get_plan, run_planning_job
from .db import identities
from .coarse_reading import needs_review


class Cancelled(Exception):
    pass


def run(store, job, owner):
    if job['kind'] == 'planning':
        run_planning_job(store, job, owner)
        return
    if job['kind'] == 'document':
        from .documents import run_document_job
        run_document_job(store, job, owner)
        return
    jid = job['id']
    state = dict(job.get('checkpoint') or {})
    emit = lambda message, data=None: store.emit(jid, message, data)
    user_cancelled = lambda: store.cancelled(jid, owner)
    started = time.monotonic()
    cfg = config()
    cfg['preferences'] = daily_preferences(cfg.get('preferences', {}), store.preferences().get('preferences', {}))
    if 'execution_config' in state:
        frozen = state['execution_config']
        cfg = {**cfg, 'sources': copy.deepcopy(frozen['sources']), 'queries': copy.deepcopy(frozen['queries'])}
        if state.get('research_plan_revision'):
            cfg['preferences']['watch_repositories'] = copy.deepcopy(frozen.get('source_preferences', {}).get('watch_repositories', []))
    else:
        cfg = effective_config(store, cfg)
        state['execution_config'] = copy.deepcopy({key: cfg.get(key, {}) for key in ('sources', 'queries')})
        state['execution_config']['source_preferences'] = {'watch_repositories': copy.deepcopy(cfg.get('preferences', {}).get('watch_repositories', []))}
        state['research_plan'] = get_plan(store, defaults=cfg)
        state['research_plan_revision'] = state['research_plan']['revision']
    preferences = cfg['preferences']
    previous_report = store.report(job['report_date']) if job['kind'] == 'daily' and job.get('request', {}).get('refresh') else None
    if 'incremental' not in state:
        previous_plan = (previous_report or {}).get('manifest', {}).get('research_plan_revision', 0)
        state['incremental'] = bool(previous_report and previous_plan == state.get('research_plan_revision', 0))
    cfg['incremental'] = state['incremental']
    over_budget = lambda: time.monotonic() - started > int(preferences.get('max_job_seconds', 1200))
    cancelled = lambda: user_cancelled() or over_budget()

    def check():
        if over_budget():
            raise TimeoutError('任务耗时预算已到，检查点已保存，可继续重试')
        if user_cancelled():
            raise Cancelled()

    def stage(name):
        check()
        if not store.stage(jid, name, state, owner=owner):
            raise Cancelled()

    def reserved_calls():
        with store.connect() as db:
            return db.execute('SELECT COUNT(*) FROM job_events WHERE job_id=? AND message=?',
                              (jid, '模型调用开始')).fetchone()[0]

    def apply_prompt_stage(feature, candidates):
        previous = next((r for r in state['prompt_runs'] if r['feature'] == feature), None)
        if previous is not None:
            return previous
        check()
        scope = (state.get('research_plan') or {}).get('topics') or []
        batches = [candidates[i:i + prompt_analysis.MAX_PAPERS] for i in range(0, len(candidates), prompt_analysis.MAX_PAPERS)] if feature in ('screen', 'classify') else [candidates]
        results = []
        saved_batches = state.setdefault('prompt_batches', {}).setdefault(feature, {})
        for batch in batches or [[]]:
            check()
            key = ','.join(p['id'] for p in batch)
            result = saved_batches.get(key)
            if result is None:
                remaining = max(0, int(preferences.get('max_model_calls', 2)) - reserved_calls())
                result = prompt_analysis.run_stage(feature, state['prompt_bindings'][feature], batch,
                                                   store.root, remaining, cancelled, emit, scope)
                saved_batches[key] = result
                store.stage(jid, '摘要分析', state, owner=owner)
            results.append(result)
        result = dict(results[0])
        result['items'] = [item for batch in results for item in batch.get('items', [])]
        result['model_calls_actual'] = sum(batch.get('model_calls_actual', 0) for batch in results)
        unfinished = [batch for batch in results if batch['status'] not in ('completed', 'disabled')]
        if unfinished:
            result.update(status='partial' if result['items'] else unfinished[0]['status'], reason=unfinished[0]['reason'])
        result['batches'] = len(results)
        check()
        state['prompt_runs'].append(result)
        emit('模板阶段完成', {'feature': feature, 'status': result['status'],
                             'template': result.get('template'), 'reason': result.get('reason', '')})
        return result

    def persist_suggestions(papers, result):
        by_id = {p['id']: p for p in papers}
        for item in result.get('items', []):
            check()
            paper = by_id.get(item['paper_id'])
            if paper is None:
                continue
            feature = result['feature']
            event = paper.get('event_type', 'unchanged')
            evidence = {'quote': item['quote'], 'source_url': paper.get('url'), 'level': 'abstract_only',
                        'template': result.get('template'), 'context_hash': result.get('context_hash')}
            paper.setdefault('ai_suggestions', {})[feature] = {**item, 'evidence': evidence}
            if feature == 'screen':
                paper['relevance'] = {**paper.get('relevance', {}), 'score': item['score'],
                                      'reason': item['reason'], 'method': 'model_candidate', 'evidence': evidence}
            elif feature == 'classify':
                paper['tags'] = item['tags']
            saved, _ = store.upsert_paper(paper)
            paper.update(saved)
            paper['event_type'] = event

    def summary_reserve():
        return int(job['kind'] == 'daily' and state['prompt_bindings']['synthesize'].get('enabled')
                   and not any(r['feature'] == 'synthesize' for r in state['prompt_runs']))

    def read_one(paper):
        binding = state['prompt_bindings']['deep_read']
        existing = store.paper(paper['id']).get('readings', [])
        cached = next((r for r in existing if r.get('status') == 'completed'
                       and (not r.get('paper_version_id') or r['paper_version_id'] == paper.get('version_id'))
                       and r.get('paper_version') in (paper.get('version'), paper.get('version_id'))
                       and analysis.reading_matches_template(r, binding)), None)
        if cached:
            return {**cached, 'model_calls_actual': 0}
        remaining = max(0, int(preferences.get('max_model_calls', 2)) - reserved_calls() - summary_reserve())
        return analysis.read_paper({**paper, '_reading_call_budget': remaining,
                                    '_prompt_snapshot': binding}, store.root, cancelled, emit)

    def record_reading_stage(results):
        binding = state['prompt_bindings']['deep_read']
        if job['kind'] in ('daily', 'historical'):
            state['prompt_runs'] = [r for r in state['prompt_runs'] if r['feature'] != 'deep_read']
            state['prompt_runs'].append({'feature': 'deep_read', 'status': 'skipped',
                'reason': '每日汇报与历史检索只做摘要粗读，正文精读由用户在论文库选择。',
                'template': analysis.prompt_reference(binding), 'model_calls_actual': 0, 'items': [], 'reading_ids': []})
            return
        completed = [r for r in results if r.get('status') == 'completed']
        failed = [r for r in results if r.get('status') == 'failed']
        status = 'disabled' if not binding.get('enabled') else ('completed' if completed else ('failed' if failed else 'pending'))
        reason = '' if completed else ('重点精读未启用' if status == 'disabled' else
                  (failed[0].get('error', '精读失败') if failed else '未完成新的正文精读；请检查模型、预算和阅读缺口'))
        if binding.get('enabled') and job['kind'] != 'reading' and preferences['deep_read_limit'] == 0:
            status, reason = 'skipped', '本次设置为0篇正文精读，只整理摘要和来源信息。'
        state['prompt_runs'] = [r for r in state['prompt_runs'] if r['feature'] != 'deep_read']
        state['prompt_runs'].append({'feature': 'deep_read', 'status': status, 'reason': reason,
                                    'template': analysis.prompt_reference(binding),
                                    'model_calls_actual': sum(r.get('model_calls_actual', 0) for r in results),
                                    'items': [], 'reading_ids': [r.get('id') for r in results]})

    state.setdefault('preferences', preferences)
    state.setdefault('window_end', job['created_at'])
    days = int(preferences.get('history_days', 90) if job['kind'] == 'historical' else preferences.get('overlap_days', 7))
    state.setdefault('window_start', (datetime.fromisoformat(state['window_end']) - timedelta(days=days)).isoformat())
    checkpoints = store.checkpoint_map()
    plan_prefix = f"plan:{state.get('research_plan_revision')}|" if state.get('research_plan_revision') else ''
    prefix = plan_prefix + ('historical|' if job['kind'] == 'historical' else '')
    cfg['checkpoints'] = {key.removeprefix(prefix): value for key, value in checkpoints.items()
                          if key.startswith(prefix) and (bool(plan_prefix) or not key.startswith('plan:'))
                          and (job['kind'] == 'historical' or not key.removeprefix(prefix).startswith('historical|'))}
    try:
        if 'prompt_bindings' not in state:
            state['prompt_bindings'] = prompt_templates.snapshot_bindings(store)
        if previous_report and previous_report.get('prompt_bindings') != state['prompt_bindings']:
            state['incremental'] = cfg['incremental'] = False
        state.setdefault('prompt_runs', [])
        if job['kind'] == 'reading':
            paper = store.paper(job['paper_id'])
            if not paper or paper.get('in_trash'):
                raise ValueError('论文不存在')
            if state.get('selected_version_id') and state['selected_version_id'] != paper.get('version_id'):
                raise ValueError('这篇论文已有新版本，请在论文库重新选择精读。')
            stage('重点精读')
            if not state.get('reading'):
                result = read_one(paper)
                result['paper_version_id'] = paper.get('version_id')
                result['origin'] = 'manual'
                result['reading_job_id'] = jid
                check()
                state['reading'] = store.save_reading(paper['id'], result)
                record_reading_stage([state['reading']])
                store.stage(jid, '精读结果保存', state, owner=owner)
            result = state['reading']
            store.finish(jid, 'completed' if result.get('status') == 'completed' else 'partial', result.get('error'), {'deep_reads': int(result.get('status') == 'completed')}, owner=owner)
            kinds = job.get('request', {}).get('reading_document_kinds')
            if kinds is None:
                kinds = ['explanation', 'translation', 'slides'] if preferences.get('auto_document_outputs', True) else []
            if result.get('status') == 'completed' and kinds and not store.job(jid)['cancel_requested']:
                try:
                    from .documents.queue import enqueue
                    queued = enqueue(store, job['report_date'], [paper], kinds)
                    emit('精读已完成，所选文档已排队生成', queued)
                except Exception:
                    emit('精读已保存，文档暂未排队；可在文档与下载中补生成')
            return
        if 'collected' not in state:
            stage('增量检索' if state['incremental'] else '检索')
            if state['incremental']:
                emit('增量检查：保留已有日报、精读和文档，仅处理新增或变化资料')
            state['collected'] = collectors.collect(cfg, state['window_start'], state['window_end'], store.root / 'cache', emit, cancelled, historical=job['kind'] == 'historical')
            check()
            store.stage(jid, '检索完成', state, owner=owner)
        collection = state['collected']
        if not state.get('coverage_saved'):
            store.save_coverage(jid, collection.get('coverage', []))
            state['coverage_saved'] = True
        with store.connect() as db:
            excluded = {row['identity'] for row in db.execute('SELECT identity FROM paper_exclusions')}
            purged = {row['paper_id'] for row in db.execute('SELECT paper_id FROM paper_purges')}
        if 'papers' not in state:
            stage('合并与去重')
            merged = {}
            excluded_counts = {}
            for candidate in collection.get('papers', []):
                check()
                if excluded.intersection(identities(candidate)):
                    source = candidate.get('source', 'unknown')
                    excluded_counts[source] = excluded_counts.get(source, 0) + 1
                    continue
                candidate.update(collectors.classify(candidate))
                saved, event_type = store.upsert_paper(candidate, jid, candidate=True)
                saved['event_type'] = event_type
                if not saved.get('in_trash') and (saved['id'] not in merged or event_type != 'unchanged'):
                    merged[saved['id']] = saved
            state['papers'] = list(merged.values())
            state['excluded_by_source'] = excluded_counts
            if excluded_counts:
                skipped = '、'.join(f"{ {'arxiv': 'arXiv', 'github': 'GitHub'}.get(source, source) } {count} 篇" for source, count in sorted(excluded_counts.items()))
                emit(f'已跳过此前永久删除的资料：{skipped}；不会自动重新收录', {'excluded_by_source': excluded_counts, 'excluded_total': sum(excluded_counts.values())})
            emit('去重完成', {'papers': len(state['papers']), 'candidates': len(collection.get('papers', []))})
            store.stage(jid, '相关性筛选', state, owner=owner)
        papers = state['papers'] = [paper for paper in state['papers'] if paper['id'] not in purged]
        changed_papers = [paper for paper in papers if paper.get('event_type') not in ('unchanged', 'merge_pending')]
        changed_ids = {p['id'] for p in changed_papers}
        analysis_papers = [p for p in papers if p['id'] in changed_ids or needs_review(p, state['prompt_bindings'])] if state['incremental'] else papers
        analysis_papers = sorted([p for p in analysis_papers if p.get('relevance', {}).get('score', 0) >= int(preferences.get('min_relevance', 25))], key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True)[:int(preferences.get('report_limit', 25))]
        state['coarse_review_target_ids'] = [p['id'] for p in analysis_papers]
        if state['incremental'] and not analysis_papers and previous_report:
            # No AI or full-text stages are replayed just to check for updates.
            state['prompt_runs'] = copy.deepcopy(previous_report.get('prompt_runs', []))
            for result in state['prompt_runs']:
                result['model_calls_actual'] = 0
                result['reason'] = '未发现新增或变化，复用当天已有分析；未调用模型。'
            state['workflow'] = 'coarse'
            state['readings'] = []
            record_reading_stage([])
            stage('增量检查：保存已有结果')
            report = archive(store, {**job, 'checkpoint': state}, papers, collection.get('coverage', []), state['readings'])
            stage('增量检查完成')
            store.finish(jid, report['status'], counts={**report['summary'], 'incremental_new': 0}, owner=owner)
            return
        stage('相关性筛选')
        screened = apply_prompt_stage('screen', sorted(analysis_papers, key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True))
        persist_suggestions(papers, screened)
        store.stage(jid, '相关性筛选', state, owner=owner)
        stage('交叉分类')
        classification_papers = [p for p in analysis_papers if not state['prompt_bindings']['screen'].get('enabled') or p.get('ai_suggestions', {}).get('screen', {}).get('overview')]
        classified = apply_prompt_stage('classify', sorted(classification_papers, key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True))
        persist_suggestions(papers, classified)
        store.stage(jid, '交叉分类', state, owner=owner)
        # Rules produce evidence-linked candidate tags; human overrides are resolved by Store.paper.
        emit('候选分类完成', {'relevant': sum(p.get('relevance', {}).get('score', 0) > 0 for p in papers)})
        state.setdefault('verified', [])
        stage('来源核验')
        ranked = sorted(analysis_papers, key=lambda p: p.get('relevance', {}).get('score', 0), reverse=True)
        for paper in ranked[:int(preferences.get('verify_limit', 8))]:
            check()
            if paper['id'] in state['verified'] or paper.get('relevance', {}).get('score', 0) <= 0:
                continue
            updates = collectors.verify(paper, store.root / 'cache', cancelled)
            check()
            event_type = paper.get('event_type', 'unchanged')
            saved, changed = store.upsert_paper({**paper, **updates})
            paper.update(saved)
            paper['event_type'] = event_type if event_type != 'unchanged' else changed
            state['verified'].append(paper['id'])
            store.stage(jid, '来源核验', state, owner=owner)
        interpreted = apply_prompt_stage('verify', ranked)
        persist_suggestions(papers, interpreted)
        store.stage(jid, '来源核验', state, owner=owner)
        state['workflow'] = 'coarse'
        state['readings'] = []
        record_reading_stage([])
        check()
        if job['kind'] == 'historical':
            from .report_selection import review_items
            reviewed = review_items(papers, preferences, state['prompt_bindings'])
            state['coarse_reviewed_ids'] = [p['id'] for p in reviewed]
            store.stage(jid, '历史粗读记录保存', state, owner=owner)
            # Historical papers need the same committed report provenance as daily papers.
            report = archive(store, {**job, 'checkpoint': state}, papers, collection.get('coverage', []), [])
            state['historical_indexed'] = len(papers)
            store.stage(jid, '历史索引完成', state, owner=owner)
            incomplete = any(needs_review(p, state['prompt_bindings']) for p in analysis_papers)
            incomplete = incomplete or any(r.get('status') not in ('completed','disabled','skipped') for r in state['prompt_runs'])
            incomplete = incomplete or any(c['status'] not in ('success','empty') for c in collection.get('coverage', []))
            store.finish(jid, 'partial' if incomplete or report['status'] == 'partial' else 'completed', counts={'papers': len(papers), 'reviewed_count': len(reviewed)}, owner=owner)
            return
        stage('生成汇报')
        daily_papers = snapshot_daily_papers(store, {**job, 'checkpoint': state}, papers)
        from .report_selection import review_items
        report_candidates = [p for p in review_items(daily_papers, preferences, state['prompt_bindings'])
                             if p.get('event_type') != 'unchanged']
        apply_prompt_stage('synthesize', report_candidates)
        store.stage(jid, '生成汇报', state, owner=owner)
        # If every primary source failed, retain the diagnostic report but mark incomplete.
        refreshed_job = {**job, 'checkpoint': state}
        report = archive(store, refreshed_job, papers, collection.get('coverage', []), state['readings'])
        stage('归档完成')
        store.finish(jid, report['status'], counts={**report['summary'], **({'incremental_new': len(changed_papers)} if state['incremental'] else {})}, owner=owner)
        # Initial history indexing is a bounded separate job, triggered by the first
        # successful user-generated daily report, never by server startup or a timer.
        arxiv_ok = any(c.get('source', '').lower() == 'arxiv' and c['status'] in ('success', 'empty', 'truncated') for c in collection.get('coverage', []))
        if arxiv_ok and preferences.get('initialize_history', True) and not store.job(jid)['cancel_requested']:
            with store.connect() as db:
                initialized = db.execute("SELECT id FROM jobs WHERE idempotency_key='bootstrap-history-90-v1'").fetchone()
            if not initialized:
                try:
                    store.create_job({'report_date': job['report_date'], 'kind': 'historical', 'paper_id': None,
                                      'refresh': True, 'idempotency_key': 'bootstrap-history-90-v1'})
                except Exception as exc:
                    emit('历史初始化未排队，日报已完成；可手动补检索', {'error': str(exc)[:300]})
    except Cancelled:
        store.finish(jid, 'cancelled', '用户取消，已完成的阶段与缓存保留', owner=owner)
    except Exception as exc:
        if user_cancelled():
            store.finish(jid, 'cancelled', '用户取消，已完成的阶段与缓存保留', owner=owner)
            return
        if over_budget():
            exc = TimeoutError('任务耗时预算已到，已抓取资料与检查点保留，可继续重试')
        emit('任务失败', {'type': type(exc).__name__, 'error': str(exc)[:1500]})
        store.stage(jid, '失败检查点', state, owner=owner)
        store.finish(jid, 'failed', f'{type(exc).__name__}: {str(exc)[:1500]}', owner=owner)
