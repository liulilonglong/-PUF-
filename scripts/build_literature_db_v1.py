"""Build the first ten manually checked optical-PUF literature records."""
from pathlib import Path
import hashlib
import os
import sys
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data' / 'literature'
DB = OUT / '光学PUF文献指标库.db'


def metric(value=None, *, sd=None, pm=None, minimum=None, maximum=None,
           count=None, unit=None, entities=None, responses=None, pairs=None,
           repeats=None, page=None, locator='', token=None, note='', method='reported',
           missing='已核查的原文位置未明确报告此指标', count_note='原文未明确此指标的统计数据量'):
    return dict(value=value, sd=sd, pm=pm, minimum=minimum, maximum=maximum,
                count=count, unit=unit, entities=entities, responses=responses,
                pairs=pairs, repeats=repeats, page=page, locator=locator,
                token=token, note=note, method=method, missing=missing,
                count_note=count_note)


records = [
    dict(key='silk', doi='10.1038/s41467-021-27278-5', year=2022,
         title='Revisiting silk: a lens-free optical physical unclonable function',
         application='丝纤维身份卡认证及图像编码演示', readout='图片', material='天然丝纤维的随机衍射光斑',
         condition='论文图5的身份卡统计；相同挑战重复读出与不同卡比较', alphabet=2, bits=768,
         notes='作者报告总码长768位；单挑战提取64位。不同指标涉及的挑战合并方式需保留原文限定。示例中的0.0309/0.4990属于本文，不能归到FAMOS。',
         metrics={
             'intra_hd': metric(.0309, sd=.0190, count=30, unit='身份卡', entities=30, repeats=10, page=8, locator='Fig.5c；Performance of LOP-PUFs', token='0.0309', count_note='30张卡、相同10个挑战周期；完整配对数未明确'),
             'inter_hd': metric(.4990, sd=.0269, count=30, unit='身份卡', entities=30, page=8, locator='Fig.5c；正文30 silk ID cards over 9 challenges', token='0.4990', count_note='30张卡、9个挑战；总距离条数未明确，不填435×9'),
             'uniformity': metric(.4972, sd=.0197, page=8, locator='Fig.5b', token='0.4972', note='图中均值与标准差；该直方图的单独N未明确'),
             'enib': metric(345, count=30, unit='身份卡（沿用Inter-HD统计组）', entities=30, page=9, locator='正文DoF；Eq.(5)', token='345', note='原文称DoF；由Inter-HD分布估计，数据组关联Fig.5c', count_note='沿用Inter-HD组；原文未单列ENIB配对条数'),
         }),
    dict(key='meta', doi='10.1038/s41467-025-61570-y', year=2025,
         title='Quasi-ordered plasmonic metasurfaces with unclonable stochastic scattering for secure authentication',
         application='隐藏式证件及二维码防伪认证', readout='图片', material='金纳米颗粒/介质间隔层/金镜超表面散射图',
         condition='Fig.4主统计组，50×50位；未混入Fig.5不同颜色组', alphabet=2, bits=2500,
         notes='采用正文0.494，与摘要0.496不同，保留正文组别。500个PUF keys是选取的超表面区域/密钥，不等同于500片独立晶圆。',
         metrics={
             'intra_hd': metric(.025, sd=.015, page=4, locator='Fig.4D；Performance of scattering PUF keys', token='0.025'),
             'inter_hd': metric(.494, sd=.021, count=500, unit='PUF区域/密钥', entities=500, page=4, locator='Fig.4D/E；all possible 500 PUF key pairs', token='0.494', count_note='500个密钥两两比较；原文未明确去除对角/重复方向后的直方图计数，pairs留NULL'),
             'uniformity': metric(.501, sd=.028, count=500, unit='PUF区域/密钥', entities=500, page=4, locator='Fig.4C', token='0.501', count_note='正文明确across all 500 PUF keys'),
             'enib': metric(567, count=500, unit='PUF区域/密钥（沿用Inter-HD统计组）', entities=500, page=5, locator='Fig.4B；practical key capacity 2^567', token='567', note='原图4B标注DoF 567；原文由Inter-HD分布估计', count_note='沿用Inter-HD组，原文未单列距离样本总数'),
         }),
    dict(key='hyper', doi='10.1038/s41563-023-01734-7', year=2024,
         title='All-optical multilevel physical unclonable functions',
         application='可重配置身份认证及多客户端认证研究', readout='图片', material='聚合物分散/稳定液晶薄膜的光学散斑',
         condition='Fig.3b单级HPUF；保持单级物理配置，使用多个探测挑战', alphabet=2, bits=7056,
         notes='928属于同一器件的多挑战unlike-FHD分析，不能当成不同独立器件的Inter-HD/ENIB基准。图5的950/1750属于其他响应集合，未合并到本记录。',
         metrics={
             'intra_hd': metric(missing='Fig.3b为分布图，已读正文未明确该组均值；未对曲线做数字化估读', page=4, locator='Fig.3b'),
             'inter_hd': metric(missing='主文单级图3b的unlike包括同一物理器件不同挑战；独立器件Inter-HD均值未在已核查位置报告', page=5, locator='正文指向Supplementary Fig.6'),
             'uniformity': metric(missing='已核查主文未明确报告本单级组1占比的数值', page=5, locator='单级HPUF统计'),
             'enib': metric(928, page=5, locator='N1Level=928；Fig.3b；Methods PDF p10', token='928', note='作者报告独立比特数；估计分布为单器件多挑战响应。Methods列100挑战但没有明确ENIB最终纳入响应/配对总量', count_note='不能把100个挑战直接当成ENIB配对样本数'),
         }),
    dict(key='silicon', doi='10.1038/s41467-024-47479-y', year=2024,
         title='All-silicon multidimensionally-encoded optical physical unclonable functions for integrated circuit anti-counterfeiting',
         application='集成电路防伪与物联网器件双向认证', readout='图片（PL波长分布）', material='硅超表面耦合Er-Si量子点',
         condition='R4通道，Si量子点PL波长；均值优先保存正文Fig.4组', alphabet=2, bits=None,
         notes='Intra-HD正文为0.0119，Table1 R4为0.0120，原文内部差异另存alternative_reports。20×20像素用于理论容量，未据此推定本HD试验比特长度。',
         metrics={
             'intra_hd': metric(.0119, minimum=.0025, maximum=.0425, count=100, unit='重复采集图像', responses=100, entities=1, page=7, locator='Fig.4e；正文', token='0.0119', count_note='正文100张同一位置的重复图；实际距离配对数未明确'),
             'inter_hd': metric(.5004, count=100, unit='不同PUF/位置图像', entities=100, responses=100, page=7, locator='Fig.4e；正文', token='0.5004', count_note='100 different PUFs，样本为不同位置；pairs未明确'),
             'uniformity': metric(.5006, count=100, unit='图像', responses=100, page=8, locator='Table1 R4；Fig.4b/PDF p6给N=100', token='0.5006', count_note='Fig.4b明确100 images'),
             'enib': metric(missing='已核查主文未明确报告独立比特数；理论5^400容量不转换为ENIB'),
         }),
    dict(key='printed', doi='10.1038/s41467-024-45428-3', year=2024,
         title='Printed smart devices for anti-counterfeiting allowing precise identification with household equipment',
         application='可印刷标签防伪与家用设备识别', readout='图片（仅光学通道）', material='激光打印碳化微孔图案',
         condition='微孔图案的光学二进制统计；排除十六进制电阻通道', alphabet=2, bits=None,
         notes='主文有100个器件、每个重定位后扫描两次，但未明确均匀性统计实际取100还是200图，count留NULL。补充表S1的HD均值尚待读取。0.937/0.029是电学十六进制通道，未填入本光学记录。',
         metrics={
             'intra_hd': metric(missing='主文指向Supplementary Table S1；补充表尚未获取核查，留NULL', page=4, locator='光学段落；Supplementary Table S1'),
             'inter_hd': metric(missing='主文指向Supplementary Table S1；补充表尚未获取核查，留NULL', page=4, locator='光学段落；Supplementary Table S1'),
             'uniformity': metric(.481, sd=.056, page=4, locator='光学段落；Supplementary Table S1', token='0.481', count_note='100器件各扫描两次是实验总体，实际uniformity样本N未明确'),
             'enib': metric(),
         }),
    dict(key='bright', doi='10.1038/s41467-024-55646-4', year=2025,
         title='Bright and stable anti-counterfeiting devices with independent stochastic processes covering multiple length scales',
         application='荧光微点标签防伪与对象识别', readout='图片（RGB荧光）', material='半导体聚合物纳米颗粒在聚苯乙烯中的随机微点',
         condition='Fig.3微点统计；每微点216位；主文100微点，图3e的50微点仅为码字展示', alphabet=2, bits=216,
         notes='±宽度原文没有在同句统一指明统计类型，存reported_plus_minus，不自行当成范围或95%CI。图3e50微点/10800位不能替代指标正文100微点。',
         metrics={
             'intra_hd': metric(.05568, pm=.0181, count=100, unit='微点', entities=100, page=4, locator='Fig.3f；正文100 microspots', token='0.05568', count_note='正文给微点数，重复图像与配对总数未明确'),
             'inter_hd': metric(.5000, pm=.0427, page=4, locator='Fig.3f Gaussian peak；正文', token='0.5000', count_note='正文未单独明确此拟合直方图的N；上下文存在50/100微点不同用途'),
             'uniformity': metric(.4948, pm=.0064, count=100, unit='微点', entities=100, page=4, locator='正文与Fig.S8', token='0.4948', count_note='正文明确from 100 different microspots'),
             'enib': metric(),
         }),
    dict(key='photoacoustic', doi='10.1038/s41467-025-62747-1', year=2025,
         title='Light in, sound keys out: photoacoustic PUFs from stochastic nanocomposites',
         application='可转移及可穿戴表面认证', readout='图片（光激发声学成像）', material='CuO/SnO2随机纳米复合薄膜',
         condition='Fig.3，1:1复合薄膜主组，10个非重叠区域；非纯CuO对照组', alphabet=2, bits=62500,
         notes='光声PUF为光激发、声学读出，非纯光学相机读出。Intra-HD由主文91%一致率换算，属于有标记的推导值。',
         metrics={
             'intra_hd': metric(.09, count=100, unit='重复测量', entities=1, responses=100, page=6, locator='正文；Fig.3j', token='91%', method='derived_complement', note='原文报告平均bit-level agreement 91%；按错位率=1-0.91得约0.09，原值已取整，非原文直接HD均值', count_note='原文100 measurements；是否含reference及确切配对总数未明确'),
             'inter_hd': metric(.4969, sd=.0573, count=10, unit='同一薄膜的非重叠区域', entities=10, page=4, locator='Fig.3f；正文', token='49.69%', note='49.69%±5.73%换算到0–1', count_note='10个区域；原文未单列直方图条数'),
             'uniformity': metric(.4954, sd=.0729, count=10, unit='同一薄膜的非重叠区域', entities=10, page=4, locator='Fig.3e；正文', token='49.54%', note='49.54%±7.29%换算到0–1', count_note='正文across ten devices，实际为同膜十个非重叠区域'),
             'enib': metric(missing='Shannon entropy=0.983为每比特熵，未转换成ENIB'),
         }),
    dict(key='solvent', doi='10.1038/s41467-026-74463-5', year=2026,
         title='Solvent-triggered reconfiguration of optical physical unclonable functions',
         application='可重配置光学标签认证与身份更新', readout='图片（六状态识别）', material='PDMS微孔约束聚合物微立方体阵列',
         condition='221个六元状态元素，YOLOv10n读取；独立标签统计', alphabet=6, bits=None,
         notes='本记录是六元符号HD，编码长度为221个元素，不称221二进制位。理想Inter-HD=5/6。二进制比特均匀性不适用。',
         metrics={
             'intra_hd': metric(.0036, pm=.0049, count=50, unit='相对参考的重复测量', entities=1, responses=50, pairs=50, page=7, locator='Fig.4f；Methods Eq.(3)', token='0.0036', count_note='Methods M=50，各自与R0比较'),
             'inter_hd': metric(.8341, pm=.0892, count=80, unit='不同PUF码/标签', entities=80, page=7, locator='Fig.4f；Methods Eq.(2)', token='0.8341', count_note='N=80；全对比较可推3160，但原文未直接报条数，pairs留NULL'),
             'uniformity': metric(missing='不适用二进制1占比；原文为六状态概率及Shannon entropy 2.577 bit/site', page=7, locator='Fig.4e'),
             'enib': metric(missing='原文为六元Shannon信息与有效容量，未报告二进制ENIB'),
         }),
    dict(key='edible', doi='10.1038/s41467-019-14066-5', year=2020,
         title='Edible unclonable functions',
         application='药品单剂量认证与可食用防伪标签', readout='图片（多色荧光）', material='荧光蛋白丝素微颗粒可食用薄膜',
         condition='30个PUF，四响应组合256位；Fig.6a/b的主统计组', alphabet=2, bits=256,
         notes='同器件不同挑战间HD 0.499是响应区分性，未写入Intra-HD；Intra-HD用同挑战重复读出0.0632。',
         metrics={
             'intra_hd': metric(.0632, sd=.0164, count=270, unit='比较对（30器件×9）', entities=30, repeats=10, pairs=270, page=9, locator='Fig.6b caption；正文PDF p6', token='0.0632', note='原文30器件，每器件10周期形成9次比较；270为算术推导的总比较数', count_note='30×9=270，推导；原文明确每器件九次比较'),
             'inter_hd': metric(.5032, sd=.0458, count=435, unit='不同器件比较对', entities=30, pairs=435, page=5, locator='正文明确30C2=435；Fig.6b PDF p9', token='0.5032', count_note='正文直接给出435次比较'),
             'uniformity': metric(.5, count=30, unit='PUF器件', entities=30, page=9, locator='Fig.6a caption mean mu=0.5', token='0.5', count_note='图注明确30 different PUFs'),
             'enib': metric(120, count=435, unit='Inter-HD比较对（沿用分布）', entities=30, pairs=435, page=6, locator='degrees of freedom；Fig.6b caption PDF p9', token='120', note='原文DoF；由p=.5032, sigma=.0458估计', count_note='沿用已报告的435对Inter-HD分布'),
         }),
    dict(key='maze', doi='10.1002/advs.75973', year=2026,
         title='Femtosecond-Laser-Induced Physical Unclonable Random Maze Structure for Storage-Free Encryption',
         application='现场密钥生成与FPGA/AES数据保护', readout='图片（仅光学通道）', material='飞秒激光诱导金随机迷宫结构',
         condition='Fig.3c–e光学通道256位，排除电阻与拉曼通道', alphabet=2, bits=256,
         notes='原文称二值化及SHA-256后256位，同时报告低Intra-HD，保留作者数据但其哈希前后评测阶段仍需补充材料核实。',
         metrics={
             'intra_hd': metric(.0094, count=90, unit='同一RMS重复图像/测量', entities=1, responses=90, page=None, locator='Section2.3；Fig.3d', token='0.0094', count_note='图注明确90次重复测量，实际距离配对总数未明确'),
             'inter_hd': metric(.4981, count=90, unit='不同RMS光学图像', entities=90, responses=90, locator='Section2.3；Fig.3e', token='0.4981', count_note='图注明确90 images from different RMSs，pairs未明确'),
             'uniformity': metric(.487, count=90, unit='光学PUF图像', responses=90, locator='Section2.3；Fig.3c', token='0.487', count_note='图注明确90 optical PUF images'),
             'enib': metric(missing='原文另报Shannon/min-entropy，未当作ENIB'),
         }),
]

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE papers (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, doi TEXT NOT NULL UNIQUE,
 publication_year INTEGER NOT NULL, source_url TEXT NOT NULL,
 local_source TEXT, source_sha256 TEXT, checked_on TEXT NOT NULL
);
CREATE TABLE records (
 id INTEGER PRIMARY KEY, paper_id INTEGER NOT NULL UNIQUE REFERENCES papers(id),
 application TEXT NOT NULL, application_status TEXT NOT NULL,
 puf_type TEXT NOT NULL, material TEXT NOT NULL, condition TEXT NOT NULL,
 alphabet_size INTEGER NOT NULL, bit_length INTEGER, symbol_length INTEGER,
 notes TEXT NOT NULL
);
CREATE TABLE metrics (
 id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id),
 name TEXT NOT NULL CHECK(name IN ('intra_hd','inter_hd','uniformity','enib')),
 mean_value REAL, standard_deviation REAL, reported_plus_minus REAL,
 min_value REAL, max_value REAL, value_unit TEXT NOT NULL,
 data_count INTEGER, count_unit TEXT, entity_count INTEGER, response_count INTEGER,
 comparison_count INTEGER, repeated_cycles INTEGER, count_note TEXT NOT NULL,
 extraction_method TEXT NOT NULL, source_page INTEGER, source_locator TEXT NOT NULL,
 evidence_token TEXT, evidence_context TEXT, notes TEXT NOT NULL, null_reason TEXT,
 UNIQUE(record_id,name), CHECK(mean_value IS NULL OR mean_value>=0),
 CHECK(min_value IS NULL OR max_value IS NULL OR min_value<=max_value)
);
CREATE TABLE alternative_reports (
 record_id INTEGER REFERENCES records(id), metric_name TEXT, value REAL,
 source_locator TEXT, explanation TEXT
);
CREATE TABLE documentation (topic TEXT PRIMARY KEY, explanation TEXT NOT NULL);
'''


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    # 安全阀：本脚本只能生成最初的 10 条记录。若目标库已被扩充（>10 篇），
    # 直接运行会把它覆盖回 10 篇，因此默认拒绝，需显式 --overwrite-existing。
    if DB.exists():
        try:
            with sqlite3.connect(DB) as _c:
                _n = _c.execute('SELECT count(*) FROM papers').fetchone()[0]
        except sqlite3.Error:
            _n = 0
        if _n > 10 and '--overwrite-existing' not in sys.argv:
            raise SystemExit(
                f'拒绝执行：{DB.name} 现有 {_n} 篇文献，本脚本只会写入 10 篇。'
                '如确需重建请加参数 --overwrite-existing（会覆盖全部扩充数据）。')
    temporary = DB.with_suffix('.building.db')
    if temporary.exists():
        temporary.unlink()
    con = sqlite3.connect(temporary)
    con.executescript(SCHEMA)
    for index, r in enumerate(records, 1):
        source = OUT / 'sources' / (r['key'] + '.pdf')
        local = source.relative_to(OUT).as_posix() if source.exists() else None
        digest = hashlib.sha256(source.read_bytes()).hexdigest() if source.exists() else None
        url = 'https://pmc.ncbi.nlm.nih.gov/articles/PMC13336482/' if r['key'] == 'maze' else f"https://doi.org/{r['doi']}"
        con.execute('INSERT INTO papers VALUES(?,?,?,?,?,?,?,?)',
                    (index, r['title'], r['doi'], r['year'], url, local, digest, '2026-11-26'))
        con.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (index, index, r['application'], '论文实验或原型演示，非行业验收标准',
                     r['readout'], r['material'], r['condition'], r['alphabet'], r['bits'],
                     221 if r['key']=='solvent' else None, r['notes']))
        for name, m in r['metrics'].items():
            context = None
            if local and m['page']:
                import fitz
                with fitz.open(source) as doc:
                    text = ' '.join(doc[m['page']-1].get_text().split())
                if m['token']:
                    position = text.find(m['token'])
                    if position < 0:
                        raise ValueError(f"Missing evidence token {r['key']}/{name}: {m['token']} page {m['page']}")
                    context = text[max(0,position-220):position+len(m['token'])+320]
            if r['key']=='maze' and m['value'] is not None:
                context = {'intra_hd':'average intra-HD value was 0.0094',
                           'inter_hd':'average inter-HD ... is 0.4981',
                           'uniformity':'average of 0.487'}[name]
            vals=(index, name, m['value'], m['sd'], m['pm'], m['minimum'], m['maximum'],
                  'effective_bits' if name=='enib' else 'fraction_0_1',
                  m['count'],m['unit'],m['entities'],m['responses'],m['pairs'],m['repeats'],
                  m['count_note'], m['method'] if m['value'] is not None else 'not_extracted',
                  m['page'],m['locator'],m['token'],context,m['note'],
                  m['missing'] if m['value'] is None else None)
            con.execute('INSERT INTO metrics(record_id,name,mean_value,standard_deviation,reported_plus_minus,min_value,max_value,value_unit,data_count,count_unit,entity_count,response_count,comparison_count,repeated_cycles,count_note,extraction_method,source_page,source_locator,evidence_token,evidence_context,notes,null_reason) VALUES('+','.join('?'*len(vals))+')', vals)
    con.execute('INSERT INTO alternative_reports VALUES(?,?,?,?,?)', (4,'intra_hd',.0120,'silicon.pdf PDF p8 Table1 R4','正文PDF p7报告0.0119；保留两处原值，主记录采用正文均值及正文范围。'))
    docs={
        '范围':'min_value/max_value只保存作者明确给出的范围。均值±SD不自动当成最小值/最大值。',
        '数据量':'data_count必须连同count_unit读取。器件数、响应数与距离比较对数是不同统计量。空值是真实SQL NULL。',
        '统计来源':'每条指标保存页码、图表或章节、原数值token与局部证据；PDF页码从1开始。',
        '编码':'alphabet_size=2表示二进制；六状态记录的理想Inter-HD为5/6，均匀性字段中的二进制1占比不适用。',
        '缺失':'NULL可能是未报告、补充材料未核查、或本组不适用，详见metrics.null_reason。NULL不代表0。',
        '可比性':'应用字段来自论文用途/演示。数值是特定材料、读出、算法和样本组的实验结果，未生成通用应用合格区间。',
        '推导':'photoacoustic intra=.09由原文91%一致率取补数，精度受原文四舍五入限制；edible 270次为30×9推导。其余缺失均值未从图形估读。',
        'ENIB':'作者的DoF/number of independent bits可归入ENIB；Shannon熵、min-entropy及理论码空间不直接填ENIB。Hyper ENIB是单器件多挑战响应统计，需按scope解释。',
        '主视图':'SELECT * FROM 文献指标汇总; 可查看用户要求的中文列。SELECT * FROM 指标证据; 查看逐指标来源及计数口径。',
        '来源':'sources下9篇PDF及其文本为核查缓存。第10篇maze已核查PMC主文Section2.3与Fig.3，未保存完整PDF。',
        '首版范围':'10篇不同论文各取一个明确组，合计10条记录、40个指标槽位。未自动接入现有检测UI。',
    }
    con.executemany('INSERT INTO documentation VALUES(?,?)',docs.items())
    labels={'intra_hd':'Intra-HD','inter_hd':'Inter-HD','uniformity':'比特均匀性','enib':'ENIB'}
    cols=['r.id AS 记录ID','p.title AS 论文来源','p.doi AS DOI','p.publication_year AS 年份',
          'r.application AS 应用场景','r.puf_type AS PUF类型','r.material AS 材料结构','r.condition AS 测试条件',
          'r.alphabet_size AS 编码状态数','r.bit_length AS 二进制位数','r.symbol_length AS 多元符号数']
    for key,label in labels.items():
        for field,suffix in [('mean_value','平均值'),('data_count','数据量'),('count_unit','数据量单位'),
                             ('standard_deviation','标准差'),('reported_plus_minus','原文正负宽度'),
                             ('min_value','最小值'),('max_value','最大值')]:
            cols.append(f'MAX(CASE WHEN m.name=\'{key}\' THEN m.{field} END) AS "{label}{suffix}"')
    cols.extend(['p.source_url AS 来源链接','r.notes AS 备注'])
    con.execute('CREATE VIEW 文献指标汇总 AS SELECT '+','.join(cols)+' FROM records r JOIN papers p ON p.id=r.paper_id JOIN metrics m ON m.record_id=r.id GROUP BY r.id')
    con.execute('CREATE VIEW 指标证据 AS SELECT p.title AS 论文,m.* FROM metrics m JOIN records r ON r.id=m.record_id JOIN papers p ON p.id=r.paper_id')
    con.commit()
    assert con.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert not con.execute('PRAGMA foreign_key_check').fetchall()
    assert con.execute('SELECT count(*) FROM 文献指标汇总').fetchone()[0]==10
    assert con.execute('SELECT count(*) FROM metrics').fetchone()[0]==40
    assert not con.execute("SELECT id FROM metrics WHERE name!='enib' AND mean_value NOT BETWEEN 0 AND 1").fetchall()
    assert not con.execute('SELECT id FROM metrics WHERE mean_value IS NOT NULL AND evidence_context IS NULL').fetchall()
    con.close()
    os.replace(temporary,DB)
    print(DB)
    with sqlite3.connect(DB) as check:
        for row in check.execute('SELECT r.id,p.doi,group_concat(m.name||\'=\'||coalesce(m.mean_value,\'NULL\')) FROM records r JOIN papers p ON p.id=r.paper_id JOIN metrics m ON m.record_id=r.id GROUP BY r.id'):
            print(row)


if __name__=='__main__':
    build()
