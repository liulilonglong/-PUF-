"""Explain saved classification choices without inventing laboratory facts.

This projection counts labels and pair membership, never reads/recomputes bits.
Pair counts are obtained in linear time, including the reference-only modes.
"""
from collections import Counter, defaultdict
import re

from .analysis_labels import EXPERIMENT_FIELDS, ALGORITHM_FIELDS


VERSION = 'readable-experiment-1'
ALL_PAIRS = '全部无序两两比较'
REFERENCE_PAIRS = '每组首条参考对其余记录'
REFERENCES_ONLY = '仅比较每组首条参考'
UNKNOWN = '〈未知〉'
NAMES = {**EXPERIMENT_FIELDS, **ALGORITHM_FIELDS}


def _value(value):
    return UNKNOWN if value is None or value == '' else str(value)


def _choose(count):
    return count * (count - 1) // 2


def _counts(rows, field):
    return Counter(_value(row['labels'].get(field)) for row in rows)


def _preview(counts, limit=6):
    return {'不同取值数': len(counts),
            '取值示例及响应数': dict(counts.most_common(limit)),
            '未展示的不同取值数': max(0, len(counts) - limit)}


def _relations(groups, field, mode):
    """Count equal-label pairs inside/outside groups without enumerating pairs."""
    rows = [r for group in groups for r in group]
    values = _counts(rows, field)
    if UNKNOWN in values:
        return {'标签': NAMES.get(field, field), '缺标签响应数': values[UNKNOWN],
                '说明': '有缺失标签，不将两个未知值当作同一个已知条件。'}
    if mode == ALL_PAIRS:
        inside = sum(_choose(len(g)) for g in groups)
        same_inside = sum(sum(_choose(n) for n in _counts(g, field).values()) for g in groups)
        outside = _choose(len(rows)) - inside
        same_outside = sum(_choose(n) for n in values.values()) - same_inside
    elif mode == REFERENCE_PAIRS:
        refs = Counter(_value(g[0]['labels'].get(field)) for g in groups)
        others = Counter(_value(r['labels'].get(field)) for g in groups for r in g[1:])
        inside = len(rows) - len(groups)
        same_inside = sum(sum(_value(r['labels'].get(field)) == _value(g[0]['labels'].get(field))
                              for r in g[1:]) for g in groups)
        outside = inside * (len(groups) - 1)
        same_outside = sum(n * others[v] for v, n in refs.items()) - same_inside
    elif mode == REFERENCES_ONLY:
        refs = Counter(_value(g[0]['labels'].get(field)) for g in groups)
        inside = same_inside = 0
        outside = _choose(len(groups))
        same_outside = sum(_choose(n) for n in refs.values())
    else:
        return {'标签': NAMES.get(field, field), '说明': '未识别的历史配对方式，不推算比较集合。'}
    return {'标签': NAMES.get(field, field),
            '组内': {'相同标签值的配对数': same_inside, '不同标签值的配对数': inside - same_inside},
            '组间': {'相同标签值的配对数': same_outside, '不同标签值的配对数': outside - same_outside},
            '说明': '这是标签关系计数，不是新增HD测量，也不证明两个身份标签对应独立实物。'}


def build_experiment_brief(summary, members):
    fields = summary.get('group_fields') or []
    mode = summary.get('pairing_mode')
    groups = defaultdict(list)
    for row in sorted(members, key=lambda r: r['record_id']):
        groups[tuple(_value(row['labels'].get(f)) for f in fields)].append(row)
    grouped = list(groups.values())
    experiments = []
    algorithms = []
    for field, name in NAMES.items():
        if not any(field in row['labels'] for row in members):
            continue
        item = {'标签': name, **_preview(_counts(members, field))}
        (experiments if field in EXPERIMENT_FIELDS else algorithms).append(item)
    examples = []
    for key, rows in list(groups.items())[:3]:
        changing = {}
        for field in ('entity_id', 'physical_device_id', 'camera', 'round', 'condition_id',
                      'repeat_id', 'illumination_mode', 'level_id', 'probe_id'):
            if field not in fields and any(field in row['labels'] for row in rows):
                changing[NAMES[field]] = _preview(_counts(rows, field), 4)
        examples.append({'分组条件': {NAMES.get(f, f): v for f, v in zip(fields, key)},
                         '响应数': len(rows), '组内其他条件': changing})
    hints = []
    for field, label in (('camera', '相机'), ('round', '采集轮次'), ('condition_id', '实验条件')):
        counts = _counts(members, field)
        counts.pop(UNKNOWN, None)
        if counts:
            hints.append({'标签观察': f'本次出现{len(counts)}种{label}标签值。',
                          '可推测的步骤': f'实验可能按{label}组织了采集或数据分类。',
                          '需确认': '标签差异代表何种实际操作，须结合实验说明；不能推定未记录的设备参数或采集时间。'})
    position_labels = [re.fullmatch(r'([A-Za-z]+\d+)[-_](\d+P\d+)(?:MM)?', value, re.I)
                       for value in _counts(members, 'entity_id') if value != UNKNOWN]
    if position_labels and all(position_labels):
        hints.append({'标签观察': '身份标签形如“样本前缀-位置读数”，例如' + position_labels[0][0] + '。',
                      '可推测的步骤': '可能先固定一个样本，在多个位置分别重复采集；当前身份标签可能合并了样本与位置。',
                      '前缀种类数': len({m[1].upper() for m in position_labels}),
                      '读数种类数': len({m[2].upper() for m in position_labels}),
                      '需确认': '前缀不直接等于材料种类或独立实物；读数是否为位移、单位和方向均须实验说明确认。'})
    relations = [_relations(grouped, f, mode) for f in
                 ('entity_id', 'physical_device_id', 'camera', 'round', 'condition_id')
                 if any(f in row['labels'] for row in members)]
    explanations = {
        ALL_PAIRS: '所选记录无序两两比较：同组计为组内，不同组计为组间，不是按拍摄顺序比较相邻图片。',
        REFERENCE_PAIRS: '每组按记录ID排序取首条作参考；只比较参考与非参考，包括跨组参考—非参考，组间不只比较参考之间。',
        REFERENCES_ONLY: '每组只保留首条参考，再比较不同组参考；本方案没有组内重复性配对。',
    }
    return {'version': VERSION,
            '用途': '帮助解释本次实际参与记录、分类标准与可能的实验步骤；不替代原始实验记录。',
            '已记录的分类标准': {
                '参与响应数': len(members), '分组标签': [NAMES.get(f, f) for f in fields],
                '分组含义': '以下标签取值全部相同才归为一组：' + '、'.join(NAMES.get(f, f) for f in fields),
                '实际组数': len(groups), '每组响应数分布': dict(sorted(Counter(len(g) for g in grouped).items())),
                '过滤条件': [{'标签': NAMES.get(f, f), '允许取值': values} for f, values in summary.get('filters', {}).items()],
                '配对方式': mode, '配对含义': explanations.get(mode, '历史配对方式，请依据原统计记录。'),
                '允许缺失标签成组': bool(summary.get('include_unknown')),
                '允许跨处理配置比较': bool(summary.get('allow_mixed'))},
            '实验标签观察': experiments, '算法标签观察': algorithms,
            '分组示例': examples, '比较对的标签关系': relations,
            '实验步骤推测线索': hints,
            '解释要求': '先引用实验说明与处理配置，再用标签推测缺失步骤；明确写“标签显示”“推测”“待确认”。'
                        '不得把推测作为事实，也不得因无法还原全部过程而只输出缺信息警告。'}
