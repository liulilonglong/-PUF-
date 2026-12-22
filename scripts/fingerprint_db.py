"""Small offline CLI for fingerprint library inspection, migration and replay."""
import argparse
import json
from pathlib import Path
from .fingerprint_store import DEFAULT_DB, connection, list_runs, import_legacy, replay_analysis


def main():
    parser=argparse.ArgumentParser(description='指纹库工具：读取批次、导入旧结果、复算已保存分析')
    parser.add_argument('--db',type=Path,default=DEFAULT_DB,help='fingerprints.db路径')
    actions=parser.add_subparsers(dest='action',required=True)
    actions.add_parser('list',help='列出提取批次')
    actions.add_parser('analyses',help='列出已保存分析ID')
    legacy=actions.add_parser('import',help='导入旧features.json，不覆盖既有指纹')
    legacy.add_argument('features',type=Path)
    replay=actions.add_parser('replay',help='按确切指纹集合复算，另存新分析')
    replay.add_argument('analysis_id')
    replay.add_argument('--output',type=Path,required=True,help='新的结果目录')
    args=parser.parse_args()
    try:
        if args.action=='list':
            value=[{k:r[k] for k in ('run_id','kind','root','name','created_at','records','provenance','coverage_json')} for r in list_runs(args.db)]
        elif args.action=='analyses':
            with connection(args.db) as conn:
                value=[dict(r) for r in conn.execute('SELECT analysis_id,created_at,output_path,plan_json FROM analysis_runs ORDER BY created_at DESC')]
        elif args.action=='import':
            result=import_legacy(args.features,args.db)
            value={k:result[k] for k in ('database_path','extraction_run_ids','coverage')}
        else:
            if args.output.exists() and any(args.output.iterdir()):
                parser.error('复算输出目录已有内容，请指定新的空目录，避免覆盖旧报告')
            result=replay_analysis(args.db,args.analysis_id,args.output)
            value={k:result[k] for k in ('analysis_id','fingerprint_database','within_hd','between_hd')}
    except (OSError,ValueError) as exc:
        parser.exit(1,f'未完成：{exc}\n')
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
