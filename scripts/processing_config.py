"""Human-editable extraction settings and complete, hashed algorithm provenance."""
import hashlib
import math
import platform
from importlib.metadata import version,PackageNotFoundError
from pathlib import Path
import numpy as np
import cv2
import PIL

DEFAULT_OPTIONS={'name':'默认配置','mim_threshold_offset':0.,'dct_threshold':0.,
                 'hyper_seed':8377156,'fiber_difference_threshold':0.}


def options(value=None):
    result=dict(DEFAULT_OPTIONS)
    if value:
        if set(value)-set(result):raise ValueError('未知提取参数')
        result.update(value)
    for field in ('mim_threshold_offset','dct_threshold','fiber_difference_threshold'):
        result[field]=float(result[field])
        if not math.isfinite(result[field]):raise ValueError('提取阈值必须为有限数值')
    if not -64<=result['mim_threshold_offset']<=64:raise ValueError('MIM阈值偏移范围为-64～64灰度值')
    seed=int(result['hyper_seed'])
    if seed!=float(result['hyper_seed']) or not 0<=seed<=2**32-1:raise ValueError('随机种子需为0～4294967295的整数')
    result['hyper_seed']=seed
    result['name']=str(result['name']).strip()
    if not result['name'] or len(result['name'])>80:raise ValueError('配置名称需为1～80个字符')
    return result


def provenance():
    root=Path(__file__).parent
    names=['general_analysis.py','extract_mim_v1.py','mim_robustness.py','mim_dark.py',
           'extract_famos.py','extract_labeled.py','zenodo_sources.py','processing_config.py']
    raw={name:(root/name).read_bytes() for name in names}
    try:scipy_version=version('scipy')
    except PackageNotFoundError:scipy_version=None
    result={'code_sha256':{name:hashlib.sha256(content).hexdigest() for name,content in raw.items()},
            'software':{'python':platform.python_version(),'numpy':np.__version__,'opencv':cv2.__version__,
                        'Pillow':PIL.__version__,'scipy':scipy_version}}
    from .fingerprint_store import digest
    result['implementation_id']=digest(result)
    result['code_snapshot']={name:content.decode('utf-8') for name,content in raw.items()}
    return result


def profile(algorithm,settings,code,runtime=None):
    parameters={'bit_length':256,'bit_order':'row-major / coefficient sequence / spectral comparison sequence'}
    if algorithm.startswith('mim-'):
        parameters.update(roi_reference_size=[1240,1240],grid=[16,16],grayscale='OpenCV BGR2GRAY',
            threshold_method='Otsu plus offset, clipped to [0,255]',threshold_offset=settings['mim_threshold_offset'],
            polarity='bright' if algorithm.startswith('mim-dark') else 'dark',ones=128,tie_break='grid index; numpy.lexsort',
            interpolation='INTER_AREA occupancy; INTER_LINEAR registration',
            roi_locator={'input_size':[2592,1944],'small_size':[648,486],'gray_cutoff':180,'inset':30,'side':310},
            registration={'SIFT_nfeatures':2800,'CLAHE_clip':2.,'CLAHE_grid':[8,8],'ratio_test':.75,
                'min_matches':16,'ransac_threshold':3.,'min_inlier_ratio':.35,'min_coverage':.12,
                'scale_range':[.45,2.2],'angle_limit':35,'reference_condition':1})
    elif algorithm in ('famos-dct-sign-v1.0','labeled-gray128-dct-sign-v1.0'):
        from .extract_famos import COEFFICIENTS
        parameters.update(gray_size=[128,128],remove_mean=True,dct_type='OpenCV dct float32',
            selected_coefficients=COEFFICIENTS,threshold=settings['dct_threshold'],comparison='>=',
            input='128x128 uint16 grayscale' if algorithm.startswith('famos') else 'gray float32; RGB weights .299/.587/.114; INTER_AREA resize')
    elif algorithm=='hyper-pixel-v1.0':
        parameters.update(seed=settings['hyper_seed'],rng='numpy.default_rng PCG64',pool_size=16384,
            draw_order='sorted pool, then sorted 256 positions within pool',threshold='median of pool',comparison='>=')
    elif algorithm=='fiber-block-diff-v1.0':
        parameters.update(input_points=20000,blocks=512,edges=np.linspace(0,20000,513,dtype=int).tolist(),
            aggregation='float64 cumulative sums / unequal block lengths',
            threshold=settings['fiber_difference_threshold'],comparison='mean(next)-mean(previous)>threshold')
    else:
        parameters['support']='未提取，仍登记状态与原因'
        parameters['requested_settings']={k:v for k,v in settings.items() if k!='name'}
    if runtime:parameters.update(runtime)
    return {'algorithm':algorithm or 'unextracted','parameters':parameters,
            'implementation':{k:v for k,v in code.items() if k!='code_snapshot'},'provenance':'native'}
