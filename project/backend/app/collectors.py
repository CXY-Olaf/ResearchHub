"""Real, bounded scholarly-source collectors. No generated paper records.

Only allowlisted HTTPS origins are fetched, including after redirects. Raw public
responses are cached separately; tokens never enter cache files or request keys.
The SQLite rate gate serializes arXiv connections across local worker processes.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import socket
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from xml.etree import ElementTree as ET

import httpx
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
HOSTS = {
    "export.arxiv.org", "arxiv.org", "www.arxiv.org", "api.github.com",
    "github.com", "raw.githubusercontent.com", "huggingface.co",
    "openaccess.thecvf.com", "www.ecva.net", "ecva.net",
    "proceedings.mlr.press", "proceedings.neurips.cc", "papers.nips.cc",
    "aclanthology.org", "ojs.aaai.org", "api2.openreview.net", "openreview.net",
}
UA = "StreamingResearchHub/0.1 (personal local scholarly research)"
ATOM = {"a": "http://www.w3.org/2005/Atom", "ar": "http://arxiv.org/schemas/atom", "o": "http://a9.com/-/spec/opensearch/1.1/"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _date(value: str) -> datetime:
    value = str(value or "").replace("Z", "+00:00")
    try:
        result = datetime.fromisoformat(value)
        return result.replace(tzinfo=timezone.utc) if not result.tzinfo else result.astimezone(timezone.utc)
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)


def _clean(value: str) -> str:
    return " ".join(str(value or "").split())


def _atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(value, encoding="utf-8")
    tmp.replace(path)


@lru_cache(maxsize=64)
def _public_dns(host: str) -> None:
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("Blocked source resolving to a private or non-global IP")


def _safe_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("Blocked non-allowlisted HTTPS source")
    _public_dns(parsed.hostname)
    return url


def _cancel(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise InterruptedError("任务已取消")


def _wait(seconds: float, cancelled: Callable[[], bool]) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _cancel(cancelled)
        time.sleep(min(0.2, max(0, end - time.monotonic())))


@contextmanager
def _rate_gate(cache_dir: Path, group: str, interval: float, cancelled: Callable[[], bool]):
    """Hold the arXiv gate until the connection has closed: single connection."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cache_dir / "source_rate_limits.sqlite", timeout=60)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS rate_gate (name TEXT PRIMARY KEY, finished REAL NOT NULL)")
        while True:
            _cancel(cancelled)
            try:
                conn.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError:
                _wait(.25, cancelled)
        last = conn.execute("SELECT finished FROM rate_gate WHERE name=?", (group,)).fetchone()
        if last:
            _wait(max(0, interval - (time.time() - last[0])), cancelled)
        try:
            yield
        finally:
            conn.execute("INSERT INTO rate_gate(name,finished) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET finished=excluded.finished", (group, time.time()))
            conn.commit()
    finally:
        conn.close()


class SourceHTTP:
    def __init__(self, cache_dir: Path, preferences: dict | None = None, cancelled=lambda: False):
        self.cache_dir = Path(cache_dir)
        self.raw_dir = self.cache_dir / "http"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.preferences = preferences or {}
        self.cancelled = cancelled
        self.timeout = min(60, max(5, float(self.preferences.get("http_timeout", 25))))
        self.limit = min(64, max(1, float(self.preferences.get("max_response_mb", 32)))) * 1024 * 1024
        self.last = {}

    @staticmethod
    def _validate_body(text: str, url: str) -> None:
        if "Verifying your browser" in text[:20000] or "Please complete the verification above" in text[:20000]:
            raise PermissionError("Source returned a browser verification challenge; authenticated access may be required")
        if urlparse(url).hostname in ("api2.openreview.net", "api.github.com") and not text.lstrip().startswith(("{", "[")):
            raise ValueError("Expected an API JSON response, received HTML or another content type")

    def get(self, url: str, params: dict | None = None, ttl: float = 21600, headers: dict | None = None) -> tuple[str, dict]:
        _cancel(self.cancelled)
        url = _safe_url(url)
        request_url = str(httpx.URL(url, params=params)) if params else url
        key = hashlib.sha256(request_url.encode()).hexdigest()
        body_file, meta_file = self.raw_dir / f"{key}.txt", self.raw_dir / f"{key}.json"
        old = {}
        if meta_file.exists() and body_file.exists():
            try:
                old = json.loads(meta_file.read_text(encoding="utf-8"))
                if time.time() - old.get("fetched_epoch", 0) < ttl:
                    cached_text = body_file.read_text(encoding="utf-8")
                    self._validate_body(cached_text, request_url)
                    return cached_text, {**old, "cached": True, "raw_path": str(body_file)}
            except (ValueError, OSError):
                old = {}
        req_headers = {"User-Agent": UA, "Accept": "application/json, application/atom+xml, text/html;q=0.9", **(headers or {})}
        if old.get("etag"):
            req_headers["If-None-Match"] = old["etag"]
        if old.get("last_modified"):
            req_headers["If-Modified-Since"] = old["last_modified"]
        host = urlparse(url).hostname
        arxiv = host in ("export.arxiv.org", "arxiv.org", "www.arxiv.org")
        group = "arxiv" if arxiv else "github_search" if host == "api.github.com" and "/search/" in url else host
        interval = 3.1 if arxiv else 6.1 if group == "github_search" else .15
        backoff_file = self.cache_dir / "backoffs" / (hashlib.sha256(str(group).encode()).hexdigest() + ".json")
        if backoff_file.exists():
            try:
                backoff = json.loads(backoff_file.read_text(encoding="utf-8"))
                if backoff.get("until_epoch", 0) > time.time():
                    raise PermissionError(f"Shared source backoff active until {backoff['until']}; no new network request issued")
            except (json.JSONDecodeError, KeyError):
                pass
        tries = min(2, max(1, int(self.preferences.get("http_retries", 1)) + 1))
        for attempt in range(tries):
            _cancel(self.cancelled)
            try:
                with _rate_gate(self.cache_dir, group, interval, self.cancelled):
                    with httpx.Client(timeout=self.timeout, follow_redirects=False) as client:
                        current = request_url
                        for _ in range(5):
                            _safe_url(current)
                            with client.stream("GET", current, headers=req_headers) as response:
                                if response.status_code in (301, 302, 303, 307, 308):
                                    target = _safe_url(urljoin(current, response.headers.get("location", "")))
                                    if urlparse(target).hostname != urlparse(current).hostname:
                                        req_headers.pop("Authorization", None)
                                    current = target
                                    continue
                                if response.status_code == 304 and body_file.exists():
                                    meta = {**old, "checked_at": now(), "fetched_epoch": time.time(), "cached": True, "raw_path": str(body_file)}
                                    _atomic_text(meta_file, json.dumps(meta, ensure_ascii=False, indent=2))
                                    return body_file.read_text(encoding="utf-8"), meta
                                if response.status_code in (401, 403, 429):
                                    retry = response.headers.get("Retry-After") or response.headers.get("X-RateLimit-Reset")
                                    if response.status_code == 429 or response.headers.get("Retry-After") or response.headers.get("X-RateLimit-Remaining") == "0":
                                        until_epoch = time.time() + 60
                                        if response.headers.get("Retry-After"):
                                            try:
                                                until_epoch = time.time() + float(response.headers["Retry-After"])
                                            except ValueError:
                                                try:
                                                    until_epoch = parsedate_to_datetime(response.headers["Retry-After"]).timestamp()
                                                except (TypeError, ValueError):
                                                    pass
                                        elif response.headers.get("X-RateLimit-Reset", "").isdigit():
                                            until_epoch = float(response.headers["X-RateLimit-Reset"])
                                        _atomic_text(backoff_file, json.dumps({"until_epoch": until_epoch, "until": datetime.fromtimestamp(until_epoch, timezone.utc).isoformat()}))
                                    raise PermissionError(f"HTTP {response.status_code}; retry_after_or_reset={retry or 'unknown'}")
                                response.raise_for_status()
                                if int(response.headers.get("content-length", "0") or 0) > self.limit:
                                    raise ValueError("Response exceeds configured size budget")
                                chunks, size = [], 0
                                for chunk in response.iter_bytes():
                                    _cancel(self.cancelled)
                                    size += len(chunk)
                                    if size > self.limit:
                                        raise ValueError("Response exceeds configured size budget")
                                    chunks.append(chunk)
                                text = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
                                self._validate_body(text, current)
                                meta = {"url": request_url, "final_url": current, "status_code": response.status_code, "checked_at": now(), "fetched_epoch": time.time(), "etag": response.headers.get("etag"), "last_modified": response.headers.get("last-modified"), "sha256": hashlib.sha256(text.encode()).hexdigest(), "raw_path": str(body_file), "cached": False, "rate_remaining": response.headers.get("x-ratelimit-remaining"), "content_type": response.headers.get("content-type"), "bytes": size}
                                _atomic_text(body_file, text)
                                _atomic_text(meta_file, json.dumps(meta, ensure_ascii=False, indent=2))
                                return text, meta
                        raise ValueError("Too many redirects")
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt + 1 >= tries:
                    raise exc
                _wait(1.5 * (attempt + 1), self.cancelled)
        raise RuntimeError("Unreachable HTTP result")


def _config(config: dict | None = None) -> dict:
    config = dict(config or {})
    for name in ("sources", "queries", "taxonomy", "preferences"):
        if name not in config:
            path = ROOT / "config" / f"{name}.yaml"
            config[name] = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    return config


def _evidence(url: str, locator: str, excerpt: str, claim: str, source_type: str = "abstract", version: str | int | None = None) -> dict:
    ident = hashlib.sha256(f"{url}|{locator}|{excerpt}|{claim}".encode()).hexdigest()[:24]
    return {"id": f"ev_{ident}", "source_url": url, "source_type": source_type, "locator": locator, "excerpt": excerpt[:800], "claim": claim, "verified": True, "retrieved_at": now(), "version": version}


@lru_cache(maxsize=1)
def _taxonomy() -> dict:
    return yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))


def classify(paper: dict) -> dict:
    taxonomy = _taxonomy()
    raw_text = _clean(f"{paper.get('title', '')} {paper.get('abstract', '')}")
    text = raw_text.lower()
    tags = {"domain": [], "task": [], "method": []}
    evidence = []
    url = paper.get("url", "")
    modality_text = re.sub(r"\b(?:no|without)\s+(?:speech|audio|voice|video|visual)(?:\s+\w+){0,2}", "", text)
    audio = bool(re.search(r"\b(audio|speech|spoken|voice|listening)\b", modality_text))
    video = bool(re.search(r"\b(video|visual|vision|camera|audiovisual|audio-visual)\b", modality_text))
    streaming = bool(re.search(r"streaming|real.time|continuous|online |full.duplex|simultaneous", text))
    generic_bad = bool(re.search(r"network video transmission|video transmission|gpu memory|memory allocator|memory bandwidth|video codec|video coding|video stitching", text))
    for axis in tags:
        for tag in taxonomy.get(axis, []):
            if not tag.get("aliases") or (axis == "method" and tag.get("parent") == "decision_principle"):
                continue
            hits = [term for term in tag["aliases"] if re.search(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])", text)]
            if not hits:
                continue
            if tag["id"] == "audiovisual_streaming" and not (audio and video and streaming):
                continue
            if tag["id"] == "speech_streaming" and not audio:
                continue
            if tag["id"] == "transferable_methods" and generic_bad:
                continue
            tags[axis].append(tag["id"])
            term = hits[0]
            index = text.find(term.lower())
            quote = raw_text[max(0, index - 90):index + len(term) + 150]
            ev = _evidence(url, "title/abstract keyword match", quote, f"候选分类 {axis}:{tag['id']}")
            evidence.append({"axis": axis, "tag_id": tag["id"], "evidence_id": ev["id"], "reason": f"标题或摘要明确出现 {term}；待正文确认", "status": "candidate", "classifier_version": f"rules-{taxonomy.get('version', '1.0')}", "evidence": ev})
    # Both modalities and continuity must be independently present; Omni is insufficient.
    if audio and video and streaming and "audiovisual_streaming" not in tags["domain"]:
        tags["domain"].append("audiovisual_streaming")
        ev = _evidence(url, "title/abstract", raw_text[:600], "摘要同时涉及音频、视觉与持续/实时处理；候选视听流式分类")
        evidence.append({"axis": "domain", "tag_id": "audiovisual_streaming", "evidence_id": ev["id"], "reason": "视听与持续处理在摘要中同时出现，尚待正文确认", "status": "candidate", "classifier_version": f"rules-{taxonomy.get('version', '1.0')}", "evidence": ev})
    score = min(100, 18 * len(tags["domain"]) + 5 * len(tags["task"]) + 3 * len(tags["method"]) + (20 if streaming and (audio or video) else 0))
    if generic_bad and not any(tag in tags["domain"] for tag in ("speech_streaming", "audiovisual_streaming", "interactive_agent")):
        score = min(score, 10)
    if not tags["domain"]:
        score = min(score, 15)
    names = {t["id"]: t["name"] for t in taxonomy.get("domain", [])}
    reason = "摘要候选关联：" + "、".join(names.get(t, t) for t in tags["domain"]) if tags["domain"] else "未发现足够明确的流式交互或可迁移机制证据；需人工核验。"
    if "transferable_methods" in tags["domain"]:
        reason += "。迁移假设：可用于持续视听输入的状态保留或计算预算控制；尚未验证部署条件。"
    capabilities = {"duplex": "unknown", "runtime_av_only": "unknown", "input_modalities": [], "output_modalities": [], "continuous_input": "unknown", "streaming_output": "unknown", "receives_during_output": "unknown", "modifies_response": "unknown", "proactivity": "unknown", "runtime_requirements": [], "training_supervision": [], "mechanism_location": "unknown", "end_to_end_trained": "unknown"}
    # Metadata can express claims, but it cannot establish demonstrated capabilities.
    if re.search(r"full.duplex", text):
        capabilities["duplex_claim"] = "audio_visual" if audio and video else "audio_only" if audio else "unknown"
        capabilities["duplex_status"] = "claimed"
    if streaming and (audio or video):
        capabilities["continuous_input"] = "claimed"
        capabilities["evidence_basis"] = "title/abstract; not fulltext_verified"
    return {"tags": tags, "relevance": {"score": score, "reason": reason, "components": {"problem_relevance": score, "transferability": "candidate" if "transferable_methods" in tags["domain"] else "unknown", "evidence_sufficiency": "abstract_only", "new_value": "unknown", "openness": "unknown", "reading_cost": "unknown"}, "basis": "explainable keyword rules, not paper quality"}, "capabilities": capabilities, "tag_evidence": evidence, "reading_level": "abstract_screened" if paper.get("abstract") else "metadata_only"}


def _coverage(source: str, query: str, since: str, until: str, **extra) -> dict:
    return {"source": source, "query": query, "status": "empty", "checked_at": now(), "window_start": since, "window_end": until, "count": 0, "error": None, "next_cursor": None, "records": [], "enabled": True, "configured": True, **extra}


def _failure(coverage: dict, exc: Exception) -> dict:
    return {**coverage, "status": "blocked" if isinstance(exc, PermissionError) else "failed", "error": f"{type(exc).__name__}: {str(exc)[:350]}", "checked_at": now()}


def _query_window(config: dict, source: str, query: str, since: str, until: str) -> tuple[dict, str, str]:
    checkpoint = config.get("checkpoints", {}).get(f"{source}|{query}", {})
    if checkpoint.get("next_cursor") is not None:
        return checkpoint, checkpoint.get("window_start", since), checkpoint.get("window_end", until)
    if config.get('incremental') and checkpoint.get('watermark'):
        # A same-day check only revisits a one-day overlap for indexing delays.
        # Failed/new sources have no watermark and retain the full search window.
        start = max(_date(since), _date(checkpoint['watermark']) - timedelta(days=1))
        return checkpoint, start.isoformat(), until
    if checkpoint.get("watermark"):
        overlap = max(7, int(config["preferences"].get("overlap_days", 7)))
        start = min(_date(since), _date(checkpoint["watermark"]) - timedelta(days=overlap))
        return checkpoint, start.isoformat(), until
    return checkpoint, since, until


def _parse_arxiv(text: str, meta: dict, query: str) -> tuple[list[dict], int]:
    root = ET.fromstring(text)
    if root.tag != "{http://www.w3.org/2005/Atom}feed":
        raise ValueError("arXiv returned a non-Atom response")
    papers = []
    for entry in root.findall("a:entry", ATOM):
        raw_id = entry.findtext("a:id", "", ATOM)
        if "/api/errors" in raw_id:
            raise ValueError(entry.findtext("a:summary", "arXiv API query error", ATOM))
        arxiv_id = raw_id.rsplit("/abs/", 1)[-1]
        match = re.match(r"(.+?)(?:v(\d+))?$", arxiv_id)
        base_id, version = match.group(1), int(match.group(2) or 1)
        links = [link.attrib for link in entry.findall("a:link", ATOM)]
        pdf_url = next((l.get("href") for l in links if l.get("title") == "pdf"), f"https://arxiv.org/pdf/{arxiv_id}")
        paper = {"title": _clean(entry.findtext("a:title", "", ATOM)), "authors": [_clean(a.findtext("a:name", "", ATOM)) for a in entry.findall("a:author", ATOM)], "abstract": _clean(entry.findtext("a:summary", "", ATOM)), "published": entry.findtext("a:published", "", ATOM), "submitted_at": entry.findtext("a:published", "", ATOM), "submission_source": "arxiv", "updated": entry.findtext("a:updated", "", ATOM), "url": f"https://arxiv.org/abs/{arxiv_id}", "pdf_url": pdf_url.replace("http://", "https://"), "arxiv_id": base_id, "version": version, "doi": entry.findtext("ar:doi", None, ATOM), "venue": None, "venue_status": "arxiv_preprint", "track": None, "source": "arxiv", "source_ids": {"arxiv": base_id}, "categories": [c.attrib.get("term") for c in entry.findall("a:category", ATOM)], "journal_reference": entry.findtext("ar:journal_ref", None, ATOM), "comment": entry.findtext("ar:comment", None, ATOM), "query_ids": [query], "retrieved_at": meta["checked_at"], "source_record": meta, "resources": {}}
        # A journal_ref/comment is an author claim, not official conference evidence.
        if paper["journal_reference"]:
            paper["author_venue_claim"] = paper["journal_reference"]
        paper["evidence"] = [_evidence(paper["url"], "arXiv Atom entry: summary", paper["abstract"][:700], "作者提交的论文摘要与版本元信息", "arxiv_metadata", version)]
        papers.append(paper)
    total = int(root.findtext("o:totalResults", str(len(papers)), ATOM))
    return papers, total


def _collect_arxiv(config: dict, since: str, until: str, http: SourceHTTP, emit, cancelled) -> tuple[list, list]:
    cfg, prefs = config["sources"].get("arxiv", {}), config["preferences"]
    if not cfg.get("enabled", True):
        return [], [_coverage("arxiv", "all", since, until, status="unconfigured", enabled=False, error="来源已禁用")]
    page_size = min(100, max(1, int(prefs.get("arxiv_page_size", 20))))
    max_pages = min(20, max(1, int(prefs.get("arxiv_max_pages", 2))))
    max_candidates = int(prefs.get("max_candidates", 200))
    papers, coverage = [], []
    checkpoints = config.get("checkpoints", {})
    for cluster in config["queries"].get("clusters", []):
        _cancel(cancelled)
        query_id = cluster["id"]
        checkpoint, qsince, quntil = _query_window(config, "arxiv", query_id, since, until)
        start = int(checkpoint.get("next_cursor") or 0)
        cov = _coverage("arxiv", query_id, qsince, quntil)
        if len(papers) >= max_candidates:
            coverage.append({**cov, "status": "truncated", "next_cursor": start, "error": "候选预算已用完，查询进入待续队列"})
            continue
        categories = " OR ".join(f"cat:{c}" for c in cfg.get("categories", []))
        # lastUpdatedDate captures revised papers; original dates remain separate.
        date_filter = f"lastUpdatedDate:[{_date(qsince).strftime('%Y%m%d%H%M')} TO {_date(quntil).strftime('%Y%m%d%H%M')}]"
        search_query = f"({cluster['arxiv']}) AND {date_filter}"
        if categories:
            search_query += f" AND ({categories})"
        try:
            count, total = 0, 0
            for page in range(max_pages):
                _cancel(cancelled)
                request_size = min(page_size, max_candidates - len(papers))
                if request_size <= 0:
                    cov["next_cursor"] = start + count
                    break
                text, meta = http.get(cfg.get("url", "https://export.arxiv.org/api/query"), {"search_query": search_query, "start": start + count, "max_results": request_size, "sortBy": "lastUpdatedDate", "sortOrder": "descending"})
                batch, total = _parse_arxiv(text, meta, query_id)
                cov["records"].append({"raw_path": meta["raw_path"], "url": meta["url"], "sha256": meta["sha256"], "cached": meta["cached"]})
                papers.extend(batch)
                count += len(batch)
                emit(f"arXiv · {cluster.get('name', query_id)}：已接收 {count} 条", {"source": "arxiv", "query": query_id, "count": count, "total_results": total, "page": page + 1})
                if start + count >= total or not batch:
                    break
                cov["next_cursor"] = start + count
            cov.update(count=count, total_results=total, checked_at=now())
            cov["status"] = "truncated" if start + count < total else "success" if count else "empty"
            cov["next_cursor"] = start + count if cov["status"] == "truncated" else None
            if cov["status"] == "truncated":
                cov["error"] = "已达分页或候选预算；剩余结果保留待续游标"
        except InterruptedError:
            raise
        except Exception as exc:
            cov = _failure(cov, exc)
            emit(f"arXiv · {query_id} 检查失败", {"source": "arxiv", "query": query_id, "error": cov["error"]})
        coverage.append(cov)
    return papers, coverage


def _github_headers(config: dict | None = None) -> dict:
    cfg = (config or {}).get("sources", {}).get("github", {})
    token = os.getenv(cfg.get("token_env", "GITHUB_TOKEN"), "")
    result = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": cfg.get("api_version", "2022-11-28")}
    if token:
        result["Authorization"] = f"Bearer {token}"
    return result


def _repo_entry(repo: dict, meta: dict, http: SourceHTTP, config: dict) -> tuple[dict | None, dict]:
    repository = {"id": str(repo.get("id")), "full_name": repo.get("full_name"), "url": repo.get("html_url"), "description": repo.get("description"), "default_branch": repo.get("default_branch"), "pushed_at": repo.get("pushed_at"), "created_at": repo.get("created_at"), "fork": repo.get("fork", False), "license": (repo.get("license") or {}).get("spdx_id"), "relation": "unknown", "verification": "repository_metadata_only", "checked_at": now(), "source_record": meta}
    if repo.get("fork"):
        repository["relation"] = "fork"
        return None, repository
    full_name = repo.get("full_name", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name):
        return None, repository
    text, readmeta = http.get(f"https://api.github.com/repos/{full_name}/readme", headers=_github_headers(config), ttl=3600)
    data = json.loads(text)
    if data.get("encoding") != "base64":
        return None, repository
    readme = base64.b64decode(data.get("content", "")).decode("utf-8", errors="replace")
    repository["readme_sha"] = data.get("sha")
    repository["readme_record"] = readmeta
    matches = re.findall(r"https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?", readme)
    if not matches:
        repository["relation"] = "resource_collection" if re.search(r"awesome|collection|paper list", f"{full_name} {repo.get('description', '')}", re.I) else "project_page"
        repository["note"] = "发现真实项目，但无明确论文标识，不作为新论文建档"
        return None, repository
    # Collections can list many unrelated papers; do not attribute all to the repo.
    ids = list(dict.fromkeys(matches))
    if len(ids) > 3 or re.search(r"awesome[- ]|paper[- ]list", full_name, re.I):
        repository["relation"] = "resource_collection"
        return None, repository
    base_id = ids[0]
    repository["relation"] = "paper_linked_unverified_authorship"
    ev = _evidence(f"https://github.com/{full_name}/blob/{data.get('sha', '')}/{data.get('path', 'README.md')}", "README arXiv link", f"arxiv.org/abs/{base_id}", "仓库 README 引用该论文；未确认作者身份或官方实现", "github_readme", data.get("sha"))
    paper = {"title": "", "authors": [], "abstract": "", "published": None, "updated": None, "url": f"https://arxiv.org/abs/{base_id}", "pdf_url": f"https://arxiv.org/pdf/{base_id}", "arxiv_id": base_id, "version": None, "doi": None, "venue": None, "venue_status": "unknown", "track": None, "source": "github", "source_ids": {"arxiv": base_id, "github": str(repo.get("id"))}, "repositories": [repository], "evidence": [ev], "retrieved_at": now(), "source_record": meta, "metadata_pending": True}
    return paper, repository


def _collect_github(config: dict, since: str, until: str, http: SourceHTTP, emit, cancelled) -> tuple[list, list, list]:
    cfg, prefs = config["sources"].get("github", {}), config["preferences"]
    if not cfg.get("enabled", True):
        return [], [_coverage("github", "all", since, until, status="unconfigured", enabled=False, error="来源已禁用")], []
    papers, coverage, repositories = [], [], []
    page_size = min(20, max(1, int(prefs.get("github_page_size", 5))))
    queries = config["queries"].get("clusters", [])[:int(prefs.get("github_query_limit", 3))]
    for cluster in queries:
        _cancel(cancelled)
        checkpoint, qsince, quntil = _query_window(config, "github", cluster["id"], since, until)
        cov = _coverage("github", cluster["id"], qsince, quntil, authenticated=bool(os.getenv(cfg.get("token_env", "GITHUB_TOKEN"))))
        query = f"{cluster['github']} pushed:{_date(qsince).date()}..{_date(quntil).date()} fork:false"
        start = int(checkpoint.get("next_cursor") or 1)
        count = 0
        try:
            total = 0
            for page in range(start, start + int(prefs.get("github_max_pages", 1))):
                text, meta = http.get("https://api.github.com/search/repositories", {"q": query, "per_page": page_size, "page": page, "sort": "updated", "order": "desc"}, headers=_github_headers(config), ttl=3600)
                response = json.loads(text)
                total = int(response.get("total_count", 0))
                cov["records"].append({"url": meta["url"], "raw_path": meta["raw_path"], "sha256": meta["sha256"]})
                for repo in response.get("items", []):
                    _cancel(cancelled)
                    count += 1
                    try:
                        paper, repository = _repo_entry(repo, meta, http, config)
                        repositories.append(repository)
                        if paper:
                            papers.append(paper)
                    except (httpx.HTTPError, PermissionError, ValueError) as exc:
                        repositories.append({"id": str(repo.get("id")), "full_name": repo.get("full_name"), "url": repo.get("html_url"), "verification": "failed", "error": str(exc)[:200]})
                if page * page_size >= min(total, 1000) or not response.get("items"):
                    break
            last_page = page
            truncated = last_page * page_size < min(total, 1000) or bool(response.get("incomplete_results")) or total > 1000
            cov.update(status="truncated" if truncated else "success" if count else "empty", count=count, total_results=total, next_cursor=last_page + 1 if truncated and last_page * page_size < 1000 else None)
            if truncated:
                cov["error"] = "GitHub 搜索有分页预算或1000条上限，未穷尽；需缩小窗口继续"
            emit(f"GitHub · {cluster['name']}：检查 {count} 个真实仓库", {"source": "github", "query": cluster["id"], "count": count})
        except InterruptedError:
            raise
        except Exception as exc:
            cov = _failure(cov, exc)
        coverage.append(cov)
    watches = list(dict.fromkeys(cfg.get("watch", []) + prefs.get("watch_repositories", [])))
    for full_name in watches[:10]:
        cov = _coverage("github", f"watch:{full_name}", since, until)
        try:
            if not isinstance(full_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name):
                raise ValueError("关注仓库需为 owner/name")
            text, meta = http.get(f"https://api.github.com/repos/{full_name}", headers=_github_headers(config), ttl=3600)
            paper, repository = _repo_entry(json.loads(text), meta, http, config)
            repositories.append(repository)
            if paper:
                papers.append(paper)
            cov.update(status="success", count=1, records=[meta])
        except InterruptedError:
            raise
        except Exception as exc:
            cov = _failure(cov, exc)
        coverage.append(cov)
    # Resolve explicit arXiv links in one batch, not one request per repository.
    missing = list(dict.fromkeys(p["arxiv_id"] for p in papers))
    if missing:
        try:
            text, meta = http.get(config["sources"].get("arxiv", {}).get("url", "https://export.arxiv.org/api/query"), {"id_list": ",".join(missing[:30]), "max_results": min(30, len(missing))})
            resolved, _ = _parse_arxiv(text, meta, "github_link_resolution")
            by_id = {p["arxiv_id"]: p for p in resolved}
            papers = [{**by_id[p["arxiv_id"]], "repositories": p["repositories"], "evidence": by_id[p["arxiv_id"]].get("evidence", []) + p["evidence"], "source_ids": {**by_id[p["arxiv_id"]]["source_ids"], **p["source_ids"]}, "discovery_source": "github"} if p["arxiv_id"] in by_id else p for p in papers]
        except InterruptedError:
            raise
        except Exception as exc:
            coverage.append(_failure(_coverage("arxiv", "github_link_resolution", since, until), exc))
    return [p for p in papers if p.get("title")], coverage, repositories


def _meta_values(soup: BeautifulSoup, name: str) -> list[str]:
    return [m.get("content", "") for m in soup.find_all("meta", attrs={"name": re.compile(f"^{re.escape(name)}$", re.I)}) if m.get("content")]


def _parse_official_detail(text: str, url: str, venue: str, year: int, track: str, meta: dict, title_hint: str = "") -> dict:
    soup = BeautifulSoup(text, "html.parser")
    def first(name, default=""):
        values = _meta_values(soup, name)
        return values[0] if values else default
    title = _clean(first("citation_title") or (soup.select_one("#papertitle, h2.title, h1.title, h2") or soup.title or "").get_text(" ", strip=True)) if not first("citation_title") else _clean(first("citation_title"))
    if not title or title.lower() in ("abstract", "paper", "title"):
        title = title_hint
    authors = _meta_values(soup, "citation_author")
    if not authors:
        node = soup.select_one("#authors, .authors")
        authors = [_clean(t) for t in node.get_text(" ", strip=True).split(",")] if node else []
    abstract_node = soup.select_one("#abstract, .abstract, #abstract-container")
    abstract = _clean(abstract_node.get_text(" ", strip=True)) if abstract_node else _clean(first("description") or first("dc.Description"))
    pdf_url = first("citation_pdf_url")
    if not pdf_url:
        link = next((a for a in soup.select("a[href]") if re.search(r"\.pdf(?:\?|$)|/pdf\?", a.get("href", "")) and "supp" not in a.get("href", "").lower()), None)
        pdf_url = urljoin(url, link["href"]) if link else None
    date_raw = first("citation_publication_date") or first("citation_date") or first("DC.Date")
    date_raw = date_raw.replace("/", "-") if date_raw else None
    # Year-only publication date is not invented as January 1st.
    published = date_raw if date_raw and re.match(r"\d{4}-\d{2}", date_raw) else None
    ids = {}
    arxiv_match = re.search(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v(\d+))?", text)
    arxiv_id = arxiv_match.group(1) if arxiv_match else None
    if arxiv_id:
        ids["arxiv"] = arxiv_id
    doi = first("citation_doi") or None
    if doi:
        ids["doi"] = doi
    if venue == "ACL":
        ids["anthology"] = urlparse(url).path.strip("/")
    else:
        ids[f"official_{venue.lower()}"] = url
    paper = {"title": title, "authors": authors, "abstract": abstract, "published": published, "published_raw": date_raw, "updated": published, "url": url, "pdf_url": urljoin(url, pdf_url) if pdf_url else None, "arxiv_id": arxiv_id, "version": int(arxiv_match.group(2)) if arxiv_match and arxiv_match.group(2) else None, "doi": doi, "venue": venue, "venue_year": year, "venue_status": "published", "track": track, "source": venue, "source_ids": ids, "retrieved_at": now(), "source_record": meta, "evidence": [_evidence(url, "official proceedings paper page: citation metadata", f"{title}; {venue} {year}; track={track}", "论文确实列于该官方论文集；不据此推断oral/spotlight", "official_proceedings")]}
    paper["keywords"] = [x.strip() for x in re.split(r"[,;；，]", first("citation_keywords") or first("keywords") or "") if x.strip()]
    return paper


def _candidate_links(soup: BeautifulSoup, base: str, parser: str, year: int | None = None) -> list[dict]:
    links = []
    if parser == "pmlr":
        # PMLR labels detail links "abs"; the actual title is a sibling paragraph.
        for card in soup.select(".paper"):
            title = card.select_one("p.title")
            detail = next((a for a in card.select("a[href]") if re.search(r"/v\d+/[^/]+\.html$", urlparse(urljoin(base, a["href"])).path)), None)
            if title and detail:
                links.append({"title": _clean(title.get_text(" ", strip=True)), "url": urljoin(base, detail["href"]), "year": year, "track": "main"})
        return list({x["url"]: x for x in links}.values())
    for a in soup.select("a[href]"):
        href, title = urljoin(base, a["href"]), _clean(a.get_text(" ", strip=True))
        if len(title) < 16 or len(title) > 500:
            continue
        path = urlparse(href).path
        match = {
            "cvf": bool(re.search(r"/content/.+/html/.+\.html$", path)),
            "ecva": bool(re.search(r"/papers/eccv_\d{4}/.+/html/.+\.php$", path)),
            "pmlr": bool(re.search(r"/v\d+/[^/]+\.html$", path)),
            "neurips": bool(re.search(r"/hash/[^/]+-Abstract.*\.html$", path)),
            "acl": bool(re.search(r"/\d{4}\.(?:acl-(?:long|short)|findings-acl)\.\d+/?$", path)),
            "aaai": "/article/view/" in path,
        }.get(parser, False)
        if not match:
            continue
        year_match = re.search(r"(?:ECCV|CVPR|ICCV|eccv_|/)(20\d{2})|/(20\d{2})\.", href)
        found_year = next((int(g) for g in year_match.groups() if g), None) if year_match else year
        if year and found_year and year != found_year:
            continue
        track = "findings" if "findings" in href.lower() or (parser == "cvf" and re.search(r"/content/(?:CVPR|ICCV)20\d{2}F/", path)) else "main"
        links.append({"title": title, "url": href, "year": found_year or year, "track": track})
    return list({x["url"]: x for x in links}.values())


def _discover_pages(venue: dict, soup: BeautifulSoup, root_url: str, current_year: int, year_limit: int) -> list[dict]:
    parser, name = venue["parser"], venue["id"]
    discovered = []
    if parser == "ecva":
        candidates = _candidate_links(soup, root_url, parser)
        years = sorted({x["year"] for x in candidates if x["year"] and x["year"] <= current_year and x["year"] % 2 == 0}, reverse=True)[:year_limit]
        return [{"url": root_url, "year": y, "track": "main", "inline": True} for y in years]
    for a in soup.select("a[href]"):
        href = urljoin(root_url, a["href"])
        text = _clean(a.get_text(" ", strip=True))
        parent_text = _clean((a.find_parent("li") or a.parent).get_text(" ", strip=True))
        if parser == "aaai":
            parent_text = parent_text[:1500]
        elif len(parent_text) > 1200:
            parent_text = text
        year, track = None, "main"
        if parser == "cvf":
            match = re.search(rf"/{re.escape(name)}(20\d{{2}})(F|_findings)?(?:/|$|\?)", href)
            if match:
                year = int(match.group(1))
                track = "findings" if match.group(2) else "main"
        elif parser == "pmlr" and re.search(r"Proceedings of ICML (20\d{2})", parent_text):
            year = int(re.search(r"ICML (20\d{2})", parent_text).group(1))
        elif parser == "neurips":
            match = re.search(r"/paper_files/paper/(20\d{2})(?:/|$)", href)
            if match and "creative" not in href.lower():
                year = int(match.group(1))
        elif parser == "acl":
            match = re.search(r"/events/acl-(20\d{2})/?$", href)
            if match:
                year = int(match.group(1))
        elif parser == "aaai" and "/issue/view/" in href:
            match = re.search(r"\b(20\d{2})\b", parent_text)
            if match and ("AAAI" in parent_text or "Artificial Intelligence" in parent_text):
                year = int(match.group(1))
        if year and year <= current_year and track in venue.get("tracks", ["main"]):
            if venue.get("year_parity") == "odd" and year % 2 != 1:
                continue
            discovered.append({"url": href, "year": year, "track": track})
    years = sorted({d["year"] for d in discovered}, reverse=True)[:year_limit]
    return list({d["url"]: d for d in discovered if d["year"] in years}.values())


def _openreview(config: dict, venue: dict, since: str, until: str, http: SourceHTTP, cancelled, emit) -> tuple[list, dict]:
    cov = _coverage("ICLR", "official_registry", since, until)
    text, root_meta = http.get(venue["root"], ttl=86400)
    root_data = json.loads(text)
    cov["records"].append(root_meta)
    # The parent group exposes actual year/group links in its content; do not invent years.
    serialized = json.dumps(root_data)
    ids = list(dict.fromkeys(re.findall(r"ICLR\.cc/(20\d{2})/Conference", serialized)))
    years = sorted([int(y) for y in ids if int(y) <= _date(until).year], reverse=True)
    if not years:
        # The public venue registry is documented by OpenReview. A prefix query
        # enumerates per-paper groups and is not a reliable annual venue index.
        discovered_ids = []
        for registry_id in ("active_venues", "venues"):
            directory, directory_meta = http.get("https://api2.openreview.net/groups", {"id": registry_id}, ttl=86400)
            cov["records"].append(directory_meta)
            for group in json.loads(directory).get("groups", []):
                discovered_ids.extend(group.get("members", []))
        ids = [re.fullmatch(r"ICLR\.cc/(20\d{2})/Conference", value).group(1) for value in discovered_ids if isinstance(value, str) and re.fullmatch(r"ICLR\.cc/(20\d{2})/Conference", value)]
        years = sorted({int(y) for y in ids if int(y) <= _date(until).year}, reverse=True)
    if not years:
        raise ValueError("ICLR 父组可访问，但未发现可核验年度 Conference 组；未把页面存在视为录用")
    year = years[0]
    group_id = f"ICLR.cc/{year}/Conference"
    group_text, group_meta = http.get("https://api2.openreview.net/groups", {"id": group_id}, ttl=86400)
    group = json.loads(group_text).get("groups", [])
    if not group:
        raise ValueError("已发现 ICLR 年度组但组详情不可读")
    content = group[0].get("content", {})
    def value(key):
        v = content.get(key)
        return v.get("value") if isinstance(v, dict) else v
    # API v2 documentation: accepted submissions use the verified original venue
    # id; under-review records instead use submission_venue_id.
    accepted_id = value("venue_id") or value("accepted_venue_id") or group[0]["id"]
    if not group[0].get("domain"):
        raise ValueError("该年度 ICLR 组不是 API v2；需单独的 API v1 决策核验，不能套用v2语义")
    page_size = min(100, max(10, int(config["preferences"].get("conference_candidate_limit", 60))))
    offset = int(config.get("checkpoints", {}).get("ICLR|official_registry", {}).get("next_cursor") or 0)
    text, meta = http.get("https://api2.openreview.net/notes", {"content.venueid": accepted_id, "limit": page_size, "offset": offset}, ttl=86400)
    data = json.loads(text)
    cov["records"].extend([group_meta, meta])
    papers = []
    for note in data.get("notes", []):
        _cancel(cancelled)
        nc = note.get("content", {})
        def nv(key, default=""):
            v = nc.get(key, default)
            return v.get("value", default) if isinstance(v, dict) else v
        venue_value = nv("venue", "")
        # A confirmed accepted venue ID is required independently of title matching.
        if nv("venueid") != accepted_id or re.search(r"submitted|submission|withdraw|reject", str(venue_value), re.I):
            continue
        paper = {"title": _clean(nv("title")), "authors": nv("authors", []), "abstract": _clean(nv("abstract")), "published": None, "updated": datetime.fromtimestamp(note.get("tmdate", note.get("mdate", 0)) / 1000, timezone.utc).isoformat() if note.get("tmdate") or note.get("mdate") else None, "url": f"https://openreview.net/forum?id={note['id']}", "pdf_url": urljoin("https://openreview.net", nv("pdf")) if nv("pdf") else None, "arxiv_id": None, "version": note.get("tmdate"), "doi": None, "submitted_at": datetime.fromtimestamp(note["cdate"] / 1000, timezone.utc).isoformat() if note.get("cdate") else None, "submission_source": "openreview", "keywords": nv("keywords", []), "venue": "ICLR", "venue_year": year, "venue_status": "officially_accepted", "track": "main", "presentation": "oral" if "oral" in str(venue_value).lower() else "spotlight" if "spotlight" in str(venue_value).lower() else "poster" if "poster" in str(venue_value).lower() else None, "source": "ICLR", "source_ids": {"openreview": note["id"]}, "source_record": meta, "evidence": [_evidence(f"https://openreview.net/forum?id={note['id']}", "OpenReview content.venueid and content.venue", f"venueid={accepted_id}; venue={venue_value}", "官方公开录用组中的记录；不从投稿页面推断录用", "official_acceptance")]}
        if classify(paper)["relevance"]["score"] >= int(config["preferences"].get("min_relevance", 25)):
            papers.append(paper)
    total = int(data.get("count", len(data.get("notes", []))))
    cov.update(status="truncated" if total > offset + page_size else "success" if papers else "empty", count=len(papers), total_results=total, year=year, venue_id=accepted_id, next_cursor=offset + page_size if total > offset + page_size else None)
    if total > offset + page_size:
        cov["error"] = "OpenReview 公开组已接入，当前只处理分页预算内候选；剩余需要继续分页"
    return papers, cov


def _collect_conferences(config: dict, since: str, until: str, http: SourceHTTP, emit, cancelled) -> tuple[list, list]:
    cfg, prefs = config["sources"].get("conferences", {}), config["preferences"]
    papers, coverage = [], []
    for venue in cfg.get("venues", []):
        _cancel(cancelled)
        name, parser = venue["id"], venue["parser"]
        cov = _coverage(name, "official_registry", since, until, root=venue["root"])
        if not cfg.get("enabled", True) or not venue.get("enabled", True):
            coverage.append({**cov, "status": "unconfigured", "enabled": False, "error": "来源已禁用"})
            continue
        try:
            if parser == "openreview":
                batch, cov = _openreview(config, venue, since, until, http, cancelled, emit)
                papers.extend(batch)
                coverage.append(cov)
                continue
            text, root_meta = http.get(venue["root"], ttl=86400)
            soup = BeautifulSoup(text, "html.parser")
            pages = _discover_pages(venue, soup, root_meta["final_url"], _date(until).year, int(prefs.get("conference_year_limit", 1)))
            cov["records"].append(root_meta)
            cov["discovered_entries"] = pages
            if not pages:
                raise ValueError(f"{name} 官方目录可访问，但当前解析器未发现年度论文集入口；未拼接假年度URL")
            links = []
            checkpoint = config.get("checkpoints", {}).get(f"{name}|official_registry", {})
            cursor = checkpoint.get("next_cursor")
            page_offset = int(cursor.get("page_offset", 0)) if isinstance(cursor, dict) else 0
            start = int(cursor.get("detail_offset", 0)) if isinstance(cursor, dict) else int(cursor or 0)
            # Recover safely if the official directory has changed since a pending cursor.
            if page_offset >= len(pages):
                page_offset, start = 0, 0
            # AAAI can expose many thematic issues: bound calls, preserve unprocessed entries.
            page_limit = 3 if parser == "aaai" else 4
            for page in pages[page_offset:page_offset + page_limit]:
                _cancel(cancelled)
                if page.get("inline"):
                    listing_soup = soup
                else:
                    listing, listing_meta = http.get(page["url"], ttl=86400)
                    cov["records"].append(listing_meta)
                    listing_soup = BeautifulSoup(listing, "html.parser")
                    if parser == "cvf":
                        all_link = next((a for a in listing_soup.select("a[href]") if "day=all" in a["href"]), None)
                        if all_link:
                            all_url = urljoin(page["url"], all_link["href"])
                            listing, listing_meta = http.get(all_url, ttl=86400)
                            cov["records"].append(listing_meta)
                            listing_soup = BeautifulSoup(listing, "html.parser")
                current = _candidate_links(listing_soup, page["url"], parser, page["year"])
                for item in current:
                    if page["track"] == "findings":
                        item["track"] = "findings"
                links.extend(x for x in current if x['track'] in venue.get('tracks', ['main']))
            links = list({x["url"]: x for x in links}.values())
            if not links:
                raise ValueError(f"{name} 年度入口可访问，但未解析到论文详情链接；需更新解析器")
            relevant = [x for x in links if classify({"title": x["title"], "abstract": ""})["relevance"]["score"] >= int(prefs.get("min_relevance", 25))]
            relevant.sort(key=lambda p: classify(p)["relevance"]["score"], reverse=True)
            limit = min(15, max(1, int(prefs.get("conference_detail_limit", 3))))
            detail_errors = []
            for item in relevant[start:start + limit]:
                _cancel(cancelled)
                try:
                    detail, detail_meta = http.get(item["url"], ttl=86400)
                    paper = _parse_official_detail(detail, item["url"], name, item["year"], item["track"], detail_meta, item["title"])
                    if paper.get("title"):
                        papers.append(paper)
                except InterruptedError:
                    raise
                except Exception as exc:
                    detail_errors.append({"url": item["url"], "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            more_details = start + limit < len(relevant)
            more_pages = page_offset + page_limit < len(pages)
            more = more_details or more_pages
            next_cursor = ({"page_offset": page_offset, "detail_offset": start + limit} if more_details else {"page_offset": page_offset + page_limit, "detail_offset": 0} if more_pages else None)
            cov.update(status="truncated" if more or detail_errors else "success" if relevant else "empty", count=len(relevant[start:start + limit]) - len(detail_errors), total_results=len(links), relevant_candidates=len(relevant), next_cursor=next_cursor, detail_errors=detail_errors, year=pages[0]["year"], page_offset=page_offset, page_count=min(page_limit, len(pages) - page_offset), coverage_scope="latest discovered official proceedings; title rules then bounded metadata details, not exhaustive")
            if more:
                cov["error"] = "官方目录与论文详情已真实接入，详情/issue预算不足；未处理项保留待续游标"
            if detail_errors:
                cov["error"] = f"{len(detail_errors)} 个详情失败；不推进成功水位"
                cov["next_cursor"] = {"page_offset": page_offset, "detail_offset": start}
            emit(f"{name}：官方目录 {len(links)} 篇，相关标题候选 {len(relevant)}，本次核验 {cov['count']} 篇", {"source": name, "count": cov["count"], "year": cov["year"], "status": cov["status"]})
        except InterruptedError:
            raise
        except Exception as exc:
            cov = _failure(cov, exc)
            emit(f"{name} 官方来源检查未完成", {"source": name, "error": cov["error"]})
        coverage.append(cov)
    return papers, coverage


def collect(config: dict, since: str, until: str, cache_dir: Path, emit=lambda message, data: None, cancelled=lambda: False, historical: bool = False) -> dict:
    config = _config(config)
    http = SourceHTTP(Path(cache_dir), config["preferences"], cancelled)
    all_papers, all_coverage = _collect_arxiv(config, since, until, http, emit, cancelled)
    papers, coverage, repositories = _collect_github(config, since, until, http, emit, cancelled)
    all_papers.extend(papers)
    all_coverage.extend(coverage)
    papers, coverage = _collect_conferences(config, since, until, http, emit, cancelled)
    all_papers.extend(papers)
    all_coverage.extend(coverage)
    if historical and config["sources"].get("arxiv", {}).get("enabled", True):
        cov = _coverage("arxiv", "verified_classic_baselines", since, until)
        try:
            # A small explicit baseline is fetched and verified, never inserted from memory.
            text, meta = http.get("https://export.arxiv.org/api/query", {"id_list": "2309.17453", "max_results": 1}, ttl=86400)
            baselines, _ = _parse_arxiv(text, meta, "verified_classic_baselines")
            for paper in baselines:
                paper["background_reading"] = True
                paper["discovery_reason"] = "历史初始化经典基线；不属于今日新增"
            all_papers.extend(baselines)
            cov.update(status="success" if baselines else "empty", count=len(baselines), records=[meta])
        except InterruptedError:
            raise
        except Exception as exc:
            cov = _failure(cov, exc)
        all_coverage.append(cov)
    return {"papers": all_papers, "coverage": all_coverage, "repositories": repositories, "historical": historical, "collected_at": now()}


def _tree_resources(tree: dict, repo: dict, commit: str, tree_url: str) -> tuple[dict, list]:
    files = [n for n in tree.get("tree", []) if n.get("type") == "blob"]
    paths = [n["path"] for n in files]
    resources, evidence = {}, []
    patterns = {"inference_code": r"(?:^|/)(?:inference|infer|predict|generate|chat|serve|demo)[^/]*\.(?:py|ipynb|sh)$", "training_code": r"(?:^|/)(?:train|finetune|fine_tune)[^/]*\.(?:py|sh)$", "evaluation_code": r"(?:^|/)(?:eval|evaluate|benchmark)[^/]*\.(?:py|sh)$", "weights": r"\.(?:safetensors|ckpt|pt|pth|bin|gguf)$", "dataset": r"(?:^|/)(?:dataset|data)[^/]*\.(?:jsonl|parquet|csv|arrow)$", "demo": r"(?:^|/)(?:app|demo|gradio)[^/]*\.py$", "license": r"(?:^|/)(?:LICENSE|LICENCE|COPYING)(?:\..*)?$"}
    for kind, pattern in patterns.items():
        matches = [p for p in paths if re.search(pattern, p, re.I)]
        state = "partial" if matches and kind in ("weights", "dataset") else "available" if matches else "unknown"
        # A Git LFS pointer/tree path alone cannot prove weights or data actually downloadable.
        note = "真实文件路径已确认，未执行复现" if matches else "本次文件清单未发现明确证据；不等于资源不存在"
        if matches and kind in ("weights", "dataset"):
            note = "文件路径存在，可能为LFS指针；尚未下载核验实际内容"
        item = {"status": state, "paths": matches[:15], "url": repo.get("url"), "commit": commit, "checked_at": now(), "note": note}
        if matches:
            ev = _evidence(tree_url, "Git tree: " + ", ".join(matches[:5]), ", ".join(matches[:10]), f"仓库包含 {kind} 的候选真实文件；未执行运行验证", "github_tree", commit)
            item["evidence_id"] = ev["id"]
            evidence.append(ev)
        resources[kind] = item
    return resources, evidence


def verify(paper: dict, cache_dir: Path, cancelled=lambda: False) -> dict:
    """Verify repository files and explicit HF file lists; never install code."""
    config = _config()
    http = SourceHTTP(Path(cache_dir), config["preferences"], cancelled)
    resources = dict(paper.get("resources") or {})
    evidence, repositories, errors = [], [], []
    repo_urls = [r.get("url") for r in paper.get("repositories", []) if r.get("url")]
    repo_urls.extend(re.findall(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", paper.get("abstract", "") + " " + paper.get("comment", "")))
    for url in list(dict.fromkeys(repo_urls))[:2]:
        _cancel(cancelled)
        full_name = urlparse(url).path.strip("/").removesuffix(".git")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name):
            continue
        try:
            text, meta = http.get(f"https://api.github.com/repos/{full_name}", headers=_github_headers(config), ttl=3600)
            repo = json.loads(text)
            repo_info = {"id": str(repo["id"]), "full_name": repo["full_name"], "url": repo["html_url"], "fork": repo.get("fork", False), "relation": "fork" if repo.get("fork") else "paper_linked_unverified_authorship", "license": (repo.get("license") or {}).get("spdx_id"), "pushed_at": repo.get("pushed_at"), "checked_at": now(), "source_record": meta}
            branch = repo.get("default_branch", "main")
            # Resolve branch to a fixed commit before taking a tree snapshot.
            commit_text, commit_meta = http.get(f"https://api.github.com/repos/{full_name}/commits/{branch}", headers=_github_headers(config), ttl=3600)
            commit = json.loads(commit_text)["sha"]
            tree_text, tree_meta = http.get(f"https://api.github.com/repos/{full_name}/git/trees/{commit}", {"recursive": "1"}, headers=_github_headers(config), ttl=86400)
            tree = json.loads(tree_text)
            repo_info.update(commit=commit, tree_truncated=bool(tree.get("truncated")), verification="files_checked_not_run", commit_record=commit_meta, tree_record=tree_meta)
            tree_resources, tree_evidence = _tree_resources(tree, repo_info, commit, f"https://github.com/{full_name}/tree/{commit}")
            for kind, item in tree_resources.items():
                if kind not in resources or resources[kind].get("status") not in ("available",):
                    resources[kind] = item
            evidence.extend(tree_evidence)
            repositories.append(repo_info)
        except InterruptedError:
            raise
        except Exception as exc:
            errors.append({"url": url, "error": f"{type(exc).__name__}: {str(exc)[:250]}"})
    hf_links = re.findall(r"https://huggingface\.co/((?:datasets/)?[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", paper.get("abstract", "") + " " + paper.get("comment", ""))
    for slug in list(dict.fromkeys(hf_links))[:2]:
        _cancel(cancelled)
        kind = "datasets" if slug.startswith("datasets/") else "models"
        name = slug.removeprefix("datasets/")
        try:
            text, meta = http.get(f"https://huggingface.co/api/{kind}/{name}", {"blobs": "true"}, ttl=3600)
            data = json.loads(text)
            siblings = [x for x in data.get("siblings", []) if x.get("rfilename")]
            pattern = r"\.(?:safetensors|gguf|pt|pth)$|(?:^|/)(?:pytorch_model|model|consolidated|weights)[^/]*\.bin$" if kind == "models" else r"\.(?:parquet|arrow|jsonl|csv)$"
            actual_files = [x for x in siblings if re.search(pattern, x["rfilename"])]
            actual = [x["rfilename"] for x in actual_files]
            sizes_verified = any((x.get("size") or (x.get("lfs") or {}).get("size") or 0) > 1024 for x in actual_files)
            resource = "weights" if kind == "models" else "dataset"
            gated = bool(data.get("gated"))
            state = "partial" if actual and (gated or not sizes_verified) else "available" if actual else "unknown"
            ev = _evidence(f"https://huggingface.co/{slug}", "API siblings file list", ", ".join(actual[:10]) or "no matching weight/data file in listed siblings", f"HF 文件清单核验 {resource}；未下载或运行；gated={gated}", "huggingface_files", data.get("sha"))
            evidence.append(ev)
            resources[resource] = {"status": state, "url": f"https://huggingface.co/{slug}", "paths": actual[:15], "gated": gated, "license": (data.get("cardData") or {}).get("license"), "commit": data.get("sha"), "evidence_id": ev["id"], "checked_at": now(), "note": "已核验真实文件名；资源未下载或执行，gated须额外授权" if gated else "已核验真实文件清单，未下载或运行验证", "source_record": meta}
        except InterruptedError:
            raise
        except Exception as exc:
            errors.append({"url": f"https://huggingface.co/{slug}", "error": str(exc)[:250]})
    for kind in ("inference_code", "training_code", "weights", "dataset", "evaluation_code", "demo", "license"):
        resources.setdefault(kind, {"status": "unknown", "checked_at": now(), "note": "未发现可独立核验的资源证据"})
    for repository in repositories:
        if repository.get("id") and re.fullmatch(r"[A-Za-z0-9_-]+", str(repository["id"])):
            snapshot_path = Path(cache_dir).parent / "repositories" / str(repository["id"]) / f"{repository.get('commit', 'metadata')}.json"
            repository["snapshot_path"] = str(snapshot_path)
            _atomic_text(snapshot_path, json.dumps(repository, ensure_ascii=False, indent=2))
    return {"resources": resources, "repositories": repositories or paper.get("repositories", []), "verification_errors": errors, "verification_status": "partial" if errors else "checked", "verified_at": now(), "evidence": list(paper.get("evidence", [])) + evidence}
