"""单元测试：解析、清洗、换算、脚本生成（不需要模型和 AutoCAD）。"""

import json
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img2acd import script as S
from img2acd.plan import (Plan, PlanError, Step, extract_json, normalize,
                          parse_plan, to_drawing, to_markdown)


GOOD = {
    "title": "平板",
    "layers": [{"name": "OUTLINE", "color": 7}],
    "steps": [
        {"op": "line", "layer": "CENTER", "points": [[0, 500], [1000, 500]]},
        {"op": "rect", "layer": "OUTLINE", "corner": [100, 200], "corner2": [900, 800]},
        {"op": "circle", "layer": "OUTLINE", "center": [500, 500], "radius": 100},
        {"op": "arc", "layer": "OUTLINE", "center": [500, 500], "radius": 150,
         "start": 0, "end": 90},
        {"op": "text", "layer": "TEXT", "text": "支座A型", "at": [100, 900], "height": 8},
    ],
}


class TestExtract(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(extract_json('{"a":1}')["a"], 1)

    def test_fenced(self):
        raw = '```json\n{"a": 2}\n```'
        self.assertEqual(extract_json(raw)["a"], 2)

    def test_around_prose(self):
        raw = '好的，结果如下：\n{"a": 3}\n希望有帮助。'
        self.assertEqual(extract_json(raw)["a"], 3)

    def test_trailing_comma(self):
        self.assertEqual(extract_json('{"a": 1, "b": [1,2,],}')["b"], [1, 2])

    def test_nested_braces_in_string(self):
        raw = '{"desc": "写 {支座} 时注意", "a": 4}'
        self.assertEqual(extract_json(raw)["a"], 4)

    def test_truncated_raises(self):
        with self.assertRaises(PlanError):
            extract_json('{"a": 1, "steps": [')
        with self.assertRaises(PlanError):
            extract_json("没有 json")


class TestStepParse(unittest.TestCase):
    def test_flat_points(self):
        s = Step.from_dict({"op": "line", "points": [0, 0, 10, 10]})
        self.assertEqual(s.points, [[0.0, 0.0], [10.0, 10.0]])

    def test_dict_center(self):
        s = Step.from_dict({"op": "circle", "center": {"x": 5, "y": "6"}, "radius": "7"})
        self.assertEqual(s.center, [5.0, 6.0])
        self.assertAlmostEqual(s.radius, 7.0)

    def test_rect_from_points(self):
        s = Step.from_dict({"op": "rect", "points": [[0, 0], [10, 5]]})
        self.assertEqual(s.corner, [0, 0])
        self.assertEqual(s.corner2, [10, 5])

    def test_dim_points(self):
        s = Step.from_dict({"op": "dim", "points": [[0, 0], [100, 0], [50, -20]]})
        self.assertEqual((s.p1, s.p2, s.at), ([0, 0], [100, 0], [50, -20]))
        self.assertEqual(s.layer, "DIM")

    def test_angle_strings(self):
        s = Step.from_dict({"op": "arc", "center": [0, 0], "radius": 10,
                            "start_angle": "30°", "end_angle": "120°"})
        self.assertAlmostEqual(s.start, 30)
        self.assertAlmostEqual(s.end, 120)


class TestNormalize(unittest.TestCase):
    def test_drops_bad_and_renumbers(self):
        d = dict(GOOD)
        d["steps"] = GOOD["steps"] + [
            {"op": "hatch", "layer": "HATCH"},
            {"op": "line", "points": [[1, 1]]},
            {"op": "circle", "center": [1, 1], "radius": 0},
        ]
        p = parse_plan(json.dumps(d))
        self.assertEqual(len(p.steps), 5)
        self.assertEqual([s.id for s in p.steps], [1, 2, 3, 4, 5])
        self.assertTrue(any("不支持" in w for w in p.warnings))
        self.assertTrue(any("点数不足" in w for w in p.warnings))

    def test_clamped(self):
        p = parse_plan(json.dumps({
            "title": "x",
            "steps": [{"op": "line", "points": [[-50, 2000], [1200, -10]]}]}))
        pts = p.steps[0].points
        self.assertEqual(pts[0], [0.0, 1000.0])
        self.assertEqual(pts[1], [1000.0, 0.0])

    def test_layers_autofill(self):
        p = parse_plan(json.dumps(GOOD))
        names = {l["name"] for l in p.layers}
        self.assertTrue({"OUTLINE", "CENTER", "TEXT"} <= names)

    def test_empty_raises(self):
        with self.assertRaises(PlanError):
            normalize(Plan(steps=[]))


class TestConvert(unittest.TestCase):
    def setUp(self):
        self.plan = parse_plan(json.dumps(GOOD))

    def test_y_flip_and_scale(self):
        to_drawing(self.plan, 400)
        line = self.plan.steps[0]
        # 网格 (0,500) → 400 宽时 y = (1000-500)*0.4 = 200
        self.assertAlmostEqual(line.points[0][0], 0.0)
        self.assertAlmostEqual(line.points[0][1], 200.0)
        self.assertAlmostEqual(self.plan.steps[2].radius, 40.0)
        self.assertTrue(self.plan.meta["converted"])

    def test_default_width(self):
        to_drawing(self.plan, 0)
        self.assertEqual(self.plan.steps[0].points[1], [1000.0, 500.0])


class TestScript(unittest.TestCase):
    def setUp(self):
        self.plan = parse_plan(json.dumps(GOOD))
        to_drawing(self.plan, 200)

    def test_line_has_terminator_circle_does_not(self):
        lines = S.plan_lines(self.plan)
        i = lines.index("_.LINE")
        self.assertEqual(lines[i + 3], "")          # 两点 + 空行结束
        j = lines.index("_.CIRCLE")
        self.assertNotEqual(lines[j + 3], "")       # 圆心+半径后不能有空行

    def test_clayer_switch(self):
        lines = S.plan_lines(self.plan)
        self.assertIn("_.CLAYER", lines)
        idx = lines.index("_.CLAYER")
        self.assertEqual(lines[idx + 1], "CENTER")

    def test_polyline_closed(self):
        p = Plan(steps=[Step(op="polyline", points=[[0, 0], [10, 0], [10, 10]], closed=True)])
        arr = S.step_lines(p.steps[0])
        self.assertEqual(arr[0], "_.PLINE")
        self.assertEqual(arr[-1], "_C")

    def test_arc_geometry(self):
        arr = S.step_lines(self.plan.steps[3])
        self.assertEqual(arr[0], "_.ARC")
        self.assertEqual(arr[1], "_C")
        # 圆心 (100,100)、R30、起始角 0° → 起点 (130,100)
        self.assertEqual(arr[2], "100,100")
        self.assertEqual(arr[3], "130,100")
        self.assertEqual(arr[4], "_A")
        self.assertAlmostEqual(float(arr[5]), 90.0)

    def test_text_and_chinese(self):
        arr = S.step_lines(self.plan.steps[4])
        self.assertEqual(arr[0], "_.TEXT")
        self.assertEqual(arr[-1], "支座A型")

    def test_scr_is_gbk(self):
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.scr")
            S.write_scr(self.plan, path, os.path.join(d, "t.dwg"), "dwg", "mm")
            raw = open(path, "rb").read()
            self.assertIn("支座A型".encode("gbk"), raw)
            self.assertNotIn("支座A型".encode("utf-8"), raw)

    def test_save_sequences(self):
        dwg = S.save_lines(r"D:\tmp\a.dwg", "dwg")
        self.assertEqual(dwg[0], "_.SAVEAS")
        dwt = S.save_lines(r"D:\tmp\a.dwt", "dwt", note="样板")
        self.assertEqual(dwt[0], "_.SAVEAS")
        self.assertEqual(dwt[1], "_T")
        self.assertEqual(dwt[3], "_M")
        self.assertTrue(dwt[4])


class TestMarkdown(unittest.TestCase):
    def test_contains_steps_and_notes(self):
        plan = parse_plan(json.dumps(dict(GOOD, notes=["补剖面线"])))
        md = to_markdown(plan, "mm")
        self.assertIn("# 平板", md)
        self.assertIn("| 1 |", md)
        self.assertIn("补剖面线", md)


if __name__ == "__main__":
    unittest.main()
