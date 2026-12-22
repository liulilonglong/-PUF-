"""Analyse the published Hyper PUF response images and Fiber PUF MAT signatures."""

from io import BytesIO
from itertools import combinations
from pathlib import Path
from zipfile import ZipFile
import hashlib
import json
import re

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .extract_mim_v1 import plt, write_csv
from .quality_metrics import distribution
from .standardized_data import open_archive, read_csv, fiber_index_groups


HYPER_RESPONSES = "Responses for multi-level HPUF.zip"
HYPER_CHALLENGES = "Random Probing Challenges.zip"
HYPER_LEVELS = "Transforming level_walsh basis.zip"
FIBER_ARCHIVE = "Optobiological PUF dataset.zip"
FIBER_EXTRACTION_GROUP = "InterSaliva"
FIBER_EXTRACTION_PREVIEW = "InterSaliva_trace1_extraction.png"
HYPER_DOI = "10.5281/zenodo.8377156"
FIBER_DOI = "10.5281/zenodo.18540135"


def archive_path(data, name):
    if (data / 'experiment_metadata.json').is_file():
        return data / name  # Virtual archive; open_archive resolves members through the index.
    path = data / name
    if not path.is_file():
        raise ValueError(f"数据目录缺少 {name}")
    return path


def bitstream(bits):
    return (bits.astype(np.uint8) + 48).tobytes().decode("ascii")


def metric_row(name, stats, note):
    result = f"{stats['mean']:.4f}（{stats['n']} 对）" if stats["n"] else "暂无法估计"
    return [name, result, note]


def scenes(heading, evidence, missing):
    return [
        {"scenario": heading, "status": "已有实验数据", "reason": evidence},
        {"scenario": "器件身份认证", "status": "证据不足", "reason": missing},
        {"scenario": "硬件密钥派生", "status": "证据不足", "reason": "需独立验证最小熵、纠错、辅助数据泄漏和密钥恢复。"},
    ]


def save_results(output, summary, samples, records, pairs):
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "condition_comparison.csv", samples)
    write_csv(output / "fingerprints.csv", records)
    write_csv(output / "pair_distances.csv", pairs)
    quality = summary["quality"]
    mapping = quality.get("paper_mapping", [])
    mapping_lines = []
    if mapping:
        mapping_lines = [
            "## 与论文三类挑战的对照", "",
            "| 论文分组 | 本数据源对应项 | 状态 | 说明 |", "| --- | --- | --- | --- |",
            *(f"| {row['group']} | {row['local']} | {row['status']} | {row['note']} |" for row in mapping),
            "",
            "> 对照表只说明分组含义。本软件生成 256 位指纹，与论文的码字长度和二值化方式不同，"
            "数值不可横向比较；标为「代理」的分组不代表论文中的物理器件或生物挑战，"
            "不得用于器件身份认证或硬件密钥派生结论。", "",
        ]
    text = [
        f"# {summary['dataset']} 检测报告", "",
        f"输入目录 `{summary['input_data_path']}`。处理 {summary['record_count']} 条响应。"
        f"算法版本 `{summary['algorithm_version']}`。", "",
        summary["method"], "",
        "## 质量指标", "", "| 指标 | 结果 | 依据 |", "| --- | --- | --- |",
        *(f"| {name} | {value} | {note} |" for name, value, note in quality["source_metrics"]), "",
        *mapping_lines,
        "## 场景评析", "", "| 场景 | 结论 | 依据与缺项 |", "| --- | --- | --- |",
        *(f"| {row['scenario']} | {row['status']} | {row['reason']} |" for row in quality["scenes"]), "",
        "![距离分布](distance_distribution.png)", "",
        "`fingerprints.csv` 保存指纹及原始文件标识，`pair_distances.csv` 保存逐对距离。"
        "`condition_comparison.csv` 保存界面核查使用的样本或分组索引。", "",
        f"来源：[Zenodo 数据集](https://doi.org/{summary['doi']})。许可 CC BY 4.0。",
    ]
    (output / "report.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def plot_groups(path, groups, xlabel, title, domain):
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(10, 3.2), constrained_layout=True)
    bins = np.linspace(*domain, 51)
    for label, values in groups.items():
        if len(values):
            ax.hist(values, bins=bins, weights=np.full(len(values), 1 / len(values)),
                    histtype="step", linewidth=1.5, label=label)
    ax.set(xlabel=xlabel, ylabel="组内比例", xlim=domain, title=title)
    ax.legend(fontsize=8)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def run_hyper(data, output, progress=None):
    response_path = archive_path(data, HYPER_RESPONSES)
    challenge_path = archive_path(data, HYPER_CHALLENGES)
    with open_archive(data, HYPER_LEVELS) as levels:
        if len({n for n in levels.namelist() if n.lower().endswith(".bmp")}) != 10:
            raise ValueError("Hyper 变换图案压缩包应有 10 张 BMP")
    with open_archive(data, HYPER_CHALLENGES) as archive:
        challenges = {}
        for name in archive.namelist():
            match = re.fullmatch(r"Random Probing Challenges/Rand_(\d+)\.bmp", name)
            if match:
                challenge = int(match[1])
                if challenge in challenges:
                    raise ValueError(f"重复的 Hyper 挑战：{challenge}")
                challenges[challenge] = name
    if set(challenges) != set(range(1, 101)):
        raise ValueError("Hyper 挑战图应覆盖 1–100")

    vectors, signatures, samples, records = {}, {}, [], []
    shape = None
    standardized = (data / 'experiment_metadata.json').is_file()
    index = {(int(r['level_id']), int(r['response_number_original'])): r
             for r in read_csv(data, 'response_index.csv')} if standardized else {}
    with open_archive(data, HYPER_RESPONSES) as archive:
        files = {}
        for name in archive.namelist():
            match = re.fullmatch(r"Responses for multi-level HPUF/level(\d+)/resp_(\d+)\.tif", name)
            if match:
                key = (int(match[1]), int(match[2]))
                if key in files:
                    raise ValueError(f"重复的 Hyper 响应：{key}")
                files[key] = name
        level_numbers = {level: sorted(c for l, c in files if l == level) for level in range(1, 11)}
        if len(files) != 1000 or any(numbers not in (list(range(1, 101)), list(range(2, 102)))
                                     for numbers in level_numbers.values()):
            raise ValueError("Hyper 应包含 10 个级别，每级 100 个响应编号")
        matched_levels = [level for level, numbers in level_numbers.items() if numbers == list(range(1, 101))]
        shifted_levels = [level for level in level_numbers if level not in matched_levels]
        for i, ((level, challenge), name) in enumerate(sorted(files.items()), 1):
            raw = archive.read(name)
            image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if image is None or image.ndim != 2:
                raise ValueError(f"无法读取灰度散斑图：{name}")
            if shape is None:
                shape = image.shape
                rng = np.random.default_rng(8377156)
                positions = np.sort(rng.choice(image.size, min(16384, image.size), replace=False))
                bit_positions = np.sort(rng.choice(len(positions), 256, replace=False))
            if image.shape != shape:
                raise ValueError(f"散斑图尺寸不一致：{name}")
            pixels = image.ravel()[positions].astype(np.float32)
            centered = pixels - pixels.mean()
            norm = np.linalg.norm(centered)
            if norm == 0:
                raise ValueError(f"散斑图抽样区域无变化：{name}")
            key = level, challenge
            vectors[key] = centered / norm
            signatures[key] = pixels[bit_positions] >= np.median(pixels)
            paired = level in matched_levels and not standardized
            probe_number = challenge if paired else None
            if standardized:
                probe = index[level, challenge].get('probe_id', '')
                if probe:
                    probe_number = int(probe.removeprefix('P'))
                    paired = True
            device = f"L{level:02d}-{'C' if paired else 'R'}{challenge:03d}"
            samples.append({"device": device, "level": level, "response_number": challenge,
                            "challenge": probe_number,
                            "response": name, "challenge_image": challenges.get(probe_number) if paired else None})
            records.append({"response_id": device, "level": level, "response_number": challenge,
                            "challenge": probe_number, "member": name,
                            "sha256": hashlib.sha256(raw).hexdigest(), "bitstream": bitstream(signatures[key])})
            if progress and i % 50 == 0:
                progress(i, 1001, f"已读取 {i}/1000 张 Hyper 散斑响应")

    axes = {
        "同级别跨响应": [[(level, number) for number in numbers] for level, numbers in level_numbers.items()],
        "同编号跨级别": [[(level, challenge) for level in matched_levels] for challenge in range(1, 101)],
    }
    pairs, pcc_groups, hd_groups = [], {}, {}
    for category, groups in axes.items():
        pcc_groups[category], hd_groups[category] = [], []
        for keys in groups:
            block = np.stack([vectors[key] for key in keys])
            pcc = np.clip(block @ block.T, -1, 1)
            bits = np.stack([signatures[key] for key in keys])
            for a, b in combinations(range(len(keys)), 2):
                l1, c1 = keys[a]
                l2, c2 = keys[b]
                correlation, distance = float(pcc[a, b]), float(np.mean(bits[a] != bits[b]))
                pcc_groups[category].append(correlation)
                hd_groups[category].append(distance)
                pairs.append({"comparison": category, "level_a": l1, "response_number_a": c1, "level_b": l2,
                              "response_number_b": c2, "pearson_r": correlation, "normalized_hd": distance})
    if progress:
        progress(1000, 1001, "正在生成 Hyper 报告…")
    output.mkdir(parents=True, exist_ok=True)
    plot_groups(output / "distance_distribution.png", pcc_groups, "Pearson r", "Hyper PUF 散斑相关性", (-1, 1))
    pcc_stats = {category: distribution(values) for category, values in pcc_groups.items()}
    hd_stats = {category: distribution(values) for category, values in hd_groups.items()}
    source_metrics = [
        metric_row(f"{category} · Pearson r", pcc_stats[category], "在固定像素位置比较两幅散斑图。")
        for category in axes
    ] + [
        metric_row(f"{category} · HD", hd_stats[category], "256 位中位数阈值指纹。")
        for category in axes
    ]
    if shifted_levels:
        source_metrics.append(["挑战编号覆盖", f"{len(matched_levels)}/10 级可按编号配对",
                               f"级别 {', '.join(map(str, shifted_levels))} 的编号为 2–101。保留级内比较，跨级只用 1–100 编号范围一致的级别。"])
    source_metrics.extend([
        ["Intra-HD（论文 intra：同器件 + 同样本）", "不可估计",
         "每个级别与响应编号只有一幅散斑图，缺少同一组合的重复读出。"],
        ["论文 bio-challenge（同器件 + 不同样本/浓度）", "仅可代理",
         "数据没有生物样本或浓度维度；「同编号跨级别」只是同一挑战下的变换级变化，物理含义不同，不可当作 bio-challenge。"],
        ["Inter-HD（论文 inter：不同器件）", "不可估计",
         "压缩包只含单个 HPUF 器件的 10 个变换级，没有第二个独立物理器件。"],
        ["认证 FAR / FRR / ENIB", "证据不足",
         "缺少独立物理器件身份、重复采集与预先确定的认证阈值。"],
    ])
    paper_mapping = [
        {"group": "intra（同器件 + 同样本）", "local": "无对应分组", "status": "不可估计",
         "note": "每个「级别 × 响应编号」只有一幅图，没有重复读出；「同级别跨响应」是不同挑战，不能代替重复读出。"},
        {"group": "bio-challenge（同器件 + 不同样本/浓度）", "local": "同编号跨级别（仅代理）", "status": "仅可代理",
         "note": "10 个 Walsh 变换级是同一片薄膜的物理配置变化，不是生物样本或浓度；只能作条件变化的代理量，必须改名。"},
        {"group": "inter（不同器件）", "local": "无对应分组", "status": "不可估计",
         "note": "压缩包只有 level1–level10 共 1000 张散斑，来自单个物理 HPUF 器件。"},
    ]
    cross = pcc_stats["同编号跨级别"]
    summary = {
        "dataset": "Zenodo Hyper PUF", "dataset_kind": "zenodo_hyper", "doi": HYPER_DOI,
        "input_data_path": str(data.resolve()), "record_count": len(records), "algorithm_version": "hyper-pixel-v1.0",
        "method": f"读取 10 个变换级别的 {len(records)} 张散斑图与 100 个探测挑战的索引。"
                  f"用固定随机种子在 {shape[1]}×{shape[0]} 图像上选择 {len(positions)} 个共同像素位置计算 Pearson r。"
                  "在其中固定选取 256 个位置，以各图抽样中位数编码并比较 HD。级内分析使用全部响应。"
                  f"跨级配对使用编号范围与挑战图一致的 {len(matched_levels)} 个级别。",
        "overview_metrics": [["散斑响应", str(len(records))], ["同级别跨响应 · 平均 r", f"{pcc_stats['同级别跨响应']['mean']:.4f}"],
                             ["同编号跨级别 · 平均 r", f"{cross['mean']:.4f}" if cross["n"] else "暂无法估计"]],
        "comparison_stats": {"pearson_r": pcc_stats, "normalized_hd": hd_stats},
        "challenge_mapping": {"paired_by_number_levels": matched_levels, "unverified_levels": shifted_levels},
        "quality": {"source_metrics": source_metrics, "robustness": [],
                    "paper_mapping": paper_mapping,
                    "scenes": scenes("多级挑战响应", "可复核变换级别与探测挑战变化时的散斑差异。",
                                     "需要同一组合重复采集、独立器件以及预先确定的认证阈值。")},
    }
    return save_results(output, summary, samples, records, pairs)


def hyper_preview(data, row):
    canvas = Image.new("RGB", (820, 350), "white")
    draw = ImageDraw.Draw(canvas)
    for i, (archive_name, field, label) in enumerate((
        (HYPER_CHALLENGES, "challenge_image", "Probe challenge"),
        (HYPER_RESPONSES, "response", "Measured speckle response"),
    )):
        if not row[field]:
            draw.text((10, 28), "Probe mapping unverified for this level", fill="black")
            continue
        with open_archive(data, archive_name) as archive, Image.open(BytesIO(archive.read(row[field]))) as image:
            pixels = np.asarray(image.convert("L") if image.mode in ("RGB", "RGBA", "P") else image, dtype=np.float32)
        low, high = np.percentile(pixels, (1, 99))
        panel = Image.fromarray(np.clip((pixels - low) * 255 / max(high - low, 1), 0, 255).astype(np.uint8))
        panel.thumbnail((390, 315))
        if panel.width < 275:
            panel = panel.resize((panel.width * 2, panel.height * 2), Image.Resampling.NEAREST)
            panel.thumbnail((390, 315))
        x = 10 + i * 405
        draw.text((x, 8), label, fill="black")
        canvas.paste(panel, (x, 28))
    return canvas


def spectral_blocks(traces):
    edges = np.linspace(0, traces.shape[1], 513, dtype=int)
    cumulative = np.column_stack((np.zeros(len(traces)), np.cumsum(traces, axis=1, dtype=np.float64)))
    block_means = np.diff(cumulative[:, edges], axis=1) / np.diff(edges)
    return edges, block_means


def spectral_bits(traces, *, threshold=0.):
    _, block_means = spectral_blocks(traces)
    if threshold==0:return block_means[:, 1::2] > block_means[:, ::2]
    return block_means[:, 1::2]-block_means[:, ::2]>threshold


def fiber_groups(name, mat):
    variable = "SignaturesIntraUrine1" if name == "SignaturesIntraUrine" else name
    traces = mat.get(variable)
    if traces is None or traces.dtype.kind not in "uif" or not np.all(np.isfinite(traces)):
        raise ValueError(f"{name} 缺少有效实数光谱签名")
    if name.startswith("SignaturesInter") and traces.ndim == 2 and traces.shape[0] == 20000:
        if traces.shape[1] < 2:
            raise ValueError(f"{name} 需要至少两列签名")
        return [("作者 Inter", traces.T)]
    if name.startswith("SignaturesIntra") and traces.ndim == 3 and traces.shape[1] == 20000:
        axes = ("Concentration_LCN1", "Concentration_VEGF") if name.startswith("SignaturesIntraTears") else ("Concentration",)
        concentrations = [np.asarray(mat.get(axis, [])).ravel() for axis in axes]
        if (any(len(axis) != traces.shape[2] or not np.all(np.isfinite(axis)) or np.any(axis < 0)
                for axis in concentrations)
                or traces.shape[0] < 2):
            raise ValueError(f"{name} 的浓度或测量轴不匹配")
        labels = ["/".join(f"{value:.6g}" for value in values) for values in zip(*concentrations)]
        if len(set(labels)) != len(labels):
            raise ValueError(f"{name} 的浓度分组有重复")
        if len(axes) == 2:
            labels = [f"LCN1/VEGF {label}" for label in labels]
        return [(label, traces[:, :, index]) for index, label in enumerate(labels)]
    raise ValueError(f"{name} 的矩阵结构不符合已支持格式：{traces.shape}")


def plot_spectra(path, name, groups):
    fig, ax = plt.subplots(figsize=(10, 3.2), constrained_layout=True)
    indices = np.arange(0, groups[0][1].shape[1], 8)
    for label, traces in groups:
        if label == "作者 Inter":
            for index, trace in enumerate(traces[:4], 1):
                ax.plot(indices, trace[indices], linewidth=.65, label=f"Trace {index}")
        else:
            ax.plot(indices, traces[:, indices].mean(axis=0), linewidth=.75, label=f"Concentration {label}")
    ax.set(xlabel="Spectral sample index", ylabel="Published signature value", title=name)
    ax.legend(fontsize=7)
    fig.savefig(path, dpi=135)
    plt.close(fig)


def plot_fiber_extraction(path, trace, bits):
    edges, means = spectral_blocks(trace[None, :])
    edges = edges[:9]
    fig, ax = plt.subplots(figsize=(6.2, 2.4), constrained_layout=True)
    for pair in range(4):
        start, end = edges[2 * pair], edges[2 * pair + 2]
        ax.axvspan(start, end, color="#f1f5fb" if pair % 2 == 0 else "#ffffff", zorder=0)
        ax.text((start + end) / 2, 1.035, f"Bit {pair + 1} = {int(bits[pair])}",
                transform=ax.get_xaxis_transform(), ha="center", va="bottom", fontsize=10)
    for index, edge in enumerate(edges[1:-1], 1):
        ax.axvline(edge, color="#a8b5c7", linewidth=.8, linestyle="--" if index % 2 else "-")
    ax.plot(np.arange(edges[-1]), trace[:edges[-1]], color="#225dc7", linewidth=1)
    ax.hlines(means[0, :8], edges[:-1] + 1, edges[1:] - 1, color="#c06316", linewidth=2.4)
    ax.set(xlim=(0, edges[-1]), xticks=edges, xlabel="Spectral sample index", ylabel="Signature value")
    fig.savefig(path, dpi=135)
    plt.close(fig)


def run_fiber(data, output, progress=None):
    try:
        from scipy.io import loadmat
    except ImportError as exc:
        raise ValueError("Fiber 模式需要 SciPy，请安装 requirements-mim-v1.txt 中的依赖。") from exc
    archive_path_ = archive_path(data, FIBER_ARCHIVE)
    previews = output / "previews"
    previews.mkdir(parents=True, exist_ok=True)
    pairs, samples, records = [], [], []
    categories = {"同文件同浓度": [], "同文件跨浓度": [], "作者 Inter 组内": []}
    with open_archive(data, FIBER_ARCHIVE) as archive:
        members = sorted(n for n in archive.namelist() if re.fullmatch(
            r"Used data/Datasets/Signatures(?:Intra|Inter)[A-Za-z0-9]+\.mat", n))
        if not members or len(set(members)) != len(members):
            raise ValueError("Fiber 压缩包缺少签名矩阵或包含重名矩阵")
        raw_count = sum(n.startswith("Used data/Raw/") and n.endswith(".txt") for n in archive.namelist())
        for index, member in enumerate(members, 1):
            stem = Path(member).stem
            name = stem.removeprefix("Signatures")
            raw = archive.read(member)
            group_reader = (lambda stem, mat: fiber_index_groups(data, stem, mat)) if (data / 'experiment_metadata.json').is_file() else fiber_groups
            groups = group_reader(stem, loadmat(BytesIO(raw), variable_names=[
                stem, "SignaturesIntraUrine1", "Concentration", "Concentration_LCN1", "Concentration_VEGF",
            ]))
            digest = hashlib.sha256(raw).hexdigest()
            bits, group_ids, measurement_ids = [], [], []
            for group, traces in groups:
                group_bits = spectral_bits(traces)
                if name == FIBER_EXTRACTION_GROUP:
                    plot_fiber_extraction(previews / FIBER_EXTRACTION_PREVIEW, traces[0], group_bits[0])
                for j, vector in enumerate(group_bits, 1):
                    bits.append(vector)
                    group_ids.append(group)
                    measurement_ids.append(j)
                    records.append({"source": name, "group": group, "measurement": j, "member": member,
                                    "member_sha256": digest, "bitstream": bitstream(vector)})
            local = {}
            for a, b in combinations(range(len(bits)), 2):
                category = ("作者 Inter 组内" if name.startswith("Inter") else
                            "同文件同浓度" if group_ids[a] == group_ids[b] else "同文件跨浓度")
                value = float(np.mean(bits[a] != bits[b]))
                categories[category].append(value)
                local.setdefault(category, []).append(value)
                pairs.append({"source": name, "comparison": category, "group_a": group_ids[a],
                              "measurement_a": measurement_ids[a], "group_b": group_ids[b],
                              "measurement_b": measurement_ids[b], "normalized_hd": value})
            notes = " · ".join(f"{key} HD {np.mean(values):.4f}" for key, values in local.items())
            samples.append({"device": name, "measurements": len(bits), "group_count": len(groups),
                            "preview": f"{name}.png", "description": notes})
            plot_spectra(previews / f"{name}.png", name, groups)
            if progress:
                progress(index, len(members) + 1, f"已处理 Fiber 矩阵 {index}/{len(members)}")

    plot_groups(output / "distance_distribution.png", categories, "归一化汉明距离", "Fiber 签名比较", (0, 1))
    descriptions = {
        "同文件同浓度": "仅在同一 MAT 文件的同一浓度内比较重复测量。",
        "同文件跨浓度": "仅在同一 MAT 文件内比较不同浓度的测量，反映生物挑战变化。",
        "作者 Inter 组内": "仅在作者标记为 Inter 的同一矩阵内比较各列。列的物理器件身份未作独立核实。",
    }
    paper_terms = {
        "同文件同浓度": "intra（同器件 + 同样本）",
        "同文件跨浓度": "bio-challenge（同器件 + 不同生物样本/浓度）",
        "作者 Inter 组内": "inter（不同器件），仅为作者标记分组",
    }
    hd_stats = {category: distribution(values) for category, values in categories.items()}
    source_metrics = [metric_row(f"{category} · HD", stats,
                                 f"对应论文分组：{paper_terms[category]}。{descriptions[category]}")
                      for category, stats in hd_stats.items()]
    source_metrics.append(["认证 FAR / FRR / ENIB", "证据不足", "需要可追溯的物理器件 ID、认证分组、阈值和独立验证。"])
    paper_mapping = [
        {"group": "intra（同器件 + 同样本）", "local": "同文件同浓度", "status": "已有",
         "note": "同一 MAT 文件、同一浓度组内的重复测量；本软件按 256 位编码计算 HD。"},
        {"group": "bio-challenge（同器件 + 不同生物样本/浓度）", "local": "同文件跨浓度", "status": "已有",
         "note": "Intra 文件含多组浓度（如 Tears 的 6 组 LCN1/VEGF）；只在同一文件内配对。"},
        {"group": "inter（不同器件）", "local": "作者 Inter 组内", "status": "部分对应",
         "note": "作者标记为 Inter 的矩阵内各列两两比较；MAT 无 Device_ID，列与物理器件的映射未核实，Raw 目录含 CHF 器件线索。"},
    ]
    summary = {
        "dataset": "Zenodo Fiber PUF", "dataset_kind": "zenodo_fiber", "doi": FIBER_DOI,
        "input_data_path": str(data.resolve()), "record_count": len(records), "algorithm_version": "fiber-block-diff-v1.0",
        "method": f"读取 {len(samples)} 个作者发布的 MAT 签名矩阵。每条签名含 20,000 个采样点。"
                  "顺序划分为 512 个区块，用相邻两个区块的均值大小生成一位，共 256 位。"
                  f"压缩包内另有 {raw_count} 个原始 TXT，作为来源数据保留。本次指标使用 MAT 签名。"
                  "各文件只做文件内配对，汇总均值按配对计。",
        "overview_metrics": [["光谱签名", str(len(records))],
                             ["同浓度 · 平均 HD", f"{hd_stats['同文件同浓度']['mean']:.4f}" if hd_stats["同文件同浓度"]["n"] else "暂无法估计"],
                             ["作者 Inter 组 · 平均 HD", f"{hd_stats['作者 Inter 组内']['mean']:.4f}" if hd_stats["作者 Inter 组内"]["n"] else "暂无法估计"]],
        "comparison_stats": {"normalized_hd": hd_stats},
        "quality": {"source_metrics": source_metrics, "robustness": [],
                    "paper_mapping": paper_mapping,
                    "scenes": scenes("光谱及生物挑战差异", "同一作者分组内可比较重复读出、浓度变化及 Inter 组的指纹距离。",
                                     "需核实物理器件 ID 和采集关系，并在目标读出条件下独立验证误判率。")},
    }
    return save_results(output, summary, samples, records, pairs)
