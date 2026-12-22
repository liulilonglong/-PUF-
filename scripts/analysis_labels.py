"""Semantic analysis fields; source metadata remains available in record details."""

EXPERIMENT_FIELDS = {
    'entity_id':'实物身份', 'physical_device_id':'物理器件身份',
    'condition_id':'实验条件', 'camera':'相机', 'round':'采集轮次',
    'illumination_mode':'成像模式', 'image_role':'图片用途', 'data_role':'数据用途',
    'figure_case':'辅助实验案例', 'level_id':'变换级别',
    'probe_id':'探测挑战', 'transform_pattern_id':'变换图案',
    'response_number_original':'原响应编号', 'repeat_id':'重复采集编号',
    'author_group':'作者实验分组', 'medium':'样品介质', 'source_variant':'实验子组',
    'measurement_index':'测量序号', 'concentration_group_index':'浓度组',
    'concentration_value':'第一浓度值', 'concentration_value_second':'第二浓度值',
    'concentration_unit':'浓度单位', 'analyte':'分析物',
}
ALGORITHM_FIELDS = {
    'feature_algorithm':'提取算法版本', 'processing_name':'算法配置名称',
    'processing_config_id':'算法配置ID',
    'processing_threshold_offset':'MIM阈值偏移',
    'processing_dct_threshold':'DCT判位阈值',
    'processing_hyper_seed':'Hyper抽样种子',
    'processing_fiber_threshold':'光谱均值差阈值',
}


def available_fields(records):
    """Never promote filenames, statistics, aliases or candidate identities to labels."""
    present={k for row in records for k,v in row['labels'].items() if v is not None and str(v)!=''}
    return [k for fields in (EXPERIMENT_FIELDS,ALGORITHM_FIELDS) for k in fields if k in present]


def field_label(field):
    if field in EXPERIMENT_FIELDS:return '实验条件 · '+EXPERIMENT_FIELDS[field]
    if field in ALGORITHM_FIELDS:return '算法条件 · '+ALGORITHM_FIELDS[field]
    return field
