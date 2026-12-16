#!/usr/bin/env python3
"""How Umbra did in the owner's real use, per day, from the default profile's activity log, read only.

    python3 scripts/real_use.py [--days 7] [--log PATH]

A line per day: commands run, how many Umbra itself failed (exit 1), how many got no answer in time (exit 2),
how many were interrupted, and the median and 95th-percentile time. The log holds no URL, query or cookie; this
reads only those fields and prints counts. It runs on the owner's Mac, and its output stays there: the repository
is public. A day whose failures rise after a release is the signal the tests missed something.
"""
import argparse
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

LOG = Path.home() / 'Library/Application Support/Umbra/activity.jsonl'


def days(lines):
    """{'YYYY-MM-DD': {'n', 'failed', 'timeout', 'interrupted', 'ms': [...]}} from the log's lines."""
    out = defaultdict(lambda: {'n': 0, 'failed': 0, 'timeout': 0, 'interrupted': 0, 'ms': []})
    for line in lines:
        try:
            entry = json.loads(line)
            day = out[datetime.fromtimestamp(entry['t']).strftime('%Y-%m-%d')]
        except (ValueError, KeyError, TypeError):
            continue  # a line cut short by a crash mid-write
        day['n'] += 1
        day['failed'] += entry.get('exit') == 1
        day['timeout'] += entry.get('exit') == 2
        day['interrupted'] += bool(entry.get('interrupted'))
        if isinstance(entry.get('ms'), (int, float)):
            day['ms'].append(entry['ms'])
    return dict(out)


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else 0


def lines_for(summary, last):
    return [f"{d}  {s['n']:5} commands  {s['failed']:3} failed  {s['timeout']:3} timed out  {s['interrupted']:3} interrupted  "
            f"median {quantile(s['ms'], .5) / 1000:.1f} s  p95 {quantile(s['ms'], .95) / 1000:.1f} s"
            for d, s in sorted(summary.items())[-last:]]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--days', type=int, default=7)
    parser.add_argument('--log', type=Path, default=LOG)
    args = parser.parse_args()
    with open(args.log) as f:
        print('\n'.join(lines_for(days(f), args.days)))


if __name__ == '__main__':
    main()
