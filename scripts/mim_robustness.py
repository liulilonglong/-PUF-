"""Pair MIM bright-field perturbations to the same device's reference ROI."""

import hashlib
import math
import re

import cv2
import numpy as np

try:
    from .quality_metrics import distribution
except ImportError:  # Direct CLI execution of extract_mim_v1.py
    from quality_metrics import distribution


BRIGHT = {
    4: "平移", 5: "旋转", 6: "分辨率", 7: "照明 7", 8: "照明 8", 9: "照明 9",
    10: "照明 10", 11: "照明 11", 14: "热应力", 15: "电应力",
}
DARK = {2: "暗场基准", 12: "暗场照明 12", 13: "暗场照明 13", 16: "另一光学系统暗场"}


def feature_image(image, width):
    height = round(image.shape[0] * width / image.shape[1])
    small = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    return cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)


def register_roi(image, ref_features, sift, matcher, *, diagnostics=False):
    source = feature_image(image, min(1296, image.shape[1]))
    keypoints, descriptors = sift.detectAndCompute(source, None)
    ref_keypoints, ref_descriptors = ref_features
    if descriptors is None or ref_descriptors is None or len(ref_descriptors) < 2:
        raise ValueError("特征点不足")
    candidates = []
    for pair in matcher.knnMatch(descriptors, ref_descriptors, k=2):
        if len(pair) == 2 and pair[0].distance < .75 * pair[1].distance:
            candidates.append(pair[0])
    # One source match per reference point prevents an inflated inlier count.
    unique = {}
    for match in sorted(candidates, key=lambda item: item.distance):
        unique.setdefault(match.trainIdx, match)
    if len(unique) < 16:
        raise ValueError("有效匹配点少于 16 个")
    src = np.float32([keypoints[m.queryIdx].pt for m in unique.values()])
    dst = np.float32([ref_keypoints[m.trainIdx].pt for m in unique.values()])
    matrix, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3)
    if matrix is None or inliers is None:
        raise ValueError("相似变换估计失败")
    keep = inliers.ravel().astype(bool)
    if keep.sum() < 16 or keep.mean() < .35:
        raise ValueError("配准内点不足")
    spread = cv2.contourArea(cv2.convexHull(dst[keep])) / (620 ** 2)
    scale = math.hypot(*matrix[0, :2])
    angle = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
    if spread < .12 or not .45 <= scale <= 2.2 or abs(angle) > 35:
        raise ValueError("配准未达到覆盖范围或变换限制")
    full = matrix.copy()
    full[:, 0] *= source.shape[1] / image.shape[1]
    full[:, 1] *= source.shape[0] / image.shape[0]
    full *= 2
    corners = np.float32([[[0, 0], [1239, 0], [1239, 1239], [0, 1239]]])
    mapped = cv2.transform(corners, cv2.invertAffineTransform(full))[0]
    if np.any(mapped < 0) or np.any(mapped[:, 0] >= image.shape[1] - 1) or np.any(mapped[:, 1] >= image.shape[0] - 1):
        raise ValueError("配准后视野无法覆盖完整 ROI")
    roi = cv2.warpAffine(image, full, (1240, 1240), flags=cv2.INTER_LINEAR)
    if diagnostics:
        error=np.linalg.norm(cv2.transform(src[None,:,:],matrix)[0]-dst,axis=1)
        return roi, int(keep.sum()), {'affine_source_to_roi':full.tolist(),'source_roi_polygon':mapped.tolist(),
            'inliers':int(keep.sum()),'matches':len(unique),'inlier_ratio':float(keep.mean()),
            'feature_coverage':float(spread),'scale':float(scale),'angle_degrees':float(angle),
            'median_inlier_error':float(np.median(error[keep]))}
    return roi, int(keep.sum())


def evaluate_robustness(data, reference_rois, reference_bits, extract, noise_rows, progress=None, *, file_paths=None):
    devices = list(reference_rois)
    sift = cv2.SIFT_create(nfeatures=2800)
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    refs = {device: sift.detectAndCompute(feature_image(roi, 620), None)
            for device, roi in reference_rois.items()}
    groups = [{"condition": 3, "label": "相机噪声", "expected": len(devices), "failed": 0,
               "method": "原基线裁剪", **distribution([row["fingerprint_hd"] for row in noise_rows])}]
    records = []
    for condition, label in BRIGHT.items():
        folder = data / f"CONDITION_{condition}"
        if progress:
            progress(f"正在评价条件 {condition} · {label}")
        if file_paths is None and not folder.is_dir():
            groups.append({"condition": condition, "label": label, "expected": len(devices), "failed": len(devices),
                           "method": "目录缺失", **distribution([])})
            continue
        by_device = {}
        if file_paths is not None:
            by_device = {device: [path] for (c, device), path in file_paths.items() if c == condition}
        else:
            for path in sorted(folder.iterdir()):
                match = re.match(r"^(C[1-9])[_-]", path.name, re.I)
                if match and path.is_file() and path.suffix.lower() in {".jpg", ".jpeg"}:
                    by_device.setdefault(match[1].upper(), []).append(path)
        scores = []
        for device in devices:
            files = by_device.get(device, [])
            record = {"condition": condition, "device": device, "status": "未计算",
                      "image_path": "", "image_sha256": "", "normalized_hd": None, "inliers": None, "reason": ""}
            try:
                if len(files) != 1:
                    raise ValueError(f"需要一张图像，找到 {len(files)} 张")
                record["image_path"] = str(files[0].relative_to(data))
                raw = files[0].read_bytes()
                record["image_sha256"] = hashlib.sha256(raw).hexdigest()
                image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError("图像无法解码")
                roi, inliers = register_roi(image, refs[device], sift, matcher)
                bits, _, _ = extract(roi)
                score = float(np.mean(bits != reference_bits[device]))
                scores.append(score)
                record.update(status="已计算", normalized_hd=score, inliers=inliers)
            except (OSError, ValueError, cv2.error) as exc:
                record["reason"] = str(exc)
            records.append(record)
        groups.append({"condition": condition, "label": label, "expected": len(devices),
                       "failed": len(devices) - len(scores), "method": "按已知器件配准",
                       **distribution(scores)})
    groups.extend({"condition": condition, "label": label, "expected": len(devices), "failed": None,
                   "method": "待适配暗场读出", **distribution([])} for condition, label in DARK.items())
    return sorted(groups, key=lambda item: item["condition"]), records
