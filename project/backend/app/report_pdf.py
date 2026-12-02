"""Render saved briefing snapshots with trusted LaTeX; never calls a model."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import shutil
import tempfile
import threading

from .documents.render import LATEX_ROOT, compile_pdf
from .documents.templates import DocumentError
from .settings import APP_HOME, config

_registry_lock = threading.Lock()
_busy = {}
_locks = {}


def is_busy(root):
    with _registry_lock:
        return bool(_busy.get(str(Path(root).resolve())))


@contextmanager
def _exporting(store):
    from .desktop_control import pending
    root = str(store.root.resolve())
    with store.connect(True):
        if pending(store.root):
            raise DocumentError('程序正在退出，请重新打开后下载。', 409)
        with _registry_lock:
            _busy[root] = _busy.get(root, 0) + 1
    try:
        yield
    finally:
        with _registry_lock:
            _busy[root] -= 1
            if not _busy[root]:
                del _busy[root]


def render_tex(report, template, taxonomy=None):
    from .briefing_latex import render_tex as render
    return render(report, template, taxonomy)


def export_pdf(store, report_date, revision=None, *, report=None):
    report = report if report is not None else store.report(report_date, revision)
    if report is None:
        raise DocumentError('这份归档已不存在。', 404)
    rid = report['revision_id']
    if not re.fullmatch(r'rev_[A-Za-z0-9_-]+', rid):
        raise DocumentError('归档标识无效。', 422)
    editable = APP_HOME / 'project' / 'backend' / 'latex' / 'brief-report.tex'
    template = (editable if editable.is_file() else LATEX_ROOT / 'brief-report.tex').read_text(encoding='utf-8')
    if template.count('@@BODY@@') != 1:
        raise DocumentError('粗读 PDF 模板需要保留一个 @@BODY@@ 内容位置，请检查模板。', 422)
    from .report_selection import report_diagnostics
    tex = render_tex({**report, 'selection': report_diagnostics(store, report)}, template, config().get('taxonomy'))
    digest = hashlib.sha256(tex.encode('utf-8')).hexdigest()
    root = store.root.resolve()
    key = (str(root), rid)
    with _registry_lock:
        lock, users = _locks.get(key, (threading.Lock(), 0))
        _locks[key] = lock, users + 1
    try:
        with _exporting(store), lock:
            folder = (root / 'reports' / 'history' / report['job_id'] if report.get('report_kind') in ('historical', 'import') else root / 'reports' / report_date[:4] / report_date[5:7] / report_date) / 'revisions' / rid
            target = folder / 'report.pdf'
            fingerprint = folder / 'report.pdf.sha256'
            with store.connect(True) as db:
                if not store.report(report_date, rid, db=db):
                    raise DocumentError('这份归档已被删除。', 404)
                if target.is_file() and fingerprint.is_file() and fingerprint.read_text(encoding='ascii') == digest:
                    data = target.read_bytes()
                    if data.startswith(b'%PDF'):
                        return data
            scratch = root / 'report-tmp'
            scratch.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='pdf-', dir=scratch) as temporary:
                work = Path(temporary)
                (work / 'document.tex').write_text(tex, encoding='utf-8')
                try:
                    pdf = compile_pdf(work, lambda: False)
                    data = pdf.read_bytes()
                except DocumentError as exc:
                    # Preserve local diagnostics without ever re-creating a deleted report.
                    with store.connect(True) as db:
                        if store.report(report_date, rid, db=db):
                            folder.mkdir(parents=True, exist_ok=True)
                            for path in work.glob('*.log'):
                                shutil.copy2(path, folder / ('pdf-' + path.name))
                            shutil.copy2(work / 'document.tex', folder / 'report.tex')
                    log_path = work / 'document.log'
                    too_long = log_path.is_file() and 'Single-page content exceeds readable size' in log_path.read_text(encoding='utf-8', errors='replace')
                    message = ('单页内容过多，无法以可读字号排版；请精简粗读介绍或调整粗读 PDF 模板。' if too_long else
                               '本机排版环境未能完成生成。请到“设置 → 文档模板 → 文件生成检查”查看。')
                    raise DocumentError('粗读 PDF 尚未生成：' + message + '汇报内容已归档。', exc.status_code) from exc
                with store.connect(True) as db:
                    if not store.report(report_date, rid, db=db):
                        raise DocumentError('归档已被删除，已停止保存文件。', 404)
                    folder.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(work / 'document.tex', folder / 'report.tex')
                    target.write_bytes(data)
                    fingerprint.write_text(digest, encoding='ascii')
                return data
    finally:
        with _registry_lock:
            saved_lock, users = _locks[key]
            if users == 1:
                del _locks[key]
            else:
                _locks[key] = saved_lock, users - 1
