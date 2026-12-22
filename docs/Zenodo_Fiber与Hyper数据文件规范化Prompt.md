# 交接 Prompt：只规范 Zenodo Fiber 与 Hyper 数据文件

请直接在本地完成以下两套数据的规范整理、说明编写与验证，不只给建议。用户希望先把数据文件整理清楚，之后由软件导入时自动生成标签数据库。

## 一、本次范围

源目录：

- `D:\物理\虚拟仪器\光学PUF质量检测\Program\data\zenodo_fiber`
- `D:\物理\虚拟仪器\光学PUF质量检测\Program\data\zenodo_hyper`

分别输出到同级新目录：`zenodo_fiber_standardized` 和 `zenodo_hyper_standardized`。如果输出已存在，检查后使用明确标注版本的新目录，不覆盖或删除已有成果。

只做数据文件规范化、标签说明、机器可读索引和验证：

- 不修改源 ZIP、源清单和原始数值/像素。
- 不改软件代码、算法、启动文件或界面；不建立 labels.db 或其他数据库。
- 不提取指纹、不计算 HD/ENIB/FAR/FRR、不训练模型、不调用 AI API。
- 不为迎合旧导入器而虚构相机、轮次、挑战和物理器件 ID。
- 本次不处理 MIM、FAMOS 或其他数据集。

可以只读参考 `Program\scripts\zenodo_sources.py` 了解当前解析方式，但它是项目实现，不等同于作者的实验事实。优先读压缩包内的作者脚本、说明、文档以及本地原论文；需要外部核实时仅使用原始 Zenodo 记录和原论文。找不到依据就标注未知，不猜测补全，不因此停止其他明确部分的整理。

## 二、两个目录共同采用的交付文件

各输出目录提供：

- `README.md`：中文、人话说明，解释数据是什么、标签是什么、文件怎么读、已知与未知事项。
- `experiment_metadata.json`：来源 DOI、许可、版本、字段定义、实验参数、未知信息；关键解释附来源位置及证据，区分原文事实、文件名解析和本次命名约定。
- `file_mapping.csv`：原 ZIP 文件名、原 ZIP 内路径、规范化相对路径、角色、字节数、SHA-256、图像/矩阵等基本信息。
- 各自的专用标签索引，具体见下文。这些是普通 CSV/JSON 文件，不是数据库。
- `validation_report.json`：源包校验、数量、完整性、输出哈希、未知关系和异常。
- `source_docs/`：原发布清单副本，以及作者附带的脚本/说明/文档原字节副本；保留来源相对路径以防重名。

源 ZIP 保留在原目录，不重复复制整个 ZIP 到输出目录。数据解压后逐文件与 ZIP 成员核对 SHA-256，不能解码后重新保存图像、重新写 MAT、重采样、归一化、平滑、裁剪或更改浮点精度。只读取文件用于检查和提取元数据。

安全解压时检查绝对路径、盘符、`..`、重名和大小写碰撞，所有输出必须位于明确的新目录。`__MACOSX`、`._*`、`.DS_Store` 等系统附属文件不当成实验记录；记录其排除规则及数量，不能把真实实验文件静默丢掉。

路径全部使用相对路径。README、JSON、CSV 的标签含义一致，尽量由同一份映射生成。不要声称整理后的数据已能通过当前的“相机＋轮次”图片导入器；软件适配是后续任务。

## 三、Hyper：分别整理挑战、变换图案和响应

### 1. 当前已核实的文件

源包及发布清单：

- DOI `10.5281/zenodo.8377156`，当前清单许可 CC BY 4.0。
- `Random Probing Challenges.zip`：100 张 BMP，`Rand_1.bmp`～`Rand_100.bmp`。
- `Responses for multi-level HPUF.zip`：10 个 level，每级 100 张 TIF，共 1,000 张。
- `Transforming level_walsh basis.zip`：10 张 BMP，文件名为 `walsh_4x4_3/4/6/7/8/9/10/12/13/16.bmp`。

实际响应编号范围：

- level 1、2、3、5、6、7、10：resp_1～resp_100。
- level 4、8、9：resp_2～resp_101。

这些是当前压缩包中实际观察到的命名。必须再次核对，不能把 resp_101 擅自改成 resp_100，也不能未经证据就执行“编号减一”。

### 2. 建议规范目录

```text
zenodo_hyper_standardized/
├─ README.md
├─ experiment_metadata.json
├─ file_mapping.csv
├─ response_index.csv
├─ pattern_index.csv
├─ validation_report.json
├─ challenges/
│  ├─ PROBE_P001.bmp
│  └─ … PROBE_P100.bmp
├─ transformations/
│  ├─ WALSH_W003.bmp
│  └─ … WALSH_W016.bmp（仅保留实际存在的 10 个编号）
├─ responses/
│  ├─ LEVEL_01/
│  │  ├─ L01_R001.tif
│  │  └─ … L01_R100.tif
│  ├─ LEVEL_04/
│  │  ├─ L04_R002.tif
│  │  └─ … L04_R101.tif
│  └─ … LEVEL_10/
└─ source_docs/
```

R 表示原响应编号，不暗示与 P 探测挑战编号已经可靠对应。W 保留原 Walsh 编号，不按排序擅自重编号成 W001～W010。

### 3. 标签与未知映射

`response_index.csv` 每张响应一行，共 1,000 行，至少包含：

- record_id、level_id、response_number_original、output_relative_path。
- probe_id：只有有可靠依据时填写，否则为空。
- probe_id_candidate、probe_mapping_status、mapping_evidence：如仅按编号推测，将候选与已确认分开。
- transform_pattern_id：只有 level 与 Walsh 图案的对应关系有来源时填写，否则为空，另列候选及其状态。
- physical_device_id、repeat_id：没有来源时为空。level 和响应编号不能用来凑物理器件身份或重复轮次。
- 图像宽高、模式/位深、SHA-256、源 ZIP 与成员路径。

`pattern_index.csv` 登记 100 个 probe 和 10 个 Walsh 图案，保留各自原编号、角色和路径。

同编号是映射线索，不是实验对应关系已经确认的证明，包括编号 1～100 的那七级。现有软件对此采用按编号的操作约定，应在说明中如实标注，不把代码约定升级成作者事实。第 4/8/9 级的编号偏移更须显式保留未知；不得靠图片相似度猜出并当作真值。

README 要解释：挑战图是输入图案，响应图是实际散斑读出，变换图案是另一种输入/配置；三者不能混成同一类“PUF 图片”。10 个 level 表示变换级，不自动等于 10 个独立实物；实际物理器件数量以作者资料为准。不同挑战的响应也不自动是同一挑战的重复测量。每个 level×响应编号一图，不虚构重复采集。

### 4. 验证

核对 100 个 probe、10 个变换图案、1,000 个响应，共 1,110 张图片；逐张可读、原字节一致；每级 100 张，保留实际编号范围。检查每个已填映射所指文件存在、证据充分，未确认项留空并统计，禁止悄悄按偏移配对。

## 四、Fiber：保留原生光谱矩阵，用逐签名索引标注

### 1. 当前已核实的内容

- DOI `10.5281/zenodo.18540135`，清单许可 CC BY 4.0。
- 源 ZIP：`Optobiological PUF dataset.zip`。
- `Used data/Datasets/` 下 11 个 MAT，共可索引 603 条已发布签名，每条 20,000 个数值点。
- `Used data/Raw/` 下排除系统附属文件后有 281 个真实 TXT；另外有作者 MATLAB 脚本和一个真实 `Ref.docx`。请再次盘点，不把 `__MACOSX` 中的资源文件计入。

已观察的矩阵形状和记录数：

| 文件组 | 签名矩阵形状 | 签名数 |
| --- | --- | --- |
| InterPBS | 20000×18 | 18 |
| InterSaliva | 20000×12 | 12 |
| InterTears | 20000×8 | 8 |
| InterUrine | 20000×20 | 20 |
| IntraSalivaIL81、IL82、IL83 | 每个 20×20000×4 | 每个 80 |
| IntraTearsLCN1、Ref、VEGF | 每个 10×20000×6 | 每个 60 |
| IntraUrine | 25×20000×5 | 125 |

重要例外：文件 `SignaturesIntraUrine.mat` 的实际签名变量名是 `SignaturesIntraUrine1`，不能按文件 stem 猜变量名导致丢数据。其他变量与浓度字段也应实查。

### 2. 建议规范目录

```text
zenodo_fiber_standardized/
├─ README.md
├─ experiment_metadata.json
├─ file_mapping.csv
├─ signature_index.csv
├─ raw_index.csv
├─ validation_report.json
├─ signatures_mat/
│  ├─ INTER_PBS.mat
│  ├─ INTER_SALIVA.mat
│  ├─ …（共 11 个原 MAT 的字节一致副本）
│  └─ INTRA_URINE.mat
├─ raw_txt/
│  ├─ RAW_000001.txt
│  └─ … RAW_000281.txt
└─ source_docs/
```

MAT 仅改副本文件名，内部变量名、矩阵形状、轴顺序和数值保持不变。文件名映射写在清单中。RAW 顺序号由原成员路径固定排序生成，是文件记录号，不能解释成器件或采集轮次。

光谱不是照片，不转成 PNG，也不把预览曲线当原始测量。无须把 603 条签名另存成 603 个 CSV/图片；保留 11 个原 MAT，用 `signature_index.csv` 引用每条签名的具体切片即可，避免重复数据和精度损失。

### 3. 逐签名标签与轴定义

`signature_index.csv` 共 603 行，每条签名一行，至少包含：

- 唯一 record_id、MAT 相对路径、原变量名、原矩阵形状。
- author_group：保留作者 Intra/Inter 分组字样。
- medium：PBS、Saliva、Tears、Urine。README 解释其分别为缓冲液、唾液、泪液、尿液的样品介质标签，不是人员身份标签。
- source_variant：如 IL81、IL82、IL83、LCN1、VEGF、Ref，作为作者文件标签保留，物理含义依据来源填写。
- measurement_index、concentration_group_index、signature_column_index 等适用索引；不适用字段留空。
- concentration 原数值和变量名；Tears 的 Concentration_LCN1 与 Concentration_VEGF 分别保存，不折成单一浓度。
- concentration_unit、analyte、physical_device_id 等只在有证据时填写；不能由字段名推断单位或绝对器件身份。
- axis_mapping/切片说明、来源和确认状态。

采用明确的一种索引基准，例如索引清单统一 1-based，并给出 Python 的减一切片例子：

- Inter 矩阵：第 j 列为一条签名，`matrix[:, j-1]`。
- Intra 矩阵：按当前数据形状，第 m 次、g 组为 `matrix[m-1, :, g-1]`。其“测量/浓度”语义还应与浓度变量及作者脚本相互核对。
- 20,000 点是签名数组的采样索引；没有依据时不标为波长 nm、时间 s、dB 或原始光强。保存变量为已发布签名，不宣称一定等同于未经处理的原始光谱。

`raw_index.csv` 每个真实 TXT 一行，记录规范路径、原路径、来源分组、文件名可解析的 measurement/concentration 编号、SHA-256 等；Raw 目录中的 CHF1、CHF2、CHF3、CHF5、CHF234 等仅为原路径线索，必须核对作者脚本/说明后才能升为器件映射。不能按名称或数量强行把某 TXT 与某 MAT 切片绑定。

### 4. 必须讲清楚的实验关系

读取真实 `ScriptLoading.m` 和 `Ref.docx` 内容，查证有依据的介质、浓度、传感器/器件关系与处理流程；仅阅读脚本，不运行来源不明的脚本。

保留作者 Intra/Inter 标签与客观矩阵索引，但不要将“Inter 文件的一列”直接宣布为一个已确认独立器件；同样不要把 IL81/82/83、浓度组或测量行号自动当作物理器件。

同文件同浓度、同文件跨浓度、作者 Inter 组分别是可用于后续分组的标签关系；本次不计算指标、不预先宣称它们必然满足标准 PUF Intra/Inter 实验定义。资料缺失的器件 ID、浓度单位、采样坐标、Raw→MAT 对应关系等，明确列在未知清单。

### 5. 验证

11 个 MAT 的原字节和内部变量/形状不变；索引共 603 条，每条定位到唯一的 20,000 点切片，无重复或遗漏；浓度标签长度与分组轴匹配。281 个真实 Raw TXT 字节一致，脚本/文档和排除的系统文件有记录。

不要把 603 条签名宣称为 603 个独立器件，也不要把 Raw 数量与 MAT 签名数不同视为可以随意补齐的缺失。

## 五、最后交付说明

完成后分别列出两个输出目录、文件数量、标签如何解释、哈希验证结果和未确认关系。说明只规范文件，源 ZIP 未变、软件未变、数据库未生成、指标未计算、API 未调用。

如果发现数量与这里的已观察值不同，报告实际内容和原因，不通过删文件、复制文件或编造标签凑数。执行任务时遇到不明映射可以留空并完成其余部分；不得为了“规范”而改变真实实验关系。
