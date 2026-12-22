"""核对 MIM 光学 PUF 原始图像的器件、条件和可读性。"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, UnidentifiedImageError


DEVICE = re.compile(r"^C([1-9])(?:[_-]|$)", re.I)
CONDITION = re.compile(r"^CONDITION_([1-9]|1[0-6])$", re.I)


def audit(root: Path):
    if not root.is_dir():
        raise ValueError(f"目录不存在：{root}")
    by_condition = defaultdict(list)
    problems = []
    for folder in root.iterdir():
        match = CONDITION.match(folder.name)
        if not folder.is_dir() or match is None:
            continue
        condition = int(match.group(1))
        for path in folder.iterdir():
            if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg"}:
                continue
            device_match = DEVICE.match(path.stem)
            if device_match is None:
                problems.append(f"无法识别器件：{path.relative_to(root)}")
                continue
            device = f"C{device_match.group(1)}"
            try:
                with Image.open(path) as image:
                    image.verify()
                with Image.open(path) as image:
                    size = list(image.size)
                    mode = image.mode
            except (OSError, UnidentifiedImageError) as exc:
                problems.append(f"图像不可读：{path.relative_to(root)}：{exc}")
                continue
            by_condition[condition].append({
                "device": device,
                "path": path.relative_to(root).as_posix(),
                "bytes": path.stat().st_size,
                "size": size,
                "mode": mode,
            })

    expected = {f"C{i}" for i in range(1, 10)}
    conditions = {}
    for number in range(1, 17):
        records = by_condition.get(number, [])
        count = Counter(record["device"] for record in records)
        conditions[f"CONDITION_{number}"] = {
            "images": len(records),
            "devices": sorted(count),
            "missing_devices": sorted(expected - set(count)),
            "duplicate_devices": sorted(device for device, n in count.items() if n > 1),
            "image_sizes": dict(Counter(f"{r['size'][0]}x{r['size'][1]}" for r in records)),
        }
    first = set(conditions["CONDITION_1"]["devices"])
    third = set(conditions["CONDITION_3"]["devices"])
    return {
        "source": "MIM / doi:10.34810/DATA2758",
        "root": str(root.resolve()),
        "expected_condition_count": 16,
        "expected_devices_per_condition": 9,
        "condition_images": sum(len(v) for v in by_condition.values()),
        "condition_1_and_3_paired_devices": sorted(first & third),
        "complete": all(v["images"] == 9 and not v["missing_devices"] and not v["duplicate_devices"] for v in conditions.values()) and not problems,
        "conditions": conditions,
        "problems": problems,
        "first_stage_rule": "C1-C9 为物理器件；CONDITION_1 是明场基准，CONDITION_3 是相机噪声条件。同器件跨这两条件用于初步稳定性，不同器件在同一条件下用于区分性。",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = audit(args.root)
    except ValueError as exc:
        parser.exit(2, f"盘点失败：{exc}\n")
    output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("condition_images", "condition_1_and_3_paired_devices", "complete", "problems")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
