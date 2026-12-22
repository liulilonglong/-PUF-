import unittest
from scripts.feedback_view import focus_text,metric_overview,references_text


class FeedbackViewTests(unittest.TestCase):
    def test_focus_keeps_findings_and_actions_and_drops_limits_section(self):
        answer='## 一句话结论\n有初步区分趋势。\n## 关键发现\n- **差异较小**：8.54%。\n## 下一步\n固定相机。\n## 文献依据\n论文[L1]。\n## 解释边界\n尚无FAR。'
        focus=focus_text(answer)
        self.assertIn('8.54%',focus);self.assertIn('固定相机',focus)
        self.assertNotIn('尚无FAR',focus);self.assertNotIn('论文[L1]',focus)
        self.assertIn('论文[L1]',references_text(answer,{}))

    def test_overview_formats_numbers_without_changing_evidence(self):
        e={'analysis':{'within_hd':{'mean':.085364583333},'between_hd':{'mean':.497632879},
            'uniformity':{'mean':.497451953125},'ENIB_model':{'value':249.347814476},'label_far':None}}
        overview=metric_overview(e)
        self.assertIn('8.54%',overview);self.assertIn('49.76%',overview);self.assertIn('249.35',overview)
        self.assertIn('指纹中1的比例 49.75%',overview)
        self.assertNotIn('各占',overview)
        self.assertNotIn('FAR',overview)
        self.assertEqual(e['analysis']['within_hd']['mean'],.085364583333)

    def test_readable_focus_keeps_inference_examples_and_specific_advice(self):
        answer=('## 本次结果说明\n组内8.54%，变化较小。\n'
                '## 实验过程推测\n标签显示两台相机；推测每个样本被重复拍摄。\n'
                '## 实验改进建议\n优先一：固定Camera1，对照A/B/C的变化。\n'
                '## 文献依据\n只作方法参考[L1]，DOI:10.1234/example。')
        focus=focus_text(answer)
        for value in ('8.54%','推测每个样本','固定Camera1','A/B/C'):
            self.assertIn(value,focus)
        self.assertNotIn('DOI',focus)
        self.assertIn('10.1234/example',references_text(answer,{}))
        numbered=focus_text(answer.replace('## 实验过程推测','## 2. 实验过程推测'))
        self.assertIn('推测每个样本',numbered)

    def test_overview_handles_missing_estimates_and_only_available_error_rates(self):
        e={'analysis':{'within_hd':{'mean':None},'uniformity':{'mean':.36},
                       'label_far':None,'label_frr':{'rate':.02}}}
        text=metric_overview(e)
        self.assertIn('未估计',text);self.assertIn('36.00%',text)
        self.assertIn('标签误拒绝率 2.00%',text)

    def test_old_answer_excerpt_is_labelled_and_does_not_invent_verdict(self):
        answer='## 1. 本次比较实际说明什么\n原始结论。\n\n'+'较长论证。'*100+'\n## 3. 文献对照及可比性\n仅作参考。'
        focus=focus_text(answer)
        self.assertIn('旧版回答',focus);self.assertIn('原始结论',focus)
        self.assertNotIn('较长论证',focus);self.assertNotIn('仅作参考',focus)

    def test_references_match_both_citation_formats(self):
        e={'literature':{'records':[{'citation_id':'L1','title':'paper one','doi':'10.0000/test'}]}}
        for text in ('结论[L1]','结论[L1, DOI:10.0000/test]'):
            refs=references_text(text,e)
            self.assertIn('paper one',refs);self.assertIn('10.0000/test',refs)


if __name__=='__main__':unittest.main()
