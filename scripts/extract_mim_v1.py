"""MIM 条件 1/3 的可复现数字指纹基线。仅用于方法验证。"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from itertools import combinations
from pathlib import Path

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageDraw

if __package__:
    from .mim_robustness import BRIGHT, evaluate_robustness
    from .quality_metrics import bit_statistics, distribution, evaluate_protocol, evaluate_scenes, metric_rows
else:
    from mim_robustness import BRIGHT, evaluate_robustness
    from quality_metrics import bit_statistics, distribution, evaluate_protocol, evaluate_scenes, metric_rows


CONDITIONS = (1, 3)
DEVICES = tuple(f"C{i}" for i in range(1, 10))
DOWNSAMPLED_SIZE = (648, 486)
ROI_INSET = 30  # 缩小到 1/4 后的像素，保证排除四周边框
ROI_SIZE = 310   # 缩小到 1/4 后的像素；原图 ROI 为 1240×1240
GRID_SIZE = 16


def locate_roi(image: np.ndarray):
    if image.shape[:2] != (1944, 2592):
        raise ValueError(f"仅支持首批明场图像 2592×1944，实际为 {image.shape[:2]}")
    small = cv2.resize(image, DOWNSAMPLED_SIZE, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    dark = (gray < 180).astype(np.uint8) * 255
    horizontal = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (120, 3)))
    components = cv2.connectedComponentsWithStats(horizontal)[2][1:]
    candidates = [
        tuple(map(int, row)) for row in components
        if 80 <= row[0] <= 200 and 30 <= row[1] <= 130 and 330 <= row[2] <= 395 and row[3] >= 8
    ]
    if len(candidates) != 1:
        raise ValueError(f"目标边框定位不唯一：{candidates}")
    x, y, width, height, area = candidates[0]
    left = (x + ROI_INSET) * 4
    top = (y + ROI_INSET) * 4
    side = ROI_SIZE * 4
    return (left, top, left + side, top + side), {"top_bar_1_4": [x, y, width, height], "top_bar_area": area}


def fingerprint(roi: np.ndarray, *, threshold_offset=0.):
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    otsu, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    effective=float(np.clip(otsu+threshold_offset,0,255))
    if threshold_offset:_,mask=cv2.threshold(gray,effective,255,cv2.THRESH_BINARY_INV)
    occupancy = cv2.resize(mask, (GRID_SIZE, GRID_SIZE), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    flat = occupancy.ravel()
    # 每张图恰好选一半“黑斑密度较高”的格子；并列值按格子序号固定打破。
    rank = np.lexsort((np.arange(flat.size), flat))
    bits = np.zeros(flat.size, dtype=np.uint8)
    bits[rank[flat.size // 2:]] = 1
    return bits, mask, {"otsu_threshold": float(otsu), 'effective_threshold':effective,'threshold_offset':float(threshold_offset), "dark_fraction": float(mask.mean() / 255.0),
                        "grid_occupancy_min": float(flat.min()), "grid_occupancy_max": float(flat.max())}


def hamming(a: np.ndarray, b: np.ndarray):
    return float(np.mean(a != b))


def save_preview(path: Path, source: np.ndarray, box: tuple[int, int, int, int], roi: np.ndarray,
                 mask: np.ndarray, title: str):
    overview = Image.fromarray(cv2.cvtColor(cv2.resize(source, (648, 486)), cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(overview)
    draw.rectangle(tuple(v // 4 for v in box), outline="red", width=4)
    roi_view = Image.fromarray(cv2.cvtColor(cv2.resize(roi, (486, 486)), cv2.COLOR_BGR2RGB))
    mask_view = Image.fromarray(cv2.resize(mask, (486, 486), interpolation=cv2.INTER_NEAREST))
    canvas = Image.new("RGB", (1620, 560), "white")
    canvas.paste(overview, (8, 30))
    canvas.paste(roi_view, (665, 30))
    canvas.paste(mask_view.convert("RGB"), (1150, 30))
    labels = (f"{title}: source + ROI", "cropped ROI", "Otsu dark-spot mask")
    for x, label in zip((8, 665, 1150), labels):
        ImageDraw.Draw(canvas).text((x, 8), label, fill="black")
    canvas.save(path)


def save_difference_preview(path: Path, roi_a: np.ndarray, roi_b: np.ndarray, mae: float):
    diff = np.abs(roi_a.astype(np.int16) - roi_b.astype(np.int16)).mean(axis=2)
    boosted = np.clip(diff * 24, 0, 255).astype(np.uint8)
    panels = [
        Image.fromarray(cv2.cvtColor(cv2.resize(roi_a, (486, 486)), cv2.COLOR_BGR2RGB)),
        Image.fromarray(cv2.cvtColor(cv2.resize(roi_b, (486, 486)), cv2.COLOR_BGR2RGB)),
        Image.fromarray(cv2.resize(boosted, (486, 486), interpolation=cv2.INTER_AREA)).convert("RGB"),
    ]
    canvas = Image.new("RGB", (1620, 560), "white")
    labels = ("Condition 1 / ROI", "Condition 3 / ROI", f"Absolute difference x24 / MAE {mae:.2f} of 255")
    for x, panel, label in zip((8, 665, 1150), panels, labels):
        canvas.paste(panel, (x, 30))
        ImageDraw.Draw(canvas).text((x, 8), label, fill="black")
    canvas.save(path)


def write_csv(path: Path, rows: list[dict]):
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def make_plot(path: Path, same: list[float], between_1: list[float], between_3: list[float]):
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(10, 3.2), constrained_layout=True)
    bins = np.linspace(0, 1, 31)
    ax.hist(between_1, bins=bins, alpha=0.55, label=f"不同器件 · 条件 1（{len(between_1)} 对）")
    ax.hist(between_3, bins=bins, alpha=0.55, label=f"不同器件 · 条件 3（{len(between_3)} 对）")
    ax.hist(same, bins=bins, alpha=0.7, label=f"同器件 · 基准/噪声图（{len(same)} 对）")
    ax.set(xlabel="归一化汉明距离", ylabel="配对数", xlim=(0, 1), title="MIM 指纹距离分布")
    ax.legend(fontsize=8)
    fig.savefig(path, dpi=160)
    plt.close(fig)


def make_report(path: Path, summary: dict, condition_comparisons: list[dict]):
    same = summary["same_device_cross_condition"]
    inter_1 = summary["different_device_condition_1"]
    inter_3 = summary["different_device_condition_3"]
    cross = summary["different_device_cross_condition"]
    detail_rows = "".join(
        f"| {row['device']} | {row['roi_mean_absolute_pixel_difference']:.2f} | "
        f"{row['mask_changed_fraction']*100:.2f}% | {row['fingerprint_hd']:.4f} |\n"
        for row in condition_comparisons
    )
    quality = summary["quality"]
    rows = metric_rows(quality)
    evaluation = "\n".join(f"| {name} | {value} | {note} |" for name, value, note in rows)
    robustness = "\n".join(
        f"| {item['condition']} · {item['label']} | {item['n']}/{item['expected']} | "
        f"{item['mean']:.4f} | {item['p95']:.4f} | {item['method']} |"
        if item["n"] else f"| {item['condition']} · {item['label']} | 0/{item['expected']} | — | — | {item['method']} |"
        for item in quality["robustness"]
    )
    scenes = "\n".join(f"| {row['scenario']} | {row['status']} | {row['reason']} |" for row in quality["scenes"])
    protocol = quality["protocol"]
    protocol_note = ""
    if protocol:
        context = protocol["context"]
        threshold = "未指定" if protocol["threshold"] is None else f"{protocol['threshold']:.4f}"
        protocol_note = (
            f"评价文件：`{protocol['source']}`。采集条件：{context['condition']}。挑战：{context['challenge']}。"
            f"指纹算法：{context['algorithm']}，每条 {protocol['bit_length']} 位。器件 {protocol['entity_count']} 个，"
            f"其中 {protocol['entities_with_probes']} 个有探测响应。固定 HD 阈值：{threshold}。\n\n"
        )
    path.write_text(
        "# 光学 PUF 质量检测报告（MIM 基线）\n\n"
        f"- 数据集：{summary['dataset']}\n"
        f"- 输入目录：`{summary['input_data_path']}`\n"
        f"- 算法版本：{summary['algorithm_version']}\n"
        f"- 图像：{summary['image_count']} 张；器件：{len(summary['devices'])} 个；条件：1、3\n"
        f"- 指纹：每张 {summary['fingerprint_bits']} 位\n\n"
        "| 比较组 | 配对数 | 平均 HD | 最小值 | 最大值 |\n"
        "| --- | ---: | ---: | ---: | ---: |\n"
        f"| 同器件：基准/噪声图 | {same['n']} | {same['mean']:.4f} | {same['min']:.4f} | {same['max']:.4f} |\n"
        f"| 不同器件，条件 1 | {inter_1['n']} | {inter_1['mean']:.4f} | {inter_1['min']:.4f} | {inter_1['max']:.4f} |\n"
        f"| 不同器件，条件 3 | {inter_3['n']} | {inter_3['mean']:.4f} | {inter_3['min']:.4f} | {inter_3['max']:.4f} |\n"
        f"| 不同器件跨条件 | {cross['n']} | {cross['mean']:.4f} | {cross['min']:.4f} | {cross['max']:.4f} |\n\n"
        "## 同器件的两条件差异\n\n"
        "| 器件 | ROI 平均像素差（0–255） | 黑斑掩膜变化 | 指纹 HD |\n"
        "| --- | ---: | ---: | ---: |\n"
        + detail_rows + "\n"
        "两张图像的像素差和指纹距离是不同层级的量。指纹 HD 为 0 只表示所选 256 位相同，不表示原图完全一样。"
        "`previews/difference_C*.png` 中的差异图为便于肉眼观察放大了 24 倍，不能作为原始像素值使用。\n\n"
        "## 方法\n\n"
        "依据器件方形边框定位 1240×1240 像素的内部区域，用 Otsu 阈值提取黑色击穿斑点；"
        "将暗斑占有率汇总为 16×16 网格，取占有率较高的一半格子生成 256 位指纹。"
        "逐图坐标、阈值、源图校验值和指纹见 `fingerprints.csv`；逐对结果见 `pair_distances.csv`。\n\n"
        "## 解释边界\n\n"
        "条件 1 是光学系统 1 的明场中等照明参考图；条件 3 是同一光学系统的明场相机噪声测试图。"
        "发布方未说明条件 3 更换了器件、相机或照明档位；两组配对也不足以完成正式的同条件重复采集 Intra-HD 评价。"
        "比特均匀性被固定算法强制为 0.5，不能作为独立质量证据。"
        "MIM 基线只有 9 个器件。独立指纹评价文件的指标在下表另列。\n\n"
        "![距离分布](distance_distribution.png)\n\n"
        "## 质量指标\n\n"
        + protocol_note
        + "| 指标 | 结果 | 依据 |\n| --- | --- | --- |\n" + evaluation + "\n\n"
        "## 扰动评价\n\n"
        "明场扰动图按已知器件身份对齐至条件 1 后计算距离。均值和 P95 仅汇总成功的配对，"
        "逐器件结果和失败原因见 `robustness_pairs.csv`。\n\n"
        "| 条件 | 成功/应有 | 平均 HD | P95 HD | 方法 |\n| --- | ---: | ---: | ---: | --- |\n"
        + robustness + "\n\n"
        "## 场景规则\n\n"
        "| 场景 | 结论 | 依据与缺项 |\n| --- | --- | --- |\n" + scenes + "\n",
        encoding="utf-8",
    )


def run(data: Path, output: Path, progress=None, protocol_path: Path | None = None, *, file_paths=None):
    """运行固定算法并返回摘要；供命令行和桌面界面共同调用。"""
    data = Path(data)
    output = Path(output)
    if not data.is_dir():
        raise ValueError(f"数据目录不存在：{data}")
    protocol = evaluate_protocol(Path(protocol_path)) if protocol_path is not None else None
    expected_files = {}
    for condition in CONDITIONS:
        folder = data / f"CONDITION_{condition}"
        for device in DEVICES:
            files = ([file_paths[condition, device]] if file_paths is not None
                     else list(folder.glob(f"{device}_*.jpg")))
            if len(files) != 1:
                raise ValueError(f"{folder} 中需要一张 {device} 的 JPG 图像，实际为 {len(files)} 张")
            expected_files[condition, device] = files[0]
    output.mkdir(parents=True, exist_ok=True)
    previews = output / "previews"
    previews.mkdir(exist_ok=True)

    records = []
    bits_by_key = {}
    rois_by_key = {}
    masks_by_key = {}
    baseline_count = len(CONDITIONS) * len(DEVICES)
    total = baseline_count + len(BRIGHT)
    for condition in CONDITIONS:
        for device in DEVICES:
            source = expected_files[condition, device]
            source_bytes = source.read_bytes()
            image = cv2.imdecode(np.frombuffer(source_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError(f"图像无法读取：{source}")
            box, detection = locate_roi(image)
            x1, y1, x2, y2 = box
            roi = image[y1:y2, x1:x2]
            bits, mask, properties = fingerprint(roi)
            roi_gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            key = (condition, device)
            bits_by_key[key] = bits
            rois_by_key[key] = roi.copy()
            masks_by_key[key] = mask
            save_preview(previews / f"condition_{condition}_{device}.png", image, box, roi, mask,
                         f"Condition {condition} / {device}")
            records.append({
                "source": "mim_data2758", "condition": condition, "device": device,
                "image_path": source.as_posix(),
                "image_sha256": hashlib.sha256(source_bytes).hexdigest(),
                "roi_x1": x1, "roi_y1": y1, "roi_x2": x2, "roi_y2": y2,
                "top_bar_x_1_4": detection["top_bar_1_4"][0],
                "top_bar_y_1_4": detection["top_bar_1_4"][1],
                "roi_mean_gray": float(roi_gray.mean()),
                "roi_near_black_fraction": float(np.mean(roi_gray <= 5)),
                "roi_near_white_fraction": float(np.mean(roi_gray >= 250)),
                **properties,
                "bit_length": len(bits), "ones": int(bits.sum()),
                "bitstream": "".join(map(str, bits.tolist())),
            })
            if progress is not None:
                progress(len(records), total, f"已处理 {device} / 条件 {condition}")

    condition_comparisons = []
    for device in DEVICES:
        roi_1, roi_3 = rois_by_key[1, device], rois_by_key[3, device]
        mae = float(np.abs(roi_1.astype(np.int16) - roi_3.astype(np.int16)).mean())
        mask_change = float(np.mean(masks_by_key[1, device] != masks_by_key[3, device]))
        hd = hamming(bits_by_key[1, device], bits_by_key[3, device])
        condition_comparisons.append({"device": device, "roi_mean_absolute_pixel_difference": mae,
                                      "mask_changed_fraction": mask_change, "fingerprint_hd": hd})
        save_difference_preview(previews / f"difference_{device}.png", roi_1, roi_3, mae)

    pairs = []
    for device in DEVICES:
        pairs.append({"comparison": "same_device_cross_condition", "condition_a": 1, "device_a": device,
                      "condition_b": 3, "device_b": device,
                      "normalized_hd": hamming(bits_by_key[1, device], bits_by_key[3, device])})
    for condition in CONDITIONS:
        for a, b in combinations(DEVICES, 2):
            pairs.append({"comparison": "different_device_same_condition", "condition_a": condition,
                          "device_a": a, "condition_b": condition, "device_b": b,
                          "normalized_hd": hamming(bits_by_key[condition, a], bits_by_key[condition, b])})
    for a in DEVICES:
        for b in DEVICES:
            if a != b:
                pairs.append({"comparison": "different_device_cross_condition", "condition_a": 1,
                              "device_a": a, "condition_b": 3, "device_b": b,
                              "normalized_hd": hamming(bits_by_key[1, a], bits_by_key[3, b])})
    write_csv(output / "fingerprints.csv", records)
    write_csv(output / "pair_distances.csv", pairs)
    write_csv(output / "condition_comparison.csv", condition_comparisons)

    same = [r["normalized_hd"] for r in pairs if r["comparison"] == "same_device_cross_condition"]
    inter_1 = [r["normalized_hd"] for r in pairs if r["comparison"] == "different_device_same_condition" and r["condition_a"] == 1]
    inter_3 = [r["normalized_hd"] for r in pairs if r["comparison"] == "different_device_same_condition" and r["condition_a"] == 3]
    cross_wrong = [r["normalized_hd"] for r in pairs if r["comparison"] == "different_device_cross_condition"]
    make_plot(output / "distance_distribution.png", same, inter_1, inter_3)
    summary = {
        "dataset": "MIM doi:10.34810/DATA2758", "input_data_path": str(data.resolve()),
        "algorithm_version": "mim-v1.0", "conditions": list(CONDITIONS), "devices": list(DEVICES),
        "image_count": len(records), "fingerprint_bits": GRID_SIZE * GRID_SIZE,
        "algorithm": "frame-located 1240x1240 ROI; grayscale Otsu dark mask; 16x16 dark occupancy; upper-half rank bits",
        "roi_parameters": {"downsampled_size": list(DOWNSAMPLED_SIZE), "inset_1_4": ROI_INSET, "side_1_4": ROI_SIZE},
        "same_device_cross_condition": {"n": len(same), "mean": float(np.mean(same)), "min": float(np.min(same)), "max": float(np.max(same))},
        "different_device_condition_1": {"n": len(inter_1), "mean": float(np.mean(inter_1)), "min": float(np.min(inter_1)), "max": float(np.max(inter_1))},
        "different_device_condition_3": {"n": len(inter_3), "mean": float(np.mean(inter_3)), "min": float(np.min(inter_3)), "max": float(np.max(inter_3))},
        "different_device_cross_condition": {"n": len(cross_wrong), "mean": float(np.mean(cross_wrong)),
                                             "min": float(np.min(cross_wrong)), "max": float(np.max(cross_wrong))},
        "interpretation_limits": [
            "same-device comparisons cross conditions 1 and 3; they are not strict same-condition Intra-HD",
            "bit uniformity is fixed at 0.5 by rank construction and cannot be used as an independent quality result",
            "nine devices do not support security-grade FAR/FRR or ENIB claims",
        ],
        "software_versions": {"opencv": cv2.__version__, "numpy": np.__version__, "matplotlib": matplotlib.__version__},
    }
    completed = baseline_count

    def robustness_progress(label):
        nonlocal completed
        if progress is not None:
            progress(completed, total, label)
        completed += 1

    robustness, robustness_pairs = evaluate_robustness(
        data, {d: rois_by_key[1, d] for d in DEVICES}, {d: bits_by_key[1, d] for d in DEVICES},
        fingerprint, condition_comparisons, robustness_progress, file_paths=file_paths,
    )
    summary["quality"] = {
        "rules_version": "1.0", "baseline_inter": distribution(inter_1),
        "baseline_consistency": distribution(same),
        "baseline_bits": bit_statistics([bits_by_key[1, d] for d in DEVICES], forced_balance=True),
        "protocol": protocol, "robustness": robustness, "scenes": evaluate_scenes(summary, protocol, robustness),
    }
    write_csv(output / "robustness_pairs.csv", robustness_pairs)
    make_report(output / "report.md", summary, condition_comparisons)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data/mim_data2758"))
    parser.add_argument("--output", type=Path, default=Path("results/mim_v1"))
    parser.add_argument("--protocol", type=Path, help="可选的独立指纹评价 JSON")
    args = parser.parse_args()
    print(json.dumps(run(args.data, args.output, protocol_path=args.protocol), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
