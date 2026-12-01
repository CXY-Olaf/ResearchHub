# Reproducible Windows one-file build; never includes user data or credentials.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [('frontend/dist', 'frontend/dist'), ('config', 'config'),
         ('backend/migrations', 'backend/migrations'), ('prompts', 'prompts'), ('schemas', 'schemas'),
         ('backend/latex', 'backend/latex'),
         ('docs/USER_MANUAL.md', 'docs')]
datas += collect_data_files('tzdata') + collect_data_files('jsonschema_specifications') + collect_data_files('certifi')
hidden = collect_submodules('backend') + ['uvicorn.logging', 'uvicorn.loops.auto', 'uvicorn.protocols.http.h11_impl',
          'uvicorn.protocols.websockets.websockets_impl', 'uvicorn.lifespan.on', 'sqlalchemy.dialects.sqlite']
a = Analysis(['scripts/desktop.py'], pathex=[SPECPATH], binaries=[], datas=datas, hiddenimports=hidden,
             excludes=['torch', 'tensorflow', 'pandas', 'matplotlib', 'scipy', 'numpy', 'IPython', 'notebook',
                       'PyQt5', 'PySide6', 'pytest', 'debugpy', 'jedi', 'zmq', 'numba', 'traitlets',
                       'paramiko', 'psycopg2', 'pymysql', 'pyodbc', 'oracledb'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='ResearchHub', debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, console=False)
