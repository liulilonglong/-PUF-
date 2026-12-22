import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
import numpy as np
from PIL import Image
from pathlib import Path

from scripts import fingerprint_store as store
from scripts.general_analysis import calculate,pairing_plan,PAIR_MODES


class FingerprintStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.source=self.base/'source';self.source.mkdir();self.db=self.base/'fingerprints.db'
        (self.source/'README.md').write_text('实验说明：同一标签代表实物身份。',encoding='utf-8')

    def tearDown(self):self.temp.cleanup()

    def features(self,threshold=0):
        profile={'algorithm':'test256','parameters':{'threshold':threshold},'provenance':'native'}
        config_id=store.digest(profile)
        rows=[]
        for name,entity,bits in [('A1','A','0'*256),('A2','A','1'*16+'0'*240),('B1','B','1'*256),('B2','B','0'*16+'1'*240)]:
            path=self.source/(name+'.png');path.write_bytes(name.encode())
            rows.append({'record_id':name,'labels':{'entity_id':entity,'processing_threshold_offset':threshold},
                'path':path.name,'archive':None,'member':None,'variable':None,'status':'成功','reason':'',
                'bitstream':bits,'algorithm':'test256','processing_config_id':config_id,
                'observed_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'processing_details':{'actual_threshold':threshold}})
        return {'source':str(self.source),'kind':'custom','metadata':{'experiment':'unit test'},'records':rows,
            'coverage':{'成功':4},'output':str(self.base/'extracted'),'processing_options':{'name':f'配置{threshold}'},
            'processing_profiles':{config_id:profile},'provenance':'native'}

    def counts(self,table):
        with store.connection(self.db) as conn:return conn.execute('SELECT count(*) FROM '+table).fetchone()[0]

    def test_empty_library_does_not_create_database_on_read(self):
        self.assertFalse(self.db.exists())
        self.assertEqual(store.list_runs(self.db),[])
        self.assertFalse(self.db.exists())

    def test_bitstrings_labels_params_and_source_hash_persist(self):
        result=store.store_features(self.features(),self.db)
        loaded=store.load_runs(self.db,result['extraction_run_ids'])
        self.assertEqual(len(loaded['records']),4)
        self.assertTrue(all(len(r['bitstream'])==256 and r['fingerprint_id'] and r['source_id'] for r in loaded['records']))
        self.assertIn('实验说明',loaded['metadata']['_readme_text'])
        self.assertEqual(next(iter(loaded['processing_profiles'].values()))['parameters'],{'threshold':0})
        with store.connection(self.db) as conn:
            self.assertTrue(all(r[0] for r in conn.execute('SELECT source_sha256 FROM source_records')))

    def test_exact_repeat_is_deduplicated_with_separate_run_history(self):
        a=store.store_features(self.features(),self.db);b=store.store_features(self.features(),self.db)
        self.assertEqual(self.counts('fingerprints'),4)
        self.assertEqual(self.counts('source_records'),4)
        self.assertEqual(self.counts('extraction_runs'),2)
        self.assertEqual(len(store.load_runs(self.db,a['extraction_run_ids']+b['extraction_run_ids'])['records']),4)

    def test_changed_processing_config_preserves_both_versions_of_same_source(self):
        a=store.store_features(self.features(0),self.db);b=store.store_features(self.features(10),self.db)
        self.assertEqual(self.counts('fingerprints'),8)
        self.assertEqual(self.counts('source_records'),4)
        self.assertEqual(self.counts('processing_configs'),2)
        both=store.load_runs(self.db,a['extraction_run_ids']+b['extraction_run_ids'])
        self.assertEqual(len({r['record_id'] for r in both['records']}),8)
        with self.assertRaises(ValueError):pairing_plan(both['records'],['entity_id'],{},PAIR_MODES[0])
        self.assertEqual(pairing_plan(both['records'],['entity_id'],{},PAIR_MODES[0],allow_mixed=True)[2]['records'],8)

    def test_invalid_success_rolls_back_whole_batch(self):
        features=self.features();features['records'][-1]['bitstream']='0101'
        with self.assertRaises(ValueError):store.store_features(features,self.db)
        self.assertEqual(self.counts('fingerprints'),0)
        self.assertEqual(self.counts('extraction_runs'),0)

    def test_failures_have_no_fabricated_bitstream(self):
        features=self.features();features['records'][0].update(status='失败',reason='no ROI',bitstream='')
        features['coverage']={'成功':3,'失败':1}
        store.store_features(features,self.db)
        with store.connection(self.db) as conn:
            self.assertEqual(tuple(conn.execute("SELECT bitstream,bit_length FROM fingerprints WHERE status='失败'").fetchone()),(None,None))

    def test_analysis_reads_db_instead_of_tampered_memory_and_replays_without_sources(self):
        value=store.store_features(self.features(),self.db)
        loaded=store.load_runs(self.db,value['extraction_run_ids'])
        for row in loaded['records']:row['bitstream']='0'*256
        s=calculate(loaded,['entity_id'],{},PAIR_MODES[0],self.base/'analysis',threshold=.1)
        self.assertGreater(s['between_hd']['mean'],.8)
        self.assertEqual(self.counts('analysis_members'),4)
        for path in self.source.iterdir():path.unlink()
        replay=store.replay_analysis(self.db,s['analysis_id'],self.base/'replayed')
        for key in ('within_hd','between_hd','uniformity','ENIB_model','label_far','label_frr'):
            self.assertEqual(s[key],replay[key])
        self.assertEqual(self.counts('analysis_runs'),2)

    def test_legacy_missing_parameters_are_explicitly_unknown(self):
        features=self.features();features.pop('processing_profiles');features.pop('provenance');features.pop('processing_options')
        path=self.base/'features.json';path.write_text(json.dumps(features),encoding='utf-8')
        imported=store.import_legacy(path,self.db)
        loaded=store.load_runs(self.db,imported['extraction_run_ids'])
        self.assertTrue(all(p['provenance']=='legacy_partial' for p in loaded['processing_profiles'].values()))
        self.assertEqual(store.list_runs(self.db)[0]['provenance'],'legacy_partial')

    def test_does_not_overwrite_a_label_database(self):
        conn=sqlite3.connect(self.db);conn.execute('CREATE TABLE images(id)');conn.close()
        before=self.db.read_bytes()
        with self.assertRaises(ValueError):store.store_features(self.features(),self.db)
        self.assertEqual(before,self.db.read_bytes())

    def test_real_extraction_parameter_changes_create_new_codes_and_preserve_sources(self):
        from scripts.general_analysis import prepare
        root=self.base/'custom';root.mkdir()
        image=root/'one.png'
        Image.fromarray(np.random.default_rng(3).integers(0,65536,(128,128),dtype=np.uint16)).save(image)
        conn=sqlite3.connect(root/'labels.db');conn.execute('CREATE TABLE images(material_id,camera,round,image_path,sha256)')
        conn.execute('INSERT INTO images VALUES(?,?,?,?,?)',('K1','Camera1','A',image.name,hashlib.sha256(image.read_bytes()).hexdigest()));conn.commit();conn.close()
        a=prepare(root,self.base/'default',database_path=self.db)
        b=prepare(root,self.base/'changed',options={'name':'高阈值','dct_threshold':1e9},database_path=self.db)
        self.assertNotEqual(a['records'][0]['bitstream'],b['records'][0]['bitstream'])
        self.assertEqual(a['records'][0]['source_id'],b['records'][0]['source_id'])
        self.assertNotEqual(a['records'][0]['processing_config_id'],b['records'][0]['processing_config_id'])
        self.assertEqual(self.counts('implementations'),1)
        self.assertEqual(self.counts('fingerprints'),2)


if __name__=='__main__':unittest.main()
