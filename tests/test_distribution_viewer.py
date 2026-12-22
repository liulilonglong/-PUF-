import csv
import tempfile
import unittest
from pathlib import Path
import numpy as np
from scripts.distribution_viewer import hd_series,build_figure


class DistributionViewerTests(unittest.TestCase):
    def rows(self):
        return [{'normalized_hd':str(i/4),'within_pairs':str(a),'between_pairs':str(b)}
            for i,(a,b) in enumerate(zip([0,20,10,0,0],[0,0,200000,100000,0]))]

    def test_separate_normalization_preserves_shape_and_counts(self):
        rows=self.rows();x,y,n=hd_series(rows,True)
        self.assertEqual(n,[30,300000])
        self.assertAlmostEqual(sum(y[0]),1)
        self.assertAlmostEqual(sum(y[1]),1)
        self.assertAlmostEqual(y[0][1],2/3)
        self.assertAlmostEqual(y[1][2],2/3)
        self.assertEqual(hd_series(rows,False)[1][1][2],200000)
        self.assertEqual(rows,self.rows())

    def test_empty_series_has_no_division_by_zero(self):
        rows=[{'normalized_hd':str(i),'within_pairs':'0','between_pairs':'0'} for i in (0,1)]
        _,y,n=hd_series(rows,True)
        self.assertEqual(n,[0,0]);self.assertTrue(all(np.isfinite(v).all() for v in y))

    def test_toggle_hides_curve_and_files_are_never_modified(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'distance_histogram.csv'
            with p.open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(self.rows()[0]));w.writeheader();w.writerows(self.rows())
            before=p.read_bytes()
            figure=build_figure(temp,'hd',False,True,False)
            self.assertEqual(len(figure.axes[0].lines),1)
            self.assertEqual(max(figure.axes[0].lines[0].get_ydata()),20)
            self.assertEqual(p.read_bytes(),before)


if __name__=='__main__':unittest.main()
