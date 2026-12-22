import itertools
import json
import unittest
from collections import defaultdict

from scripts.experiment_brief import (build_experiment_brief, ALL_PAIRS,
                                      REFERENCE_PAIRS, REFERENCES_ONLY)


def rows():
    return [{'record_id': f'{entity}_{camera}_{repeat}',
             'labels': {'entity_id': entity, 'camera': camera, 'round': repeat,
                        'feature_algorithm': 'famos-dct-sign-v1.0'},
             'bitstream': '01' * 128, 'path': '/private/sample.png'}
            for entity in ('K0001', 'K0002', 'K0003')
            for camera in ('Camera1', 'Camera2') for repeat in ('A', 'B', 'C')]


class ExperimentBriefTests(unittest.TestCase):
    def test_pair_relationships_match_actual_modes_and_group_choices(self):
        data=rows()
        # Unequal group sizes and mixed reference labels exercise both modes.
        data=data[:-2]
        for fields in (['entity_id'], ['entity_id', 'camera'], ['round'], ['camera']):
            groups=defaultdict(list)
            for r in sorted(data, key=lambda r:r['record_id']):
                groups[tuple(r['labels'][f] for f in fields)].append(r)
            reference={id(g[0]) for g in groups.values()}
            for mode in (ALL_PAIRS, REFERENCE_PAIRS, REFERENCES_ONLY):
                with self.subTest(fields=fields, mode=mode):
                    brief=build_experiment_brief({'group_fields':fields, 'pairing_mode':mode},data)
                    for field,name in (('entity_id','实物身份'), ('camera','相机'), ('round','采集轮次')):
                        expected={'组内':[0,0], '组间':[0,0]}
                        for a,b in itertools.combinations(data,2):
                            if mode==REFERENCE_PAIRS and ((id(a) in reference)==(id(b) in reference)):continue
                            if mode==REFERENCES_ONLY and not (id(a) in reference and id(b) in reference):continue
                            side='组内' if all(a['labels'][f]==b['labels'][f] for f in fields) else '组间'
                            expected[side][a['labels'][field]!=b['labels'][field]]+=1
                        actual=next(r for r in brief['比较对的标签关系'] if r['标签']==name)
                        for side in expected:
                            self.assertEqual(list(actual[side].values()),expected[side])

    def test_cross_camera_reference_comparison_is_not_called_mixed(self):
        data=[r for r in rows() if r['labels']['round']=='A']
        b=build_experiment_brief({'group_fields':['entity_id'],'pairing_mode':REFERENCE_PAIRS},data)
        camera=next(r for r in b['比较对的标签关系'] if r['标签']=='相机')
        self.assertEqual(camera['组内'],{'相同标签值的配对数':0,'不同标签值的配对数':3})
        self.assertEqual(camera['组间'],{'相同标签值的配对数':0,'不同标签值的配对数':6})

    def test_large_label_preview_does_not_lose_aggregate_counts_or_leak_bits(self):
        data=[{'record_id':str(i),'labels':{'entity_id':str(i)}} for i in range(100)]
        b=build_experiment_brief({'group_fields':['entity_id'],'pairing_mode':ALL_PAIRS},data)
        e=b['实验标签观察'][0]
        self.assertEqual(e['不同取值数'],100)
        self.assertEqual(e['未展示的不同取值数'],94)
        self.assertEqual(b['已记录的分类标准']['实际组数'],100)
        b=build_experiment_brief({'group_fields':['entity_id'],'pairing_mode':ALL_PAIRS},rows())
        text=json.dumps(b,ensure_ascii=False)
        self.assertNotIn('01'*128,text);self.assertNotIn('/private/',text)

    def test_composite_position_labels_are_hypotheses_not_confirmed_materials(self):
        data=[{'record_id':str(i),'labels':{'entity_id':value}}
              for i,value in enumerate(['GLASS1-10P00MM','GLASS1-10P01MM','PC1-10P00MM'])]
        b=build_experiment_brief({'group_fields':['entity_id'],'pairing_mode':ALL_PAIRS},data)
        hint=b['实验步骤推测线索'][-1]
        self.assertEqual(hint['前缀种类数'],2)
        self.assertEqual(hint['读数种类数'],2)
        self.assertIn('可能',hint['可推测的步骤'])
        self.assertIn('不直接等于材料',hint['需确认'])

    def test_missing_labels_and_single_references_do_not_invent_repeats(self):
        data=rows();data[0]['labels']['camera']=None
        b=build_experiment_brief({'group_fields':['entity_id'],'pairing_mode':REFERENCES_ONLY},data)
        c=next(r for r in b['比较对的标签关系'] if r['标签']=='相机')
        self.assertEqual(c['缺标签响应数'],1);self.assertNotIn('组内',c)
        identity=next(r for r in b['比较对的标签关系'] if r['标签']=='实物身份')
        self.assertEqual(sum(identity['组内'].values()),0)
        self.assertIn('没有组内',b['已记录的分类标准']['配对含义'])


if __name__=='__main__':unittest.main()
