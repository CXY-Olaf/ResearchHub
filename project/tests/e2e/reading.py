"""Explicit real-source reading smoke. Does not invent a completed model review.

Run: python -m scripts.smoke_reading [--extract-only]
Default paper is a manually verified historical baseline, not a daily discovery.
"""
import argparse
import json
from pathlib import Path

from backend.app.analysis import _extract, read_paper, status
from backend.app.settings import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--extract-only', action='store_true')
    args = parser.parse_args()
    paper = {'id': 'arxiv-2309.17453', 'arxiv_id': '2309.17453', 'version': 'v4',
             'title': 'Efficient Streaming Language Models with Attention Sinks',
             'pdf_url': 'https://arxiv.org/pdf/2309.17453v4'}
    if args.extract_only:
        data = _extract(paper, ROOT / 'tests' / '.artifacts' / 'analysis-smoke', lambda: False)
        result = {'source_url': data['source_url'], 'format': data['format'],
                  'units': len(data['units']), 'characters': sum(len(u['text']) for u in data['units']),
                  'gaps': data['gaps'], 'model_review_completed': False}
    else:
        result = {'model': status(), 'reading': read_paper(paper, ROOT / 'tests' / '.artifacts' / 'reading-smoke')}
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
