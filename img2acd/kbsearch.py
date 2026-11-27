# -*- coding: utf-8 -*-
"""知识库检索：BM25 + 中文二元组 + 同义词扩展 + 命令/标签加权。

为什么要自己写而不是上向量库：
- 知识库只有十几个条目、几千字，向量检索的收益抵不上依赖和冷启动成本；
- 制图领域的查询词很固定（图层/线宽/标注/公差/剖面线/图框…），
  关键词 + 同义词 + 字段加权就能到很高的命中率，而且**可解释**（能告诉模型命中哪条、为什么）。

用法:
    python -m img2acd.kbsearch "标注 公差"         # 命令行检索
    python -m img2acd.kbsearch "剖面线" --k 3 --json
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from collections import Counter
from typing import Dict, List, Optional

KB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kb")
TOPICS_DIR = os.path.join(KB_DIR, "topics")

# 同义词：把口语词/缩写扩到规范术语，提高召回
SYNONYMS = {
    "标注": ["尺寸", "标注", "dim"],
    "尺寸": ["尺寸", "标注", "dim"],
    "公差": ["公差", "偏差", "配合"],
    "字体": ["字体", "文字", "样式", "shx"],
    "文字": ["文字", "字体", "标注", "text"],
    "图层": ["图层", "线型", "线宽", "layer"],
    "线宽": ["线宽", "线型", "图层"],
    "线型": ["线型", "图层", "虚线", "点画线"],
    "图框": ["图框", "图幅", "内框", "外框", "标题栏"],
    "标题栏": ["标题栏", "图框", "图名", "图号"],
    "剖面": ["剖面", "剖面线", "填充", "hatch", "ansl31", "ansi31"],
    "填充": ["剖面线", "填充", "hatch"],
    "视图": ["视图", "剖视", "断面", "三视图"],
    "圆": ["圆", "圆弧", "circle"],
    "矩形": ["矩形", "rectang", "rec"],
    "修剪": ["修剪", "延伸", "trim"],
    "圆角": ["圆角", "倒角", "fillet"],
    "打印": ["出图", "打印", "plot", "线宽"],
    "出图": ["出图", "打印", "plot", "比例"],
    "比例": ["比例", "出图", "全局比例"],
}

CJK = re.compile(r"[\u4e00-\u9fff]+")
CTRL = re.compile(r"%%[a-zA-Z%]")          # AutoCAD 控制码 %%c %%d %%p %%%
WORD = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*|\d+(?:\.\d+)?")
FM = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


# ------------------------------------------------------------------ 解析条目
def _parse_topic(path: str) -> Optional[dict]:
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    m = FM.match(raw)
    if not m:
        return None
    meta_raw, body = m.group(1), m.group(2)
    meta = {}
    for line in meta_raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return {
        "id": meta.get("id") or os.path.splitext(os.path.basename(path))[0],
        "title": meta.get("title", ""),
        "kind": meta.get("kind", ""),
        "tags": [t.strip() for t in meta.get("tags", "").split(",") if t.strip()],
        "commands": [c.strip().upper() for c in meta.get("commands", "").split(",") if c.strip()],
        "source": meta.get("source", ""),
        "body": body.strip(),
        "path": path,
    }


def load_topics(directory: str = TOPICS_DIR) -> List[dict]:
    if not os.path.isdir(directory):
        return []
    docs = []
    for name in sorted(os.listdir(directory)):
        if name.endswith(".md"):
            d = _parse_topic(os.path.join(directory, name))
            if d:
                docs.append(d)
    return docs


# ------------------------------------------------------------------ 分词
def tokenize(text: str) -> List[str]:
    """中文取二元组（避免引入分词依赖），英文/数字取整词，控制码原样保留。"""
    toks: List[str] = []
    for code in CTRL.findall(text):          # %%c 这类控制码单独成词
        toks.append(code.lower())
    for w in WORD.findall(text):
        toks.append(w.lower())
    for seg in CJK.findall(text):
        if len(seg) == 1:
            toks.append(seg)
        else:
            toks.extend(seg[i:i + 2] for i in range(len(seg) - 1))
    return toks


def expand_query(q: str) -> List[str]:
    toks = tokenize(q)
    extra: List[str] = []
    for key, alts in SYNONYMS.items():
        if key in q:
            for a in alts:
                extra.extend(tokenize(a))
    return toks + extra


# ------------------------------------------------------------------ BM25
class Index:
    def __init__(self, docs: List[dict], k1: float = 1.5, b: float = 0.75):
        self.docs = docs
        self.k1, self.b = k1, b
        self.fields = []
        for d in docs:
            # 字段加权：标题和标签最重要，命令次之，正文兜底
            text = " ".join([d["title"]] * 3 + [" ".join(d["tags"])] * 3
                            + [" ".join(d["commands"])] * 2 + [d["body"]])
            toks = tokenize(text)
            self.fields.append(Counter(toks))
        self.N = len(docs)
        self.avgdl = (sum(sum(c.values()) for c in self.fields) / self.N) if self.N else 0.0
        self.df = Counter()
        for c in self.fields:
            for t in c:
                self.df[t] += 1

    def _idf(self, t: str) -> float:
        n = self.df.get(t, 0)
        return math.log(1 + (self.N - n + 0.5) / (n + 0.5))

    def search(self, query: str, k: int = 5, kind: Optional[str] = None) -> List[dict]:
        q_toks = expand_query(query)
        if not q_toks:
            return []
        q_set = set(q_toks)
        results = []
        for i, doc in enumerate(self.docs):
            if kind and doc["kind"] != kind:
                continue
            tf_counter = self.fields[i]
            dl = sum(tf_counter.values()) or 1
            score = 0.0
            for t in q_set:
                tf = tf_counter.get(t, 0)
                if not tf:
                    continue
                score += self._idf(t) * tf * (self.k1 + 1) / (
                    tf + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            # 精确命中加权：标签 / 命令 / 标题
            hits = []
            for tag in doc["tags"]:
                if tag and (tag in query or any(tag.lower() == t for t in q_set)):
                    score += 2.0
                    hits.append(f"标签:{tag}")
            for cmd in doc["commands"]:
                if cmd and cmd.lower() in query.lower():
                    score += 1.5
                    hits.append(f"命令:{cmd}")
            if doc["title"] and doc["title"] in query:
                score *= 1.5
                hits.append(f"标题:{doc['title']}")
            if score <= 0:
                continue
            results.append({
                "id": doc["id"], "title": doc["title"], "kind": doc["kind"],
                "score": round(score, 3), "hits": hits,
                "snippet": snippet(doc["body"], q_set),
                "source": doc["source"],
            })
        results.sort(key=lambda r: r["score"], reverse=True)
        return results[:k]


def snippet(body: str, q_set, width: int = 220) -> str:
    """挑命中最多的那一段，压成一句能塞进提示词的摘要。

    纯标题段（# 开头）不参与，否则摘要会变成「图框与标题栏」这种废话。
    """
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    # 丢掉"整段就是一个标题"的段落（"# 图框与标题栏" "## 标注命令"）：
    # 这种段落命中数很高、字数又极少，会被密度权重顶到第一，摘要就成了废话。
    paras = [p for p in paras
             if not (re.match(r"^#{1,6}\s", p) and "\n" not in p)] or paras
    best, best_n = "", -1.0
    for p in paras:
        toks = set(tokenize(p))
        n = len(toks & q_set)
        if not n:
            continue
        # 绝对命中数 + 命中密度：短的命中段（表格行、命令清单）比长段落更值钱
        val = n + n / max(len(p), 1) * 120
        if val > best_n:
            best, best_n = p, val
    best = re.sub(r"^#{2,}\s*[^\n]*\n", "", best)   # 去掉 "## 小标题" 前缀
    best = best.replace("\n", " ").strip()
    return best if len(best) <= width else best[:width] + "…"


_INDEX: Optional[Index] = None


def get_index() -> Index:
    global _INDEX
    if _INDEX is None:
        _INDEX = Index(load_topics())
    return _INDEX


def reset() -> None:
    global _INDEX
    _INDEX = None


def search(query: str, k: int = 5, kind: Optional[str] = None) -> List[dict]:
    return get_index().search(query, k=k, kind=kind)


# ------------------------------------------------------------------ CLI
def _main() -> None:
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
        return
    query = argv[0]
    k = int(argv[argv.index("--k") + 1]) if "--k" in argv else 5
    kind = argv[argv.index("--kind") + 1] if "--kind" in argv else None
    res = search(query, k=k, kind=kind)
    if "--json" in argv:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    if not res:
        print(f"没命中：{query}")
        return
    print(f"查询「{query}」 → {len(res)} 条\n")
    for r in res:
        print(f"[{r['score']:>5}] {r['title']}  ({r['kind']})  {', '.join(r['hits']) or '正文匹配'}")
        print(f"        {r['snippet']}")
        print(f"        来源: {r['source']}\n")


if __name__ == "__main__":
    _main()
