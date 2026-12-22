"""Immutable, versioned fingerprint repository and reproducible analysis selections."""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_DB=Path(__file__).resolve().parents[1]/'data'/'fingerprints.db'
SCHEMA='optical-puf-fingerprints-1'
PROCESS_LABELS={'feature_algorithm','forced_balance','processing_config_id','processing_name',
                'processing_threshold_offset','processing_dct_threshold','processing_hyper_seed',
                'processing_fiber_threshold','source_record_id'}


def dumps(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def digest(value):return hashlib.sha256(dumps(value).encode('utf-8')).hexdigest()


def now():return datetime.now(timezone(timedelta(hours=8))).isoformat()


@contextmanager
def connection(path,write=False):
    path=Path(path).resolve()
    if write:
        path.parent.mkdir(parents=True,exist_ok=True)
        conn=sqlite3.connect(path,timeout=30)
    else:
        conn=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=30)
    conn.row_factory=sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        if write:
            tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables:
                check=conn.execute("SELECT value FROM store_metadata WHERE key='schema'").fetchone() if 'store_metadata' in tables else None
                if check is None or check[0]!=SCHEMA:raise ValueError('此文件不是本软件的指纹库，已停止写入')
            else:
                conn.executescript('''
                CREATE TABLE store_metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE datasets(dataset_id TEXT PRIMARY KEY,root TEXT NOT NULL,kind TEXT NOT NULL,metadata_json TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE source_records(source_id TEXT PRIMARY KEY,dataset_id TEXT NOT NULL REFERENCES datasets,
                    record_key TEXT NOT NULL,locator_json TEXT NOT NULL,source_sha256 TEXT,experimental_labels_json TEXT NOT NULL);
                CREATE TABLE processing_configs(config_id TEXT PRIMARY KEY,algorithm TEXT NOT NULL,config_json TEXT NOT NULL);
                CREATE TABLE fingerprints(fingerprint_id TEXT PRIMARY KEY,source_id TEXT NOT NULL REFERENCES source_records,
                    config_id TEXT NOT NULL REFERENCES processing_configs,status TEXT NOT NULL,reason TEXT NOT NULL,
                    bit_length INTEGER,bitstream TEXT,details_json TEXT NOT NULL,record_json TEXT NOT NULL,created_at TEXT NOT NULL,
                    CHECK((status='成功' AND bit_length IS NOT NULL AND bitstream IS NOT NULL AND bit_length=256 AND length(bitstream)=256 AND bitstream NOT GLOB '*[^01]*')
                        OR (status<>'成功' AND bitstream IS NULL AND bit_length IS NULL)));
                CREATE INDEX fp_source_config ON fingerprints(source_id,config_id);
                CREATE TABLE extraction_runs(run_id TEXT PRIMARY KEY,dataset_id TEXT NOT NULL REFERENCES datasets,
                    name TEXT NOT NULL,created_at TEXT NOT NULL,output_path TEXT NOT NULL,provenance TEXT NOT NULL,coverage_json TEXT NOT NULL,metadata_json TEXT NOT NULL);
                CREATE TABLE extraction_members(run_id TEXT NOT NULL REFERENCES extraction_runs,record_key TEXT NOT NULL,
                    fingerprint_id TEXT NOT NULL REFERENCES fingerprints,record_json TEXT NOT NULL,PRIMARY KEY(run_id,record_key));
                CREATE TABLE analysis_runs(analysis_id TEXT PRIMARY KEY,created_at TEXT NOT NULL,plan_json TEXT NOT NULL,
                    summary_json TEXT NOT NULL,output_path TEXT NOT NULL,engine_sha256 TEXT NOT NULL);
                CREATE TABLE analysis_members(analysis_id TEXT NOT NULL REFERENCES analysis_runs,ordinal INTEGER NOT NULL,
                    fingerprint_id TEXT NOT NULL REFERENCES fingerprints,record_json TEXT NOT NULL,is_reference INTEGER NOT NULL,
                    PRIMARY KEY(analysis_id,ordinal),UNIQUE(analysis_id,fingerprint_id));
                ''')
                conn.execute('INSERT INTO store_metadata VALUES(?,?)',('schema',SCHEMA))
            conn.commit()
            conn.execute('CREATE TABLE IF NOT EXISTS implementations(implementation_id TEXT PRIMARY KEY,snapshot_json TEXT NOT NULL)')
        else:
            check=conn.execute("SELECT value FROM store_metadata WHERE key='schema'").fetchone()
            if check is None or check[0]!=SCHEMA:raise ValueError('请选择 fingerprints.db 指纹库，不是 labels.db 标签索引')
        yield conn
        if write:conn.commit()
    except BaseException:
        if write:conn.rollback()
        raise
    finally:conn.close()


def store_features(features,db_path=DEFAULT_DB):
    """Exact repeats share immutable fingerprint rows; extraction attempts remain separate."""
    rows=copy.deepcopy(features['records'])
    root=str(Path(features['source']).resolve())
    dataset_id=digest({'root':root,'kind':features['kind']})
    run_id=uuid.uuid4().hex
    profiles=features.get('processing_profiles',{})
    provenance=features.get('provenance','legacy_partial')
    meta=copy.deepcopy(features.get('metadata',{}))
    meta['_processing_options']=features.get('processing_options',{})
    for name in ('README.md','README.txt'):
        path=Path(root)/name
        if path.is_file():meta['_readme_text']=path.read_text(encoding='utf-8-sig');break
    with connection(db_path,True) as conn:
        implementations=list(features.get('implementation_snapshots',[]))
        if features.get('implementation_snapshot'):implementations.append(features['implementation_snapshot'])
        for implementation in implementations:
            for name,code in implementation['code_snapshot'].items():
                if hashlib.sha256(code.encode('utf-8')).hexdigest()!=implementation['code_sha256'][name]:
                    raise ValueError('提取代码快照校验不一致，拒绝入库')
            conn.execute('INSERT OR IGNORE INTO implementations VALUES(?,?)',(implementation['implementation_id'],dumps(implementation)))
        conn.execute('INSERT OR IGNORE INTO datasets VALUES(?,?,?,?,?)',
                     (dataset_id,root,features['kind'],dumps(features.get('metadata',{})),now()))
        conn.execute('INSERT INTO extraction_runs VALUES(?,?,?,?,?,?,?,?)',
            (run_id,dataset_id,features.get('processing_options',{}).get('name','旧结果导入' if provenance!='native' else '默认配置'),
             now(),features.get('output',''),provenance,dumps(features['coverage']),dumps(meta)))
        for row in rows:
            key=row.get('source_record_key',row['record_id'])
            experiment={k:v for k,v in row['labels'].items() if k not in PROCESS_LABELS}
            locator={k:row.get(k) for k in ('path','archive','member','variable')}
            locator['slice']={k:experiment.get(k) for k in ('signature_column_index','measurement_index','concentration_group_index')}
            locator['expected_sha256']=row.get('sha256') or None
            source_sha=row.get('observed_sha256') if provenance=='native' else row.get('observed_sha256') or row.get('sha256') or None
            source_id=digest({'dataset':dataset_id,'key':key,'locator':locator,'sha256':source_sha,'labels':experiment})
            conn.execute('INSERT OR IGNORE INTO source_records VALUES(?,?,?,?,?,?)',
                         (source_id,dataset_id,key,dumps(locator),source_sha,dumps(experiment)))
            profile=profiles.get(row.get('processing_config_id'))
            if profile is None:
                profile={'algorithm':row.get('algorithm') or 'unextracted','provenance':'legacy_partial',
                         'parameters':'旧结果没有完整处理参数；不以当前默认值补填',
                         'legacy_extraction':features.get('output','unknown')}
            config_id=digest(profile)
            conn.execute('INSERT OR IGNORE INTO processing_configs VALUES(?,?,?)',(config_id,profile['algorithm'],dumps(profile)))
            bits=row.get('bitstream','')
            if row['status']=='成功' and (len(bits)!=256 or set(bits)-{'0','1'}):
                raise ValueError(f"{key} 的成功结果不是256位二进制指纹，未入库")
            if row['status']!='成功':bits=None
            fp_id=digest({'source':source_id,'config':config_id,'status':row['status'],'reason':row.get('reason',''),'bits':bits})
            row.update(fingerprint_id=fp_id,source_id=source_id,source_record_key=key,processing_config_id=config_id)
            row['labels'].update(source_record_id=key,processing_config_id=config_id,
                                 processing_name=features.get('processing_options',{}).get('name','旧结果导入' if provenance!='native' else '默认配置'))
            row.pop('processing_config',None)
            conn.execute('INSERT OR IGNORE INTO fingerprints VALUES(?,?,?,?,?,?,?,?,?,?)',
                (fp_id,source_id,config_id,row['status'],row.get('reason',''),256 if bits is not None else None,bits,
                 dumps(row.get('processing_details',row.get('diagnostics',{}))),dumps(row),now()))
            conn.execute('INSERT INTO extraction_members VALUES(?,?,?,?)',(run_id,key,fp_id,dumps(row)))
    features.update(records=rows,database_path=str(Path(db_path).resolve()),extraction_run_ids=[run_id],dataset_id=dataset_id)
    return features


def list_runs(db_path=DEFAULT_DB):
    # A fresh installation has no repository file until extraction/import writes it.
    if not Path(db_path).exists():return []
    with connection(db_path) as conn:
        return [dict(r) for r in conn.execute('''SELECT r.*,d.root,d.kind,COUNT(m.record_key) AS records
            FROM extraction_runs r JOIN datasets d USING(dataset_id) LEFT JOIN extraction_members m USING(run_id)
            GROUP BY r.run_id ORDER BY r.created_at DESC''')]


def _restore(rows):
    result=[]
    keys=Counter(r['record_id'] for r in rows)
    for row in rows:
        if keys[row['record_id']]>1:row['record_id']=row.get('source_record_key',row['record_id'])+'__'+row['fingerprint_id']
        result.append(row)
    return result


def load_runs(db_path,run_ids):
    if not run_ids:raise ValueError('请选择至少一批指纹记录')
    seen=set();rows=[];runs=[]
    with connection(db_path) as conn:
        for run_id in run_ids:
            run=conn.execute('SELECT * FROM extraction_runs WHERE run_id=?',(run_id,)).fetchone()
            if run is None:raise ValueError('所选提取批次不存在')
            runs.append(dict(run))
            for item in conn.execute('''SELECT m.record_json,f.fingerprint_id,f.bitstream,f.status FROM extraction_members m
                JOIN fingerprints f USING(fingerprint_id) WHERE m.run_id=? ORDER BY m.record_key''',(run_id,)):
                if item['fingerprint_id'] in seen:continue
                seen.add(item['fingerprint_id'])
                row=json.loads(item['record_json']);row['bitstream']=item['bitstream'] or '';row['status']=item['status']
                rows.append(row)
        if len({r['dataset_id'] for r in runs})!=1:raise ValueError('一次选择同一数据集的批次；不同数据集请分别分析')
        dataset=dict(conn.execute('SELECT * FROM datasets WHERE dataset_id=?',(runs[0]['dataset_id'],)).fetchone())
        profiles={r['config_id']:json.loads(r['config_json']) for r in conn.execute('''SELECT DISTINCT p.config_id,p.config_json
            FROM processing_configs p JOIN fingerprints f USING(config_id) JOIN source_records s USING(source_id) WHERE s.dataset_id=?''',(dataset['dataset_id'],))}
    return {'source':dataset['root'],'kind':dataset['kind'],'metadata':json.loads(runs[0]['metadata_json']),
            'dataset_id':dataset['dataset_id'],'records':_restore(rows),'coverage':dict(Counter(r['status'] for r in rows)),
            'output':runs[0]['output_path'],'database_path':str(Path(db_path).resolve()),'extraction_run_ids':list(run_ids),'processing_profiles':profiles}


def import_legacy(json_path,db_path=DEFAULT_DB):
    path=Path(json_path).resolve()
    features=json.loads(path.read_text(encoding='utf-8-sig'))
    if not all(k in features for k in ('source','kind','records','coverage')):raise ValueError('请选择旧提取结果 features.json')
    # Preserve its original provenance; do not invent missing parameters with current defaults.
    if not features.get('processing_profiles'):features['provenance']='legacy_partial'
    else:
        ids={p.get('implementation',{}).get('implementation_id') for p in features['processing_profiles'].values()}
        ids.discard(None);snapshots=[]
        previous=features.get('database_path')
        if ids and previous and Path(previous).is_file():
            try:
                with connection(previous) as conn:
                    for key in ids:
                        row=conn.execute('SELECT snapshot_json FROM implementations WHERE implementation_id=?',(key,)).fetchone()
                        if row:snapshots.append(json.loads(row[0]))
            except (sqlite3.Error,ValueError):pass
        features['implementation_snapshots']=snapshots
        if ids and len(snapshots)!=len(ids) and not features.get('implementation_snapshot'):
            features['provenance']='legacy_partial'
    return store_features(features,db_path)


def save_analysis(db_path,summary,records,references,output):
    analysis_id=uuid.uuid4().hex
    plan={k:summary[k] for k in ('group_fields','filters','pairing_mode','include_unknown','threshold','allow_mixed')}
    engine=Path(__file__).with_name('general_analysis.py')
    summary['analysis_id']=analysis_id
    summary['fingerprint_database']=str(Path(db_path).resolve())
    with connection(db_path,True) as conn:
        conn.execute('INSERT INTO analysis_runs VALUES(?,?,?,?,?,?)',
            (analysis_id,now(),dumps(plan),dumps(summary),str(Path(output).resolve()),hashlib.sha256(engine.read_bytes()).hexdigest()))
        conn.executemany('INSERT INTO analysis_members VALUES(?,?,?,?,?)',
            [(analysis_id,i,row['fingerprint_id'],dumps(row),int(references[i])) for i,row in enumerate(records)])
    return analysis_id


def replay_analysis(db_path,analysis_id,output):
    """Recompute from persisted exact fingerprint membership, without source files."""
    from .general_analysis import calculate
    with connection(db_path) as conn:
        row=conn.execute('SELECT * FROM analysis_runs WHERE analysis_id=?',(analysis_id,)).fetchone()
        if row is None:raise ValueError('分析记录不存在')
        plan=json.loads(row['plan_json'])
        rows=[json.loads(r[0]) for r in conn.execute('SELECT record_json FROM analysis_members WHERE analysis_id=? ORDER BY ordinal',(analysis_id,))]
    features={'records':rows,'source':'database-replay','output':str(Path(output).parent),
              'database_path':str(db_path),'pinned_fingerprint_ids':[r['fingerprint_id'] for r in rows]}
    return calculate(features,plan['group_fields'],plan['filters'],plan['pairing_mode'],output,
                     plan['include_unknown'],plan['threshold'],allow_mixed=plan['allow_mixed'])


def refresh_selection(features):
    if features.get('extraction_run_ids'):
        return load_runs(features['database_path'],features['extraction_run_ids'])
    if features.get('pinned_fingerprint_ids'):
        with connection(features['database_path']) as conn:
            originals={r['fingerprint_id']:r for r in features['records']}
            records=[]
            for fp_id in features['pinned_fingerprint_ids']:
                row=conn.execute('SELECT bitstream,status FROM fingerprints WHERE fingerprint_id=?',(fp_id,)).fetchone()
                if row is None:raise ValueError('分析引用的指纹不存在')
                record=copy.deepcopy(originals[fp_id]);record['bitstream']=row['bitstream'] or '';record['status']=row['status'];records.append(record)
        return dict(features,records=records)
    return features
