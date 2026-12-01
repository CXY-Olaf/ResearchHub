"""Single-source user manual, shared by the local server and frozen desktop app."""
from .settings import APP_HOME, ROOT


class ManualUnavailable(RuntimeError):
    pass


def get_manual():
    editable = APP_HOME / 'project' / 'docs' / 'USER_MANUAL.md'
    bundled = ROOT / 'docs' / 'USER_MANUAL.md'
    path = editable if editable.is_file() else bundled
    try:
        text = path.read_text(encoding='utf-8-sig')
    except OSError:
        raise ManualUnavailable('使用手册暂不可用') from None
    return {'title': '使用手册', 'markdown': text}
