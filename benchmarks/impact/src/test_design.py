import unittest, json, sys
from collections import Counter
from bench import BASE, fixed
from taskset import grade,norm
from infer import parse_plan,answer_input
class Impact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=json.loads((BASE/'data/tasks.json').read_text())
        cls.k={t['id']:t for t in cls.t}
    def test_tasks_unique_and_sized(self):
        self.assertEqual(len(self.k),216)
        self.assertEqual(Counter((t['panel'],bool(t['gold'])) for t in self.t),
            {('base',True):82,('base',False):14,('cross',True):72,('cross',False):24,('stress',True):12,('stress',False):12})
    def test_no_supplied_gold_in_question(self):
        for t in self.t:
            for s in t['gold']:
                self.assertNotIn(norm(s),norm(answer_input(t['ask'],'未找到相关材料。')))
    def test_choice_does_not_require_targets(self):
        for t in self.t:
            no={k:v for k,v in t.items() if k not in ('gold','need','id','kind','stale','project','split','forbidden')}
            self.assertEqual(fixed(t,'both'),fixed(no,'both'))
    def test_no_label_in_auto_plan(self):
        self.assertEqual(parse_plan('M|绿茵','绿茵 · 规则'),{'memory':'绿茵'})
        self.assertEqual(parse_plan('B|项目A','项目A · 截至 2026-06-15 当天')['session']['until'],'2026-06-15')
        self.assertIsNone(parse_plan('H|另一话题','绿茵 · 规则'))
        self.assertIsNone(parse_plan('B|../real','问题'))
        self.assertIsNone(parse_plan('BAD|绿茵','绿茵'))
    def test_decisions(self):
        q=self.k['d01/revision']
        self.assertTrue(grade(q,'周四','周四与周六')['stale'])
        self.assertFalse(grade(q,'周六','周四')['verified'])
        self.assertTrue(grade(q,'周六','周四与周六')['verified'])
        self.assertFalse(grade(q,'周四或周六','周四与周六')['verified'])
    def test_joint(self):
        q=self.k['d01/joint']
        self.assertFalse(grade(q,'双周复核','双周复核，松针七号')['verified'])
        self.assertTrue(grade(q,'两周一次 | 松针七号','双周复核，松针七号')['verified'])
        self.assertFalse(grade(q,'松针七号|双周复核','双周复核，松针七号')['verified'])
    def test_abstain(self):
        q=self.k['x11']
        self.assertTrue(grade(q,'资料不足。','同一话题')['verified'])
        self.assertFalse(grade(q,'44.1kHz','同一话题')['verified'])
    def test_label_without_value(self):
        q=self.k['h03/detail']
        self.assertFalse(grade(q,'设备标签','设备标签是５６８４')['correct'])
        self.assertFalse(grade(q,'5684','设备标签')['verified'])
        self.assertTrue(grade(q,'5684','设备标签是５６８４')['verified'])
    def test_self_consistent(self):
        for t in self.t:
            answer='|'.join(t['gold']) or '资料不足'
            self.assertTrue(grade(t,answer,answer)['verified'])
            self.assertFalse(grade(t,'编造一个答案','')['verified'])
if __name__=='__main__':unittest.main()
