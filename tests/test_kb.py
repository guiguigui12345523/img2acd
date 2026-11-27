# -*- coding: utf-8 -*-
"""知识库与检索的回归测试。"""
import os
import tempfile
import unittest

from img2acd import kbsearch, knowledge


class TestTopicLoading(unittest.TestCase):
    def test_topics_present(self):
        docs = kbsearch.load_topics()
        self.assertGreaterEqual(len(docs), 7)
        for d in docs:
            for key in ("id", "title", "kind", "tags", "commands", "body"):
                self.assertIn(key, d)
            self.assertTrue(d["title"])
            self.assertTrue(d["body"])

    def test_ids_unique(self):
        ids = [d["id"] for d in kbsearch.load_topics()]
        self.assertEqual(len(ids), len(set(ids)))


class TestSearch(unittest.TestCase):
    def test_hatch(self):
        res = kbsearch.search("剖面线", k=3)
        self.assertTrue(res)
        self.assertEqual(res[0]["id"], "hatch")

    def test_dim_tolerance(self):
        res = kbsearch.search("标注 公差", k=3)
        self.assertEqual(res[0]["id"], "dim")

    def test_layers_width(self):
        res = kbsearch.search("图层线宽设多少", k=3)
        self.assertEqual(res[0]["id"], "layers")

    def test_frame(self):
        res = kbsearch.search("图框内框偏移多少", k=3)
        self.assertEqual(res[0]["id"], "frame")

    def test_control_code(self):
        res = kbsearch.search("%%c 是什么", k=3)
        self.assertEqual(res[0]["id"], "text-style")

    def test_synonym_recall(self):
        # 口语「字体」应命中文字样式；「出图比例」应命中图框或文字
        res = kbsearch.search("字体怎么建", k=3)
        self.assertEqual(res[0]["id"], "text-style")

    def test_no_hit(self):
        self.assertEqual(kbsearch.search("量子纠缠退相干", k=3), [])

    def test_snippet_not_heading(self):
        res = kbsearch.search("标题栏", k=1)
        self.assertTrue(res)
        self.assertFalse(res[0]["snippet"].startswith("#"))

    def test_kind_filter(self):
        res = kbsearch.search("尺寸", k=5, kind="图框")
        for r in res:
            self.assertEqual(r["kind"], "图框")


class TestKnowledgeIntegration(unittest.TestCase):
    def test_brief_contains_standards(self):
        text = knowledge.brief()
        self.assertIn("制图规范", text)
        self.assertIn("297", text)

    def test_brief_for_retrieves(self):
        text = knowledge.brief_for("表面粗糙度怎么标")
        self.assertIn("相关", text)
        self.assertIn("粗糙度", text)

    def test_topics_listed(self):
        names = knowledge.topics()
        self.assertIn("图框与标题栏", names)
        self.assertIn("图层与线型", names)

    def test_frame_geometry(self):
        ents = knowledge.frame_entities("A4")
        rects = [e for e in ents if e[1] == "rect"]
        self.assertGreaterEqual(len(rects), 3)
        self.assertEqual(rects[0][2][1], (297, 210))

    def test_frame_to_dxf(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "A4.dxf")
            n = knowledge.frame_to_dxf(path, "A4")
            self.assertTrue(os.path.exists(path))
            self.assertGreater(n, 20)


if __name__ == "__main__":
    unittest.main()
