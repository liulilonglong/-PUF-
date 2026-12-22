"""FAMOS same-camera and cross-camera analysis with identity-disjoint evaluation."""

import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .extract_mim_v1 import plt, write_csv
from .famos_data import ROUNDS, evaluation_partition, matched_images
from .quality_metrics import bit_statistics, distribution, enib, evaluate_scenes, metric_rows


BIT_LENGTH = 256
COEFFICIENTS = sorted(
    ((y, x) for y in range(32) for x in range(32) if x or y),
    key=lambda point: (sum(point), point[0]),
)[:BIT_LENGTH]
COEFFICIENT_Y, COEFFICIENT_X = np.array(COEFFICIENTS).T


def image_fingerprint(raw, *, threshold=0.):
    image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or image.shape != (128, 128) or image.dtype != np.uint16:
        raise ValueError("需要 128×128 的 16 位灰度 PNG")
    gray = image.astype(np.float32)
    gray -= gray.mean()
    coeff = cv2.dct(gray)[COEFFICIENT_Y, COEFFICIENT_X]
    return (coeff >= threshold).astype(np.uint8)


def distances_histogram(reference, probe, *, inter=False):
    """Exact counts, with bounded memory. Inputs use the same device order."""
    count = len(reference)
    histogram = np.zeros(BIT_LENGTH + 1, dtype=np.int64)
    columns = np.arange(count)
    for start in range(0, count, 64):
        block = reference[start:start + 64]
        xor = np.bitwise_xor(block[:, None, :], probe[None, :, :])
        distances = np.bitwise_count(xor).sum(axis=2, dtype=np.int32)
        rows = np.arange(start, start + len(block))[:, None]
        valid = columns > rows if inter else columns != rows
        histogram += np.bincount(distances[valid], minlength=BIT_LENGTH + 1)
    return histogram


def histogram_stats(histogram):
    scores = np.arange(len(histogram)) / BIT_LENGTH
    count = int(histogram.sum())
    mean = float(np.dot(histogram, scores) / count)
    cumulative = histogram.cumsum()

    def quantile(p):
        rank = (count - 1) * p
        low, high = np.searchsorted(cumulative, (int(rank), int(np.ceil(rank))), side="right")
        return float(scores[low] + (rank % 1) * (scores[high] - scores[low]))

    return {"n": count, "mean": mean, "std": float(np.sqrt(np.dot(histogram, (scores - mean) ** 2) / count)),
            "min": quantile(0), "p05": quantile(.05), "p95": quantile(.95), "max": quantile(1)}


def comparison_histograms(bits):
    packed = np.packbits(bits, axis=2)
    genuine = np.count_nonzero(bits[:, :1] != bits[:, 1:], axis=2).ravel()
    impostor = distances_histogram(packed[:, 0], packed[:, 1]) + distances_histogram(packed[:, 0], packed[:, 2])
    return np.bincount(genuine, minlength=BIT_LENGTH + 1), impostor


def empirical_rate(errors, trials):
    return {"errors": int(errors), "trials": int(trials), "rate": float(errors / trials),
            "independent_trials": 0, "independent_errors": 0, "upper_97_5": None}


def render_plot(path, genuine, impostor, threshold, condition="Camera 1"):
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(10, 3.2), constrained_layout=True)
    scores = np.arange(BIT_LENGTH + 1) / BIT_LENGTH
    ax.plot(scores, genuine / genuine.sum(), color="#225dc7", label="同样本")
    ax.plot(scores, impostor / impostor.sum(), color="#dd8435", label="错样本")
    ax.axvline(threshold, color="#607086", linestyle="--", label="开发集确定的阈值")
    ax.set(xlabel="归一化汉明距离", ylabel="组内比例", xlim=(0, 1), title=f"FAMOS {condition} 留出集")
    ax.legend(fontsize=8)
    fig.savefig(path, dpi=160)
    plt.close(fig)


def sample_preview_tiles(root, row):
    for name in ROUNDS:
        with Image.open(root / row[f"path_{name}"]) as image:
            gray = np.asarray(image, dtype=np.float32)
        low, high = np.percentile(gray, (1, 99))
        scaled = np.clip((gray - low) * 255 / max(high - low, 1), 0, 255).astype(np.uint8)
        camera = row.get(f"camera_{name}", "Camera1").replace("Camera", "Camera ")
        yield name, camera, Image.fromarray(scaled)


def sample_preview(root, row):
    canvas = Image.new("RGB", (930, 340), "white")
    draw = ImageDraw.Draw(canvas)
    for i, (name, camera, image) in enumerate(sample_preview_tiles(root, row)):
        panel = image.resize((292, 292), Image.Resampling.NEAREST)
        x = 10 + 310 * i
        draw.text((x, 8), f"{row['device']} / {camera} / {name}", fill="black")
        canvas.paste(panel, (x, 32))
    return canvas


def run(data: Path, output: Path, progress=None, *, camera="Camera1", probe_camera=None):
    probe_camera = probe_camera or camera
    cross_camera = camera != probe_camera
    pairs = matched_images(data, camera)
    probes = matched_images(data, probe_camera) if cross_camera else pairs
    if pairs.keys() != probes.keys():
        raise ValueError("两台相机的样本编号集合不一致，请核对 A/B/C 数据后再进行跨相机评价")
    if len(pairs) < 4:
        raise ValueError("FAMOS 检测需要至少 4 个完整 A/B/C 样本")
    camera_by_round = {"A": camera, "B": probe_camera, "C": probe_camera}
    condition = camera.replace("Camera", "Camera ")
    if cross_camera:
        condition += f" → {probe_camera.replace('Camera', 'Camera ')}"
    development = evaluation_partition(pairs)
    test_mask = np.array([identity not in development for identity in pairs])
    bits = np.empty((len(pairs), len(ROUNDS), BIT_LENGTH), dtype=np.uint8)
    records, comparisons, repeat_rows = [], [], []
    total = len(pairs) + 3
    for i, identity in enumerate(pairs):
        split = "development" if identity in development else "evaluation"
        paths = {"A": pairs[identity]["A"], "B": probes[identity]["B"], "C": probes[identity]["C"]}
        for j, name in enumerate(ROUNDS):
            source = paths[name]
            raw = source.read_bytes()
            try:
                bits[i, j] = image_fingerprint(raw)
            except ValueError as exc:
                raise ValueError(f"{source}：{exc}") from exc
            records.append({"sample_id": identity, "camera": camera_by_round[name], "acquisition": name,
                            "role": "reference" if name == "A" else "probe", "partition": split,
                            "image_path": source.relative_to(data).as_posix(),
                            "image_sha256": hashlib.sha256(raw).hexdigest(),
                            "bitstream": (bits[i, j] + 48).tobytes().decode("ascii")})
        row = {"device": identity, "partition": split}
        row.update({f"path_{name}": paths[name].relative_to(data).as_posix() for name in ROUNDS})
        row.update({f"camera_{name}": camera_by_round[name] for name in ROUNDS})
        for a, b in ((0, 1), (0, 2), (1, 2)):
            hd = float(np.mean(bits[i, a] != bits[i, b]))
            row[f"hd_{ROUNDS[a]}{ROUNDS[b]}"] = hd
            repeat_rows.append({"sample_id": identity, "partition": split, "round_a": ROUNDS[a],
                                "round_b": ROUNDS[b], "camera_a": camera_by_round[ROUNDS[a]],
                                "camera_b": camera_by_round[ROUNDS[b]], "normalized_hd": hd})
        comparisons.append(row)
        if progress and ((i + 1) % 100 == 0 or i + 1 == len(pairs)):
            progress(i + 1, total, f"已提取 {i + 1}/{len(pairs)} 组三轮指纹")

    if progress:
        progress(len(pairs), total, "正在用开发样本确定匹配阈值…")
    dev_genuine, dev_impostor = comparison_histograms(bits[~test_mask])
    dev_false_accept = dev_impostor.cumsum()
    dev_false_reject = dev_genuine.sum() - dev_genuine.cumsum()
    cutoff = int(np.argmin(dev_false_accept * dev_genuine.sum() + dev_false_reject * dev_impostor.sum()))
    threshold = cutoff / BIT_LENGTH
    if progress:
        progress(len(pairs) + 1, total, "正在计算留出样本的组间距离与误判率…")
    test_bits = bits[test_mask]
    references = test_bits[:, 0]
    genuine, impostor = comparison_histograms(test_bits)
    packed = np.packbits(references, axis=1)
    inter = distances_histogram(packed, packed, inter=True)
    disjoint_hd = np.mean(references[:len(references) // 2 * 2:2] != references[1::2], axis=1)
    estimate = enib(disjoint_hd, BIT_LENGTH, independent=True)
    estimate["reason"] += "。配对不共用样本，源样本对目标总体的代表性仍需验证"
    protocol = {
        "condition": condition, "reference_camera": camera, "probe_camera": probe_camera,
        "entity_count": len(references), "entities_with_probes": len(references),
        "intra_hd": distribution([row["normalized_hd"] for row in repeat_rows
                                  if row["partition"] == "evaluation" and row["camera_a"] == row["camera_b"]]),
        "inter_hd": histogram_stats(inter), "bits": bit_statistics(references), "enib": estimate,
        "threshold": threshold, "far": empirical_rate(impostor[:cutoff + 1].sum(), impostor.sum()),
        "frr": empirical_rate(genuine[cutoff + 1:].sum(), genuine.sum()), "scene_targets": {},
    }
    if cross_camera:
        protocol["cross_camera_hd"] = {"genuine": histogram_stats(genuine), "impostor": histogram_stats(impostor)}
    summary = {
        "dataset": f"FAMOS 1 · {condition}", "dataset_kind": "famos", "input_data_path": str(data.resolve()),
        "reference_camera": camera, "probe_camera": probe_camera,
        "algorithm_version": "famos-dct-sign-v1.0", "fingerprint_bits": BIT_LENGTH,
        "image_count": len(records), "sample_count": len(pairs), "development_count": len(development),
        "evaluation_count": len(references), "rounds": list(ROUNDS),
        "threshold_bit_errors": cutoff,
        "quality": {"rules_version": "1.0", "protocol_label": "FAMOS", "protocol": protocol,
                    "robustness": [], "scenes": []},
    }
    quality = summary["quality"]
    quality["scenes"] = evaluate_scenes(summary, protocol, [])
    if progress:
        progress(len(pairs) + 2, total, "正在生成 FAMOS 报告…")
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "fingerprints.csv", records)
    write_csv(output / "condition_comparison.csv", comparisons)
    write_csv(output / "pair_distances.csv", repeat_rows)
    write_csv(output / "distance_histogram.csv", [
        {"different_bits": i, "normalized_hd": i / BIT_LENGTH, "reference_inter": int(inter[i]),
         "genuine": int(genuine[i]), "impostor": int(impostor[i])}
        for i in range(BIT_LENGTH + 1)
    ])
    render_plot(output / "distance_distribution.png", genuine, impostor, threshold, condition)
    make_report(output, summary)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def make_report(output, summary):
    quality = summary["quality"]
    protocol = quality["protocol"]
    threshold = protocol["threshold"]
    cutoff = summary["threshold_bit_errors"]
    cross_camera = "cross_camera_hd" in protocol
    if cross_camera:
        pairing = (f"{summary['reference_camera']} 的 A 轮作为参考，"
                   f"{summary['probe_camera']} 的 B/C 轮作为探测。")
        comparison = ("跨相机同样本和错样本距离分别统计。Intra-HD 单列探测相机的 B–C，"
                      "Inter-HD、比特统计和 ENIB 使用参考相机的 A 轮。")
    else:
        pairing = "同一相机的 A 轮作为参考，B/C 轮作为探测。"
        comparison = "Intra-HD 汇总 A–B、A–C、B–C。Inter-HD 使用各留出样本的 A 轮。"
    report = [
        f"# 光学 PUF 质量检测报告（{summary['dataset']}）", "",
        f"样本 {summary['sample_count']} 个，原始图像 {summary['image_count']} 张。"
        f"开发集 {summary['development_count']} 个样本，留出集 {summary['evaluation_count']} 个样本。"
        f"输入目录 `{summary['input_data_path']}`。", "",
        "## 评价协议", "",
        f"以 K 编号配对。{pairing}按预设的编号散列划分开发集和留出集。"
        "每幅 16 位灰度图去均值后进行 DCT，按频率索引和由低到高选取 256 个非直流系数，以符号编码。"
        "开发集最小化 FAR 与 FRR 之和，同分时取较小阈值。", "",
        f"留出集使用本模式的开发集阈值 {threshold:.6f}（最多 {cutoff} 个不同位）。{comparison}"
        "认证误判率使用 A 对 B/C。错配试验会复用样本，因此误判率是该留出集的经验值。", "",
        "## 质量指标", "", "| 指标 | 结果 | 依据 |", "| --- | --- | --- |",
        *(f"| {name} | {value} | {note} |" for name, value, note in metric_rows(quality)), "",
        "## 场景评析", "", "| 场景 | 结论 | 依据与缺项 |", "| --- | --- | --- |",
        *(f"| {row['scenario']} | {row['status']} | {row['reason']} |" for row in quality["scenes"]), "",
        "![留出集距离分布](distance_distribution.png)", "",
        "逐样本指纹、源图 SHA-256 和开发/留出归属见 `fingerprints.csv`。"
        "认证与组间距离的精确计数见 `distance_histogram.csv`。", "",
        "来源：[日内瓦大学 FAMOS 1](https://www.unige.ch/sip/research/physical-object-security/FAMOS)。",
    ]
    (output / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/famos"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--camera", choices=("Camera1", "Camera2"), default="Camera1")
    parser.add_argument("--probe-camera", choices=("Camera1", "Camera2"))
    args = parser.parse_args()
    print(json.dumps(run(args.data, args.output, camera=args.camera, probe_camera=args.probe_camera),
                     ensure_ascii=False, indent=2))
