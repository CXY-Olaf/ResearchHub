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


def escape(value, *, wrap=True):
    mapping = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}', '$': r'\$', '&': r'\&', '#': r'\#',
               '%': r'\%', '_': r'\_', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}',
               '\ufffd': '〔原文缺字〕'}
    def glyph(c):
        n = ord(c)
        if 0x2300 <= n <= 0x27bf:
            return r'{\researchmarks ' + c + '}'
        if 0x1e00 <= n <= 0x1fff:
            return r'{\researchletters ' + c + '}'
        if 0x370 <= n <= 0x3ff or 0x2070 <= n <= 0x22ff or 0x1d400 <= n <= 0x1d7ff or c in '′″‴':
            return r'{\researchsymbols ' + c + '}'
        return mapping.get(c, c)
    text = str(value).replace('\u00a0', ' ')
    breaks = {i for match in re.finditer(r'[A-Za-z0-9_./:+=-]{35,}', text)
              for i in range(match.start() + 12, match.end(), 12)} if wrap else set()
    return ''.join((r'\allowbreak{}' if i in breaks else '') + glyph(c)
                   for i, c in enumerate(text) if c in '\n\t' or ord(c) >= 32).replace('\r', '')


def engine_status():
    path = shutil.which('xelatex')
    return {'available': bool(path), 'engine': 'XeLaTeX', 'message': '已找到 PDF 排版工具；首次生成还需要本机字体和排版组件可用。' if path else '本机尚未找到 PDF 排版工具。安装 XeLaTeX 后可生成文件。'}


def _parts(text, width=260):
    parts = []
    while len(text) > width:
        boundaries = [m.end() for m in re.finditer(r'[\s。！？；;，,]', text[:width])]
        cut = boundaries[-1] if boundaries and boundaries[-1] >= width // 2 else width
        parts.append(text[:cut]); text = text[cut:]
    return parts + [text] if text or not parts else parts


def _short_title(text, width=48):
    used = 0
    for i, char in enumerate(text):
        used += 2 if ord(char) > 255 else 1
        if used > width: return text[:i].rstrip() + '…'
    return text


def render_tex(paper, template, outputs, coverage, narrative=None, catalog=None):
    layout = validate_layout(template['layout'])
    slides = template['kind'] == 'slides'
    label = '部分内容' if coverage['completed_chunks'] < coverage['total_chunks'] else '正文提取范围已覆盖'
    if narrative is not None: label = '论文汇报' if slides else '中文精读'
    elif template['kind'] == 'translation': label = '中文译文'
    title = paper.get('title', '论文文档')
    authors = [a if isinstance(a, str) else a.get('name', '') for a in paper.get('authors', [])]
    byline = '、'.join(authors[:2]) + (' 等' if len(authors) > 2 else '')
    def section_title(item):
        generated = str(item['result'].get('title') or '').strip()
        return generated if template['kind'] != 'translation' and generated else item['source']['heading']
    def source_label(source):
        pages = list(dict.fromkeys(re.findall(r'(?:PDF physical page|Page|PDF\s*第)\s*(\d+)', source['locator'], re.I)))
        if pages:
            return f'原文第 {pages[0]} 页' if len(pages) == 1 else f'原文第 {pages[0]}–{pages[-1]} 页'
        return source['locator'] + ' / ' + source['heading']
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
              r'\usepackage{tabularx}', r'\usepackage{tikz}', r'\usetikzlibrary{positioning,arrows.meta}',
              r'\IfFontExistsTF{Cambria Math}{\newfontfamily\researchsymbols{Cambria Math}}{\newfontfamily\researchsymbols{Latin Modern Math}}',
              r'\IfFontExistsTF{Segoe UI Symbol}{\newfontfamily\researchmarks{Segoe UI Symbol}}{\IfFontExistsTF{DejaVu Sans}{\newfontfamily\researchmarks{DejaVu Sans}}{\let\researchmarks\researchsymbols}}',
              r'\IfFontExistsTF{Segoe UI}{\newfontfamily\researchletters{Segoe UI}}{\IfFontExistsTF{DejaVu Serif}{\newfontfamily\researchletters{DejaVu Serif}}{\let\researchletters\researchsymbols}}',
              rf'\definecolor{{themecolor}}{{HTML}}{{{COLORS[layout["accent"]]}}}',
              r'\hypersetup{colorlinks=true,urlcolor=themecolor,linkcolor=themecolor}',
              r'\title{' + escape(title) + '}', r'\author{' + escape(byline or '研究工作台') + '}', r'\date{' + escape(label) + '}', r'\begin{document}']
    if narrative is not None:
        from .narrative_render import render
        return '\n'.join(lines + render(narrative, catalog, paper, slides, layout['show_outline']) + [r'\end{document}', ''])
    if slides:
        lines += [r'\ifdefined\maketitleframe\maketitleframe\else\frame{\titlepage}\fi',
                  r'\setbeamertemplate{footline}[frame number]', r'\begin{frame}{阅读范围与状态}',
                  escape(label) + r'\\', escape(f'已处理 {coverage["completed_chunks"]}/{coverage["total_chunks"]} 块。'),
                  r'\\ 图表未做视觉核验，公式排版可能缺失。',
                  r'\par\tiny ' + escape(paper.get('url', '')), r'\end{frame}']
        if layout['show_outline']:
            headings = list(dict.fromkeys(section_title(item) for item in outputs))
            for start in range(0, len(headings), 6):
                lines += [r'\begin{frame}{汇报提纲}', r'\begin{itemize}',
                          *[r'\item ' + escape(heading[:100]) for heading in headings[start:start + 6]],
                          r'\end{itemize}', r'\end{frame}']
    else:
        lines += [r'\maketitle', r'\par 来源：' + escape(paper.get('url', ''))]
        if template['kind'] == 'translation':
            lines += [r'\par\small 原文页码见正文标记；图形与复杂公式以原论文为准。', r'\clearpage']
        else:
            lines += [r'\noindent\textbf{' + escape(label) + '}', escape(f'处理 {coverage["completed_chunks"]}/{coverage["total_chunks"]} 块。')]
        if layout['show_outline']:
            lines += [r'\tableofcontents', r'\clearpage']
        if template['kind'] == 'translation': lines += [r'\section{论文中文译文}']
    for number, item in enumerate(outputs, 1):
        source, result = item['source'], item['result']
        heading = f'{number}. ' + section_title(item)
        paragraphs = result['paragraphs']
        if slides:
            for page, text in enumerate(_parts('\n'.join(p['text'] for p in paragraphs), 380), 1):
                lines += [r'\begin{frame}[allowframebreaks]{' + escape(_short_title(heading)) + '}', r'\small']
                for point in _parts(text, 120):
                    lines += [r'\par\medskip ' + escape(point)]
                lines += [r'\vfill{\tiny 来源：' + escape(source_label(source)) + '}',
                          r'\note{' + escape('；'.join(result.get('notes', []))) + '}', r'\end{frame}']
        else:
            if template['kind'] != 'translation': lines += [r'\section{' + escape(heading) + '}']
            lines += [r'{\small\color{gray} ' + escape(source_label(source)) + '}', '']
            if layout['bilingual'] and template['kind'] == 'translation':
                lines += [r'\subsection*{原文}', escape(source['text']), r'\subsection*{译文}']
            for p in paragraphs:
                lines += [escape(p['text']), r'\par']
            if template['kind'] != 'translation':
                for note in result.get('notes', []): lines += [r'\paragraph{补充说明} ' + escape(note)]
    evidence_lines = []
    for item in outputs:
        source = item['source']
        for citation in item['result']['citations']:
            evidence_lines.append(escape(source_label(source)) + ': ' + escape(citation['quote']))
    if slides:
        for i in range(0, len(evidence_lines), 3):
            lines += [r'\begin{frame}[allowframebreaks]{来源证据}', r'\scriptsize', r'\par\medskip '.join(evidence_lines[i:i+3]), r'\end{frame}']
    elif template['kind'] != 'translation':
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


def compile_pdf(folder: Path, cancelled, timeout=90, runtime_root=None):
    from .latex_runtime import (runtime_directory, profile_directory, compiler_lock,
                                portable_environment, prepare_portable, needs_portable, run_tool)
    command = shutil.which('xelatex')
    if not command:
        raise DocumentError('未找到 XeLaTeX，文档保留待编译。', 503)
    folder = Path(folder).resolve()
    for name in ('ustcbeamer.sty', 'ustctheme.tex', 'LICENSE'):
        if (LATEX_ROOT / name).is_file():
            shutil.copy2(LATEX_ROOT / name, folder / name)
    if (LATEX_ROOT / 'theme').is_dir():
        shutil.copytree(LATEX_ROOT / 'theme', folder / 'theme', dirs_exist_ok=True)
    environment = {**os.environ, 'openin_any': 'p', 'openout_any': 'p', 'shell_escape': 'f',
                   'MIKTEX_ENABLE_INSTALLER': '0', 'SOURCE_DATE_EPOCH': '0'}
    miktex = 'miktex' in command.lower()
    runtime = runtime_directory(folder, runtime_root)
    profile = profile_directory(command, runtime)
    deadline = time.monotonic() + max(1, timeout)
    base_args = ['-no-shell-escape', '-interaction=nonstopmode', '-halt-on-error', '-file-line-error']
    def passes(env, portable=False):
        args = [command]
        if miktex:
            args += ['--disable-installer']
        if portable:
            args += ['--miktex-disable-maintenance', '--miktex-disable-diagnose', '-no-pdf',
                     '--undump=runtime.fmt']
        args += base_args + ['document.tex']
        for number in range(2):
            log_path = folder / f'compile-{number}.log'
            code = run_tool(args, folder, env, log_path, cancelled, deadline)
            if code:
                return log_path
        if portable:
            converter = str(Path(command).parent / ('miktex-dvipdfmx.exe' if os.name == 'nt' else 'miktex-dvipdfmx'))
            code = run_tool([converter, '--miktex-disable-installer', '--miktex-disable-maintenance',
                             '--miktex-disable-diagnose', '-q', '-E', '-o', 'document.pdf', 'document.xdv'],
                            folder, env, folder / 'compile-pdf.log', cancelled, deadline)
            if code:
                return folder / 'compile-pdf.log'
        return None
    with compiler_lock(profile, cancelled, deadline):
        hint = profile / 'portable-required'
        failure = None
        if not (miktex and hint.is_file()):
            failure = passes(environment)
        if miktex and (hint.is_file() or (failure and needs_portable(failure.read_text(encoding='utf-8', errors='replace')))):
            if failure:
                shutil.copy2(failure, folder / 'compile-user-setup.log')
            local_env = portable_environment(command, profile, environment)
            prepare_portable(command, profile, local_env, cancelled, deadline)
            hint.write_text('Normal MiKTeX user setup was unavailable; use this isolated profile.\n', encoding='utf-8')
            # MiKTeX 24 mis-decodes Unicode in --undump's absolute argument.
            # A temporary local hardlink supplies an ASCII filename without a
            # per-document 20MB format copy or a global drive/path mutation.
            local_format = folder / 'runtime.fmt'
            local_format.unlink(missing_ok=True)
            shared_format = profile / 'data' / 'miktex' / 'data' / 'le' / 'xetex' / 'xelatex.fmt'
            try:
                try:
                    os.link(shared_format, local_format)
                except OSError:
                    shutil.copy2(shared_format, local_format)
                failure = passes(local_env, portable=True)
            finally:
                local_format.unlink(missing_ok=True)
        if failure:
            raise DocumentError('XeLaTeX 编译失败；请检查本机宏包、字体与编译日志。', 503)
    target = folder / 'document.pdf'
    if not target.is_file() or not target.read_bytes().startswith(b'%PDF'):
        raise DocumentError('编译器未产生有效 PDF。', 503)
    log = (folder / 'document.log').read_text(encoding='utf-8', errors='replace') if (folder / 'document.log').exists() else ''
    if 'Overfull \\vbox' in log or 'Missing character:' in log:
        raise DocumentError('排版存在内容溢出或缺字，保留待修复状态。', 503)
    return target
