import unittest
from scripts.analysis_labels import available_fields,field_label


class AnalysisLabelTests(unittest.TestCase):
    def test_famos_hides_aliases_and_source_metadata(self):
        labels=dict.fromkeys(['entity_id','material_id','class_id','class_name','camera','camera_id',
            'round','acquisition','domain','file_name','image_path','source_path','p1','p99',
            'intensity_mean','intensity_std','sample_index','label','label_cn','bit_depth','color_type',
            'source_record_id','feature_algorithm','processing_config_id','processing_name','processing_dct_threshold'],'value')
        self.assertEqual(available_fields([{'labels':labels}]),['entity_id','camera','round',
            'feature_algorithm','processing_name','processing_config_id','processing_dct_threshold'])

    def test_experiment_conditions_remain_available_without_candidate_identities(self):
        labels={'entity_id':'C1','condition_id':'2','illumination_mode':'dark','image_role':'main_experiment',
            'probe_id':'','probe_id_candidate':'1','concentration_value':0,'processing_threshold_offset':0}
        fields=available_fields([{'labels':labels}])
        self.assertIn('image_role',fields)
        self.assertIn('concentration_value',fields)
        self.assertIn('processing_threshold_offset',fields)
        self.assertNotIn('probe_id',fields)
        self.assertNotIn('probe_id_candidate',fields)

    def test_field_names_explain_two_categories(self):
        self.assertEqual(field_label('camera'),'实验条件 · 相机')
        self.assertEqual(field_label('processing_dct_threshold'),'算法条件 · DCT判位阈值')


if __name__=='__main__':unittest.main()
