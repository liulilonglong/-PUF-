import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from scripts import kimi_advisor as ai,fingerprint_store as store


class KimiAdvisorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.config={**ai.DEFAULTS,'api_key':'unit-test-secret'}

    def tearDown(self):self.temp.cleanup()

    def evidence(self,readme='条件1与3为不同拍摄条件。',profile=None):
        root=self.base/'source';root.mkdir();(root/'README.md').write_text(readme,encoding='utf-8')
        profile=profile or {'algorithm':'mim-v1.0','parameters':{'ones':128,'threshold_offset':0}}
        key=store.digest(profile);db=self.base/'fingerprints.db'
        rows=[{'record_id':str(i),'labels':{'entity_id':'C1','condition_id':str(i),'forced_balance':'true'},
            'path':f'{i}.png','status':'成功','reason':'','bitstream':'01'*128,'algorithm':'mim-v1.0','processing_config_id':key} for i in (1,3)]
        value=store.store_features({'source':str(root),'kind':'mim','records':rows,'coverage':{'成功':2},
            'metadata':{'specimen':{'what':'MIM'},'unknowns':['光强数值未知']},'output':str(self.base/'extract'),
            'processing_profiles':{key:profile},'provenance':'native'},db)
        summary={'group_fields':['condition_id'],'filters':{},'pairing_mode':'全部无序两两比较','include_unknown':False,
            'threshold':None,'allow_mixed':False,'within_hd':{'n':0,'mean':None},'between_hd':{'n':1,'mean':0},
            'feature_output':str(self.base/'extract'),'source':str(root),'bit_length':256,
            'extraction_run_ids':value['extraction_run_ids']}
        aid=store.save_analysis(db,summary,value['records'],[True,True],self.base/'analysis')
        return ai.build_evidence(db,aid),db,aid

    def test_evidence_uses_saved_members_profiles_labels_and_papers_without_bits(self):
        evidence,db,aid=self.evidence()
        self.assertEqual(evidence['analysis_id'],aid)
        self.assertEqual(evidence['selected_responses'],2)
        self.assertEqual(evidence['condition_value_counts']['entity_id']['value_counts'],{'C1':2})
        self.assertTrue(evidence['processing_profiles'])
        literature=evidence['literature']
        self.assertTrue(0<len(literature['records'])<=12)
        self.assertGreaterEqual(literature['catalog']['papers_total'],10)
        self.assertTrue(literature['catalog']['categories'])
        for record in literature['records']:
            self.assertTrue(record['citation_id'].startswith('L'))
            for metric in record['metrics']:
                if metric.get('mean_value') is not None:
                    self.assertTrue(metric['source_locator'])
                    self.assertTrue(metric['evidence_token'])
        self.assertTrue(any('实物身份' in w for w in evidence['detected_limits']))
        self.assertTrue(any('强制平衡' in w for w in evidence['detected_limits']))
        self.assertTrue(any('阈值' in w for w in evidence['detected_limits']))
        text=json.dumps(evidence,ensure_ascii=False)
        self.assertNotIn('01'*128,text)
        self.assertNotIn(str(self.base),text)
        self.assertNotIn('bitstream',text)
        self.assertIn('光强数值未知',text)
        brief=evidence['readable_experiment']
        self.assertEqual(brief['已记录的分类标准']['分组标签'],['实验条件'])
        self.assertEqual(brief['已记录的分类标准']['实际组数'],2)
        self.assertEqual(brief['分组示例'][0]['响应数'],1)

    def test_missing_literature_preserves_no_evidence_status(self):
        self.assertEqual(ai.literature_evidence(self.base/'missing.db')['records'],[])

    def test_complete_readme_and_processing_parameters_are_preserved(self):
        readme='同一实物不同位置不等于独立器件。'*1100+'末尾实验限定'
        profile={'algorithm':'mim-v1.0','parameters':{'selected_indices':list(range(300))}}
        e,db,aid=self.evidence(readme,profile)
        self.assertEqual(e['experiment_readme'],readme)
        self.assertEqual(next(iter(e['processing_profiles'].values()))['parameters']['selected_indices'],list(range(300)))
        self.assertFalse(e['statistical_context']['identity_verified'])
        self.assertIn('match',e['literature']['records'][0])

    def test_structured_response_is_audited_and_saved_without_another_request(self):
        evidence,db,aid=self.evidence();calls=[]
        def opener(req,timeout):
            calls.append(1)
            answer={'answer':'## 一句话结论\n请先核验物理身份。','literature_claims':[]}
            return io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps(answer)},'finish_reason':'stop'}]}).encode())
        result=ai.request_feedback(evidence,self.config,opener=opener)
        folder=ai.save_feedback(self.base/'output',evidence,result,self.config)
        self.assertEqual(calls,[1]);self.assertTrue(result['structured_output'])
        self.assertEqual(result['feedback_format'],ai.FEEDBACK_FORMAT)
        self.assertEqual(json.loads((folder/'citation_audit.json').read_text())['status'],'passed')
        self.assertTrue((folder/'citation_audit.md').is_file())

    def test_multiple_extraction_batches_keep_both_original_experiment_snapshots(self):
        e,db,aid=self.evidence('第一批：光强固定。')
        with store.connection(db) as c:
            summary=json.loads(c.execute('SELECT summary_json FROM analysis_runs WHERE analysis_id=?',(aid,)).fetchone()[0])
        first=summary['extraction_run_ids']
        profile={'algorithm':'mim-v1.0','parameters':{'threshold_offset':10}}
        key=store.digest(profile)
        root=self.base/'source';(root/'README.md').write_text('第二批：增加曝光时间。',encoding='utf-8')
        rows=[{'record_id':str(i),'labels':{'entity_id':'C1','condition_id':str(i)},'path':f'{i}.png',
               'status':'成功','reason':'','bitstream':'10'*128,'algorithm':'mim-v1.0','processing_config_id':key} for i in (1,3)]
        second=store.store_features({'source':str(root),'kind':'mim','records':rows,'coverage':{'成功':2},
            'metadata':{'conditions':{'exposure':'increased'}},'output':str(self.base/'extract2'),
            'processing_profiles':{key:profile},'provenance':'native'},db)
        summary['extraction_run_ids']=first+second['extraction_run_ids']
        loaded=store.load_runs(db,summary['extraction_run_ids'])
        aid2=store.save_analysis(db,summary,loaded['records'],[True]*4,self.base/'analysis2')
        combined=ai.build_evidence(db,aid2)
        self.assertEqual(len(combined['extraction_batches']),2)
        self.assertIn('第一批',combined['experiment_readme']);self.assertIn('第二批',combined['experiment_readme'])
        self.assertEqual(combined['extraction_batches'][1]['experiment']['conditions']['exposure'],'increased')

    def test_configuration_never_persists_key(self):
        p=self.base/'config.json';ai.save_config(self.config,p)
        self.assertNotIn('unit-test-secret',p.read_text())
        with patch.dict(os.environ,{'MOONSHOT_API_KEY':'env-key'},clear=True):
            self.assertEqual(ai.load_config(p)['api_key'],'env-key')
        with self.assertRaises(ValueError):ai.validate_config({**self.config,'base_url':'http://example.com/v1'})

    def test_request_posts_evidence_and_reads_response(self):
        evidence,_,_=self.evidence();seen=[]
        def opener(req,timeout):
            seen.append(req)
            return io.BytesIO(json.dumps({'id':'mock','model':'test-model','usage':{'total_tokens':30},
                'choices':[{'message':{'content':'先按实物身份分组，再评价稳定性。[L1]'},'finish_reason':'stop'}]}).encode())
        result=ai.request_feedback(evidence,self.config,opener=opener)
        self.assertIn('实物身份',result['answer'])
        payload=json.loads(seen[0].data)
        self.assertEqual(payload['model'],self.config['model'])
        self.assertEqual(json.loads(payload['messages'][1]['content'])['analysis_id'],evidence['analysis_id'])
        self.assertIn('实验过程推测',payload['messages'][0]['content'])
        self.assertIn('readable_experiment',json.loads(payload['messages'][1]['content']))
        self.assertNotIn('unit-test-secret',seen[0].data.decode())
        folder=ai.save_feedback(self.base/'output',evidence,result,self.config)
        self.assertTrue((folder/'feedback.md').exists())
        self.assertEqual(json.loads((folder/'response.json').read_text())['analysis_id'],evidence['analysis_id'])
        self.assertTrue(all('unit-test-secret' not in p.read_text(encoding='utf-8') for p in folder.iterdir()))

    def test_http_errors_and_cancel_do_not_leak_key_or_retry(self):
        count=[]
        def opener(req,timeout):
            count.append(1);raise HTTPError(req.full_url,401,'unauthorized',{},None)
        with self.assertRaisesRegex(ValueError,'401'):ai.request_feedback({},self.config,opener=opener)
        self.assertEqual(len(count),1)
        event=threading.Event();event.set()
        with self.assertRaisesRegex(ValueError,'停止'):ai.request_feedback({},self.config,event,opener)
        self.assertEqual(len(count),1)

    def test_empty_and_truncated_answers(self):
        def opener(req,timeout):return io.BytesIO(b'{"choices":[{"message":{"content":""}}]}')
        with self.assertRaisesRegex(ValueError,'有效回答'):ai.request_feedback({},self.config,opener=opener)
        def truncated(req,timeout):return io.BytesIO(b'{"choices":[{"message":{"content":"partial"},"finish_reason":"length"}]}')
        self.assertTrue(ai.request_feedback({},self.config,opener=truncated)['truncated'])


if __name__=='__main__':unittest.main()
