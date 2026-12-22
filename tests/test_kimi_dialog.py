"""Exercise saved-feedback UI without any network request or visible window."""
import json
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from scripts.kimi_dialog import KimiUI
from scripts.kimi_prompt import FEEDBACK_FORMAT


ANSWER=('## 本次结果说明\n**重复变化小**：组内4.67%。\n\n'
        '## 实验过程推测\n标签包含样本与位置，推测分别重复采集；方向待确认。\n\n'
        '## 实验改进建议\n优先一：先固定位置，再比较同样本跨位置的变化。\n\n'
        '## 文献依据\n没有足够的方法证据，不编造文献支持。')


class KimiDialogTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.root.running=False
        self.temp=tempfile.TemporaryDirectory();self.output=Path(self.temp.name)
        self.panel=ttk.Frame(self.root);self.panel.app=self.root;self.panel.library_buttons=[]
        with patch('scripts.kimi_dialog.advisor.load_config',return_value={'api_key':''}):
            self.ui=KimiUI(self.panel,ttk.Frame(self.root),ttk.Frame(self.root))
        self.ui.set_result({'analysis_id':'test-analysis','fingerprint_database':'unused.db'},self.output)

    def tearDown(self):
        for timer in self.root.tk.call('after','info'):
            self.root.tk.call('after','cancel',timer)
        self.root.destroy();self.temp.cleanup()

    def widgets(self,parent):
        for child in parent.winfo_children():
            yield child
            yield from self.widgets(child)

    def open_saved(self,format_version):
        folder=self.output/'ai_feedback'/'saved';folder.mkdir(parents=True)
        record={'analysis_id':'test-analysis','created_at':'2026-12-13','answer':ANSWER,
                'structured_output':True,'literature_claims':[]}
        if format_version:record['feedback_format']=format_version
        (folder/'response.json').write_text(json.dumps(record,ensure_ascii=False),encoding='utf-8')
        evidence={'schema':'optical-puf-kimi-evidence-2','analysis':{'within_hd':{'mean':.0467}},
                  'literature':{'records':[]}}
        (folder/'evidence.json').write_text(json.dumps(evidence),encoding='utf-8')
        with patch('scripts.kimi_dialog.advisor.request_feedback',side_effect=AssertionError('must not call API')) as call:
            self.ui.open_feedback()
            windows=[w for w in self.widgets(self.root) if isinstance(w,tk.Toplevel)]
            self.assertEqual(len(windows),1)
            windows[0].withdraw();self.root.update_idletasks()
            call.assert_not_called()
        return list(self.widgets(windows[0]))

    def test_new_feedback_shows_inference_and_actions_with_readable_formatting(self):
        widgets=self.open_saved(FEEDBACK_FORMAT)
        texts=[w for w in widgets if isinstance(w,tk.Text)]
        self.assertEqual(len(texts),4)
        focus=texts[0].get('1.0','end')
        self.assertIn('推测分别重复采集',focus);self.assertIn('优先一',focus)
        self.assertNotIn('##',focus);self.assertNotIn('**',focus)
        self.assertTrue(texts[0].tag_ranges('heading'));self.assertTrue(texts[0].tag_ranges('bold'))
        labels=' '.join(str(w.cget('text')) for w in widgets if isinstance(w,ttk.Label))
        self.assertIn('未发送新请求',labels)
        self.assertNotIn('已载入旧版反馈',labels)

    def test_old_feedback_is_marked_and_can_be_read_without_key(self):
        widgets=self.open_saved(None)
        labels=' '.join(str(w.cget('text')) for w in widgets if isinstance(w,ttk.Label))
        self.assertIn('旧版反馈',labels)
        self.assertIn('重新分析',labels)


if __name__=='__main__':unittest.main()
