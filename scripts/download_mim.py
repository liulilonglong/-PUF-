"""从 CORA Dataverse 下载 MIM 光学 PUF 原始数据并校验 MD5。"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


DOI = "doi:10.34810/DATA2758"
API = "https://dataverse.csuc.cat/api"


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


def download_one(item: dict, root: Path):
    source = item["dataFile"]
    target = root / item.get("directoryLabel", "") / item["label"]
    target.parent.mkdir(parents=True, exist_ok=True)
    expected = source.get("md5") or source.get("checksum", {}).get("value")
    if target.exists() and expected:
        if hashlib.md5(target.read_bytes()).hexdigest().lower() == expected.lower():
            return item["label"], "cached"
    tmp = target.with_name(target.name + ".part")
    digest = hashlib.md5()
    try:
        with urllib.request.urlopen(f"{API}/access/datafile/{source['id']}", timeout=60) as response, tmp.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
        if expected and digest.hexdigest().lower() != expected.lower():
            raise ValueError(f"MD5 不匹配: {target}")
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return item["label"], "downloaded"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/mim_data2758"))
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.workers <= 4:
        parser.error("workers 必须在 1 到 4 之间")

    record = get_json(f"{API}/datasets/:persistentId/?persistentId={DOI}")["data"]
    version = record["latestVersion"]
    license_info = version.get("license", {})
    if license_info.get("rightsIdentifier") != "CC0-1.0":
        parser.exit(2, f"数据集许可已改变：{license_info}\n")

    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    failures = []
    counts = {"downloaded": 0, "cached": 0}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = {pool.submit(download_one, item, root): item for item in version["files"]}
        for future in as_completed(jobs):
            try:
                _, status = future.result()
                counts[status] += 1
            except Exception as exc:
                failures.append({"file": jobs[future]["label"], "error": str(exc)})

    manifest = {
        "dataset_doi": DOI,
        "source_api": f"{API}/datasets/:persistentId/?persistentId={DOI}",
        "license": license_info,
        "dataset_version": version.get("versionNumber"),
        "files_expected": len(version["files"]),
        "files_downloaded": counts["downloaded"],
        "files_cached": counts["cached"],
        "failures": failures,
        "files": [
            {
                "path": str(Path(item.get("directoryLabel", "")) / item["label"]),
                "id": item["dataFile"]["id"],
                "bytes": item["dataFile"]["filesize"],
                "md5": item["dataFile"].get("md5"),
            }
            for item in version["files"]
        ],
    }
    (root / "download_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: manifest[key] for key in ("files_expected", "files_downloaded", "files_cached", "failures")}, ensure_ascii=False))
    if failures:
        parser.exit(1, "部分文件下载失败；重运行可继续。\n")


if __name__ == "__main__":
    main()
