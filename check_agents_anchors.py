# -*- coding: utf-8 -*-
"""机械核对 AGENTS.md 里所有 `文件.py — 符号:行号` 锚点是否真的对得上。

用法：python check_agents_anchors.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
DOC = os.path.join(ROOT, "AGENTS.md")

# 形如 a.py:12 或 a.py:Name:12 的引用
PAT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*\.py)[^\n|]{0,400}?:([A-Za-z_][A-Za-z0-9_]*)?:(\d+)")

text = open(DOC, encoding="utf-8").read()
bad = []
checked = 0

# 逐行扫，行内可能带 `模块 — 符:行` 结构
for lineno, line in enumerate(text.splitlines(), 1):
    if "|" not in line and "—" not in line:
        continue
    # 找出所有 `名字:行号` 片段，结合本行提到的 .py 文件
    files = re.findall(r"([A-Za-z_][A-Za-z0-9_]*\.py)", line)
    if not files:
        continue
    for m in re.finditer(r"([A-Za-z_][A-Za-z0-9_.\[\]=]*?):(\d+)", line):
        sym, num = m.group(1), int(m.group(2))
        # 跳过明显不是锚点的（如 1:4、:59 单独出现已由前面保证）
        if not re.match(r"^[A-Za-z_]", sym) or sym.endswith(".py"):
            continue
        # 取本行第一个 .py 作为目标（同格的锚点都属于这个文件）
        target = files[0]
        # 找文件真实位置（img2acd/ 下或根下）
        for cand in (os.path.join(ROOT, "img2acd", target), os.path.join(ROOT, target)):
            if os.path.exists(cand):
                path = cand
                break
        else:
            bad.append((lineno, target, sym, num, "文件不存在"))
            continue
        lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
        if num < 1 or num > len(lines):
            bad.append((lineno, target, sym, num, f"越界（共 {len(lines)} 行）"))
            continue
        body = lines[num - 1]
        # 符号必须出现在该行（允许大小写/前缀差异，如 class Plan 里查 "class Plan"）
        key = sym.split(".")[-1].split("[")[0]
        checked += 1
        if key not in body and key.replace("_", "") not in body.replace("_", ""):
            bad.append((lineno, target, sym, num, f"该行是：{body.strip()[:60]}"))

print(f"核对锚点 {checked} 个，问题 {len(bad)} 个")
for b in bad:
    print(f"  AGENTS.md L{b[0]}  {b[1]} {b[2]}:{b[3]}  → {b[4]}")
sys.exit(1 if bad else 0)
