import csv
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import numpy as np

from scripts.standardized_data import (DirectoryArchive, build_database, fiber_index_groups,
                                       kind, safe_path, validate)


def write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class StandardizedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'experiment_metadata.json').write_text(json.dumps({'dataset_doi': '10.34810/data2758'}), encoding='utf-8')
        (self.root / 'README.md').write_text('器件不是相机；条件不是轮次。', encoding='utf-8')
        self.rows = []
        for c in range(1, 17):
            for n in range(1, 10):
                relative = f'C{n}_{c}.jpg'
                payload = f'{c}/{n}'.encode()
                (self.root / relative).write_bytes(payload)
                self.rows.append({'output_relative_path': relative, 'entity_id': f'C{n}', 'condition_id': str(c),
                                  'image_role': 'main_experiment', 'sha256': hashlib.sha256(payload).hexdigest()})
        write_csv(self.root / 'file_mapping.csv', self.rows)

    def tearDown(self):
        self.temp.cleanup()

    def test_validation_and_repeat_database_generation(self):
        detected, files, records = validate(self.root)
        self.assertEqual(detected, 'mim')
        for _ in range(2):
            build_database(self.root, files, records)
        with closing(sqlite3.connect(self.root / 'labels.db')) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM records').fetchone()[0], 144)
            self.assertIn('不是轮次', conn.execute("SELECT value FROM metadata WHERE key='readme'").fetchone()[0])
        self.assertEqual(list(self.root.glob('.labels-*')), [])

    def test_tampered_file_rejected(self):
        (self.root / self.rows[0]['output_relative_path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '校验失败'):
            validate(self.root)
        self.assertFalse((self.root / 'labels.db').exists())

    def test_missing_combination_rejected(self):
        write_csv(self.root / 'file_mapping.csv', self.rows[:-1])
        with self.assertRaisesRegex(ValueError, '9 个器件'):
            validate(self.root)

    def test_duplicate_entity_condition_rejected(self):
        self.rows[1]['entity_id'] = self.rows[0]['entity_id']
        write_csv(self.root / 'file_mapping.csv', self.rows)
        with self.assertRaisesRegex(ValueError, '重复'):
            validate(self.root)

    def test_path_escape_rejected(self):
        with self.assertRaisesRegex(ValueError, '越界'):
            safe_path(self.root, '../outside.jpg')

    def test_virtual_archive_needs_no_original_archive(self):
        row = self.rows[0]
        row.update(source_zip='original.zip', source_member_path='old/name.jpg')
        write_csv(self.root / 'file_mapping.csv', [row])
        with DirectoryArchive(self.root, 'original.zip') as archive:
            self.assertEqual(archive.namelist(), ['old/name.jpg'])
            self.assertEqual(archive.read('old/name.jpg'), b'1/1')
        self.assertFalse((self.root / 'original.zip').exists())

    def test_unknown_doi_rejected(self):
        (self.root / 'experiment_metadata.json').write_text('{"dataset_doi":"unknown"}')
        with self.assertRaisesRegex(ValueError, 'DOI'):
            kind(self.root)

    def test_fiber_index_selects_declared_slices_and_checks_concentration(self):
        array = np.arange(2 * 20000 * 2).reshape(2, 20000, 2)
        rows = [{'original_mat_filename': 'SignaturesIntraUrine.mat', 'original_variable_name': 'SignaturesIntraUrine1',
                 'measurement_index': str(m), 'concentration_group_index': str(g), 'concentration_value': str(g)}
                for g in (1, 2) for m in (2, 1)]
        write_csv(self.root / 'signature_index.csv', rows)
        mat = {'SignaturesIntraUrine1': array, 'Concentration': np.array([[1., 2.]])}
        groups = fiber_index_groups(self.root, 'SignaturesIntraUrine', mat)
        np.testing.assert_array_equal(groups[0][1], array[:, :, 0])
        rows[0]['concentration_value'] = '99'
        write_csv(self.root / 'signature_index.csv', rows)
        with self.assertRaisesRegex(ValueError, '浓度'):
            fiber_index_groups(self.root, 'SignaturesIntraUrine', mat)


if __name__ == '__main__':
    unittest.main()
