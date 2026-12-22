import unittest
from unittest.mock import patch

import cv2
import numpy as np

from scripts.mim_dark import fingerprint, extract


class DarkFieldTests(unittest.TestCase):
    def roi(self):
        image=np.zeros((512,512,3),dtype=np.uint8)
        for y in range(16):
            for x in range(16):
                radius=2+(x+y*3)%10
                cv2.circle(image,(x*32+16,y*32+16),radius,(120+x*7,150,200),-1)
        return image

    def test_positive_mask_and_deterministic_balanced_code(self):
        image=self.roi()
        bits,mask,properties=fingerprint(image)
        self.assertEqual(bits.shape,(256,))
        self.assertEqual(int(bits.sum()),128)
        self.assertGreater(mask[16,16],0)
        self.assertEqual(mask[0,0],0)
        self.assertEqual(properties['foreground_polarity'],'bright')
        np.testing.assert_array_equal(bits,fingerprint(image)[0])

    def test_rejects_flat_underexposed_and_saturated_roi(self):
        for value in (0,40,255):
            with self.assertRaises(ValueError):fingerprint(np.full((512,512,3),value,np.uint8))

    def test_rejects_invalid_input_shape_and_dtype(self):
        for image in (None,np.zeros((32,32),np.uint8),np.zeros((32,32,3),np.float32)):
            with self.assertRaises(ValueError):fingerprint(image)

    def test_missing_reference_is_explicit_failure(self):
        with self.assertRaisesRegex(ValueError,'参考ROI'):
            extract(self.roi(),None,None,None)

    def test_inversion_only_applies_to_registration_not_segmentation(self):
        image=self.roi();diagnostics={'inliers':22,'source_roi_polygon':[]}
        with patch('scripts.mim_dark.register_roi',return_value=(255-image,22,diagnostics)) as register:
            bits,roi,mask,details=extract(image,object(),None,None)
        np.testing.assert_array_equal(register.call_args.args[0],255-image)
        self.assertTrue(register.call_args.kwargs['diagnostics'])
        np.testing.assert_array_equal(roi,image)
        np.testing.assert_array_equal(bits,fingerprint(image)[0])
        self.assertTrue(details['label_assisted'])
        self.assertFalse(details['independent_validation'])


if __name__=='__main__':unittest.main()
