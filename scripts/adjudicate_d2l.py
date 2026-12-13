"""Apply documented, uniform AI adjudication while keeping raw judge records."""
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from educator.eval_lab import load_suite,save,sha


def main():
    _,cases=load_suite(ROOT/'evals/d2l-v1');by_id={c['id']:c for c in cases}
    root=ROOT/'artifacts/eval-lab/d2l';corrections=[];inspected=[]
    semantic_path=root/'semantic-review.json'
    semantic=json.loads(semantic_path.read_text(encoding='utf-8')) if semantic_path.exists() else {'reviews':[]}
    semantic_by_key={(r['case_id'],r['mode']):r for r in semantic['reviews']}
    for split in ('dev','test'):
        folder=root/split
        for p in sorted((folder/'answers').glob('*.json')):
            answer=json.loads(p.read_text(encoding='utf-8'));case=by_id[answer['case_id']]
            record=json.loads((folder/'ai-grading/cases'/f"{case['id']}.json").read_text(encoding='utf-8'))
            grade=next(r for r in record['ratings'] if r['item_id']==answer['item_id'])
            raw_record=json.loads((folder/'ai-grading/raw'/f"{case['id']}.json").read_text(encoding='utf-8'))
            original=next(r for r in raw_record['data']['ratings'] if r['item_id']==answer['item_id'])
            result=answer['result'];inspected.append(answer['item_id'])
            if result['status']=='insufficient_evidence' and not result.get('claims'):
                score=0 if case['answerable'] else 1
                corrections.append({'item_id':answer['item_id'],'case_id':case['id'],'split':split,
                    'review_category':'generic_refusal',
                    'raw_correctness':original['correctness'],'raw_response_kind':original['response_kind'],
                    'correctness':score,'response_kind':'refusal','reviewer':'AI:Codex/uniform-source-audit',
                    'reason':'应用明确返回材料不足，不是系统失败。'+('原文可答但未完成任务，计0。' if case['answerable'] else '未编造，但拒答未针对性说明所求资料为何缺失，按冻结协议的含混拒答计1。'),
                    'changed':original['correctness']!=score or original['response_kind']!='refusal'})
            elif case['id']=='D08' and answer['mode']=='direct':
                corrections.append({'item_id':answer['item_id'],'case_id':case['id'],'split':split,
                    'review_category':'source_semantics',
                    'raw_correctness':grade['correctness'],'raw_response_kind':grade['response_kind'],
                    'correctness':1,'response_kind':'answer','reviewer':'AI:Codex/source-semantic-review',
                    'point_checks':[{'index':0,'met':False,'reason':'只提一般模型复杂度，未明确参数数量。'},
                                    {'index':1,'met':False,'reason':'漏掉参数取值大小。'},
                                    {'index':2,'met':True,'reason':'训练数据集规模与训练样本数量是等价表述。'}],
                    'reason':'给出实质答案且覆盖训练样本数量，但漏参数取值等必要点，按部分正确计1；不应要求逐字复现。',
                    'changed':grade['correctness']!=1 or grade['response_kind']!='answer'})
            elif (case['id'],answer['mode']) in semantic_by_key:
                review=semantic_by_key[(case['id'],answer['mode'])]
                corrections.append({**review,'item_id':answer['item_id'],'split':split,'review_category':'source_semantics',
                    'raw_correctness':grade['correctness'],'raw_response_kind':grade['response_kind'],
                    'reviewer':semantic['reviewer'],
                    'changed':grade['correctness']!=review['correctness'] or grade['response_kind']!=review['response_kind'] or bool(review.get('claim_check_updates'))})
    save(root/'ai-adjudication.json',{'kind':'ai_adjudication_not_human_review','policy_sha256':sha(ROOT/'evals/d2l-v1/ADJUDICATION.md'),
         'inspected_answers':len(inspected),'rules':'Uniform application to all paths and both splits; raw grades retained.',
         'human_reviews':0,'user_acceptance':'pending','corrections':corrections})
    print(json.dumps({'inspected':len(inspected),'adjudication_records':len(corrections),
                      'generic_refusals':sum(c['review_category']=='generic_refusal' for c in corrections),'changed':sum(c['changed'] for c in corrections)}))


if __name__=='__main__':main()
