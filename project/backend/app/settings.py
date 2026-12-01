from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
NETWORK = json.loads((ROOT / 'config' / 'runtime.json').read_text(encoding='utf-8'))
APP_HOME = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else ROOT
if not getattr(sys, 'frozen', False) and (ROOT / 'workspace.json').is_file():
    layout = json.loads((ROOT / 'workspace.json').read_text(encoding='utf-8'))
    APP_HOME = (ROOT / layout['workspace_root']).resolve()
load_dotenv(APP_HOME / '.env', override=False)
DATA = Path(os.getenv('RESEARCH_DATA_DIR', str(APP_HOME / 'data'))).resolve()
TZ = ZoneInfo('Asia/Shanghai')


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def today() -> str:
    return datetime.now(TZ).date().isoformat()


def config() -> dict:
    result = {}
    for name in ('sources', 'queries', 'taxonomy', 'preferences'):
        path = APP_HOME / 'config' / f'{name}.yaml'
        if not path.exists():
            path = ROOT / 'config' / f'{name}.yaml'
        result[name] = yaml.safe_load(path.read_text(encoding='utf-8')) if path.exists() else {}
    return result


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(dumps(value), encoding='utf-8')
    tmp.replace(path)
