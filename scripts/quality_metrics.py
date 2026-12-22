"""Optical PUF statistics and evidence rules for one declared acquisition protocol."""

import hashlib
import json
import math
from itertools import combinations
from pathlib import Path

import numpy as np


SCENES = {
    "anti_counterfeit": "产品防伪",
    "device_auth": "器件身份认证",
    "optical_link": "光通信器件认证",
    "key_derivation": "硬件密钥派生",
}


def distribution(values):
    values = np.asarray(values, dtype=float)
    if not values.size:
        return {"n": 0, "mean": None}
    return {
        "n": int(values.size), "mean": float(values.mean()), "std": float(values.std()),
        "min": float(values.min()), "p05": float(np.quantile(values, .05)),
        "p95": float(np.quantile(values, .95)), "max": float(values.max()),
    }


def bit_statistics(references, forced_balance=False):
    bits = np.stack(references)
    alias = bits.mean(axis=0)
    return {
        "uniformity": distribution(bits.mean(axis=1)), "forced_balance": forced_balance,
        "bit_aliasing": distribution(alias), "constant_positions": int(np.sum((alias == 0) | (alias == 1))),
        "by_position": alias.tolist(),
    }


def hd(left, right):
    return float(np.mean(left != right))


def fraction(value, name):
    if type(value) not in (float, int) or not 0 <= value <= 1:
        raise ValueError(f"{name} 需为 0 到 1 的数值")
    return float(value)


def load_protocol(path: Path):
    """Import binary responses under one fixed condition and challenge."""
    raw = path.read_bytes()
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"评价文件 JSON 格式错误，第 {exc.lineno} 行第 {exc.colno} 列") from exc
    if not isinstance(doc, dict):
        raise ValueError("评价文件需为 JSON 对象")

    def label(mapping, key):
        value = mapping.get(key)
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError(f"{key} 需为非空单行文字")
        return value.strip()

    context = {key: label(doc, key) for key in ("condition", "challenge", "algorithm")}
    context["input_sha256"] = hashlib.sha256(raw).hexdigest()
    for flag in ("independent_validation", "forced_balance"):
        context[flag] = doc.get(flag, False)
        if type(context[flag]) is not bool:
            raise ValueError(f"{flag} 需为 true 或 false")
    rows = doc.get("responses")
    if not isinstance(rows, list) or not rows:
        raise ValueError("responses 需为非空列表")
    devices = {}
    length = None
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("每条响应需为 JSON 对象")
        entity = label(row, "entity_id")
        acquisition = label(row, "acquisition_id")
        role = row.get("role")
        if role not in ("reference", "probe"):
            raise ValueError(f"{entity}/{acquisition} 的 role 需为 reference 或 probe")
        stream = row.get("bitstream")
        if not isinstance(stream, str) or not stream or set(stream) - {"0", "1"}:
            raise ValueError(f"{entity}/{acquisition} 的 bitstream 需为 01 字符串")
        if length is not None and len(stream) != length:
            raise ValueError("全部指纹需为同一长度")
        length = len(stream)
        samples = devices.setdefault(entity, {})
        if acquisition in samples:
            raise ValueError(f"{entity} 的采集编号重复：{acquisition}")
        samples[acquisition] = (role, np.frombuffer(stream.encode("ascii"), dtype=np.uint8) - 48)
    references, probes = {}, {}
    for entity, samples in sorted(devices.items()):
        refs = [bits for role, bits in samples.values() if role == "reference"]
        if len(refs) != 1:
            raise ValueError(f"{entity} 需要恰好一条 reference")
        references[entity] = refs[0]
        probes[entity] = [bits for _, (role, bits) in sorted(samples.items()) if role == "probe"]

    threshold = doc.get("threshold")
    if threshold is not None:
        threshold = fraction(threshold, "threshold")
    targets = doc.get("scene_targets", {})
    if not isinstance(targets, dict) or set(targets) - {"anti_counterfeit", "device_auth"}:
        raise ValueError("scene_targets 支持 anti_counterfeit 和 device_auth")
    for name, target in targets.items():
        if not isinstance(target, dict):
            raise ValueError(f"{name} 的场景目标需为 JSON 对象")
        if type(target.get("min_devices")) is not int or target["min_devices"] < 2:
            raise ValueError(f"{name} 的 min_devices 需为至少 2 的整数")
        for key in ("max_far", "max_frr"):
            fraction(target.get(key), f"{name}.{key}")
    return context, references, probes, threshold, targets


def enib(disjoint_hd, bit_length, independent):
    # 小样本保护阈值属于项目约定，方差模型和置信区间仅用于研究。
    count = len(disjoint_hd)
    if not independent or count < 30:
        return {"value": None, "pairs": count,
                "reason": "需要经声明的独立器件，且至少有 30 个互不共用器件的配对"}
    scores = np.asarray(disjoint_hd)
    p, variance = scores.mean(), scores.var(ddof=1)
    if variance <= 0 or not 0 < p < 1:
        return {"value": None, "pairs": count, "reason": "Inter-HD 方差或均值退化"}
    estimate = float(p * (1 - p) / variance)
    if not 1 <= estimate <= bit_length:
        return {"value": None, "pairs": count, "model_value": estimate,
                "reason": "模型估计超出指纹位数的有效范围"}
    draws = np.random.default_rng(0).choice(scores, size=(1000, count), replace=True)
    p_draw, var_draw = draws.mean(axis=1), draws.var(axis=1, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        estimates = p_draw * (1 - p_draw) / var_draw
    finite = estimates[np.isfinite(estimates)]
    interval = [float(v) for v in np.quantile(finite, (.025, .975))] if finite.size >= 950 else None
    return {"value": estimate, "pairs": count, "bootstrap_95": interval,
            "reason": "二项方差模型估计，仅作描述性研究，区间未按位数截断"}


def error_rate(scores, threshold, independent_scores, false_accept):
    def errors(items):
        return sum((score <= threshold) == false_accept for score in items)

    count = len(scores)
    observed = errors(scores)
    n = len(independent_scores)
    upper = min(1., errors(independent_scores) / n + math.sqrt(math.log(40) / (2 * n))) if n else None
    return {"errors": observed, "trials": count, "rate": observed / count if count else None,
            "independent_trials": n, "independent_errors": errors(independent_scores), "upper_97_5": upper}


def evaluate_protocol(path: Path):
    context, refs, probes, threshold, targets = load_protocol(path)
    entities = list(refs)
    enrollment = list(refs.values())
    disjoint = list(zip(entities[::2], entities[1::2]))
    intra = [hd(a, b) for entity in entities for a, b in combinations([refs[entity], *probes[entity]], 2)]
    inter = [hd(a, b) for a, b in combinations(enrollment, 2)]
    genuine = [hd(refs[entity], probe) for entity in entities for probe in probes[entity]]
    impostor = [hd(refs[other], probe) for entity in entities for probe in probes[entity]
                for other in entities if other != entity]
    result = {
        "source": str(path.resolve()), "context": context, "entity_count": len(entities),
        "bit_length": int(enrollment[0].size),
        "entities_with_probes": sum(bool(samples) for samples in probes.values()),
        "intra_hd": distribution(intra), "inter_hd": distribution(inter),
        "bits": bit_statistics(enrollment, context["forced_balance"]),
        "enib": enib([hd(refs[a], refs[b]) for a, b in disjoint], enrollment[0].size,
                     context["independent_validation"]),
        "threshold": threshold, "far": None, "frr": None, "scene_targets": targets,
    }
    if threshold is not None:
        use_independent = context["independent_validation"] and all(probes.values())
        genuine_subset = [hd(refs[e], probes[e][0]) for e in entities] if use_independent else []
        impostor_subset = [hd(refs[a], probes[b][0]) for a, b in disjoint] if use_independent else []
        result["far"] = error_rate(impostor, threshold, impostor_subset, True)
        result["frr"] = error_rate(genuine, threshold, genuine_subset, False)
    return result


def display_rate(rate):
    if 0 < rate < 1e-5:
        percent = rate * 100
        return (f"{percent:.3g}" if percent < 1e-8 else f"{percent:.8f}".rstrip("0")) + "%"
    return f"{rate:.3%}"


def evaluate_scenes(summary, protocol, robustness):
    if summary.get("dataset_kind") == "famos":
        preliminary = (f"{protocol.get('condition', 'Camera 1')} 留出集 FAR {display_rate(protocol['far']['rate'])}、"
                       f"FRR {display_rate(protocol['frr']['rate'])}。")
        preliminary_status = "已有留出集测试"
        followup = "需设定应用目标，并在目标设备和环境下独立验证。"
    else:
        same = summary["same_device_cross_condition"]
        wrong = summary["different_device_cross_condition"]
        gap = wrong["min"] - same["max"]
        groups = [group for group in robustness if group["method"] == "按已知器件配准"]
        complete = sum(group["n"] == group["expected"] for group in groups)
        preliminary = f"MIM 基准/噪声组的最小错配距离减最大同器件距离为 {gap:.4f}。"
        if groups:
            preliminary += f"按已知器件配准的 {len(groups)} 个扰动组中，{complete} 组覆盖全部器件。"
        preliminary_status = "可做原型验证" if gap > 0 else "证据不足"
        followup = "需配置场景误判率目标，并导入独立同条件验证数据。"
    results = []
    for key, name in SCENES.items():
        status = "证据不足"
        if key == "key_derivation":
            reason = "需独立验证最小熵、纠错与密钥恢复、辅助数据泄漏及攻击模型。ENIB 仅描述距离分布。"
        elif key == "optical_link":
            reason = "需实际光链路与读出设备下的验证数据，并覆盖目标扰动和误判率。"
        else:
            target = protocol["scene_targets"].get(key) if protocol else None
            if not target:
                reason = preliminary + followup
                status = preliminary_status
            else:
                far, frr = protocol["far"], protocol["frr"]
                far_upper = far["upper_97_5"] if far else None
                frr_upper = frr["upper_97_5"] if frr else None
                if protocol["entity_count"] < target["min_devices"] or far_upper is None or frr_upper is None:
                    missing = []
                    if protocol["entity_count"] < target["min_devices"]:
                        missing.append(f"器件 {protocol['entity_count']}/{target['min_devices']}")
                    if protocol["threshold"] is None:
                        missing.append("固定 HD 阈值")
                    if not protocol["context"]["independent_validation"]:
                        missing.append("独立验证声明")
                    if protocol["entities_with_probes"] < protocol["entity_count"]:
                        missing.append(f"有探测响应的器件 {protocol['entities_with_probes']}/{protocol['entity_count']}")
                    reason = "需补齐：" + "、".join(missing) + "。"
                else:
                    reason = (f"FAR / FRR 上界 {far_upper:.2%} / {frr_upper:.2%}，"
                              f"目标 {target['max_far']:.2%} / {target['max_frr']:.2%}。")
                    if far["rate"] > target["max_far"] or frr["rate"] > target["max_frr"]:
                        status = "观测值超出目标"
                    elif far_upper <= target["max_far"] and frr_upper <= target["max_frr"]:
                        status = "达到本次测试目标"
                        reason += "结论限于导入的采集协议。"
                    else:
                        reason += "当前独立试验量尚不足以验证目标。"
        results.append({"scenario": name, "status": status, "reason": reason})
    return results


def metric_rows(quality):
    def hd_row(name, stats, note):
        if not stats["n"]:
            return name, "暂无法估计", note
        value = f"{stats['mean']:.4f}（{stats['n']} 对）"
        return name, value, f"P05–P95 {stats['p05']:.4f}–{stats['p95']:.4f}。{note}"

    def bits_rows(name, bits):
        alias = bits["bit_aliasing"]
        return [
            (f"{name} · 比特均匀性", f"{bits['uniformity']['mean']:.2%}",
             "算法固定 1 的数量，此值仅供描述。" if bits["forced_balance"] else "每器件一条参考响应，统计各响应的 1 占比。"),
            (f"{name} · 位位置偏置", f"{bits['constant_positions']}/{alias['n']} 位恒定",
             f"各位的 1 占比范围 {alias['min']:.2%}–{alias['max']:.2%}。"),
        ]

    rows = []
    if "baseline_inter" in quality:
        rows.extend([
            hd_row("MIM · Inter-HD", quality["baseline_inter"], "条件 1 下的不同器件配对。"),
            hd_row("MIM · 基准/噪声图", quality["baseline_consistency"], "同器件条件 1 对 3 的指纹距离。"),
            *bits_rows("MIM", quality["baseline_bits"]),
        ])
    protocol = quality["protocol"]
    if protocol is None:
        return rows + [
            ("Intra-HD", "缺少重复采集", "导入同一挑战、同一条件的参考响应与独立探测响应。"),
            ("FAR / FRR", "缺少验证协议", "需要探测响应、不同器件和预先确定的 HD 阈值。"),
            ("ENIB", "样本不足", "研究估计至少需要 30 个互不共用器件的独立配对。"),
        ]
    label = quality.get("protocol_label", "导入")
    cross = protocol.get("cross_camera_hd")
    if cross:
        rows.extend([
            hd_row("跨相机 · 同样本 HD", cross["genuine"], "参考相机 A 对探测相机 B/C，同样本编号。"),
            hd_row("跨相机 · 错样本 HD", cross["impostor"], "参考相机 A 对探测相机 B/C，不同样本编号。"),
        ])
    intra_label = f"{protocol['probe_camera']} B–C" if cross else label
    reference_label = f"{protocol['reference_camera']} 参考组" if cross else label
    rows.extend([
        hd_row(f"{intra_label} · Intra-HD", protocol["intra_hd"], f"覆盖 {protocol['entities_with_probes']} 个有探测响应的器件。"),
        hd_row(f"{reference_label} · Inter-HD", protocol["inter_hd"], f"使用 {protocol['entity_count']} 个器件的参考响应。"),
        *bits_rows(reference_label, protocol["bits"]),
    ])
    for key in ("far", "frr"):
        rate = protocol[key]
        if rate is None or rate["rate"] is None:
            rows.append((key.upper(), "暂无法估计", "需要固定阈值及对应类型的参考与探测配对。"))
        else:
            note = f"阈值 {protocol['threshold']:.4f}，HD ≤ 阈值时接受。"
            if rate["upper_97_5"] is not None:
                note += f"独立子集 {rate['independent_errors']}/{rate['independent_trials']}，单侧上界 {rate['upper_97_5']:.2%}。"
            else:
                note += "当前只报告样本观察值。"
            rows.append((key.upper(), f"{display_rate(rate['rate'])}（{rate['errors']}/{rate['trials']}）", note))
    estimate = protocol["enib"]
    value = "暂无法估计" if estimate["value"] is None else f"{estimate['value']:.1f} 位"
    note = f"{estimate['reason']}。配对数 {estimate['pairs']}。"
    if estimate.get("bootstrap_95"):
        low, high = estimate["bootstrap_95"]
        note += f"95% 重采样区间 {low:.1f}–{high:.1f} 位。"
    rows.append(("参考组 ENIB" if cross else "ENIB", value, note))
    return rows
