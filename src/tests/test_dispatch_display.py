import unittest

from scripts.dispatch_display import findings
from scripts.local_rag_pilot import render


class DispatchDisplayTest(unittest.TestCase):
    def test_conflict_keeps_draft_collapsed(self):
        review = dict(claim_status='conflict', rows=[dict(
            detail=dict(result='action_conflict', evidence=dict(id='E1', quote='<原文>')),
            missing=['晋书'], direct={})])
        row = dict(question='问题', review=review, answer=dict(status='answer',
                   claims=[dict(text='<错误草稿>', evidence_ids=['E1'])]))
        ref = dict(id='E1', title='卷', heading='传', layer='body', quote='<原文>',
                   revision_id=12, edition='版本', source_url='', ranges=[[1, 0, 4]])
        html = render(dict(packet=dict(evidence=[ref]), results=[row]))
        self.assertIn('回答与引用不符', html)
        self.assertIn('href="#E1"', html)
        self.assertIn('id="E1"', html)
        self.assertNotIn('<原文>', html)
        self.assertNotIn('<错误草稿>', html)
        self.assertIn('&lt;错误草稿&gt;', html.split('<details>')[1].split('</details>')[0])

    def test_source_labels(self):
        source = dict(book='B', quote='原句', destination='via_garrison',
                      envoy='later_short_form_only', scene='城')
        review = dict(claim_status='partial', rows=[dict(
            detail=dict(result='partial', by_source=[source]), direct={'B': ['E7']}, missing=[])])
        html = findings(review, [dict(id='E7', title='乙书')])
        for note in ['乙书', 'href="#E7"', '仅见简称', '推断', '仍需其他原文']:
            self.assertIn(note, html)
