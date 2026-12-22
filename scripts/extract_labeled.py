"""Identity-disjoint evaluation of one camera in an imported, labelled image set."""

from __future__ import annotations

import hashlib
import json
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .extract_famos import (BIT_LENGTH, COEFFICIENT_X, COEFFICIENT_Y, distances_histogram,
                            empirical_rate, histogram_stats)
from .extract_mim_v1 import plt, write_csv
from .famos_data import evaluation_partition
from .labeled_dataset import image_metadata, load_dataset, round_sort_key
from .quality_metrics import SCENES, bit_statistics, distribution, enib, metric_rows


ALGORITHM = "labeled-gray128-dct-sign-v1.0"
ALGORITHM_TEXT = (
    "全图转灰度（RGB 按 0.299R+0.587G+0.114B），缩放为 128×128，去均值后做 DCT，"
    "按频率索引和升序选 256 个非直流系数，大于等于 0 记 1，否则记 0。"
    "不自动定位 ROI、不做配准；重复拍摄应覆盖同一位置，方向和视野保持一致。"
)


def gray_image(path):
    image_metadata(path)
    with Image.open(path) as image:
        array = np.asarray(image, dtype=np.float32)
    if array.ndim == 3:
        array = array[:, :, :3] @ np.array([.299, .587, .114], dtype=np.float32)
    if array.shape != (128, 128):
        array = cv2.resize(array, (128, 128), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(array, dtype=np.float32)


def fingerprint(path, *, threshold=0.):
    gray = gray_image(path)
    gray -= gray.mean()
    coefficients = cv2.dct(gray)[COEFFICIENT_Y, COEFFICIENT_X]
    return (coefficients >= threshold).astype(np.uint8)


def preview_image(path):
    gray = gray_image(path)
    low, high = np.percentile(gray, (1, 99))
    values = np.clip((gray - low) * 255 / max(high - low, 1), 0, 255).astype(np.uint8)
    return Image.fromarray(values).resize((300, 300), Image.Resampling.NEAREST)


def histograms(bits):
    packed = np.packbits(bits, axis=2)
    genuine = np.bincount(np.count_nonzero(bits[:, :1] != bits[:, 1:], axis=2).ravel(), minlength=BIT_LENGTH + 1)
    impostor = np.zeros(BIT_LENGTH + 1, dtype=np.int64)
    for index in range(1, bits.shape[1]):
        impostor += distances_histogram(packed[:, 0], packed[:, index])
    return genuine, impostor


def _plot(path, genuine, impostor, threshold, camera):
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(10, 3.2), constrained_layout=True)
    scores = np.arange(BIT_LENGTH + 1) / BIT_LENGTH
    ax.plot(scores, genuine / genuine.sum(), color="#225dc7", label="同实物参考/重复拍摄")
    ax.plot(scores, impostor / impostor.sum(), color="#dd8435", label="不同实物参考/探测")
    ax.axvline(threshold, color="#607086", linestyle="--", label="开发集阈值")
    ax.set(xlabel="归一化汉明距离", ylabel="组内比例", xlim=(0, 1), title=f"自定义图片集 · {camera} · 留出集")
    ax.legend(fontsize=8)
    fig.savefig(path, dpi=160)
    plt.close(fig)


def run(data, output, progress=None, *, camera="Camera1"):
    data, output = Path(data).resolve(), Path(output)
    all_rows = load_dataset(data, verify=True, progress=progress)
    rows = [row for row in all_rows if row["camera"] == camera]
    if not rows:
        raise ValueError(f"此数据集没有 {camera}，请在主界面选择数据集中已有的相机")
    groups = {}
    for row in rows:
        groups.setdefault(row["material_id"], {})[row["round"]] = row
    identities = sorted(groups)
    if len(identities) < 4:
        raise ValueError(f"数据已入库，但 {camera} 只有 {len(identities)} 个实物；检测至少需要 4 个，用于分开开发集和留出集")
    rounds = sorted({row["round"] for row in rows}, key=round_sort_key)
    if len(rounds) < 2:
        raise ValueError("数据已入库，但检测至少需要 2 轮拍摄，例如每个实物都有 A、B 两轮")
    missing = [f"{identity} 缺 {', '.join(name for name in rounds if name not in groups[identity])}"
               for identity in identities if set(groups[identity]) != set(rounds)]
    if missing:
        raise ValueError("本次相机的数据不完整，未跳过缺图实物。请补齐各实物相同的拍摄轮次后重新导入：\n"
                         + "\n".join(missing[:20]))
    development = evaluation_partition(identities)
    test_mask = np.array([identity not in development for identity in identities])
    bits = np.empty((len(identities), len(rounds), BIT_LENGTH), dtype=np.uint8)
    records, comparisons, repeat_rows = [], [], []
    for index, identity in enumerate(identities):
        split = "development" if identity in development else "evaluation"
        captures = []
        for j, name in enumerate(rounds):
            row = groups[identity][name]
            path = data / row["image_path"]
            # Verify again alongside extraction so fingerprints are traceable to this snapshot.
            if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError(f"提取前图片发生变化：{row['image_path']}")
            bits[index, j] = fingerprint(path)
            stream = (bits[index, j] + 48).tobytes().decode("ascii")
            records.append({"sample_id": identity, "camera": camera, "acquisition": name,
                            "role": "reference" if j == 0 else "probe", "partition": split,
                            "image_path": row["image_path"], "image_sha256": row["sha256"], "bitstream": stream})
            captures.append({"round": name, "camera": camera, "path": row["image_path"]})
        comparisons.append({"device": identity, "partition": split, "captures_json": json.dumps(captures, ensure_ascii=False)})
        for a, b in combinations(range(len(rounds)), 2):
            repeat_rows.append({"sample_id": identity, "partition": split, "round_a": rounds[a], "round_b": rounds[b],
                                "normalized_hd": float(np.mean(bits[index, a] != bits[index, b]))})
        if progress:
            progress(index + 1, len(identities) + 3, f"已提取 {index + 1}/{len(identities)} 个实物的指纹")
    if progress:
        progress(len(identities), len(identities) + 3, "正在分别计算开发集与留出集距离…")
    dev_genuine, dev_impostor = histograms(bits[~test_mask])
    # Exact integer objective, preserving the existing threshold tie-break rule.
    objective = dev_impostor.cumsum() * dev_genuine.sum() + (dev_genuine.sum() - dev_genuine.cumsum()) * dev_impostor.sum()
    cutoff = int(np.argmin(objective))
    threshold = cutoff / BIT_LENGTH
    test_bits = bits[test_mask]
    genuine, impostor = histograms(test_bits)
    references = test_bits[:, 0]
    packed = np.packbits(references, axis=1)
    inter = distances_histogram(packed, packed, inter=True)
    disjoint = np.mean(references[:len(references) // 2 * 2:2] != references[1::2], axis=1)
    estimate = enib(disjoint, BIT_LENGTH, independent=False)
    estimate["reason"] = "自动标注不能证明实物间统计独立性；尚未声明独立性，且项目要求至少 30 个不共用实物的配对"
    protocol = {
        "condition": f"{camera} 同相机重复拍摄（用户标签）", "entity_count": len(references),
        "entities_with_probes": len(references), "bit_length": BIT_LENGTH,
        "intra_hd": distribution([row["normalized_hd"] for row in repeat_rows if row["partition"] == "evaluation"]),
        "inter_hd": histogram_stats(inter), "bits": bit_statistics(references), "enib": estimate,
        "threshold": threshold, "far": empirical_rate(impostor[:cutoff + 1].sum(), impostor.sum()),
        "frr": empirical_rate(genuine[cutoff + 1:].sum(), genuine.sum()), "scene_targets": {},
    }
    summary = {
        "dataset": f"自定义图片集 · {camera}", "dataset_kind": "labeled_images", "input_data_path": str(data),
        "algorithm_version": ALGORITHM, "algorithm": ALGORITHM_TEXT, "fingerprint_bits": BIT_LENGTH,
        "image_count": len(records), "dataset_image_count": len(all_rows), "sample_count": len(identities),
        "development_count": len(development), "evaluation_count": len(references), "rounds": rounds, "camera": camera,
        "threshold_bit_errors": cutoff,
        "overview_metrics": [("留出集 Intra-HD", f"{protocol['intra_hd']['mean']:.4f}"),
                             ("留出集 Inter-HD", f"{protocol['inter_hd']['mean']:.4f}"), ("匹配阈值", f"{threshold:.4f}")],
        "interpretation_limits": ["身份、相机和轮次来自用户命名，不代表软件已验证其真实性。",
                                  "只比较本次选中的相机；轮次应为同一挑战的重复读出。",
                                  "全图统一缩放，没有自动 ROI 定位或图像配准。",
                                  "阈值在开发身份上确定，在不重叠的留出身份上测试。错配对复用实物，误判率为经验值。",
                                  "不自动声明独立实物，不将图像数等同于独立样本数，不直接判定场景合格。"],
        "quality": {"rules_version": "1.0", "protocol_label": "自定义图片留出集", "protocol": protocol,
                    "robustness": [], "scenes": []},
    }
    quality = summary["quality"]
    quality["scenes"] = [{"scenario": name, "status": "证据不足",
                          "reason": "当前仅为按用户标签进行的同相机留出集测试。"
                          + ("需验证最小熵、纠错恢复和辅助数据泄漏。" if key == "key_derivation" else
                             "需核实实物身份、挑战和拍摄条件，并补充目标场景的扰动、独立验证及 FAR/FRR 目标。")}
                         for key, name in SCENES.items()]
    quality["source_metrics"] = metric_rows(quality)
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "fingerprints.csv", records)
    write_csv(output / "condition_comparison.csv", comparisons)
    write_csv(output / "pair_distances.csv", repeat_rows)
    write_csv(output / "distance_histogram.csv", [
        {"different_bits": i, "normalized_hd": i / BIT_LENGTH, "reference_inter": int(inter[i]),
         "genuine": int(genuine[i]), "impostor": int(impostor[i])} for i in range(BIT_LENGTH + 1)])
    _plot(output / "distance_distribution.png", genuine, impostor, threshold, camera)
    report = [f"# 光学 PUF 质量检测报告（{summary['dataset']}）", "",
              f"本数据集共有 {len(all_rows)} 张图片；本次使用 {camera} 的 {len(records)} 张、{len(identities)} 个实物。",
              f"开发集 {len(development)} 个实物，留出集 {len(references)} 个实物；身份不重叠。", "",
              "## 怎么提取和比较", "", ALGORITHM_TEXT, "",
              f"轮次顺序：{', '.join(rounds)}。第一轮 {rounds[0]} 为参考，其余轮为探测。"
              "Intra-HD 使用留出集中每个实物全部轮次的两两配对；Inter-HD 使用不同实物的参考指纹。",
              f"开发集最小化 FAR+FRR，同分取较小阈值。本次阈值 {threshold:.6f}，最多允许 {cutoff} 位不同。"
              "留出集 FAR 比较参考和其他实物的探测，FRR 比较参考和本实物的探测。", "",
              "## 指标", "", "| 指标 | 结果 | 说明 |", "| --- | --- | --- |",
              *(f"| {name} | {value} | {note} |" for name, value, note in quality["source_metrics"]), "",
              "![距离分布](distance_distribution.png)", "", "## 适用范围", "",
              *(f"- {line}" for line in summary["interpretation_limits"]), "",
              "逐图指纹与 SHA-256 见 fingerprints.csv；逐对重复距离见 pair_distances.csv；精确计数见 distance_histogram.csv。"]
    (output / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary
