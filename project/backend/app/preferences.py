"""Single source for editable budget limits, used by validation and the UI."""
BUDGET_RANGES = {
    'overlap_days': (7, 90), 'history_days': (7, 365),
    'arxiv_page_size': (1, 100), 'arxiv_max_pages': (1, 10),
    'max_candidates': (1, 1000), 'verify_limit': (0, 30),
    'deep_read_limit': (0, 8), 'max_model_calls': (0, 16),
    'max_job_seconds': (30, 7200), 'report_limit': (1, None),
    'github_max_pages': (1, 5), 'github_page_size': (1, 100),
    'conference_year_limit': (1, 20), 'conference_scan_seconds': (15, 600),
}

DAILY_DEFAULTS = {'report_limit': 23, 'deep_read_limit': 2}


def daily_preferences(*layers):
    result = dict(DAILY_DEFAULTS)
    for layer in layers:
        result.update(layer or {})
    for key, default in DAILY_DEFAULTS.items():
        if type(result.get(key)) is not int:
            result[key] = default
    result['deep_read_limit'] = min(result['deep_read_limit'], result['report_limit'])
    if type(result.get('auto_document_outputs')) is not bool:
        result['auto_document_outputs'] = True
    return result
