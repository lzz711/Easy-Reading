"""Build the optional ECDICT lookup database from a pinned upstream CSV."""
import csv
import argparse
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / '.educator' / 'web'
REV = '39cfb9672c0906b63569e0453c2e6abfb9ab182a'
BASE = f'https://raw.githubusercontent.com/skywind3000/ECDICT/{REV}/'
COMPACT_REV = '1ea5b3514691545174ed81466c6199e93a6f43ae'
COMPACT_BLOB = 'c508a7ae7996ad2b7801e78e94a7a0b25c683861'
COMPACT_BASE = f'https://raw.githubusercontent.com/shine11224/EchoLingo/{COMPACT_REV}/resources/ecdict/gloss_compact.db'


def download(name, limit):
    with urllib.request.urlopen(BASE + name, timeout=45) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'Unexpected size for {name}')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compact-file', type=Path, help='Use the verified, first-sense ECDICT extract referenced in the documentation.')
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    destination = ROOT / 'ecdict.sqlite'
    if destination.exists():
        print('Dictionary already installed.')
        return
    if args.compact_file:
        source = args.compact_file.read_bytes()
        if len(source)!=6496256 or hashlib.sha1(f'blob {len(source)}\0'.encode()+source).hexdigest()!=COMPACT_BLOB:
            raise ValueError('Compact dictionary differs from the pinned GitHub blob')
    else:
        source = download('ecdict.csv', 120_000_000)
    license_text = download('LICENSE', 50_000)
    temp = ROOT / 'ecdict.building.sqlite'
    if temp.exists():
        raise RuntimeError('Dictionary build file already exists')
    try:
        db = sqlite3.connect(temp)
        try:
            with db:
                db.execute('CREATE TABLE stardict (word TEXT PRIMARY KEY COLLATE NOCASE, phonetic TEXT, translation TEXT, definition TEXT, exchange TEXT) WITHOUT ROWID')
                if args.compact_file:
                    with closing(sqlite3.connect(args.compact_file.resolve().as_uri()+'?mode=ro',uri=True)) as compact:
                        if compact.execute('PRAGMA quick_check').fetchone()!=('ok',):
                            raise ValueError('Compact dictionary is corrupt')
                        rows = compact.execute("SELECT word,'',zh,'','' FROM gloss")
                        db.executemany('INSERT OR IGNORE INTO stardict VALUES(?,?,?,?,?)', rows)
                else:
                    rows = csv.DictReader(io.StringIO(source.decode('utf-8-sig')))
                    fields = ('word','phonetic','translation','definition','exchange')
                    db.executemany('INSERT OR IGNORE INTO stardict VALUES(?,?,?,?,?)',
                                   (tuple((row[k] or '').replace('\\n','\n') for k in fields) for row in rows if row['word']))
                count = db.execute('SELECT count(*) FROM stardict').fetchone()[0]
        finally:
            db.close()
        if count < 10_000:
            raise ValueError('Unexpected entry count')
        (ROOT / 'ecdict-LICENSE.txt').write_bytes(license_text)
        (ROOT / 'ecdict-source.json').write_text(json.dumps({'revision':COMPACT_REV if args.compact_file else REV,
            'source':COMPACT_BASE if args.compact_file else BASE+'ecdict.csv',
            'sha256':hashlib.sha256(source).hexdigest(), 'entries':count,
            'coverage':'compact first-sense only' if args.compact_file else 'source CSV'},indent=2), encoding='utf8')
        temp.replace(destination)
        print(f'Installed {count:,} ECDICT entries.')
    finally:
        temp.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
