# -*- coding: utf-8 -*-
"""实测 accoreconsole 的 3D 命令可用性与正确脚本顺序。

给 3D 版开发者用：改这里的序列，跑一遍，就知道你写的 .scr 会不会踩坑。
用法：
    python tools/probe3d.py

每个用例都会打印 DWG/STL 大小；任何一项 FAIL 都要先修脚本顺序，不要怀疑 AutoCAD。
"""
import os
import shutil
import subprocess
import tempfile

ACCORE = r"C:\Program Files\Autodesk\AutoCAD 2027\accoreconsole.exe"

CASES = [
    ("EXTRUDE 矩形→板", [
        "_.RECTANG", "0,0", "120,80",
        "_.EXTRUDE", "_L", "", "10",
        "_.VPOINT", "1,-1,1", "_.ZOOM", "_E",
    ], "extrude.dwg", []),

    # 关键：轴线先画、轮廓后画，_L 才选中轮廓
    ("REVOLVE 台阶轴", [
        "_.LINE", "0,0", "155,0", "",
        "_.PLINE", "0,0", "0,7.5", "40,7.5", "40,11", "70,11", "70,8.5",
        "95,8.5", "95,7.5", "155,7.5", "155,0", "_C",
        "_.REVOLVE", "_L", "", "0,0", "155,0", "360",
        "_.VPOINT", "1,-1,1", "_.ZOOM", "_E",
    ], "revolve.dwg", []),

    ("SUBTRACT 打孔", [
        "_.RECTANG", "0,0", "100,60", "_.EXTRUDE", "_L", "", "20",
        "_.CIRCLE", "50,30", "8", "_.EXTRUDE", "_L", "", "30",
        "_.MOVE", "_L", "", "0,0,0", "0,0,-5",
        "_.SUBTRACT", "_ALL", "_R", "_L", "", "_L", "",
        "_.VPOINT", "1,-1,1", "_.ZOOM", "_E",
    ], "boolean.dwg", []),

    # STLOUT 三步：选对象 → 空行 → 二进制[Y/N] → 文件名；漏一步会静默产出 0KB
    ("STLOUT 导出 STL", [
        "_.RECTANG", "0,0", "50,40", "_.EXTRUDE", "_L", "", "15",
        "_.STLOUT", "_L", "", "Y", "part.stl",
    ], "stl.dwg", ["part.stl"]),
]


def run(title, lines, out_name, watch):
    work = tempfile.mkdtemp(prefix="probe3d-")
    try:
        dwg = os.path.join(work, out_name)
        scr = os.path.join(work, "t.scr")
        body = ["_.FILEDIA", "0", "_.CMDDIA", "0", "_.OSMODE", "0"] + lines + [
            "_.SAVEAS", "2018", dwg, "_.QUIT", "Y"]
        with open(scr, "w", encoding="ascii", newline="\r\n") as f:
            f.write("\n".join(body) + "\n")

        p = subprocess.run([ACCORE, "/s", scr], cwd=work,
                           capture_output=True, timeout=300)
        log = ((p.stdout or b"").decode("utf-16-le", "ignore")
               or (p.stdout or b"").decode("mbcs", "ignore"))

        ok_dwg = os.path.exists(dwg) and os.path.getsize(dwg) > 1024
        extra = {}
        for w in watch:
            fp = os.path.join(work, w)
            extra[w] = os.path.getsize(fp) if os.path.exists(fp) else 0
        # 二进制 STL = 84 字节头 + 50 字节/面；长方体应是 12 面 = 684 字节，
        # 别用">1KB"当判据，会把正常的小件判成失败。
        ok_stl = all(v >= 84 and (v - 84) % 50 == 0 for v in extra.values())
        ok = ok_dwg and ok_stl

        errs = [k for k in ("无法旋转", "无效选择", "未知命令", "Unknown command") if k in log]
        return ok, os.path.getsize(dwg) if os.path.exists(dwg) else 0, extra, errs, log
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    if not os.path.exists(ACCORE):
        print(f"没找到 accoreconsole：{ACCORE}")
        return 2
    bad = 0
    for title, lines, out_name, watch in CASES:
        ok, dwg_size, extra, errs, log = run(title, lines, out_name, watch)
        mark = "PASS" if ok else "FAIL"
        detail = ""
        for k, v in extra.items():
            faces = (v - 84) // 50 if v >= 84 else 0
            detail += f"  {k}={v}B({faces}面)"
        print(f"[{mark}] {title:<18} dwg={dwg_size//1024}KB{detail}")
        if not ok:
            bad += 1
            if errs:
                print(f"        可疑输出: {errs}")
            print("        日志尾部:", log[-400:].replace("\n", " ")[:400])
    print(f"\n{len(CASES) - bad}/{len(CASES)} 通过")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
