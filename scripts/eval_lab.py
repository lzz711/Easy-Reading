"""Run python scripts/eval_lab.py --help. Cloud calls are explicit subcommands."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from educator.eval_lab import validation_report,prepare_review,import_annotations,retrieval_matrix,run_answers,answer_report


def main():
    parser=argparse.ArgumentParser(description='Educator评测工作台：先复核标注，再做受控对照')
    parser.add_argument('--package',default='evals/wealth-v1')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('validate',help='仅本地核对原书、范围、证据、分组与指纹')
    prepare=sub.add_parser('prepare',help='生成离线人工标注复核页')
    prepare.add_argument('--output',default='artifacts/eval-lab')
    importing=sub.add_parser('import-annotations',help='导入人填写的复核JSON，保留旧标签版本')
    importing.add_argument('file')
    for name,helptext in [('retrieval','比较三种切分；bm25纯本地，其他模式会调用服务'),('run','真实模型对照：direct/rag/verified，消耗额度')]:
        command=sub.add_parser(name,help=helptext)
        command.add_argument('--output',default=f'artifacts/eval-lab/{name}')
        command.add_argument('--split',choices=['dev','test'],default='dev')
        command.add_argument('--pilot',action='store_true',help='只选10道开发试跑题')
        command.add_argument('--allow-draft',action='store_true',help='仅开发工程检查，报告不得当成质量结论')
        command.add_argument('--allow-ai-reviewed',action='store_true',help='明确允许AI复核标签；不会标成人工金标')
        if name=='retrieval':command.add_argument('--modes',nargs='+',choices=['bm25','hybrid','hybrid_rerank'],default=['bm25'])
        else:
            command.add_argument('--retrieval-mode',choices=['bm25','hybrid','hybrid_rerank'],default='hybrid')
            command.add_argument('--max-calls',type=int,default=60)
            command.add_argument('--max-seconds',type=int,default=600)
            command.add_argument('--timeout',type=int,default=35)
    report=sub.add_parser('report',help='导入人工盲评并生成报告；不调用模型')
    report.add_argument('output');report.add_argument('--ratings')
    args=parser.parse_args()
    if args.command=='validate':value=validation_report(args.package)
    elif args.command=='prepare':value=prepare_review(args.package,args.output)
    elif args.command=='import-annotations':value=import_annotations(args.package,args.file)
    elif args.command=='retrieval':value=retrieval_matrix(args.package,args.output,args.split,args.pilot,args.allow_draft,tuple(args.modes),allow_ai_reviewed=args.allow_ai_reviewed);value={'groups':len(value['rows']),'cases':len(value['case_ids']),'warning':value['warning']}
    elif args.command=='run':value=run_answers(args.package,args.output,args.split,args.pilot,args.allow_draft,args.retrieval_mode,args.max_calls,args.max_seconds,args.timeout,allow_ai_reviewed=args.allow_ai_reviewed)
    else:value=answer_report(args.output,args.ratings)
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:main()
    except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:
        print('评测未完成：'+str(exc),file=sys.stderr);raise SystemExit(2)
