"""img2acd：图片 → AutoCAD 操作步骤 → 自动出图（DWG/DWT）。"""

__version__ = "1.0.0"

from .plan import Plan, PlanError, Step, parse_plan, to_drawing, to_markdown  # noqa: F401
