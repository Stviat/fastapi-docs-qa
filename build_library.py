"""Export the fixed corpus for read-only browsing; never include runtime files."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parent
CATEGORIES = [('official_doc', '官方文档', 'DOC'),
              ('official_source', '源码', 'SRC'),
              ('historical_issue', '历史 Issue', 'ISSUE')]

def build():
    corpus = ROOT / 'corpus'
    manifest = corpus / 'data/fastapi/manifest.jsonl'
    rows = [json.loads(line) for line in manifest.read_text(encoding='utf-8').splitlines() if line.strip()]
    out = ROOT / 'public/library'
    out.mkdir(parents=True, exist_ok=True)
    records, categories = [], []
    assert len({r['doc_id'] for r in rows}) == len(rows)
    assert {r['source_type'] for r in rows} <= {c[0] for c in CATEGORIES}
    for kind, label, prefix in CATEGORIES:
        group = sorted((r for r in rows if r['source_type'] == kind),
                       key=lambda r: int(r['doc_id'].rsplit('-', 1)[1]) if kind == 'historical_issue' else r['doc_id'])
        categories.append({'id': kind, 'label': label, 'count': len(group)})
        for index, row in enumerate(group, 1):
            path = (corpus / row['local_path']).resolve()
            assert path.is_relative_to(corpus.resolve())
            # The retrieval loader hashes text with universal newline normalization.
            raw = path.read_text(encoding='utf-8').encode('utf-8')
            assert hashlib.sha256(raw).hexdigest() == row['content_sha256'], row['doc_id']
            record = {key: row.get(key) for key in ('doc_id', 'title', 'source_type', 'source_url',
                'source_version', 'source_commit', 'source_path', 'version_note', 'comments_complete', 'comments_collected')}
            record.update(number=f'{prefix}-{index:03d}', category_label=label, characters=len(raw.decode('utf-8')))
            records.append(record)
            (out / (record['number'] + '.json')).write_text(json.dumps({**record, 'text': raw.decode('utf-8')},
                ensure_ascii=False), encoding='utf-8')
    catalog = {'version': 'fastapi-corpus-v2', 'total': len(records), 'categories': categories, 'records': records,
               'manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest()}
    (out / 'index.json').write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    print(f'Library: {len(records)} documents, verified against corpus hashes.')

if __name__ == '__main__':
    build()
