# CS2 高光自动剪辑器 (CS2 AutoFragmovie Studio)

> **零 AI 介入 · 纯确定性几何与事件驱动 · 官匹 / 5E / 完美三平台通吃的多视角电影级 CS2 集锦桌面端生产系统**

---

## 🎬 平台使用教程与实机全自动成片展示（55秒速览）

> 下方视频完整展示了 **CS2 高光自动剪辑器** 的 **三步极速上手操作流程**、**实机全自动导出的《炙热沙城 II (Dust2)》多杀合集效果**（含 **退身位 180° 第三人称环绕入眼**、**主/敌双视角穿插 + 内部随机闪白与动态模糊急甩**、**跨多杀全图 3D 移步换境** 与 **手枪局 1v3 五杀全爆头 ACE**）以及 **开源获取方式**：

<p align="center">
  <a href="docs/CS2_AutoFragmovie_tutorial_showcase.mp4">
    <img src="docs/showcase_preview.gif" width="100%" alt="CS2 AutoFragmovie 平台使用教程与实机效果预览（点击观看 1080p60 完整有声视频）" />
  </a>
</p>

<p align="center">
  <a href="https://github.com/plzhan/CS2_AutoFragmovie/releases/latest"><b>📦 下载 Windows 免安装绿色便携版 EXE（GitHub Releases 最新版 · 含 HLAE 解压即用）</b></a>
</p>

<p align="center">
  <a href="docs/CS2_AutoFragmovie_tutorial_showcase.mp4"><b>▶️ 点击观看 / 下载 1080p 60FPS《平台使用教程与实机效果展示》有声全片（仓库直达 · 55秒）</b></a>
  &nbsp;&nbsp;|&nbsp;&nbsp;
  <a href="https://github.com/plzhan/CS2_AutoFragmovie/releases/tag/v1.0.0"><b>💎 下载高码率原画版教程与成品视频（GitHub Release v1.0.0）</b></a>
</p>

---

## 一、项目定位与设计理念

**CS2 高光自动剪辑器** 是一款专为《Counter-Strike 2》打造的本地化、零 AI 大模型依赖的自动化高光剪辑桌面软件（纯规则、空间几何寻路与音频信号处理驱动）。

只需导入一场 **Steam 官方匹配**、**5E 对战平台** 或 **完美世界竞技平台** 的比赛 Demo 文件（支持 `.dem` / `.zip` / `.gz` / `.dem.gz` / `.bz2`），软件即可在 **3~5 秒内** 解析整场三维坐标流与交火数据，自动筛选出全局或指定回合的 **三杀 (3K) / 四杀 (4K) / 五杀 (5K ACE)**，并无人值守地拉起便携版 **HLAE + CS2 引擎** 完成多机位内录、鼓点踩点、转场合成与战术 HUD 包装，直接输出职业赛事级 Fragmovie 成片。

* **任意磁盘便携部署 & 本地缓存自闭环**：支持克隆或解压至**任意盘符与路径**开箱即用；所有运行时临时解压、内录分镜、音乐素材库与成片输出默认均收敛在项目目录内（默认工作区配额监控 `8.0 GB`，支持自定义成品输出目录、全流程子任务实时进度条/耗时显示与任务结束自动清理缓存，不污染系统临时目录）。
* **首次启动 Demo 路径确认向导**：首次打开软件会自动弹出 **「⚙ Demo 录像与 CS2 路径配置向导」**，引导用户明确指定自己的 **常用 Demo 目录 / Steam 官匹 / 5E / 完美平台录像目录**（亦支持一键扫描常见默认目录供参考核对），后续随时可通过主界面顶部 `⚙ 路径设置` 修改。
* **全程静默无黑框闪烁**：底层采用 Win32 `CreateToolhelp32Snapshot` 内存进程快照与 `CREATE_NO_WINDOW` 隐藏管道通信，双击 `启动_CS2高光自动剪辑器.vbs` 即可纯净启动。

---

## 二、核心镜头语言与自动化导演策略

### 1. 开场第三人称「退身位 120° 高低抛物弧线环绕 ➔ 无缝切入第一视角」
* **退开一个完整身位**：默认保持约 `115~120 Source 2 单位`（约 3 米）的舒适第三人称全身跟拍距离，结合整场玩家足迹空间探测自动挑选开阔侧作为环绕方向，杜绝贴脸穿模与卡墙。
* **120° 高低立体弧线入眼**：由正侧前方 `±60°` 英雄位起步，平滑环绕 **120°** 至正后方，同时在垂直高度上随机走 **「高位俯冲下弧 (`+54u ➔ 0u`)」** 或 **「低位掠升上弧 (`-28u ➔ 0u`)」** 三维螺旋推进至主角双眼，零滞后平滑融入第一人称开火视角。

### 2. 多杀内部「随机闪白 + 动态模糊急甩」快节奏剪辑
* **单段多杀内部不插入慢速巡游**：在单次 3 杀 / 4 杀 / 5 杀内部，绝不启动移步换境打断连杀爽感，保持紧凑凌厉的枪战节奏。
* **智能穿插敌方第一视角（Enemy POV）**：通过三维视线夹角（`Aim Error <= 52°`）、交火距离、烟雾/致盲判定以及「敌方先手造成伤害反被秒杀」等纯数学判据，自动筛选最具压迫感的敌方视角穿插其中。
* **随机分配内部转场**：多杀内部的每次切镜均由随机策略池（带防三连重复均衡约束）动态分配：
  * **高能闪白 (`fadewhite`)**：经典 CS 集锦曝光冲击闪切；
  * **水平动态模糊 (`hblur`)**：高速横向运动模糊过渡；
  * **左/右方向动模急甩 (`whip_blur_left` / `whip_blur_right`)**：方向甩镜叠加时域 `boxblur` 动态模糊爆发。

### 3. 跨多杀「前置时间一镜到底移步换境」与终章「高空拉升凝视 + 纯黑淡出」
* **跨多杀单机位一镜到底 (`CAM_BRIDGE_ORBIT`)**：仅在多杀与多杀切换时触发。上一段多杀结束后**立即切至目标回合行动前时间轴**（此时下一段多杀主角已鲜活出现在地图上跑动），镜头沿全图可行走 3D 导航走廊 (`MapWalkedNavGraph`) 穿梭飞抵运动中的主角，并在**同一连续镜头内零切镜 $C^2$ 平滑汇入 120° 高低弧线环绕**直达第一视角，彻底消除“先移步再闪切进固定环绕动画”的割裂感。
* **终章拉远升空凝视目标 + 纯黑屏淡出 (`CAM_OUTRO_PULLBACK`)**：在全片最后一个杀敌结束后，自动探测开阔天际方向将镜头向远（`~250u`）、向高处（`~155u`）平滑拉升，同时镜头始终锁定凝视下方主角，并在高空俯瞰中优雅淡出至纯黑屏收尾。

---

## 三、引擎级深度调优与三平台兼容

| 技术特性 | 实现机制 |
| :--- | :--- |
| **原生独占全屏 4:3 拉伸录制** | 自动读取玩家 Steam 当前账号 `cs2_video.txt`（如 `1280×960 @ 240Hz 4:3`），以独占全屏硬件拉伸模式流畅 `60 FPS` 录制（支持慢动作时域帧插值补帧 + `scene=8.2` 狙击开镜黑边防残影），默认输出 `1920×1080` 满屏 4:3 实战拉伸观感，录制结束后**按字节 100% 还原**玩家原游戏配置。 |
| **完美平台 TrueView 视角归零修复** | 完美天梯 GOTV Demo 不含客户端 `CUserCmd` 序号，会触发 CS2 新版 `TrueView` 预测将第一视角朝向强制归零锁死正东方向。本系统通过 HLAE `AdvancedfxCVar` 在 `playdemo` 载入前从 C++ 内存中将 `cl_demo_predict`、`cl_spectator_predict` 强制锁死为 `0`，完美恢复真实准星轨迹。 |
| **彻底屏蔽道具左下角画中画与回放条** | 每帧在渲染前通过 C++ 内存锁死 `sv_grenade_trajectory_prac_pipreview = false`（免疫 5E/完美服务器录像指令覆盖），并通过 `mirv_panorama` 原生隐藏 `CSGOHudDemoPlayback` 与性能面板，无需裁剪画面、无黑边。 |
| **官匹 / 旧版 Demo 协议自动预检** | 自动比对 Demo 头部 `patch_version` 与本地 CS2 `steam.inf` 客户端版本号，提前预警跨大版本协议不兼容并给出 Steam 测试版分支切换指引。 |

---

## 四、三源并发极速配乐检索、无弹窗试听与鼓点自动对齐

1. **三源并发极速搜歌 (`~0.35s - 0.95s`)**：
   * **⚡ 国内极速音源**：直连国内高速 CDN（自动绕过本地海外代理开销，过滤 VIP 受限曲目），覆盖海量中文/俄系 Phonk、高燃踩点战歌、摇滚与电音；
   * **🌍 Hearthis.at API v2** + **🎵 Audius Open API**：全球免版权电音与独立音乐并发补充。
2. **原生 `winmm.dll` 秒开后台试听 (`~0.12s`)**：无需弹出额外音乐播放器界面，选中曲目点击 `▶ 试听选中曲目` 即可毫秒级缓冲并在后台播放试听，点击 `⬇ 下载到本地并设为BGM` 永久存入项目内 `music_library/` 素材库。
3. **自动高潮识别与爆头踩点混音**：
   * 对外部音乐进行双频段（低频底鼓 `35~170Hz` + 中高频军鼓瞬态 `1.2~6kHz`）光谱通量包络分析，自动定位全曲能量最高的副歌段落（Drop）作为起点；
   * 微调分镜前导时长将爆头击杀帧对齐至音乐重拍，叠加枪声侧链闪避（Sidechain Ducking）、808 重低音震击、1vN 残局低血量心跳声以及移步换境破风音效。

---

## 五、环境部署与快速上手指南（Windows 10 / 11）

### 方式 A：免安装绿色便携版 EXE（推荐 · 解压即用）
无需安装 Python、Conda 或手动配置 FFmpeg 与 HLAE：
1. 前往 [**GitHub Releases 最新版**](https://github.com/plzhan/CS2_AutoFragmovie/releases/latest) 下载 **`CS2_AutoFragmovie_v1.1.0_Portable_Win64.zip`**（约 151 MB），解压至任意磁盘目录（保持文件夹完整，请勿单独拖出 `.exe`）；
2. 确保 Steam 已登录且 CS2 当前未在运行，直接双击运行 **`CS2高光自动剪辑器.exe`**；
3. 在首次启动弹出的 **「⚙ Demo 录像与 CS2 路径配置向导」** 中指定你的 Demo 目录与 CS2 根目录即可开箱使用。

---

### 方式 B：Python 源码运行与自行打包 EXE

#### 1. 安装 Python 依赖
克隆本仓库至任意磁盘目录后，建议使用 Python `3.10 ~ 3.12`（可使用虚拟环境 `.venv` 或 Conda）：

```bash
git clone https://github.com/plzhan/CS2_AutoFragmovie.git
cd CS2_AutoFragmovie
pip install -r requirements.txt
```

> 如需自行重新编译绿色便携版 `.exe` 与 `.zip` 发布包，安装 `pip install pyinstaller` 后执行 `python build_exe.py`，成品将自动输出至 `release/` 目录。

#### 2. 放置便携版 HLAE 组件
1. 前往 [HLAE 官方 Releases](https://github.com/advancedfx/advancedfx/releases) 下载最新便携包（如 `hlae_2_194_0.zip`），解压至项目目录下的 `tools/hlae/`（确保存在 `tools/hlae/HLAE.exe` 与 `tools/hlae/x64/AfxHookSource2.dll`）。
2. **无需手动配置 FFmpeg**：软件在启动录制时会自动将 `imageio-ffmpeg` 内置的编码器路径绑定至 `tools/hlae/ffmpeg/ffmpeg.ini`，解压即用。

#### 3. 启动软件并确认 Demo 路径
1. 确保 Steam 客户端已登录且 CS2 当前未在运行，双击 **`启动_CS2高光自动剪辑器.vbs`**（或执行 `python app.py`）。
2. **首次启动时会自动弹出「⚙ Demo 录像与 CS2 路径配置向导」**：
   * **个人常用 Demo 目录（推荐）**：指定你集中存放下载好的 `.dem` / `.zip` 录像的文件夹；
   * **Steam 官匹录像目录**：一般为 `...\Counter-Strike Global Offensive\game\csgo\replays`；
   * **5E 对战平台 Demo 目录**：可在 5E 客户端「设置 ➔ 录像管理」查看，或 `%APPDATA%\5E对战平台\demo`；
   * **完美世界竞技平台 Demo 目录**：可在完美平台「设置 ➔ 录像路径」查看，或 `%APPDATA%\Wmpvp\demo`；
   * 也可点击向导左下角 **「🔍 自动扫描本机常见默认路径填入」** 后核对并保存。
3. **选择录像与导出**：通过顶部 `常用目录 / 官匹目录 / 5E目录 / 完美目录 / 选择文件` 载入录像 ➔ 勾选 3杀/4杀/5杀片段 ➔ 挑选或联网试听下载 BGM ➔ 点击右下角 **「🎬 开始全屏拉伸内录与剪辑」** 即可自动输出成片至 `outputs/`（或你指定的任意输出文件夹）。

---

## 六、项目目录结构

```text
CS2_AutoFragmovie/
├── 启动_CS2高光自动剪辑器.vbs     # 源码模式自适应无黑框静默启动入口（自动识别 .venv / Conda / 系统 Python）
├── build_exe.py                  # 一键编译免安装绿色便携版 EXE 与 Release ZIP 打包脚本
├── app.py                        # 程序主入口（兼容源码启动与 PyInstaller 独立 EXE 运行）
├── requirements.txt              # Python 运行环境依赖清单
├── README.md                     # 项目架构、部署与使用说明文档
├── core/
│   ├── config.py                 # 自适应根目录、Steam/CS2路径发现、Demo路径持久化与8GB配额监控
│   ├── demo_analyzer.py          # 三平台Demo解析、3K/4K/5K提取、全图3D足迹导航图与180°环绕安全探测
│   ├── strategy_engine.py        # 180°环绕入眼、多杀内部随机闪白/动模衔接、跨多杀3D移步换境导演规划
│   ├── hlae_runner.py            # HLAE+CS2全屏拉伸批量内录调度与C++ ConVar内存锁状态机
│   ├── music_search.py           # 国内CDN+Hearthis+Audius三源并发极速搜歌、MCI后台试听与本地下载
│   ├── audio_engine.py           # 鼓点检测、副歌定位、侧链闪避与808/心跳/破风音效合成
│   ├── video_composer.py         # 时域补帧慢放、随机转场压制、跨多杀连贯合集与实时子任务进度流
│   └── map_data.py               # CS2主流比赛地图三维报点区域（Callouts）与高空机位库
├── ui/
│   ├── main_window.py            # CustomTkinter CS2战术界面与首次启动 Demo 路径配置向导
│   └── assets/
│       └── cs2_bg.jpg            # 定制 CS2 战术枪械/CT干员线稿背景底图
├── tools/
│   └── hlae/                     # 便携版 HLAE 引擎与 FFmpeg 编码管道配置
├── music_library/                # 联网下载保存的本地永久 BGM 音乐素材库
├── outputs/                      # 默认成片导出目录（支持自定义至任意磁盘）
└── cache/                        # 运行时解压、内录分镜与试听临时缓存（成片后自动回收）
```
