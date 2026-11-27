# -*- coding: utf-8 -*-
"""知识库接入管线的回归测试。

覆盖三件事：
1. 检索摘要的质量（不要退化成"## 标注命令"这种纯标题段）；
2. 检索结果真的进了 prompt（整图和分区两条路径）；
3. 新加的 CLI 子命令存在且能出图框。
"""
import os
import sys
import tempfile
import unittest

from img2acd import knowledge as KB
from img2acd import kbsearch, prompt


class TestTopicBrief(unittest.TestCase):
    def test_empty_query_returns_empty(self):
        self.assertEqual(KB.topic_brief(""), "")
        self.assertEqual(KB.topic_brief("   "), "")

    def test_hits_relevant_topic(self):
        txt = KB.topic_brief("公差", k=2)
        self.assertIn("尺寸样式与标注", txt)
        self.assertIn("# 相关制图知识", txt)

    def test_miss_returns_empty(self):
        self.assertEqual(KB.topic_brief("量子纠缠拓扑绝缘体", k=2), "")

    def test_brief_is_short(self):
        txt = KB.topic_brief("尺寸标注 公差 剖面线", k=3)
        # 注入进 prompt 的东西必须短，一个专题最多 120 字摘要
        for line in txt.splitlines()[1:]:
            self.assertLessEqual(len(line), 140, line)


class TestSnippetQuality(unittest.TestCase):
    """回归：整段只是一个 Markdown 标题时，不能当摘要。"""

    def test_no_pure_heading_snippet(self):
        for doc in kbsearch.load_topics():
            toks = set(kbsearch.tokenize(doc["body"]))
            snip = kbsearch.snippet(doc["body"], toks).strip()
            if not snip:
                continue
            self.assertFalse(
                snip.startswith("#") and "\n" not in snip,
                f"{doc['id']} 的摘要是纯标题：{snip!r}")


class TestPromptInjection(unittest.TestCase):
    def test_user_prompt_has_kb(self):
        kb = KB.topic_brief("公差", k=1)
        p = prompt.build_user_prompt(800, 600, hint="支座三视图", kb=kb)
        self.assertIn("# 相关制图知识", p)
        self.assertIn("用户补充说明", p)

    def test_user_prompt_without_kb_unchanged(self):
        p = prompt.build_user_prompt(800, 600, hint="支座三视图")
        self.assertNotIn("# 相关制图知识", p)

    def test_view_prompt_has_kb(self):
        kb = KB.topic_brief("剖面线", k=1)
        p = prompt.build_view_steps_prompt("主视图", 700, 500, kb)
        self.assertIn("# 相关制图知识", p)

    def test_contract_still_has_standards(self):
        self.assertIn("# 制图规范", prompt.CONTRACT)


class TestAutoQuery(unittest.TestCase):
    """模型自查检索：解析回包要稳，拿不到就退化为空串，不能抛。"""

    class _Cfg:
        server_url = "http://127.0.0.1:8123"

    def _run(self, reply):
        from img2acd import vlm
        orig = vlm.chat
        vlm.chat = lambda *a, **k: (reply, "stop")
        try:
            return vlm.suggest_kb_query(self._Cfg(), "data:image/png;base64,AAAA")
        finally:
            vlm.chat = orig

    def test_json_reply(self):
        self.assertEqual(self._run('{"kb":"剖面线 尺寸标注"}'), "剖面线 尺寸标注")

    def test_plain_reply_falls_back(self):
        q = self._run("剖面线 尺寸标注 公差")
        self.assertIn("剖面线", q)

    def test_broken_reply_is_empty(self):
        self.assertEqual(self._run(""), "")

    def test_exception_is_swallowed(self):
        from img2acd import vlm
        orig = vlm.chat

        def boom(*a, **k):
            raise RuntimeError("网络断了")

        vlm.chat = boom
        try:
            self.assertEqual(vlm.suggest_kb_query(self._Cfg(), "x"), "")
        finally:
            vlm.chat = orig


class TestCliSurface(unittest.TestCase):
    def test_kb_auto_passes_through(self):
        """回归：--kb auto 不能被当成普通关键词先检索掉。"""
        from types import SimpleNamespace
        from img2acd.cli import _kb_text
        args = SimpleNamespace(kb="auto", hint="", quiet=True)
        self.assertEqual(_kb_text(args), "auto")

    def test_kb_hint_fallback(self):
        from types import SimpleNamespace
        from img2acd.cli import _kb_text
        args = SimpleNamespace(kb="", hint="公差", quiet=True)
        self.assertIn("相关制图知识", _kb_text(args))

    def test_new_subcommands_exist(self):
        from img2acd.cli import build_parser
        ap = build_parser()
        for name in ("kb", "frame", "pdf"):
            sub = ap._subparsers._group_actions[0].choices
            self.assertIn(name, sub)

    def test_frame_command_writes_dxf(self):
        from img2acd.cli import build_parser
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "A4-图框.dxf")
            args = build_parser().parse_args(["frame", "-o", out, "--sheet", "A4"])
            rc = args.func(args)
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(out))
            import ezdxf
            doc = ezdxf.readfile(out)
            self.assertGreater(len(doc.modelspace()), 30)


if __name__ == "__main__":
    unittest.main()
