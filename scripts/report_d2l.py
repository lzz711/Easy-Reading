"""Export AI evaluation results, paired comparisons, and a user acceptance page."""
from collections import Counter
import csv
import io
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from educator.eval_lab import load_answers,load_suite,mean,p95,save,sha
from pipeline_utils import atomic_text


def csv_file(path,rows):
    output=io.StringIO(newline='');writer=csv.DictWriter(output,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    atomic_text(path,'\ufeff'+output.getvalue())


def summarize(rows):
    positive=[r for r in rows if r['answerable']];negative=[r for r in rows if not r['answerable']]
    cited=sum(r['cited_claims'] for r in rows);supported=sum(r['supported_cited_claims'] for r in rows)
    claims=sum(r['claims_count'] for r in rows)
    return {'n':len(rows),'answerable_n':len(positive),'unanswerable_n':len(negative),
        'fully_correct_n':sum(r['ai_correctness']==2 for r in rows),'ai_fully_correct_rate':mean([r['ai_correctness']==2 for r in rows]),
        'ai_raw_fully_correct_n':sum(r['ai_raw_correctness']==2 for r in rows),
        'ai_raw_fully_correct_rate':mean([r['ai_raw_correctness']==2 for r in rows]),
        'ai_mean_score':mean([r['ai_correctness'] for r in rows]),
        'answerable_fully_correct_n':sum(r['ai_correctness']==2 for r in positive),
        'answerable_fully_correct_rate':mean([r['ai_correctness']==2 for r in positive]),
        'false_refusal_n':sum(r['ai_response_kind']=='refusal' for r in positive),
        'ai_false_refusal_rate':mean([r['ai_response_kind']=='refusal' for r in positive]),
        'negative_answer_n':sum(r['ai_response_kind']=='answer' for r in negative),
        'ai_unanswerable_answer_rate':mean([r['ai_response_kind']=='answer' for r in negative]),
        'negative_correct_refusal_n':sum(r['ai_correctness']==2 and r['ai_response_kind']=='refusal' for r in negative),
        'ai_citation_support_rate':supported/cited if cited else None,'cited_claims':cited,'supported_cited_claims':supported,
        'claims_count':claims,'citation_coverage_rate':cited/claims if claims else None,
        'model_error_n':sum(r['system_status']=='model_error' for r in rows),
        'mean_seconds':mean([r['elapsed_seconds'] for r in rows]),'p95_seconds':p95([r['elapsed_seconds'] for r in rows]),
        'generation_calls':sum(r['generation_calls'] for r in rows),
        'human_correctness_rate':None,'user_acceptance':'pending'}


def main():
    package=ROOT/'evals/d2l-v1';manifest,cases=load_suite(package);by_id={c['id']:c for c in cases}
    root=ROOT/'artifacts/eval-lab/d2l';rows=[];details={};judge_usage=Counter();generation_usage=Counter();run_ids={};provenance={}
    adjudication=json.loads((root/'ai-adjudication.json').read_text(encoding='utf-8'))
    if adjudication['policy_sha256']!=sha(package/'ADJUDICATION.md'):raise ValueError('AI adjudication policy changed.')
    corrections={c['item_id']:c for c in adjudication['corrections']}
    for split in ('dev','test'):
        output=root/split;run=json.loads((output/'run.json').read_text(encoding='utf-8'));run_ids[split]=run['run_id']
        if run['config']['dataset_fingerprint']!=manifest['_fingerprint']:raise ValueError('Different dataset version.')
        snapshot=json.loads((output/'cases.json').read_text(encoding='utf-8'))
        if sha(snapshot)!=run['config']['cases_sha256'] or any(c!=by_id[c['id']] for c in snapshot):raise ValueError('Reference snapshot changed.')
        answers=load_answers(output,run['run_id'],run['config']);expected=[c for c in cases if c['split']==split]
        if len(answers)!=len(expected)*3:raise ValueError('Missing generated answers.')
        config=json.loads((output/'ai-grading/config.json').read_text(encoding='utf-8'))
        if config['judge_prompt_sha256']!=sha((package/'JUDGE_PROMPT.txt').read_text(encoding='utf-8')) or config['protocol_sha256']!=sha(package/'PROTOCOL.md'):
            raise ValueError('Judge or protocol changed after scoring.')
        grades={};raw_grades={}
        for case in expected:
            path=output/'ai-grading/cases'/f"{case['id']}.json";review=json.loads(path.read_text(encoding='utf-8'))
            if review['run_id']!=run['run_id'] or review['review_type']!='ai':raise ValueError('Wrong grade provenance.')
            for rating in review['ratings']:
                if rating['item_id'] in grades:raise ValueError('Duplicate grade.')
                grades[rating['item_id']]=rating
            raw=json.loads((output/'ai-grading/raw'/f"{case['id']}.json").read_text(encoding='utf-8'))
            raw_grades.update({r['item_id']:r for r in raw['data']['ratings']})
        if set(grades)!={a['item_id'] for a in answers}:raise ValueError('Missing or unrelated AI grades.')
        for ledger_path,target in [(output/'call-ledger.json',generation_usage),(output/'ai-grading/call-ledger.json',judge_usage)]:
            ledger=json.loads(ledger_path.read_text(encoding='utf-8'))
            if any(e['status']!='complete' for e in ledger):raise ValueError('Unfinished or failed billed call: report separately before finalizing.')
            for e in ledger:
                for key in ('prompt_tokens','completion_tokens','total_tokens'):target[key]+=e.get('usage',{}).get(key,0)
        for answer in answers:
            case=by_id[answer['case_id']];rating=grades[answer['item_id']];original=raw_grades[answer['item_id']];result=answer['result'];claims=result.get('claims',[])
            correction=corrections.get(answer['item_id'])
            checks={v['index']:v for v in rating['claim_checks']}
            raw_checks=dict(checks)
            if correction:
                checks.update({v['index']:v for v in correction.get('claim_check_updates',[])})
            cited=[(i,c) for i,c in enumerate(claims) if c.get('evidence_ids')]
            evidence_ids={e['id'] for e in result.get('evidence',[])}
            supported=sum(checks[i]['supported_by_citation'] and all(e in evidence_ids for e in c['evidence_ids']) for i,c in cited)
            row={'case_id':case['id'],'split':split,'section':case['chapter_title'],'category':case['category'],
                 'answerable':case['answerable'],'mode':answer['mode'],'item_id':answer['item_id'],
                 'ai_raw_correctness':original['correctness'],'ai_raw_response_kind':original['response_kind'],
                 'ai_correctness':correction['correctness'] if correction else rating['correctness'],
                 'ai_response_kind':correction['response_kind'] if correction else rating['response_kind'],
                 'system_status':result['status'],'claims_count':len(claims),'cited_claims':len(cited),'supported_cited_claims':supported,
                 'ai_raw_supported_cited_claims':sum(raw_checks[i]['supported_by_citation'] is True for i,c in cited),
                 'elapsed_seconds':result['elapsed_seconds'],'generation_calls':answer['ledger_end']-answer['ledger_start'],
                 'ai_rationale':correction['reason'] if correction else rating['rationale'],
                 'ai_raw_rationale':original['rationale'],'ai_adjudication_note':correction['reason'] if correction else '',
                 'ai_reference_issue':rating['reference_issue'],
                 'error_tags':' | '.join(rating['error_tags']),'human_score':'','user_acceptance':'pending'}
            rows.append(row)
            details.setdefault(case['id'],{'case':case,'responses':[]})['responses'].append({**row,
                'text':result.get('answer') or '\n'.join(c['text'] for c in claims) or result.get('message') or '材料不足，未发布回答。',
                'claims':claims,'actual_evidence':[{'id':e['id'],'text':e['text'],'start_line':e.get('start_line')} for e in result.get('evidence',[])],
                'point_checks':correction.get('point_checks',rating['point_checks']) if correction else rating['point_checks'],
                'claim_checks':list(checks.values()),'ai_raw_claim_checks':rating['claim_checks']})
        provenance[split]={'run_id':run['run_id'],'judge':config,
                           'generation_calls':len(json.loads((output/'call-ledger.json').read_text(encoding='utf-8'))),
                           'judge_calls':len(json.loads((output/'ai-grading/call-ledger.json').read_text(encoding='utf-8'))),
                           'retrieval_preparation':json.loads((output/'retrieval-preparation.json').read_text(encoding='utf-8'))}
    summaries=[{'split':split,'mode':mode,**summarize([r for r in rows if r['mode']==mode and (split=='all' or r['split']==split)])}
               for split in ('dev','test','all') for mode in ('direct','rag','verified')]
    stratified=[]
    for dimension in ('section','category'):
        for split in ('dev','test'):
            for value in sorted({r[dimension] for r in rows if r['split']==split}):
                for mode in ('direct','rag','verified'):
                    selected=[r for r in rows if r['split']==split and r[dimension]==value and r['mode']==mode]
                    stratified.append({'dimension':dimension,'value':value,'split':split,'mode':mode,**summarize(selected)})
    paired=[]
    for split in ('dev','test'):
        for first,second in [('direct','rag'),('rag','verified')]:
            deltas=[]
            for c in [c for c in cases if c['split']==split]:
                scores={r['mode']:r['ai_correctness'] for r in rows if r['case_id']==c['id']}
                deltas.append({'case_id':c['id'],'delta':scores[second]-scores[first]})
            paired.append({'split':split,'comparison':f'{second} - {first}','n':len(deltas),
                           'improved':sum(d['delta']>0 for d in deltas),'regressed':sum(d['delta']<0 for d in deltas),
                           'tied':sum(d['delta']==0 for d in deltas),'cases':deltas})
    retrieval=json.loads((root/'retrieval-dev/retrieval-report.json').read_text(encoding='utf-8'))
    if retrieval['dataset_fingerprint']!=manifest['_fingerprint']:raise ValueError('Wrong retrieval report.')
    report={'kind':'ai_evaluation_pending_user_acceptance','as_of':'2026-11-02','book':manifest['book_title'],
            'dataset_fingerprint':manifest['_fingerprint'],'source_pdf':manifest['source_pdf'],'scope':manifest['scope'],
            'questions':len(cases),'generated_answers':len(rows),'ai_graded_answers':len(rows),'human_graded_answers':0,
            'summary':summaries,'stratified':stratified,'paired':paired,'generation_usage':dict(generation_usage),'judge_usage':dict(judge_usage),
            'provenance':provenance,'retrieval_dev':{k:v for k,v in retrieval.items() if k!='rows'},
            'ai_adjudication':adjudication,
            'retrieval_rows':[{k:v for k,v in r.items() if k!='cases'} for r in retrieval['rows']],
            'reference_issue_items':[r['item_id'] for r in rows if r['ai_reference_issue'].strip()],
            'warning':'AI出题、AI源文复核、同源模型AI评分；尚未经用户验收，不是独立人工正确率或学习收益。',
            'limitations':['已知正确小节，不测全书路由；六小节并非全书797页。','小节隔离，仍属同书相关主题；未证明跨书泛化。',
                           '6道预设历史追问，不是完整连续多轮教学实验。','经典公开教材可能被预训练接触，无法排除。',
                           '同源模型裁判与出题复核有偏差；匿名呈现不能保证严格双盲。','小样本且同小节相关，不声称统计显著。',
                           '只报告服务返回用量；未核实单价，不推算人民币。']}
    ordered=sorted(details.values(),key=lambda v:(v['case']['split']=='test',int(v['case']['id'][1:])))
    save(root/'ai-evaluation.json',report);save(root/'acceptance-data.json',{'report':report,'cases':ordered})
    csv_file(root/'scores.csv',sorted(rows,key=lambda r:(r['case_id'],r['mode'])))
    csv_file(root/'summary.csv',summaries)
    csv_file(root/'stratified.csv',stratified)
    csv_file(root/'question-bank.csv',[{'id':c['id'],'split':c['split'],'section':c['chapter_title'],'category':c['category'],
        'answerable':c['answerable'],'question':c['question'],'reference_answer':c['reference_answer'],
        'required_points':' | '.join(c['required_points']),'pdf_pages':','.join(map(str,c['source_pdf_pages'])),
        'label_review_type':'ai','user_acceptance':'pending'} for c in cases])
    template=(ROOT/'frontend/d2l-acceptance.html').read_text(encoding='utf-8')
    data=json.dumps({'report':report,'cases':ordered},ensure_ascii=False).replace('<','\\u003c').replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    atomic_text(root/'index.html',template.replace('__D2L_DATA__',data))
    print(json.dumps({'questions':len(cases),'answers':len(rows),'reference_issue_items':len(report['reference_issue_items']),
                      'summary':[s for s in summaries if s['split']=='test'],'paired':[{k:v for k,v in p.items() if k!='cases'} for p in paired]},ensure_ascii=False,indent=2))


if __name__=='__main__':sys.stdout.reconfigure(encoding='utf-8');main()
