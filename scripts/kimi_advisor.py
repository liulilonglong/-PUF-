"""Read-only analysis evidence, local literature retrieval and Kimi HTTP client."""
import hashlib
import json
import os
import uuid
from collections import Counter
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from urllib.parse import urlsplit
from .fingerprint_store import connection,dumps,now
from .analysis_labels import EXPERIMENT_FIELDS,ALGORITHM_FIELDS
from .literature_matching import retrieve,SEMANTIC_KEYS
from .citation_audit import audit_feedback,audit_text,decode_answer
from .experiment_brief import build_experiment_brief
from .kimi_prompt import SYSTEM_PROMPT,FEEDBACK_FORMAT

ROOT=Path(__file__).resolve().parents[1]
LITERATURE_DB=ROOT/'data/literature/光学PUF文献指标库.db'
SETTINGS_PATH=Path.home()/'.optical_puf_kimi.json'
DEFAULTS={'base_url':'https://api.moonshot.cn/v1','model':'kimi-k3.1-pro-highspeed'}

def validate_config(config):
    result={**DEFAULTS,**config}
    result={k:str(result.get(k,'')).strip() for k in ('api_key','base_url','model')}
    result['base_url']=result['base_url'].rstrip('/')
    url=urlsplit(result['base_url'])
    if url.scheme!='https' or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('API地址必须是HTTPS服务根地址，例如https://api.moonshot.cn/v1')
    if not result['model'] or len(result['model'])>120:raise ValueError('请填写有效的模型名称')
    if any(c in result['api_key'] for c in '\r\n'):raise ValueError('API Key含有无效换行')
    return result


def load_config(path=SETTINGS_PATH):
    config=dict(DEFAULTS)
    if Path(path).is_file():
        try:config.update(json.loads(Path(path).read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
    # Key is deliberately never stored on disk by this application.
    config['api_key']=os.environ.get('MOONSHOT_API_KEY') or os.environ.get('KIMI_API_KEY','')
    config['base_url']=os.environ.get('MOONSHOT_BASE_URL') or config['base_url']
    config['model']=os.environ.get('KIMI_MODEL') or config['model']
    return validate_config(config)


def save_config(config,path=SETTINGS_PATH):
    config=validate_config(config)
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(dumps({k:config[k] for k in DEFAULTS}),encoding='utf-8')
    return config


def literature_evidence(path=LITERATURE_DB,limit=12,experiment=None):
    return retrieve(Path(path),limit,experiment)


def experiment_details(value):
    """Keep scientific context intact; never send executable code or raw paths."""
    if isinstance(value,dict):
        return {k:experiment_details(v) for k,v in value.items() if k not in (
            'code_snapshot','implementation','source','source_path','source_relative_path','output_relative_path')}
    if isinstance(value,list):return [experiment_details(v) for v in value]
    return value


def build_evidence(db_path,analysis_id,literature_path=LITERATURE_DB,question=''):
    with connection(db_path) as conn:
        run=conn.execute('SELECT * FROM analysis_runs WHERE analysis_id=?',(analysis_id,)).fetchone()
        if run is None:raise ValueError('本次分析不存在，请先计算指标')
        summary=json.loads(run['summary_json'])
        members=[json.loads(r[0]) for r in conn.execute('SELECT record_json FROM analysis_members WHERE analysis_id=? ORDER BY ordinal',(analysis_id,))]
        config_ids={r['processing_config_id'] for r in members}
        profiles={r['config_id']:experiment_details(json.loads(r['config_json'])) for r in conn.execute('SELECT * FROM processing_configs') if r['config_id'] in config_ids}
        metadata=[]
        for r in conn.execute('SELECT kind,metadata_json FROM datasets WHERE dataset_id IN (SELECT DISTINCT s.dataset_id FROM source_records s JOIN fingerprints f USING(source_id) JOIN analysis_members m USING(fingerprint_id) WHERE m.analysis_id=?)',(analysis_id,)):
            meta=json.loads(r['metadata_json'])
            metadata.append({'kind':r['kind'],'experiment':experiment_details({k:v for k,v in meta.items() if k in SEMANTIC_KEYS})})
        run_ids=summary.get('extraction_run_ids') or []
        if run_ids:
            placeholders=','.join('?' for _ in run_ids)
            extractions=conn.execute(f'''SELECT DISTINCT e.run_id,e.coverage_json,e.metadata_json,e.created_at
                FROM extraction_runs e JOIN extraction_members m USING(run_id)
                JOIN analysis_members a USING(fingerprint_id)
                WHERE a.analysis_id=? AND e.run_id IN ({placeholders}) ORDER BY e.created_at''',
                [analysis_id,*run_ids]).fetchall()
        else:
            extractions=conn.execute('SELECT run_id,coverage_json,metadata_json,created_at FROM extraction_runs WHERE output_path=? ORDER BY created_at DESC LIMIT 1',
                (summary.get('feature_output',''),)).fetchall()
        batches=[]
        for extraction in extractions:
            document=json.loads(extraction['metadata_json'])
            batches.append({'run_id':extraction['run_id'],'created_at':extraction['created_at'],
                'coverage':json.loads(extraction['coverage_json']),
                'experiment':experiment_details({k:v for k,v in document.items() if k in SEMANTIC_KEYS}),
                'readme':experiment_details(document.get('_readme_text','实验README快照未提供'))})
        coverage=(batches[0]['coverage'] if len(batches)==1 else {'batches':[
            {'run_id':b['run_id'],'coverage':b['coverage']} for b in batches],
            'note':'批次覆盖不能相加当独立响应数；本次参与数量以selected_responses为准'}) if batches else {'说明':'提取覆盖未提供'}
    labels={}
    for field in {**EXPERIMENT_FIELDS,**ALGORITHM_FIELDS}:
        counts=Counter(str(r['labels'].get(field,'〈未知〉')) for r in members)
        if any(field in r['labels'] for r in members):
            labels[field]={'unique_values':len(counts),'value_counts':dict(counts.most_common(64)),
                           'not_shown_unique_values':max(0,len(counts)-64),
                           'display_note':'仅为控制证据长度省略部分不同取值，不表示未知实物、丢失记录或未参与计算'}
    fields=summary['group_fields'];warnings=[
        '实物身份字段可能包含位置或挑战；未核验标签定义前，不把标签组数当独立器件数。']
    if not run_ids:warnings.append('旧分析未保存提取批次ID，实验说明按原输出目录回溯，无法确认多个批次的完整口径。')
    if not any(f in fields for f in ('entity_id','physical_device_id')):
        warnings.append('当前未按实物身份分组，标签组内/组间HD不能直接等同于器件Intra-HD/Inter-HD。')
    if len(config_ids)>1:warnings.append('本次包含多种处理配置；跨方法HD需说明含义，不能直接合并解释为单一算法性能。')
    forced=sum(str(r['labels'].get('forced_balance','')).lower()=='true' for r in members)
    if forced:warnings.append(f'{forced}条响应采用强制平衡编码，50%均匀性不是独立随机性证据。')
    if summary.get('threshold') is None:warnings.append('未设置认证阈值，不推断FAR/FRR或真实认证通过率。')
    semantic_snapshot=batches[0]['experiment'] if len(batches)==1 else {'batches':batches}
    readme=(batches[0]['readme'] if len(batches)==1 else '\n\n'.join(
        '批次'+b['run_id']+'\n'+b['readme'] for b in batches)) if batches else '实验README快照未提供'
    # 口径核对表：与文献记录的bits/alphabet/统计组逐项对照，先于任何数值比较。
    statcontext={'bit_length':summary.get('bit_length'),'alphabet':2,
                 'symbol_coding':'二进制位（指纹为0/1位串）',
                 'group_fields':summary.get('group_fields'),'pairing_mode':summary.get('pairing_mode'),
                 'identity_field_selected':any(f in (summary.get('group_fields') or []) for f in ('entity_id','physical_device_id')),
                 'identity_verified':False,
                 'identity_semantics':'字段名不能确认物理身份；实物-位置/挑战的复合标签不能当成独立实物数',
                 'forced_balance_responses':forced,'threshold':summary.get('threshold'),
                 'processing_config_ids':sorted(config_ids),
                 'note':'引用文献数值前，必须先把本表与文献记录的bits/alphabet/统计组逐项核对；任何一项实质不一致即判不可比'}
    experiment={'dataset_metadata':metadata,'processing_profiles':profiles,
        'extraction_experiment_snapshot':semantic_snapshot,
        'experiment_readme':readme,
        'statistical_context':statcontext,'user_question':question[:3000]}
    lit=literature_evidence(literature_path,experiment=experiment)
    return {'schema':'optical-puf-kimi-evidence-2','analysis_id':analysis_id,'analysis_created_at':run['created_at'],
        'metrics_engine_sha256':run['engine_sha256'],
        'analysis':experiment_details({k:v for k,v in summary.items() if k not in ('source','feature_output','fingerprint_database')}),
        'statistical_context':statcontext,
        'readable_experiment':build_experiment_brief(summary,members),
        'selected_responses':len(members),'extraction_coverage':coverage,'condition_value_counts':labels,
        'processing_profiles':profiles,'dataset_metadata':metadata,'extraction_experiment_snapshot':semantic_snapshot,
        'extraction_batches':batches,
        'experiment_readme':experiment['experiment_readme'],
        'detected_limits':warnings,
        'interpretation_rules':{'source':'文献库documentation表（领域判读规范，须落到本次数据说明约束）','items':lit['interpretation_rules']},
        'literature':lit,'user_question':question[:3000]}


def request_feedback(evidence,config,cancel=None,opener=urlopen):
    config=validate_config(config)
    if not config['api_key']:raise ValueError('请在AI设置中填写Kimi API Key，或设置MOONSHOT_API_KEY环境变量')
    if cancel and cancel.is_set():raise ValueError('已停止等待AI反馈')
    body={'model':config['model'],'messages':[{'role':'system','content':SYSTEM_PROMPT},
        {'role':'user','content':dumps(evidence)}],'stream':False,'max_tokens':8192}
    if config['model'].startswith('kimi-k3'):body['reasoning_effort']='low'
    req=Request(config['base_url']+'/chat/completions',data=dumps(body).encode('utf-8'),
        headers={'Authorization':'Bearer '+config['api_key'],'Content-Type':'application/json'},method='POST')
    try:
        with opener(req,timeout=600) as response:data=json.load(response)
    except HTTPError as exc:
        errors={400:'模型名称或请求参数不被支持，请核对AI设置',401:'API Key无效，或Key与服务地址不匹配',
            403:'此Key没有调用权限',404:'服务地址或模型不存在',429:'调用限流或可用额度不足，请稍后检查账户'}
        raise ValueError(f'Kimi HTTP {exc.code}：'+errors.get(exc.code,'服务未完成请求，请稍后重试')) from None
    except URLError as exc:
        if isinstance(getattr(exc,'reason',None),TimeoutError):
            raise ValueError('Kimi 想了太久（超过10分钟）还没返回：K3 系列都必须思考，可在AI设置里换高速版 kimi-k3.1-pro-highspeed 后重试') from None
        raise ValueError('连接Kimi失败，请检查网络或服务地址') from None
    except (TimeoutError,OSError) as exc:
        raise ValueError('Kimi 想了太久（超过10分钟）还没返回：K3 系列都必须思考，可在AI设置里换高速版 kimi-k3.1-pro-highspeed 后重试') from None
    except ValueError:raise ValueError('Kimi未返回有效JSON响应') from None
    if cancel and cancel.is_set():raise ValueError('已停止等待AI反馈')
    try:
        choice=data['choices'][0];answer=choice['message']['content']
        if not isinstance(answer,str) or not answer.strip():raise ValueError()
    except (KeyError,IndexError,TypeError,ValueError):raise ValueError('Kimi没有返回有效回答，请核对模型或重试') from None
    result={**decode_answer(answer),'model_content_raw':answer,'feedback_format':FEEDBACK_FORMAT,
            'response_id':data.get('id'),'model':data.get('model',config['model']),
            'usage':data.get('usage'),'finish_reason':choice.get('finish_reason'),
            'truncated':choice.get('finish_reason')=='length'}
    result['citation_audit']=audit_feedback(evidence,result)
    return result


def save_feedback(output,evidence,result,config):
    folder=Path(output)/'ai_feedback'/uuid.uuid4().hex
    folder.mkdir(parents=True,exist_ok=False)
    (folder/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    references=[{'citation_id':p['citation_id'],'title':p['title'],'doi':p['doi'],'source_url':p['source_url']}
                for p in evidence['literature']['records']]
    audit=audit_feedback(evidence,result)
    unknown=audit['unknown_citation_ids']
    record={**result,'analysis_id':evidence['analysis_id'],'created_at':now(),
            'endpoint':validate_config(config)['base_url'],'prompt_sha256':hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
            'evidence_sha256':hashlib.sha256(dumps(evidence).encode()).hexdigest(),'references':references,
            'unknown_citation_ids':unknown,'citation_audit':audit,
            'citation_check':audit['scope']}
    (folder/'response.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    notes=('\n\n注意：输出达到长度上限，内容可能不完整。' if result.get('truncated') else '')
    if unknown:notes+='\n\n注意：回答出现库外引用编号：'+', '.join(unknown)
    (folder/'citation_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'citation_audit.md').write_text(audit_text(audit),encoding='utf-8')
    notes+='\n\n'+audit_text(audit)
    text=f"# Kimi反馈\n\n分析ID：{evidence['analysis_id']}\n\nAI解释供复核，不覆盖软件指标或作为认证结论。\n\n{result['answer']}{notes}\n\n候选文献（不代表全部被引用）：\n\n"
    text+='\n'.join(f"- [{p['citation_id']}] {p['title']} — https://doi.org/{p['doi']}" for p in references)
    (folder/'feedback.md').write_text(text,encoding='utf-8')
    from .feedback_view import focus_text,metric_overview
    (folder/'highlights.md').write_text('# Kimi重点反馈\n\n**'+audit['summary']+'**\n\n'+
        ('存在待核实项，请先阅读同目录citation_audit.md。\n\n' if audit['status']!='passed' else '')+
        metric_overview(evidence)+'\n\n'+focus_text(result['answer'])+
        '\n\n完整回答及候选论文见同目录feedback.md；本页不改变原始指标。\n',encoding='utf-8')
    return folder
