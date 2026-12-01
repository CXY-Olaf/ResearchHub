"""All unit tests isolate model settings from the user's live configuration."""
import pytest
from pathlib import Path
from backend.app import settings


def pytest_configure(config):
    # A fresh clone has no ignored output directories. pytest creates only the
    # basetemp leaf, so create its checked-in parent's ignored child first.
    (Path(__file__).resolve().parent / '.artifacts').mkdir(parents=True, exist_ok=True)


@pytest.fixture(autouse=True)
def isolate_live_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'DATA', tmp_path / 'isolated-config')
    for name in ('LLM_API_KEY', 'OPENAI_API_KEY', 'GITHUB_TOKEN', 'LLM_BASE_URL',
                 'LLM_MODEL', 'ANALYZER_MODE', 'CODEX_MODEL'):
        monkeypatch.delenv(name, raising=False)
