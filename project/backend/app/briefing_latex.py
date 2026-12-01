"""One cover, one contents page, and one escaped article card per paper."""
import math
import re
import unicodedata
from urllib.parse import urlsplit

from .documents.render import escape


def month(value):
    match = re.match(r'^(\d{4})(?:[-/](\d{2}))?', str(value or ''))
    if not match:
        return '未公开'
    if match[2] and 1 <= int(match[2]) <= 12:
        return match[1] + '-' + match[2]
    return match[1] + '（月份未公开）'


def safe_http(value):
    value = str(value or '').strip()
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in ('http', 'https') and parsed.hostname and not re.search(r'[\s\\{}\x00-\x1f]', value) and not parsed.username else ''
    except ValueError:
        return ''


def link(url):
    # Insert break opportunities in visible text only; the actual URL is exact.
    text = ''.join(escape(char) + (r'\allowbreak{}' if char in '/._?&=-' or i % 18 == 17 else '') for i, char in enumerate(url))
    return r'\href{' + escape(url) + r'}{\texttt{' + text + '}}'


def strings(value):
    if isinstance(value, str):
        value = re.split(r'[,;；，\n]', value)
    return list(dict.fromkeys(str(x).strip() for x in value if isinstance(x, str) and x.strip())) if isinstance(value, list) else []


def keywords(paper, report):
    provided = strings(paper.get('keywords'))
    if provided:
        return '关键词', provided[:10]
    suggested = strings(paper.get('ai_suggestions', {}).get('screen', {}).get('keywords'))
    if suggested:
        return '摘要关键词（AI 提取）', suggested[:8]
    text = (str(paper.get('title', '')) + ' ' + str(paper.get('abstract', ''))).casefold()
    matched = []
    plan = report.get('research_plan') or {}
    for topic in plan.get('topics', []):
        for term in strings(topic.get('keywords')):
            if term.casefold() in text and term not in matched:
                matched.append(term)
    return '命中检索关键词', matched[:8]


def repositories(paper):
    found = {}
    resource = paper.get('resources', {}).get('code', {})
    if isinstance(resource, dict):
        url = safe_http(resource.get('url') or resource.get('source_url'))
        if url and resource.get('status') in ('available', 'partial'):
            found[url] = '代码资源（已检查文件）'
    for repo in paper.get('repositories', []):
        if not isinstance(repo, dict) or repo.get('fork') or repo.get('relation') in ('fork', 'resource_collection'):
            continue
        url = safe_http(repo.get('url'))
        if url and url not in found:
            found[url] = '关联代码仓库（作者身份待核验）'
    for match in re.finditer(r'https?://(?:www\.)?(?:github\.com|gitlab\.com)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', str(paper.get('abstract') or ''), re.IGNORECASE):
        url = safe_http(match[0].rstrip('.'))
        if url and url not in found:
            found[url] = '摘要中的代码链接（待核验）'
    return list(found.items())[:3]


def venue(paper):
    name = paper.get('venue')
    if not name:
        return '未确认会议或期刊'
    state = {'published': '已出版', 'officially_accepted': '已核验录用', 'author_claimed_accepted': '作者自述录用，待核验'}.get(paper.get('venue_status'), '录用状态待核验')
    year = str(paper.get('venue_year') or '')
    return ' '.join(x for x in (str(name), year) if x) + ' · ' + state


def _title(paper):
    return str(paper.get('title_zh') or paper.get('title') or '未提供标题')


def _contents_title(title, limit):
    used = 0
    for index, char in enumerate(title):
        used += 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1
        if used > limit:
            return title[:index].rstrip() + '…'
    return title


def render_tex(report, template, taxonomy=None):
    taxonomy = taxonomy or {}
    papers = report.get('items') or []
    summary = report.get('summary') or {}
    selection = report.get('selection') or {}
    summaries = {item.get('paper_id'): item.get('text') for item in report.get('ai_summary', {}).get('items', [])}
    body = [r'\thispagestyle{empty}', r'\vspace*{24mm}', r'{\large\color{briefaccent} ResearchHub · 研究工作台}\par',
            r'\vspace{15mm}', r'{\Huge\bfseries 每日粗读汇报}\par', r'\vspace{8mm}',
            r'{\Large ' + escape(report['report_date']) + r'}\par', r'\vspace{12mm}',
            escape(f"推荐阅读 {len(papers)} 篇 · 新增 {summary.get('new_papers', 0)} 篇 · 更新 {summary.get('updates', 0)} 项") + r'\par',
            r'\vfill', r'\textbf{本次收集说明}\par']
    if selection.get('target'):
        body.append(escape(f"计划最多 {selection['target']} 篇，实际推荐 {len(papers)} 篇。") + r'\par')
    visible_reasons = selection.get('reasons', [])[:4]
    for reason in visible_reasons:
        body.append(r'{\small ' + escape(reason) + r'}\par')
    incomplete = sum(c.get('status') not in ('success', 'empty', 'disabled') for c in report.get('coverage', []))
    if incomplete and not any('未检索完整' in str(reason) for reason in visible_reasons):
        body.append(escape(f'{incomplete} 项来源/查询未检索完整，不能据此判断全网论文数量。') + r'\par')
    body += [r'{\small 本汇报根据已收集的来源摘要整理；未知信息保留为未公开或待核验。}', r'\clearpage',
             r'{\LARGE\bfseries 目录}\par\bigskip', r'\begin{BriefFit}{contents}', r'\fontsize{10}{13}\selectfont']
    if papers:
        columns = 1 if len(papers) <= 18 else 2 if len(papers) <= 60 else 3
        per_column = math.ceil(len(papers)/columns)
        width = (1-(columns-1)*.035)/columns
        title_limit = 74 if columns == 1 else 38 if columns == 2 else 22
        for column in range(columns):
            if column:
                body.append(r'\hfill')
            body.append(r'\begin{minipage}[t]{' + f'{width:.3f}' + r'\textwidth}\vspace{0pt}')
            for index in range(column*per_column, min((column+1)*per_column, len(papers))):
                title = _title(papers[index])
                short = _contents_title(title, title_limit)
                body += [r'\noindent\parbox[t]{\dimexpr\linewidth-24pt\relax}{\raggedright\strut\hyperref[brief:' + str(index+1) + ']{' + escape(f'{index+1:02d}  {short}') + r'}\strut}\hfill\makebox[20pt][r]{\pageref{brief:' + str(index+1) + r'}}\par\smallskip']
            body.append(r'\end{minipage}')
    else:
        body.append('本次没有符合筛选与来源比例要求的推荐论文。')
    body += [r'\end{BriefFit}']
    for index, paper in enumerate(papers, 1):
        body += [r'\clearpage', r'\phantomsection\label{brief:' + str(index) + '}', r'\begin{BriefFit}{paper-' + str(index) + '}',
                 r'\fontsize{10.5}{14.5}\selectfont', r'{\small\color{briefaccent}' + escape(f'{index:02d} / {len(papers):02d} · 论文粗读') + r'}\par',
                 r'{\Large\bfseries ' + escape(_title(paper)) + r'}\par']
        if paper.get('title_zh') and paper.get('title') != paper.get('title_zh'):
            body.append(r'{\small ' + escape(paper.get('title', '')) + r'}\par')
        authors = [a.get('name', '') if isinstance(a, dict) else str(a) for a in paper.get('authors', [])]
        body += [r'{\small ' + escape('、'.join(authors[:6]) + (' 等' if len(authors)>6 else '') or '作者未公开') + r'}\par',
                 r'\medskip\hrule\medskip']
        submitted = paper.get('submitted_at') or paper.get('submission_date')
        submission_label = '投稿年月（arXiv）' if paper.get('submission_source') == 'arxiv' else '投稿年月'
        body += [r'\textbf{' + submission_label + '：}' + escape(month(submitted)) + r'\quad\textbf{发表年月：}' + escape(month(paper.get('published') or paper.get('published_raw'))) + r'\par',
                 r'\textbf{会议 / 期刊：}' + escape(venue(paper)) + r'\par',
                 r'\textbf{资料来源：}' + escape(paper.get('source') or '未提供') + r'\par']
        overview = summaries.get(paper.get('id')) or paper.get('ai_suggestions', {}).get('screen', {}).get('overview')
        if overview:
            body += [r'\medskip\textbf{粗读介绍}\par', escape(overview) + r'\par']
        body += [r'\medskip\textbf{原文摘要}\par', escape(paper.get('abstract') or '来源未提供摘要。') + r'\par']
        keyword_label, terms = keywords(paper, report)
        body += [r'\medskip\textbf{' + keyword_label + '：}' + escape('；'.join(terms) or '来源未提供') + r'\par']
        for axis, label in (('domain', '领域'), ('task', '任务'), ('method', '方法')):
            names = {tag['id']: tag.get('name', tag['id']) for tag in taxonomy.get(axis, [])}
            tags = [names.get(tag, tag) for tag in paper.get('tags', {}).get(axis, [])]
            body += [r'{\small\textbf{' + label + '标签：}' + escape('、'.join(tags) or '待分类') + r'}\par']
        source_url = safe_http(paper.get('url'))
        body += [r'\medskip{\small\textbf{来源网址：}' + (link(source_url) if source_url else '未提供') + r'}\par']
        repos = repositories(paper)
        if repos:
            for url, label in repos:
                body.append(r'{\small\textbf{' + label + '：}' + link(url) + r'}\par')
        else:
            body.append(r'{\small\textbf{代码网址：}未收集到可核验链接}\par')
        body.append(r'\end{BriefFit}')
    return template.replace('@@BODY@@', '\n'.join(body))
