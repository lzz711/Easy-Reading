"""Recompute the published aggregates locally with Python's standard library."""
from pathlib import Path
from statistics import mean
import json

ROOT = Path(__file__).parent / 'results'

def rows(name):
    return [json.loads(x) for x in (ROOT / (name + '.jsonl')).read_text(encoding='utf-8').splitlines()]

def check():
    content = rows('reading')
    for kind in ('brief', 'lesson'):
        batch = [r for r in content if r['kind'] == kind]
        assert len(batch) == len({r['id'] for r in batch}) == 48
        ready = [r for r in batch if r['status'] == 'ready']
        for r in batch:
            ok = (r['status'] == 'ready' and r['scores'].count(2) >= 4 and not r['major_error']
                  and all(r['refs']) and (kind == 'brief' or r['depth']))
            assert ok == r['passed'], r['id']
        support = [x for r in ready for x in (r['support'] or []) if isinstance(x, bool)]
        refs = [x for r in ready for x in r['refs']]
        cost = mean((r['hit'] * .04 + r['miss'] * 2 + r['output'] * 8) / 1e6 for r in ready)
        print(kind, 'qualified', sum(r['passed'] for r in batch), '/',len(batch),
              'first',sum(r['passed'] and r['calls']==1 for r in ready),
              'located',sum(refs),'/',len(refs),'supported',sum(support),'/',len(support),
              'seconds',round(mean(r['seconds'] for r in ready),2),
              'tokens',round(mean(r['tokens'] for r in ready)), 'CNY',round(cost,4))
        if kind == 'brief':
            zh = [r for r in ready if r['book'] in ('朝花夕拾','被讨厌的勇气','动手学深度学习','经济学原理·宏观经济学分册（第5版）')]
            n,d = sum(r['chars'] for r in zh),sum(r['source'] for r in zh)
            print('Chinese',len(zh),n,d,format(n/d,'.1%'))
    for mode in ('bm25','hybrid'):
        batch = [r for r in rows('retrieval') if r['mode']==mode]
        assert len(batch)==len({r['id'] for r in batch})==100
        for r in batch:
            assert len(set(r['gold']) & set(r['retrieved'][:4])) == r['matches'], r['id']
            assert r['matches']/len(r['gold']) == r['recall']
        num = sum(r['matches'] for r in batch)
        den = sum(len(r['retrieved']) for r in batch)
        print(mode,num,den,format(num/den,'.1%'),'recall',format(mean(r['recall'] for r in batch),'.1%'),
              'grounded',sum(bool(r['correct'] and r['supported']) for r in batch),
              'misses',[r['id'] for r in batch if not (r['correct'] and r['supported'])])

if __name__ == '__main__':
    check()

