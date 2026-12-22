"""Read standardized packages locally, validate indexes, and build a label database."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import tempfile
import re
from pathlib import Path

KINDS = {'10.34810/data2758': 'mim', '10.5281/zenodo.8377156': 'zenodo_hyper',
         '10.5281/zenodo.18540135': 'zenodo_fiber'}


def read_csv(root, name):
    with (Path(root) / name).open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def metadata(root):
    path = Path(root) / 'experiment_metadata.json'
    if not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    return doc


def kind(root):
    doc = metadata(root)
    if doc is None:
        return None
    doi = str(doc.get('dataset_doi', '')).lower().removeprefix('https://doi.org/').removeprefix('doi:')
    if doi not in KINDS:
        raise ValueError('不支持此规范化数据集 DOI，请选择 MIM、Hyper 或 Fiber 数据目录')
    return KINDS[doi]


def safe_path(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not relative or Path(relative).is_absolute() or root not in path.parents or not path.is_file():
        raise ValueError(f'索引中的文件缺失或路径越界：{relative}')
    return path


class DirectoryArchive:
    """ZIP-like read interface backed solely by indexed local files, never original ZIPs."""
    def __init__(self, root, archive):
        self.root = Path(root)
        self.files = {}
        for row in read_csv(root, 'file_mapping.csv'):
            if row.get('source_zip') == archive:
                member = row['source_member_path']
                if member in self.files:
                    raise ValueError(f'原包成员重复：{member}')
                self.files[member] = row['output_relative_path']
        if not self.files:
            raise ValueError(f'文件映射中没有 {archive} 的记录')

    def namelist(self):
        return list(self.files)

    def read(self, name):
        return safe_path(self.root, self.files[name]).read_bytes()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def open_archive(root, archive):
    if (Path(root) / 'experiment_metadata.json').is_file():
        return DirectoryArchive(root, archive)
    from zipfile import ZipFile
    return ZipFile(Path(root) / archive)


def mim_paths(root):
    result = {}
    for row in read_csv(root, 'file_mapping.csv'):
        if row['image_role'] != 'main_experiment':
            continue
        key = int(row['condition_id']), row['entity_id']
        if key in result:
            raise ValueError(f'MIM 器件与条件重复：{key}')
        result[key] = safe_path(root, row['output_relative_path'])
    if set(result) != {(c, f'C{i}') for c in range(1, 17) for i in range(1, 10)}:
        raise ValueError('MIM 主实验索引必须包含 9 个器件×16 个条件，不能缺失或重复')
    return result


def fiber_index_groups(root, stem, mat):
    """Select actual matrix slices from the signature index, never eval its slice_expr."""
    import numpy as np
    rows = [r for r in read_csv(root, 'signature_index.csv') if r['original_mat_filename'] == stem + '.mat']
    groups = {}
    for row in rows:
        array = mat[row['original_variable_name']]
        if array.ndim == 2:
            label, number = '作者 Inter', int(row['signature_column_index'])
            trace = array[:, number - 1]
        else:
            number, g = int(row['measurement_index']), int(row['concentration_group_index']) - 1
            axes = ('Concentration_LCN1', 'Concentration_VEGF') if stem.startswith('SignaturesIntraTears') else ('Concentration',)
            values = [float(np.asarray(mat[axis]).ravel()[g]) for axis in axes]
            declared = [row['concentration_value']]
            if len(axes) == 2:
                declared.append(row['concentration_value_second'])
            if not all(np.isclose(float(text), value, rtol=1e-9, atol=0) for text, value in zip(declared, values)):
                raise ValueError('Fiber 索引浓度与 MAT 浓度数组不一致')
            label = '/'.join(f'{v:.6g}' for v in values)
            if len(axes) == 2:
                label = 'LCN1/VEGF ' + label
            trace = array[number - 1, :, g]
        groups.setdefault(label, []).append((number, trace))
    if not groups:
        raise ValueError(f'签名索引缺少 {stem}')
    return [(label, np.stack([trace for _, trace in sorted(items, key=lambda item: item[0])]))
            for label, items in groups.items()]


def validate(root, progress=None):
    root = Path(root)
    dataset_kind = kind(root)
    if dataset_kind is None:
        raise ValueError('目录缺少 experiment_metadata.json')
    files = read_csv(root, 'file_mapping.csv')
    seen = set()
    for i, row in enumerate(files, 1):
        relative = row['output_relative_path']
        key = relative.casefold()
        if key in seen:
            raise ValueError(f'文件映射路径重复：{relative}')
        seen.add(key)
        path = safe_path(root, relative)
        if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError(f'文件校验失败：{relative}；请核对规范化数据包')
        if progress and (i % 25 == 0 or i == len(files)):
            progress(i, len(files), f'正在核对规范化文件 {i}/{len(files)}…')
    if dataset_kind == 'mim':
        mim_paths(root)
        records = files
    elif dataset_kind == 'zenodo_hyper':
        records = read_csv(root, 'response_index.csv')
        patterns = read_csv(root, 'pattern_index.csv')
        keys = [(int(r['level_id']), int(r['response_number_original'])) for r in records]
        if len(records) != 1000 or len(set(keys)) != 1000:
            raise ValueError('Hyper 响应索引需有 1000 个唯一的级别/响应组合')
        mapped = {r['output_relative_path']: r for r in files}
        pattern_ids = set()
        for row in patterns:
            number = int(row['original_number'])
            token = f"{'P' if row['role'] == 'probe' else 'W'}{number:03d}"
            if token in pattern_ids:
                raise ValueError('Hyper 图案索引编号重复')
            pattern_ids.add(token)
        if sum(r['role'] == 'probe' for r in patterns) != 100 or len(patterns) != 110:
            raise ValueError('Hyper 需有 100 个探测挑战与 10 个变换图案')
        for row in records + patterns:
            actual = mapped.get(row['output_relative_path'])
            if actual is None or actual['sha256'] != row['sha256'] or actual['source_member_path'] != row['source_member_path']:
                raise ValueError('Hyper 标签索引与文件清单不一致')
            for field in ('probe_id', 'transform_pattern_id'):
                if row.get(field) and row[field] not in pattern_ids:
                    raise ValueError(f'Hyper 引用不存在的图案：{row[field]}')
        for row in records:
            match = re.fullmatch(r'Responses for multi-level HPUF/level(\d+)/resp_(\d+)\.tif', row['source_member_path'])
            if match is None or (int(match[1]), int(match[2])) != (int(row['level_id']), int(row['response_number_original'])):
                raise ValueError('Hyper 索引级别/编号与原成员不一致')
        if {r['output_relative_path'] for r in records + patterns} != set(mapped):
            raise ValueError('Hyper 索引没有完整覆盖文件清单')
    else:
        from scipy.io import loadmat
        import numpy as np
        records = read_csv(root, 'signature_index.csv')
        mapped = {r['output_relative_path'] for r in files}
        matrices, documents, slices = {}, {}, set()
        for row in records:
            relative, variable = row['output_mat_relative_path'], row['original_variable_name']
            if relative not in mapped:
                raise ValueError('Fiber 签名索引引用了未登记的 MAT')
            key = relative, variable
            if key not in matrices:
                documents[key] = loadmat(safe_path(root, relative), variable_names=[variable, 'Concentration', 'Concentration_LCN1', 'Concentration_VEGF'])
                matrices[key] = documents[key][variable]
            matrix = matrices[key]
            if tuple(int(n) for n in row['original_matrix_shape'].split('x')) != matrix.shape:
                raise ValueError('Fiber 声明的矩阵形状与实际文件不一致')
            if matrix.ndim == 2:
                index = int(row['signature_column_index']) - 1
                if matrix.shape[0] != 20000 or not 0 <= index < matrix.shape[1]:
                    raise ValueError('Fiber 列索引越界或签名长度错误')
                slice_key = (*key, index)
                trace = matrix[:, index]
            else:
                m, g = int(row['measurement_index']) - 1, int(row['concentration_group_index']) - 1
                if matrix.ndim != 3 or matrix.shape[1] != 20000 or not 0 <= m < matrix.shape[0] or not 0 <= g < matrix.shape[2]:
                    raise ValueError('Fiber 测量或浓度索引越界')
                slice_key = (*key, m, g)
                trace = matrix[m, :, g]
            if slice_key in slices or not np.isfinite(trace).all():
                raise ValueError('Fiber 签名切片重复或包含非有限数值')
            slices.add(slice_key)
        expected = sum(a.shape[1] if a.ndim == 2 else a.shape[0] * a.shape[2] for a in matrices.values())
        if len(records) != 603 or len(slices) != expected or len(matrices) != 11:
            raise ValueError('Fiber 11 个 MAT 的 603 条签名索引不完整')
        for key, document in documents.items():
            source_names = {r['original_mat_filename'] for r in records if (r['output_mat_relative_path'], r['original_variable_name']) == key}
            if len(source_names) != 1:
                raise ValueError('同一 MAT 的原文件标签冲突')
            fiber_index_groups(root, Path(next(iter(source_names))).stem, document)
        raw_rows = read_csv(root, 'raw_index.csv')
        raw_paths = [r['output_relative_path'] for r in raw_rows]
        if len(raw_rows) != 281 or len(set(raw_paths)) != 281 or not set(raw_paths) <= mapped:
            raise ValueError('Fiber Raw 索引缺失、重复或引用未登记文件')
    ids = [r.get('record_id', r.get('output_relative_path')) for r in records]
    if len(set(ids)) != len(ids):
        raise ValueError('标签记录 ID 重复')
    return dataset_kind, files, records


def build_database(root, files, records):
    root = Path(root)
    doc = metadata(root)
    database = root / 'labels.db'
    if database.exists():
        from contextlib import closing
        try:
            with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as previous:
                version = previous.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            if version != ('standardized-labels-1.0',):
                raise ValueError('目录已有其他格式的 labels.db，已停止，避免覆盖')
        except sqlite3.Error as exc:
            raise ValueError('目录已有无法识别的 labels.db，已停止，避免覆盖') from exc
    descriptor, temp = tempfile.mkstemp(prefix='.labels-', suffix='.db', dir=root)
    os.close(descriptor)
    try:
        conn = sqlite3.connect(temp)
        try:
            conn.executescript('''CREATE TABLE files(path TEXT PRIMARY KEY,sha256 TEXT NOT NULL,labels_json TEXT NOT NULL);
                CREATE TABLE records(record_id TEXT PRIMARY KEY,labels_json TEXT NOT NULL);
                CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE indexes(index_name TEXT,record_id TEXT,labels_json TEXT NOT NULL,PRIMARY KEY(index_name,record_id));''')
            conn.executemany('INSERT INTO files VALUES(?,?,?)', [(r['output_relative_path'], r['sha256'], json.dumps(r, ensure_ascii=False)) for r in files])
            conn.executemany('INSERT INTO records VALUES(?,?)', [(r.get('record_id', r.get('output_relative_path')), json.dumps(r, ensure_ascii=False)) for r in records])
            conn.executemany('INSERT INTO metadata VALUES(?,?)', [('experiment', json.dumps(doc, ensure_ascii=False)),
                ('readme', (root / 'README.md').read_text(encoding='utf-8-sig')),
                ('schema_version', 'standardized-labels-1.0')])
            for name in ('response_index.csv', 'pattern_index.csv', 'signature_index.csv', 'raw_index.csv'):
                if (root / name).is_file():
                    rows = read_csv(root, name)
                    conn.executemany('INSERT INTO indexes VALUES(?,?,?)',
                        [(name, r['record_id'], json.dumps(r, ensure_ascii=False)) for r in rows])
            conn.commit()
        finally:
            conn.close()
        os.replace(temp, root / 'labels.db')
    finally:
        if Path(temp).exists():
            Path(temp).unlink()


def run_standardized(data, output, progress=None, protocol_path=None):
    from .extract_mim_v1 import run as run_mim
    from .zenodo_sources import run_hyper, run_fiber
    data, output = Path(data).resolve(), Path(output)
    dataset_kind, files, records = validate(data, progress)
    build_database(data, files, records)
    if dataset_kind == 'mim':
        summary = run_mim(data, output, progress, protocol_path, file_paths=mim_paths(data))
    else:
        summary = {'zenodo_hyper': run_hyper, 'zenodo_fiber': run_fiber}[dataset_kind](data, output, progress)
    summary['standardized_input'] = True
    summary['label_database'] = str((data / 'labels.db').resolve())
    summary['experiment_metadata'] = metadata(data)
    summary['indexed_record_count'] = len(records)
    summary['indexed_file_count'] = len(files)
    summary['quality']['label_rows'] = [
        ['规范化标签记录', str(len(records)), '全部标签保存在 labels.db；具体取值见 label_evidence.json。'],
        ['文件清单', str(len(files)), '逐文件路径与 SHA-256 已核对。'],
        ['数据来源', str(metadata(data).get('dataset_doi', '未知')), '来源取自 experiment_metadata.json。'],
        ['完整实验说明', '已读取', (data / 'README.md').read_text(encoding='utf-8-sig')[:450] + '\n完整内容请在检测概览点击“查看数据说明”。'],
        ['未知信息', '保持未知', json.dumps(metadata(data).get('unknowns', []), ensure_ascii=False)[:600]]]
    if dataset_kind == 'zenodo_hyper':
        note = '跨级比较仅按原响应编号分组，不代表已确认同一挑战；候选对应关系不作为真值，物理器件身份未确认。'
        summary['method'] += '\n' + note
        summary['method'] = summary['method'].replace('跨级配对使用编号范围与挑战图一致的', '跨级标签统计使用响应编号范围一致的')
        for row in summary['quality']['source_metrics']:
            if row[0] == '挑战编号覆盖':
                row[:] = ['响应编号覆盖', '7/10 级编号范围为 1–100', note]
            elif 'bio-challenge' in row[0]:
                row[1:] = ['未评估', '本数据无生物浓度维度，响应编号不是已确认挑战 ID。']
            elif 'Inter-HD' in row[0]:
                row[2] = '没有已确认的独立物理器件身份，不能根据变换级数推断器件数量。'
        summary['quality']['paper_mapping'] = [
            {'group': 'intra', 'local': '没有重复采集标签', 'status': '不可估计', 'note': note},
            {'group': 'inter', 'local': '没有已确认独立器件标签', 'status': '不可估计', 'note': note}]
        summary['quality']['source_metrics'].append(['规范化标签说明', '按响应编号统计', note])
        # Replace inherited physical claims in report with the package's explicit evidence limits.
        from .zenodo_sources import save_results
        comparisons = read_csv(output, 'condition_comparison.csv')
        fingerprints = read_csv(output, 'fingerprints.csv')
        pairs = read_csv(output, 'pair_distances.csv')
        save_results(output, summary, comparisons, fingerprints, pairs)
    evidence = {'metadata': metadata(data), 'readme': (data / 'README.md').read_text(encoding='utf-8-sig'),
                'labels': records}
    (output / 'label_evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    with (output / 'report.md').open('a', encoding='utf-8') as handle:
        handle.write(f'\n\n## 规范化标签来源\n\n已登记 {len(files)} 个文件、{len(records)} 条标签记录。'
                     '标签数据库见输入目录 labels.db，实验说明和逐记录标签见 label_evidence.json。'
                     '已登记不代表所有文件均参与特征计算；主流程保持原算法支持范围。\n')
    return summary
