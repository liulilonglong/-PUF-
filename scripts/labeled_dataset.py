"""Strict, local image-set import: declared identity/camera/round -> SQLite snapshot."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
OTHER_IMAGE_EXTENSIONS = {".gif", ".webp", ".heic", ".heif", ".avif", ".svg", ".ico", ".raw", ".dng"}
IDENTITY = r"[A-Za-z][A-Za-z0-9-]{0,63}"
CAMERA = r"(?:Camera|C)([1-9][0-9]*)"
ROUND = r"(?:[A-Z]|R[1-9][0-9]*)"
NAME_PATTERNS = (
    re.compile(rf"(?P<identity>{IDENTITY})_(?P<camera>{CAMERA})_(?P<round>{ROUND})", re.I),
    re.compile(rf"(?P<camera>{CAMERA})_(?P<round>{ROUND})_(?P<identity>{IDENTITY})", re.I),
)
RULES_TEXT = (
    "实物编号：英文字母开头，后接字母、数字或短横线，例如 K0001、PUF-01；不区分大小写。\n"
    "相机：Camera1、Camera2…（也支持 C1、C2…）。轮次：A～Z 或 R1、R2…；数字不能有前导零。\n\n"
    "命名法：K0001_Camera1_A.png，或 C1_A_K0001.png。\n"
    "文件夹法：K0001/Camera1/A.png，或 K0001/Camera1/A/任意文件名.png。\n"
    "兼容原始 FAMOS：Camera1/Acquisition_A/K0001A.png。\n\n"
    "支持 PNG、JPG/JPEG、BMP、单页 TIF/TIFF；灰度或 RGB/RGBA 图。透明像素、多页图不接收。\n"
    "同一批可混用上述格式；命名和目录均含标签时必须一致。每个“实物＋相机＋轮次”只能有一张图。\n"
    "整批检查通过才导入；不合规图片不跳过。说明文档等非图片文件忽略，链接文件/目录拒绝。\n"
    "检测时选一台相机；至少 4 个实物，各实物具备相同的至少 2 轮拍摄。数据较少仍可先整理入库。\n"
    "轮次应表示同一实物、同一挑战的重复拍摄；不同挑战请分成不同数据集。"
)


@dataclass
class ValidationIssue:
    path: str
    reason: str


class DatasetValidationError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        lines = [f"{item.path}：{item.reason}" for item in issues[:12]]
        if len(issues) > 12:
            lines.append(f"另有 {len(issues) - 12} 项，请在导入窗口查看完整清单。")
        super().__init__("整批拒绝导入：\n" + "\n".join(lines))


@dataclass
class DatasetScan:
    source: Path
    rows: list[dict]
    ignored: int
    warnings: list[str]

    @property
    def identities(self):
        return sorted({row["material_id"] for row in self.rows})

    @property
    def cameras(self):
        return sorted({row["camera"] for row in self.rows}, key=camera_sort_key)


def camera_sort_key(value):
    return int(value.removeprefix("Camera"))


def round_sort_key(value):
    return (1, int(value[1:])) if value.startswith("R") and len(value) > 1 else (0, value)


def _camera(value):
    match = re.fullmatch(CAMERA, value, re.I)
    return f"Camera{int(match[1])}" if match else None


def _round(value):
    return value.upper() if re.fullmatch(ROUND, value, re.I) else None


def _filename(stem):
    for pattern in NAME_PATTERNS:
        match = pattern.fullmatch(stem)
        if match:
            return match["identity"].upper(), _camera(match["camera"]), match["round"].upper()
    return None


def parse_labels(relative: Path):
    """No guessed identities: accept only the documented, unambiguous layouts."""
    by_name = _filename(relative.stem)
    parts = relative.parts
    by_folder = None
    if len(parts) in (3, 4) and re.fullmatch(IDENTITY, parts[0], re.I) and _camera(parts[1]):
        acquisition = _round(Path(parts[2]).stem if len(parts) == 3 else parts[2])
        if acquisition:
            by_folder = parts[0].upper(), _camera(parts[1]), acquisition
    # The official FAMOS tree encodes the identity and round together in the leaf name.
    if len(parts) == 3 and _camera(parts[0]):
        folder_round = re.fullmatch(rf"Acquisition_({ROUND})", parts[1], re.I)
        if folder_round:
            acquisition = folder_round[1].upper()
            if by_name:
                by_folder = by_name[0], _camera(parts[0]), acquisition
            elif relative.stem.upper().endswith(acquisition):
                identity = relative.stem[:-len(acquisition)]
                if re.fullmatch(IDENTITY, identity, re.I):
                    by_folder = identity.upper(), _camera(parts[0]), acquisition
    if by_name and by_folder and by_name != by_folder:
        raise ValueError("文件名与文件夹标注冲突，请统一实物、相机和轮次")
    labels = by_name or by_folder
    if labels is None:
        raise ValueError("无法识别标注；请使用 K0001_Camera1_A.png 或 K0001/Camera1/A.png")
    return labels


def image_metadata(path):
    with Image.open(path) as image:
        if getattr(image, "n_frames", 1) != 1:
            raise ValueError("多页或动态图像不能当作一张采集图，请先拆成单张并分别标注")
        if image.mode not in ("L", "RGB", "RGBA", "I", "I;16", "I;16L", "I;16B"):
            raise ValueError(f"不支持图像模式 {image.mode}，请提供灰度或 RGB 图像")
        image.load()
        if min(image.size) < 16:
            raise ValueError("图像宽、高均需至少 16 像素")
        if image.mode == "RGBA" and image.getextrema()[3] != (255, 255):
            raise ValueError("图像含透明像素，请先明确背景再导入")
        if image.mode == "I" and not (0 <= image.getextrema()[0] <= image.getextrema()[1] <= 65535):
            raise ValueError("仅支持 8 位或 16 位整数强度图像")
        return {"width": image.width, "height": image.height,
                "bit_depth": 16 if image.mode.startswith("I") else 8, "image_mode": image.mode}


def scan_dataset(source, progress=None):
    source = Path(source).resolve()
    if not source.is_dir():
        raise ValueError("请选择存在的图片目录")
    issues, rows, warnings, seen = [], [], [], {}
    ignored = 0
    # Do not traverse symlinks/junctions, including Windows directory junctions.
    import os
    def traversal_error(exc):
        issues.append(ValidationIssue(str(exc.filename or source), f"目录无法读取：{exc}"))

    for current, directories, files in os.walk(source, followlinks=False, onerror=traversal_error):
        for name in list(directories):
            child = Path(current) / name
            if child.is_symlink() or getattr(child, "is_junction", lambda: False)():
                issues.append(ValidationIssue(child.relative_to(source).as_posix(), "链接目录不接收"))
                directories.remove(name)
        for name in sorted(files):
            path = Path(current) / name
            relative = path.relative_to(source)
            if path.is_symlink():
                issues.append(ValidationIssue(relative.as_posix(), "链接文件不接收"))
                continue
            extension = path.suffix.lower()
            if extension not in IMAGE_EXTENSIONS:
                if extension in OTHER_IMAGE_EXTENSIONS:
                    issues.append(ValidationIssue(relative.as_posix(), "不支持此图片格式，请先转换为 PNG/JPG/BMP/TIFF"))
                else:
                    # An image renamed to .txt (or lacking an extension) must not bypass validation.
                    try:
                        with Image.open(path):
                            pass
                    except (OSError, ValueError):
                        ignored += 1
                    except Image.DecompressionBombError as exc:
                        issues.append(ValidationIssue(relative.as_posix(), str(exc)))
                    else:
                        issues.append(ValidationIssue(relative.as_posix(), "这是图片，但扩展名不符合规范，请使用真实的 PNG/JPG/BMP/TIFF 扩展名"))
                continue
            try:
                identity, camera, acquisition = parse_labels(relative)
                metadata = image_metadata(path)
                key = identity, camera, acquisition
                if key in seen:
                    raise ValueError(f"标注重复，与 {seen[key]} 占用同一“实物＋相机＋轮次”")
                seen[key] = relative.as_posix()
                rows.append({"material_id": identity, "camera": camera, "round": acquisition,
                             "source_path": relative.as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                             **metadata})
            except (ValueError, OSError, Image.DecompressionBombError) as exc:
                issues.append(ValidationIssue(relative.as_posix(), str(exc)))
            if progress:
                progress(len(rows), 0, f"已检查 {len(rows)} 张合规图像…")
    if not rows and not issues:
        issues.append(ValidationIssue("所选目录", "没有找到支持的图片"))
    if issues:
        raise DatasetValidationError(issues)
    rows.sort(key=lambda row: (row["material_id"], camera_sort_key(row["camera"]), round_sort_key(row["round"])))
    repeats = Counter(row["sha256"] for row in rows)
    duplicate_groups = sum(count > 1 for count in repeats.values())
    if duplicate_groups:
        warnings.append(f"有 {duplicate_groups} 组图片文件内容完全相同；已保留不同标签，请核实是否误复制，不能据此证明独立重复拍摄。")
    return DatasetScan(source, rows, ignored, warnings)


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def import_dataset(scan, destination_root, progress=None):
    """Recheck, copy byte-for-byte, commit the entire new dataset by directory rename."""
    fresh = scan_dataset(scan.source)
    if fresh.rows != scan.rows:
        raise ValueError("预览后图片或标注发生变化，请重新检查，再确认导入")
    destination_root = Path(destination_root).resolve()
    # Avoid recursively importing a dataset into its own input tree.
    if destination_root == scan.source or scan.source in destination_root.parents:
        raise ValueError("输出目录不能位于所选图片目录内部，请选择更具体的图片文件夹")
    destination_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
    target = destination_root / f"dataset_{stamp}_{uuid.uuid4().hex[:8]}"
    staging = Path(tempfile.mkdtemp(prefix=".import-", dir=destination_root))
    if staging.resolve().parent != destination_root or target.resolve().parent != destination_root:
        raise ValueError("导入临时目录或目标目录超出预定输出位置")
    try:
        (staging / "images").mkdir()
        classes = [{"class_id": index, "class_name": identity} for index, identity in enumerate(scan.identities, 1)]
        class_ids = {row["class_name"]: row["class_id"] for row in classes}
        records = []
        for index, row in enumerate(fresh.rows, 1):
            source_path = fresh.source / row["source_path"]
            filename = f"{row['material_id']}_{row['camera']}_{row['round']}{source_path.suffix.lower()}"
            relative = f"images/{filename}"
            shutil.copyfile(source_path, staging / relative)
            if hashlib.sha256((staging / relative).read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError(f"复制时原图发生变化：{row['source_path']}；已取消整批导入")
            records.append({"sample_index": index, "image_path": relative, "file_name": filename,
                            "class_id": class_ids[row["material_id"]], "class_name": row["material_id"],
                            "material_id": row["material_id"], "camera_id": camera_sort_key(row["camera"]),
                            "camera": row["camera"], "round": row["round"],
                            "domain": f"C{camera_sort_key(row['camera'])}_{row['round']}",
                            "label": f"{row['material_id']}_{row['camera']}_{row['round']}",
                            **{key: row[key] for key in ("source_path", "sha256", "width", "height", "bit_depth", "image_mode")}})
            if progress:
                progress(index, len(fresh.rows), f"正在保存 {index}/{len(fresh.rows)} 张图片…")
        _write_csv(staging / "labels.csv", records)
        _write_csv(staging / "label_map.csv", classes)
        connection = sqlite3.connect(staging / "labels.db")
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.executescript("""
                CREATE TABLE classes(class_id INTEGER PRIMARY KEY, class_name TEXT NOT NULL UNIQUE);
                CREATE TABLE images(
                    sample_index INTEGER PRIMARY KEY, image_path TEXT NOT NULL UNIQUE, file_name TEXT NOT NULL,
                    class_id INTEGER NOT NULL REFERENCES classes(class_id), class_name TEXT NOT NULL,
                    material_id TEXT NOT NULL, camera_id INTEGER NOT NULL, camera TEXT NOT NULL,
                    round TEXT NOT NULL, domain TEXT NOT NULL, label TEXT NOT NULL UNIQUE,
                    source_path TEXT NOT NULL, sha256 TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
                    bit_depth INTEGER NOT NULL, image_mode TEXT NOT NULL,
                    UNIQUE(material_id, camera, round));
                CREATE INDEX idx_images_domain ON images(camera, round);
                CREATE INDEX idx_images_hash ON images(sha256);
                CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            connection.executemany("INSERT INTO classes VALUES(:class_id, :class_name)", classes)
            columns = list(records[0])
            connection.executemany(f"INSERT INTO images VALUES({','.join(':'+column for column in columns)})", records)
            metadata = {"schema_version": "1.0", "source_root": str(fresh.source), "image_count": len(records),
                        "identity_count": len(classes), "cameras": fresh.cameras, "ignored_files": fresh.ignored,
                        "warnings": fresh.warnings, "created_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
                        "label_origin": "用户文件名或目录声明，非图像模型推断"}
            connection.executemany("INSERT INTO metadata VALUES(?, ?)",
                                   [(key, json.dumps(value, ensure_ascii=False)) for key, value in metadata.items()])
            connection.commit()
        finally:
            connection.close()
        (staging / "manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (staging / "导入说明.txt").write_text(
            "此目录是一次独立导入的完整副本。labels.db 和 labels.csv 记录标签，images 保存原始像素文件。\n"
            "原文件未修改。身份来自您声明的命名或目录，不是软件判定的真伪或材料类别。\n"
            "检测时在“自定义图片集”中选此目录，再选择相机。\n\n" + RULES_TEXT + "\n", encoding="utf-8")
        staging.rename(target)
        return target
    except BaseException:
        resolved_staging = staging.resolve()
        if resolved_staging.parent != destination_root or not resolved_staging.name.startswith(".import-"):
            raise RuntimeError("临时目录位置发生变化，已停止自动清理")
        shutil.rmtree(resolved_staging)
        raise


def load_dataset(root, *, verify=False, progress=None):
    """Read a supported label DB without modifying it; resolve images relative to the DB."""
    root = Path(root).resolve()
    database = root / "labels.db"
    if not database.is_file():
        raise ValueError("目录中没有 labels.db，请先点击“导入图片集…”完成整理")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        try:
            rows = [dict(row) for row in connection.execute(
                'SELECT material_id,camera,"round",image_path,sha256 FROM images')]
        except sqlite3.Error as exc:
            raise ValueError("labels.db 缺少图片标注字段，请重新导入图片集") from exc
    if not rows:
        raise ValueError("labels.db 没有图片记录")
    seen = set()
    for i, row in enumerate(rows, 1):
        if not re.fullmatch(IDENTITY, row["material_id"], re.I) or not _camera(row["camera"]) or not _round(row["round"]):
            raise ValueError("数据库中包含不符合规范的身份、相机或轮次")
        row["material_id"] = row["material_id"].upper()
        row["camera"] = _camera(row["camera"])
        row["round"] = row["round"].upper()
        key = row["material_id"], row["camera"], row["round"]
        if key in seen:
            raise ValueError(f"数据库中有重复标注：{key}")
        seen.add(key)
        path = (root / row["image_path"]).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError(f"图片缺失或路径越界：{row['image_path']}")
        if verify:
            if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError(f"图片已被修改，校验失败：{row['image_path']}；请重新导入")
            image_metadata(path)
        if progress:
            progress(i, len(rows), f"正在核对已导入图片 {i}/{len(rows)}…")
    return rows
