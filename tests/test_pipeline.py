"""出图链路测试：真开 AutoCAD 内核跑一遍（没有 AutoCAD 就跳过）。"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img2acd import execute as X
from img2acd.config import find_acad
from img2acd.plan import Plan, Step, to_drawing

ACAD = find_acad()
HAS_CORE = bool(ACAD.console)


@unittest.skipUnless(HAS_CORE, "本机没有 accoreconsole，跳过出图测试")
class TestExecute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plan = Plan(
            title="单测-带孔板",
            layers=[{"name": "OUTLINE", "color": 7},
                    {"name": "CENTER", "color": 1},
                    {"name": "TEXT", "color": 3}],
        )
        plan.steps = [
            Step(op="line", layer="CENTER", points=[[100, 500], [900, 500]]),
            Step(op="rect", layer="OUTLINE", corner=[150, 200], corner2=[850, 800]),
            Step(op="circle", layer="OUTLINE", center=[500, 500], radius=90),
            Step(op="arc", layer="OUTLINE", center=[500, 500], radius=160, start=200, end=340),
            Step(op="text", layer="TEXT", text="支座A型", at=[150, 900], height=8),
        ]
        for i, s in enumerate(plan.steps, 1):
            s.id = i
        to_drawing(plan, 400)
        cls.plan = plan
        cls.dir = tempfile.mkdtemp(prefix="img2acd-test-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def _run(self, fmt):
        dst = os.path.join(self.dir, f"out.{fmt}")
        res = X.execute(self.plan, dst, fmt=fmt, units="mm",
                        cfg=None, engine="core", verify=True)
        self.assertTrue(res.ok, msg=f"{fmt} 出图失败：{res.error}\n" + "\n".join(res.log[-15:]))
        self.assertTrue(os.path.isfile(res.path))
        self.assertGreater(os.path.getsize(res.path), 1000)
        with open(res.path, "rb") as f:
            self.assertRegex(f.read(6), rb"^AC10\d\d")
        return res

    def test_dwg(self):
        res = self._run("dwg")
        self.assertEqual(res.entities, 5, "实体数应与步骤数一致")
        self.assertEqual(res.audit_errors, 0)

    def test_dwt(self):
        res = self._run("dwt")
        self.assertEqual(res.audit_errors, 0)

    def test_layer_assignment(self):
        res = self._run("dwg")
        info = X.inspect_drawing(res.path)
        self.assertIsNotNone(info)
        self.assertEqual(sorted(info["layers"]), ["CENTER", "OUTLINE", "TEXT"])


class TestScriptText(unittest.TestCase):
    def test_chinese_text_is_gbk(self):
        p = Plan(steps=[Step(op="text", layer="TEXT", text="中文", at=[1, 1], height=5)])
        arr = __import__("img2acd.script", fromlist=["x"]).step_lines(p.steps[0])
        self.assertEqual(arr[-1], "中文")


if __name__ == "__main__":
    unittest.main()
