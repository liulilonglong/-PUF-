"""Descriptive distribution plots; ENIB resampling is not independent-device inference."""
from pathlib import Path
import csv

import numpy as np
from matplotlib.ticker import PercentFormatter

from .extract_mim_v1 import plt


RESAMPLING_NOTE = (
    '以本次组间HD直方图为经验分布，按原配对数进行多项式重采样。'
    '配对可能复用记录或实物；这里只展示该经验分布假设下的模型波动，'
    '不是独立器件置信区间，也不是安全位数分布。'
)


def enib_resampling(histogram, bit_length, estimate, repeats=500, seed=20261130):
    histogram = np.asarray(histogram, dtype=np.int64)
    total = int(histogram.sum())
    info = {'method': 'empirical_HD_histogram_multinomial', 'note': RESAMPLING_NOTE,
            'seed': seed, 'requested_repeats': repeats, 'source_pairs': total,
            'available': False, 'valid_repeats': 0, 'out_of_range_repeats': 0, 'degenerate_repeats': 0}
    if estimate['value'] is None or total < 2:
        info['reason'] = estimate['reason']
        return info, []
    counts = np.random.default_rng(seed).multinomial(total, histogram / total, size=repeats)
    x = np.arange(bit_length + 1) / bit_length
    means = counts @ x / total
    variance = (counts * (x[None, :] - means[:, None]) ** 2).sum(axis=1) / (total - 1)
    samples = []
    for index, (mean, var) in enumerate(zip(means, variance), 1):
        raw = float(mean * (1 - mean) / var) if var > 0 else None
        if raw is None or not np.isfinite(raw):
            status = '方差为零或数值退化'
            info['degenerate_repeats'] += 1
            raw = None
        elif not 1 <= raw <= bit_length:
            status = '超出1到码长范围'
            info['out_of_range_repeats'] += 1
        else:
            status = '模型范围内'
            info['valid_repeats'] += 1
        samples.append({'repeat': index, 'mean_hd': float(mean), 'sample_variance': float(var),
                        'raw_ENIB_model': raw, 'status': status})
    info['available'] = any(row['raw_ENIB_model'] is not None for row in samples)
    info['reason'] = '已保留全部重采样及其有效性状态；未裁剪或隐去超范围值'
    return info, samples


def _csv(path, rows, fields):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def render_distributions(output, bits, records, summary, hist_in, hist_out):
    output = Path(output)
    length = bits.shape[1]
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    figure, ax = plt.subplots(figsize=(9, 3.3), constrained_layout=True)
    x = np.arange(length + 1) / length
    ax.plot(x, hist_in, label=f"标签组内（{int(hist_in.sum())} 对）", color='#225dc7')
    ax.plot(x, hist_out, label=f"标签组间（{int(hist_out.sum())} 对）", color='#dd8435')
    ax.set(xlabel='归一化汉明距离', ylabel='配对数', title='按用户所选标签与配对规则统计')
    ax.legend()
    figure.savefig(output / 'distance_distribution.png', dpi=140)
    plt.close(figure)

    ones = bits.sum(axis=1).astype(int)
    counts = np.bincount(ones, minlength=length + 1)
    uniformity = ones / length
    forced = all(r['algorithm'] == 'mim-v1.0' or r['labels'].get('forced_balance') == 'true' for r in records)
    figure, ax = plt.subplots(figsize=(9, 3.3), constrained_layout=True)
    ax.bar(x, counts, width=.85 / length, color='#225dc7', label=f'{len(records)} 条成功指纹')
    ax.axvline(.5, color='#607086', linestyle='--', linewidth=1, label='50%参考位置')
    ax.set(xlim=(-.02, 1.02), xlabel='每条指纹中1的比例', ylabel='记录数', title='比特均匀性分布（逐响应）')
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.legend()
    ax.text(.02, .92, f'均值 {uniformity.mean():.2%}' + ('；编码强制一半为1，并非独立随机性证据' if forced else ''),
            transform=ax.transAxes, va='top', fontsize=9)
    figure.savefig(output / 'uniformity_distribution.png', dpi=140)
    plt.close(figure)
    _csv(output / 'uniformity_values.csv', [
        {'record_id': r['record_id'], 'ones': int(one), 'bit_length': length, 'ones_fraction': float(one / length)}
        for r, one in zip(records, ones)], ['record_id', 'ones', 'bit_length', 'ones_fraction'])
    _csv(output / 'uniformity_histogram.csv', [
        {'ones': i, 'ones_fraction': i / length, 'records': int(count)} for i, count in enumerate(counts)],
        ['ones', 'ones_fraction', 'records'])

    info, samples = enib_resampling(hist_out, length, summary['ENIB_model'])
    _csv(output / 'enib_resampling.csv', samples,
         ['repeat', 'mean_hd', 'sample_variance', 'raw_ENIB_model', 'status'])
    figure, ax = plt.subplots(figsize=(9, 4.0))
    figure.subplots_adjust(left=.09, right=.98, top=.88, bottom=.24)
    if info['available']:
        finite = [r['raw_ENIB_model'] for r in samples if r['raw_ENIB_model'] is not None]
        edges = np.histogram_bin_edges(finite, bins=35)
        valid = [r['raw_ENIB_model'] for r in samples if r['status'] == '模型范围内']
        outside = [r['raw_ENIB_model'] for r in samples if r['status'] == '超出1到码长范围']
        ax.hist([valid, outside], bins=edges, stacked=True, color=['#225dc7', '#dd8435'],
                label=['模型范围内', '超出1到码长范围'])
        ax.axvline(summary['ENIB_model']['value'], color='#23865b', linestyle='--', label='本次原始模型估计')
        ax.set(xlabel='ENIB原始方差模型比值（未裁剪）', ylabel='重采样次数')
        ax.legend(fontsize=8)
        ax.text(.02, .96, f"500次：范围内{info['valid_repeats']}，超界{info['out_of_range_repeats']}，退化{info['degenerate_repeats']}",
                transform=ax.transAxes, va='top', fontsize=8)
    else:
        ax.axis('off')
        ax.text(.5, .62, '当前方案无法绘制有效ENIB估计分布', ha='center', va='center', fontsize=13, transform=ax.transAxes)
        ax.text(.5, .42, info['reason'], ha='center', va='center', fontsize=9, wrap=True, transform=ax.transAxes)
    ax.set_title('ENIB模型重采样分布（经验HD分布假设下）')
    figure.text(.5, .025, '非逐记录ENIB；配对可能不独立；不作为独立器件置信区间或密钥安全位数。',
                ha='center', fontsize=8, color='#607086')
    figure.savefig(output / 'enib_distribution.png', dpi=140)
    plt.close(figure)
    return info
