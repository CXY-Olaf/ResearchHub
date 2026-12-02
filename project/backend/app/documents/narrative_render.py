"""Trusted LaTeX layouts for a coherent paper report or a claim-led talk."""
import copy
import re

from .render import escape, _short_title


def page_label(locator):
    pages = list(dict.fromkeys(re.findall(r'(?:PDF physical page|Page|PDF\s*第)\s*(\d+)', locator, re.I)))
    if pages: return f'原文第 {pages[0]} 页' if len(pages) == 1 else f'原文第 {pages[0]}–{pages[-1]} 页'
    return locator[:90]


def render(plan, catalog, paper, slides, show_outline):
    numbers = {item['id']: str(i) for i, item in enumerate(catalog, 1)}
    used = set()
    def refs(ids):
        used.update(ids)
        return ' '.join(r'\hyperref[ev:' + numbers[eid] + ']{[' + numbers[eid] + ']}' for eid in dict.fromkeys(ids))
    def claim_text(claim):
        prefix = {'interpretation': r'\textbf{解读：}', 'proposal': r'\textbf{建议：}'}.get(claim['type'], '')
        return prefix + escape(claim['text']) + (' ' + refs(claim['evidence_ids']) if claim['evidence_ids'] else '')
    lines = []
    if slides:
        lines += [r'\ifdefined\maketitleframe\maketitleframe\else\frame{\titlepage}\fi', r'\setbeamertemplate{footline}[frame number]']
        if show_outline:
            lines += [r'\begin{frame}{这次汇报回答什么}', r'\begin{enumerate}',
                      *[r'\item ' + item for item in ['论文解决什么问题，为什么现有方法不够？', '核心机制如何运作，证据支持哪些结论？', '在哪些条件下有效，如何验证和继续推进？']],
                      r'\end{enumerate}', r'\end{frame}']
    else:
        lines += [r'\maketitle', r'\begin{center}' + escape(paper.get('venue') or '') + ' ' + escape(paper.get('published') or '') + r'\end{center}', r'\clearpage']
        if show_outline: lines += [r'\tableofcontents', r'\clearpage']
    sections = []
    for original in plan['sections']:
        section = copy.deepcopy(original)
        table = section.get('table')
        if table:
            limit = 3 if slides else 4
            for offset in range(0, len(table['rows']), limit):
                part = copy.deepcopy(section)
                part['table']['rows'] = table['rows'][offset:offset+limit]
                if offset:
                    part.update(title=section['title']+'（续）', claims=[], flow=[])
                sections.append(part)
        else: sections.append(section)
    for section in sections:
        if slides:
            lines += [r'\begin{frame}[allowframebreaks]{' + escape(_short_title(section['title'])) + '}', r'\small']
            if section['claims']: lines += [r'\begin{itemize}', *[r'\item ' + claim_text(claim) for claim in section['claims']], r'\end{itemize}']
        else:
            lines += [r'\section{' + escape(section['title']) + '}']
            lines += [claim_text(claim) + r'\par' for claim in section['claims']]
        flow = section.get('flow', [])
        if flow:
            width = min(3.2, 12 / max(len(flow), 3) - .4)
            lines += [r'\begin{center}\begin{tikzpicture}[node distance=3mm, every node/.style={draw=themecolor,rounded corners=2pt,fill=themecolor!5,align=center,inner sep=4pt,text width=' + str(width) + r'cm,font=\scriptsize}]']
            for i, step in enumerate(flow):
                at = f',right=of step{i-1}' if i else ''
                detail = _short_title(step['detail'], 48) if slides else step['detail']
                lines.append(r'\node[' + at.lstrip(',') + '] (step' + str(i) + ') {' + r'\textbf{' + escape(step['label']) + r'}\\' + escape(detail) + '};')
                if i: lines.append(r'\draw[-{Latex},thick,themecolor] (step' + str(i-1) + '.east) -- (step' + str(i) + '.west);')
            lines += [r'\end{tikzpicture}\end{center}', r'{\scriptsize 依据：' + refs([eid for step in flow for eid in step['evidence_ids']]) + '}']
        table = section.get('table')
        if table:
            columns = len(table['columns'])
            lines += [r'\par\medskip{\scriptsize' if slides else r'\par\medskip{\small',
                      r'\begin{tabularx}{\linewidth}{' + '|'.join([r'>{\raggedright\arraybackslash}X'] * columns) + '}', r'\hline',
                      ' & '.join(r'\textbf{' + escape(_short_title(cell, 28) if slides else cell) + '}' for cell in table['columns']) + r'\\\hline']
            for row in table['rows']:
                cells = [escape(_short_title(cell, 70) if slides else cell) for cell in row['cells']]
                cells[-1] += ' ' + refs(row['evidence_ids'])
                lines.append(' & '.join(cells) + r'\\\hline')
            lines += [r'\end{tabularx}}\par\medskip']
        if slides:
            lines += [r'\note{' + escape(section.get('speaker_notes', '')) + '}', r'\end{frame}']
    if plan['gaps']:
        lines += [r'\begin{frame}[allowframebreaks]{阅读边界}' if slides else r'\section{阅读边界}', r'\begin{itemize}',
                  *[r'\item ' + escape(gap) for gap in plan['gaps']], r'\end{itemize}']
        if slides: lines.append(r'\end{frame}')
    entries = [item for item in catalog if item['id'] in used]
    if slides:
        # Speaker slides cite pages, while exact quotations stay in the source manifest.
        lines += [r'\appendix']
        for offset in range(0, len(entries), 12):
            lines += [r'\begin{frame}[allowframebreaks]{来源索引}', r'\scriptsize', r'\begin{itemize}']
            for item in entries[offset:offset+12]:
                n = numbers[item['id']]
                lines.append(r'\item \phantomsection\label{ev:' + n + '}[' + n + '] ' + escape(page_label(item['locator'])))
            lines += [r'\end{itemize}', r'\end{frame}']
    else:
        lines += [r'\section{关键证据与原文位置}', r'\begin{description}[style=nextline]']
        for item in entries:
            n = numbers[item['id']]
            lines.append(r'\item[{[' + n + r']}]\phantomsection\label{ev:' + n + '} ' + escape(page_label(item['locator'])) + r'\quad ' + escape(item['quote']))
        lines += [r'\end{description}']
    return lines
