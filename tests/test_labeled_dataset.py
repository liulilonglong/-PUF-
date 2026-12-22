"""Run with: python -m unittest discover -s tests -v (from Program)."""

import csv
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

import numpy as np
from PIL import Image

from scripts.extract_famos import image_fingerprint
from scripts.extract_labeled import fingerprint, run
from scripts.labeled_dataset import (DatasetValidationError, import_dataset, load_dataset,
                                    parse_labels, scan_dataset)


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "input"
        self.source.mkdir()
        self.destination = self.root / "output"

    def tearDown(self):
        self.temp.cleanup()

    def image(self, relative, seed=0, *, rgb=False):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        rng = np.random.default_rng(seed)
        values = rng.integers(0, 256, (40, 50, 3), dtype=np.uint8) if rgb else rng.integers(0, 65536, (128, 128), dtype=np.uint16)
        Image.fromarray(values).save(path)
        return path

    def dataset(self):
        for index in range(1, 5):
            for name in ("A", "B", "C"):
                self.image(f"K{index:04d}_Camera1_{name}.png", seed=index * 10 + ord(name))
        return import_dataset(scan_dataset(self.source), self.destination)

    def test_documented_filename_and_folder_formats(self):
        for relative in ["K0001_Camera1_A.png", "C1_A_K0001.png", "camera1_a_k0001.png",
                         "K0001/Camera1/A.png", "K0001/Camera1/A/拍摄.png",
                         "Camera1/Acquisition_A/K0001A.png"]:
            with self.subTest(relative=relative):
                self.assertEqual(parse_labels(Path(relative)), ("K0001", "Camera1", "A"))
        self.assertEqual(parse_labels(Path("PUF-01/Camera12/R10/photo.png")), ("PUF-01", "Camera12", "R10"))

    def test_mixed_formats_roundtrip_and_original_unchanged(self):
        paths = [self.image("K0001_Camera1_A.png"), self.image("K0001/Camera1/B.png", 1),
                 self.image("C2_A_K0001.png", 2), self.image("K0002/Camera1/A/原图.png", 3, rgb=True)]
        before = {path: path.read_bytes() for path in paths}
        scan = scan_dataset(self.source)
        target = import_dataset(scan, self.destination)
        rows = load_dataset(target, verify=True)
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({row["material_id"] for row in rows}), 2)
        with closing(sqlite3.connect(target / "labels.db")) as connection, connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM classes").fetchone()[0], 2)
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        with (target / "labels.csv").open(encoding="utf-8-sig", newline="") as handle:
            self.assertEqual(len(list(csv.DictReader(handle))), 4)
        for path, raw in before.items():
            self.assertEqual(path.read_bytes(), raw)
        for row in rows:
            self.assertEqual(hashlib.sha256((target / row["image_path"]).read_bytes()).hexdigest(), row["sha256"])

    def test_invalid_name_rejects_entire_batch(self):
        self.image("K0001_Camera1_A.png")
        self.image("随手拍001.png", 1)
        with self.assertRaises(DatasetValidationError) as raised:
            scan_dataset(self.source)
        self.assertEqual(raised.exception.issues[0].path, "随手拍001.png")
        self.assertFalse(self.destination.exists())

    def test_conflicting_filename_and_directory(self):
        self.image("K0001/Camera1/A/K0002_Camera1_A.png")
        with self.assertRaisesRegex(DatasetValidationError, "冲突"):
            scan_dataset(self.source)

    def test_duplicate_identity_camera_round_is_rejected(self):
        self.image("K0001_Camera1_A.png")
        self.image("k0001/Camera1/A.png", 4)
        with self.assertRaisesRegex(DatasetValidationError, "标注重复"):
            scan_dataset(self.source)

    def test_corrupt_and_unsupported_images_are_rejected(self):
        (self.source / "K0001_Camera1_A.png").write_bytes(b"not an image")
        self.image("K0001_Camera1_B.gif")
        with self.assertRaises(DatasetValidationError) as raised:
            scan_dataset(self.source)
        self.assertEqual(len(raised.exception.issues), 2)

    def test_image_with_wrong_extension_is_not_silently_ignored(self):
        self.image("K0001_Camera1_A.png")
        path = self.image("K0001_Camera1_B.png", 1)
        path.rename(path.with_suffix(".txt"))
        (self.source / "说明.txt").write_text("这些是同一挑战下的重复拍摄", encoding="utf-8")
        with self.assertRaisesRegex(DatasetValidationError, "扩展名不符合规范"):
            scan_dataset(self.source)

    def test_unreadable_directory_is_not_silently_skipped(self):
        def inaccessible(root, *, followlinks, onerror):
            onerror(PermissionError(13, "Access denied", str(root / "blocked")))
            return iter([])
        with patch("os.walk", side_effect=inaccessible):
            with self.assertRaisesRegex(DatasetValidationError, "目录无法读取"):
                scan_dataset(self.source)

    def test_multipage_tiff_and_transparency_are_rejected(self):
        image = Image.new("L", (32, 32))
        image.save(self.source / "K1_Camera1_A.tif", save_all=True, append_images=[image])
        Image.new("RGBA", (32, 32), (1, 2, 3, 0)).save(self.source / "K2_Camera1_A.png")
        with self.assertRaises(DatasetValidationError) as raised:
            scan_dataset(self.source)
        self.assertEqual(len(raised.exception.issues), 2)

    def test_changed_or_added_file_after_preview_rejects_import(self):
        self.image("K0001_Camera1_A.png")
        scan = scan_dataset(self.source)
        self.image("K0002_Camera1_A.png", 2)
        with self.assertRaisesRegex(ValueError, "发生变化"):
            import_dataset(scan, self.destination)
        self.assertFalse(self.destination.exists())

    def test_copy_failure_rolls_back_all_generated_files(self):
        self.image("K0001_Camera1_A.png")
        scan = scan_dataset(self.source)
        with patch("scripts.labeled_dataset.shutil.copyfile", side_effect=OSError("disk failure")):
            with self.assertRaisesRegex(OSError, "disk failure"):
                import_dataset(scan, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_import_never_overwrites_existing_dataset(self):
        self.image("K0001_Camera1_A.png")
        scan = scan_dataset(self.source)
        first = import_dataset(scan, self.destination)
        second = import_dataset(scan, self.destination)
        self.assertNotEqual(first, second)
        self.assertEqual(len(load_dataset(first, verify=True)), 1)

    def test_database_path_escape_and_image_change_rejected(self):
        target = self.dataset()
        rows = load_dataset(target)
        image = target / rows[0]["image_path"]
        image.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            load_dataset(target, verify=True)
        with closing(sqlite3.connect(target / "labels.db")) as connection, connection:
            connection.execute("UPDATE images SET image_path='../outside.png' WHERE sample_index=1")
        with self.assertRaisesRegex(ValueError, "路径越界"):
            load_dataset(target)

    def test_fingerprint_matches_existing_famos_on_uint16(self):
        path = self.image("K0001_Camera1_A.png", 123)
        np.testing.assert_array_equal(fingerprint(path), image_fingerprint(path.read_bytes()))

    def test_full_detection_counts_and_threshold_are_identity_disjoint(self):
        target = self.dataset()
        output = self.root / "results"
        summary = run(target, output)
        protocol = summary["quality"]["protocol"]
        self.assertEqual((summary["image_count"], summary["development_count"], summary["evaluation_count"]), (12, 2, 2))
        self.assertEqual(protocol["intra_hd"]["n"], 6)
        self.assertEqual(protocol["inter_hd"]["n"], 1)
        self.assertEqual(protocol["far"]["trials"], 4)
        self.assertEqual(protocol["frr"]["trials"], 4)
        self.assertIsNone(protocol["enib"]["value"])
        with (output / "fingerprints.csv").open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        partitions = {name: {row["sample_id"] for row in rows if row["partition"] == name}
                      for name in ("development", "evaluation")}
        self.assertFalse(partitions["development"] & partitions["evaluation"])
        self.assertTrue(all(len(row["bitstream"]) == 256 for row in rows))
        with (output / "distance_histogram.csv").open(encoding="utf-8-sig", newline="") as handle:
            histogram = list(csv.DictReader(handle))
        cutoff = summary["threshold_bit_errors"]
        self.assertEqual(sum(int(row["impostor"]) for row in histogram[:cutoff + 1]), protocol["far"]["errors"])
        self.assertEqual(sum(int(row["genuine"]) for row in histogram[cutoff + 1:]), protocol["frr"]["errors"])
        self.assertTrue((output / "report.md").is_file())

    def test_incomplete_acquisitions_do_not_get_silently_dropped(self):
        target = self.dataset()
        with closing(sqlite3.connect(target / "labels.db")) as connection, connection:
            connection.execute('DELETE FROM images WHERE material_id="K0001" AND round="C"')
        with self.assertRaisesRegex(ValueError, "不完整"):
            run(target, self.root / "results")
        self.assertFalse((self.root / "results").exists())


if __name__ == "__main__":
    unittest.main()
