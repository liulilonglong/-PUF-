"""盘点 FAMOS 原始图像目录或 ZIP，不修改输入文件。"""

from __future__ import annotations

import argparse
import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath


IMAGE_EXTENSIONS = {".png", ".bmp", ".tif", ".tiff"}
CAMERA = re.compile(r"^(?:camera|cam)[ _-]?([12])$", re.I)
ACQUISITION = re.compile(r"^(?:acquisition|acq)[ _-]?([abc])$", re.I)
ARCHIVE = re.compile(r"^Camera([12])_([ABC])\.zip$", re.I)
FAMOS_NAME = re.compile(r"(K[0-9]{4})([ABC])$", re.I)


def file_names(root: Path):
    if root.is_dir():
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                yield path.relative_to(root).as_posix()
    elif root.is_file() and root.suffix.lower() == ".zip":
        with zipfile.ZipFile(root) as archive:
            for name in archive.namelist():
                if not name.endswith("/") and PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS:
                    yield name
    else:
        raise ValueError("输入必须是现有目录或 ZIP 文件")


def parse_name(name: str, archive_round=None):
    parts = PurePosixPath(name).parts
    camera = next((m.group(1) for part in parts[:-1] if (m := CAMERA.match(part))), None)
    acquisition = next((m.group(1).upper() for part in parts[:-1] if (m := ACQUISITION.match(part))), None)
    if archive_round:
        camera, acquisition = archive_round
        if not parts[:-1] or parts[0].upper() != acquisition:
            return None
    if camera is None or acquisition is None:
        return None
    stem = PurePosixPath(name).stem
    match = FAMOS_NAME.fullmatch(stem)
    if match and match[2].upper() != acquisition:
        return None
    return camera, acquisition, match[1].upper() if match else stem


def audit(root: Path):
    groups = defaultdict(lambda: defaultdict(list))
    unrecognized = []
    total = 0
    archive = ARCHIVE.fullmatch(root.name) if root.is_file() else None
    archive_round = (archive[1], archive[2].upper()) if archive else None
    for name in file_names(root):
        total += 1
        parsed = parse_name(name, archive_round)
        if parsed is None:
            unrecognized.append(name)
            continue
        camera, acquisition, entity = parsed
        groups[camera][entity].append((acquisition, name))

    by_camera = {}
    for camera, entities in sorted(groups.items()):
        acquisition_counts = Counter()
        repeat_counts = Counter()
        duplicate_ids = []
        incomplete = []
        for entity, records in entities.items():
            rounds = Counter(acquisition for acquisition, _ in records)
            acquisition_counts.update(rounds)
            repeat_counts[len(rounds)] += 1
            if any(count > 1 for count in rounds.values()):
                duplicate_ids.append(entity)
            if set(rounds) != {"A", "B", "C"}:
                incomplete.append(entity)
        by_camera[f"Camera{camera}"] = {
            "unique_entities": len(entities),
            "images_by_acquisition": dict(sorted(acquisition_counts.items())),
            "entities_with_at_least_two_rounds": sum(n for rounds, n in repeat_counts.items() if rounds >= 2),
            "entities_with_A_B_C": repeat_counts[3],
            "incomplete_entity_examples": sorted(incomplete)[:10],
            "duplicate_entity_round_examples": sorted(duplicate_ids)[:10],
        }

    camera_sets = {camera: set(entities) for camera, entities in groups.items()}
    result = {
        "input": str(root.resolve()),
        "image_files": total,
        "recognized_images": total - len(unrecognized),
        "unrecognized_count": len(unrecognized),
        "unrecognized_examples": unrecognized[:10],
        "by_camera": by_camera,
        "entities_in_both_cameras": len(camera_sets.get("1", set()) & camera_sets.get("2", set())),
        "grouping_rule": "同一相机下，K0001A/B/C 的样本 ID 均为 K0001；跨相机分别盘点。",
        "warning": "此脚本仅验证命名和覆盖，不计算 PUF 性能。",
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="FAMOS 图像根目录或 ZIP 文件")
    parser.add_argument("--output", type=Path, help="可选：保存 JSON 盘点结果")
    args = parser.parse_args()
    try:
        result = audit(args.path)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        parser.exit(2, f"盘点失败：{exc}\n")
    output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
