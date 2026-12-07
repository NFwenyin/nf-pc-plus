# -*- coding: utf-8 -*-
"""
NF PC++ v2.0.4

四个页面：
  系统实时信息与曲线 —— OS概要 / CPU（每核占用·温度·风扇）/ 内存 / 磁盘分区 /
                        显卡实时参数与波动曲线 / 显示器 / 主板 BIOS
  网络信息           —— 内网 IPv4 / 公网 IP / 全部网卡（可启用·禁用）/
                        网络邻居 / 打印机·扫描仪
  安装软件           —— 已安装软件（大小·卸载·残留扫描）+ 常用游戏组件体检
  系统组件           —— 系统更新包 KB 清单（可回滚）+ 系统组件信息

技术：Python 3.12 + tkinter + psutil + winreg + ctypes + subprocess(nvidia-smi) + urllib
皮肤库 51 款（经典默认 + GitHub 热门 20 + 网络其他 30），可整体换肤或自定义配色。
窗口默认固定 1154×928 居中（屏幕不足自动钳制）；全部控件使用系统默认字体与默认间距，无任何随窗口缩放代码；
内容超出视口由滚动条兜底，任何窗口尺寸下功能与内容均完整可达。代码全部原创。

v2.0.4（自动更新正式版）：在 2.0.3 基础上确认「新版自替换 + 更新完成弹窗 + 权限询问 +
  多开互斥」全部生效；版本号继续递进，保证已安装 2.0.3 的用户也能收到本次修复
v2.0.3（自动更新实测）：版本号递进至 2.0.3，用于验证 v2.0.2 启动后自动检测 → 后台下载 →
  覆盖原 EXE → 自动重启的完整链路；更新检查在独立线程执行，不阻塞主界面；
  更新通道改为 api.github.com 优先 + releases/latest 直链兜底，规避 github.com 域名污染
v2.0.2（资源修复 + 自动更新）：_res_path 增加 Nuitka onefile 解压目录（sys.prefix\resources）与
  便携目录（exe\resources）两条候选路径，修复二维码与窗口图标在 Nuitka 版找不到的问题；
  接入 GitHub Releases 自动更新：启动静默检查 → 后台下载 → 询问后覆盖重启，顶栏可手动检查
v2.0.1（代码净化）：清理未使用函数参数与自明式冗余行尾注释；Nuitka 原生编译，图标与微信二维码保持全内置
  （历史版本变更详见源码备份目录下各版源码文件头）
"""
import os
import sys
import json
import shutil
import base64
import socket
import threading
import platform
import datetime
import re
import time
import tempfile
import winreg
from collections import deque
import urllib.request
import subprocess
import ctypes
import ctypes.wintypes as wintypes
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, colorchooser, messagebox

import psutil

VERSION = "2.0.4"
APP_TITLE = "NF PC++ v%s" % VERSION

# ---------------- GitHub 自动更新配置 ----------------
# 更新源：GitHub Releases 的最新正式版本；资产名固定为 ASCII 别名，程序按此名下载
GITHUB_OWNER = "NFwenyin"
GITHUB_REPO = "nf-pc-plus"
UPDATE_ASSET = "NF-PC-Plus-Portable.exe"
UPDATE_UA = "NF-PC-Plus-Updater"
UPDATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
                          "NFPCPlusUpdater")
_update_lock_handle = None


def acquire_update_lock():
    """多开保护：同一时刻只允许一个实例检查/下载更新。
    否则两个进程同时下载、同时改同一个 EXE，会把文件移走/覆盖造成「找不到文件」。"""
    global _update_lock_handle
    if _update_lock_handle:
        return True  # 本进程已持有，允许手动再次检查
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.CreateMutexW(None, False, "Local\\NFPCPlusUpdateMutex")
        if not handle:
            return True
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            return False
        _update_lock_handle = handle
        return True
    except Exception:
        return True  # 互斥量不可用时退回正常流程，不阻断更新


def _ver_key(text):
    """版本号转整数元组，避免 2.9.0 > 2.10.0 之类的字符串误判"""
    nums = [int(x) for x in re.findall(r"\d+", str(text or ""))]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


def _is_packaged():
    """仅打包版检查更新；源码 python 运行时跳过，避免调试误触发"""
    return "__compiled__" in globals() or getattr(sys, "frozen", False)


def _app_exe_path():
    """当前程序真实 EXE 路径。
    Nuitka onefile 下 sys.executable 指向临时解压的 python.exe，不能用于覆盖；
    优先取 __compiled__.process_exe，其次 sys.argv[0]（均为原始 EXE 路径）。"""
    comp = globals().get("__compiled__")
    exe = getattr(comp, "process_exe", "") if comp is not None else ""
    if exe and os.path.isfile(exe):
        return exe
    argv0 = os.path.abspath(sys.argv[0] or "")
    if argv0.lower().endswith(".exe") and os.path.isfile(argv0):
        return argv0
    return sys.executable


def _update_log(msg):
    """更新诊断日志：只有设置 NFPC_UPDATE_LOG 环境变量时才落盘（发布实测取证用）"""
    path = os.environ.get("NFPC_UPDATE_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def fetch_latest_release():
    """读取 GitHub 最新正式 Release，返回 {"version": str|None, "asset_id": int|None}。
    优先 api.github.com：部分网络下 github.com 域名会被污染或间歇超时，API 通常可用；
    API 失败再回退 releases/latest 网页 302 取版本号。"""
    api = ("https://api.github.com/repos/%s/%s/releases/latest"
           % (GITHUB_OWNER, GITHUB_REPO))
    try:
        req = urllib.request.Request(api, headers={
            "User-Agent": UPDATE_UA, "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        ver = (data.get("tag_name") or "").lstrip("vV") or None
        asset_id = None
        for a in (data.get("assets") or []):
            if a.get("name") == UPDATE_ASSET:
                asset_id = a.get("id")
                break
        _update_log("api check version=%s asset_id=%s" % (ver, asset_id))
        if ver:
            return {"version": ver, "asset_id": asset_id}
    except Exception as exc:
        _update_log("api check failed %s" % exc)

    url = ("https://github.com/%s/%s/releases/latest?cb=%d"
           % (GITHUB_OWNER, GITHUB_REPO, int(time.time())))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UPDATE_UA,
                                                   "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            final = resp.geturl()
        m = re.search(r"/releases/tag/v?([0-9][0-9A-Za-z._-]*)", final)
        if m:
            _update_log("web check version=%s" % m.group(1))
            return {"version": m.group(1), "asset_id": None}
    except Exception as exc:
        _update_log("web check failed %s" % exc)
    return {"version": None, "asset_id": None}


def download_update(info, progress=None):
    """下载最新版 EXE，返回 (文件路径, 字节数)。
    通道 1：GitHub API 资产接口（api.github.com → release-assets 域名），不走 github.com；
    通道 2：releases/latest 固定别名直链兜底。每个通道重试 2 次。"""
    remote = info.get("version") or "unknown"
    os.makedirs(UPDATE_DIR, exist_ok=True)
    target = os.path.join(UPDATE_DIR, "NF-PC-Plus-%s.exe" % remote)
    part = "%s.%d.part" % (target, os.getpid())
    channels = []
    if info.get("asset_id"):
        channels.append(("api-asset",
                         "https://api.github.com/repos/%s/%s/releases/assets/%s"
                         % (GITHUB_OWNER, GITHUB_REPO, info["asset_id"]),
                         "application/octet-stream"))
    channels.append(("web",
                     "https://github.com/%s/%s/releases/latest/download/%s?cb=%d"
                     % (GITHUB_OWNER, GITHUB_REPO, UPDATE_ASSET, int(time.time())),
                     "*/*"))
    errors = []
    for name, url, accept in channels:
        for attempt in (1, 2):
            done = 0
            try:
                _update_log("download %s#%d -> %s" % (name, attempt, url))
                req = urllib.request.Request(url, headers={"User-Agent": UPDATE_UA,
                                                           "Accept": accept})
                with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as f:
                    total = int(resp.headers.get("Content-Length") or 0)
                    last = 0.0
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress and time.time() - last > 0.3:
                            last = time.time()
                            progress(done, total)
                if done < 1024 * 1024:
                    raise RuntimeError("下载文件过小（%d 字节），可能不是程序包" % done)
                with open(part, "rb") as f:
                    if f.read(2) != b"MZ":
                        raise RuntimeError("下载文件不是 Windows 可执行文件")
                for _ in range(5):
                    try:
                        if os.path.exists(target):
                            os.remove(target)
                        os.replace(part, target)
                        break
                    except Exception:
                        time.sleep(1)
                else:
                    raise RuntimeError("更新包无法写入目标文件（可能被占用）")
                _update_log("download done via %s %d bytes" % (name, done))
                return target, done
            except Exception as exc:
                errors.append("%s#%d: %s" % (name, attempt, exc))
                _update_log("download fail %s" % errors[-1])
                try:
                    if os.path.exists(part):
                        os.remove(part)
                except Exception:
                    pass
                time.sleep(2)
    raise RuntimeError("；".join(errors[-2:]))


UPDATE_DONE_MARK = os.path.join(tempfile.gettempdir(), "nfpc_update_done.json")


def dir_writable(folder):
    """检测目录是否可写；Program Files 等目录需要管理员权限。"""
    probe = os.path.join(folder, ".nfpc_write_%d" % os.getpid())
    try:
        with open(probe, "wb") as f:
            f.write(b"0")
        os.remove(probe)
        return True
    except OSError:
        return False


def replace_self_and_restart(target):
    """由新版自身完成覆盖：等旧进程退出 → 复制自身到目标 → 写完成标记 → 启动目标。
    不使用 cmd 批处理，避免中文路径编码与「脚本未被执行」问题。"""
    me = _app_exe_path()
    target = os.path.abspath(target)
    if os.path.normcase(me) == os.path.normcase(target):
        return
    try:
        size = os.path.getsize(me)
    except OSError:
        size = 0
    replaced = False
    for _ in range(120):
        try:
            shutil.copy2(me, target)
            if size and os.path.getsize(target) == size:
                replaced = True
                break
        except OSError:
            pass
        time.sleep(0.5)
    if replaced:
        try:
            with open(UPDATE_DONE_MARK, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "time": time.time()}, f)
        except OSError:
            pass
        _update_log("apply done -> %s" % target)
    else:
        _update_log("apply failed: target still locked")
    # 成功则启动新程序；失败则启动原程序，保证用户仍有可用程序
    subprocess.Popen([target if replaced else me])

# 醒目配色（红/蓝/黄体系；换肤时由 apply_skin 全局替换）
C_BG = "#F4F6FB"        # 窗口底色
C_CARD = "#FFFFFF"      # 卡片底色
C_RED = "#D32F2F"       # 标题红
C_BLUE = "#1565C0"      # 字段蓝
C_DARK = "#263238"      # 正文深灰
C_GRAY = "#78909C"      # 次要灰
C_YELLOW = "#FFD400"    # 占用黄
C_GREEN = "#2E7D32"     # 正常绿
C_GRID = "#DDE3EC"      # 边框
# 全部控件使用系统默认字体（Tk 默认字号），无自设字号体系

HKLM = winreg.HKEY_LOCAL_MACHINE

# 公网IP查询源（依次尝试，任一成功即返回）
PUBLIC_IP_APIS = [
    "https://api.ipify.org",
    "https://ip.3322.net",
    "https://api.ip.sb/ip",
    "https://myip.ipip.net",
]
PUBLIC_IP_TIMEOUT = 5

# nvidia-smi 查询字段：序号,名称,核心占用,显存已用,显存总量,温度,核心频率,风扇
NVIDIA_SMI_FIELDS = "index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,clocks.current.graphics,fan.speed,driver_version,vbios_version"

# Win32 显示器枚举常量
DISPLAY_DEVICE_ATTACHED = 0x1
ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
CREATE_NO_WINDOW = 0x08000000

# 显卡波动曲线：显示名/键/颜色/量程下限/量程上限/单位
CURVES = [
    ("占用率", "util", C_RED, 0, 100, "%"),
    ("显存", "mem", C_BLUE, 0, 16384, "MB"),
    ("温度", "temp", C_GREEN, 0, 100, "℃"),
    ("频率", "clock", "#6A1B9A", 0, 3000, "MHz"),
    ("风扇", "fan", "#EF6C00", 0, 100, "%"),
    ("帧率", "fps", "#00838F", 0, 240, "FPS"),
]

# ============================================================
# 皮肤库
# 色值来源：GitHub 20款取自各主题官方配色规范（Dracula/Nord/Solarized/One Dark/
# Catppuccin/Tokyo Night/Rosé Pine/Everforest/GitHub Theme/Night Owl/Ayu/
# Synthwave 84/Material Palenight/Monokai/Kanagawa 等）；
# 网络30款取自系统与主流软件公开配色（Windows11/7/98、macOS、Fluent、VS Code、
# Visual Studio、IntelliJ/Darcula、Notion、Telegram、Discord、Slack、Spotify、
# YouTube、知乎、哔哩哔哩、淘宝、京东、微信、支付宝、飞书、钉钉、小米、鸿蒙、
# 网易云音乐、极夜纯黑OLED）。
# 字段顺序：bg窗口 / card卡片 / grid边框 / dark正文 / blue键名 / red强调 /
#           green正常 / gray次要 / yellow按钮 / hover按钮悬停 / status状态栏 / canvas曲线画布
# ============================================================
SKIN_FIELDS = ("bg", "card", "grid", "dark", "blue", "red",
               "green", "gray", "yellow", "hover", "status", "canvas")
DEFAULT_SKIN = "哔哩哔哩粉"
SKINS = [
    ("经典默认", "#F4F6FB", "#FFFFFF", "#DDE3EC", "#263238", "#1565C0", "#D32F2F",
     "#2E7D32", "#78909C", "#FFD400", "#FFE680", "#ECEFF4", "#F8FAFD"),
    # ---- GitHub 热门 20 款 ----
    ("Dracula 暗紫", "#282A36", "#343746", "#44475A", "#F8F8F2", "#8BE9FD", "#FF5555",
     "#50FA7B", "#6272A4", "#F1FA8C", "#FFEB99", "#21222C", "#3A3D4A"),
    ("Nord 极夜蓝", "#2E3440", "#3B4252", "#4C566A", "#ECEFF4", "#88C0D0", "#BF616A",
     "#A3BE8C", "#7B88A1", "#EBCB8B", "#F2DCB8", "#434C5E", "#434C5E"),
    ("Gruvbox 暖浅", "#EBDBB2", "#FBF1C7", "#D5C4A1", "#3C3836", "#076678", "#9D0006",
     "#79740E", "#7C6F64", "#D79921", "#E7BE55", "#F9F5D7", "#FDF6E3"),
    ("Solarized 浅", "#EEE8D5", "#FDF6E3", "#DDD6C1", "#586E75", "#268BD2", "#DC322F",
     "#859900", "#93A1A1", "#B58900", "#EDBD61", "#E4DDC8", "#FAF4E4"),
    ("Solarized 暗", "#002B36", "#073642", "#0B4A5C", "#93A1A1", "#268BD2", "#DC322F",
     "#859900", "#657B7B", "#B58900", "#EDBD61", "#00323F", "#0A4250"),
    ("One Dark", "#282C34", "#2C323C", "#3E4451", "#ABB2BF", "#61AFEF", "#E06C75",
     "#98C379", "#5C6370", "#E5C07B", "#F2CD7C", "#21252B", "#2D323B"),
    ("One Light", "#FAFAFA", "#FFFFFF", "#E5E5E5", "#383A42", "#4078F2", "#E45649",
     "#50A14F", "#A0A1A7", "#C18401", "#DDB84F", "#F0F0F0", "#F5F5F5"),
    ("Catppuccin 拿铁", "#EFF1F5", "#FFFFFF", "#CCD0DA", "#4C4F69", "#1E66F5", "#D20F39",
     "#40A02B", "#9CA0B0", "#DF8E1D", "#EFA75C", "#E6E9EF", "#E6E9EF"),
    ("Catppuccin 奶昔", "#292C3C", "#303446", "#414559", "#C6D0F5", "#8CAAEE", "#E78284",
     "#A6D189", "#949CBB", "#E5C890", "#F0DAAD", "#23253A", "#303446"),
    ("Tokyo Night 东京夜", "#16161E", "#1F2335", "#292E42", "#C0CAF5", "#7AA2F7", "#F7768E",
     "#9ECE6A", "#565F89", "#E0AF68", "#EEC48D", "#1A1B26", "#1A1B26"),
    ("Rosé Pine 黎明", "#FAF4ED", "#FFF9F5", "#E8E0D8", "#575279", "#286983", "#B4637A",
     "#56949F", "#98A2AB", "#EA9D34", "#F2B866", "#F2EDE7", "#F5EFE7"),
    ("Everforest 森林浅", "#EFEBD4", "#FFFBF3", "#DAD5BE", "#5C6A72", "#3A94C5", "#E67E80",
     "#83C092", "#9DA9A0", "#DBBC7F", "#EBCF9F", "#E4E0CB", "#F4F0DA"),
    ("GitHub Light", "#F6F8FA", "#FFFFFF", "#D0D7DE", "#1F2328", "#0969DA", "#CF222E",
     "#1A7F37", "#6E7781", "#BF8700", "#E3B341", "#EFF2F5", "#F6F8FA"),
    ("GitHub Dark", "#0D1117", "#161B22", "#30363D", "#E6EDF3", "#58A6FF", "#F85149",
     "#3FB950", "#8B949E", "#D29922", "#E3B341", "#161B22", "#161B22"),
    ("Night Owl 夜枭", "#011627", "#0B2942", "#1D3453", "#D6DEEB", "#82AAFF", "#EF5350",
     "#22DA6E", "#637777", "#FAD430", "#FBEB9E", "#011021", "#081C30"),
    ("Ayu Light", "#FAFAFA", "#FFFFFF", "#E6E8E9", "#5C6166", "#399EE6", "#F07171",
     "#86B300", "#8A9199", "#F2AE49", "#F7C97E", "#F2F2F2", "#FCFCFC"),
    ("Synthwave 84", "#262335", "#2D2B40", "#36334D", "#F8F8F2", "#36F9F6", "#FE4450",
     "#72F1B8", "#848BB0", "#F97E72", "#FF9A80", "#1E1C2E", "#241F35"),
    ("Material Palenight", "#252839", "#2C3049", "#3A3F5C", "#A6ACCD", "#82AAFF", "#F07178",
     "#C3E88D", "#676E95", "#FFCB6B", "#FFDD96", "#1F2233", "#2A2E44"),
    ("Monokai", "#272822", "#2E2F28", "#3E3D32", "#F8F8F2", "#66D9EF", "#F92672",
     "#A6E22E", "#75715E", "#E6DB74", "#F5EEA9", "#1E1F1C", "#2B2C24"),
    ("Kanagawa 浪", "#1F1F28", "#2A2A37", "#363646", "#DCDCDC", "#7E9CD8", "#C34043",
     "#98BB6C", "#727169", "#FFA066", "#F2B28C", "#16161D", "#1A1A22"),
    # ---- 网络其他 30 款 ----
    ("Windows 11 浅色", "#F3F3F3", "#FFFFFF", "#E5E5E5", "#1B1B1B", "#0067C0", "#C42B1C",
     "#0F7B0F", "#616161", "#FFB900", "#FFC933", "#EAEAEA", "#FBFBFB"),
    ("Windows 11 深色", "#202020", "#2B2B2B", "#3F3F3F", "#FFFFFF", "#4CC2FF", "#FF99A4",
     "#6CCB5F", "#A0A0A0", "#FFC83D", "#FFD670", "#272727", "#2E2E2E"),
    ("Windows 7 Aero", "#EAF1FB", "#FFFFFF", "#A8C4E4", "#1E395B", "#2E75B6", "#C42B1C",
     "#217346", "#6E7B8B", "#F5C518", "#FFDA6B", "#D8E6F8", "#F4F9FE"),
    ("Windows 98 经典", "#C0C0C0", "#D4D0C8", "#808080", "#000000", "#000080", "#800000",
     "#008000", "#6E6E6E", "#F0DE48", "#F6EB8A", "#C8C4BC", "#DFDFDF"),
    ("macOS 浅色", "#F5F5F7", "#FFFFFF", "#D2D2D7", "#1D1D1F", "#007AFF", "#FF3B30",
     "#34C759", "#8E8E93", "#FFCC00", "#F5D65C", "#ECECEC", "#FAFAFC"),
    ("macOS 深色", "#232326", "#2C2C2E", "#3A3A3C", "#F5F5F7", "#0A84FF", "#FF453A",
     "#30D158", "#98989D", "#FFD60A", "#FFE066", "#1C1C1E", "#2C2C2E"),
    ("Fluent 云母蓝", "#E9F0FB", "#F7FAFF", "#C4D6EE", "#1B3A5C", "#005FB8", "#C42B1C",
     "#0F7B0F", "#5D6B7A", "#FFB900", "#FFCB33", "#DCE9F8", "#F2F7FD"),
    ("VS Code 浅色", "#F3F3F3", "#FFFFFF", "#DADADA", "#3B3B3B", "#007ACC", "#E51400",
     "#388A34", "#767676", "#F5A623", "#FFC55C", "#E7E7E7", "#F8F8F8"),
    ("VS Code 深色", "#1E1E1E", "#252526", "#37373D", "#D4D4D4", "#3794FF", "#F14C4C",
     "#89D185", "#858585", "#CCA700", "#EFD344", "#323233", "#292929"),
    ("Visual Studio 深色", "#252526", "#333337", "#3F3F46", "#F1F1F1", "#007ACC", "#E5484D",
     "#4EC9B0", "#999999", "#FFCA28", "#FFDA6E", "#2D2D30", "#2D2D30"),
    ("IntelliJ Light", "#F2F2F2", "#FFFFFF", "#D9D9D9", "#000000", "#3574F0", "#D64545",
     "#499C54", "#808080", "#F5C518", "#F8D873", "#EAEAEB", "#FAFAFA"),
    ("Darcula", "#3C3F41", "#45494B", "#606366", "#BBBBBB", "#6897BB", "#FF6B68",
     "#A5C261", "#808080", "#FFC66D", "#FFDE9E", "#313335", "#2B2B2B"),
    ("Notion 浅色", "#F7F7F5", "#FFFFFF", "#E9E9E7", "#37352F", "#2383E2", "#EB5757",
     "#0F7B6C", "#9B9A97", "#E9AB1F", "#F5C65A", "#EFEFED", "#FCFCFA"),
    ("Telegram 深蓝", "#17212B", "#232E3C", "#2E3B4E", "#E8EEF5", "#3390EC", "#E17076",
     "#2ACB5D", "#7E93A4", "#F5B942", "#F8CE74", "#101C28", "#1D2C3B"),
    ("Discord 深灰", "#2F3136", "#36393F", "#4F545C", "#DCDDDE", "#5865F2", "#ED4245",
     "#57F287", "#72767D", "#FEE75C", "#FFF29A", "#202225", "#2F3136"),
    ("Slack 葡萄紫", "#3F0E40", "#4A154B", "#6B3D6C", "#F2EAF2", "#36C5F0", "#E01E5A",
     "#2EB67D", "#BCABBC", "#ECB22E", "#F2CB61", "#350D36", "#451446"),
    ("Spotify 深绿", "#121212", "#181818", "#282828", "#EAEAEA", "#509BF5", "#F15E6C",
     "#1DB954", "#A7A7A7", "#FFC862", "#FFDD94", "#0A0A0A", "#1A1A1A"),
    ("YouTube 深色", "#0F0F0F", "#1F1F1F", "#3E3E3E", "#F1F1F1", "#3EA6FF", "#FF0033",
     "#2F9E44", "#AAAAAA", "#FDDD48", "#F7E381", "#212121", "#181818"),
    ("知乎蓝", "#F6F6F6", "#FFFFFF", "#E2E2E2", "#1A1A1A", "#056DE8", "#F0413E",
     "#11A75C", "#999999", "#F5A623", "#F8BF5A", "#EFEFEF", "#FAFAFA"),
    ("哔哩哔哩粉", "#F1F2F3", "#FFFFFF", "#E3E5E7", "#18191C", "#00AEEC", "#FB7299",
     "#02B340", "#9499A0", "#FFB027", "#FFC65E", "#EDEFF1", "#F6F7F8"),
    ("淘宝橙", "#FFF6E9", "#FFFFFF", "#F3DCC5", "#4A2C16", "#1677FF", "#FF5000",
     "#00A54F", "#9C8A78", "#FF9A00", "#FFB84D", "#FFEFD9", "#FFFBF4"),
    ("京东红", "#F5F5F5", "#FFFFFF", "#E3E3E3", "#232426", "#2B7FFF", "#E1251B",
     "#04B45F", "#8C8C8C", "#FFA000", "#FFC04D", "#FBE9E9", "#FAFAFA"),
    ("微信绿", "#EDEDED", "#F7F7F7", "#D9D9D9", "#191919", "#10AEFF", "#FA5151",
     "#07C160", "#888888", "#FFC300", "#FFDA5C", "#E4E4E4", "#F2F2F2"),
    ("支付宝蓝", "#F5F7FA", "#FFFFFF", "#D9E2EE", "#333333", "#1677FF", "#FF3B30",
     "#00A854", "#8C8C8C", "#FFA940", "#FFC069", "#E8F0FE", "#F7FAFF"),
    ("飞书深色", "#1A1D26", "#232730", "#343946", "#E8EAF0", "#3370FF", "#F54A45",
     "#34C724", "#8F959E", "#FF8800", "#FFAA33", "#14161D", "#202329"),
    ("钉钉蓝", "#F4F6FB", "#FFFFFF", "#D8E0F0", "#1F2329", "#0089FF", "#F5222D",
     "#52C41A", "#8C93A5", "#FFA940", "#FFC069", "#E6EBF7", "#F7FAFF"),
    ("小米澎湃浅色", "#F7F8FA", "#FFFFFF", "#E6E6E6", "#333333", "#1989FA", "#FF6900",
     "#00B578", "#9095A1", "#FFB02E", "#FFC85C", "#EDEFF3", "#F9FAFB"),
    ("鸿蒙浅色", "#F1F3F5", "#FFFFFF", "#DCE0E6", "#1A1A1A", "#0A59F7", "#FA2C19",
     "#00A870", "#9098A8", "#FF9E0D", "#FFBB55", "#E8EBF0", "#F7F9FB"),
    ("网易云音乐红", "#F5F5F5", "#FFFFFF", "#E3E3E3", "#333333", "#2E5CAC", "#C20C0C",
     "#3FA45B", "#999999", "#FFA636", "#FFBE6B", "#F1E3E3", "#FAF5F5"),
    ("极夜纯黑", "#000000", "#0D0D0D", "#1F1F1F", "#E6E6E6", "#4DA3FF", "#FF5252",
     "#69F0AE", "#9E9E9E", "#FFD54F", "#FFE382", "#0A0A0A", "#0A0A0A"),
]
assert len(SKINS) == 51 and len(set(s[0] for s in SKINS)) == 51
assert all(len(s) == len(SKIN_FIELDS) + 1 for s in SKINS)
SKIN_NAMES = [s[0] for s in SKINS]
SKIN_PALS = {s[0]: dict(zip(SKIN_FIELDS, s[1:])) for s in SKINS}


# ============================================================
# 数据采集层
# ============================================================
def reg_read(root, path, name):
    """读注册表字符串值，失败返回空串"""
    try:
        key = winreg.OpenKey(root, path)
        try:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val).strip()
        finally:
            winreg.CloseKey(key)
    except OSError:
        return ""


def _iter_reg_keys(key):
    """遍历已打开注册表键的全部子键，产出 (子键句柄, 子键名)；句柄逐一用毕即关"""
    i = 0
    while True:
        try:
            name = winreg.EnumKey(key, i)
        except OSError:
            return
        i += 1
        try:
            k = winreg.OpenKey(key, name)
        except OSError:
            continue
        try:
            yield k, name
        finally:
            winreg.CloseKey(k)


def _reg_val(k, name):
    """读已打开注册表键的字符串值，失败返回空串"""
    try:
        return str(winreg.QueryValueEx(k, name)[0] or "").strip()
    except OSError:
        return ""


def get_os_display_name():
    """友好显示的OS名称（含Windows 10/11判定）"""
    try:
        ver = sys.getwindowsversion()
        if ver.major == 10 and ver.build >= 22000:
            name = "Windows 11"
        elif ver.major == 10:
            name = "Windows 10"
        else:
            name = "Windows %d.%d" % (ver.major, ver.minor)
        return "%s (Build %d)" % (name, ver.build)
    except Exception:
        return "%s %s" % (platform.system(), platform.release())


def get_gpu_driver_date():
    """显卡驱动安装日期（显示适配器类注册表 DriverDateData，优先NVIDIA卡）"""
    best = None
    try:
        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        root = winreg.OpenKey(HKLM, base)
        try:
            for k, sub in _iter_reg_keys(root):
                if not re.match(r"^\d{4}$", sub):
                    continue
                try:
                    raw = winreg.QueryValueEx(k, "DriverDateData")[0]
                    desc = str(winreg.QueryValueEx(k, "DriverDesc")[0] or "")
                except OSError:
                    continue
                if not raw or len(raw) < 8:
                    continue
                ft = int.from_bytes(raw[:8], "little")
                if ft <= 0:
                    continue
                dt = datetime.datetime.fromtimestamp((ft - 116444736000000000) / 1e7)
                if "nvidia" in desc.lower() or best is None:
                    best = dt.strftime("%Y-%m-%d")
        finally:
            winreg.CloseKey(root)
    except OSError:
        pass
    return best or "未知"


def get_os_install_time():
    """操作系统安装时间（注册表 InstallDate，随原地升级刷新）"""
    ts = reg_read(HKLM, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "InstallDate")
    try:
        return datetime.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "未知"


def get_user_and_uptime():
    boot = psutil.boot_time()
    up = datetime.datetime.now() - datetime.datetime.fromtimestamp(boot)
    days, secs = up.days, up.seconds
    txt = "%d天%d小时%d分" % (days, secs // 3600, secs % 3600 // 60)
    return {"当前霸霸": os.getlogin() if hasattr(os, "getlogin") else os.environ.get("USERNAME", "未知"),
            "主机名": platform.node() or "未知",
            "开机时间": datetime.datetime.fromtimestamp(boot).strftime("%Y-%m-%d %H:%M:%S"),
            "已运行": txt}


def get_cpu_static():
    """CPU静态信息（型号来自注册表）"""
    model = reg_read(HKLM,
                     r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                     "ProcessorNameString") or platform.processor()
    freq = psutil.cpu_freq()
    return {"CPU型号": model,
            "物理核心": "%d 核" % psutil.cpu_count(logical=False),
            "逻辑核心": "%d 线程" % psutil.cpu_count(logical=True),
            "基础频率": ("%.2f GHz" % (freq.max / 1000)) if freq else "未知"}


def get_cpu_percent():
    """CPU整体占用率"""
    return psutil.cpu_percent(interval=0.3)


def get_cpu_percpu():
    """每逻辑核心占用率（自上次调用以来的平均值）"""
    return psutil.cpu_percent(interval=None, percpu=True)


def get_memory():
    m = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return {"内存总量": _gb(m.total), "已用内存": _gb(m.used), "可用内存": _gb(m.available),
            "使用率": m.percent,
            "虚拟内存总量": _gb(sw.total), "虚拟内存已用": _gb(sw.used)}


def _gb(n):
    return "%.1f GB" % (n / 1024 ** 3)


def get_disks():
    """各分区容量信息"""
    rows = []
    for p in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(p.mountpoint)
        except (OSError, PermissionError):
            continue
        rows.append((p.device, p.fstype, u.total, u.used, u.free, u.percent))
    return rows


def get_board_bios():
    base = r"HARDWARE\DESCRIPTION\System\BIOS"
    man = reg_read(HKLM, base, "SystemManufacturer")
    prod = reg_read(HKLM, base, "SystemProductName")
    board = reg_read(HKLM, base, "BaseBoardProduct")
    bver = reg_read(HKLM, base, "BIOSVersion")
    bdate = reg_read(HKLM, base, "BIOSReleaseDate")
    bvendor = reg_read(HKLM, base, "BIOSVendor")
    return {"主板/机型": ("%s %s" % (man, prod)).strip() or "未知",
            "板载编号": board or "未知",
            "BIOS厂商": bvendor or "未知",
            "BIOS版本": bver or "未知",
            "BIOS日期": bdate or "未知"}


def get_gpus():
    """枚举在用显卡：剔除虚拟适配器；NVIDIA卡以nvidia-smi实测为准（过滤拆机残留条目）"""
    gpus = []
    cls = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        key = winreg.OpenKey(HKLM, cls)
        count = winreg.QueryInfoKey(key)[0]
        for i in range(count):
            try:
                sub = winreg.OpenKey(key, "%04d" % i)
                val, _ = winreg.QueryValueEx(sub, "DriverDesc")
                name = str(val).strip()
                if name and name not in gpus:
                    gpus.append(name)
                winreg.CloseKey(sub)
            except OSError:
                continue
        winreg.CloseKey(key)
    except OSError:
        pass
    # 剔除虚拟显示适配器（模拟器/远程显示等）
    gpus = [n for n in gpus if "virtual" not in n.lower()]
    # NVIDIA卡以 nvidia-smi 实测为准：不在列表中的视为拆机后残留注册表条目
    try:
        out = subprocess.run([_find_nvidia_smi(), "--list-gpus"],
                             capture_output=True, text=True, timeout=4,
                             creationflags=CREATE_NO_WINDOW)
        live_names = set()
        for line in out.stdout.splitlines():
            m = re.match(r"GPU \d+: (.+?) \(UUID", line.strip())
            if m:
                live_names.add(m.group(1).strip())
        if out.returncode == 0 and live_names:
            gpus = [n for n in gpus if not ("nvidia" in n.lower() and n not in live_names)]
    except Exception:
        pass
    return gpus or ["未知"]


def _find_nvidia_smi():
    """定位 nvidia-smi.exe（驱动标准路径）"""
    cands = [
        os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        "nvidia-smi",
    ]
    for c in cands:
        if c != "nvidia-smi" and os.path.isfile(c):
            return c
    return "nvidia-smi"  # 交给 PATH


def get_gpu_realtime():
    """NVIDIA显卡实时参数：{卡名: (核心占用%, 显存已用MB, 显存总量MB, 温度℃, 核心频率MHz, 风扇%)}"""
    result = {}
    try:
        out = subprocess.run(
            [_find_nvidia_smi(), "--query-gpu=%s" % NVIDIA_SMI_FIELDS,
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=CREATE_NO_WINDOW)
        if out.returncode != 0 or not out.stdout.strip():
            return result
        for line in out.stdout.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 8:
                continue
            name = parts[1]

            def _num(s):
                s2 = s.replace("℃", "").replace("°C", "").replace("%", "").strip()
                return float(s2) if s2.replace(".", "", 1).isdigit() else None

            vals = tuple(_num(x) for x in parts[2:8]) + (parts[8], parts[9])
            if name:
                result[name] = vals  # (util, mem_used, mem_total, temp, clock, fan, driver, vbios)
    except Exception:
        pass
    return result


# ---------- 显示器枚举（Win32 API，ctypes 原创实现） ----------
class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class _DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", ctypes.c_long),
        ("dmPositionY", ctypes.c_long),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT),
        ("dmDuplex", wintypes.SHORT),
        ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT),
        ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.SHORT),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


def _res_path(fname):
    """资源文件动态定位：依次尝试 PyInstaller 的 _MEIPASS、Nuitka onefile 解压目录
    (sys.prefix)、exe/源码所在目录；每处先查 resources\\ 子目录再查根目录。
    任一根目录下 resources\\fname 命中即返回，程序目录改名后仍有效。"""
    if getattr(sys, "frozen", False):
        here = os.path.dirname(os.path.abspath(sys.executable))
    else:
        here = os.path.dirname(os.path.abspath(__file__))
    roots = []
    for r in (getattr(sys, "_MEIPASS", "") or "",
              getattr(sys, "prefix", "") or "",
              here,
              os.path.dirname(os.path.abspath(sys.executable or ""))):
        if r and r not in roots:
            roots.append(r)
    for r in roots:
        for p in (os.path.join(r, "resources", fname), os.path.join(r, fname)):
            if os.path.isfile(p):
                return p
    return None


# ---------- 网络邻居枚举（Win32 WNet 网络邻居 API，ctypes 原创实现） ----------
class _NETRESOURCEW(ctypes.Structure):
    _fields_ = [("dwScope", wintypes.DWORD), ("dwType", wintypes.DWORD),
                ("dwDisplayType", wintypes.DWORD), ("dwUsage", wintypes.DWORD),
                ("lpLocalName", wintypes.LPWSTR), ("lpRemoteName", wintypes.LPWSTR),
                ("lpComment", wintypes.LPWSTR), ("lpProvider", wintypes.LPWSTR)]

_WNET_NO_ERROR = 0
_RR_GLOBALNET = 2
_RR_TYPE_ANY = 0
_RR_TYPE_DISK = 1
_RR_USAGE_CONTAINER = 2
_RR_DISPLAY_SERVER = 2


def _wnet_enum(nr_dict=None):
    """枚举一层网络资源；nr_dict 为 None 时从提供程序根开始。
    返回 [{'scope','type','display','usage','local','remote','comment','provider'}]"""
    mpr = ctypes.WinDLL("mpr")
    mpr.WNetOpenEnumW.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(_NETRESOURCEW), ctypes.POINTER(wintypes.HANDLE)]
    mpr.WNetOpenEnumW.restype = wintypes.DWORD
    mpr.WNetEnumResourceW.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                                      ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    mpr.WNetEnumResourceW.restype = wintypes.DWORD
    nr = None
    if nr_dict is not None:
        nr = _NETRESOURCEW()
        nr.dwScope, nr.dwType, nr.dwDisplayType, nr.dwUsage = (
            nr_dict["scope"], nr_dict["type"], nr_dict["display"], nr_dict["usage"])
        nr.lpLocalName = nr_dict["local"] or None
        nr.lpRemoteName = nr_dict["remote"] or None
        nr.lpComment = nr_dict["comment"] or None
        nr.lpProvider = nr_dict["provider"] or None
    h = wintypes.HANDLE()
    rc = mpr.WNetOpenEnumW(_RR_GLOBALNET, _RR_TYPE_ANY, 0, nr, ctypes.byref(h))
    if rc != _WNET_NO_ERROR:
        return []
    out = []

    def _s(p):
        try:
            return ctypes.wstring_at(p) if p else ""
        except Exception:
            return ""

    try:
        while True:
            count = wintypes.DWORD(32)
            size = wintypes.DWORD(64 * 1024)
            buf = ctypes.create_string_buffer(size.value)
            rc = mpr.WNetEnumResourceW(h, ctypes.byref(count), buf, ctypes.byref(size))
            if rc != _WNET_NO_ERROR:
                break
            arr = ctypes.cast(buf, ctypes.POINTER(_NETRESOURCEW))
            for i in range(count.value):
                e = arr[i]
                out.append({"scope": e.dwScope, "type": e.dwType, "display": e.dwDisplayType,
                            "usage": e.dwUsage, "local": _s(e.lpLocalName),
                            "remote": _s(e.lpRemoteName), "comment": _s(e.lpComment),
                            "provider": _s(e.lpProvider)})
    finally:
        mpr.WNetCloseEnum(h)
    return out


PRN_PS_QUERY = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
                "$s=@{}; Get-Printer -EA SilentlyContinue | ForEach-Object "
                "{ $s[$_.Name]=$_.PrinterStatus };"
                "$o=@(Get-CimInstance Win32_Printer -EA SilentlyContinue | ForEach-Object { "
                "[PSCustomObject]@{Name=$_.Name;PortName=$_.PortName;Network=$_.Network;"
                "Comment=$_.Comment;Default=[bool]$_.Default;WorkOffline=[bool]$_.WorkOffline;"
                "SpoolerStatus=$(if($s.ContainsKey($_.Name)){$s[$_.Name]}else{-1})}});"
                "$o | ConvertTo-Json -Compress -Depth 3")

_WIA_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{6bdd1fc6-810f-11d0-bec7-08002be2092f}"


def _is_net_printer_port(net_flag, port):
    """网络打印机端口判定：共享标记 / WSD无线发现端口 / 含IP地址端口(含EP_/IP_等前缀) / MAC地址端口"""
    if net_flag:
        return True
    p = (port or "").strip()
    if p.upper().startswith("WSD-"):
        return True
    if re.search(r"\d{1,3}(?:\.\d{1,3}){3}", p):
        return True
    if re.fullmatch(r"[0-9A-Fa-f]{12}", p):
        return True
    return False


def _ps_run(q, timeout):
    """运行 PowerShell 命令，成功且有输出返回 stdout 文本；失败或异常返回 None"""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", q],
                           capture_output=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0 or not (r.stdout or "").strip():
            return None
        return r.stdout.strip()
    except Exception:
        return None


def _ps_json(q, timeout=20, as_list=True):
    """运行 PowerShell 命令并解析 JSON 输出；失败返回 None。
    as_list=True 时单对象自动包为列表（对应 @(…|ConvertTo-Json) 查询）。"""
    out = _ps_run(q, timeout)
    if out is None:
        return None
    try:
        data = json.loads(out)
    except Exception:
        return None
    if as_list and isinstance(data, dict):
        data = [data]
    return data


def _ps_stdout(q, timeout):
    """运行 PowerShell 命令返回 stdout 文本；异常返回空串"""
    return _ps_run(q, timeout) or ""


def _uac_result(out, ok_msg, fail_msg):
    """按 UAC 提权 PowerShell 回显（OK/CANCEL）判定执行结果"""
    out = out.upper()
    if "CANCEL" in out:
        return False, "已在管理员权限确认中取消"
    if "OK" in out:
        return True, ok_msg
    return False, fail_msg


def get_printers_full():
    """全部打印机：[(名称, 端口, 说明, 网络设备, 默认, 在线)]
    在线 = 打印后台状态（Get-Printer）无脱机位0x80 且 Win32_Printer 未标记脱机；
    打印后台查询不到的打印机按未脱机处理；默认打印机含本机USB直连。"""
    out = []
    for p in (_ps_json(PRN_PS_QUERY, 15) or []):
        name = str(p.get("Name") or "").strip()
        port = str(p.get("PortName") or "").strip()
        if not name:
            continue
        spool = p.get("SpoolerStatus")
        offline = bool(p.get("WorkOffline")) or (
            isinstance(spool, int) and spool >= 0 and (spool & 0x80) != 0)
        out.append((name, port, str(p.get("Comment") or "").strip(),
                    _is_net_printer_port(p.get("Network"), port),
                    bool(p.get("Default")), not offline))
    return out


def _pnp_imaging_present():
    """在位成像设备（Get-PnpDevice Class=Image）：[{name, id, present}]"""
    q = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
         "$o=@(Get-PnpDevice -Class Image -EA SilentlyContinue | "
         "Select-Object FriendlyName,InstanceId,Present);"
         "$o | ConvertTo-Json -Compress -Depth 3")
    return [{"name": str(e.get("FriendlyName") or "").strip().lower(),
             "id": str(e.get("InstanceId") or "").strip().lower(),
             "present": bool(e.get("Present"))}
            for e in (_ps_json(q) or [])]


def get_network_scanners():
    """扫描仪/成像设备：[(设备名, 说明, 在线)]
    WIA设备类注册表逐键枚举（设备真名取 FriendlyName / PNPX_FriendlyName），
    按硬件ID / WSD URN / 设备名关联 PnP 在位实例标记在线状态，离线设备保留（界面灰显）；
    PnP 查询失败时按全部在位处理。"""
    out = []
    seen = set()
    present = [e for e in _pnp_imaging_present() if e["present"]]
    try:
        root = winreg.OpenKey(HKLM, _WIA_CLASS)
        try:
            for k, _sub in _iter_reg_keys(root):
                name = (_reg_val(k, "FriendlyName") or _reg_val(k, "PNPX_FriendlyName")
                        or _reg_val(k, "DriverDesc"))
                hwid = _reg_val(k, "MatchingDeviceId").lower()
                urn = _reg_val(k, "CreateFileName").lower()
                if not name:
                    continue
                online = not present or any(
                    (hwid and hwid in e["id"]) or
                    (urn and urn in e["id"]) or
                    (e["name"] and (e["name"] == name.lower()
                                    or e["name"].startswith(name.lower())
                                    or name.lower().startswith(e["name"])))
                    for e in present)
                if hwid.startswith("usb\\"):
                    note = "WIA成像设备（USB连接）"
                elif urn.startswith("urn:"):
                    note = "WIA成像设备（WSD无线直连）"
                else:
                    note = "WIA成像设备（网络扫描驱动）"
                if name.lower() not in seen:
                    seen.add(name.lower())
                    out.append((name, note, online))
        finally:
            winreg.CloseKey(root)
    except OSError:
        pass
    return out


def get_net_adapters():
    """网卡列表：[(名称, 状态)]，Get-NetAdapter 枚举（含已禁用网卡）"""
    q = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
         "$o=@(Get-NetAdapter -EA SilentlyContinue | Select-Object Name,Status);"
         "$o | ConvertTo-Json -Compress -Depth 3")
    st_cn = {"Up": "已启用·已连接", "Disconnected": "已启用·未插线",
             "Disabled": "已禁用", "Not Present": "不可用"}
    out = []
    for a in (_ps_json(q) or []):
        name = str(a.get("Name") or "").strip()
        if not name:
            continue
        st = str(a.get("Status") or "").strip()
        out.append((name, st_cn.get(st, st or "未知")))
    return out


def set_net_adapter(name, enable):
    """禁用/启用网卡（Enable/Disable-NetAdapter，经UAC提权执行并等待结束）
    返回 (已执行?, 消息)；霸霸在 UAC 弹窗取消时返回 (False, 提示)"""
    act = "Enable-NetAdapter" if enable else "Disable-NetAdapter"
    ps = '%s -Name "%s" -Confirm:$false' % (act, name.replace('"', '`"'))
    enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
    q = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
         "try { Start-Process powershell.exe -Verb RunAs -Wait -WindowStyle Hidden "
         "-ArgumentList '-NoProfile','-EncodedCommand','%s' -EA Stop; 'OK' } "
         "catch { 'CANCEL' }" % enc)
    return _uac_result(_ps_stdout(q, 300), "已执行", "执行异常")


# ---------- 安装软件/系统组件枚举（卸载注册表 + Get-HotFix） ----------
_UNINSTALL_ROOTS = [
    (HKLM, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    (HKLM, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
]

# 常用游戏组件对照清单（依据参考资料汇总）：(显示名, 检测类型, 参数)
_GAME_CHECKLIST = [
    ("DX12（Win10/11自带）", "os", "系统内置 DirectX 12"),
    ("基础 .NET（Win10/11自带）", "os", "系统内置 .NET 基线"),
    ("Visual C++ 2002-2003 运行库（x86，极老游戏）", "reg", r"visual c\+\+ ?2002"),
    ("Visual C++ 2005 运行库（x86/x64）", "reg", r"visual c\+\+ ?2005"),
    ("Visual C++ 2008 运行库（x86/x64）", "reg", r"visual c\+\+ ?2008"),
    ("Visual C++ 2010 运行库（x86/x64）", "reg", r"visual c\+\+ ?2010"),
    ("Visual C++ 2012 运行库（x86/x64）", "reg", r"visual c\+\+ ?2012"),
    ("Visual C++ 2013 运行库（x86/x64）", "reg", r"visual c\+\+ ?2013"),
    ("Visual C++ 2015-2022 运行库（x86/x64）", "reg", r"visual c\+\+ ?(v14|20(15|17|19|21|22))"),
    (".NET Framework 3.5（含 2.0 / 3.0，老游戏必备）", "ndp35", ""),
    (".NET Framework 4.0 ~ 4.8", "ndp4", ""),
    (".NET Desktop Runtime 5.0", "reg", r"desktop runtime.*[ -]5\."),
    (".NET Desktop Runtime 6.0", "reg", r"desktop runtime.*[ -]6\."),
    (".NET Desktop Runtime 7.0", "reg", r"desktop runtime.*[ -]7\."),
    (".NET Desktop Runtime 8.0", "reg", r"desktop runtime.*[ -]8\."),
    (".NET Desktop Runtime 9.0", "reg", r"desktop runtime.*[ -]9\."),
    (".NET Desktop Runtime 10.0", "reg", r"desktop runtime.*[ -]10\."),
    ("DirectX End-User Runtime（DX9.0c）", "file", "d3dx9_"),
    ("XACT 音频组件（随 DirectX 运行库）", "file", "xactengine"),
    ("NVIDIA PhysX System Software", "reg", r"physx system software|nvidia physx"),
    ("AGEIA PhysX Legacy（极老游戏）", "reg", r"ageia physx"),
    ("OpenAL（老游戏 3D 音频）", "reg", r"openal"),
    ("XNA Framework 3.0 / 3.1 / 4.0", "reg", r"xna"),
    ("Games for Windows - LIVE（GFWL）", "reg", r"games for windows"),
    ("MSXML 3.0", "sysfile", "msxml3.dll"),
    ("MSXML 4.0 SP3", "reg", r"msxml ?4"),
    ("MSXML 6.0", "sysfile", "msxml6.dll"),
    ("Visual Basic 6.0 Runtime", "sysfile", "msvbvm60.dll"),
    ("Visual Basic / C++ 老式运行库（x86）", "reg", r"visual basic/c\+\+ runtime"),
    ("Microsoft F# Runtime", "reg", r"f# runtime"),
    ("Vulkan Runtime", "sysfile", "vulkan-1.dll"),
    ("OpenGL Runtime", "sysfile", "opengl32.dll"),
    ("DirectPlay（老游戏联机组件）", "sysfile", "dplayx.dll"),
    ("Steamworks Redist", "note", "由 Steam 游戏自动携带，无需单独安装"),
    ("Unity Runtime", "note", "由 Unity 游戏自带，无需单独安装"),
    ("Unreal Prerequisites", "note", "由 UE 游戏自带，无需单独安装"),
    ("显卡驱动", "gpu", ""),
    ("声卡驱动", "snd", ""),
]

_UPDATE_TYPES = ("update", "hotfix", "security update", "update rollup", "service pack")


def _reg_key_mtime(hkey):
    """注册表键最后修改时间（RegQueryInfoKeyW FILETIME → 本地时间）"""
    try:
        class _FT(ctypes.Structure):
            _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]
        ft = _FT()
        rc = ctypes.windll.advapi32.RegQueryInfoKeyW(
            ctypes.c_void_p(int(hkey)), None, None, None, None, None,
            None, None, None, None, None, ctypes.byref(ft))
        val = (ft.hi << 32) | ft.lo
        if rc != 0 or val <= 0:
            return ""
        return datetime.datetime.fromtimestamp(
            (val - 116444736000000000) / 1e7).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _enum_uninstall_entries():
    """全部卸载注册表条目：[{名称,版本,发布者,安装时间,修改时间,卸载命令,系统组件,更新包}]"""
    out = []
    for root, path in _UNINSTALL_ROOTS:
        try:
            base = winreg.OpenKey(root, path)
        except OSError:
            continue
        try:
            for k, _sub in _iter_reg_keys(base):
                disp = _reg_val(k, "DisplayName")
                if not disp:
                    continue
                syscomp = False
                try:
                    syscomp = int(winreg.QueryValueEx(k, "SystemComponent")[0]) == 1
                except OSError:
                    pass
                inst = _reg_val(k, "InstallDate")
                if re.match(r"^\d{8}$", inst):
                    inst = "%s-%s-%s" % (inst[:4], inst[4:6], inst[6:8])
                size_kb = 0
                try:
                    size_kb = int(winreg.QueryValueEx(k, "EstimatedSize")[0] or 0)
                except OSError:
                    pass
                out.append({
                    "name": disp, "ver": _reg_val(k, "DisplayVersion"),
                    "pub": _reg_val(k, "Publisher"), "inst": inst,
                    "mtime": _reg_key_mtime(k) or "—",
                    "un": _reg_val(k, "UninstallString"), "sys": syscomp,
                    "upd": _reg_val(k, "ReleaseType").lower() in _UPDATE_TYPES
                           or _reg_val(k, "ParentKeyName") != "",
                    "kb": size_kb,  # EstimatedSize（KB），供大小列与总计
                })
        finally:
            winreg.CloseKey(base)
    dedup, seen = [], {}
    for e in out:
        key = (e["name"].lower(), e["ver"].lower())
        if key in seen:
            i = seen[key]
            if not dedup[i]["un"] and e["un"]:
                dedup[i] = e
            continue
        seen[key] = len(dedup)
        dedup.append(e)
    return dedup


def get_installed_software():
    """已安装软件：[(名称, 版本, 发布者, 大小, 安装时间, 修改时间, 卸载命令)]
    排除系统组件与 Windows 更新条目。"""
    rows, total_kb = [], 0
    for e in _enum_uninstall_entries():
        if e["sys"] or e["upd"] or re.search(r"\(KB\d{6,}\)", e["name"]):
            continue
        kb = e.get("kb", 0)
        total_kb += kb
        rows.append((e["name"], e["ver"] or "—", e["pub"] or "—", kb,
                     e["inst"] or "—", e["mtime"], e["un"]))
    rows.sort(key=lambda r: r[0].lower())
    return rows, total_kb


def _sys_files(prefix):
    """System32 / SysWOW64 任一目录存在指定前缀文件即算就位"""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    for d in (os.path.join(root, "System32"), os.path.join(root, "SysWOW64")):
        try:
            if any(f.lower().startswith(prefix) for f in os.listdir(d)):
                return True
        except OSError:
            continue
    return False


def scan_residuals(name, progress=None):
    """卸载后残留扫描：按软件名探测常见残留目录，返回
    [(类型, 路径, 大小B)]；路径不存在即跳过；progress(done,total,path) 可选进度回调。"""
    key = name.strip()
    env = {k: os.environ.get(k, "") for k in
           ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "USERPROFILE")}
    paths = [os.path.join(env[k], key) for k in
             ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA") if env[k]]
    if env["USERPROFILE"]:
        paths.append(os.path.join(env["USERPROFILE"], "." + key))
    paths += [os.path.join(r"C:\Program Files", key),
              os.path.join(r"C:\Program Files (x86)", key)]
    # 名称里的空格也常映射为无空格目录名（安装器惯例）
    paths += [p.replace(" ", "") for p in paths if " " in p]
    found = []
    total = len(paths)
    for i, p in enumerate(paths):
        if p and os.path.isdir(p):
            size = 0
            try:
                for r_, _, fs in os.walk(p):
                    for f in fs:
                        try:
                            size += os.path.getsize(os.path.join(r_, f))
                        except OSError:
                            pass
            except OSError:
                pass
            found.append(("文件夹", p, size))
        if progress:
            progress(i + 1, total, p or "")
    return found


def get_sound_devices():
    """声音设备名列表（Win32_SoundDevice）"""
    q = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
         "$o=@(Get-CimInstance Win32_SoundDevice -EA SilentlyContinue | "
         "Select-Object Name);$o | ConvertTo-Json -Compress -Depth 3")
    return [n for n in (str(h.get("Name") or "").strip()
                        for h in (_ps_json(q) or [])) if n]


def get_game_checklist():
    """常用游戏组件体检清单（仅返回已就位项）：[(组件, 状态, 版本/说明, 安装时间, 修改时间, 卸载命令)]
    状态：已安装 / 系统自带 / 无需单独安装；未安装与未检测到不返回"""
    software = [e for e in _enum_uninstall_entries() if not e["sys"] and not e["upd"]]
    rows = []

    def _found(e):
        rows.append((e["name"], "已安装", e["ver"] or "—", e["inst"] or "—",
                     e["mtime"], e["un"]))

    for title, kind, arg in _GAME_CHECKLIST:
        if kind == "os":
            rows.append((title, "系统自带", arg, "—", "—", ""))
        elif kind == "reg":
            for e in software:
                if re.search(arg, e["name"], re.I):
                    _found(e)
        elif kind == "file":
            if _sys_files(arg):
                rows.append((title, "已安装", "运行库文件已就位（System32/SysWOW64）", "—", "—", ""))
        elif kind == "sysfile":
            if _sys_files(arg):
                rows.append((title, "系统自带", "%s 已就位" % arg, "—", "—", ""))
        elif kind == "note":
            rows.append((title, "无需单独安装", arg, "—", "—", ""))
        elif kind == "ndp35":
            try:
                with winreg.OpenKey(HKLM, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v3.5") as k:
                    ok35 = int(winreg.QueryValueEx(k, "Install")[0]) == 1
            except OSError:
                ok35 = False
            if ok35:
                rows.append((title, "已安装", "已启用（含 2.0 / 3.0）", "—", "—", ""))
        elif kind == "ndp4":
            rel = 0
            try:
                with winreg.OpenKey(HKLM, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as k:
                    rel = int(winreg.QueryValueEx(k, "Release")[0])
            except OSError:
                pass
            if rel >= 533320:
                v4 = "4.8.1"
            elif rel >= 528040:
                v4 = "4.8"
            elif rel >= 461808:
                v4 = "4.7.2"
            elif rel >= 460732:
                v4 = "4.7"
            elif rel >= 394802:
                v4 = "4.6.2"
            elif rel >= 379893:
                v4 = "4.5.2"
            elif rel > 0:
                v4 = "4.0/4.5"
            else:
                v4 = ""
            if v4:
                rows.append((title, "已安装", "%s（向下兼容 4.0 ~ 4.8）" % v4, "—", "—", ""))
        elif kind == "gpu":
            info = "—"
            try:
                live = get_gpu_realtime()
                for n, v in live.items():
                    if v and v[6] and v[6] not in ("", "[Not Supported]"):
                        info = "%s（驱动 %s）" % (n, v[6])
                        break
                if info == "—":
                    gpus = get_gpus()
                    if gpus:
                        info = gpus[0]
            except Exception:
                pass
            if info != "—":
                rows.append((title, "已安装", info, "—", "—", ""))
        elif kind == "snd":
            names = get_sound_devices()
            if names:
                rows.append((title, "已安装", "%d 个设备：%s" % (len(names), names[0]),
                             "—", "—", ""))
    return rows


def get_windows_updates():
    """系统更新包（Get-HotFix/Win32_QuickFixEngineering）：[(更新编号, 类型, 安装日期, 安装者)]"""
    q = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
         "$o=@(Get-HotFix -EA SilentlyContinue | "
         "Select-Object HotFixID,Description,InstalledOn,InstalledBy);"
         "$o | ConvertTo-Json -Compress -Depth 3")
    out = []
    for h in (_ps_json(q, 25) or []):
        kb = str(h.get("HotFixID") or "").strip()
        if not kb:
            continue
        day = str(h.get("InstalledOn") or "—")
        m = re.search(r"/Date\((\d+)\)/", day)
        if m:
            day = datetime.datetime.fromtimestamp(
                int(m.group(1)) / 1000).strftime("%Y-%m-%d")
        elif re.match(r"^\d{4}/\d{1,2}/\d{1,2}", day):
            p = day.split("/")
            day = "%s-%02d-%02d" % (p[0], int(p[1]), int(p[2]))
        out.append((kb, str(h.get("Description") or "—"),
                    day, str(h.get("InstalledBy") or "—")))
    return out


def uninstall_update(kb):
    """回滚（卸载）Windows 更新补丁：wusa 经UAC提权执行并等待其结束
    返回 (已执行?, 消息)；霸霸在 UAC 弹窗取消时返回 (False, 提示)"""
    num = re.sub(r"^KB", "", kb.strip(), flags=re.I)
    if not num.isdigit():
        return False, "更新编号无效"
    q = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
         "try { Start-Process wusa.exe -Verb RunAs -Wait "
         "-ArgumentList '/uninstall','/kb:%s','/norestart' -EA Stop; 'OK' } "
         "catch { 'CANCEL' }" % num)
    return _uac_result(_ps_stdout(q, 900), "卸载器已执行完毕", "卸载器异常退出")


def get_system_components():
    """系统组件（卸载注册表中 SystemComponent=1 的隐藏组件）：[(名称, 版本, 发布者, 安装时间)]"""
    rows = []
    for e in _enum_uninstall_entries():
        if e["sys"] and not e["upd"]:
            rows.append((e["name"], e["ver"] or "—", e["pub"] or "—", e["inst"] or "—"))
    rows.sort(key=lambda r: r[0].lower())
    return rows


def _printer_scanner_rows():
    """打印机/扫描仪数据行：[(设备名称, 类型, IP地址, 连接端口, 说明, 标记)]，约2秒
    标记：def=默认打印机（红粗），off=离线（灰显），空=在线普通行；
    收录网络打印机（在线+离线）+ 默认打印机（含本机USB直连）+ 扫描仪（在线+离线）。"""
    rows = []
    for name, port, cmt, is_net, is_def, online in get_printers_full():
        if not (is_net or is_def):
            continue
        ipm = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", port)
        if is_def:
            desc = "★ 默认打印机" if is_net else "★ 默认打印机（本机直连）"
        else:
            desc = cmt or "网络打印机（无线/WSD/IP）"
        if not online:
            desc += "（离线）"
        tag = "def" if is_def else ("off" if not online else "")
        rows.append((name, "打印机", ipm.group(1) if ipm else "—", port, desc, tag))
    for name, note, online in get_network_scanners():
        rows.append((name, "扫描仪", "—", "—",
                     note + ("" if online else "（离线）"), "" if online else "off"))
    return rows


def get_network_neighbors():
    """网络邻居：[(电脑名称, IP地址, 共享文件夹, 说明)]
    依赖系统网络发现；未开启或无设备时返回空列表。"""
    rows = []
    try:
        machines = []
        for root in _wnet_enum(None):
            if not (root["usage"] & _RR_USAGE_CONTAINER):
                continue
            for grp in _wnet_enum(root):
                if not (grp["usage"] & _RR_USAGE_CONTAINER):
                    continue
                for m in _wnet_enum(grp):
                    if m["display"] == _RR_DISPLAY_SERVER and m["remote"]:
                        machines.append(m)
        for m in machines:
            name = m["remote"].lstrip("\\").strip()
            if not name or any(name == r[0] for r in rows):
                continue
            try:
                ip = socket.gethostbyname(name)
            except OSError:
                ip = "—"
            shares = []
            for sh in _wnet_enum(m):
                if sh["type"] == _RR_TYPE_DISK and sh["remote"]:
                    shares.append(sh["remote"].split("\\")[-1])
            rows.append((name, ip, "、".join(shares) if shares else "—", m["comment"] or "—"))
    except Exception:
        pass
    return rows


FAN_PS_QUERY = ("$o=@{};"
                "$o.w=@(Get-CimInstance Win32_Fan -EA SilentlyContinue | Select-Object Name,DesiredSpeed);"
                "$o.l=@(Get-CimInstance -Namespace root\\OpenHardwareMonitor -ClassName Sensor "
                "-Filter \"SensorType='Fan'\" -EA SilentlyContinue | Select-Object Name,Value);"
                "$o | ConvertTo-Json -Compress -Depth 3")


def _classify_fan(name):
    """按主板风扇类型分类"""
    n = (name or "").lower()
    if "cpu" in n or "processor" in n:
        return "CPU风扇"
    if "pump" in n or "water" in n or "aio" in n:
        return "水泵"
    if any(x in n for x in ("chassis", "sys", "system", "case", "front", "rear")):
        return "机箱风扇"
    return None


def get_fan_sensors():
    """风扇速率双通道采集（WMI Win32_Fan + LibreHardwareMonitor WMI），按类型分类。
    主板SuperIO不暴露标准接口且LHM未运行时返回全None（界面显示暂不支持）。"""
    result = {"CPU风扇": None, "水泵": None, "机箱风扇": None}
    data = _ps_json(FAN_PS_QUERY, 12, as_list=False) or {}
    items = [(str(r.get("Name") or ""), r.get("DesiredSpeed"))
             for r in (data.get("w") or [])]
    items += [(str(r.get("Name") or ""), r.get("Value"))
              for r in (data.get("l") or [])]
    for name, speed in items:
        if speed is None:
            continue
        key = _classify_fan(name)
        if key and result.get(key) is None:
            result[key] = int(round(float(speed)))
    return result


CPU_TEMP_PS_QUERY = ("$o=@{};"
                     "$o.l=@(Get-CimInstance -Namespace root\\OpenHardwareMonitor -ClassName Sensor "
                     "-Filter \"SensorType='Temperature'\" -EA SilentlyContinue | Select-Object Name,Value);"
                     "$o.t=@(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation "
                     "-EA SilentlyContinue | Select-Object Name,Temperature);"
                     "$o | ConvertTo-Json -Compress -Depth 3")


def get_cpu_temp():
    """CPU温度双通道采集：
    ① LibreHardwareMonitor 温度传感器（CPU/Package/Core 优先取包温度）；
    ② ThermalZone 备用（多数主板仅高负载更新，返回前次缓存）。
    双通道均不可用返回 None（界面显示暂不支持）。"""
    data = _ps_json(CPU_TEMP_PS_QUERY, 12, as_list=False)
    if not data:
        return None
    best = None
    for row in (data.get("l") or []):
        name = str(row.get("Name") or "").lower()
        v = row.get("Value")
        if v is None:
            continue
        if any(k in name for k in ("cpu", "package", "tctl", "tdie")):
            t = float(v)
            if 0 < t < 150:
                best = max(best, t) if best is not None else t
    if best is not None:
        return round(best, 1)
    for row in (data.get("t") or []):
        name = str(row.get("Name") or "").lower()
        v = row.get("Temperature")
        if v is None:
            continue
        if "cpu" in name or "x78" in name:
            t = (float(v) - 273.15) if float(v) > 100 else float(v)
            if 0 < t < 150:
                return round(t, 1)
    return None


def get_display_fps(samples=5):
    """DWM合成帧率实测：DwmFlush 同步至垂直回扫，按间隔倒数得实时帧率"""
    try:
        dwm = ctypes.windll.dwmapi
        if dwm.DwmFlush() != 0:
            return None
        t0 = time.perf_counter()
        for _ in range(samples):
            if dwm.DwmFlush() != 0:
                return None
        dt = (time.perf_counter() - t0) / samples
        return 1.0 / dt if dt > 0 else None
    except Exception:
        return None

def get_monitors():
    """枚举已连接显示器：[(型号, 宽, 高, 刷新率Hz, 位深)]"""
    monitors = []
    try:
        enum_dev = ctypes.windll.user32.EnumDisplayDevicesW
        enum_settings = ctypes.windll.user32.EnumDisplaySettingsW
        i = 0
        while True:
            dd = _DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not enum_dev(None, i, ctypes.byref(dd), 0):
                break
            i += 1
            if not (dd.StateFlags & DISPLAY_DEVICE_ATTACHED):
                continue
            dm = _DEVMODEW()
            dm.dmSize = ctypes.sizeof(dm)
            if enum_settings(dd.DeviceName, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
                name = dd.DeviceString or dd.DeviceName
                monitors.append((name, dm.dmPelsWidth, dm.dmPelsHeight,
                                 dm.dmDisplayFrequency, dm.dmBitsPerPel))
    except Exception:
        pass
    return monitors


def get_primary_ip():
    """主联网IP（UDP探测法，不实际发包）"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.6)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "未联网或无默认路由"


def get_net_interfaces():
    """网卡清单：名称/IPv4/IPv6/MAC/状态/速率/收发流量"""
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    io = psutil.net_io_counters(pernic=True)
    rows = []
    for name, lst in addrs.items():
        v4 = v6 = mac = ""
        for a in lst:
            if a.family == socket.AF_INET and not v4:
                v4 = a.address
            elif a.family == socket.AF_INET6 and not v6:
                v6 = a.address.split("%")[0]
            elif a.family == psutil.AF_LINK and not mac:
                mac = a.address
        st = stats.get(name)
        state = "已启用" if (st and st.isup) else "已禁用"
        if st and st.isup and st.speed > 0:
            speed = "%d Mbps" % st.speed if st.speed < 1000 else "%.1f Gbps" % (st.speed / 1000)
        else:
            speed = "—"
        cnt = io.get(name)
        sent = _size_txt(cnt.bytes_sent) if cnt else "0 B"
        recv = _size_txt(cnt.bytes_recv) if cnt else "0 B"
        rows.append((name, v4 or "—", v6 or "—", mac or "—", state, speed, sent, recv))
    rows.sort(key=lambda r: (r[0].lower().startswith("loopback"), r[4] != "已启用", r[1] == "—", r[0]))
    return rows


def _size_txt(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0


def fetch_public_ip(done_cb):
    """后台线程查公网IP，成功/失败后回调UI线程"""

    def worker():
        result = None
        for api in PUBLIC_IP_APIS:
            try:
                req = urllib.request.Request(api, headers={"User-Agent": "curl/8.0"})
                with urllib.request.urlopen(req, timeout=PUBLIC_IP_TIMEOUT) as resp:
                    text = resp.read(200).decode("utf-8", "ignore").strip()
                for tok in text.replace("：", " ").split():
                    if tok.count(".") == 3 and tok.replace(".", "").isdigit():
                        result = tok
                        break
                if result is None and text.count(".") == 3 and text.replace(".", "").replace(" ", "").isdigit():
                    result = text
                if result:
                    break
            except Exception:
                continue
        done_cb(result)

    threading.Thread(target=worker, daemon=True).start()


# ============================================================
# UI层
# ============================================================

class App(tk.Tk):
    PAGE_NAMES = ("系统实时信息与曲线", "网络信息", "安装软件", "系统组件")

    def __init__(self):
        super().__init__()
        self.withdraw()  # 先隐藏：布局定型前不显示，避免启动时从小窗突变大窗
        self.title(APP_TITLE)
        # 窗口左上角图标（NF PC++ 图标；打包版 _MEIPASS / 程序同目录动态定位）
        icon = _res_path("NF PC++图标.ico")
        if icon:
            try:
                self.iconbitmap(icon)
            except Exception:
                pass
        # 默认窗口：固定 1154×928，居中显示（屏幕不足自动钳制；内容超出视口由滚动条兜底）
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1154, sw), min(928, sh)
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 2)))
        self.configure(bg=C_BG)

        # 页签导航
        nav = tk.Frame(self, bg=C_BG)
        nav.pack(fill="x", padx=12, pady=(10, 0))
        nav.columnconfigure(0, weight=1)
        self._tabs = tk.Frame(nav, bg=C_BG)
        self._tabs.grid(row=0, column=0, sticky="w")
        self._toolbar = tk.Frame(nav, bg=C_BG)
        self._toolbar.grid(row=0, column=1, sticky="e", padx=(6, 0))
        self._nav_two_rows = False
        nav.bind("<Configure>", self._on_nav_config)
        self._wrap_labs = []  # 换行宽度跟随列宽的 Label 集合
        self.page_idx = 0
        self.nav_btns = []
        for i, name in enumerate(self.PAGE_NAMES):
            b = tk.Button(self._tabs, text=name, relief="flat", bd=0,
                          cursor="hand2", command=lambda k=i: self.show_page(k),
                          padx=18, pady=6)
            b.pack(side="left", padx=(0, 8))
            self.nav_btns.append(b)

        # 顶栏工具组
        # 「刷新全部」最右，其左皮肤名称框，再左「皮肤配色」按钮，选择即实时换肤
        self.btn_refresh = tk.Button(self._toolbar, text="↻ 刷新全部", bg=C_CARD, fg=C_DARK,
                                     activebackground=C_GRID, activeforeground=C_DARK,
                                     relief="flat", bd=1, cursor="hand2", command=self.refresh_all)
        self.btn_refresh.pack(side="right")
        self.skin_combo = ttk.Combobox(self._toolbar, state="readonly", width=20,
                                       values=SKIN_NAMES)
        self.skin_combo.set(DEFAULT_SKIN)
        self.skin_combo.pack(side="right", padx=(0, 10))
        self.skin_combo.bind("<<ComboboxSelected>>", self._on_skin_selected)
        # 下拉展开前按屏幕高度设为全量行数，原生下拉一屏显示全部皮肤
        self.skin_combo.bind("<Button-1>", self._fit_skin_combo_height)

        self.btn_skin = tk.Button(self._toolbar, text="皮肤配色", bg=C_GREEN, fg="#FFFFFF",
                                  activebackground=C_GREEN, activeforeground="#FFFFFF",
                                  relief="flat", bd=1, cursor="hand2",
                                  command=self._open_skin_dialog)
        self.btn_skin.pack(side="right", padx=(0, 6))

        # 「检查更新」手动入口（启动后另有一次静默检查）
        self.btn_update = tk.Button(self._toolbar, text="检查更新", bg=C_CARD, fg=C_BLUE,
                                    activebackground=C_GRID, activeforeground=C_BLUE,
                                    relief="flat", bd=1, cursor="hand2",
                                    command=self.check_update)
        self.btn_update.pack(side="right", padx=(0, 6))

        # 底部状态栏（先pack占底，内容区后填剩余）
        self.status = tk.Label(self, text="就绪", fg=C_BLUE, bg="#ECEFF4", anchor="w")
        self.status.pack(fill="x", side="bottom", ipady=4, padx=12, pady=(2, 8))

        # 内容区（顶距2px：标签行贴合下方内容窗口）
        self.body = tk.Frame(self, bg=C_BG)
        self.body.pack(fill="both", expand=True, padx=12, pady=(2, 4))
        self.body.grid_columnconfigure(0, weight=1)
        self.body.grid_rowconfigure(0, weight=1)

        self._canvas = tk.Canvas(self.body, bg=C_BG, highlightthickness=0,
                                 xscrollcommand=self._on_xscroll,
                                 yscrollcommand=self._vscroll_set)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        # 滚动条窄样式（6px宽）；颜色保持主题默认（clam 灰）
        sb_style = ttk.Style(self)
        self._sb_style = sb_style
        try:
            sb_style.theme_use("clam")  # 建样式时一次切换主题；后置 configure 才不被重置
        except Exception:
            pass
        self._style_scrollbar()
        self._vbar = ttk.Scrollbar(self.body, orient="vertical", style="Red.Vertical.TScrollbar",
                                   command=self._canvas.yview)
        self._vbar.grid(row=0, column=1, sticky="ns")
        self._hsb = ttk.Scrollbar(self.body, orient="horizontal", style="Red.Horizontal.TScrollbar",
                                   command=self._canvas.xview)
        self._hsb_on = False  # 仅当内容宽超出视口时显示

        self._page_host = tk.Frame(self._canvas, bg=C_BG)
        self._page_host.bind("<Configure>", self._on_host_config)
        self._canvas_win = self._canvas.create_window(
            0, 0, window=self._page_host, anchor="nw")
        self._canvas.bind("<Configure>", self._on_canvas_resize)
        self.bind_all("<MouseWheel>", self._on_wheel, add="+")
        self.bind_all("<Shift-MouseWheel>", self._on_wheel_x, add="+")

        self.page_sys = tk.Frame(self._page_host, bg=C_BG)
        self.page_net = tk.Frame(self._page_host, bg=C_BG)
        self.page_soft = tk.Frame(self._page_host, bg=C_BG)
        self.page_comp = tk.Frame(self._page_host, bg=C_BG)
        self.pages = [self.page_sys, self.page_net, self.page_soft, self.page_comp]
        self._init_theme_state()  # 皮肤引擎状态
        self.apply_skin(DEFAULT_SKIN, silent=True)
        self._build_sys_page()
        self._build_net_page()
        self._build_soft_page()
        self._build_comp_page()

        self.show_page(0)
        self._fps_cache = None
        self._fan_cache = {"CPU风扇": None, "水泵": None, "机箱风扇": None}
        self._cpu_temp_cache = None  # CPU温度缓存（15秒一轮低频采集）
        self.refresh_all()
        self.after(1500, self._fan_timer)
        self.after(1200, self.refresh_nic_list)
        self.after(1200, self.scan_neighbors)
        self.after(1200, self.scan_printers)
        self.after(1200, self.scan_software)
        self.after(1200, self.scan_updates)
        self.after(1200, self.scan_components)
        self.after(1500, self.query_public_ip)  # 启动自动查询公网IP
        self._auto_tick()
        threading.Thread(target=self._fps_worker, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._quit)
        # 布局与尺寸定型后再显示：idle 队列排空一次即出首帧，无小窗→大窗闪变
        self.after(0, self._show_when_ready)
        # 启动静默检查更新（打包版才执行；延迟 3 秒让主界面先出首帧）
        self.after(3000, self._auto_check_update)
        self.after(800, self._show_updated_notice)

    def _show_when_ready(self):
        self.update_idletasks()
        self.deiconify()
        self.lift()

    # ---------- 皮肤引擎 ----------
    def _init_theme_state(self):
        self._pal = {"bg": C_BG, "card": C_CARD, "grid": C_GRID, "dark": C_DARK,
                     "blue": C_BLUE, "red": C_RED, "green": C_GREEN, "gray": C_GRAY,
                     "yellow": C_YELLOW, "hover": "#FFE680", "status": "#ECEFF4",
                     "canvas": "#F8FAFD"}
        self._skin_name = DEFAULT_SKIN
        self._custom = {}
        self._skin_style = ttk.Style(self)
        # 表格默认打印机整行加粗：系统默认字号的粗体副本
        self._bold_font = tkfont.nametofont("TkDefaultFont").copy()
        self._bold_font.configure(weight="bold")

    def _style_scrollbar(self):
        """滚动条样式：6px 窄条，颜色保持主题默认灰"""
        try:
            st = self._sb_style
            st.configure("Red.Vertical.TScrollbar", width=6, arrowsize=6)
            st.configure("Red.Horizontal.TScrollbar", arrowsize=6)
            st.layout("Red.Vertical.TScrollbar",
                      [("Vertical.Scrollbar.trough", {"children":
                          [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
                       "sticky": "ns"})])
            st.layout("Red.Horizontal.TScrollbar",
                      [("Horizontal.Scrollbar.trough", {"children":
                          [("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
                       "sticky": "we"})])
        except Exception:
            pass

    def apply_skin(self, name, silent=False):
        """切换皮肤（实时生效）；切换即清空自定义覆盖"""
        name = name if name in SKIN_PALS else DEFAULT_SKIN  # 无效名称回退默认皮肤
        self._custom = {}
        pal = dict(SKIN_PALS[name])
        pal.update(self._custom)
        self._skin_name = name
        self._apply_pal(pal)
        try:
            if hasattr(self, "skin_combo"):
                self.skin_combo.set(name)
        except Exception:
            pass
        if not silent:
            tail = "（含自定义配色）" if self._custom else ""
            self._set_status("皮肤已切换：%s%s" % (name, tail))

    def _apply_pal(self, pal):
        old = self._pal
        mapping = {old[k]: pal[k] for k in SKIN_FIELDS}
        mapping["#FFE680"] = pal["hover"]
        self._pal = dict(pal)
        g = globals()
        g["C_BG"], g["C_CARD"], g["C_GRID"] = pal["bg"], pal["card"], pal["grid"]
        g["C_DARK"], g["C_BLUE"], g["C_RED"] = pal["dark"], pal["blue"], pal["red"]
        g["C_GREEN"], g["C_GRAY"], g["C_YELLOW"] = pal["green"], pal["gray"], pal["yellow"]

        def recolor(w):
            try:
                for opt in ("bg", "fg", "activebackground", "activeforeground",
                            "highlightbackground", "insertbackground", "troughcolor"):
                    s = str(w.cget(opt))
                    if s in mapping:
                        w.configure(**{opt: mapping[s]})
            except tk.TclError:
                pass
            for ch in w.winfo_children():
                recolor(ch)

        self.configure(bg=pal["bg"])
        recolor(self)
        # 滚动条保持默认颜色（宽度6px不随换肤变化）
        # 表格行标签与列头实时重染
        for tv, tg, col in ((getattr(self, "ps_tv", None), "off", "gray"),
                            (getattr(self, "ps_tv", None), "def", "red"),
                            (getattr(self, "game_tv", None), "sys", "gray")):
            try:
                tv.tag_configure(tg, foreground=pal[col])
            except Exception:
                pass
        st = self._skin_style
        st.configure("Treeview", background=pal["status"], fieldbackground=pal["card"],
                     foreground=pal["dark"])
        st.configure("Treeview.Heading", background=pal["status"], foreground=pal["dark"])
        st.configure("TCombobox", fieldbackground=pal["card"], background=pal["status"],
                     foreground=pal["dark"])
        self.show_page(self.page_idx)  # 导航按钮跟随新配色

    def _apply_custom(self):
        """在当前皮肤上叠加自定义配色并实时生效"""
        pal = dict(SKIN_PALS[self._skin_name])
        pal.update(self._custom)
        self._apply_pal(pal)
        self._set_status("配色已更新（%s·自定义）" % self._skin_name)

    def _fit_skin_combo_height(self, evt=None):
        """下拉展开前按屏幕剩余高度设置行数，尽量一屏显示全部51款皮肤"""
        w = evt.widget if evt is not None else self.skin_combo
        avail = w.winfo_screenheight() - w.winfo_rooty() - w.winfo_height() - 40
        rows = max(10, min(len(SKIN_NAMES), avail // 21))
        try:
            w.configure(height=rows)
        except tk.TclError:
            pass
        # 全部放下时隐藏原生下拉滚动条（popdown 为 Tcl 内建路径，须 tk.call 直呼）
        w.after(120, lambda: self._hide_combo_sb(w))

    @staticmethod
    def _hide_combo_sb(w):
        try:
            sb = w._w + ".popdown.f.sb"
            if w.tk.call("winfo", "exists", sb):
                w.tk.call("pack", "forget", sb)
        except Exception:
            pass
        # 不返回 break：放行原生下拉列表

    def _on_skin_selected(self, _evt=None):
        name = self.skin_combo.get()
        self.apply_skin(name)
        if getattr(self, "skin_dlg", None) is not None and self.skin_dlg.winfo_exists():
            try:
                self._dlg_sync()
            except Exception:
                pass

    def _dlg_sync(self):
        """自定义面板跟随当前皮肤刷新"""
        dlg = self.skin_dlg
        pal = self._pal
        dlg.configure(bg=pal["bg"])
        for key, btn in getattr(self, "_swatch_btns", []):
            cur = self._custom.get(key, SKIN_PALS[self._skin_name][key])
            btn.configure(text=cur, bg=cur)

    def _open_skin_dialog(self):
        """皮肤与配色自定义面板（全部实时生效）"""
        if getattr(self, "skin_dlg", None) is not None and self.skin_dlg.winfo_exists():
            self.skin_dlg.lift()
            return
        pal = self._pal
        dlg = tk.Toplevel(self)
        self.skin_dlg = dlg
        dlg.title("皮肤与配色方案（选择即实时生效）")
        dlg.configure(bg=pal["bg"])
        dlg.geometry("+%d+%d" % (self.winfo_rootx() + 80, self.winfo_rooty() + 90))
        dlg.transient(self)

        head = tk.Frame(dlg, bg=pal["bg"])
        head.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(head, text="整体配色：", fg=pal["blue"],
                 bg=pal["bg"]).pack(side="left")
        cb = ttk.Combobox(head, state="readonly", width=22, values=SKIN_NAMES)
        cb.set(self._skin_name)
        cb.pack(side="left", padx=(4, 10))
        cb.bind("<<ComboboxSelected>>",
                lambda e: (self.apply_skin(cb.get()), self._dlg_sync()))
        cb.bind("<Button-1>", self._fit_skin_combo_height)  # 同样展开全部皮肤

        items = [("窗口背景", "bg"), ("模块底色", "card"), ("模块边框", "grid"),
                 ("键名颜色", "blue"), ("正文颜色", "dark"), ("状态栏底", "status")]  # 按钮跟随模块底色/正文颜色
        self._swatch_btns = []

        def swatch_refresh():
            for key, btn in self._swatch_btns:
                cur = self._custom.get(key, SKIN_PALS[self._skin_name][key])
                btn.configure(text=cur, bg=cur)

        def pick(key):
            cur = self._custom.get(key, SKIN_PALS[self._skin_name][key])
            r = colorchooser.askcolor(color=cur, title="选择颜色：%s" % key, parent=dlg)
            if r and r[1]:
                self._custom[key] = r[1].upper()
                self._apply_custom()
                swatch_refresh()
                dlg.configure(bg=self._pal["bg"])

        rows = tk.Frame(dlg, bg=pal["bg"])
        rows.pack(fill="x", padx=12, pady=4)
        for i, (name, key) in enumerate(items):
            r_, c_ = divmod(i, 2)
            cellf = tk.Frame(rows, bg=pal["bg"])
            cellf.grid(row=r_, column=c_, sticky="w", padx=(0, 18), pady=1)
            tk.Label(cellf, text=name + "：", fg=pal["blue"],
                     bg=pal["bg"]).pack(side="left")
            cur = SKIN_PALS[self._skin_name][key]
            b = tk.Button(cellf, text=cur, width=10, relief="groove",
                          bd=1, cursor="hand2", bg=cur, fg=pal["dark"],
                          command=lambda k=key: pick(k))
            b.pack(side="left", padx=(4, 0))
            self._swatch_btns.append((key, b))
        swatch_refresh()

        tk.Label(dlg, text="按钮底色与文字自动跟随模块底色 / 正文颜色，无需单独设置",
                 fg=pal["gray"], bg=pal["bg"]).pack(anchor="w", padx=12)
        frow = tk.Frame(dlg, bg=pal["bg"])
        frow.pack(fill="x", padx=12, pady=6)

        def reset_default():
            self._custom = {}
            self.apply_skin(DEFAULT_SKIN)
            cb.set(DEFAULT_SKIN)
            swatch_refresh()
            dlg.configure(bg=self._pal["bg"])

        tk.Button(frow, text="恢复默认皮肤", bg=pal["green"], fg="#FFFFFF",
                  relief="flat", bd=1, cursor="hand2",
                  command=reset_default).pack(side="right")

    def _ask_confirm(self, title, msg):
        """自绘确认弹窗：配色跟随当前皮肤，替代系统确认框"""
        pal = self._pal
        dlg = tk.Toplevel(self)
        dlg.title(title)
        dlg.configure(bg=pal["card"])
        dlg.transient(self)
        dlg.resizable(False, False)
        tk.Label(dlg, text=msg, fg=pal["dark"], bg=pal["card"],
                 justify="left", wraplength=430).pack(padx=18, pady=(16, 12))
        row = tk.Frame(dlg, bg=pal["card"])
        row.pack(padx=18, pady=(0, 16))
        result = {"ok": False}

        def close(ok):
            result["ok"] = ok
            dlg.destroy()

        tk.Button(row, text="确定执行", bg=pal["green"], fg="#FFFFFF",
                  relief="flat", bd=1, cursor="hand2", width=12,
                  command=lambda: close(True)).pack(side="left", padx=6)
        tk.Button(row, text="取消", bg=pal["card"], fg=pal["dark"],
                  relief="flat", bd=1, cursor="hand2", width=12,
                  command=lambda: close(False)).pack(side="left", padx=6)
        dlg.bind("<Escape>", lambda e: close(False))
        dlg.geometry("+%d+%d" % (self.winfo_rootx() + 80, self.winfo_rooty() + 90))
        dlg.grab_set()
        dlg.wait_window()
        return result["ok"]

    # ---------- 通用组件 ----------
    def _card(self, parent, title):
        f = tk.Frame(parent, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        tk.Label(f, text=title, fg=C_RED, bg=C_CARD, anchor="w").pack(fill="x", padx=10, pady=(6, 1))
        return f

    def _kv_grid(self, card, rows, cols=2, pad=18):
        """键值对网格：蓝色键 + 深灰值；返回(grid容器, 值Label列表按构建顺序)"""
        g = tk.Frame(card, bg=C_CARD)
        g.pack(fill="x", padx=10, pady=(0, 8))
        labels = []
        for i, (k, v) in enumerate(rows):
            r, c = divmod(i, cols)
            cell = tk.Frame(g, bg=C_CARD)
            cell.grid(row=r, column=c, sticky="w", padx=(0, pad), pady=1)
            tk.Label(cell, text=k + "：", fg=C_BLUE, bg=C_CARD).pack(side="left")
            lab = tk.Label(cell, text=v, fg=C_DARK, bg=C_CARD, wraplength=360, justify="left")
            self._wrap_labs.append((lab, self._col_side(card)))  # 记录所属列
            lab.pack(side="left")
            labels.append(lab)
        for c in range(cols):
            g.columnconfigure(c, weight=1)
        return g, labels

    def _make_bar(self, parent, height=14):
        """使用率进度条（黄底红条）"""
        bar = tk.Frame(parent, bg="#ECEFF4", height=height)
        bar.pack(fill="x", padx=10, pady=(0, 8), ipady=0)
        fill = tk.Frame(bar, bg=C_RED, width=0)
        fill.place(x=1, rely=0.5, anchor="w", y=-5, height=10, relwidth=0)
        txt = tk.Label(bar, text="", fg=C_DARK, bg=C_CARD)
        txt.place(relx=1.0, x=-58, rely=0.5, anchor="e")
        return (bar, fill, txt)

    def _set_bar(self, bar, pct):
        b, fill, txt = bar
        pct = max(0.0, min(100.0, pct))
        fill.place_configure(relwidth=pct / 100.0)
        txt.configure(text="%.1f%%" % pct)

    def _setup_tv(self, tv, cols, widths):
        """Treeview 列头与列宽统一设置"""
        for col, w in zip(cols, widths):
            tv.heading(col, text=col)
            tv.column(col, width=w, anchor="w")

    def _tv_reset(self, tv):
        """清空表格全部行"""
        for item in tv.get_children():
            tv.delete(item)

    def _tv_add_sb(self, parent, tv):
        """表格挂6px竖直滚动条（须在 tv.pack 之前调用；内容超出可视高度时自滚，不遮挡）"""
        sb = ttk.Scrollbar(parent, orient="vertical", style="Red.Vertical.TScrollbar",
                           command=tv.yview)
        sb.pack(side="right", fill="y", padx=(0, 10))
        tv.configure(yscrollcommand=sb.set)

    # ---------- 系统信息页 ----------
    def _make_scroll_col(self, parent, col, padx=(0, 0)):
        """生成独立滚动的列容器（Canvas + 6px滚动条 + 内嵌Frame），返回(canvas, inner)"""
        wrap = tk.Frame(parent, bg=C_BG)
        wrap.grid(row=0, column=col, sticky="nsew", padx=padx, pady=(2, 0))
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(0, weight=1)
        cv = tk.Canvas(wrap, bg=C_BG, highlightthickness=0)
        cv.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(wrap, orient="vertical", style="Red.Vertical.TScrollbar",
                           command=cv.yview)
        sb.grid(row=0, column=1, sticky="ns")
        cv.configure(yscrollcommand=sb.set)
        inner = tk.Frame(cv, bg=C_BG)
        win = cv.create_window(0, 0, window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e, c=cv: c.configure(scrollregion=c.bbox("all")))
        cv.bind("<Configure>", lambda e, c=cv, w=win: c.itemconfigure(w, width=e.width))
        return cv, inner

    def _build_sys_page(self):
        self.page_sys.columnconfigure(0, weight=1)  # 两列随视口均分
        self.page_sys.columnconfigure(1, weight=1)
        self.page_sys.rowconfigure(0, weight=1)
        # 主界面两列各自带垂直滚动条
        self._col_canvas0, self._col_inner0 = self._make_scroll_col(self.page_sys, 0, padx=(0, 4))
        self._col_canvas1, self._col_inner1 = self._make_scroll_col(self.page_sys, 1)
        left = self._col_inner0

        # 系统概要（含霸霸账户与运行；后3行为动态）
        c1 = self._card(left, "系统概要")
        c1.pack(fill="x")
        u = get_user_and_uptime()
        _, sys_labs = self._kv_grid(c1, [
            ("操作系统", get_os_display_name()),
            ("系统架构", platform.machine() + " / " + ("64位" if platform.architecture()[0] == "64bit" else "32位")),
            ("操作系统安装时间", get_os_install_time()),
            ("主机名", u["主机名"]),
            ("当前霸霸", u["当前霸霸"]),
            ("开机时间", u["开机时间"]),
            ("已运行", u["已运行"]),
        ])
        self.sys_dyn = sys_labs[4:7]  # 当前霸霸 / 开机时间 / 已运行

        # CPU
        c3 = self._card(left, "CPU 处理器")
        c3.pack(fill="x", pady=8)
        rows = [(k, v) for k, v in get_cpu_static().items()] + [("总占用率", "—"), ("工作中核心", "—"),
                 ("CPU温度", "—"), ("CPU风扇", "—"), ("水泵", "—"), ("机箱风扇", "—")]  # 工作中核心下加CPU温度
        _, cpu_labs = self._kv_grid(c3, rows)
        self.cpu_dyn = cpu_labs[4:6]  # 总占用率 / 工作中核心
        self.cpu_temp_lab = cpu_labs[6]  # CPU温度（工作中核心下一行）
        self.fan_dyn = cpu_labs[7:10]  # CPU风扇 / 水泵 / 机箱风扇（第8/9/10行=索引7/8/9）
        self.cpu_bar = self._make_bar(c3)
        # 每核占用格子
        per = tk.Frame(c3, bg=C_CARD)
        per.pack(fill="x", padx=10, pady=(0, 8))
        self.core_cells = []
        n = psutil.cpu_count(logical=True) or 1
        cols = 8 if n > 8 else n
        for i in range(n):
            cell = tk.Label(per, text="C%d\n—" % (i + 1), width=6, height=2,
                            bg="#ECEFF4", fg=C_DARK, relief="flat")
            cell.grid(row=i // cols, column=i % cols, padx=3, pady=3, sticky="nsew")
            self.core_cells.append(cell)
        for c in range(cols):
            per.columnconfigure(c, weight=1)

        # 内存
        c4 = self._card(left, "内存")
        c4.pack(fill="x", pady=8)
        m = get_memory()
        _, mem_labs = self._kv_grid(c4, [("内存总量", m["内存总量"]), ("已用内存", "—"), ("可用内存", "—"),
                                         ("使用率", "—"), ("虚拟内存总量", m["虚拟内存总量"]), ("虚拟内存已用", "—")])
        self.mem_dyn = [mem_labs[1], mem_labs[2], mem_labs[3], mem_labs[5]]  # 已用/可用/使用率/虚拟已用
        self.mem_bar = self._make_bar(c4)

        # 磁盘分区
        c7 = self._card(left, "磁盘分区")
        c7.pack(fill="x", pady=8)
        cols = ("分区", "文件系统", "总容量", "已用", "剩余", "使用率")
        tv = ttk.Treeview(c7, columns=cols, show="headings", height=4)
        widths = (70, 62, 72, 72, 72, 66)
        self._setup_tv(tv, cols, widths)
        tv.pack(fill="x", padx=10, pady=(0, 8))
        self.disk_tv = tv

        # 右列
        right = self._col_inner1
        self.right = right  # _col_side 判右列用

        # 显卡
        c6 = self._card(right, "显卡")
        c6.pack(fill="x")
        g = tk.Frame(c6, bg=C_CARD)
        g.pack(fill="x", padx=10, pady=(0, 8))
        self.gpu_rows = []
        gpus = get_gpus()
        for i, name in enumerate(gpus):
            block = tk.Frame(g, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
            block.grid(row=0, column=i, sticky="nsew", padx=(0, 6 if i < len(gpus) - 1 else 0), pady=1)
            g.columnconfigure(i, weight=1)
            gname = tk.Label(block, text=name, fg=C_DARK, bg=C_CARD,
                              wraplength=240, justify="left")
            self._wrap_labs.append((gname, 1))  # 显卡卡在右列
            gname.pack(anchor="w", padx=6, pady=(6, 2))
            labs = {}
            for key, color in (("占用", C_RED), ("显存", C_BLUE), ("温度", C_GREEN),
                               ("频率", C_DARK), ("风扇", C_GRAY), ("帧率", "#00838F"),
                               ("驱动", C_BLUE), ("VBIOS", C_DARK)):
                row = tk.Frame(block, bg=C_CARD)
                row.pack(anchor="w", padx=6)
                tk.Label(row, text=key + "：", fg=C_BLUE, bg=C_CARD).pack(side="left")
                v = tk.Label(row, text="—", fg=color, bg=C_CARD)
                v.pack(side="left")
                labs[key] = v
            self.gpu_rows.append((name, labs))

        # 右半：南峰微信二维码（固定边长约185px）
        qr = _res_path("微信二维码.png")
        if qr:
            qf = tk.Frame(g, bg=C_CARD)
            qf.grid(row=0, column=len(gpus), sticky="e", padx=(10, 0))
            try:
                raw = tk.PhotoImage(file=qr)
                sub = max(1, round(raw.width() / 185))
                self._qr_img = raw.subsample(sub, sub)  # 引用防GC
                tk.Label(qf, image=self._qr_img, bg=C_CARD).pack()
                tk.Label(qf, text="扫码加南峰微信", fg=C_RED,
                         bg=C_CARD).pack(pady=(2, 0))
            except Exception:
                pass

        # 显卡性能波动曲线（6色：占用/显存/温度/频率/风扇/帧率）
        c9 = self._card(right, "显卡性能波动曲线")
        c9.pack(fill="x", pady=8)
        legend = tk.Frame(c9, bg=C_CARD)
        legend.pack(fill="x", padx=10, pady=(0, 2))
        self.curve_labs = {}
        for disp, key, color, vmin, vmax, unit in CURVES:
            lab = tk.Label(legend, text="%s —" % disp, fg=color, bg=C_CARD)
            lab.pack(side="left", padx=(0, 12))
            self.curve_labs[key] = lab
        self.curve_canvas = tk.Canvas(c9, bg="#F8FAFD", height=94, highlightthickness=0)
        self.curve_canvas.pack(fill="x", padx=10, pady=(0, 8))
        self.curve_data = {key: deque(maxlen=60) for _, key, *_ in CURVES}

        # 显示器
        c8 = self._card(right, "显示器")
        c8.pack(fill="x", pady=8)
        mon_rows = []
        gpu_drv_date = get_gpu_driver_date()
        for i, (name, w, h, hz, bits) in enumerate(get_monitors()):
            mon_rows.append(("显示器 %d" % (i + 1), "%d×%d @ %dHz（%d位）" % (w, h, hz, bits)))
            mon_rows.append(("  显卡型号", name))
            mon_rows.append(("  显卡驱动安装日期", gpu_drv_date))
        if not mon_rows:
            mon_rows.append(("显示器", "未检测到"))
        self._kv_grid(c8, mon_rows, cols=1, pad=4)

        # 主板与BIOS
        c5 = self._card(right, "主板与 BIOS")
        c5.pack(fill="x", pady=8)
        self._kv_grid(c5, list(get_board_bios().items()), cols=1, pad=4)

    # ---------- 网络IP页 ----------
    def _build_net_page(self):
        # 第一行：网卡启用/禁用工具栏
        nic = tk.Frame(self.page_net, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        nic.pack(fill="x")
        nrow = tk.Frame(nic, bg=C_CARD)
        nrow.pack(fill="x", padx=10, pady=(8, 6))
        tk.Label(nrow, text="网卡启用 / 禁用：", fg=C_RED,
                 bg=C_CARD, anchor="w").pack(side="left")
        self.nic_combo = ttk.Combobox(nrow, state="readonly", width=34)
        self.nic_combo.pack(side="left", padx=(2, 8))
        self.btn_nic_off = tk.Button(nrow, text="禁用网络", bg=C_RED, fg="#FFFFFF",
                                     relief="flat", bd=1, cursor="hand2",
                                     command=lambda: self._set_net_adapter(False))
        self.btn_nic_off.pack(side="left")
        self.btn_nic_on = tk.Button(nrow, text="启用网络", bg=C_GREEN, fg="#FFFFFF",
                                    relief="flat", bd=1, cursor="hand2",
                                    command=lambda: self._set_net_adapter(True))
        self.btn_nic_on.pack(side="left", padx=6)
        self.btn_nic_refresh = tk.Button(nrow, text="刷新", bg=C_CARD, fg=C_DARK,
                                         relief="flat", bd=1, cursor="hand2",
                                         command=self.refresh_nic_list)
        self.btn_nic_refresh.pack(side="left")
        self.nic_status_lab = tk.Label(nrow, text="尚未检测", fg=C_GRAY,
                                       bg=C_CARD, anchor="w")
        self.nic_status_lab.pack(side="left", fill="x", expand=True, padx=8)

        # 本机联网IP + 公网IP 左右并排（各占半宽，不占多行）
        ip_row = tk.Frame(self.page_net, bg=C_BG)
        ip_row.pack(fill="x", pady=(0, 8))
        ip_row.columnconfigure(0, weight=1)
        ip_row.columnconfigure(1, weight=1)

        top = self._card(ip_row, "本机联网IP")
        top.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        g = tk.Frame(top, bg=C_CARD)
        g.pack(fill="x", padx=10, pady=(0, 8))
        tk.Label(g, text="内网IPv4：", fg=C_BLUE, bg=C_CARD).pack(side="left")
        self.lan_ip_label = tk.Label(g, text="…", fg=C_RED, bg=C_CARD)
        self.lan_ip_label.pack(side="left")
        tk.Button(g, text="复制", bg=C_CARD, fg=C_DARK, relief="flat", bd=1,
                  cursor="hand2", command=lambda: self._copy(self.lan_ip_label.cget("text"))).pack(side="left", padx=8)

        pub = self._card(ip_row, "公网IP（出口IP）")
        pub.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        g2 = tk.Frame(pub, bg=C_CARD)
        g2.pack(fill="x", padx=10, pady=(0, 8))
        tk.Label(g2, text="公网IPv4：", fg=C_BLUE, bg=C_CARD).pack(side="left")
        self.pub_ip_label = tk.Label(g2, text="未查询", fg=C_DARK, bg=C_CARD)
        self.pub_ip_label.pack(side="left")
        tk.Button(g2, text="复制", bg=C_CARD, fg=C_DARK, relief="flat", bd=1,
                  cursor="hand2", command=lambda: self._copy(self.pub_ip_label.cget("text"))).pack(side="left", padx=8)
        self.btn_pub = tk.Button(g2, text="重新查询", bg=C_CARD, fg=C_DARK,
                                 activebackground=C_GRID, activeforeground=C_DARK,
                                 relief="flat", bd=1, cursor="hand2", command=self.query_public_ip)
        self.btn_pub.pack(side="left", padx=10)

        cards = self._card(self.page_net, "所有网卡（名称 / IPv4 / IPv6 / MAC / 状态 / 速率 / 已发送 / 已接收）")
        cards.pack(fill="both")
        cols = ("网卡", "IPv4", "IPv6", "MAC", "状态", "速率", "已发送", "已接收")
        tv = ttk.Treeview(cards, columns=cols, show="headings", height=6)
        widths = (150, 120, 150, 135, 70, 80, 90, 90)
        self._setup_tv(tv, cols, widths)
        self._tv_add_sb(cards, tv)
        tv.pack(fill="both", padx=(10, 0), pady=(0, 8))
        self.net_tv = tv

        # 网络邻居（同局域网电脑/共享文件夹/IP；自然高，不参与扩展）
        nb = tk.Frame(self.page_net, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        nb.pack(fill="both", pady=(8, 0))
        head = tk.Frame(nb, bg=C_CARD)
        head.pack(fill="x", padx=10, pady=(6, 1))
        tk.Label(head, text="网络邻居（同局域网电脑 / 共享文件夹 / IP）",
                 fg=C_RED, bg=C_CARD, anchor="w").pack(side="left")
        self.btn_scan = tk.Button(head, text="重新扫描", bg=C_CARD, fg=C_DARK,
                                  relief="flat", bd=1, cursor="hand2", command=self.scan_neighbors)
        self.btn_scan.pack(side="right")
        cols2 = ("电脑名称", "IP地址", "共享文件夹", "说明")
        tv2 = ttk.Treeview(nb, columns=cols2, show="headings", height=5)
        widths2 = (170, 130, 210, 170)
        self._setup_tv(tv2, cols2, widths2)
        self._tv_add_sb(nb, tv2)
        tv2.pack(fill="both", padx=(10, 0), pady=(0, 4))
        self.nb_tv = tv2
        self.nb_status_lab = tk.Label(nb, text="尚未扫描", fg=C_GRAY,
                                      bg=C_CARD, anchor="w")
        self.nb_status_lab.pack(fill="x", padx=10, pady=(0, 8))

        # 网络打印机/扫描仪（独享剩余高度：自适应窗口高度撑满页底）
        ps = tk.Frame(self.page_net, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        ps.pack(fill="both", expand=True, pady=(8, 0))
        phead = tk.Frame(ps, bg=C_CARD)
        phead.pack(fill="x", padx=10, pady=(6, 1))
        tk.Label(phead, text="打印机 / 扫描仪",
                 fg=C_RED, bg=C_CARD, anchor="w").pack(side="left")
        self.btn_scan_ps = tk.Button(phead, text="重新检测", bg=C_CARD, fg=C_DARK,
                                     relief="flat", bd=1, cursor="hand2", command=self.scan_printers)
        self.btn_scan_ps.pack(side="right")
        cols3 = ("设备名称", "类型", "IP地址", "连接端口", "说明")
        tv3 = ttk.Treeview(ps, columns=cols3, show="headings", height=4)  # 请求高仅占位，实际高=页高-其余区块
        widths3 = (170, 70, 130, 200, 150)
        self._setup_tv(tv3, cols3, widths3)
        tv3.tag_configure("def", foreground=C_RED, font=self._bold_font)
        tv3.tag_configure("off", foreground=C_GRAY)
        self._tv_add_sb(ps, tv3)
        tv3.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 4))
        self.ps_tv = tv3
        self.ps_status_lab = tk.Label(ps, text="尚未检测", fg=C_GRAY,
                                      bg=C_CARD, anchor="w")
        self.ps_status_lab.pack(fill="x", padx=10, pady=(0, 8))


    # ---------- 两表页等分 ----------
    _SPLIT_GAP = 8   # 两区块间距
    _SPLIT_MIN = 150  # 每区块最小高度（视口过矮时页面级滚动条兜底）

    def _split_two_layout(self, evt, cards):
        """两表页布局：上下两卡片等高平分、撑满页高（place 精确控制，
        上下卡片同高、下卡片贴底，间距自适应≥_SPLIT_GAP）"""
        ph, pw = evt.height, evt.width
        if ph < 2 or pw < 2:
            return
        h = max((ph - self._SPLIT_GAP) // 2, self._SPLIT_MIN)
        top, bot = cards
        top.place_configure(x=0, y=0, width=pw, height=h)
        bot.place_configure(x=0, y=ph - h, width=pw, height=h)

    def _bind_split_page(self, page, top, bot):
        """注册两表页等分布局：页尺寸变化时重算两卡片等高位置"""
        page.bind("<Configure>",
                  lambda e, c=(top, bot): self._split_two_layout(e, c))

    # ---------- 安装软件页 ----------
    def _build_soft_page(self):
        self._soft_un = {}
        self._game_un = {}
        # 全部安装软件
        sf = tk.Frame(self.page_soft, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        head = tk.Frame(sf, bg=C_CARD)
        head.pack(fill="x", padx=10, pady=(6, 1))
        tk.Label(head, text="已安装软件", fg=C_RED, bg=C_CARD,
                 anchor="w").pack(side="left")
        self.btn_soft_un = tk.Button(head, text="卸载选中", bg=C_RED, fg="#FFFFFF",
                                     relief="flat", bd=1, cursor="hand2",
                                     command=lambda: self._uninstall_selected(
                                         self.soft_tv, self._soft_un, "已安装软件"))
        self.btn_soft_un.pack(side="right", padx=(8, 0))
        self.btn_scan_soft = tk.Button(head, text="重新扫描", bg=C_CARD, fg=C_DARK,
                                       relief="flat", bd=1, cursor="hand2", command=self.scan_software)
        self.btn_scan_soft.pack(side="right")
        cols4 = ("软件名称", "版本", "发布者", "大小", "安装时间", "修改时间")
        tv4 = ttk.Treeview(sf, columns=cols4, show="headings", height=4)  # 请求高仅占位，实际高由 place 等分撑满
        widths4 = (280, 90, 170, 90, 95, 125)
        self._setup_tv(tv4, cols4, widths4)
        self._tv_add_sb(sf, tv4)
        tv4.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 4))
        self.soft_tv = tv4
        self.soft_status_lab = tk.Label(sf, text="尚未扫描", fg=C_GRAY,
                                        bg=C_CARD, anchor="w")
        self.soft_status_lab.pack(fill="x", padx=10, pady=(0, 8))

        # 常用游戏组件
        gc = tk.Frame(self.page_soft, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        self._bind_split_page(self.page_soft, sf, gc)
        ghead = tk.Frame(gc, bg=C_CARD)
        ghead.pack(fill="x", padx=10, pady=(6, 1))
        tk.Label(ghead, text="常用游戏组件",
                 fg=C_RED, bg=C_CARD, anchor="w").pack(side="left")
        self.btn_game_un = tk.Button(ghead, text="卸载选中", bg=C_RED, fg="#FFFFFF",
                                     relief="flat", bd=1, cursor="hand2",
                                     command=lambda: self._uninstall_selected(
                                         self.game_tv, self._game_un, "游戏组件"))
        self.btn_game_un.pack(side="right", padx=(8, 0))
        self.btn_scan_game = tk.Button(ghead, text="重新扫描", bg=C_CARD, fg=C_DARK,
                                       relief="flat", bd=1, cursor="hand2", command=self.scan_software)
        self.btn_scan_game.pack(side="right")
        cols5 = ("组件", "状态", "版本 / 说明", "安装时间", "修改时间")
        tv5 = ttk.Treeview(gc, columns=cols5, show="headings", height=4)  # 同 tv4，请求高仅占位
        widths5 = (270, 90, 170, 95, 120)
        tv5.tag_configure("sys", foreground=C_GRAY)
        self._setup_tv(tv5, cols5, widths5)
        self._tv_add_sb(gc, tv5)
        tv5.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 4))
        self.game_tv = tv5
        self.game_status_lab = tk.Label(gc, text="尚未扫描", fg=C_GRAY,
                                        bg=C_CARD, anchor="w")
        self.game_status_lab.pack(fill="x", padx=10, pady=(0, 8))

    # ---------- 系统组件页 ----------
    def _build_comp_page(self):
        # 系统更新包
        up = tk.Frame(self.page_comp, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        uhead = tk.Frame(up, bg=C_CARD)
        uhead.pack(fill="x", padx=10, pady=(6, 1))
        tk.Label(uhead, text="系统更新包（Windows 更新 KB 清单，选中可回滚）",
                 fg=C_RED, bg=C_CARD, anchor="w").pack(side="left")
        self.btn_upd_un = tk.Button(uhead, text="卸载选中（回滚）", bg=C_RED,
                                    fg="#FFFFFF", relief="flat", bd=1, cursor="hand2",
                                    command=self._rollback_update)
        self.btn_upd_un.pack(side="right", padx=(8, 0))
        self.btn_scan_upd = tk.Button(uhead, text="重新扫描", bg=C_CARD, fg=C_DARK,
                                      relief="flat", bd=1, cursor="hand2", command=self.scan_updates)
        self.btn_scan_upd.pack(side="right")
        cols6 = ("更新编号", "类型", "安装日期", "安装者")
        tv6 = ttk.Treeview(up, columns=cols6, show="headings", height=4)  # 请求高仅占位，实际高由 place 等分撑满
        widths6 = (120, 150, 110, 170)
        self._setup_tv(tv6, cols6, widths6)
        self._tv_add_sb(up, tv6)
        tv6.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 4))
        self.upd_tv = tv6
        self.upd_status_lab = tk.Label(up, text="尚未扫描", fg=C_GRAY,
                                       bg=C_CARD, anchor="w")
        self.upd_status_lab.pack(fill="x", padx=10, pady=(0, 8))

        # 系统组件
        cp = tk.Frame(self.page_comp, bg=C_CARD, highlightbackground=C_GRID, highlightthickness=1)
        self._bind_split_page(self.page_comp, up, cp)
        chead = tk.Frame(cp, bg=C_CARD)
        chead.pack(fill="x", padx=10, pady=(6, 1))
        tk.Label(chead, text="系统组件信息", fg=C_RED, bg=C_CARD,
                 anchor="w").pack(side="left")
        self.btn_scan_comp = tk.Button(chead, text="重新扫描", bg=C_CARD, fg=C_DARK,
                                       relief="flat", bd=1, cursor="hand2", command=self.scan_components)
        self.btn_scan_comp.pack(side="right")
        cols7 = ("组件名称", "版本", "发布者", "安装时间")
        tv7 = ttk.Treeview(cp, columns=cols7, show="headings", height=4)  # 同 tv6，请求高仅占位
        widths7 = (320, 90, 170, 95)
        self._setup_tv(tv7, cols7, widths7)
        self._tv_add_sb(cp, tv7)
        tv7.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 4))
        self.comp_tv = tv7
        self.comp_status_lab = tk.Label(cp, text="尚未扫描", fg=C_GRAY,
                                        bg=C_CARD, anchor="w")
        self.comp_status_lab.pack(fill="x", padx=10, pady=(0, 8))

    # ---------- 滚动与自适应 ----------
    def _on_nav_config(self, evt=None):
        """导航行自适应：窄窗口工具组换行第二行，宽窗口同行右端"""
        need = self._tabs.winfo_reqwidth() + self._toolbar.winfo_reqwidth() + 24
        two = (evt.width < need) if evt is not None else False
        if two != self._nav_two_rows:
            self._nav_two_rows = two
            if two:
                self._toolbar.grid_configure(row=1, column=0, sticky="e",
                                             padx=(0, 0), pady=(4, 0))
            else:
                self._toolbar.grid_configure(row=0, column=1, sticky="e",
                                             padx=(6, 0), pady=(0, 0))

    def _vscroll_set(self, first, last):
        self._vbar.set(first, last)

    def _on_xscroll(self, first, last):
        """横向滚动量变化：同步横向滚动条，按需显示/隐藏"""
        self._hsb.set(first, last)
        need = float(last) - float(first) < 1.0
        if need and not self._hsb_on:
            self._hsb_on = True
            self._hsb.grid(row=1, column=0, sticky="we")
        elif not need and self._hsb_on:
            self._hsb_on = False
            self._hsb.grid_remove()

    def _on_host_config(self, evt=None):
        """页面内容尺寸变化：刷新滚动范围"""
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    _LOCK_MIN_H = {0: 200, 1: 730, 2: 420, 3: 420}  # 视口不足时的页高下限（1 网络页=自然高725实测+余量；2/3 两表页：每表至少约200px）

    def _lock_viewport_page(self, vh):
        """锁定当前页高=视口高（不低于该页下限）；超出视口时页面级滚动条兜底。
        适用页：系统页两列 / 网络页（打印机表独享剩余高）/ 安装软件页两表 /
        系统组件页两表 —— 均为锁定高后区块内各自滚动、外层滚动条隐藏"""
        page = self.pages[self.page_idx]
        min_h = self._LOCK_MIN_H[self.page_idx]
        h = max(vh, min_h)
        try:
            page.configure(height=h)
            page.grid_propagate(False)  # grid 子块页（系统页两列）
            page.pack_propagate(False)  # pack 子块页（网络页堆叠块）
        except Exception:
            return
        if h > vh:
            self._vbar.grid()  # 视口过矮：页高超出视口，页面级滚动兜底
        else:
            self._vbar.grid_remove()  # 页面已撑满视口，表格各自滚动，隐藏页面级滚动条

    def _on_canvas_resize(self, evt):
        """视口尺寸变化：四页全部锁定为视口高（网络页打印机表独享剩余高，
        两表页内部两区块等高平分），区块内表格自带滚动条"""
        self._canvas.itemconfigure(self._canvas_win, width=evt.width)
        self._lock_viewport_page(evt.height)
        self._layout_wrap_texts()
        self._on_host_config()

    def _col_side(self, card):
        """判断卡片属于系统页左列(0)/右列(1)，其余页返回0"""
        cur = card
        while cur is not None:
            if cur is self.page_sys:
                return 0
            if cur is getattr(self, "right", None):
                return 1
            cur = getattr(cur, "master", None)
        return 0

    def _layout_wrap_texts(self):
        """长文本换行宽度跟随列宽缩放"""
        try:
            col0 = self._col_canvas0.winfo_width() or 550
            col1 = self._col_canvas1.winfo_width() or 550
        except Exception:
            return
        for lab, side in getattr(self, "_wrap_labs", []):
            try:
                cw = (col1 if side else col0) - 70
                if cw >= 120:
                    lab.configure(wraplength=cw)
            except Exception:
                pass

    def _inside_scroll_area(self, evt):
        """指针是否位于内容滚动区（Treeview 自身可滚优先，交给它）"""
        try:
            w = self._canvas.winfo_containing(evt.x_root, evt.y_root)
        except Exception:
            return False
        cur = w
        while cur is not None:
            if cur is self._canvas:
                return True
            if isinstance(cur, ttk.Treeview):
                return False
            cur = cur.master
        return False

    def _on_wheel(self, evt):
        """鼠标滚轮：系统页按悬停所在列独立滚动（Treeview自身优先）；其余页页面级滚动"""
        if self.page_idx == 0:
            steps = int(-evt.delta / 120)
            try:
                cur = self.winfo_containing(evt.x_root, evt.y_root)
            except Exception:
                cur = None
            while cur is not None:
                if isinstance(cur, ttk.Treeview):
                    return  # Treeview 自身滚动优先
                if cur is getattr(self, "_col_canvas0", None):
                    self._col_canvas0.yview_scroll(steps, "units")
                    return
                if cur is getattr(self, "_col_canvas1", None):
                    self._col_canvas1.yview_scroll(steps, "units")
                    return
                cur = getattr(cur, "master", None)
        if self._inside_scroll_area(evt):
            self._canvas.yview_scroll(int(-evt.delta / 120), "units")

    def _on_wheel_x(self, evt):
        """Shift+滚轮：内容区左右滚动（窗口窄于内容最小宽时可用）"""
        if self._inside_scroll_area(evt):
            self._canvas.xview_scroll(int(-evt.delta / 120), "units")

    # ---------- 行为 ----------
    def show_page(self, idx):
        self.page_idx = idx
        for i, b in enumerate(self.nav_btns):
            if i == idx:
                b.configure(bg=C_RED, fg="#FFFFFF")
            else:
                b.configure(bg=C_CARD, fg=C_BLUE)
        for p in self.pages:
            p.pack_forget()
        try:
            # 四页均为锁定页：锁为视口高、区块内各自滚动；视口过矮时页面级滚动兜底
            self._lock_viewport_page(self._canvas.winfo_height())
            if idx != 0:
                self.page_sys.grid_propagate(True)  # 途经系统页恢复自然传播
        except Exception:
            pass
        self.pages[idx].pack(fill="both", expand=True)
        try:
            self._canvas.yview_moveto(0)  # 切页回顶部
        except Exception:
            pass
        self._set_status("当前页：%s" % self.PAGE_NAMES[idx])

    def _set_status(self, txt):
        self.status.configure(text=txt)

    def _copy(self, text):
        if not text or text in ("未查询", "…"):
            self._set_status("无内容可复制")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self._set_status("已复制到剪贴板：%s" % text)

    def _post_ui(self, fn):
        """工作线程回投UI主循环；窗口销毁竞态时静默丢弃"""
        try:
            self.after(0, fn)
        except RuntimeError:
            pass

    # ---------- GitHub 自动更新 ----------
    def _auto_check_update(self):
        """启动后静默检查（仅打包版；源码调试直接跳过）"""
        if not _is_packaged():
            _update_log("skip: dev mode")
            return
        if not acquire_update_lock():
            _update_log("skip: another instance is updating")
            return
        threading.Thread(target=self._check_update_worker, args=(True,), daemon=True).start()

    def check_update(self):
        """顶栏「检查更新」：手动检查并给出反馈"""
        if not acquire_update_lock():
            self._set_status("另一个实例正在检查或安装更新")
            return
        self._set_status("正在检查更新 …")
        threading.Thread(target=self._check_update_worker, args=(False,), daemon=True).start()

    def _check_update_worker(self, silent):
        _update_log("check start current=%s" % VERSION)
        try:
            info = fetch_latest_release()
            remote = info.get("version")
        except Exception as exc:
            info, remote = {"version": None, "asset_id": None}, None
            _update_log("check failed %s" % exc)
            if not silent:
                self._post_ui(lambda e=str(exc): messagebox.showwarning(
                    "检查更新", "无法连接 GitHub，请检查网络后重试。\n\n%s" % e))
            return
        _update_log("remote=%s" % remote)
        if not remote:
            if not silent:
                self._post_ui(lambda: messagebox.showwarning(
                    "检查更新", "未获取到版本信息，请确认仓库已发布 Release。"))
            return
        if _ver_key(remote) <= _ver_key(VERSION):
            _update_log("already latest")
            self._post_ui(lambda: self._set_status("已是最新版本 v%s" % VERSION))
            if not silent:
                self._post_ui(lambda: messagebox.showinfo(
                    "检查更新", "当前已是最新版本 v%s。" % VERSION))
            return
        self._post_ui(lambda: self._set_status("发现新版本 v%s，正在后台下载 …" % remote))
        self._download_worker(remote, info, silent)

    def _download_worker(self, remote, info, silent):
        _update_log("update available %s" % remote)

        def progress(done, total):
            pct = (done * 100.0 / total) if total else 0.0
            self._post_ui(lambda: self._set_status(
                "正在下载新版本 v%s … %.1f%%（%.1f / %.1f MB）"
                % (remote, pct, done / 1048576.0, total / 1048576.0)))

        try:
            new_exe, size = download_update(info, progress)
        except Exception as exc:
            _update_log("download failed %s" % exc)
            self._post_ui(lambda: self._set_status("更新下载失败"))
            if not silent:
                self._post_ui(lambda e=str(exc): messagebox.showerror(
                    "更新失败", "下载更新包失败：\n%s\n\n可稍后在「检查更新」重试。" % e))
            return
        self._post_ui(lambda: self._update_ready(remote, new_exe, size))

    def _update_ready(self, remote, new_exe, size):
        self._set_status("新版本 v%s 已下载完成" % remote)
        auto = os.environ.get("NFPC_UPDATE_AUTO") == "1"   # 实测用：跳过询问直接安装
        if auto or messagebox.askyesno(
                "发现新版本",
                "新版本 v%s 已下载完成（%.1f MB）。\n\n"
                "是否立即退出并安装？安装完成后会自动重新打开。"
                % (remote, size / 1048576.0)):
            self._apply_update(new_exe)

    def _apply_update(self, new_exe):
        """用新版自身作为更新器；目录不可写时先询问管理员权限。"""
        target = _app_exe_path()
        folder = os.path.dirname(target)
        if not dir_writable(folder):
            if not messagebox.askyesno(
                    "需要管理员权限",
                    "程序所在目录没有写入权限：\n%s\n\n是否以管理员身份完成更新？" % folder):
                messagebox.showinfo("已取消", "更新已取消，下次启动会重新提示。")
                return
            rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", new_exe, '--apply-update "%s"' % target, None, 1)
            if rc <= 32:
                messagebox.showerror(
                    "更新失败",
                    "申请管理员权限失败。\n请右键程序选择「以管理员身份运行」后重试，"
                    "或把程序放到有写权限的目录。")
                return
            self._quit()
            return
        try:
            subprocess.Popen([new_exe, "--apply-update", target], close_fds=True)
        except Exception as exc:
            _update_log("apply failed %s" % exc)
            messagebox.showerror("更新失败", "无法启动更新程序：\n%s" % exc)
            return
        self._quit()

    def _show_updated_notice(self):
        """新版首次启动时提示一次「更新完成」（标记由替换进程写入）。"""
        try:
            if not os.path.isfile(UPDATE_DONE_MARK):
                return
            with open(UPDATE_DONE_MARK, "r", encoding="utf-8") as f:
                data = json.load(f)
            os.remove(UPDATE_DONE_MARK)
        except Exception:
            return
        if _ver_key(data.get("version") or "") != _ver_key(VERSION):
            return
        messagebox.showinfo("更新完成", "已更新到 v%s，本次启动即生效。" % VERSION)

    def refresh_all(self):
        """刷新全部数据（静态+动态+网卡）"""
        try:
            self._refresh_dynamic()
            self._refresh_net()
            self._refresh_disks()
            self._refresh_fans()
            self._refresh_cpu_temp()  # 刷新全部同步CPU温度行
            self._set_status("刷新完成 %s" % datetime.datetime.now().strftime("%H:%M:%S"))
        except Exception as e:
            self._set_status("刷新失败：%s" % e)

    def _refresh_dynamic(self):
        """系统页动态项：概要运行信息/CPU(总+每核+工作核心)/内存/GPU实时"""
        # 系统概要动态
        u = get_user_and_uptime()
        for lab, v in zip(self.sys_dyn, [u["当前霸霸"], u["开机时间"], u["已运行"]]):
            lab.configure(text=v)
        # CPU
        pct = get_cpu_percent()
        per = get_cpu_percpu()
        working = sum(1 for v in per if v > 0.5)
        for lab, v in zip(self.cpu_dyn, ["%.1f%%" % pct, "%d / %d" % (working, len(per))]):
            lab.configure(text=v)
        self._set_bar(self.cpu_bar, pct)
        for i, (cell, v) in enumerate(zip(self.core_cells, per)):
            if v >= 80:
                bg = "#FFCDD2"
            elif v >= 50:
                bg = C_YELLOW
            else:
                bg = "#E3F2FD"
            cell.configure(text="C%d\n%.0f%%" % (i + 1, v), bg=bg, fg="#263238")
        # 内存
        m = get_memory()
        for lab, v in zip(self.mem_dyn, [m["已用内存"], m["可用内存"], "%.1f%%" % m["使用率"], m["虚拟内存已用"]]):
            lab.configure(text=v)
        self._set_bar(self.mem_bar, m["使用率"])
        # GPU实时
        live = get_gpu_realtime()
        for name, labs in self.gpu_rows:
            vals = live.get(name)
            if vals and vals[0] is not None:
                util, mem_used, mem_total, temp, clock, fan, drv, vbios = vals
                labs["占用"].configure(text="%.0f%%" % util)
                labs["显存"].configure(text="%.0f/%.0fMB" % ((mem_used or 0), (mem_total or 0)))
                labs["温度"].configure(text="%.0f℃" % temp if temp is not None else "—")
                labs["频率"].configure(text="%.0f MHz" % clock if clock is not None else "—")
                labs["风扇"].configure(text="%s%%" % fan if fan is not None else "—")
                labs["驱动"].configure(text=drv if drv not in ("", "[Not Supported]") else "—")
                labs["VBIOS"].configure(text=vbios if vbios not in ("", "[Not Supported]") else "—")
            else:
                for k2, v in labs.items():
                    if k2 not in ("帧率", "驱动", "VBIOS"):
                        v.configure(text="暂不支持")
        # 帧率（DWM实测，独立于nvidia-smi）
        fps = self._fps_cache
        if fps:
            for _n2, labs2 in self.gpu_rows:
                labs2["帧率"].configure(text="%.0f FPS" % fps)
        # 波动曲线采样（GPU实时 + 帧率）
        dirty = False
        if live:
            cvals = live[next(iter(live))]
            if cvals[0] is not None:
                util, mem_used, mem_total, temp, clock, fan, _drv, _vbios = cvals
                self.curve_data["util"].append(util)
                self.curve_data["mem"].append(mem_used or 0)
                self.curve_data["temp"].append(temp if temp is not None else 0)
                self.curve_data["clock"].append(clock if clock is not None else 0)
                self.curve_data["fan"].append(fan if fan is not None else 0)
                dirty = True
        if fps:
            self.curve_data["fps"].append(fps)
            dirty = True
        if dirty:
            self._draw_curves()

    def _draw_curves(self):
        """重绘6条实时曲线（各指标独立量程归一化，60点滚动=约2分钟）"""
        cv = self.curve_canvas
        cv.delete("all")
        w = cv.winfo_width()
        h = cv.winfo_height()
        if w < 60 or h < 40:
            w, h = 440, 94
        n = 60
        for gy in (0.2, 0.4, 0.6, 0.8):
            cv.create_line(10, h * gy, w - 10, h * gy,
                          fill=self._pal.get("grid", "#E3E8F0"))
        for disp, key, color, vmin, vmax, unit in CURVES:
            data = self.curve_data[key]
            if data:
                self.curve_labs[key].configure(text="%s %.0f%s" % (disp, data[-1], unit))
            if len(data) < 2:
                continue
            pts = []
            for i, v in enumerate(data):
                x = 10 + i * (w - 20) / (n - 1)
                ratio = max(0.0, min(1.0, (v - vmin) / (vmax - vmin)))
                y = h - 8 - ratio * (h - 20)
                pts.extend((x, y))
            cv.create_line(*pts, fill=color, width=2, smooth=True)

    def _refresh_net(self):
        self.lan_ip_label.configure(text=get_primary_ip())
        tv = self.net_tv
        self._tv_reset(tv)
        for row in get_net_interfaces():
            tv.insert("", "end", values=row)

    def _refresh_disks(self):
        tv = self.disk_tv
        self._tv_reset(tv)
        for dev, fstype, total, used, free, pct in get_disks():
            tv.insert("", "end", values=(dev, fstype, _gb(total), _gb(used), _gb(free), "%.1f%%" % pct))

    def query_public_ip(self):
        self.pub_ip_label.configure(text="查询中…", fg=C_GRAY)
        self.btn_pub.configure(state="disabled")
        self._set_status("正在查询公网IP…")

        def done(ip):
            def apply():
                if ip:
                    self.pub_ip_label.configure(text=ip, fg=C_RED)
                    self._set_status("公网IP查询成功")
                else:
                    self.pub_ip_label.configure(text="查询失败", fg=C_RED)
                    self._set_status("公网IP查询失败：无法访问查询服务")
                self.btn_pub.configure(state="normal")
            self._post_ui(apply)

        fetch_public_ip(done)

    def _auto_tick(self):
        """每2秒自动刷新动态项（CPU/内存/GPU/运行时长）"""
        if not self.winfo_exists():
            return
        try:
            self._refresh_dynamic()
        except Exception:
            pass
        self.after(2000, self._auto_tick)

    def scan_neighbors(self):
        """后台扫描网络邻居并回填表格"""
        self.btn_scan.configure(state="disabled")
        self.nb_status_lab.configure(text="正在扫描网络邻居…（依赖系统网络发现）", fg=C_GRAY)

        def work():
            rows = get_network_neighbors()

            def apply():
                if not self.winfo_exists():
                    return
                tv = self.nb_tv
                self._tv_reset(tv)
                for row in rows:
                    tv.insert("", "end", values=row)
                if rows:
                    self.nb_status_lab.configure(
                        text="发现 %d 台设备（扫描时间 %s）" % (
                            len({r[0] for r in rows}), datetime.datetime.now().strftime("%H:%M:%S")),
                        fg=C_GREEN)
                else:
                    self.nb_status_lab.configure(
                        text="未发现其他设备（需在Windows设置→网络→网络发现 中开启）", fg=C_RED)
                self.btn_scan.configure(state="normal")
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def scan_printers(self):
        """后台检测网络打印机/扫描仪并回填表格（独立模块，约2秒）"""
        self.btn_scan_ps.configure(state="disabled")
        self.ps_status_lab.configure(text="正在检测网络打印机 / 扫描仪…", fg=C_GRAY)

        def work():
            rows = _printer_scanner_rows()

            def apply():
                if not self.winfo_exists():
                    return
                tv = self.ps_tv
                self._tv_reset(tv)
                for row in rows:
                    tv.insert("", "end", values=row[:5],
                              tags=(row[5],) if row[5] else ())
                n_prn = sum(1 for r in rows if r[1] == "打印机")
                n_scn = sum(1 for r in rows if r[1] == "扫描仪")
                n_off = sum(1 for r in rows if r[5] == "off")
                if rows:
                    self.ps_status_lab.configure(
                        text="打印机%d台 / 扫描仪%d台（离线%d台灰显）（检测时间 %s）" % (
                            n_prn, n_scn, n_off,
                            datetime.datetime.now().strftime("%H:%M:%S")),
                        fg=C_GREEN)
                else:
                    self.ps_status_lab.configure(
                        text="未发现打印机/扫描仪（需已安装驱动）", fg=C_RED)
                self.btn_scan_ps.configure(state="normal")
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def refresh_nic_list(self, notify=True):
        """后台刷新网卡启用/禁用下拉列表"""

        def work():
            try:
                adps = get_net_adapters()
            except Exception:
                adps = []

            def apply():
                if not self.winfo_exists():
                    return
                self._nic_names = {"%s（%s）" % (n, s): n for n, s in adps}
                vals = list(self._nic_names.keys())
                self.nic_combo.configure(values=vals)
                if vals:
                    cur = self.nic_combo.get()
                    self.nic_combo.set(cur if cur in vals else vals[0])
                else:
                    self.nic_combo.set("")
                if notify:
                    self.nic_status_lab.configure(
                        text="共 %d 块网卡" % len(vals), fg=C_GREEN if vals else C_RED)
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def _set_net_adapter(self, enable):
        """禁用/启用选中的网卡：确认后经UAC提权执行并刷新列表"""
        name = getattr(self, "_nic_names", {}).get(self.nic_combo.get(), "")
        if not name:
            self.nic_status_lab.configure(text="请先在下拉框选择网卡", fg=C_RED)
            return
        act = "启用" if enable else "禁用"
        if not self._ask_confirm(
                "网卡%s确认" % act,
                "确定要%s网卡「%s」吗？\n\n%s需要管理员权限，将在系统弹窗中再次确认。"
                % (act, name, act)):
            self.nic_status_lab.configure(text="已取消%s" % act, fg=C_GRAY)
            return
        self.btn_nic_off.configure(state="disabled")
        self.btn_nic_on.configure(state="disabled")
        self.nic_status_lab.configure(
            text="正在%s「%s」（请在系统弹窗中确认）…" % (act, name), fg=C_GRAY)

        def work():
            ok, msg = set_net_adapter(name, enable)

            def apply():
                if not self.winfo_exists():
                    return
                self.btn_nic_off.configure(state="normal")
                self.btn_nic_on.configure(state="normal")
                self.refresh_nic_list(notify=False)
                self.nic_status_lab.configure(
                    text="%s「%s」：%s" % (act, name, msg),
                    fg=C_GREEN if ok else C_RED)
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def _rollback_update(self):
        """回滚选中的更新补丁：确认后经UAC调 wusa 卸载并复扫确认"""
        sel = self.upd_tv.selection()
        if not sel:
            self._set_status("请先在「系统更新包」列表中选择要回滚的补丁")
            return
        kb = str(self.upd_tv.item(sel[0], "values")[0]).strip()
        if not kb.upper().startswith("KB"):
            self._set_status("无效的更新编号：%s" % kb)
            return
        if not self._ask_confirm(
                "回滚更新补丁",
                "确定要回滚（卸载）更新补丁 %s 吗？\n\n"
                "回滚需要管理员权限，将在系统弹窗中再次确认；\n"
                "部分补丁为永久性更新，无法卸载。" % kb):
            self._set_status("已取消回滚 %s" % kb)
            return
        self.btn_scan_upd.configure(state="disabled")
        self.btn_upd_un.configure(state="disabled")
        self.upd_status_lab.configure(
            text="正在回滚 %s（请在系统弹窗中确认，卸载器窗口请勿关闭）…" % kb, fg=C_GRAY)

        def work():
            ok, msg = uninstall_update(kb)
            gone = ok and all(r[0].lower() != kb.lower()
                              for r in get_windows_updates())

            def apply():
                if not self.winfo_exists():
                    return
                self.btn_upd_un.configure(state="normal")
                if ok and gone:
                    self._set_status("已成功回滚 %s（列表已复扫）" % kb)
                elif ok:
                    self._set_status("%s 卸载器已执行但补丁仍在（可能为不可移除的永久更新）" % kb)
                else:
                    self.btn_scan_upd.configure(state="normal")
                    self.upd_status_lab.configure(text="回滚未执行：%s" % msg, fg=C_RED)
                    return
                self.scan_updates()

            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def scan_software(self):
        """后台扫描已安装软件+游戏组件并回填两表"""
        self.btn_scan_soft.configure(state="disabled")
        self.btn_scan_game.configure(state="disabled")
        self.soft_status_lab.configure(text="正在扫描已安装软件…", fg=C_GRAY)
        self.game_status_lab.configure(text="正在扫描游戏组件…", fg=C_GRAY)

        def work():
            soft, soft_total_kb = get_installed_software()  # 大小列+总大小
            game = get_game_checklist()

            def apply():
                if not self.winfo_exists():
                    return
                self._soft_un = {}
                self._tv_reset(self.soft_tv)
                for name, ver, pub, kb, inst, mtime, un in soft:
                    size_txt = _size_txt(kb * 1024) if kb else "—"
                    iid = self.soft_tv.insert(
                        "", "end", values=(name, ver, pub, size_txt, inst, mtime))
                    self._soft_un[iid] = (name, un)
                n_un = sum(1 for v in self._soft_un.values() if v[1])
                self.soft_status_lab.configure(
                    text="共 %d 个软件，总大小 %s，其中可卸载 %d 个（扫描时间 %s）" % (
                        len(soft), _size_txt(soft_total_kb * 1024), n_un,
                        datetime.datetime.now().strftime("%H:%M:%S")),
                    fg=C_GREEN)
                self._game_un = {}
                self._tv_reset(self.game_tv)
                n_ok = n_sys = 0
                for comp, st, ver, inst, mtime, un in game:
                    tag = ""
                    if st == "已安装":
                        n_ok += 1
                    else:
                        tag = "sys"
                        n_sys += 1
                    iid = self.game_tv.insert(
                        "", "end", values=(comp, st, ver, inst, mtime),
                        tags=(tag,) if tag else ())
                    if un:
                        self._game_un[iid] = (comp, un)
                self.game_status_lab.configure(
                    text="已就位 %d 项：已安装 %d / 系统自带或游戏自带 %d（扫描时间 %s）" % (
                        len(game), n_ok, n_sys,
                        datetime.datetime.now().strftime("%H:%M:%S")),
                    fg=C_GREEN)
                self.btn_scan_soft.configure(state="normal")
                self.btn_scan_game.configure(state="normal")
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def scan_updates(self):
        """后台扫描系统更新包并回填表格"""
        self.btn_scan_upd.configure(state="disabled")
        self.upd_status_lab.configure(text="正在扫描系统更新包…", fg=C_GRAY)

        def work():
            rows = get_windows_updates()

            def apply():
                if not self.winfo_exists():
                    return
                self._tv_reset(self.upd_tv)
                for row in rows:
                    self.upd_tv.insert("", "end", values=row)
                self.upd_status_lab.configure(
                    text="共 %d 个更新包（扫描时间 %s）" % (
                        len(rows), datetime.datetime.now().strftime("%H:%M:%S")),
                    fg=C_GREEN if rows else C_RED)
                self.btn_scan_upd.configure(state="normal")
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def scan_components(self):
        """后台扫描系统组件并回填表格"""
        self.btn_scan_comp.configure(state="disabled")
        self.comp_status_lab.configure(text="正在扫描系统组件…", fg=C_GRAY)

        def work():
            rows = get_system_components()

            def apply():
                if not self.winfo_exists():
                    return
                self._tv_reset(self.comp_tv)
                for row in rows:
                    self.comp_tv.insert("", "end", values=row)
                self.comp_status_lab.configure(
                    text="共 %d 个系统组件（扫描时间 %s）" % (
                        len(rows), datetime.datetime.now().strftime("%H:%M:%S")),
                    fg=C_GREEN if rows else C_RED)
                self.btn_scan_comp.configure(state="normal")
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def _uninstall_selected(self, tv, un_map, tag):
        """卸载选中条目：确认后启动其卸载命令（卸载器自身会再次确认）"""
        sel = tv.selection()
        if not sel:
            self._set_status("请先在「%s」列表中选择要卸载的条目" % tag)
            return
        name, un = un_map.get(sel[0], ("", ""))
        if not un:
            self._set_status("「%s」没有卸载命令，无法卸载" % name)
            return
        if not self._ask_confirm("卸载确认", "确定要卸载「%s」吗？\n\n%s" % (name, un[:120])):
            self._set_status("已取消卸载")
            return
        try:
            proc = subprocess.Popen(un, shell=True)
            self._set_status("已启动卸载程序：%s（卸载完成后将询问是否扫描残留）" % name)
            threading.Thread(target=self._watch_uninstall, args=(proc, name),
                             daemon=True).start()  # 监测卸载器退出→残留扫描
        except Exception as e:
            self._set_status("卸载启动失败：%s" % e)

    def _watch_uninstall(self, proc, name):
        """后台监测卸载器进程退出，退出后回UI线程弹残留扫描询问"""
        try:
            proc.wait(timeout=1800)
        except Exception:
            return

        def ask():
            if not self.winfo_exists():
                return
            self.after(1200, lambda: self._post_uninstall_flow(name))  # 等1.2s让卸载器收尾
        self._post_ui(ask)

    def _post_uninstall_flow(self, name):
        """卸载完成后流程：询问→进度条扫描→残留列表→删除/保留"""
        if not self._ask_confirm(
                "卸载完成",
                "「%s」的卸载程序已退出。\n\n是否扫描该软件的残留文件与关联内容？\n"
                "（扫描常见残留目录：AppData / ProgramData / Program Files 等）" % name):
            self._set_status("已跳过残留扫描（%s）" % name)
            return
        dlg = tk.Toplevel(self)
        dlg.title("残留扫描 - %s" % name)
        pal = self._pal
        dlg.configure(bg=pal["card"])
        dlg.transient(self)
        dlg.geometry("+%d+%d" % (self.winfo_rootx() + 80, self.winfo_rooty() + 90))
        tk.Label(dlg, text="正在扫描残留目录…", fg=pal["dark"],
                 bg=pal["card"]).pack(padx=14, pady=(12, 4))
        bar = tk.Frame(dlg, bg="#ECEFF4", height=12, width=340)
        bar.pack(fill="x", padx=14, pady=6)
        fillbar = tk.Frame(bar, bg=pal["red"], width=0, height=8)
        fillbar.place(x=1, rely=0.5, anchor="w", y=-4, relwidth=0)
        pct_lab = tk.Label(dlg, text="0%", fg=pal["gray"], bg=pal["card"])
        pct_lab.pack(padx=14, anchor="w")

        def work():
            def on_prog(done, total, path):
                def upd():
                    try:
                        fillbar.place_configure(relwidth=done / float(total))
                        pct_lab.configure(text="%d%%  %s" % (100 * done // total, path))
                    except Exception:
                        pass
                dlg.after(0, upd)
            res = scan_residuals(name, on_prog)

            def show():
                if not self.winfo_exists():
                    return
                for w_ in dlg.winfo_children():
                    w_.destroy()
                dlg.title("扫描完成 - %s" % name)
                if not res:
                    tk.Label(dlg, text="未发现残留（已全部清理干净）",
                             fg=pal["green"], bg=pal["card"]).pack(padx=14, pady=(16, 8))
                    tk.Button(dlg, text="关闭", bg=pal["card"], fg=pal["dark"],
                              relief="flat", bd=1, cursor="hand2", width=10,
                              command=dlg.destroy).pack(pady=(0, 16))
                    return
                tk.Label(dlg, text="发现 %d 处残留，可勾选要删除的项：" % len(res),
                         fg=pal["dark"], bg=pal["card"]).pack(
                             padx=14, pady=(12, 6), anchor="w")
                cols = ("勾选", "类型", "路径", "大小")
                tvr = ttk.Treeview(dlg, columns=cols, show="headings", height=6,
                                   selectmode="extended")
                self._setup_tv(tvr, cols, (46, 56, 380, 84))
                tvr.pack(fill="both", expand=True, padx=14, pady=(0, 8))
                for typ, p, sz in res:
                    tvr.insert("", "end", iid=p, values=("√", typ, p, _size_txt(sz)))
                row = tk.Frame(dlg, bg=pal["card"])
                row.pack(pady=(0, 16))

                def do_delete():
                    sels = tvr.selection() or tvr.get_children()
                    n_ok, n_fail = 0, 0
                    for p in sels:
                        try:
                            shutil.rmtree(p, ignore_errors=False)
                            n_ok += 1
                        except Exception:
                            n_fail += 1
                    self._set_status("残留清理：%d 项已删除%s" % (
                        n_ok, ("，%d 项失败（可能被占用）" % n_fail) if n_fail else ""))
                    dlg.destroy()

                tk.Button(row, text="删除选中残留", bg=pal["red"], fg="#FFFFFF",
                          relief="flat", bd=1, cursor="hand2", width=16,
                          command=do_delete).pack(side="left", padx=6)
                tk.Button(row, text="全部保留", bg=pal["card"], fg=pal["dark"],
                          relief="flat", bd=1, cursor="hand2", width=16,
                          command=dlg.destroy).pack(side="left", padx=6)
            self._post_ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _refresh_fans(self):
        """更新风扇3行（低频采集缓存，避免每tick起子进程）"""
        for lab, v in zip(self.fan_dyn, ("CPU风扇", "水泵", "机箱风扇")):
            rpm = self._fan_cache.get(v)
            lab.configure(text=("%d RPM" % rpm) if rpm else "暂不支持")

    def _fan_timer(self):
        """风扇采集节流：后台线程采集WMI，回UI线程更新缓存与显示（15秒一轮）"""
        if not self.winfo_exists():
            return

        def work():
            data = get_fan_sensors()
            temp = get_cpu_temp()  # 同轮采集CPU温度

            def apply():
                if self.winfo_exists():
                    self._fan_cache = data
                    self._refresh_fans()
                    self._cpu_temp_cache = temp
                    self._refresh_cpu_temp()
                self.after(15000, self._fan_timer)
            self._post_ui(apply)

        threading.Thread(target=work, daemon=True).start()

    def _refresh_cpu_temp(self):
        """CPU温度行显示与颜色分级"""
        t = getattr(self, "_cpu_temp_cache", None)
        try:
            if t is None:
                self.cpu_temp_lab.configure(text="暂不支持", fg=C_GRAY)
            else:
                self.cpu_temp_lab.configure(text="%.1f ℃" % t,
                                             fg=C_RED if t >= 80 else (C_YELLOW if t >= 60 else C_DARK))
        except Exception:
            pass

    def _fps_worker(self):
        """后台线程：持续实测DWM合成帧率并缓存（每轮约6帧vsync+间隔）"""
        while True:
            fps = get_display_fps()
            if fps:
                self._fps_cache = fps
            time.sleep(1.2)

    def _quit(self):
        self.destroy()


def run_smoke():
    """无GUI冒烟自检：验证全部数据采集函数"""
    checks = []

    def ck(name, cond, detail=""):
        checks.append((name, cond, detail))
        return cond

    os_name = get_os_display_name()
    ck("操作系统", "Build" in os_name, os_name)
    ck("皮肤库", len(SKINS) == 51 and SKINS[0][0] == "经典默认"
       and len(SKIN_PALS) == 51, "%d款（默认+GitHub20+网络30）" % len(SKINS))
    ck("默认皮肤哔哩哔哩粉", DEFAULT_SKIN == "哔哩哔哩粉" and "哔哩哔哩粉" in SKIN_PALS
       and len(SKIN_PALS["哔哩哔哩粉"]) == len(SKIN_FIELDS), DEFAULT_SKIN)

    cpu = get_cpu_static()
    ck("CPU型号", len(cpu["CPU型号"]) > 4, cpu["CPU型号"])
    n_logical = int(cpu["逻辑核心"].split()[0])
    n_phys = int(cpu["物理核心"].split()[0])
    ck("物理核心", n_phys > 0, "%d核" % n_phys)
    ck("逻辑核心", n_logical >= n_phys, "%d线程" % n_logical)

    get_cpu_percpu()
    tmp = get_cpu_temp()
    ck("CPU温度采集", tmp is None or 0 < tmp < 150,
       ("%.1f℃" % tmp) if tmp is not None else "双通道均不可用（显示暂不支持）")
    time.sleep(0.6)
    per = get_cpu_percpu()
    ck("每核占用数量", len(per) == n_logical, "%d核" % len(per))
    ck("每核占用范围", all(0 <= v <= 100 for v in per), "max %.0f%%" % max(per))

    mem = get_memory()
    ck("内存总量", float(mem["内存总量"].split()[0]) > 0, mem["内存总量"])
    ck("内存使用率", 0 <= mem["使用率"] <= 100, "%.1f%%" % mem["使用率"])

    disks = get_disks()
    ck("磁盘分区", len(disks) >= 1, "%d个分区" % len(disks))
    for dev, fstype, total, used, free, pct in disks:
        ck("分区%s容量" % dev, total > 0 and used <= total, "%.1fGB" % (total / 1024 ** 3))

    bb = get_board_bios()
    ck("主板机型", bb["主板/机型"] != "未知", bb["主板/机型"])
    ck("BIOS版本", bb["BIOS版本"] != "未知", bb["BIOS版本"])
    ck("BIOS厂商", bb["BIOS厂商"] != "未知", bb["BIOS厂商"])

    gpus = get_gpus()
    ck("显卡枚举", len(gpus) > 0 and gpus[0] != "未知", "; ".join(gpus))

    live = get_gpu_realtime()
    nvidia_names = [n for n in gpus if "nvidia" in n.lower()]
    if nvidia_names:
        got = [n for n in live if "nvidia" in n.lower()]
        ck("GPU实时查询", len(got) >= 1, ",".join(got) or "nvidia-smi不可用")
        if got:
            vals = live[got[0]]
            ck("GPU占用率", vals[0] is None or 0 <= vals[0] <= 100,
               "%.0f%%" % vals[0] if vals[0] is not None else "N/A")
            ck("GPU显存", vals[1] is None or vals[1] > 0,
               "%.0fMB" % vals[1] if vals[1] is not None else "N/A")
            ck("GPU驱动版本", bool(vals[6]) and vals[6] != "[Not Supported]", str(vals[6]))
            ck("GPU VBIOS", bool(vals[7]) and vals[7] != "[Not Supported]", str(vals[7]))
    else:
        ck("GPU实时查询", True, "无NVIDIA卡，跳过")

    mons = get_monitors()
    ck("显示器枚举", len(mons) >= 1, "%d台" % len(mons))
    for name, w, h, hz, bits in mons:
        ck("显示器%s" % name[:16], w > 0 and h > 0 and hz >= 30, "%dx%d@%dHz" % (w, h, hz))

    rows = get_net_interfaces()
    ck("网卡枚举", len(rows) >= 1, "%d个网卡" % len(rows))
    ck("存在IPv4网卡", any(r[1] != "—" for r in rows), next((r[1] for r in rows if r[1] != "—"), "无"))
    ck("主IP探测", get_primary_ip() not in ("未联网或无默认路由",), get_primary_ip())

    qrp = _res_path("微信二维码.png")
    ck("二维码资源", bool(qrp), (qrp or "未找到").split(chr(92))[-1])
    nbs = get_network_neighbors()
    ck("网络邻居枚举", isinstance(nbs, list), "%d台" % len({r[0] for r in nbs}))
    ck("邻居行列结构", all(len(r) == 4 for r in nbs), "四列x%d行" % len(nbs))
    prns = get_printers_full()
    ck("打印机全量枚举", isinstance(prns, list) and len(prns) > 0, "%d台" % len(prns))
    ck("打印机行结构", all(len(r) == 6 for r in prns), "六列x%d行" % len(prns))
    ck("默认打印机唯一", sum(1 for p in prns if p[4]) <= 1,
       "默认%d台" % sum(1 for p in prns if p[4]))
    ck("存在在线打印机", any(p[5] for p in prns),
       "在线%d台" % sum(1 for p in prns if p[5]))
    scns = get_network_scanners()
    ck("扫描仪枚举", isinstance(scns, list) and len(scns) > 0, "%d台" % len(scns))
    ck("扫描仪在线标记", all(len(r) == 3 and isinstance(r[2], bool) for r in scns),
       "三元x%d" % len(scns))
    adps = get_net_adapters()
    ck("网卡适配器枚举", isinstance(adps, list) and len(adps) > 0, "%d块" % len(adps))
    ck("网卡适配器行结构", all(len(r) == 2 for r in adps), "二元x%d行" % len(adps))
    psrows = _printer_scanner_rows()
    ck("打印机/扫描仪行结构", all(len(r) == 6 and r[1] in ("打印机", "扫描仪")
                                   and r[5] in ("", "def", "off") for r in psrows),
       "六列x%d行" % len(psrows))
    ck("离线灰标一致", all((r[5] == "off") ==
                          (not any(p[0] == r[0] and p[5] for p in prns))
                          for r in psrows if r[1] == "打印机" and r[5] != "def"),
       "打印行标记与在线状态一致")
    ck("默认行对应", all(any(p[0] == r[0] and p[4] for p in prns)
                          for r in psrows if r[5] == "def"), "def行均有默认源")
    softs, soft_total_kb = get_installed_software()
    ck("安装软件枚举", isinstance(softs, list) and len(softs) > 0, "%d个" % len(softs))
    ck("软件七列含大小", all(len(r) == 7 and (r[3] is None or r[3] >= 0) for r in softs),
       "七列x%d行，总%s" % (len(softs), _size_txt(soft_total_kb * 1024)))
    rr = scan_residuals("Microsoft")
    ck("残留扫描结构", isinstance(rr, list) and all(len(x) == 3 for x in rr),
       "%d处" % len(rr))
    games = get_game_checklist()
    ck("游戏组件体检清单", isinstance(games, list) and len(games) >= 30, "%d项" % len(games))
    ck("体检行六列", all(len(r) == 6 and r[1] for r in games), "六列x%d行" % len(games))
    ck("体检只列已就位", all(r[1] in ("已安装", "系统自带", "无需单独安装") for r in games),
       "%d行全已就位" % len(games))
    ups = get_windows_updates()
    ck("系统更新包枚举", isinstance(ups, list) and len(ups) > 0, "%d个" % len(ups))
    comps = get_system_components()
    ck("系统组件枚举", isinstance(comps, list) and len(comps) > 0, "%d个" % len(comps))

    fans = get_fan_sensors()
    ck("风扇采集结构", sorted(fans.keys()) == sorted(["CPU风扇", "水泵", "机箱风扇"]), str(fans))
    ck("风扇值类型", all(v is None or (isinstance(v, int) and v > 0) for v in fans.values()),
       "全None(主板不暴露)或有RPM值")

    u = get_user_and_uptime()
    ck("当前霸霸", len(u["当前霸霸"]) > 0, u["当前霸霸"])
    ck("开机时长", "天" in u["已运行"], u["已运行"])
    inst = get_os_install_time()
    ck("系统安装时间", re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", inst) is not None, inst)
    gdrv = get_gpu_driver_date()
    ck("显卡驱动日期", re.match(r"^\d{4}-\d{2}-\d{2}$", gdrv) is not None, gdrv)

    pub = []

    def cap(ip):
        pub.append(ip)

    fetch_public_ip(cap)
    for _ in range(200):
        if pub:
            break
        time.sleep(0.05)
    ck("公网IP查询", bool(pub and pub[0]), pub[0] if pub else "超时")

    ok = sum(1 for _, c, _ in checks if c)
    total = len(checks)
    print("=" * 56)
    for name, cond, detail in checks:
        print("[%s] %-14s %s" % ("PASS" if cond else "FAIL", name, detail))
    print("=" * 56)
    print("冒烟结果：%d/%d 通过" % (ok, total))
    return ok == total


def main():
    argv = sys.argv[1:]
    if "--apply-update" in argv:
        i = argv.index("--apply-update")
        target = argv[i + 1] if len(argv) > i + 1 else ""
        if target:
            replace_self_and_restart(target)
            return
    if "--smoke" in sys.argv:
        # GBK 控制台下中文输出防 UnicodeEncodeError
        try:
            sys.stdout.reconfigure(encoding="cp936", errors="replace")
        except Exception:
            pass
        sys.exit(0 if run_smoke() else 1)
    App().mainloop()


if __name__ == "__main__":
    main()
