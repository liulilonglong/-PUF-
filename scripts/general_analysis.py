"""Separate per-record feature extraction from explicitly requested label statistics."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .extract_mim_v1 import fingerprint as mim_bits, locate_roi, plt
from .extract_famos import image_fingerprint
from .extract_labeled import fingerprint as custom_bits
from .mim_robustness import register_roi, feature_image, DARK
from .standardized_data import kind, metadata, read_csv, safe_path, open_archive, build_database
from .zenodo_sources import (HYPER_RESPONSES, HYPER_CHALLENGES, HYPER_LEVELS, FIBER_ARCHIVE,
                            spectral_bits)
from .quality_metrics import distribution
from .metric_plots import render_distributions
from . import mim_dark
from . import processing_config, fingerprint_store

READY, FAILED, UNSUPPORTED, NON_RESPONSE = '成功', '失败', '尚不支持', '非响应数据'
PAIR_MODES = ('全部无序两两比较', '每组首条参考对其余记录', '仅比较每组首条参考')
UNKNOWN = '〈未知〉'


def label_value(value):
    return UNKNOWN if value is None or value == '' else str(value)


def csv_out(path, rows, fields=None):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def enumerate_records(root, source=''):
    """Return one record for every response, plus explicitly unsupported/non-response data."""
    root = Path(root).resolve()
    dataset_kind = kind(root)
    doc = metadata(root) if dataset_kind else {}
    records = []

    def add(record_id, labels, path=None, archive=None, member=None, sha='', variable=None):
        records.append({'record_id': str(record_id), 'labels': labels, 'path': path, 'archive': archive,
                        'member': member, 'sha256': sha, 'variable': variable, 'status': '', 'reason': '',
                        'bitstream': '', 'algorithm': '', 'preprocessing': ''})

    if dataset_kind:
        files = read_csv(root, 'file_mapping.csv')
        by_path = {r['output_relative_path']: r for r in files}
        if len(by_path) != len(files):
            raise ValueError('文件清单有重复路径')
        if dataset_kind == 'mim':
            for row in files:
                labels = {k: v for k, v in row.items() if k not in ('sha256', 'bytes', 'width', 'height', 'image_mode')}
                add(row['output_relative_path'], labels, row['output_relative_path'], sha=row['sha256'])
        elif dataset_kind == 'zenodo_hyper':
            response_paths = set()
            for row in read_csv(root, 'response_index.csv'):
                path = row['output_relative_path']
                original = by_path.get(path)
                if not original or row['sha256'] != original['sha256']:
                    raise ValueError('响应索引与清单不一致')
                response_paths.add(path)
                add(row['record_id'], dict(row, data_role='response'), path, sha=row['sha256'])
            for row in read_csv(root, 'pattern_index.csv'):
                add(row['record_id'], dict(row, data_role=row['role']), row['output_relative_path'], sha=row['sha256'])
            if response_paths | {r['output_relative_path'] for r in read_csv(root, 'pattern_index.csv')} != set(by_path):
                raise ValueError('Hyper 标签索引没有覆盖全部文件')
        else:
            for row in read_csv(root, 'signature_index.csv'):
                path = row['output_mat_relative_path']
                if path not in by_path:
                    raise ValueError('签名索引引用未登记的 MAT')
                add(row['record_id'], dict(row, data_role='signature'), path, sha=by_path[path]['sha256'], variable=row['original_variable_name'])
            for row in read_csv(root, 'raw_index.csv'):
                path = row['output_relative_path']
                if path not in by_path:
                    raise ValueError('Raw 索引引用未登记文件')
                add(row['record_id'], dict(row, data_role='raw_txt'), path, sha=by_path[path]['sha256'])
            # Documentation is tracked in the file inventory, not counted as spectrum observations.
        return dataset_kind, records, doc, files

    if (root / 'CONDITION_1').is_dir():
        import re
        dataset_kind = 'mim'
        for folder in sorted(root.glob('CONDITION_*')):
            for path in sorted(folder.glob('*')):
                if path.suffix.lower() not in ('.jpg', '.jpeg'):
                    continue
                match = re.match(r'^(C[1-9])[_-]', path.name, re.I)
                if not match:
                    raise ValueError(f'无法识别实物标签：{path}')
                add(path.relative_to(root).as_posix(), {'entity_id': match[1].upper(), 'condition_id': folder.name.split('_')[1],
                    'image_role': 'main_experiment', 'figure_case': ''}, path.relative_to(root).as_posix())
        for path in sorted((root / 'Images Fig 11').glob('*.jpg')):
            match=re.search(r'Case\s+([A-D])([\x27′]?)',path.stem,re.I)
            case=(match[1].upper()+('_PRIME' if match[2] else '')) if match else 'unmapped'
            entity={'B_PRIME':'C2','C':'C7','D':'C2'}.get(case,'')
            add(path.relative_to(root).as_posix(), {'entity_id':entity,'condition_id':'','image_role':'auxiliary','figure_case':case},path.relative_to(root).as_posix())
    elif (root / 'Camera1').is_dir() or (root / 'Camera2').is_dir():
        from .famos_data import matched_images
        dataset_kind = 'famos'
        for camera in ('Camera1', 'Camera2'):
            if (root / camera).is_dir():
                for entity, rounds in matched_images(root, camera).items():
                    for acquisition, path in rounds.items():
                        add(f'{entity}_{camera}_{acquisition}', {'entity_id': entity, 'camera': camera, 'round': acquisition}, path.relative_to(root).as_posix())
    elif (root / 'labels.db').is_file():
        import sqlite3
        from contextlib import closing
        dataset_kind = 'famos' if 'famos' in str(root).lower() else 'custom'
        with closing(sqlite3.connect((root/'labels.db').as_uri()+'?mode=ro',uri=True)) as connection:
            connection.row_factory=sqlite3.Row
            rows=[dict(row) for row in connection.execute('SELECT * FROM images')]
        for row in rows:
            add(f"{row['material_id']}_{row['camera']}_{row['round']}", dict(row, entity_id=row['material_id']), row['image_path'], sha=row['sha256'])
    elif (root / HYPER_RESPONSES).is_file():
        import re
        dataset_kind = 'zenodo_hyper'
        for archive in (HYPER_RESPONSES, HYPER_CHALLENGES, HYPER_LEVELS):
            with open_archive(root, archive) as handle:
                for member in sorted(handle.namelist()):
                    if member.endswith('/'):
                        continue
                    match = re.fullmatch(r'Responses for multi-level HPUF/level(\d+)/resp_(\d+)\.tif', member)
                    if match:
                        add(f'L{int(match[1]):02d}_R{int(match[2]):03d}', {'level_id': match[1], 'response_number_original': match[2],
                            'data_role': 'response', 'physical_device_id': '', 'probe_id': ''}, archive=archive, member=member)
                    else:
                        add(member, {'data_role': 'input_pattern'}, archive=archive, member=member)
    elif (root / FIBER_ARCHIVE).is_file():
        from scipy.io import loadmat
        import re
        dataset_kind = 'zenodo_fiber'
        with open_archive(root, FIBER_ARCHIVE) as handle:
            for member in sorted(handle.namelist()):
                if not re.fullmatch(r'Used data/Datasets/Signatures(?:Intra|Inter)[A-Za-z0-9]+\.mat', member):
                    continue
                stem = Path(member).stem
                variable = 'SignaturesIntraUrine1' if stem == 'SignaturesIntraUrine' else stem
                document = loadmat(BytesIO(handle.read(member)))
                matrix = document[variable]
                medium = next((m for m in ('PBS','Saliva','Tears','Urine') if m in stem), '')
                labels = {'author_group':'Inter' if 'SignaturesInter' in stem else 'Intra', 'medium':medium,
                          'source_variant':stem, 'physical_device_id':'', 'data_role':'signature',
                          'original_variable_name':variable, 'original_mat_filename':Path(member).name}
                if matrix.ndim == 2:
                    for j in range(matrix.shape[1]):
                        add(f'{stem}_COL{j+1:03d}', dict(labels,signature_column_index=str(j+1)),
                            archive=FIBER_ARCHIVE,member=member,variable=variable)
                else:
                    for g in range(matrix.shape[2]):
                        extra={}
                        for axis,field in [('Concentration','concentration_value'),('Concentration_LCN1','concentration_value'),('Concentration_VEGF','concentration_value_second')]:
                            if axis in document:extra[field]=str(document[axis].ravel()[g])
                        for m in range(matrix.shape[0]):
                            add(f'{stem}_G{g+1:03d}_M{m+1:03d}',dict(labels,**extra,concentration_group_index=str(g+1),measurement_index=str(m+1)),
                                archive=FIBER_ARCHIVE,member=member,variable=variable)
            for member in sorted(handle.namelist()):
                if member.startswith('Used data/Raw/') and member.endswith('.txt'):
                    add(member,{'data_role':'raw_txt'},archive=FIBER_ARCHIVE,member=member)
    else:
        raise ValueError('未识别到标签索引，请选择 standardized、FAMOS 或已导入图片集目录')
    return dataset_kind, records, doc, []


def prepare(root, output, progress=None, *, options=None, database_path=None):
    """Extract all supported observations, without computing any between-record distances."""
    root, output = Path(root).resolve(), Path(output)
    settings=processing_config.options(options)
    implementation=processing_config.provenance()
    profiles={}
    dataset_kind, records, doc, files = enumerate_records(root)
    if not records or len({r['record_id'] for r in records}) != len(records):
        raise ValueError('没有可登记的记录或记录 ID 重复')
    output.mkdir(parents=True, exist_ok=True)
    previews = output / 'previews'
    previews.mkdir(exist_ok=True)
    # MIM registration still uses the original, declared device reference ROI.
    references = {}
    sift = cv2.SIFT_create(nfeatures=2800) if dataset_kind == 'mim' else None
    matcher = cv2.BFMatcher(cv2.NORM_L2) if sift else None
    matrix_cache, file_cache, hyper_positions = {}, {}, None
    bad_files = {}
    observed_hashes={}
    reference_hashes={}
    inventory=[]
    for item in files:
        relative=item['output_relative_path']
        try:
            path=safe_path(root,relative)
            digest=hashlib.sha256()
            with path.open('rb') as handle:
                for block in iter(lambda:handle.read(1024*1024),b''):digest.update(block)
            observed_hashes[relative]=digest.hexdigest()
            if digest.hexdigest()!=item['sha256']:raise ValueError('SHA-256 不一致，原始数据已变化')
            inventory.append({'path':relative,'status':'校验通过','reason':''})
        except (OSError,ValueError) as exc:
            bad_files[relative]=str(exc)
            inventory.append({'path':relative,'status':FAILED,'reason':str(exc)})
    if inventory:csv_out(output/'file_validation.csv',inventory)

    def raw_for(row):
        if row['path']:
            path = safe_path(root, row['path'])
            if row['path'] in bad_files:raise ValueError(bad_files[row['path']])
            if row['path'] not in file_cache:
                raw = path.read_bytes()
                observed_hashes[row['path']]=hashlib.sha256(raw).hexdigest()
                if not files and row['sha256'] and hashlib.sha256(raw).hexdigest() != row['sha256']:
                    raise ValueError('SHA-256 不一致，原始数据已变化')
                # Large MAT data are cached separately; do not retain image bytes for 30,000 images.
                return raw
            return file_cache[row['path']]
        with open_archive(root, row['archive']) as handle:
            raw=handle.read(row['member'])
            observed_hashes[(row['archive'],row['member'])]=hashlib.sha256(raw).hexdigest()
            return raw

    # Reference extraction is a prerequisite of the existing registration algorithm, not a statistical filter.
    if dataset_kind == 'mim':
        for row in records:
            if row['labels'].get('condition_id') == '1':
                try:
                    image = cv2.imdecode(np.frombuffer(raw_for(row), np.uint8), cv2.IMREAD_COLOR)
                    box, _ = locate_roi(image)
                    x1, y1, x2, y2 = box
                    roi = image[y1:y2, x1:x2]
                    references[row['labels'].get('entity_id')] = sift.detectAndCompute(feature_image(roi, 620), None)
                    reference_hashes[row['labels'].get('entity_id')]=observed_hashes.get(row['path'])
                except (OSError, ValueError, cv2.error, AttributeError):
                    pass  # The record and dependent failures are explicitly reported below.
    source_keys=set()
    for i, row in enumerate(records, 1):
        labels = row['labels']
        runtime={}
        try:
            if row['path'] and row['path'] in bad_files:raise ValueError(bad_files[row['path']])
            source_key=(row['path'] or (row['archive'],row['member']),row['variable'],
                labels.get('signature_column_index'),labels.get('measurement_index'),labels.get('concentration_group_index'))
            if source_key in source_keys:raise ValueError('重复引用同一文件/签名切片，未重复纳入统计')
            source_keys.add(source_key)
            if dataset_kind == 'zenodo_hyper' and labels.get('data_role') != 'response':
                row.update(status=NON_RESPONSE, reason='输入/变换图案，不是实测响应；不对输入图案提取响应指纹')
                continue
            if dataset_kind == 'zenodo_fiber' and labels.get('data_role') == 'raw_txt':
                row.update(status=UNSUPPORTED, reason='现有光谱编码针对发布 MAT 签名，Raw TXT 尚无统一读取与预处理适配')
                continue
            if dataset_kind == 'mim':
                condition = int(labels['condition_id']) if labels.get('condition_id') else None
                case = labels.get('figure_case', '')
                dark = condition in DARK or case in ('A','B','C','D')
                labels['illumination_mode']='dark' if dark else 'bright' if condition is not None or case in ('A_PRIME','B_PRIME') else ''
                if condition is None and case not in ('A_PRIME','B_PRIME','A','B','C','D'):
                    row.update(status=UNSUPPORTED, reason='辅助图成像模式/参考身份尚未明确')
                    continue
                if dark and not labels.get('entity_id'):
                    row.update(status=UNSUPPORTED, reason='当前暗场定位依赖同器件明场参考；本图没有已确认的器件身份，不能猜测配准对象')
                    continue
                image = cv2.imdecode(np.frombuffer(raw_for(row), np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError('图片无法解码')
                if dark:
                    bits,roi,mask,diagnostics=mim_dark.extract(image,references.get(labels.get('entity_id')),sift,matcher,threshold_offset=settings['mim_threshold_offset'])
                    row['algorithm']=mim_dark.ALGORITHM
                    row['diagnostics']=diagnostics
                    row['processing_details']=dict(diagnostics,reference_sha256=reference_hashes.get(labels.get('entity_id')))
                    row['preprocessing']=f"暗场反相特征匹配→按已知器件 {labels.get('entity_id')} 配准至条件1→原暗场ROI亮斑Otsu分割；非盲定位"
                elif condition in (1, 3) or case == 'A_PRIME':
                    box, _ = locate_roi(image)
                    x1, y1, x2, y2 = box
                    roi = image[y1:y2, x1:x2]
                    row['processing_details']={'source_roi_box':[x1,y1,x2,y2],'locator':_}
                    row['preprocessing'] = '原明场边框定位 ROI；无标签辅助配准'
                else:
                    ref = references.get(labels.get('entity_id'))
                    if ref is None:
                        raise ValueError('缺少同器件条件 1 的有效参考 ROI，原配准算法无法执行')
                    roi, _, alignment = register_roi(image, ref, sift, matcher,diagnostics=True)
                    row['processing_details']={'registration':alignment,'reference_condition':1,
                        'reference_entity':labels.get('entity_id'),'reference_sha256':reference_hashes.get(labels.get('entity_id')),'label_assisted':True}
                    row['preprocessing'] = f"按已知器件 {labels.get('entity_id')} 配准至条件1（原算法）"
                if not dark:
                    bits, _, properties = mim_bits(roi,threshold_offset=settings['mim_threshold_offset'])
                    row['processing_details']['segmentation']=properties
                    row['algorithm'] = 'mim-v1.0'
                row['labels']['forced_balance'] = 'true'
                row['labels']['processing_threshold_offset']=settings['mim_threshold_offset']
                preview = previews / (hashlib.sha256(row['record_id'].encode()).hexdigest() + '.png')
                Image.fromarray(cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)).resize((320, 320)).save(preview)
                row['preview_path'] = str(preview.resolve())
                if dark:
                    process_preview=preview.with_name(preview.stem+'_process.png')
                    mim_dark.save_preview(process_preview,image,roi,mask,diagnostics,row['record_id'])
                    row['process_preview_path']=str(process_preview.resolve())
            elif dataset_kind in ('famos', 'custom'):
                raw = raw_for(row)
                bits = image_fingerprint(raw,threshold=settings['dct_threshold']) if dataset_kind == 'famos' else custom_bits(safe_path(root, row['path']),threshold=settings['dct_threshold'])
                row['algorithm'] = 'famos-dct-sign-v1.0' if dataset_kind == 'famos' else 'labeled-gray128-dct-sign-v1.0'
                row['labels']['processing_dct_threshold']=settings['dct_threshold']
                if dataset_kind=='custom':
                    from .labeled_dataset import image_metadata
                    row['processing_details']={'original_image':image_metadata(safe_path(root,row['path'])),
                        'normalized_shape':[128,128],'dct_threshold':settings['dct_threshold']}
            elif dataset_kind == 'zenodo_hyper':
                image = cv2.imdecode(np.frombuffer(raw_for(row), np.uint8), cv2.IMREAD_UNCHANGED)
                if image is None or image.ndim != 2:
                    raise ValueError('需要二维灰度散斑图')
                if hyper_positions is None:
                    rng = np.random.default_rng(settings['hyper_seed'])
                    positions = np.sort(rng.choice(image.size, min(16384, image.size), replace=False))
                    bit_positions = np.sort(rng.choice(len(positions), 256, replace=False))
                    hyper_positions = image.shape, positions, bit_positions
                shape, positions, bit_positions = hyper_positions
                if image.shape != shape:
                    raise ValueError('图像尺寸不一致，固定抽样位置不能比较')
                pixels = image.ravel()[positions].astype(np.float32)
                if np.linalg.norm(pixels - pixels.mean()) == 0:
                    raise ValueError('散斑抽样区域无变化')
                bits = pixels[bit_positions] >= np.median(pixels)
                row['algorithm'] = 'hyper-pixel-v1.0'
                runtime={'source_shape':list(shape),'sample_pool_positions':positions.tolist(),
                         'bit_positions_within_pool':bit_positions.tolist()}
                row['processing_details']={'pool_median':float(np.median(pixels))}
                row['labels']['processing_hyper_seed']=settings['hyper_seed']
            else:
                from scipy.io import loadmat
                cache_key=row['path'] or (row['archive'],row['member'])
                if cache_key not in matrix_cache:
                    matrix_cache[cache_key] = loadmat(BytesIO(raw_for(row)))
                matrix = matrix_cache[cache_key][row['variable']]
                if matrix.ndim == 2:
                    j = int(labels['signature_column_index']) - 1
                    if not 0 <= j < matrix.shape[1]:
                        raise ValueError('列索引越界')
                    trace = matrix[:, j]
                else:
                    m, g = int(labels['measurement_index']) - 1, int(labels['concentration_group_index']) - 1
                    if not 0 <= m < matrix.shape[0] or not 0 <= g < matrix.shape[2]:
                        raise ValueError('测量/浓度索引越界')
                    trace = matrix[m, :, g]
                    axes=('Concentration_LCN1','Concentration_VEGF') if 'Concentration_LCN1' in matrix_cache[cache_key] else ('Concentration',)
                    declared=(labels.get('concentration_value'),labels.get('concentration_value_second'))
                    for axis,text in zip(axes,declared):
                        if text not in (None,'') and axis in matrix_cache[cache_key] and not np.isclose(float(text),float(matrix_cache[cache_key][axis].ravel()[g]),rtol=1e-9,atol=0):
                            raise ValueError('标签浓度值与 MAT 浓度数组不一致')
                if trace.shape != (20000,) or not np.isfinite(trace).all():
                    raise ValueError('需要 20,000 点的有限实数签名')
                bits = spectral_bits(trace[None, :],threshold=settings['fiber_difference_threshold'])[0]
                row['algorithm'] = 'fiber-block-diff-v1.0'
                row['labels']['processing_fiber_threshold']=settings['fiber_difference_threshold']
                row['processing_details']={'source_matrix_shape':list(matrix.shape),'sample_count':len(trace),
                    'variable':row['variable'],'slice':{k:labels.get(k) for k in ('signature_column_index','measurement_index','concentration_group_index')}}
            row['bitstream'] = ''.join('1' if bit else '0' for bit in bits)
            row['labels']['feature_algorithm']=row['algorithm']
            row['status'] = READY
        except Exception as exc:
            row.update(status=FAILED, reason=f'{type(exc).__name__}: {exc}')
        finally:
            row['observed_sha256']=observed_hashes.get(row['path'] or (row['archive'],row['member']))
            config=processing_config.profile(row['algorithm'],settings,implementation,runtime)
            config_id=fingerprint_store.digest(config)
            profiles.setdefault(config_id,config)
            row['processing_config_id']=config_id
            if progress and (i % 10 == 0 or i == len(records)):
                progress(i, len(records), f'提取 {i}/{len(records)}：{row["status"]}')
    result = {'source': str(root), 'kind': dataset_kind, 'metadata': doc, 'records': records,
              'coverage': dict(Counter(r['status'] for r in records)), 'output': str(output.resolve()),
              'processing_options':settings,'processing_profiles':profiles,'provenance':'native','implementation_snapshot':implementation}
    if files:
        original = read_csv(root, 'file_mapping.csv') if dataset_kind == 'mim' else read_csv(root, 'response_index.csv' if dataset_kind == 'zenodo_hyper' else 'signature_index.csv')
        build_database(root, files, original)
    fingerprint_store.store_features(result,database_path or fingerprint_store.DEFAULT_DB)
    result=fingerprint_store.load_runs(result['database_path'],result['extraction_run_ids']) | {
        'processing_options':settings,'processing_profiles':profiles,'provenance':'native'}
    (output / 'features.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    csv_out(output / 'feature_status.csv', [{'record_id': r['record_id'], 'status': r['status'], 'reason': r['reason'],
            'algorithm': r['algorithm'], 'preprocessing': r['preprocessing'], 'bitstream': r['bitstream'],
            'diagnostics_json':json.dumps(r.get('diagnostics',{}),ensure_ascii=False),
            'fingerprint_id':r['fingerprint_id'],'source_id':r['source_id'],'processing_config_id':r['processing_config_id'],
            'labels_json': json.dumps(r['labels'], ensure_ascii=False)} for r in result['records']])
    return result


def select_records(records, fields, filters, include_unknown=False):
    if not fields:
        raise ValueError('请先选择至少一个分组标签')
    selected, excluded = [], Counter()
    for row in records:
        labels = row['labels']
        if any(label_value(labels.get(field)) not in values for field, values in filters.items()):
            excluded['不符合过滤条件'] += 1
        elif row['status'] != READY:
            excluded[row['status']] += 1
        elif any(labels.get(field) in ('', None) for field in fields) and not include_unknown:
            excluded['分组标签缺失'] += 1
        else:
            selected.append(row)
    return sorted(selected, key=lambda row: row['record_id']), dict(excluded)


def pairing_plan(records, fields, filters, mode, include_unknown=False, allow_mixed=False):
    if mode not in PAIR_MODES:
        raise ValueError('请先选择配对方式')
    selected, excluded = select_records(records, fields, filters, include_unknown)
    groups = {}
    for row in selected:
        key = tuple(label_value(row['labels'].get(f)) for f in fields)
        groups.setdefault(key, []).append(row)
    n = len(selected)
    if not n:
        raise ValueError('所选条件下没有可用的成功特征')
    if mode == PAIR_MODES[0]:
        within = sum(len(g) * (len(g)-1)//2 for g in groups.values())
        between = n*(n-1)//2-within
    elif mode == PAIR_MODES[1]:
        within = n-len(groups)
        between = within*(len(groups)-1)
    else:
        within, between = 0, len(groups)*(len(groups)-1)//2
    algorithms = {r['algorithm'] for r in selected}
    lengths = {len(r['bitstream']) for r in selected}
    configs={r.get('processing_config_id',r['algorithm']) for r in selected}
    if '' in algorithms or len(lengths)!=1 or 0 in lengths or any(set(r['bitstream'])-{'0','1'} for r in selected):
        raise ValueError('指纹必须是同长度二进制码，且具有有效算法记录')
    if (len(algorithms)>1 or len(configs)>1) and not allow_mixed:
        raise ValueError('所选记录含多种处理配置。可按processing_config_id/feature_algorithm过滤，或明确勾选“允许跨处理配置比较”。')
    return selected, groups, {'records': n, 'groups': len(groups), 'within_pairs': within,
                            'between_pairs': between, 'excluded': excluded}


def histogram_stats(hist):
    n = int(hist.sum())
    if not n:
        return {'n': 0, 'mean': None, 'std': None}
    x = np.arange(len(hist))/(len(hist)-1)
    mean = float(hist @ x / n)
    var = float(hist @ ((x-mean)**2) / n)
    return {'n': n, 'mean': mean, 'std': float(np.sqrt(var)), 'sample_variance': var*n/(n-1) if n>1 else None}


def calculate(features, fields, filters, mode, output, include_unknown=False, threshold=None, progress=None, *, allow_mixed=False):
    features=fingerprint_store.refresh_selection(features)
    selected, groups, plan = pairing_plan(features['records'], fields, filters, mode, include_unknown,allow_mixed)
    if threshold is not None and (not np.isfinite(threshold) or not 0 <= threshold <= 1):
        raise ValueError('阈值需为 0～1 的数值，留空则不计算标签接受/拒绝率')
    length = len(selected[0]['bitstream'])
    bits = np.array([[int(b) for b in r['bitstream']] for r in selected], dtype=np.uint8)
    packed = np.packbits(bits, axis=1)
    ids = {id(row): i for i, row in enumerate(selected)}
    group_ids = np.empty(len(selected), dtype=np.int32)
    reference = np.zeros(len(selected), dtype=bool)
    for g, rows in enumerate(groups.values()):
        group_ids[[ids[id(r)] for r in rows]] = g
        reference[ids[id(rows[0])]] = True
    hist_in, hist_out = np.zeros(length+1,dtype=np.int64), np.zeros(length+1,dtype=np.int64)
    lookup = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)
    columns = np.arange(len(selected))
    # Bounded memory; every selected pair is counted exactly once, with no random subsampling.
    for start in range(0,len(selected),32):
        stop = min(start+32,len(selected))
        distance = lookup[np.bitwise_xor(packed[start:stop,None,:],packed[None,:,:])].sum(axis=2)
        valid = columns[None,:] > np.arange(start,stop)[:,None]
        if mode == PAIR_MODES[1]:
            valid &= reference[start:stop,None] != reference[None,:]
        elif mode == PAIR_MODES[2]:
            valid &= reference[start:stop,None] & reference[None,:]
        same = group_ids[start:stop,None] == group_ids[None,:]
        hist_in += np.bincount(distance[valid & same].astype(int), minlength=length+1)
        hist_out += np.bincount(distance[valid & ~same].astype(int), minlength=length+1)
        if progress:
            progress(stop,len(selected),f'正在按所选方案计算 {stop}/{len(selected)} 条记录…')
    intra, inter = histogram_stats(hist_in), histogram_stats(hist_out)
    assert intra['n']==plan['within_pairs'] and inter['n']==plan['between_pairs']
    estimate = None
    reason = '组间有效距离少于2个或方差为零'
    raw_estimate = None
    if inter['n']>1 and inter['sample_variance']>0:
        raw_estimate = inter['mean']*(1-inter['mean'])/inter['sample_variance']
        if 1 <= raw_estimate <= length:
            estimate = raw_estimate
            reason = '仅为所选标签分布的方差模型值，配对可能复用实物；不是标准独立性验证或密钥安全位数'
        else:
            reason = '模型值超出1到码长的范围，不作有效独立位数解释'
    algorithms=sorted({r['algorithm'] for r in selected})
    config_ids=sorted({r.get('processing_config_id',r['algorithm']) for r in selected})
    summary = {'group_fields': fields, 'filters': filters, 'pairing_mode': mode, 'include_unknown':include_unknown,'allow_mixed':allow_mixed,
               'plan':plan, 'within_hd':intra, 'between_hd':inter,
               'uniformity':distribution(bits.mean(axis=1)), 'algorithm':algorithms[0] if len(algorithms)==1 else 'cross-config-comparison',
               'algorithms':algorithms,'processing_config_ids':config_ids,'bit_length':length,
               'ENIB_model': {'value':estimate,'raw_value':raw_estimate,'reason':reason}, 'threshold':threshold,
               'label_far':None, 'label_frr':None, 'source':features['source'], 'feature_output':features['output'],
               'extraction_run_ids':list(features.get('extraction_run_ids',[])),
               'weighting':'按有效配对数加权；方差模型使用样本方差 ddof=1',
               'reference_rule':'按记录ID字典序排序，每组首条；不是按拍摄时间推定',
               'scope':'标签组内/组间统计，不自动等同于物理器件 Intra-HD/Inter-HD'}
    known_entities=[r['labels'].get('entity_id') or r['labels'].get('physical_device_id') or r['labels'].get('material_id') for r in selected]
    summary['known_entity_count']=len({v for v in known_entities if v})
    summary['unknown_entity_records']=sum(not v for v in known_entities)
    if threshold is not None:
        cutoff=int(np.floor(threshold*length))
        summary['label_far'] = {'errors':int(hist_out[:cutoff+1].sum()),'trials':inter['n'],
            'rate':float(hist_out[:cutoff+1].sum()/inter['n']) if inter['n'] else None}
        summary['label_frr'] = {'errors':int(hist_in[cutoff+1:].sum()),'trials':intra['n'],
            'rate':float(hist_in[cutoff+1:].sum()/intra['n']) if intra['n'] else None}
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    csv_out(output/'selected_records.csv',[{'record_id':r['record_id'],'fingerprint_id':r.get('fingerprint_id',''),
        'processing_config_id':r.get('processing_config_id',''),'group':json.dumps([r['labels'].get(f) for f in fields],ensure_ascii=False),
        'is_reference':bool(reference[i]),'bitstream':r['bitstream'],'labels_json':json.dumps(r['labels'],ensure_ascii=False)} for i,r in enumerate(selected)])
    csv_out(output/'distance_histogram.csv',[{'different_bits':i,'normalized_hd':i/length,'within_pairs':int(hist_in[i]),'between_pairs':int(hist_out[i])} for i in range(length+1)])
    csv_out(output/'group_summary.csv',[{'group':json.dumps(key,ensure_ascii=False),'records':len(rows),
        'ones_fraction_mean':float(np.mean([r['bitstream'].count('1')/length for r in rows]))} for key,rows in groups.items()])
    summary['ENIB_resampling'] = render_distributions(output,bits,selected,summary,hist_in,hist_out)
    if features.get('database_path'):
        fingerprint_store.save_analysis(features['database_path'],summary,selected,reference,output)
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    def value(stats):
        return f"{stats['mean']:.6f}" if stats['n'] else '无法估计（无有效配对）'
    (output/'report.md').write_text('\n'.join(['# 按标签统计报告','',f'分组：{fields}；过滤：{filters or "不过滤"}；配对：{mode}。',
        f"纳入 {plan['records']} 条、{plan['groups']} 组；排除：{plan['excluded']}。",'',
        f"- 组内 HD：{value(intra)}（{intra['n']} 对）",f"- 组间 HD：{value(inter)}（{inter['n']} 对）",
        f"- 比特均匀性：{summary['uniformity']['mean']:.6f}",f"- ENIB 模型值：{estimate}；{reason}",
        f"- 标签 FAR/FRR：{summary['label_far']} / {summary['label_frr']}",'',summary['weighting'],summary['reference_rule'],summary['scope'],
        '预处理细节和全部成功/失败状态见提取目录 feature_status.csv；本次没有自动选择阈值，也没有独立验证声明。',
        '完整配对集合可从 selected_records.csv 与 summary.json 的规则重建；距离精确计数见 distance_histogram.csv。',
        f"本次指纹ID和处理配置见selected_records.csv。跨处理配置比较：{allow_mixed}；配置数：{len(config_ids)}。",
        'MIM 的均匀性为算法强制一半1时，不是额外的随机性证据。','', '![HD距离分布](distance_distribution.png)',
        '', '![比特均匀性分布](uniformity_distribution.png)', '', '![ENIB模型重采样分布](enib_distribution.png)',
        '', summary['ENIB_resampling']['note'], '这是同一方案下的模型重采样，不是每条指纹各有一个ENIB。'
        '原模型无效时不以重采样挽救估计，图中显示原因。逐次原始模型值及无效状态见enib_resampling.csv。']),encoding='utf-8')
    return summary
