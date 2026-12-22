import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from scripts.literature_matching import retrieve,compatibility,experiment_query


class LiteratureMatchingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'papers.db'
        with closing(sqlite3.connect(self.path)) as c:
            c.executescript('''CREATE TABLE papers(id INTEGER,title TEXT,doi TEXT,publication_year INTEGER,source_url TEXT);
                CREATE TABLE records(id INTEGER,paper_id INTEGER,material TEXT,puf_type TEXT,application TEXT,
                    condition TEXT,notes TEXT,bit_length INTEGER,alphabet_size INTEGER);
                CREATE TABLE metrics(record_id INTEGER,name TEXT,mean_value REAL,value_unit TEXT,
                    source_locator TEXT,evidence_token TEXT,evidence_context TEXT,notes TEXT,
                    null_reason TEXT,count_note TEXT,extraction_method TEXT,repeated_cycles INTEGER);
                CREATE TABLE alternative_reports(record_id INTEGER,metric_name TEXT,value REAL,source_locator TEXT,explanation TEXT);
                CREATE TABLE documentation(topic TEXT,explanation TEXT);''')
            for pid,title,doi,material,bits in (
                (1,'FAMOS cardboard surface texture','10.1234/famos','纸盒',256),
                (2,'Optical fiber spectral authentication','10.1234/fiber','光纤',256),
                (3,'Multilevel liquid crystal speckle','10.1234/speckle','液晶',7056),
                (4,'Paper packaging texture DCT','10.1234/paper','纸板',256),
            ):
                c.execute('INSERT INTO papers VALUES(?,?,?,?,?)',(pid,title,doi,2026 if pid==2 else 2012,'https://doi.org/'+doi))
                c.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)',
                    (pid,pid,material,'光谱' if pid==2 else '图片','身份认证','同挑战重复采集','【类别】测试',bits,2))
                c.execute('INSERT INTO metrics VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (pid,'intra_hd',None if pid==1 else .03,'fraction_0_1','Fig.1','0.03',
                     '完整的实验限定。'*100,'不能混入其他通道。'*30,'原文没有统一值' if pid==1 else None,
                     '20个实物，每个重复10次；不是200个独立实物','reported',10))
            c.execute('INSERT INTO alternative_reports VALUES(?,?,?,?,?)',(4,'intra_hd',.031,'Table1','另一报告，不能覆盖主值'))
            c.commit()

    def tearDown(self):self.temp.cleanup()

    def query(self,kind,doi=None):
        return {'dataset_metadata':[{'kind':kind,'experiment':{'paper_doi':doi}}],
                'processing_profiles':{'cfg':{'algorithm':'famos-dct-sign-v1.0' if kind=='famos' else 'other'}},
                'statistical_context':{'bit_length':256,'alphabet':2,'group_fields':['entity_id']}}

    def test_matching_changes_with_experiment_and_includes_missing_numeric_same_source(self):
        texture=retrieve(self.path,experiment=self.query('famos','10.1234/famos'))
        fiber=retrieve(self.path,experiment=self.query('zenodo_fiber'))
        self.assertEqual(texture['records'][0]['id'],1)
        self.assertEqual(fiber['records'][0]['id'],2)
        self.assertNotIn(2,[r['id'] for r in texture['records']])
        self.assertIn('同源',texture['records'][0]['match']['role'])
        self.assertFalse(texture['retrieval']['fallback'])

    def test_long_context_missing_reasons_counts_and_alternative_reports_survive(self):
        result=retrieve(self.path,experiment=self.query('famos'))
        rows={r['id']:r for r in result['records']}
        metric=rows[4]['metrics'][0]
        self.assertEqual(metric['evidence_context'],'完整的实验限定。'*100)
        self.assertEqual(metric['notes'],'不能混入其他通道。'*30)
        self.assertEqual(metric['repeated_cycles'],10)
        self.assertIn('不是200',metric['count_note'])
        self.assertEqual(rows[4]['alternative_reports'][0]['value'],.031)
        self.assertEqual(rows[1]['metrics'][0]['null_reason'],'原文没有统一值')

    def test_missing_library_and_no_match_are_explicit(self):
        missing=retrieve(self.path.with_name('missing.db'))
        self.assertEqual(missing['records'],[]);self.assertEqual(missing['interpretation_rules'],[])
        result=retrieve(self.path,experiment={'experiment_readme':'未定义实验'})
        self.assertTrue(result['retrieval']['fallback'])
        self.assertTrue(all(r['match']['role']=='方法背景' for r in result['records']))

    def test_bit_length_equal_does_not_establish_physical_comparability(self):
        row={'bit_length':256,'alphabet_size':2,'condition':'同一位置重复采集'}
        result=compatibility(row,{'bit_length':256,'alphabet':2,'group_fields':['entity_id']})
        self.assertFalse(result['quantitative_comparison_allowed'])
        self.assertIn('信息不足',result['status'])
        self.assertIn('差异',compatibility(row,{'bit_length':768,'alphabet':2})['status'])

    def test_library_is_read_only(self):
        before=self.path.read_bytes();retrieve(self.path,experiment=self.query('famos'))
        self.assertEqual(before,self.path.read_bytes())

    def test_generic_parameter_wording_and_metadata_field_names_are_not_modality(self):
        q=experiment_query({'dataset_metadata':[{'kind':'custom','experiment':{'paper_doi':'10.1234/example'}}],
            'processing_profiles':{'cfg':{'algorithm':'gray128-dct-sign',
                'parameters':{'bit_order':'coefficient sequence / spectral comparison sequence'}}}})
        self.assertEqual(q['families'],[])
        self.assertNotIn('paper',q['materials'])
        self.assertIn('dct',q['codings'])

    def test_exclusion_note_and_readme_reference_do_not_establish_same_source(self):
        with closing(sqlite3.connect(self.path)) as c:
            c.execute("UPDATE records SET notes='此数值不是FAMOS的结果' WHERE id=2");c.commit()
        e=self.query('famos');e['experiment_readme']='可以另看文献10.1234/fiber。'
        r=retrieve(self.path,experiment=e)
        self.assertNotIn(2,[p['id'] for p in r['records']])


if __name__=='__main__':unittest.main()
