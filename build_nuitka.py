# -*- coding: utf-8 -*-
"""NF PC++ Nuitka onefile 参数化打包脚本。
用法: python build_nuitka.py <版本号，如 2.0.1>
图标与二维码随包内置；构建中间目录不在此脚本删除（由独立清理脚本分批回收）。
"""
import os
import subprocess
import sys
import shutil

if len(sys.argv) < 2:
    print("用法: python build_nuitka.py <版本号>")
    sys.exit(2)
VER = sys.argv[1].strip()

ROOT = r"E:\NF PC++"
SRC = os.path.join(ROOT, "NF PC++v%s.py" % VER)
ICON = os.path.join(ROOT, "NF PC++图标.ico")
QR = os.path.join(ROOT, "微信二维码.png")
EXE_NAME = "NF PC++v%s" % VER
BUILD_DIR = os.path.join(ROOT, "nuitka_build_%s" % VER.replace(".", "_"))

assert os.path.isfile(SRC), "源码不存在: " + SRC
file_ver = ".".join(VER.split(".") + ["0"]) if VER.count(".") == 2 else VER + ".0"

cmd = [
    sys.executable, "-m", "nuitka",
    "--onefile",
    "--enable-plugin=tk-inter",
    "--windows-console-mode=disable",
    "--windows-icon-from-ico=" + ICON,
    "--include-data-files=" + ICON + "=resources/NF PC++图标.ico",
    "--include-data-files=" + QR + "=resources/微信二维码.png",
    "--output-dir=" + BUILD_DIR,
    "--output-filename=" + EXE_NAME + ".exe",
    "--company-name=NF",
    "--product-name=NF PC++",
    "--file-version=" + file_ver,
    "--product-version=" + file_ver,
    "--assume-yes-for-downloads",
    "--lto=no",
    # 本机 ccache 在 E 盘构建目录写临时文件报 Permission denied，禁用后仅影响编译速度
    "--disable-cache=ccache",
    SRC,
]

print("构建版本:", VER, "| 源码:", os.path.basename(SRC), flush=True)
result = subprocess.run(cmd, cwd=ROOT)
if result.returncode != 0:
    print("Nuitka 构建失败, returncode =", result.returncode, flush=True)
    sys.exit(1)

exe = os.path.join(BUILD_DIR, EXE_NAME + ".exe")
final_exe = os.path.join(ROOT, EXE_NAME + ".exe")
if not os.path.isfile(exe):
    print("构建产物未找到:", exe, flush=True)
    sys.exit(1)
if os.path.isfile(final_exe):
    os.remove(final_exe)
shutil.move(exe, final_exe)
print("EXE 已输出:", final_exe, flush=True)
print("文件大小: {:,} 字节".format(os.path.getsize(final_exe)), flush=True)
print("构建中间目录保留于:", BUILD_DIR, flush=True)
