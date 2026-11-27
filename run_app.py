"""启动入口：python run_app.py [图片路径]"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from img2acd.gui import main  # noqa: E402

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
