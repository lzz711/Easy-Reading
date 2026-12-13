"""Reviewable, source-fingerprinted evaluation. No automatic semantic grading."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import time

from educator.context import TokenCounter, validate_messages
from educator.models import ModelClient
from educator.pipeline import run_question
from educator.retrieval import build_index, Retriever
from educator.retrieval_benchmark import span_coverage
from educator.vector_search import EmbeddingClient, VectorCache, HybridSearch, Reranker
from pipeline_utils import atomic_text

ROOT=Path(__file__).resolve().parents[1]
WARNING='候选标注待独立人工复核；本结果用于流程检查，不能宣传回答正确率提升或学习效果。'


def sha(value):
    if isinstance(value,Path):return hashlib.sha256(value.read_bytes()).hexdigest()
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def save(path,value):atomic_text(Path(path),json.dumps(value,ensure_ascii=False,indent=2))
def timestamp():return datetime.now(timezone.utc).isoformat()


def case_hash(case):
    return sha({k:v for k,v in case.items() if k not in {'annotation_status','reviewer','review_notes'}})


def load_suite(package):
    package=Path(package).resolve();manifest=json.loads((package/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('version')!=1:raise ValueError('不支持的评测集版本')
    source=(ROOT/manifest['source']).resolve()
    if not source.is_relative_to(ROOT) or source.suffix!='.md' or sha(source)!=manifest['source_sha256']:
        raise ValueError('原书位置或指纹不匹配，禁止沿用旧标注')
    text=source.read_text(encoding='utf-8-sig');cases=[]
    chapters={ch['id']:ch for ch in manifest['chapters']}
    groups={}
    for split,entry in manifest['splits'].items():
        path=(package/entry['file']).resolve()
        if not path.is_relative_to(package) or sha(path)!=entry['sha256']:raise ValueError('题目文件指纹变化，请显式更新评测集版本')
        rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if len(rows)!=entry['cases']:raise ValueError('题目数量不符')
        for case in rows:
            if case.get('split')!=split or case.get('chapter_id') not in chapters:raise ValueError('题目分组或章节无效')
            if type(case.get('answerable')) is not bool or not isinstance(case.get('reference_answer'),str) or not case['reference_answer'].strip():raise ValueError('需要明确的可答性和参考答案')
            points=case.get('required_points')
            if not isinstance(points,list) or not points or any(not isinstance(v,str) or not v.strip() for v in points):raise ValueError('评分要点不能为空')
            validate_messages([*case.get('history',[]),{'role':'user','content':case['question']}])
            ch=chapters[case['chapter_id']]
            if case.get('chapter_lines')!=[ch['start_line'],ch['end_line']]:raise ValueError('题目范围与章节不符')
            snippets,spans=case.get('evidence_text'),case.get('evidence_spans')
            if not isinstance(snippets,list) or not isinstance(spans,list) or len(snippets)!=len(spans) or bool(spans)!=case['answerable']:raise ValueError('可答性与证据数量不符')
            for snippet,pair in zip(snippets,spans):
                if not isinstance(snippet,str) or not snippet or not isinstance(pair,list) or len(pair)!=2 or any(type(n) is not int for n in pair):raise ValueError('证据格式无效')
                a,b=pair
                if not 0<=a<b<=len(text) or text[a:b]!=snippet:raise ValueError('证据不再逐字匹配原书')
                if not ch['start_line']<=text.count('\n',0,a)+1<=text.count('\n',0,b-1)+1<=ch['end_line']:raise ValueError('证据跨出当前章节')
            if case.get('annotation_status') not in {'draft','approved','rejected','ai_reviewed'}:raise ValueError('标注状态无效')
            if case['annotation_status']=='approved' and not case.get('reviewer','').strip():raise ValueError('批准标注需记录复核者')
            if case['annotation_status']=='ai_reviewed' and (case.get('review_method')!='ai' or not case.get('reviewer','').startswith('AI:') or case.get('review_checks')!={'answer':True,'evidence':True,'scope':True}):
                raise ValueError('AI复核必须明确身份、方式及三项检查，不能冒充人工批准')
            group=case.get('concept_group')
            if not isinstance(group,str) or not group:raise ValueError('缺少题目主题组')
            if group in groups and groups[group]!=split:raise ValueError('同一主题组不能跨开发集和测试集')
            groups[group]=split
        cases.extend(rows)
    if len({c['id'] for c in cases})!=len(cases) or len({(c['question'],c['chapter_id']) for c in cases})!=len(cases):raise ValueError('题目id或同章问题重复')
    manifest['_package']=str(package);manifest['_source']=str(source)
    manifest['_fingerprint']=sha({k:v for k,v in manifest.items() if not k.startswith('_')})
    return manifest,cases


def select_cases(cases,split='dev',pilot=False,allow_draft=False,allow_ai_reviewed=False):
    rows=[c for c in cases if c['split']==split and (not pilot or c.get('pilot'))]
    if not rows:raise ValueError('未选中题目')
    if split=='test' and (pilot or allow_draft):raise ValueError('候选测试集必须先独立复核，且不得作为pilot调试')
    if any(c['annotation_status']=='rejected' for c in rows):raise ValueError('选中的题目包含已驳回标注')
    accepted={'approved','ai_reviewed'} if allow_ai_reviewed else {'approved'}
    if not allow_draft and any(c['annotation_status'] not in accepted for c in rows):raise ValueError('请先人工复核；AI复核需显式允许，开发工程试跑可使用--allow-draft')
    return rows


def label_warning(cases,allow_draft=False):
    if any(c['annotation_status']=='ai_reviewed' for c in cases):
        return 'AI复核标签与AI评分实验；不是独立人工金标，用户最终验收待完成。'
    return WARNING if allow_draft else '人工批准标签的小样本对照，不代表真实学习效果。'


def validation_report(package):
    manifest,cases=load_suite(package)
    return {'dataset':manifest['name'],'fingerprint':manifest['_fingerprint'],'source_sha256':manifest['source_sha256'],
            'counts':dict(Counter(c['split'] for c in cases)),'chapters':dict(Counter(str(c['chapter_id']) for c in cases)),
            'categories':dict(Counter(c['category'] for c in cases)),'annotation_status':dict(Counter(c['annotation_status'] for c in cases)),
            'pilot_ids':[c['id'] for c in cases if c.get('pilot')], 'evidence_exact_match':True,'warning':label_warning(cases,any(c['annotation_status']=='draft' for c in cases))}


def prepare_review(package,output):
    from educator.eval_review import render_annotation_review
    manifest,cases=load_suite(package);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    report=validation_report(package);save(output/'dataset-validation.json',report)
    atomic_text(output/'annotation-review.html',render_annotation_review(manifest,cases))
    atomic_text(output/'index.html',(ROOT/'frontend/eval-index.html').read_text(encoding='utf-8'))
    return report


def import_annotations(package,review_file):
    manifest,cases=load_suite(package);patch=json.loads(Path(review_file).read_text(encoding='utf-8'))
    if patch.get('kind')!='annotation_reviews' or patch.get('dataset_fingerprint')!=manifest['_fingerprint']:raise ValueError('复核文件与当前题目版本不匹配')
    by_id={c['id']:c for c in cases};seen=set()
    for item in patch.get('reviews',[]):
        if item.get('case_id') not in by_id or item['case_id'] in seen:raise ValueError('复核id未知或重复')
        seen.add(item['case_id']);case=by_id[item['case_id']]
        if item.get('case_hash')!=case_hash(case):raise ValueError('复核内容对应旧题目')
        if item.get('decision') not in {'approved','rejected'} or not isinstance(item.get('reviewer'),str) or not item['reviewer'].strip():raise ValueError('需填写复核者和明确决定')
        if item['decision']=='approved' and item.get('checks')!={'answer':True,'evidence':True,'scope':True}:raise ValueError('批准前必须确认答案、证据和范围')
        answer,points=item.get('reference_answer'),item.get('required_points')
        if not isinstance(answer,str) or not answer.strip() or len(answer)>5000 or not isinstance(points,list) or not points or any(not isinstance(p,str) or not p.strip() or len(p)>1000 for p in points):raise ValueError('修订答案或评分要点无效')
        if not isinstance(item.get('notes',''),str):raise ValueError('复核备注应为文字')
        case.update(reference_answer=answer.strip(),required_points=points,annotation_status=item['decision'],reviewer=item['reviewer'].strip(),review_notes=item.get('notes',''))
    if not seen:raise ValueError('没有可导入的复核记录')
    # Prepare all writes first; keep the previous package recoverable.
    package=Path(package);backup=package/'review-history'/manifest['_fingerprint']
    backup.mkdir(parents=True,exist_ok=True)
    for entry in manifest['splits'].values():atomic_text(backup/entry['file'],(package/entry['file']).read_text(encoding='utf-8'))
    save(backup/'manifest.json',{k:v for k,v in manifest.items() if not k.startswith('_')})
    for split,entry in manifest['splits'].items():
        atomic_text(package/entry['file'],''.join(json.dumps(c,ensure_ascii=False)+'\n' for c in cases if c['split']==split))
        entry['sha256']=sha(package/entry['file'])
    manifest['status']='human_review_recorded' if all(c['annotation_status']=='approved' for c in cases) else 'partially_reviewed'
    save(package/'manifest.json',{k:v for k,v in manifest.items() if not k.startswith('_')})
    return validation_report(package)


def question(case):
    return f"阅读范围：《{case.get('book_title','国富论')}》·{case['chapter_title']}。\n{case['question']}"


def query(case):
    topics=[m['content'] for m in case.get('history',[]) if m['role']=='user'][-2:]
    return '\n'.join([question(case),*topics])[:2000]


def lab_index(manifest,output,strategy='structure',chars=1800,overlap=200):
    path=Path(output)/f'index-{strategy}.json'
    build_index([manifest['_source']],path,chars,strategy,overlap,chapters=manifest['chapters'])
    data=json.loads(path.read_text(encoding='utf-8'));allowed={c['id'] for c in manifest['chapters']}
    data['chunks']=[c for c in data['chunks'] if c['chapter_id'] in allowed]
    save(path,data);return Retriever(path)


class ScopedSearch:
    def __init__(self,base,case,mode='bm25',cache=None,reranker=None,tokens=1800):
        self.base,self.case,self.mode,self.tokens=base,case,mode,tokens
        self.engine=HybridSearch(base,cache,reranker);self.counter=TokenCounter();self.diagnostics={}
    def search(self,value,top_k=4):
        allowed={c.id for c in self.base.chunks if c.chapter_id==self.case['chapter_id']}
        hits=self.engine.search(value,top_k,allowed_ids=allowed,mode=self.mode,expand=False,max_context_chars=8000)
        selected=[];used=0
        for hit in hits:
            size=self.counter.count(hit['text'])
            if used+size<=self.tokens:selected.append(hit);used+=size
        self.diagnostics={**self.engine.diagnostics,'estimated_context_tokens':used,'token_counter':self.counter.name,
                          'chapter_id':self.case['chapter_id'],'fallback_to_chapter_start':False}
        return selected


def retrieval_matrix(package,output,split='dev',pilot=False,allow_draft=False,modes=('bm25',),cache_path=None,allow_ai_reviewed=False):
    manifest,all_cases=load_suite(package);cases=select_cases(all_cases,split,pilot,allow_draft,allow_ai_reviewed)
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    if (output/'retrieval-report.json').exists():raise ValueError('已有检索报告，请使用新输出目录，避免覆盖首次向量用量和耗时记录')
    if (output/'run.json').exists() and json.loads((output/'run.json').read_text(encoding='utf-8'))['config']['dataset_fingerprint']!=manifest['_fingerprint']:
        raise ValueError('输出目录属于其他数据版本，请选择新目录')
    cache=VectorCache(cache_path or output/'vectors.sqlite',EmbeddingClient()) if any(m!='bm25' for m in modes) else None
    preparation={'api_calls':0,'usage':{}}
    if cache:preparation=cache.ensure([query(c) for c in cases])
    rows=[];builds={}
    for strategy in ('fixed','recursive','structure'):
        base=lab_index(manifest,output,strategy)
        builds[strategy]=cache.ensure([cache.text(c) for c in base.chunks]) if cache else {'api_calls':0,'usage':{}}
        for mode in modes:
            records=[]
            for case in cases:
                engine=ScopedSearch(base,case,mode,cache,Reranker() if mode=='hybrid_rerank' else None)
                started=time.perf_counter();hits=engine.search(query(case));elapsed=time.perf_counter()-started
                spans=[(h['start_char'],h['end_char']) for h in hits];gold=case['evidence_spans']
                coverage=statistics.mean(span_coverage([p],spans) for p in gold) if gold else None
                rank=next((i for i in range(1,len(spans)+1) if all(span_coverage([p],spans[:i])>=.999999 for p in gold)),None) if gold else None
                records.append({'case_id':case['id'],'answerable':case['answerable'],'coverage':coverage,'reciprocal_rank':1/rank if rank else 0 if gold else None,
                                'empty_retrieval':not hits,'elapsed_seconds':elapsed,'retrieval':engine.diagnostics,
                                'hits':[{'id':h['id'],'span':[h['start_char'],h['end_char']],'chapter_id':h['chapter_id']} for h in hits]})
            positives=[r for r in records if r['answerable']];negatives=[r for r in records if not r['answerable']]
            rows.append({'strategy':strategy,'mode':mode,'valid_for_requested_mode':all(r['retrieval']['actual']==mode for r in records),
                         'chunks':len(base.chunks),'candidate_evidence_coverage':mean([r['coverage'] for r in positives]),
                         'candidate_complete_evidence_mrr':mean([r['reciprocal_rank'] for r in positives]),
                         'negative_empty_rate':mean([int(r['empty_retrieval']) for r in negatives]),
                         'mean_seconds':mean([r['elapsed_seconds'] for r in records]),'p95_seconds':p95([r['elapsed_seconds'] for r in records]),'cases':records})
    report={'kind':'source_anchored_retrieval_matrix','dataset_fingerprint':manifest['_fingerprint'],'split':split,
            'allow_draft':allow_draft,'case_ids':[c['id'] for c in cases],'settings':{'chunk_chars':1800,'overlap_chars':200,'context_estimated_tokens':1800,'top_k':4,'expand':False},
            'query_cache_state':'warm_for_all_groups' if cache else 'not_applicable','query_preparation':preparation,'index_builds':builds,'rows':rows,
            'warning':label_warning(cases,allow_draft),'limitations':['Language and source scope affect keyword baselines; no chapter-start fallback.',
            'Negative empty retrieval measures retrieval behavior, not answer refusal correctness.','Query preparation and index embedding usage are separate from search latency.']}
    save(output/'retrieval-report.json',report)
    lines=['# 章节检索对照（候选标注）','',WARNING,'','| 切分 | 检索 | 对照有效 | 候选证据覆盖 | 候选MRR | 均秒 |','|---|---|---|---:|---:|---:|']
    for row in rows:lines.append(f"| {row['strategy']} | {row['mode']} | {row['valid_for_requested_mode']} | {fmt(row['candidate_evidence_coverage'])} | {fmt(row['candidate_complete_evidence_mrr'])} | {fmt(row['mean_seconds'])} |")
    atomic_text(output/'retrieval-report.md','\n'.join(lines)+'\n')
    from educator.eval_review import render_report
    report['has_answer_report']=(output/'answer-report.json').exists()
    atomic_text(output/'retrieval-report.html',render_report(report));return report


def mean(values):return statistics.mean(values) if values else None
def p95(values):return sorted(values)[max(0,math.ceil(len(values)*.95)-1)] if values else None
def fmt(value):return '待复核/无数据' if value is None else f'{value:.3f}'


class RunBudgetExceeded(Exception):pass


class LoggedClient:
    def __init__(self,client,ledger,path,max_calls,max_seconds):
        self.client,self.ledger,self.path,self.max_calls=client,ledger,path,max_calls
        self.deadline=time.perf_counter()+max_seconds
    def __getattr__(self,name):return getattr(self.client,name)
    def complete(self,system,payload):
        if len(self.ledger)>=self.max_calls or time.perf_counter()>=self.deadline:raise RunBudgetExceeded('调用次数或运行时间预算已达到上限')
        event={'started_at':timestamp(),'status':'started','model':self.client.model,'prompt_sha256':sha(system)}
        self.ledger.append(event);save(self.path,self.ledger)
        try:
            reply=self.client.complete(system,payload)
            event.update(status='complete',usage=reply.usage,elapsed_seconds=reply.elapsed_seconds,transport_attempts=reply.transport_attempts)
            return reply
        except Exception:
            event['status']='failed';raise
        finally:save(self.path,self.ledger)


def load_answers(output,run_id,config):
    answers=[];seen=set()
    for path in sorted((Path(output)/'answers').glob('*.json')):
        value=json.loads(path.read_text(encoding='utf-8'))
        expected=sha([run_id,value.get('case_id'),value.get('mode')])[:24]
        if value.get('run_id')!=run_id or value.get('case_id') not in config['case_ids'] or value.get('mode') not in {'direct','rag','verified'} or value.get('item_id')!=expected or path.stem!=expected or expected in seen:
            raise ValueError('回答目录混入其他实验或重复结果，拒绝汇总')
        seen.add(expected);answers.append(value)
    return answers


def run_answers(package,output,split='dev',pilot=True,allow_draft=False,retrieval_mode='hybrid',max_calls=60,max_seconds=600,timeout=35,client=None,allow_ai_reviewed=False):
    manifest,all_cases=load_suite(package);cases=select_cases(all_cases,split,pilot,allow_draft,allow_ai_reviewed)
    if not 1<=max_calls<=1000 or not 1<=max_seconds<=3600 or not 1<=timeout<=90:raise ValueError('运行预算超出范围')
    output=Path(output);output.mkdir(parents=True,exist_ok=True);client=client or ModelClient();client.timeout=timeout
    embedding=EmbeddingClient() if retrieval_mode!='bm25' else None
    config={'dataset_fingerprint':manifest['_fingerprint'],'case_ids':[c['id'] for c in cases],'split':split,'allow_draft':allow_draft,
            'cases_sha256':sha(cases),
            'model':client.model,'provider':client.provider,'base_url_sha256':sha(client.base_url),'thinking':getattr(client,'thinking','unknown'),
            'retrieval_mode':retrieval_mode,'strategy':'structure','context_estimated_tokens':1800,'top_k':4,
            'timeout_seconds':timeout,'embedding':{'model':embedding.model,'dimensions':embedding.dimensions,'namespace':embedding.namespace} if embedding else None,
            'prompts':{name:sha(ROOT/'prompts'/name) for name in ('rag_teacher.md','rag_verifier.md')},
            'context_code_sha256':sha(ROOT/'educator/context.py'),'pipeline_sha256':sha(ROOT/'educator/pipeline.py'),
            'retrieval_code_sha256':sha(ROOT/'educator/vector_search.py'),'chunking_sha256':sha(ROOT/'educator/chunking.py')}
    if allow_ai_reviewed:config['label_review_method']='ai_source_review_user_acceptance_pending'
    run_id=sha(config)
    if (output/'run.json').exists() and json.loads((output/'run.json').read_text(encoding='utf-8'))['run_id']!=run_id:raise ValueError('输出目录已有不同配置的实验，请使用新目录')
    if not (output/'run.json').exists():save(output/'run.json',{'run_id':run_id,'config':config,'created_at':timestamp(),'warning':label_warning(cases,allow_draft)})
    save(output/'cases.json',cases)
    ledger=json.loads((output/'call-ledger.json').read_text(encoding='utf-8')) if (output/'call-ledger.json').exists() else []
    if any(e['status']=='started' for e in ledger):raise ValueError('存在已发出但结果未知的调用，禁止自动重发；请人工检查后使用新实验目录')
    logged=LoggedClient(client,ledger,output/'call-ledger.json',max_calls,max_seconds)
    base=lab_index(manifest,output)
    cache=VectorCache(output/'vectors.sqlite',embedding) if embedding else None
    retrieval_preparation={'api_calls':0,'usage':{}}
    if cache:
        builds=cache.ensure([cache.text(c) for c in base.chunks]);queries=cache.ensure([query(c) for c in cases])
        retrieval_preparation={'index':builds,'queries':queries}
    preparation_path=output/'retrieval-preparation.json'
    if not preparation_path.exists():save(preparation_path,retrieval_preparation)
    preparation_log=output/'retrieval-preparation-events.json'
    events=json.loads(preparation_log.read_text(encoding='utf-8')) if preparation_log.exists() else []
    events.append({'at':timestamp(),'statistics':retrieval_preparation})
    save(preparation_log,events)
    stopped=None
    for case in cases:
        for mode in ('direct','rag','verified'):
            identity=sha([run_id,case['id'],mode])[:24];path=output/'answers'/f'{identity}.json'
            if path.exists():continue
            before=len(ledger)
            started=time.perf_counter()
            try:
                engine=ScopedSearch(base,case,retrieval_mode,cache,Reranker() if retrieval_mode=='hybrid_rerank' else None)
                result=run_question(question(case),'',mode=mode,client=logged,retriever=engine,history=case.get('history',[]))
                result['retrieval']=engine.diagnostics if mode!='direct' else {'actual':'none'}
                result['case_id']=case['id']
                save(path,{'item_id':identity,'run_id':run_id,'case_id':case['id'],'mode':mode,'result':result,'ledger_start':before,'ledger_end':len(ledger)})
                if result['status']=='model_error':
                    stopped='模型调用未完成，停止后续调用。已保存失败结果；不会自动重试收费请求。';break
            except RunBudgetExceeded as exc:
                stopped=str(exc)
                if len(ledger)>before:
                    result={'case_id':case['id'],'status':'model_error','claims':[],'evidence':[],'message':'预算在本轮中途耗尽，未发布部分回答。',
                            'model_calls':len(ledger)-before,'elapsed_seconds':time.perf_counter()-started}
                    save(path,{'item_id':identity,'run_id':run_id,'case_id':case['id'],'mode':mode,'result':result,'ledger_start':before,'ledger_end':len(ledger),'interrupted':True})
                break
            except Exception as exc:
                save(output/'run-error.json',{'case_id':case['id'],'mode':mode,'exception':type(exc).__name__,
                     'message':str(exc)[:500],'ledger_start':before,'ledger_end':len(ledger),'at':timestamp()})
                stopped='检索或模型请求未完成；已保留现有结果，请检查配置。';break
        if stopped:break
    from educator.eval_review import render_answer_review,chapter_context
    answers=load_answers(output,run_id,config)
    mapping={a['item_id']:{'case_id':a['case_id'],'mode':a['mode']} for a in answers}
    save(output/'blind-map.json',mapping)
    # Method labels and model traces stay out of the review page.
    source_context=chapter_context(manifest);save(output/'source-excerpts.json',source_context)
    atomic_text(output/'answer-review.html',render_answer_review(run_id,cases,answers,source_context))
    report=answer_report(output)
    report.update(stopped=stopped,planned_answers=len(cases)*3,completed_answers=len(answers))
    save(output/'run-progress.json',report);return report


def answer_report(output,ratings_file=None):
    output=Path(output);run=json.loads((output/'run.json').read_text(encoding='utf-8'))
    answers=load_answers(output,run['run_id'],run['config'])
    ratings={}
    if ratings_file:
        review=json.loads(Path(ratings_file).read_text(encoding='utf-8'))
        if review.get('kind')!='answer_ratings' or review.get('run_id')!=run['run_id']:raise ValueError('评分属于其他实验')
        allowed={a['item_id']:a for a in answers}
        for rating in review.get('reviews',[]):
            identity=rating.get('item_id')
            if identity not in allowed or identity in ratings:raise ValueError('评分项未知或重复')
            correctness=rating.get('correctness');kind=rating.get('response_kind');support=rating.get('supported_cited_claims')
            cited=sum(bool(c.get('evidence_ids')) for c in allowed[identity]['result'].get('claims',[]))
            if type(correctness) is not int or correctness not in {0,1,2} or kind not in {'answer','refusal','unclear'} or not isinstance(rating.get('reviewer'),str) or not rating['reviewer'].strip():raise ValueError('人工评分字段缺失')
            if support is not None and (type(support) is not int or not 0<=support<=cited):raise ValueError('引用支持数超出论断数量')
            ratings[identity]=rating
    ledger=json.loads((output/'call-ledger.json').read_text(encoding='utf-8')) if (output/'call-ledger.json').exists() else []
    assigned=set()
    for answer in answers:
        a,b=answer.get('ledger_start'),answer.get('ledger_end')
        if type(a) is not int or type(b) is not int or not 0<=a<=b<=len(ledger) or assigned.intersection(range(a,b)):raise ValueError('调用归属范围无效或重复')
        assigned.update(range(a,b))
    groups=[]
    # Gold answerability is a candidate label; unreviewed references remain explicit.
    cases=json.loads((output/'cases.json').read_text(encoding='utf-8'))
    if sha(cases)!=run['config']['cases_sha256']:raise ValueError('实验参考标签快照已改变，拒绝汇总')
    gold={c['id']:c for c in cases}
    for mode in ('direct','rag','verified'):
        rows=[a for a in answers if a['mode']==mode];judged=[a for a in rows if a['item_id'] in ratings]
        in_scope=[a for a in judged if gold.get(a['case_id'],{}).get('answerable') is True]
        negatives=[a for a in judged if gold.get(a['case_id'],{}).get('answerable') is False]
        cited=sum(sum(bool(c.get('evidence_ids')) for c in a['result'].get('claims',[])) for a in judged if ratings[a['item_id']].get('supported_cited_claims') is not None)
        supported=sum(ratings[a['item_id']]['supported_cited_claims'] for a in judged if ratings[a['item_id']].get('supported_cited_claims') is not None)
        usage=Counter()
        for a in rows:
            for event in ledger[a['ledger_start']:a['ledger_end']]:
                for key in ('prompt_tokens','completion_tokens','total_tokens'):
                    value=event.get('usage',{}).get(key)
                    if type(value) is int:usage[key]+=value
        groups.append({'mode':mode,'answers':len(rows),'graded':len(judged),'statuses':dict(Counter(a['result']['status'] for a in rows)),
          'valid_for_requested_retrieval':(all(a['result'].get('retrieval',{}).get('actual')==run['config']['retrieval_mode'] for a in rows) if mode!='direct' else True) if rows else None,
          'human_fully_correct_rate':mean([int(ratings[a['item_id']]['correctness']==2) for a in judged]),
          'human_mean_score_0_to_2':mean([ratings[a['item_id']]['correctness'] for a in judged]),
          'false_refusal_rate':mean([int(ratings[a['item_id']]['response_kind']=='refusal') for a in in_scope]),
          'unanswerable_answer_rate':mean([int(ratings[a['item_id']]['response_kind']=='answer') for a in negatives]),
          'citation_support_rate':supported/cited if cited else None,'citation_support_denominator':cited,
          'citation_id_validity':mean([int(identity in {e['id'] for e in a['result'].get('evidence',[])}) for a in rows for c in a['result'].get('claims',[]) for identity in c.get('evidence_ids',[])]),
          'actual_model_calls':sum(a['ledger_end']-a['ledger_start'] for a in rows),'usage':dict(usage),
          'mean_seconds':mean([a['result']['elapsed_seconds'] for a in rows]),'p95_seconds':p95([a['result']['elapsed_seconds'] for a in rows])})
    report={'kind':'real_model_comparison_pending_human_grading','run_id':run['run_id'],'config':run['config'],'groups':groups,
            'ledger_calls':len(ledger),'unknown_or_failed_calls':sum(e['status']!='complete' for e in ledger),
            'unattributed_model_calls':len(ledger)-len(assigned),
            'currency_cost':None,'cost_note':'仅报告服务返回的token用量；未填经过核实的单价，不推算货币费用。',
            'warning':WARNING if run['config']['allow_draft'] else '人工评分与标注记录需复核；同一书籍小样本不代表学习效果。'}
    if run['config'].get('label_review_method'):report['warning']='标签由AI复核；人工指标保持空值。AI评分另表报告，等待用户验收。'
    preparation_path=output/'retrieval-preparation.json'
    report['retrieval_preparation']=json.loads(preparation_path.read_text(encoding='utf-8')) if preparation_path.exists() else None
    if (report['retrieval_preparation'] or {}).get('record_status')=='partial_initial_usage_missing':
        report['cost_note']+=' 本次首轮向量准备统计缺失，不能把续跑缓存检查的0次当作整个实验的向量费用。'
    save(output/'answer-report.json',report)
    lines=['# 回答对照报告','',report['warning'],'','未人工评分的质量指标保持空值；模型自称已核验不等于人工判为正确。','',
           '| 方案 | 完成 | 人工评分 | 完全正确率 | 引用支持率 | 平均秒 | P95秒 | 模型调用 |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for g in groups:lines.append(f"| {g['mode']} | {g['answers']} | {g['graded']} | {fmt(g['human_fully_correct_rate'])} | {fmt(g['citation_support_rate'])} | {fmt(g['mean_seconds'])} | {fmt(g['p95_seconds'])} | {g['actual_model_calls']} |")
    lines+=['',report['cost_note'],'','各组状态、token用量及缺失项见 answer-report.json。未评分样本不进入质量指标分母。']
    atomic_text(output/'answer-report.md','\n'.join(lines)+'\n')
    from educator.eval_review import render_report,render_answer_review
    report['has_retrieval_report']=(output/'retrieval-report.json').exists()
    context_path=output/'source-excerpts.json'
    atomic_text(output/'answer-review.html',render_answer_review(run['run_id'],cases,answers,json.loads(context_path.read_text(encoding='utf-8')) if context_path.exists() else {}))
    retrieval_path=output/'retrieval-report.json'
    if retrieval_path.exists():
        retrieval=json.loads(retrieval_path.read_text(encoding='utf-8'))
        if retrieval['dataset_fingerprint']!=run['config']['dataset_fingerprint']:raise ValueError('同目录检索报告与回答报告的数据版本不一致')
        retrieval['has_answer_report']=True
        atomic_text(output/'retrieval-report.html',render_report(retrieval))
    atomic_text(output/'report.html',render_report(report));return report
