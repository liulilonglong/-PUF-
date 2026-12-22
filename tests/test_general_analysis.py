import json
import tempfile
import unittest
import sqlite3
import hashlib
from contextlib import closing
from pathlib import Path
from itertools import combinations

import numpy as np
from PIL import Image

from scripts.general_analysis import (READY, FAILED, UNSUPPORTED, PAIR_MODES, UNKNOWN,
                                      calculate, pairing_plan, select_records, prepare)


def record(name, group, bits, condition='1', status=READY):
    return {'record_id':name,'labels':{'entity_id':group,'condition_id':condition},'status':status,
            'bitstream':bits,'algorithm':'test-4','reason':''}


class GeneralTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.rows=[record('A1','A','0000'),record('A2','A','0001','3'),record('B1','B','1111'),record('B2','B','1110','3'),record('B3','B','1010','5')]
        self.features={'records':self.rows,'source':'test','output':self.temp.name}

    def tearDown(self):self.temp.cleanup()

    def calc(self,mode=PAIR_MODES[0],**kwargs):
        return calculate(self.features,['entity_id'],{},mode,Path(self.temp.name)/str(len(list(Path(self.temp.name).iterdir()))),**kwargs)

    def test_all_pair_counts_and_mean_match_brute_force(self):
        s=self.calc()
        within=[];between=[]
        for a,b in combinations(self.rows,2):
            score=sum(x!=y for x,y in zip(a['bitstream'],b['bitstream']))/4
            (within if a['labels']['entity_id']==b['labels']['entity_id'] else between).append(score)
        self.assertEqual((s['within_hd']['n'],s['between_hd']['n']),(4,6))
        self.assertAlmostEqual(s['within_hd']['mean'],np.mean(within))
        self.assertAlmostEqual(s['between_hd']['mean'],np.mean(between))

    def test_reference_pairings_match_explicit_brute_force(self):
        for mode,expected in [(PAIR_MODES[1],(3,3)),(PAIR_MODES[2],(0,1))]:
            with self.subTest(mode=mode):
                s=self.calc(mode)
                self.assertEqual((s['within_hd']['n'],s['between_hd']['n']),expected)
                refs={'A1','B1'}
                pairs=[(a,b) for a,b in combinations(self.rows,2)
                       if ((a['record_id'] in refs)!=(b['record_id'] in refs) if mode==PAIR_MODES[1]
                           else a['record_id'] in refs and b['record_id'] in refs)]
                scores=[sum(x!=y for x,y in zip(a['bitstream'],b['bitstream']))/4 for a,b in pairs if a['labels']['entity_id']!=b['labels']['entity_id']]
                self.assertAlmostEqual(s['between_hd']['mean'],np.mean(scores))

    def test_mim_18_record_expected_counts(self):
        self.features['records']=[record(f'C{i}_{c}',f'C{i}','0001',str(c)) for i in range(1,10) for c in (1,3)]
        for fields,expected in [(['entity_id'],(9,144)),(['condition_id'],(72,81))]:
            _,_,p=pairing_plan(self.features['records'],fields,{},PAIR_MODES[0])
            self.assertEqual((p['within_pairs'],p['between_pairs']),expected)
        _,_,p=pairing_plan(self.features['records'],['entity_id'],{'condition_id':['1']},PAIR_MODES[0])
        self.assertEqual((p['within_pairs'],p['between_pairs']),(0,36))

    def test_filters_are_or_within_field_and_across_fields(self):
        selected,excluded=select_records(self.rows,['entity_id'],{'condition_id':['1','3'],'entity_id':['B']})
        self.assertEqual([r['record_id'] for r in selected],['B1','B2'])
        self.assertEqual(excluded['不符合过滤条件'],3)

    def test_multiple_distance_blocks_match_brute_force(self):
        rng=np.random.default_rng(7)
        self.rows=[record(f'{i:03d}',str(i%7),''.join(map(str,rng.integers(0,2,8)))) for i in range(67)]
        self.features['records']=self.rows
        refs={f'{i:03d}' for i in range(7)}
        for mode in PAIR_MODES:
            values=[[],[]]
            for a,b in combinations(self.rows,2):
                if mode==PAIR_MODES[1] and ((a['record_id'] in refs)==(b['record_id'] in refs)):continue
                if mode==PAIR_MODES[2] and not (a['record_id'] in refs and b['record_id'] in refs):continue
                side=0 if a['labels']['entity_id']==b['labels']['entity_id'] else 1
                values[side].append(sum(x!=y for x,y in zip(a['bitstream'],b['bitstream']))/8)
            result=self.calc(mode)
            for stats,expected in zip((result['within_hd'],result['between_hd']),values):
                self.assertEqual(stats['n'],len(expected))
                if expected:self.assertAlmostEqual(stats['mean'],np.mean(expected))

    def test_failed_and_unsupported_rows_are_accounted_for(self):
        self.rows.extend([record('X','A','',status=FAILED),record('Y','A','',status=UNSUPPORTED)])
        selected,excluded=select_records(self.rows,['entity_id'],{})
        self.assertEqual(len(selected),5)
        self.assertEqual(excluded,{FAILED:1,UNSUPPORTED:1})

    def test_unknown_group_requires_explicit_opt_in(self):
        self.rows.append(record('X','','0101'))
        selected,excluded=select_records(self.rows,['entity_id'],{})
        self.assertEqual(len(selected),5)
        self.assertEqual(excluded['分组标签缺失'],1)
        _,groups,_=pairing_plan(self.rows,['entity_id'],{},PAIR_MODES[0],True)
        self.assertIn((UNKNOWN,),groups)

    def test_zero_numeric_label_is_not_missing(self):
        self.rows[0]['labels']['condition_id']=0
        selected,_=select_records(self.rows,['entity_id'],{'condition_id':['0']})
        self.assertEqual(len(selected),1)

    def test_no_plan_no_group_or_mode_is_refused(self):
        with self.assertRaises(ValueError):pairing_plan(self.rows,[],{},PAIR_MODES[0])
        with self.assertRaises(ValueError):pairing_plan(self.rows,['entity_id'],{},'')

    def test_mixed_algorithms_and_lengths_rejected(self):
        self.rows[0]['algorithm']='another'
        with self.assertRaises(ValueError):self.calc()
        self.rows[0]['algorithm']='test-4';self.rows[0]['bitstream']='1'
        with self.assertRaises(ValueError):self.calc()

    def test_empty_pair_set_is_null_not_zero(self):
        self.features['records']=[self.rows[0]]
        s=self.calc()
        self.assertIsNone(s['within_hd']['mean'])
        self.assertIsNone(s['between_hd']['mean'])
        self.assertIsNone(s['ENIB_model']['value'])

    def test_zero_variance_model_is_null(self):
        self.features['records']=[record('A','A','0000'),record('B','B','0011'),record('C','C','0101')]
        s=self.calc(PAIR_MODES[2])
        self.assertEqual(s['between_hd']['sample_variance'],0)
        self.assertIsNone(s['ENIB_model']['value'])

    def test_threshold_and_audit_outputs(self):
        s=self.calc(threshold=.25)
        self.assertEqual(s['label_frr']['trials'],4)
        self.assertEqual(s['label_far']['trials'],6)
        root=next(Path(self.temp.name).iterdir())
        for name in ['summary.json','selected_records.csv','group_summary.csv','distance_histogram.csv','report.md']:
            self.assertTrue((root/name).is_file())
        self.assertEqual(json.loads((root/'summary.json').read_text(encoding='utf-8'))['group_fields'],['entity_id'])

    def test_invalid_threshold_refused(self):
        for value in [-.01,1.01,float('nan')]:
            with self.assertRaises(ValueError):self.calc(threshold=value)

    def test_extraction_tracks_missing_and_corrupt_records_without_computing_metrics(self):
        root=Path(self.temp.name)/'custom';root.mkdir()
        image=root/'valid.png';Image.fromarray(np.arange(32*32,dtype=np.uint16).reshape(32,32)).save(image)
        digest=hashlib.sha256(image.read_bytes()).hexdigest()
        (root/'bad.png').write_bytes(b'not a valid image')
        with closing(sqlite3.connect(root/'labels.db')) as conn,conn:
            conn.execute('CREATE TABLE images(material_id,camera,round,image_path,sha256)')
            conn.executemany('INSERT INTO images VALUES(?,?,?,?,?)',[
                ('K1','Camera1','A','valid.png',digest),('K2','Camera1','A','missing.png',digest),
                ('K3','Camera1','A','bad.png',hashlib.sha256(b'not a valid image').hexdigest())])
        output=Path(self.temp.name)/'extracted'
        f=prepare(root,output,database_path=Path(self.temp.name)/'fingerprints.db')
        self.assertEqual(f['coverage'],{READY:1,FAILED:2})
        self.assertTrue(all(r['reason'] for r in f['records'] if r['status']==FAILED))
        self.assertTrue((output/'feature_status.csv').is_file())
        self.assertFalse((output/'summary.json').exists())
        self.assertFalse((output/'distance_histogram.csv').exists())


if __name__=='__main__':unittest.main()
