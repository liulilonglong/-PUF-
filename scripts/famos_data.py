"""Prepare FAMOS Camera 1 PNG archives and index matched samples by camera."""

import argparse
import csv
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROUNDS = ("A", "B", "C")
NAME = re.compile(r"(K[0-9]{4})([ABC])\.png")


def matched_images(root, camera="Camera1"):
    if camera not in ("Camera1", "Camera2"):
        raise ValueError(f"不支持的 FAMOS 相机：{camera}")
    rounds = {}
    for name in ROUNDS:
        folder = root / camera / f"Acquisition_{name}"
        if not folder.is_dir():
            raise ValueError(f"缺少 FAMOS 目录：{folder}")
        files = {}
        for path in sorted(folder.glob("*.png")):
            match = NAME.fullmatch(path.name)
            if not match or match[2] != name:
                raise ValueError(f"FAMOS 图像名称与轮次不符：{path}")
            files[match[1]] = path
        rounds[name] = files
    identities = set(rounds["A"])
    if not identities or any(set(rounds[name]) != identities for name in ROUNDS[1:]):
        raise ValueError(f"FAMOS {camera} 的 A/B/C 样本编号集合不一致或为空")
    return {identity: {name: rounds[name][identity] for name in ROUNDS} for identity in sorted(identities)}


def write_pair_index(path, pairs, camera, root):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("sample_id", "camera", *ROUNDS))
        for identity, paths in pairs.items():
            writer.writerow((identity, camera, *(paths[name].relative_to(root).as_posix() for name in ROUNDS)))


def prepare(root):
    camera = root / "Camera1"
    with TemporaryDirectory(dir=root, prefix=".famos-") as staging:
        work = Path(staging)
        for name in ROUNDS:
            archive_path = root / f"Camera1_{name}.zip"
            target = work / "Camera1" / f"Acquisition_{name}"
            target.mkdir(parents=True)
            with ZipFile(archive_path) as archive:
                seen = set()
                for item in archive.infolist():
                    if item.filename == f"{name}/" and item.is_dir():
                        continue
                    filename = item.filename.removeprefix(f"{name}/")
                    match = NAME.fullmatch(filename)
                    if not item.filename.startswith(f"{name}/") or not match or match[2] != name:
                        raise ValueError(f"压缩包含意外路径：{archive_path.name} / {item.filename}")
                    if filename in seen:
                        raise ValueError(f"压缩包含重复文件：{item.filename}")
                    seen.add(filename)
                    raw = archive.read(item)  # zipfile checks the member CRC.
                    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                        raise ValueError(f"文件缺少 PNG 标识：{item.filename}")
                    if camera.exists():
                        existing = camera / f"Acquisition_{name}" / filename
                        if not existing.is_file() or existing.read_bytes() != raw:
                            raise ValueError(f"已有解压文件与压缩包不符：{existing}")
                    (target / filename).write_bytes(raw)
        pairs = matched_images(work)
        expected = {f"K{i:04d}" for i in range(1, 5001)}
        if pairs.keys() != expected:
            raise ValueError("压缩包未覆盖官方样本编号 K0001–K5000")
        if camera.exists() and matched_images(root).keys() != pairs.keys():
            raise ValueError("已有解压目录含不同的样本编号")

        index = work / "pairs.csv"
        write_pair_index(index, pairs, "Camera1", work)
        if not camera.exists():
            (work / "Camera1").rename(camera)
        index.replace(root / "pairs.csv")
    return len(pairs)


def evaluation_partition(pairs):
    # Freeze the identity split before reading image content or computing distances.
    ranked = sorted(pairs, key=lambda identity: hashlib.sha256(f"famos-camera1-v1:{identity}".encode()).digest())
    cut = max(2, len(ranked) // 5)
    return set(ranked[:cut])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("data/famos"))
    args = parser.parse_args()
    count = prepare(args.directory)
    print(f"Camera 1：{count} 个完整 A/B/C 样本，{count * 3} 张 PNG。")
