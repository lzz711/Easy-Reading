"""Source-grounded AI grading of saved answers; separate from human ratings."""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from educator.eval_lab import LoggedClient,load_answers,load_suite,save,sha,timestamp
from educator.eval_review import chapter_context
from educator.models import ModelClient


def payload_for(case,answers,context):
    responses=[]
    for a in answers:
        r=a['result'];claims=r.get('claims',[])
        responses.append({'item_id':a['item_id'],
            'response':r.get('answer') or '\n'.join(c['text'] for c in claims) or r.get('message') or ('应用返回：材料不足，未发布回答。' if r['status']=='insufficient_evidence' else '应用未生成公开回答。'),
            'claims':claims,'cited_evidence':[{'id':e['id'],'text':e['text']} for e in r.get('evidence',[])]})
    responses.sort(key=lambda r:sha(['judge-order-v1',r['item_id']]))
    return {'question':case['question'],'history':case['history'],'answerable':case['answerable'],
            'reference_answer':case['reference_answer'],'required_points':case['required_points'],
            'section':case['chapter_title'],'section_text':context[str(case['chapter_id'])],
            'responses':responses}


def validate_grades(data,payload):
    rows=data.get('ratings')
    expected={r['item_id']:r for r in payload['responses']}
    if not isinstance(rows,list) or len(rows)!=len(expected) or {r.get('item_id') for r in rows}!=set(expected):
        raise ValueError('Judge did not return exactly the requested items.')
    for row in rows:
        if row.get('reference_issue') is None:
            row['reference_issue']=''
            row.setdefault('format_normalizations',[]).append('missing_reference_issue_to_empty')
        if type(row.get('correctness')) is not int or row['correctness'] not in {0,1,2} or row.get('response_kind') not in {'answer','refusal','unclear'}:
            raise ValueError('Invalid score or response behavior.')
        for field,n in [('point_checks',len(payload['required_points'])),('claim_checks',len(expected[row['item_id']]['claims']))]:
            checks=row.get(field)
            if not isinstance(checks,list) or len(checks)!=n or {r.get('index') for r in checks}!=set(range(n)):
                raise ValueError('Missing or duplicate point/claim check.')
            for check in checks:
                key='met' if field=='point_checks' else 'supported_in_section'
                if type(check.get(key)) is not bool or not isinstance(check.get('reason'),str):raise ValueError('Invalid check.')
        for check in row['claim_checks']:
            cited=bool(expected[row['item_id']]['claims'][check['index']].get('evidence_ids'))
            value=check.get('supported_by_citation')
            if (cited and type(value) is not bool) or (not cited and value is not None):raise ValueError('Citation applicability mismatch.')
        if not isinstance(row.get('rationale'),str) or not isinstance(row.get('reference_issue'),str) or not isinstance(row.get('error_tags'),list):
            raise ValueError('Missing review reasoning.')
    return rows


def grade(output,timeout=75,max_seconds=2400,allow_partial=False):
    output=Path(output);run=json.loads((output/'run.json').read_text(encoding='utf-8'))
    cases=json.loads((output/'cases.json').read_text(encoding='utf-8'))
    answers=load_answers(output,run['run_id'],run['config'])
    if len(answers)!=len(cases)*3 and not allow_partial:raise ValueError('Generation is incomplete; do not silently omit missing outputs.')
    planned_questions=len(cases)
    if allow_partial:
        cases=[c for c in cases if {a['mode'] for a in answers if a['case_id']==c['id']}=={'direct','rag','verified'}]
    manifest,_=load_suite(ROOT/'evals/d2l-v1')
    if manifest['_fingerprint']!=run['config']['dataset_fingerprint']:raise ValueError('Dataset changed after generation.')
    context=chapter_context(manifest)
    prompt=(ROOT/'evals/d2l-v1/JUDGE_PROMPT.txt').read_text(encoding='utf-8')
    client=ModelClient();client.timeout=timeout
    config={'run_id':run['run_id'],'judge_model':client.model,'judge_provider':client.provider,
            'judge_prompt_sha256':sha(prompt),'protocol_sha256':sha(ROOT/'evals/d2l-v1/PROTOCOL.md'),
            'method':'ai_source_judge_anonymous_per_question','human_ratings':0,'user_acceptance':'pending'}
    root=output/'ai-grading';root.mkdir(parents=True,exist_ok=True)
    if (root/'config.json').exists() and json.loads((root/'config.json').read_text(encoding='utf-8'))!=config:
        raise ValueError('Judge configuration changed; use a separate version.')
    save(root/'config.json',config)
    ledger=json.loads((root/'call-ledger.json').read_text(encoding='utf-8')) if (root/'call-ledger.json').exists() else []
    if any(e['status']=='started' for e in ledger):raise ValueError('Unknown in-flight judge call; automatic replay prohibited.')
    logged=LoggedClient(client,ledger,root/'call-ledger.json',planned_questions,max_seconds)
    for case in cases:
        path=root/'cases'/f"{case['id']}.json"
        if path.exists():continue
        group=[a for a in answers if a['case_id']==case['id']]
        payload=payload_for(case,group,context);before=len(ledger);started=time.perf_counter()
        try:
            raw_path=root/'raw'/f"{case['id']}.json"
            if raw_path.exists():
                raw=json.loads(raw_path.read_text(encoding='utf-8'))
                if raw['payload_sha256']!=sha(payload):raise ValueError('Saved raw judge payload differs; explicit AI audit is required, not automatic replay.')
                before=raw['ledger_start'];raw_end=raw['ledger_end']
            else:
                reply=logged.complete(prompt,payload)
                raw={'payload_sha256':sha(payload),'data':reply.data,'usage':reply.usage,'model':reply.model,
                     'ledger_start':before,'ledger_end':len(ledger),'elapsed_seconds':time.perf_counter()-started}
                save(raw_path,raw);raw_end=len(ledger)
            rows=validate_grades(raw['data'],payload)
            save(path,{'case_id':case['id'],'run_id':run['run_id'],'review_type':'ai','reviewer':f"AI:{raw['model']}",
                       'payload_sha256':sha(payload),'ratings':rows,'ledger_start':before,'ledger_end':raw_end,
                       'usage':raw['usage'],'elapsed_seconds':raw['elapsed_seconds'],'created_at':timestamp(),
                       'human_approved':False,'user_acceptance':'pending'})
            print(f"AI graded {case['id']}: {len(rows)} answers",flush=True)
        except Exception as exc:
            save(root/'grading-error.json',{'case_id':case['id'],'exception':type(exc).__name__,'message':str(exc),
                 'ledger_start':before,'ledger_end':len(ledger),'automatic_replay':False})
            raise
    paths=list((root/'cases').glob('*.json'))
    save(root/'progress.json',{'completed_questions':len(paths),'planned_questions':planned_questions,
                             'judge_calls':len(ledger),'human_ratings':0,'user_acceptance':'pending'})
    print(json.dumps({'completed_questions':len(paths),'judge_calls':len(ledger)},ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output');p.add_argument('--timeout',type=int,default=75)
    p.add_argument('--allow-partial',action='store_true',help='Only grade already complete three-path cases; final report still requires every answer.')
    a=p.parse_args();sys.stdout.reconfigure(encoding='utf-8');grade(a.output,a.timeout,allow_partial=a.allow_partial)
