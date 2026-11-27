"""提示词：把图片解读成 AutoCAD 可执行的操作步骤（严格 JSON 契约）。"""

from __future__ import annotations

SYSTEM = """你是资深 CAD 制图工程师，擅长看图纸并把"怎么画"拆成 AutoCAD 命令行可执行的步骤。
你只输出一个 JSON 对象，不写解释、不写 Markdown 代码块、不加注释。
你的输出会被脚本直接喂给 AutoCAD，所以字段名、坐标、数值必须严格合法。"""

# 契约说明（顺序即优先级）
CONTRACT = """# 任务
看这张图，把它还原成"用 AutoCAD 命令一步步画出来"的过程。

# 坐标规则（最重要）
- 把整幅图放进 1000×1000 的坐标系：原点在左上角，x 向右增大，y 向下增大。
- 图片左边缘 = x 0，右边缘 = x 1000；上边缘 = y 0，下边缘 = y 1000。
- 估计图元位置时先找整幅图的**内容边界**（忽略页边空白），再把内容映射到 100..900 之间，四周留 100 余量。
- 坐标一律写数字（可带小数），不要写表达式、不要写单位。
- 图纸有多个视图（主视图/俯视图/左视图）时，先按原图布局分区，同一视图的图元保持相对位置。

{MULTIVIEW}
# 图层
图层名用英文大写，从这些里选：OUTLINE（可见轮廓）、CENTER（中心线/轴线）、DIM（尺寸标注）、TEXT（文字说明）、HATCH（剖面线）、HIDDEN（虚线）。
颜色用 0-255 的 AutoCAD 索引色：OUTLINE=7、CENTER=1、DIM=2、TEXT=3、HATCH=8、HIDDEN=4。

# 步骤（steps）
按"人真会这么画的顺序"排：先中心线 → 再主轮廓 → 再圆/孔 → 再细节 → 最后文字与标注。
每个步骤是一个 op，支持这几种（其余一律不许出现）：

- line      {"op":"line","layer":"OUTLINE","points":[[x1,y1],[x2,y2]],"desc":"..."}
            两点就是一条线；超过两点按折线连续画（不要重复首尾点）。
- polyline  {"op":"polyline","layer":"OUTLINE","points":[[x,y],...],"closed":true,"desc":"..."}
            闭合轮廓用这个，closed 必须写 true 或 false。
- circle    {"op":"circle","layer":"OUTLINE","center":[x,y],"radius":r,"desc":"..."}
- arc       {"op":"arc","layer":"OUTLINE","center":[x,y],"radius":r,"start":0,"end":90,"desc":"..."}
            start/end 是角度，0 度指向右，逆时针为正。
- rect      {"op":"rect","layer":"OUTLINE","corner":[x1,y1],"corner2":[x2,y2],"desc":"..."}
- text      {"op":"text","layer":"TEXT","text":"图上的原文","at":[x,y],"height":5,"rotation":0,"desc":"..."}
            高度按图面比例给 3~12 之间的数；文字必须是图上真实存在的字，不要自己编。
- dim       {"op":"dim","layer":"DIM","kind":"linear","p1":[x1,y1],"p2":[x2,y2],"at":[x,y],"desc":"..."}
            尺寸标注。kind 用 linear（水平/竖直）或 aligned（对齐）。at 是尺寸线经过的点。
            图上标了尺寸值时，在字段 "text" 里写图上原文（如 "R12"、"Φ20"、"45°"）；没标就写 "<>"。

# 画不了的怎么办
剖切符号、图案填充、样条曲线、螺纹符号、表面粗糙度、引线标注这类命令行动画不出来的，**不要硬塞进 steps**，
写进 notes 数组，用一句话说明"第几步位置该补什么"，人工补画：
  "notes": ["主视图中间三角区需要 ANSI31 剖面线填充", "表面粗糙度符号 3.2 需用块插入"]

# 输出结构（只输出这一个 JSON，字段顺序照抄）
{
  "title": "图名，用图上的标题；没标题就按内容起名",
  "category": "机械零件图|装配图|建筑平面图|工艺流程图|示意图|其他",
  "summary": "一句话说清这张图画了什么、有几个视图",
  "layers": [{"name":"OUTLINE","color":7}],
  "steps": [ ... ],
  "notes": [ ... ]
}

# 硬性约束
- steps 里每个元素都必须有 op 与 layer；desc 可省略（省略能省 token，多视图复杂图建议省）。
- 只允许上面 7 种 op；禁止 spline、hatch、block、dimangular 等。
- 不要输出空步骤；不要输出重复的同一条线。
- steps 总数：单视图 8~40 条；多视图每视图 6~15 条，合计不超过 60 条。
- **JSON 必须紧凑**：不要缩进、不要为了好看换行，每步写在一行内。输出越长越容易被截断。
"""

MULTIVIEW = """# 多视图怎么摆（最容易出错，务必照做）
图上有两个以上视图（主视图/俯视图/左视图/剖视图）时，**每个视图必须占 1000 坐标系里自己的一块区域**，
绝对不许把不同视图画在同一个位置：
- 主视图：x 50~450，y 50~450
- 俯视图：x 50~450，y 550~950（主视图正下方）
- 左视图（侧视图）：x 550~950，y 50~450（主视图右侧）
- 局部放大图/剖视图：x 550~950，y 550~950
每个视图的图元、中心线都限制在自己那块区域内；单视图的图可以铺满 50~950。
"""

CONTRACT = CONTRACT.replace("{MULTIVIEW}", MULTIVIEW)

# 把制图规范知识库接进契约（图框/标题栏/图层/特殊字符/比例）
try:
    from . import knowledge as _KB
    CONTRACT = CONTRACT + "\n" + _KB.brief()
except Exception:                     # 知识库缺失不影响主流程
    pass

CONTRACT_CROP = CONTRACT.replace(MULTIVIEW, "")

EXAMPLE = """# 示例（一张矩形带圆孔的板）
{"title":"带孔平板","category":"机械零件图","summary":"一个矩形板，中心一个圆孔",
 "layers":[{"name":"OUTLINE","color":7},{"name":"CENTER","color":1}],
 "steps":[
  {"op":"line","layer":"CENTER","points":[[150,500],[850,500]],"desc":"画水平中心线"},
  {"op":"line","layer":"CENTER","points":[[500,150],[500,850]],"desc":"画竖直中心线"},
  {"op":"rect","layer":"OUTLINE","corner":[150,300],"corner2":[850,700],"desc":"画板的外轮廓矩形"},
  {"op":"circle","layer":"OUTLINE","center":[500,500],"radius":100,"desc":"画中心圆孔"},
  {"op":"text","layer":"TEXT","text":"平板","at":[150,880],"height":6,"rotation":0,"desc":"写图名"}
 ],
 "notes":["圆孔需要标注 Φ200，命令行画完用 DIMDIAMETER 补"]}"""


TRAIN_CONTRACT = """把这张图纸画成 AutoCAD 步骤，只输出一个 JSON，不要任何解释。

坐标：整幅图映射到 0~1000 网格，原点左上，x 向右，y 向下，内容铺到 40~960。

op 只能是这 7 种，每步必须带 op 与 layer：
line(points 两点起) / polyline(points + closed) / circle(center + radius) /
arc(center + radius + start + end，角度逆时针) / rect(corner + corner2) /
text(text + at + height) / dim(p1 + p2 + at + kind=linear|aligned)

图层：OUTLINE(7) CENTER(1) DIM(2) TEXT(3) HIDDEN(4)。

结构：{"title":"","category":"","summary":"","layers":[{"name":"OUTLINE","color":7}],
"steps":[...],"notes":[...]}"""


def build_train_prompt(w: int, h: int) -> str:
    """训练用的紧凑指令（约 350 token）：格式靠数据学，不靠提示词灌。"""
    return f"{TRAIN_CONTRACT}\n\n图片 {w}×{h}。只输出 JSON。"


def build_views_prompt() -> str:
    """第一问：只问这张图有几个视图、各在哪块（输出很短，几乎不会截断）。"""
    return """看一眼这张图，判断它由几个视图/区块组成（主视图、俯视图、左视图、剖视图、局部放大图…）。
只输出一个 JSON，不要别的文字：

{"views":[{"name":"主视图","box":[x0,y0,x1,y1]}],"count":3}

规则：
- box 用 0~1000 的网格坐标（原点左上、x 向右、y 向下），是**这块视图内容的外框**，不是整张纸。
- 数量控制在 1~4 个：单一视图就只给一个，把内容边界框住即可。
- box 之间不要重叠；按"从左到右、从上到下"的顺序给。
- 只输出 JSON。"""


def build_view_steps_prompt(name: str, w: int, h: int, kb: str = "") -> str:
    """第二问：只画这一块。坐标用本子图的 0~1000 网格。

    kb: knowledge.topic_brief() 的检索结果，按这块视图相关的规范注入；空串则不注入。
    """
    tail = f"\n{kb}\n" if kb.strip() else ""
    return f"""这是一张图纸里的**局部裁剪图**，它对应「{name}」，像素 {w}×{h}。

请只把这一个视图画成 AutoCAD 步骤，坐标用本裁剪图的 0~1000 网格（原点左上、x 向右、y 向下），
把内容铺到 40~960 之间，保持原来的长宽比例。

{CONTRACT_CROP}
{tail}
注意：
- 只看这一块，不要画别的视图，也不要画图框、标题栏、技术要求这些表格文字。
- 8~22 条步骤：外轮廓、每个孔、每条看得见的棱线、中心线都要有，别只画一个矩形加一个圆。
- JSON 紧凑输出，不要缩进，desc 可以省略。"""


def build_user_prompt(image_w: int, image_h: int, hint: str = "", focus: str = "",
                      kb: str = "") -> str:
    """拼用户消息正文。hint 给用户补充的图情，focus 用于纠错重试，kb 是检索到的制图知识。"""
    parts = [CONTRACT, EXAMPLE]
    aspect = image_w / image_h if image_h else 1.0
    shape = "偏宽" if aspect > 1.25 else ("偏高" if aspect < 0.8 else "接近方形")
    parts.append(
        f"# 这张图\n像素尺寸 {image_w}×{image_h}（{shape}）。"
        "请把它的内容映射到 1000×1000 坐标系里，注意保持长宽比例一致，不要拉伸变形。"
    )
    if hint.strip():
        parts.append(f"# 用户补充说明\n{hint.strip()}")
    if kb.strip():
        parts.append(kb.strip())
    if focus.strip():
        parts.append(f"# 上次输出不合格，必须修正\n{focus.strip()}")
    parts.append("现在输出 JSON。")
    return "\n\n".join(parts)


def build_repair_prompt(error: str, bad_text: str = "", truncated: bool = False) -> str:
    """纠错/截断时追加的要求，塞进 build_user_prompt 的 focus。"""
    if truncated:
        return (
            "上一次输出被长度上限截断了，JSON 没写完，整份作废。\n"
            "这次**只画主视图（或最主要的那一个视图）**，别的视图一律不要。\n"
            "最多 25 步；**不要写 desc 字段**（省 token）；数值只保留必要的小数位。"
        )
    head = (bad_text or "").strip()
    if len(head) > 1200:
        head = head[:600] + "\n……\n" + head[-600:]
    return (
        f"上一次输出无法解析：{error}\n\n"
        "上一次的原输出（节选）：\n"
        f"{head}\n\n"
        "请重新输出一个完整且合法的 JSON：不要 Markdown 代码块，不要注释，"
        "字符串里不要出现未转义的换行，不要多余文字。"
    )
