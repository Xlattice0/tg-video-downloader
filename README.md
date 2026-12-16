<div align="center">
  <img src="app-icon-256.png" alt="TG视频下载 Logo" width="104" height="104" />
  <h1>TG视频下载 · TGVideoDownloader v2.0</h1>
  <p><strong>旗舰级 Windows Telegram 高速原画视频下载工具</strong></p>
  <p>
    基于官方 MTProto 用户 API（PySide6 Fluent 界面 × Telethon 512KB 分片并发引擎）<br />
    即使频道开启了「限制保存内容（Restrict Saving Content）」，只要当前账号有权观看，即可高速拉取无损原画文件。
  </p>
  <p>
    <img src="https://img.shields.io/badge/Version-2.0.2-0E7AE6?style=flat-square" alt="Version 2.0.2" />
    <img src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D4?style=flat-square" alt="Platform Windows" />
    <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/UI-PySide6%20Fluent-00B294?style=flat-square" alt="PySide6 Fluent" />
    <img src="https://img.shields.io/badge/License-MIT%20Open%20Source-10B981?style=flat-square" alt="License MIT" />
  </p>
</div>

> **紧急停用公告（请暂时停止使用本软件，等待修复版发布）**
> 近期反馈：部分版本（含 `v2.0.1`）在登录账号时可能触发 Telegram 服务端会话风控，导致账号所有已登录设备被强制踢下线。
> 我们已立即下架 `v2.0.1` 安装包，正在紧急修复并验证 `v2.0.2` 安全版本。在修复版正式发布前，**请所有用户暂时停止登录或使用本软件**，以免影响正常账号会话。

---

## 界面预览（Screenshots）

### 1. 智能链接直达工作室
支持粘贴混排分享文本、拖拽浏览器链接或 `.txt` 批量清单，实时解析去重并生成交互式胶囊标签，底部实时速览最近传输进度。
![链接直达下载](docs/screenshots/links-studio.png)

### 2. 影院级对话画廊与跨频道多选
支持 16:9 高清封面画廊与紧凑列表双视图，支持关键词搜索、按大小/时长筛选、Shift 区间连选，以及**切换频道永久保留的跨频道「已选清单」**。
![对话浏览画廊](docs/screenshots/chats-gallery.png)

### 3. 传输遥测仪表盘
1Hz 实时带宽波形图、环形进度指示器、多连接并发状态监控，支持全局限速、失败重下、一键播放与删除任务及本地文件。
![传输与遥测中心](docs/screenshots/downloads-telemetry.png)

### 4. 控制中心、代理测速与本地云更新
内置常用代理端口一键探测与延迟测速、可视化文件命名模板构建器，以及**应用内云更新**（新版本发布后直接在软件内下载并原地升级，无需手动去 GitHub 找包）。
![设置与控制中心](docs/screenshots/settings-control.png)

---

## v2.0 核心特性一览

- **全面重构的 PySide6 Fluent 视觉与 120Hz 交互**：
  - 支持 Windows 11 原生云母（Mica）质感与浅色 / 深色无闪烁热切换。
  - 自研 120Hz 柔和三次缓出滚轮平滑器与 120Hz 丝滑蓝色导航定位条，告别卡顿。
  - 全新设计的高清标准 Windows DIB+PNG 矢量应用图标与 HiDPI 字体抗锯齿渲染。
- **高性能 512KB 分片断点续传引擎**：
  - 单文件按 512KB 切片多连接并发拉取，配合 `cryptg` C 扩展加速解密。
  - `.part` + `.part.json` 块级进度持久化，随时暂停、退出或重启软件均从断点接续。
  - 下载前自动预检目标磁盘剩余空间；网络闪断指数退避重试、FileReference 过期自动刷新、Telegram `FloodWait` 智能排队等待。
- **免填 API 直接扫码登录 + 多账号完全隔离**：
  - 默认内置多套官方开源客户端公开凭据（Telegram Desktop / Android / macOS，可在登录窗口或设置页一键切换），也支持随时填入个人 `my.telegram.org` 自定义凭据。
  - 首选**手机 Telegram 扫码登录**（30 秒倒计时 + 手动即时刷新），同时保留手机号验证码与 2FA 云密码登录。
  - 支持多账号同时保存与一键切换，切换时严格隔离会话队列、对话缓存与跨频道已选状态。
  - 首次启动自动平滑迁移 v1.x（`%LOCALAPPDATA%\TGVideoDownloader\data`）中的 API 凭据、代理配置与账号会话。
- **开箱即用的云更新系统**：
  - 支持**自动复用软件内 SOCKS5 / HTTP 代理**连接 GitHub Releases。
  - 安装版拉取 `Setup.exe` 后静默原地安装并自动拉起新版；便携版拉取 `Portable.zip` 后保留 `data/`、`downloads/` 与 `portable.dat` 自动覆盖重启。

---

## 下载与安装使用

你可以从 [Releases 页面](https://github.com/Xlattice0/tg-video-downloader/releases/latest) 直接下载编译好的可执行程序（**推荐普通用户使用**），也可以拉取源码自行运行与定制：

| 分发版本 | 适用人群 | 特点说明 |
| :--- | :--- | :--- |
| **`TGVideoDownloader-Setup-2.0.2.exe`**（推荐） | 绝大多数 Windows 用户 | 标准中文安装向导，**支持自定义选择安装目录**、创建桌面快捷方式，云更新体验最佳 |
| **`TGVideoDownloader-Portable-2.0.2.zip`** | 免安装 / U 盘 / 移动硬盘用户 | 解压即可双击运行，所有配置与会话保存在程序目录旁，同样支持云更新自动覆盖重启 |
| **源码运行（`启动.bat`）** | 开发者 / 极客用户 | 方便自由修改源码、二次开发与运行自动化测试 |

### 首次使用 3 步上手
1. 前往 [my.telegram.org](https://my.telegram.org/apps) 申请你自己的 `api_id` 与 `api_hash`（纯本地保存，不与公共客户端共用，避免风控）。
2. 若处于需要代理的网络环境，打开顶部右上角状态胶囊或进入「设置 → 网络代理与连通测速」，点击 **一键探测本机代理** 并保存。
3. 填入 `api_id` / `api_hash` 后，使用手机 Telegram（设置 → 设备 → 连接桌面设备）扫码秒登，即可开始浏览与下载视频。

> **安全提醒**：软件数据目录 `data/`（尤其是 `accounts/*.session` 与 `config_v2.json`）包含您的 Telegram 登录态与个人配置，请妥善保管，**切勿将 `data/` 目录上传网络或分享给他人**。

---

## 源码开发、测试与打包

### 1. 源码运行
- 确保已安装 Python 3.10+（推荐 Python 3.12 ~ 3.14），直接双击仓库根目录 **`启动.bat`**（首次运行会自动创建 `.venv` 并安装依赖）。
- 或在终端手动运行：

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python run.py
```

### 2. 运行全量单元测试与 UI 集成测试
```powershell
.venv\Scripts\pytest -v
```

### 3. 本地打包 Windows 便携版与安装版
- **构建目录版与便携压缩包**（输出至 `dist\TGVideoDownloader\` 与 `dist\TGVideoDownloader-Portable-2.0.2.zip`）：
  ```powershell
  .\build_windows.bat
  ```
- **构建 Windows 安装包**（自动调用 PyInstaller + Inno Setup 6，输出 `dist\TGVideoDownloader-Setup-2.0.2.exe`）：
  ```powershell
  .\build_installer.bat
  ```

---

## 贡献者与致谢（Contributors）

本项目由人类开发者与 AI 工程智能体协同共创完成：

- **[@Xlattice0](https://github.com/Xlattice0)** — 项目发起人、核心需求设计、真机测试验收与项目维护者
- **Antigravity · [Google Gemini](https://github.com/apps/gemini-code-assist)** — v2.0.0 全面架构重构、PySide6 Fluent 旗舰界面与 120Hz 交互工程、512KB 分片断点续传引擎、本地云更新系统、标准图标重构及自动化测试编写
- **[@claude](https://github.com/claude) (Anthropic)** — 技术方案研讨、代码质量审查与细节协作打磨

---

## 开源精神与许可协议

本项目采用 **[MIT License](LICENSE)** 开源发布。

**秉持纯粹的开源精神**：无论个人学习、日常使用还是二次开发，**任何人都可以自由使用、下载、研究、修改并分发本项目的全部源码与衍生版本**。如果你觉得这个工具帮到了你，欢迎点亮右上角的 ⭐ Star，也欢迎提交 Issue 或 Pull Request 一起把它做得更好！
