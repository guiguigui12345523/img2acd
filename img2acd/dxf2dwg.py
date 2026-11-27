# -*- coding: utf-8 -*-
"""DXF -> DWG，用 accoreconsole 内核（不弹 AutoCAD 界面）。

项目里 execute.py 的经验：.scr 走 ASCII 临时目录，成功后再搬回中文路径。
"""
import os, sys, shutil, subprocess, tempfile

ACCORE = r"C:\Program Files\Autodesk\AutoCAD 2027\accoreconsole.exe"

SCR = """_.FILEDIA
0
_.CMDDIA
0
_.SAVEAS
2018
{out}
_.QUIT
Y
"""


def convert(src_dxf: str, dst_dwg: str) -> int:
    work = tempfile.mkdtemp(prefix="pdf2dwg-")
    try:
        dxf_local = os.path.join(work, "in.dxf")
        dwg_local = os.path.join(work, "out.dwg")
        shutil.copy2(src_dxf, dxf_local)
        scr = os.path.join(work, "conv.scr")
        with open(scr, "w", encoding="ascii", newline="\r\n") as f:
            f.write(SCR.format(out=dwg_local))

        cmd = [ACCORE, "/i", dxf_local, "/s", scr]
        p = subprocess.run(cmd, cwd=work, capture_output=True, timeout=300)
        tail = (p.stdout or b"").decode("utf-16-le", "ignore")
        tail2 = (p.stdout or b"").decode("mbcs", "ignore")
        print("--- accoreconsole 输出(尾部) ---")
        print((tail or tail2)[-1200:])

        if not os.path.exists(dwg_local):
            print("!! 没有生成 DWG，尝试 SAVEAS 变体也失败")
            return 2
        os.makedirs(os.path.dirname(os.path.abspath(dst_dwg)), exist_ok=True)
        shutil.copy2(dwg_local, dst_dwg)
        print(f"已生成: {dst_dwg}  {os.path.getsize(dst_dwg)//1024}KB")
        return 0
    finally:
        subprocess.run(["taskkill", "/F", "/IM", "accoreconsole.exe"], capture_output=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(convert(sys.argv[1], sys.argv[2]))
