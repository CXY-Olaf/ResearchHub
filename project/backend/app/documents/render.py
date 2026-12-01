"""Only trusted TeX structure is executable; all paper/model text is escaped."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import zipfile

from ..settings import ROOT
from .templates import DocumentError, validate_layout

LATEX_ROOT = ROOT / 'backend' / 'latex'
COLORS = {'blue': '004098', 'green': '176855', 'slate': '354456'}


def escape(value):
    mapping = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}', '$': r'\$', '&': r'\&', '#': r'\#',
               '%': r'\%', '_': r'\_', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(mapping.get(c, c) for c in str(value) if c in '\n\t' or ord(c) >= 32).replace('\r', '')


def engine_status():
    path = shutil.which('xelatex')
    return {'available': bool(path), 'engine': 'XeLaTeX', 'message': '已找到 PDF 排版工具；首次生成还需要本机字体和排版组件可用。' if path else '本机尚未找到 PDF 排版工具。安装 XeLaTeX 后可生成文件。'}


def _parts(text, width=260):
    return [text[i:i + width] for i in range(0, len(text), width)] or ['']


def render_tex(paper, template, outputs, coverage):
    layout = validate_layout(template['layout'])
    slides = template['kind'] == 'slides'
    label = '部分内容' if coverage['completed_chunks'] < coverage['total_chunks'] else '正文提取范围已覆盖'
    title = paper.get('title', '论文文档')
    lines = [r'% Generated from structured, escaped text. No untrusted TeX is executed.']
    if slides:
        lines += [rf'\documentclass[aspectratio={layout["aspect_ratio"]},{layout["font_size"]}pt]{{ctexbeamer}}',
                  r'\IfFileExists{ustcbeamer.sty}{\usepackage[bluetheme]{ustcbeamer}\input{ustctheme.tex}}{\usetheme{Madrid}}',
                  r'\setbeamertemplate{navigation symbols}{}',
                  r'\setbeameroption{hide notes}']
    else:
        lines += [rf'\documentclass[UTF8,{layout["font_size"]}pt,a4paper]{{ctexart}}',
                  r'\usepackage[margin=24mm]{geometry}', r'\usepackage{enumitem}',
                  r'\setlength{\parskip}{0.6em}', r'\setlength{\emergencystretch}{3em}']
    lines += [r'\usepackage{xcolor}', r'\usepackage{hyperref}',
              rf'\definecolor{{themecolor}}{{HTML}}{{{COLORS[layout["accent"]]}}}',
              r'\hypersetup{colorlinks=true,urlcolor=themecolor,linkcolor=themecolor}',
              r'\title{' + escape(title) + '}', r'\author{研究工作台}', r'\date{' + escape(label) + '}', r'\begin{document}']
    if slides:
        lines += [r'\ifdefined\maketitleframe\maketitleframe\else\frame{\titlepage}\fi',
                  r'\setbeamertemplate{footline}[frame number]', r'\begin{frame}{阅读范围与状态}',
                  escape(label) + r'\\', escape(f'已处理 {coverage["completed_chunks"]}/{coverage["total_chunks"]} 块。'),
                  r'\\ 图表未做视觉核验，公式排版可能缺失。',
                  r'\par\tiny ' + escape(paper.get('url', '')), r'\end{frame}']
        if layout['show_outline']:
            headings = list(dict.fromkeys(item['source']['heading'] for item in outputs))
            for start in range(0, len(headings), 6):
                lines += [r'\begin{frame}{汇报提纲}', r'\begin{itemize}',
                          *[r'\item ' + escape(heading[:100]) for heading in headings[start:start + 6]],
                          r'\end{itemize}', r'\end{frame}']
    else:
        lines += [r'\maketitle', r'\noindent\textbf{' + escape(label) + '}',
                  escape(f'处理 {coverage["completed_chunks"]}/{coverage["total_chunks"]} 块；本文不是论文复现记录。'),
                  r'\par 来源：' + escape(paper.get('url', '')),
                  r'\par 图表未做视觉核验；提取的公式可能缺失符号或排版，不以模型补造。']
        if layout['show_outline']:
            lines += [r'\tableofcontents', r'\clearpage']
    for number, item in enumerate(outputs, 1):
        source, result = item['source'], item['result']
        heading = f'{number}. ' + source['heading']
        paragraphs = result['paragraphs']
        if slides:
            for page, text in enumerate(_parts('\n'.join(p['text'] for p in paragraphs), 380), 1):
                lines += [r'\begin{frame}{' + escape(heading[:90]) + '}', r'\small']
                for point in _parts(text, 120):
                    lines += [r'\par\medskip ' + escape(point)]
                lines += [r'\vfill{\tiny 来源：' + escape(source['locator']) + '}',
                          r'\note{' + escape('；'.join(result.get('notes', []))) + '}', r'\end{frame}']
        else:
            lines += [r'\section{' + escape(heading) + '}', r'{\small 来源：' + escape(source['locator']) + '}', '']
            if layout['bilingual'] and template['kind'] == 'translation':
                lines += [r'\subsection*{原文}', escape(source['text']), r'\subsection*{译文}']
            for p in paragraphs:
                lines += [escape(p['text']), r'\par']
            for note in result.get('notes', []):
                lines += [r'\paragraph{补充说明} ' + escape(note)]
    evidence_lines = []
    for item in outputs:
        source = item['source']
        for citation in item['result']['citations']:
            evidence_lines.append(escape(source['locator']) + ': ' + escape(citation['quote']))
    if slides:
        for i in range(0, len(evidence_lines), 3):
            lines += [r'\begin{frame}{来源证据}', r'\scriptsize', r'\par\medskip '.join(evidence_lines[i:i+3]), r'\end{frame}']
    else:
        lines += [r'\section{来源证据索引}', *[line + r'\par' for line in evidence_lines]]
    lines += [r'\end{document}', '']
    return '\n'.join(lines)


def bundle_source(folder: Path, target: Path):
    """Include local theme dependencies so the downloaded source compiles alone."""
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as bundle:
        bundle.write(folder / 'document.tex', 'document.tex')
        for name in ('ustcbeamer.sty', 'ustctheme.tex', 'LICENSE'):
            path = folder / name
            if path.is_file():
                bundle.write(path, name)
        theme = folder / 'theme'
        if theme.is_dir():
            for path in sorted(theme.rglob('*')):
                if path.is_file():
                    bundle.write(path, path.relative_to(folder).as_posix())
        bundle.writestr('README.txt', 'Compile document.tex with XeLaTeX twice.\nKeep the theme directory and .sty files beside document.tex.\n')
    return target


def compile_pdf(folder: Path, cancelled, timeout=90):
    command = shutil.which('xelatex')
    if not command:
        raise DocumentError('未找到 XeLaTeX，文档保留待编译。', 503)
    for name in ('ustcbeamer.sty', 'ustctheme.tex', 'LICENSE'):
        if (LATEX_ROOT / name).is_file():
            shutil.copy2(LATEX_ROOT / name, folder / name)
    if (LATEX_ROOT / 'theme').is_dir():
        shutil.copytree(LATEX_ROOT / 'theme', folder / 'theme', dirs_exist_ok=True)
    environment = {**os.environ, 'openin_any': 'p', 'openout_any': 'p', 'shell_escape': 'f',
                   'MIKTEX_ENABLE_INSTALLER': '0', 'SOURCE_DATE_EPOCH': '0'}
    args = [command, '-no-shell-escape', '-interaction=nonstopmode', '-halt-on-error', '-file-line-error', 'document.tex']
    if 'miktex' in command.lower():
        args.insert(1, '--disable-installer')
    for pass_number in range(2):
        with (folder / f'compile-{pass_number}.log').open('wb') as log:
            process = subprocess.Popen(args, cwd=folder, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    if cancelled():
                        raise InterruptedError('用户取消文档编译。')
                    if time.monotonic() >= deadline:
                        raise DocumentError('XeLaTeX 编译超时，保留待编译状态。', 503)
                    time.sleep(.15)
                if process.returncode:
                    raise DocumentError('XeLaTeX 编译失败；请检查本机宏包、字体与编译日志。', 503)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
    target = folder / 'document.pdf'
    if not target.is_file() or not target.read_bytes().startswith(b'%PDF'):
        raise DocumentError('编译器未产生有效 PDF。', 503)
    log = (folder / 'document.log').read_text(encoding='utf-8', errors='replace') if (folder / 'document.log').exists() else ''
    if 'Overfull \\vbox' in log or 'Missing character:' in log:
        raise DocumentError('排版存在内容溢出或缺字，保留待修复状态。', 503)
    return target
