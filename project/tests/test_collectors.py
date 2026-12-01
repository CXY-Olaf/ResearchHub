"""Offline contracts for source truthfulness and controlled classification."""
import copy
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from backend.app import collectors as c


def test_classification_axes_and_unknown_capabilities():
    a = c.classify({"title": "Streaming video spatial memory with object-centric state update and event-triggered reminder", "abstract": "Objects are tracked online in video; no speech generation is evaluated.", "url": "https://arxiv.org/abs/0000.00000"})
    assert {"video_streaming", "embodied_spatial"} <= set(a["tags"]["domain"])
    assert {"state_tracking", "proactive_reminder"} <= set(a["tags"]["task"])
    assert {"entity_slots", "state_update", "event_trigger"} <= set(a["tags"]["method"])
    assert a["capabilities"]["duplex"] == "unknown"
    b = c.classify({"title": "Omni: Full-duplex speech with backchannel and barge-in", "abstract": "We use dual-stream control tokens and supervised fine-tuning for spoken dialogue."})
    assert "speech_streaming" in b["tags"]["domain"]
    assert "audiovisual_streaming" not in b["tags"]["domain"]
    assert {"dual_stream", "control_tokens", "sft"} <= set(b["tags"]["method"])
    assert b["capabilities"]["duplex_status"] == "claimed"
    cc = c.classify({"title": "Streaming audio-visual multimodal dialogue with asynchronous agent tool use", "abstract": "A Thinker-Talker foreground and background agent execute tasks."})
    assert {"audiovisual_streaming", "interactive_agent"} <= set(cc["tags"]["domain"])
    assert cc["capabilities"]["receives_during_output"] == "unknown"
    assert all(item["status"] == "candidate" and item["evidence_id"] for item in cc["tag_evidence"])


@pytest.mark.parametrize("title", ["GPU memory bandwidth optimization", "Efficient network video transmission", "Eliminating warping shakes for online video stitching"])
def test_generic_topics_do_not_pass_relevance_gate(title):
    assert c.classify({"title": title})["relevance"]["score"] < 25


def test_math_requires_fulltext_and_absence_not_inferred():
    result = c.classify({"title": "JEPA video with rate-distortion and optimal stopping", "abstract": "Information bottleneck for online optimization."})
    assert "rate_distortion" not in result["tags"]["method"]
    assert "optimal_stopping" not in result["tags"]["method"]
    assert result["capabilities"]["runtime_av_only"] == "unknown"


def test_incremental_window_and_pending_cursor_do_not_skip_old_results():
    cfg = c._config()
    cfg["checkpoints"] = {"arxiv|duplex": {"watermark": "2026-10-01T00:00:00+00:00"}}
    _, since, until = c._query_window(cfg, "arxiv", "duplex", "2026-11-18T00:00:00+00:00", "2026-11-25T00:00:00+00:00")
    assert since.startswith("2026-09-24")
    cfg["checkpoints"]["arxiv|duplex"].update(next_cursor=20, window_start="2026-10-01", window_end="2026-10-08")
    _, since, until = c._query_window(cfg, "arxiv", "duplex", "2026-11-18", "2026-11-25")
    assert (since, until) == ("2026-10-01", "2026-10-08")


ATOM_EMPTY = '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:o="http://a9.com/-/spec/opensearch/1.1/"><o:totalResults>0</o:totalResults></feed>'


def test_cvf_findings_directory_and_mixed_listing_keep_distinct_tracks():
    root = BeautifulSoup('<a href="/CVPR2026">CVPR 2026</a><a href="/CVPR2026F">CVPR 2026 Findings</a>', 'html.parser')
    venue = {'id': 'CVPR', 'parser': 'cvf', 'tracks': ['main', 'findings']}
    pages = c._discover_pages(venue, root, 'https://openaccess.thecvf.com/', 2026, 1)
    assert {p['track'] for p in pages} == {'main', 'findings'}
    listing = BeautifulSoup('<a href="/content/CVPR2026F/html/A_Synthetic_Findings_paper.html">Synthetic streaming video Findings paper</a>', 'html.parser')
    papers = c._candidate_links(listing, 'https://openaccess.thecvf.com/', 'cvf', 2026)
    assert papers[0]['track'] == 'findings'


def test_arxiv_no_results_permission_and_truncation_are_distinct():
    cfg = c._config()
    cfg["queries"]["clusters"] = cfg["queries"]["clusters"][:1]
    cfg["preferences"].update(arxiv_page_size=1, arxiv_max_pages=1)
    class HTTP:
        def get(self, *args, **kwargs):
            return ATOM_EMPTY, {"checked_at": c.now(), "raw_path": "fixture.atom", "url": "fixture", "sha256": "fixture", "cached": False}
    _, coverage = c._collect_arxiv(cfg, "2026-11-18", "2026-11-25", HTTP(), lambda *args: None, lambda: False)
    assert coverage[0]["status"] == "empty"
    class Blocked:
        def get(self, *args, **kwargs):
            raise PermissionError("HTTP 403")
    _, coverage = c._collect_arxiv(cfg, "2026-11-18", "2026-11-25", Blocked(), lambda *args: None, lambda: False)
    assert coverage[0]["status"] == "blocked"
    assert coverage[0]["next_cursor"] is None


def test_aaai_continuation_advances_issues_not_just_details(monkeypatch):
    from backend.app import conference_scan
    clock = [0]
    monkeypatch.setattr(conference_scan.time, 'monotonic', lambda: clock[0])
    cfg = c._config()
    cfg["sources"]["conferences"]["venues"] = [{"id": "AAAI", "parser": "aaai", "root": "https://ojs.aaai.org/index.php/AAAI/issue/archive", "tracks": ["main"]}]
    cfg['preferences']['conference_scan_seconds'] = 15
    root = "<ul>" + "".join(f'<li>AAAI 2026 <a href="https://ojs.aaai.org/index.php/AAAI/issue/view/{i}">AAAI 2026 Technical Tracks {i}</a></li>' for i in range(1, 6)) + "</ul>"
    calls = []
    class HTTP:
        def get(self, url, **kwargs):
            calls.append(url)
            if '/issue/view/' in url:
                clock[0] += 5
            body = root if "archive" in url else '<a href="https://ojs.aaai.org/index.php/AAAI/article/view/123">A Formal Analysis of Static Matrix Multiplication</a>'
            return body, {"url": url, "final_url": url, "raw_path": "fixture.html", "sha256": "fixture", "cached": False}
    _, cov = c._collect_conferences(cfg, "2026-11-18", "2026-11-25", HTTP(), lambda *args: None, lambda: False)
    assert cov[0]["status"] == "truncated"
    assert cov[0]['next_cursor']['page_offset'] == 3
    assert cov[0]['next_cursor']['detail_offset'] == 0
    cfg["checkpoints"] = {"AAAI|official_registry": {"next_cursor": cov[0]["next_cursor"]}}
    calls.clear()
    _, second = c._collect_conferences(cfg, "2026-11-18", "2026-11-25", HTTP(), lambda *args: None, lambda: False)
    assert any(url.endswith("/4") for url in calls)
    assert not any(url.endswith("/1") for url in calls)
    assert second[0]["status"] == "empty"
    assert second[0]["next_cursor"] is None


def test_pmlr_actual_title_is_not_abs_link_label():
    soup = BeautifulSoup('<div class="paper"><p class="title">Streaming video memory</p><p><a href="https://proceedings.mlr.press/v306/example26.html">abs</a></p></div>', "html.parser")
    links = c._candidate_links(soup, "https://proceedings.mlr.press/v306/", "pmlr", 2026)
    assert links[0]["title"] == "Streaming video memory"
    assert len(links) == 1


def test_repository_shell_and_lfs_path_do_not_prove_weights():
    resources, _ = c._tree_resources({"tree": [{"path": "README.md", "type": "blob"}]}, {"url": "https://github.com/example/project"}, "fixedsha", "https://github.com/example/project/tree/fixedsha")
    assert resources["weights"]["status"] == "unknown"
    assert resources["inference_code"]["status"] == "unknown"
    resources, _ = c._tree_resources({"tree": [{"path": "model.pt", "type": "blob"}]}, {}, "fixedsha", "https://github.com/example/project/tree/fixedsha")
    assert resources["weights"]["status"] == "partial"


def test_block_challenge_instead_of_parsing_it_as_api_success():
    with pytest.raises(PermissionError, match="browser verification"):
        c.SourceHTTP._validate_body("<title>Verifying your browser | OpenReview</title>", "https://api2.openreview.net/notes")


def test_disallow_local_urls_and_private_dns(monkeypatch):
    for url in ("http://127.0.0.1", "https://localhost", "https://api.github.com:8443/repos/x/y", "https://api.github.com@127.0.0.1"):
        with pytest.raises(ValueError):
            c._safe_url(url)
    c._public_dns.cache_clear()
    monkeypatch.setattr(c.socket, "getaddrinfo", lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError, match="private"):
        c._safe_url("https://api.github.com/repos/x/y")
    c._public_dns.cache_clear()
