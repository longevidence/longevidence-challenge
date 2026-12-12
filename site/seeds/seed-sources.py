"""Seed the registry and count all submissions. On the host run lc-review sources-sync."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'api'))
import engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path, help='Path to the Challenge SQLite database')
    args = parser.parse_args()
    with sqlite3.connect(args.database) as c:
        c.row_factory = sqlite3.Row
        c.execute('BEGIN IMMEDIATE')
        engine.migrate(c)
        summary = engine.sync_sources(c)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
