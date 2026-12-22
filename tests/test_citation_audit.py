import json
import unittest
from scripts.citation_audit import audit_feedback,decode_answer


def evidence():
    return {'literature':{'records':[{'citation_id':'L1','title':'A paper','doi':'10.1234/test',
        'metrics':[{'name':'intra_hd','mean_value':.0309,'standard_deviation':.019,
                    'min_value':None,'value_unit':'fraction_0_1','source_page':8,
                    'source_locator':'Fig.5c','evidence_token':'0.0309',
                    'evidence_context':'The mean Intra-HD is 0.0309 (SD 0.019), from 30 cards.'}]}]}}


def result():
    return {'answer':'## 文献依据\n\n只作案例：Intra-HD为3.09% [L1][E1]，DOI:10.1234/test，Fig.5c。',
            'structured_output':True,'literature_claims':[{'claim_id':'E1','citation_id':'L1',
                'metric':'intra_hd','field':'mean_value','value':.0309,'unit':'fraction_0_1',
                'display_value':'3.09%','doi':'10.1234/test','source_page':8,
                'source_locator':'Fig.5c','evidence_token':'0.0309'}]}


class CitationAuditTests(unittest.TestCase):
    def test_correct_value_percent_and_source_match(self):
        audit=audit_feedback(evidence(),result())
        self.assertEqual(audit['status'],'passed',audit)
        self.assertEqual(audit['matched_claims'],1)

    def test_wrong_value_unit_locator_token_or_doi_are_detected(self):
        for key,value in [('value',.309),('unit','effective_bits'),('source_locator','Fig.99'),
                          ('source_page',99),('evidence_token','0.309'),('doi','10.1234/wrong')]:
            with self.subTest(key=key):
                r=result();r['literature_claims'][0][key]=value
                self.assertEqual(audit_feedback(evidence(),r)['status'],'failed')

    def test_incorrect_percent_conversion_is_not_accepted(self):
        r=result();r['answer']=r['answer'].replace('3.09%','30.90%');r['literature_claims'][0]['display_value']='30.90%'
        self.assertEqual(audit_feedback(evidence(),r)['failed_claims'],1)

    def test_unregistered_numeric_claim_stays_unverified(self):
        r=result();r['literature_claims']=[]
        audit=audit_feedback(evidence(),r)
        self.assertEqual(audit['status'],'needs_review')
        self.assertTrue(any('未登记' in x for x in audit['issues']))

    def test_null_mean_not_converted_to_range_endpoint(self):
        r=result();r['literature_claims'][0]['field']='min_value'
        audit=audit_feedback(evidence(),r)
        self.assertEqual(audit['status'],'failed')
        self.assertTrue(any('缺失值' in e for e in audit['claims'][0]['errors']))

    def test_unknown_and_combined_citation_ids(self):
        r=result();r['answer']+='\n\n还有[L1, L999]。'
        self.assertEqual(audit_feedback(evidence(),r)['unknown_citation_ids'],['L999'])

    def test_malformed_or_legacy_output_is_retained_and_flagged(self):
        raw='旧版分析，论文[L1]。'
        r=decode_answer(raw);self.assertEqual(r['answer'],raw)
        self.assertEqual(audit_feedback(evidence(),r)['status'],'needs_review')
        r=decode_answer('```json\n'+json.dumps(result(),ensure_ascii=False)+'\n```')
        self.assertTrue(r['structured_output']);self.assertEqual(r['answer'],result()['answer'])

    def test_source_token_missing_in_context_does_not_pass(self):
        e=evidence();e['literature']['records'][0]['metrics'][0]['evidence_context']='无原值的摘要'
        self.assertEqual(audit_feedback(e,result())['status'],'failed')

    def test_incorrect_database_value_is_not_verified_by_an_unrelated_token(self):
        e=evidence();e['literature']['records'][0]['metrics'][0]['mean_value']=.08
        r=result();r['literature_claims'][0].update(value=.08,display_value='8.00%')
        r['answer']=r['answer'].replace('3.09%','8.00%')
        audit=audit_feedback(e,r)
        self.assertEqual(audit['status'],'failed')
        self.assertTrue(any('字段原值' in x for x in audit['claims'][0]['errors']))

    def test_body_doi_disagreement_cannot_hide_behind_correct_claim(self):
        r=result();r['answer']=r['answer'].replace('10.1234/test','10.1234/other')
        self.assertEqual(audit_feedback(evidence(),r)['status'],'failed')

    def test_body_figure_disagreement_cannot_hide_behind_correct_claim(self):
        r=result();r['answer']=r['answer'].replace('Fig.5c','Fig.99')
        self.assertEqual(audit_feedback(evidence(),r)['status'],'failed')

    def test_duplicate_or_unused_anchor_and_wrong_body_value_fail(self):
        for mode in ('duplicate','unused','body'):
            r=result()
            if mode=='duplicate':r['literature_claims']*=2
            elif mode=='unused':r['literature_claims'][0]['claim_id']='E2'
            else:r['answer']=r['answer'].replace('3.09%','8.00%')
            self.assertEqual(audit_feedback(evidence(),r)['status'],'failed')

    def test_untrusted_claim_types_are_flagged_without_crashing(self):
        r=result();r['literature_claims']=[None,{'citation_id':{},'claim_id':[]},
            {**r['literature_claims'][0],'field':{}}]
        self.assertEqual(audit_feedback(evidence(),r)['status'],'failed')


if __name__=='__main__':unittest.main()
