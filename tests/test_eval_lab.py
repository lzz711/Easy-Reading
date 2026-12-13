import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from educator.eval_lab import (ROOT,sha,save,load_suite,select_cases,validation_report,prepare_review,
    case_hash,import_annotations,lab_index,ScopedSearch,run_answers,answer_report,RunBudgetExceeded)
from educator.eval_review import render_answer_review
from educator.models import ModelReply,ModelAPIError


class Client:
    provider='fixture';model='test-model';base_url='https://fixture.invalid';thinking='disabled'
    def __init__(self):self.calls=0
    def complete(self,system,payload):
        self.calls+=1
        if 'claims' in payload:
            value={'answerable':True,'checks':[{'claim_index':i,'supported':True,'reason':'测试夹具'} for i in range(len(payload['claims']))]}
        else:
            value={'answerable':True,'claims':[{'text':'这是控制流夹具，不是质量结论。','evidence_ids':[payload['evidence'][0]['id']] if payload['evidence'] else []}],'follow_up':''}
        return ModelReply(value,{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15},.01,self.model)


class EvalLabTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name);self.package=self.root/'package';self.package.mkdir()
        from scripts.build_wealth_eval import build
        base=self.root/'seed'
        with redirect_stdout(StringIO()):build(base)
        self.seed=base;manifest=json.loads((base/'manifest.json').read_text(encoding='utf-8'))
        self.cases=[]
        for split in ('dev','test'):
            row=json.loads((base/f'{split}.jsonl').read_text(encoding='utf-8').splitlines()[0]);self.cases.append(row)
            (self.package/f'{split}.jsonl').write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
            manifest['splits'][split].update(cases=1,sha256=sha(self.package/f'{split}.jsonl'))
        save(self.package/'manifest.json',manifest)

    def change_case(self,split,change):
        path=self.package/f'{split}.jsonl';case=json.loads(path.read_text(encoding='utf-8'));change(case);path.write_text(json.dumps(case,ensure_ascii=False)+'\n',encoding='utf-8')
        manifest=json.loads((self.package/'manifest.json').read_text(encoding='utf-8'));manifest['splits'][split]['sha256']=sha(path);save(self.package/'manifest.json',manifest)

    @staticmethod
    def hits(engine,value,top_k=4):
        from dataclasses import asdict
        engine.diagnostics={'actual':'bm25'}
        return [asdict(next(c for c in engine.base.chunks if c.chapter_id==engine.case['chapter_id']))]

    def run_fixture(self,output=None,client=None,**kwargs):
        with patch.object(ScopedSearch,'search',self.hits):
            return run_answers(self.package,output or self.root/'run',allow_draft=True,retrieval_mode='bm25',client=client or Client(),**kwargs)

    def test_real_draft_package_has_60_exact_source_anchored_cases_and_no_approvals(self):
        report=validation_report(self.seed)
        self.assertEqual(report['counts'],{'dev':20,'test':40});self.assertEqual(report['annotation_status'],{'draft':60})
        self.assertEqual(len(report['pilot_ids']),10)

    def test_fingerprints_bad_spans_and_cross_split_groups_are_rejected(self):
        manifest,cases=load_suite(self.package)
        self.change_case('dev',lambda c:c['evidence_spans'][0].__setitem__(0,c['evidence_spans'][0][0]+1))
        with self.assertRaisesRegex(ValueError,'逐字匹配'):load_suite(self.package)
        self.change_case('dev',lambda c:c['evidence_spans'][0].__setitem__(0,c['evidence_spans'][0][0]-1))
        self.change_case('test',lambda c:c.update(concept_group=cases[0]['concept_group']))
        with self.assertRaisesRegex(ValueError,'主题组'):load_suite(self.package)

    def test_draft_quality_run_and_unreviewed_test_split_are_blocked_before_model_creation(self):
        with patch('educator.eval_lab.ModelClient',side_effect=AssertionError('must not instantiate')):
            with self.assertRaises(ValueError):run_answers(self.package,self.root/'blocked')
            with self.assertRaises(ValueError):run_answers(self.package,self.root/'blocked',split='test',allow_draft=True,pilot=False)

    def test_review_import_requires_real_decision_checks_and_matching_case_version(self):
        manifest,cases=load_suite(self.package);case=cases[0]
        review={'kind':'annotation_reviews','dataset_fingerprint':manifest['_fingerprint'],'reviews':[{
            'case_id':case['id'],'case_hash':case_hash(case),'reviewer':'TEST FIXTURE','decision':'approved',
            'checks':{'answer':True,'evidence':True,'scope':False},'reference_answer':case['reference_answer'],'required_points':case['required_points']}]}
        path=self.root/'review.json';save(path,review)
        with self.assertRaises(ValueError):import_annotations(self.package,path)
        review['reviews'][0]['checks']['scope']=True;save(path,review);report=import_annotations(self.package,path)
        self.assertEqual(report['annotation_status'],{'approved':1,'draft':1});self.assertTrue(list((self.package/'review-history').iterdir()))
        with self.assertRaises(ValueError):import_annotations(self.package,path)

    def test_all_splitters_and_query_results_stay_in_the_selected_chapter(self):
        manifest,cases=load_suite(self.package)
        for strategy in ('fixed','recursive','structure'):
            base=lab_index(manifest,self.root/strategy,strategy)
            self.assertEqual({c.chapter_id for c in base.chunks},{2,3,4})
            engine=ScopedSearch(base,cases[0],tokens=200)
            hits=engine.search('division labour dexterity machinery')
            self.assertTrue(all(h['chapter_id']==2 for h in hits))
            self.assertLessEqual(engine.diagnostics['estimated_context_tokens'],200)

    def test_run_records_actual_calls_and_resume_skips_paid_outputs_without_creating_quality_scores(self):
        client=Client();report=self.run_fixture(client=client)
        self.assertEqual(report['completed_answers'],3);self.assertEqual(client.calls,4)
        self.assertTrue(all(g['graded']==0 and g['human_fully_correct_rate'] is None for g in report['groups']))
        preparation=self.root/'run/retrieval-preparation.json';save(preparation,{'first_run_marker':'keep-first-preparation'})
        second=Client();self.run_fixture(client=second);self.assertEqual(second.calls,0)
        self.assertEqual(json.loads(preparation.read_text(encoding='utf-8')),{'first_run_marker':'keep-first-preparation'})
        self.assertEqual(len(json.loads((self.root/'run/retrieval-preparation-events.json').read_text(encoding='utf-8'))),2)
        page=(self.root/'run/answer-review.html').read_text(encoding='utf-8')
        payload=json.loads(page.split('<script type="application/json" id="data">')[1].split('</script>')[0])
        self.assertTrue(all('mode' not in item and 'model_calls' not in item for item in payload['items']))

    def test_partial_budget_keeps_ledger_and_never_publishes_unverified_partial_draft(self):
        client=Client();report=self.run_fixture(client=client,max_calls=3)
        self.assertEqual(client.calls,3);self.assertTrue(report['stopped'])
        answers=[json.loads(p.read_text(encoding='utf-8')) for p in (self.root/'run/answers').glob('*.json')]
        interrupted=next(a for a in answers if a.get('interrupted'))
        self.assertEqual(interrupted['result']['claims'],[])
        self.assertEqual(sum(g['actual_model_calls'] for g in report['groups']),3)
        again=Client();self.run_fixture(client=again,max_calls=60);self.assertEqual(again.calls,0)

    def test_unknown_inflight_call_refuses_automatic_replay(self):
        self.run_fixture();path=self.root/'run/call-ledger.json';ledger=json.loads(path.read_text());ledger[-1]['status']='started';save(path,ledger)
        with self.assertRaisesRegex(ValueError,'禁止自动重发'):self.run_fixture()

    def test_manual_grade_denominator_and_semantic_support_are_separate_from_id_validity(self):
        self.run_fixture();output=self.root/'run';run=json.loads((output/'run.json').read_text(encoding='utf-8'));answers=[json.loads(p.read_text(encoding='utf-8')) for p in (output/'answers').glob('*.json')]
        target=next(a for a in answers if a['mode']=='rag')
        grades={'kind':'answer_ratings','run_id':run['run_id'],'reviews':[{'item_id':target['item_id'],'reviewer':'TEST FIXTURE','correctness':0,'response_kind':'answer','supported_cited_claims':0}]}
        path=self.root/'ratings.json';save(path,grades);report=answer_report(output,path);rag=next(g for g in report['groups'] if g['mode']=='rag')
        self.assertEqual(rag['graded'],1);self.assertEqual(rag['human_fully_correct_rate'],0)
        self.assertEqual(rag['citation_id_validity'],1);self.assertEqual(rag['citation_support_rate'],0)
        grades['reviews'][0]['supported_cited_claims']=99;save(path,grades)
        with self.assertRaises(ValueError):answer_report(output,path)

    def test_review_page_escapes_script_breakout_and_preparation_makes_no_calls(self):
        with patch('educator.eval_lab.ModelClient',side_effect=AssertionError('local only')):prepare_review(self.package,self.root/'review')
        _,cases=load_suite(self.package)
        answer={'item_id':'anon','case_id':cases[0]['id'],'result':{'status':'unverified','answer':'</script><img src=x onerror=alert(1)>','claims':[],'evidence':[]}}
        page=render_answer_review('test-run',cases,[answer])
        self.assertNotIn('</script><img',page);self.assertIn('\\u003c/script>',page)

    def test_reports_reject_mixed_run_outputs_and_duplicate_cost_attribution(self):
        self.run_fixture();output=self.root/'run';file=next((output/'answers').glob('*.json'));answer=json.loads(file.read_text(encoding='utf-8'))
        copy={**answer,'run_id':'different-run'};save(file,copy)
        with self.assertRaisesRegex(ValueError,'其他实验'):answer_report(output)
        save(file,answer);answers=list((output/'answers').glob('*.json'))
        first=json.loads(answers[0].read_text(encoding='utf-8'));second=json.loads(answers[1].read_text(encoding='utf-8'))
        second.update(ledger_start=first['ledger_start'],ledger_end=first['ledger_end']);save(answers[1],second)
        with self.assertRaisesRegex(ValueError,'归属'):answer_report(output)


if __name__=='__main__':unittest.main()
