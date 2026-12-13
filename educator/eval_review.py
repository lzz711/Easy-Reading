"""Offline review pages: labels and human ratings are never synthesized."""
import json
from pathlib import Path
from educator.eval_lab import ROOT, case_hash


def page(payload):
    template=(ROOT/'frontend/eval-review.html').read_text(encoding='utf-8')
    data=json.dumps(payload,ensure_ascii=False).replace('<','\\u003c').replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    return template.replace('__EVAL_DATA__',data)


def evidence(case,text):
    return [{'text':snippet,'start_line':text.count('\n',0,span[0])+1,'end_line':text.count('\n',0,span[1]-1)+1}
            for snippet,span in zip(case['evidence_text'],case['evidence_spans'])]


def chapter_context(manifest):
    lines=Path(manifest['_source']).read_text(encoding='utf-8-sig').splitlines()
    return {str(ch['id']):'\n'.join(f'L{n} {lines[n-1]}' for n in range(ch['start_line'],ch['end_line']+1)) for ch in manifest['chapters']}


def render_annotation_review(manifest,cases):
    text=Path(manifest['_source']).read_text(encoding='utf-8-sig')
    return page({'kind':'annotation_reviews','dataset_fingerprint':manifest['_fingerprint'],'name':manifest['name'],'chapters':chapter_context(manifest),
                 'items':[{**case,'case_hash':case_hash(case),'gold_evidence':evidence(case,text)} for case in cases]})


def render_answer_review(run_id,cases,answers,chapters=None):
    by_id={c['id']:c for c in cases};items=[]
    for answer in answers:
        case=by_id[answer['case_id']];result=answer['result']
        items.append({'item_id':answer['item_id'],'case_id':case['id'],'split':case['split'],'chapter_id':case['chapter_id'],'chapter_title':case['chapter_title'],
          'category':case['category'],'question':case['question'],'history':case['history'],'answerable':case['answerable'],
          'reference_answer':case['reference_answer'],'required_points':case['required_points'],
          'annotation_status':case['annotation_status'],'gold_evidence':[{'text':v} for v in case['evidence_text']],
          'response':result.get('answer') or '\n'.join(c['text'] for c in result.get('claims',[])) or result.get('message') or ('应用返回：材料不足，未发布回答。' if result['status']=='insufficient_evidence' else '应用未生成公开回答。'),
          'response_claims':result.get('claims',[]),'response_evidence':result.get('evidence',[]),
          'follow_up':result.get('follow_up','')})
    # Stable mixed order without labels, keeping mapping solely in blind-map.json.
    items.sort(key=lambda item:item['item_id'])
    return page({'kind':'answer_ratings','run_id':run_id,'name':'开发题回答复核','items':items,'chapters':chapters or {}})


def render_report(report):
    template=(ROOT/'frontend/eval-report.html').read_text(encoding='utf-8')
    data=json.dumps(report,ensure_ascii=False).replace('<','\\u003c').replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    return template.replace('__EVAL_DATA__',data)
