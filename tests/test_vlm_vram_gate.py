# -*- coding: utf-8 -*-
"""显存闸门的定点回归（2D 版）。

背景（2026-12-02）：SD/AnimateDiff 出图吃到 7.5 GB 时，如果这边再拉起 8B 视觉模型，
两边互挤到每步 92 秒，而且**一声不吭**。加 check_vram() 之后的行为：

- 显存充足 → 放行
- 只剩需要量的 85%~100% → 放行但提示（可能只是慢）
- 低于 85% → 拦下，抛 VramError，并把占用者与三步处置写进消息
- IMG2CAD_VLM_FORCE=1 / IMG2ACD_VLM_FORCE=1 → 强制放行
- 没有 nvidia-smi → 放行（不因探测失败挡路）
- VramError 仍是 RuntimeError：老的 except 分支不用改

这些用例只打桩 gpu_memory，不碰 GPU、不拉模型。
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img2acd import vlm as V  # noqa: E402


class _Cfg:
    model = __file__          # 用文件当"模型"，need_mb 只取大小
    mmproj = __file__
    host = "127.0.0.1"
    port = 8123

    @property
    def server_url(self) -> str:
        return "http://127.0.0.1:8123"


def _server():
    logs = []
    return V.Server(_Cfg(), log=logs.append), logs


class VramGateTest(unittest.TestCase):

    def test_need_mb_has_floor(self):
        srv, _ = _server()
        self.assertGreaterEqual(srv.need_mb(), 1024)

    def test_need_mb_env_override(self):
        srv, _ = _server()
        with mock.patch.dict(os.environ, {"IMG2CAD_VLM_MIN_FREE_MB": "2048"}):
            self.assertEqual(srv.need_mb(), 2048)

    def test_enough_vram_passes(self):
        srv, logs = _server()
        with mock.patch.object(V, "gpu_memory", return_value=(1000, 8151, [])):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("通过" in s for s in logs))

    def test_tight_vram_warns_but_passes(self):
        srv, logs = _server()
        used = 8151 - int(srv.need_mb() * 0.9)
        with mock.patch.object(V, "gpu_memory", return_value=(used, 8151, [(123, "x.exe", 500)])):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("偏紧" in s for s in logs))

    def test_not_enough_vram_raises_with_actionable_message(self):
        srv, _ = _server()
        used = 8151 - int(srv.need_mb() * 0.5)
        with mock.patch.object(V, "gpu_memory",
                               return_value=(used, 8151, [(4321, "sd-webui", 7000)])):
            with self.assertRaises(V.VramError) as cm:
                srv.check_vram()
        msg = str(cm.exception)
        # 三件事必须在消息里：谁占着、怎么腾、怎么硬来
        self.assertIn("sd-webui", msg)
        self.assertIn("释放显存.ps1", msg)
        self.assertIn("IMG2CAD_VLM_FORCE", msg)

    def test_vram_error_is_still_runtime_error(self):
        self.assertTrue(issubclass(V.VramError, RuntimeError))

    def test_force_env_alias_both_names(self):
        srv, _ = _server()
        used = 8151 - int(srv.need_mb() * 0.5)
        for name in ("IMG2CAD_VLM_FORCE", "IMG2ACD_VLM_FORCE"):
            with mock.patch.object(V, "gpu_memory", return_value=(used, 8151, [])), \
                 mock.patch.dict(os.environ, {name: "1"}, clear=False):
                self.assertTrue(srv.check_vram(), name)

    def test_no_nvidia_smi_passes(self):
        srv, logs = _server()
        with mock.patch.object(V, "gpu_memory", return_value=None):
            self.assertTrue(srv.check_vram())
        self.assertTrue(any("跳过" in s for s in logs))


if __name__ == "__main__":
    unittest.main()
