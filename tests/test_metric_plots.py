import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from scripts.metric_plots import enib_resampling, render_distributions


class MetricPlotTests(unittest.TestCase):
    def test_reproducible_histogram_resampling_with_accounted_statuses(self):
        hist=np.array([20,10,20,10,20])
        estimate={'value':1.75,'reason':'test'}
        info, samples=enib_resampling(hist,4,estimate)
        info2, samples2=enib_resampling(hist,4,estimate)
        self.assertEqual(info,info2)
        self.assertEqual(samples,samples2)
        self.assertEqual(len(samples),500)
        self.assertEqual(info['valid_repeats']+info['out_of_range_repeats']+info['degenerate_repeats'],500)
        self.assertTrue(info['available'])

    def test_original_invalid_estimate_is_not_rescued(self):
        info, samples=enib_resampling([20,10,20,10,20],4,{'value':None,'reason':'原始模型超范围'})
        self.assertFalse(info['available'])
        self.assertEqual(samples,[])
        self.assertEqual(info['reason'],'原始模型超范围')

    def test_degenerate_draws_are_retained_and_finite_values_not_clipped(self):
        info, samples=enib_resampling([0,1,0,1,0],4,{'value':2.,'reason':'test'})
        self.assertGreater(info['degenerate_repeats'],0)
        self.assertEqual(sum(row['raw_ENIB_model'] is None for row in samples),info['degenerate_repeats'])

    def test_single_and_zero_variance_cases_are_not_plotted_as_valid(self):
        for hist in ([0,0,1,0,0],[0,0,20,0,0],[0,0,0,0,0]):
            info, samples=enib_resampling(hist,4,{'value':None,'reason':'无有效方差'})
            self.assertFalse(info['available'])
            self.assertFalse(samples)

    def test_uniformity_csv_and_all_three_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            bits=np.array([[0,0,0,0],[0,1,0,1],[1,1,1,1]],np.uint8)
            rows=[{'record_id':f'R{i}','algorithm':'test','labels':{}} for i in range(3)]
            summary={'ENIB_model':{'value':1.75,'reason':'test'}}
            info=render_distributions(root,bits,rows,summary,np.array([0,1,1,0,0]),np.array([20,10,20,10,20]))
            self.assertTrue(info['available'])
            for name in ('distance_distribution.png','uniformity_distribution.png','enib_distribution.png'):
                with Image.open(root/name) as image:
                    self.assertGreater(image.width,900)
                    image.verify()
            with (root/'uniformity_values.csv').open(encoding='utf-8-sig') as handle:
                values=list(csv.DictReader(handle))
            self.assertEqual([float(r['ones_fraction']) for r in values],[0,.5,1])
            with (root/'uniformity_histogram.csv').open(encoding='utf-8-sig') as handle:
                self.assertEqual(sum(int(r['records']) for r in csv.DictReader(handle)),3)


if __name__=='__main__':unittest.main()
