# NF PC++

Windows 系统信息工具箱（Python 3.12 + tkinter，Nuitka onefile 打包）。

## 功能

- **系统实时信息与曲线**：OS 概要、CPU（每核占用 / 温度 / 风扇）、内存、磁盘分区、显卡实时参数与波动曲线、显示器、主板 BIOS
- **网络信息**：内网 IPv4、公网 IP、全部网卡（可启用 / 禁用）、网络邻居、打印机与扫描仪
- **安装软件**：已安装软件（大小 / 卸载 / 残留扫描）、常用游戏组件体检
- **系统组件**：Windows 更新 KB 清单（可回滚）、系统组件信息
- 51 款皮肤，支持整体换肤与自定义配色

## 自动更新（v2.0.2 起）

更新源为 GitHub Releases 的最新正式版本：

- 程序启动后静默检查，发现新版本自动后台下载；下载完成后询问是否立即重启安装
- 顶栏提供「检查更新」手动入口
- 更新包下载到 `%LOCALAPPDATA%\NFPCPlusUpdater`，由批处理在进程退出后覆盖原 EXE 并重新启动
- 发布资产固定别名：`NF-PC-Plus-Portable.exe`（ASCII 名，避免中文资产名被 GitHub 规范化）
- 源码调试运行（`python NF PC++vX.Y.Z.py`）不会触发更新检查

## 本地构建

```powershell
python .temp\build_nuitka.py 2.0.2
```

产物：`NF PC++v2.0.2.exe`（Nuitka onefile，图标与二维码内置）。

## 发版

```powershell
$env:GH_TOKEN="<GitHub Token，需 repo 权限>"
python .temp\publish_github.py repo
python .temp\publish_github.py push 2.0.4
python .temp\publish_github.py release 2.0.4
```

## 版本

- v2.0.2：资源路径修复 + GitHub 自动更新接入
- v2.0.3：自动更新链路实测版本
- v2.0.4：自替换 + 更新完成弹窗 + 权限询问 + 多开互斥，自动更新正式版
