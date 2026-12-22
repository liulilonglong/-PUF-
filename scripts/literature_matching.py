"""Local, explainable retrieval. Similarity is not experimental comparability."""
import hashlib
import re
import sqlite3
from collections import Counter


FAMILIES = {
    'texture': ('famos', '纹理', '纸盒', '纸板', '纸基', 'paper', 'microstructure', 'cardboard', 'surface texture'),
    'speckle': ('zenodo_hyper', 'hyper', '散斑', '散射', 'speckle', 'scattering', '液晶'),
    'fiber': ('zenodo_fiber', 'fiber', 'fibre', '光纤'),
    'spectrum': ('光谱', 'spectral', 'spectrum', 'spectra'),
    'mim': ('mim', '金属岛', '金属纳米', '金纳米', '超表面', 'metasurface', 'plasmonic', '随机迷宫'),
}
MATERIALS = {
    'glass': ('glass', '玻璃'), 'polycarbonate': ('polycarbonate', '聚碳酸酯'),
    'paper': ('cardboard', 'paper', '纸板', '纸盒', '纸基'),
    'silk': ('silk', '丝纤维', '丝素'), 'liquid_crystal': ('liquid crystal', '液晶'),
    'gold': ('gold', '金纳米', '金镜'), 'polymer': ('polymer', '聚合物'),
}
CODINGS = {
    'dct': ('dct', '离散余弦'), 'density': ('density', '黑斑', '密度'),
    'sample': ('抽样', 'sample-sign', '采样判位'), 'spectrum_blocks': ('区块', 'block', '均值差'),
}
APPLICATIONS = {
    'packaging': ('包装', '纸盒', '纸板', 'packaging', 'cardboard'),
    'identity_card': ('身份卡', '证件', 'id card', 'identity card'),
    'medicine': ('药品', '药物', '可食用', 'pharmaceutical', 'edible'),
    'key_generation': ('密钥', '加密', 'encryption', 'key generation'),
}
SEMANTIC_KEYS = (
    'specimen', 'conditions', 'measurement_conditions', 'label_field_dictionary', 'unknowns',
    'optical_systems', 'paper_title', 'paper_doi', 'dataset_doi', 'facts_vs_conventions',
    'label_semantics', 'interpretation_limits', 'application', 'material', 'puf_type',
    'experiment', 'acquisition', 'sampling_protocol', 'identity_semantics', 'algorithm',
)


def _text(value):
    # Field names such as paper_doi must not become a false paper-material hit.
    if isinstance(value,dict):return ' '.join(_text(v) for v in value.values())
    if isinstance(value,(list,tuple)):return ' '.join(_text(v) for v in value)
    return str(value or '').lower()


def _hits(text, groups):
    return {name for name, words in groups.items() if any(
        re.search(r'(?<![a-z])' + re.escape(word) + r'(?![a-z])', text)
        if word.isascii() else word in text for word in words)}


def experiment_query(experiment):
    """Only explicit experiment data establishes modality; questions add interests."""
    e = experiment or {}
    metadata = e.get('dataset_metadata', [])
    kinds = {str(m.get('kind', '')).lower() for m in metadata}
    text = _text({k: e.get(k) for k in (
        'dataset_metadata', 'extraction_experiment_snapshot', 'experiment_readme')})
    coding_text=text+' '+_text(e.get('processing_profiles',{}))
    primary = set()
    for family, aliases in {'texture': ('famos',), 'speckle': ('zenodo_hyper',),
                            'fiber': ('zenodo_fiber',), 'mim': ('mim',)}.items():
        if kinds.intersection(aliases): primary.add(family)
    families = primary or _hits(text, FAMILIES)
    if 'fiber' in families:families.add('spectrum')
    def source_dois(value):
        found=[]
        if isinstance(value,dict):
            for key,child in value.items():
                if key in ('paper_doi','source_paper_doi','dataset_doi'):
                    found.extend(re.findall(r'10\.\d{4,9}/[^\s"\\,;，；]+',str(child).lower()))
                elif isinstance(child,(dict,list)):found.extend(source_dois(child))
        elif isinstance(value,list):
            for child in value:found.extend(source_dois(child))
        return found
    return {'families': sorted(families), 'materials': sorted(_hits(text, MATERIALS)),
            'codings': sorted(_hits(coding_text, CODINGS)),
            'applications':sorted(_hits(text,APPLICATIONS)),
            'dois': sorted(set(source_dois(metadata)+source_dois(e.get('extraction_experiment_snapshot',{})))),
            'interests': sorted(_hits(str(e.get('user_question', '')).lower(), FAMILIES)),
            'statistical_context': e.get('statistical_context', {}),
            'note': '按显式来源、材料、模态和编码检索；相关不等于实验可比。未填信息保持未知。'}


def compatibility(record, context):
    """Do not infer device identity or identical protocols from field names."""
    checks = []
    for key, current, reference in (
        ('码长', context.get('bit_length'), record.get('bit_length')),
        ('符号字母表', context.get('alphabet'), record.get('alphabet_size')),
    ):
        state = 'unknown' if current is None or reference is None else (
            'same' if current == reference else 'different')
        checks.append({'dimension': key, 'experiment': current, 'paper': reference, 'state': state})
    checks += [
        {'dimension': '物理身份与挑战定义', 'state': 'unknown',
         'experiment': context.get('identity_semantics', '标签名不能证明独立实物身份'),
         'paper': record.get('condition')},
        {'dimension': '采集条件与配对统计口径', 'state': 'unknown',
         'experiment': {'group_fields': context.get('group_fields'), 'pairing_mode': context.get('pairing_mode')},
         'paper': [{k: m.get(k) for k in ('name', 'entity_count', 'response_count', 'comparison_count',
                    'repeated_cycles', 'count_note')} for m in record.get('metrics', [])]},
        {'dimension': '提取算法与参数', 'state': 'unknown',
         'experiment': context.get('processing_config_ids'),
         'paper': '须结合原文方法核实；同为256位不能证明算法一致'},
    ]
    mismatch = any(c['state'] == 'different' for c in checks)
    return {'status': '存在口径差异，不可直接数值对比' if mismatch else '信息不足，尚未确认实验可比',
            'quantitative_comparison_allowed': False, 'checks': checks,
            'note': '文献原值可作为带限定的案例引用，不能据此排名、设置合格线或推断器件数量。'}


def match_record(record, query):
    # Exclusion notes (e.g. "these values do NOT belong to FAMOS") must not
    # make an unrelated silk specimen a FAMOS match.
    text = _text({k: record.get(k) for k in ('title', 'material', 'application', 'puf_type', 'condition')})
    families = _hits(text, FAMILIES)
    materials = _hits(text, MATERIALS)
    codings = _hits(text, CODINGS)
    shared = families.intersection(query['families'])
    score = sum(5 if x=='spectrum' else 12 for x in shared); reasons = []; differences = []
    if shared: reasons.append('采集/响应类型相关：' + '、'.join(sorted(shared)))
    source = str(record.get('doi', '')).lower() in query['dois']
    if source: score += 100; reasons.append('与本次记录的论文DOI一致')
    for label, found, weight in (
        ('材料', materials.intersection(query['materials']), 8),
        ('编码方法', codings.intersection(query['codings']), 10),
        ('应用目的',_hits(text,APPLICATIONS).intersection(query['applications']),4),
        ('补充问题主题', families.intersection(query['interests']), 3),
    ):
        if found: score += weight * len(found); reasons.append(label + '相关：' + '、'.join(sorted(found)))
    if query['families'] and families and not shared:
        score -= 8; differences.append('响应类型与当前实验不同，只能借鉴方法')
    if not reasons: reasons.append('未找到明确实验主题匹配，只提供方法背景')
    return {'score': score, 'reasons': reasons, 'differences': differences,
            'role': '同源文献' if source else ('相关案例' if score > 0 else '方法背景'),
            'compatibility': compatibility(record, query['statistical_context'])}


def retrieve(path, limit=12, experiment=None):
    if not path.is_file():
        return {'status': '论文库不存在，不能提供文献支持', 'records': [], 'catalog': {},
                'interpretation_rules': [], 'retrieval': {'query': experiment_query(experiment)}}
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute('''SELECT r.*,p.title,p.doi,p.publication_year,p.source_url
            FROM records r JOIN papers p ON p.id=r.paper_id ORDER BY r.id''')]
        metrics = {}
        for r in conn.execute('SELECT * FROM metrics ORDER BY record_id,name'):
            metrics.setdefault(r['record_id'], []).append(dict(r))
        alternatives = {}
        for r in conn.execute('SELECT * FROM alternative_reports ORDER BY record_id'):
            alternatives.setdefault(r['record_id'], []).append(dict(r))
        rules = [dict(r) for r in conn.execute('SELECT * FROM documentation')]
        papers_total = conn.execute('SELECT COUNT(*) FROM papers').fetchone()[0]
    finally:
        conn.close()
    query = experiment_query(experiment)
    for row in rows:
        # Preserve every metric field, including NULL reasons and original extraction/count notes.
        row['metrics'] = metrics.get(row['id'], [])
        row['metrics_missing'] = [m['name'] for m in row['metrics'] if m['mean_value'] is None]
        row['alternative_reports'] = alternatives.get(row['id'], [])
        row['citation_id'] = 'L' + str(row['id'])
        row['match'] = match_record(row, query)
    def quality(row):
        return sum(m.get('mean_value') is not None and bool(m.get('source_locator'))
                   and bool(m.get('evidence_token')) for m in row['metrics'])
    ranked = sorted(rows, key=lambda r: (r['match']['score'], quality(r), r['publication_year'], -r['id']), reverse=True)
    relevant = [r for r in ranked if r['match']['score'] > 0]
    # Relevant catalogue-only papers beat unrelated numeric papers. Do not pad a
    # known experiment with arbitrary material systems just to reach twelve.
    chosen = (relevant if relevant else ranked[:3])[:max(0, limit)]
    categories = Counter()
    for row in rows:
        match = re.search(r'【类别】([^；]+)', row.get('notes') or '')
        categories[match[1] if match else '未分类'] += 1
    catalog = {'papers_total': papers_total, 'records_total': len(rows),
               'papers_with_numeric_metrics': len({r['paper_id'] for r in rows if any(
                   m.get('mean_value') is not None for m in r['metrics'])}),
               'categories': dict(categories), 'selected_records': len(chosen),
               'note': f'库中{papers_total}篇论文，本次提供{len(chosen)}条完整实验记录；不等于阅读全文。'}
    return {'status': '按本次实验检索的候选案例；不是应用合格标准',
            'database_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'catalog': catalog, 'records': chosen, 'interpretation_rules': rules,
            'retrieval': {'version': 'experiment-match-1', 'query': query,
                          'matched_records': len(relevant), 'fallback': not bool(relevant),
                          'strategy': '来源DOI、响应类型、材料、编码方法优先，其次来源完整度；不按指标好坏选文献'},
            'preservation': '选中记录、指标、缺失原因、原值上下文和其他报告均原样保留，不截短。'}
