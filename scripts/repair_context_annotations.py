"""Keep v1 intact; disclose a post-result AI annotation correction as v2."""
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from educator.web import Workspace


def main():
    original = Path('evals/context-assembly-v1')
    output = Path('evals/context-assembly-v2')
    if output.exists():
        raise ValueError('修订集已存在，不可覆盖')
    manifest = json.loads((original / 'manifest.json').read_text(encoding='utf-8'))
    rows = [json.loads(line) for line in (original / 'cases.jsonl').read_text(encoding='utf-8').splitlines()]
    w = Workspace()
    book = w.book(manifest['book_id'])
    text = Path(book['source']).read_text(encoding='utf-8-sig')
    lines = text.splitlines(keepends=True)
    additions = {
        'context-01': ['步幅则可以在这类情况下提供帮助'],
        'context-03': ['相反，池运算是确定性的'],
        'context-04': ['这意味着汇聚层的输出通道数与输入通道数相同'],
        'context-06': ['这是因为在减去均值之后'],
        'context-09': ['最优序列（ optimal sequence）应该是最大化'],
        'context-10': ['通过灵活地选择束宽'],
        'context-11': ['然后，这h组变换后的查询'],
        'context-13': ['如果我们使用过高的学习率'],
    }
    for row in rows:
        c = w.chapter(book, row['chapter_id'])
        lo = sum(map(len, lines[:c['start_line'] - 1]))
        hi = sum(map(len, lines[:c['end_line']]))
        anchors = [span[0] for span in row['gold_spans']]
        for anchor in additions.get(row['id'], []):
            match = re.search(r'\s*'.join(re.escape(char) for char in anchor if not char.isspace()), text[lo:hi])
            if not match:
                raise ValueError(f"{row['id']}: 修订锚点不存在")
            anchors.append(lo + match.start())
        spans = []
        for a in anchors:
            start = max(lo, text.rfind('。', lo, a) + 1)
            while start < a and text[start].isspace():
                start += 1
            end = text.find('。', a, hi) + 1
            if not start < end <= hi:
                raise ValueError('修订句子无效')
            if [start, end] not in spans:
                spans.append([start, end])
        row.update(gold_spans=spans, evidence_text=[text[a:b] for a, b in spans],
                   annotation_status='ai_revised_after_v1_results_pending_user_review')
    output.mkdir()
    (output / 'cases.jsonl').write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8')
    manifest.update(version=2, dataset_sha256=hashlib.sha256((output / 'cases.jsonl').read_bytes()).hexdigest(),
                    parent_dataset_sha256=manifest['dataset_sha256'], frozen_before_first_comparison=False,
                    correction='v1 anchors sometimes omitted the beginning of a supporting sentence or a necessary subpoint; v2 expands to full source sentences and adds missing subpoint evidence. No algorithm tuning.',
                    limitations='AI-authored, post-result annotation correction. Original split labels retained for traceability; holdout has been exposed and is NOT a fresh independent test. No human review, answer generation or learning validation.')
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Saved annotation correction v2, v1 unchanged')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
