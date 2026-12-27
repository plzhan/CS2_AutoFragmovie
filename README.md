# CS2 高光自动剪辑器 (`CS2_AutoFragmovie`)

零 AI 介入、由确定性规则与空间数据驱动的 **Counter-Strike 2** 多视角高光集锦自动录制与剪辑桌面端软件。导入一场 Demo 即可自动识别 **3杀 / 4杀 / 5杀 (3K+)** 高光时刻，联动 **HLAE (`AfxHookSource2`)** 与 **FFmpeg** 全自动完成多视角内录、运镜、鼓点踩点与成片压制。

## 核心特性

- **三平台 Demo 全兼容与版本预检**
  - 支持 **Steam 官方匹配（官匹）**、**5E对战平台**、**完美世界竞技平台** 录像文件，直接读取 `.dem`、`.zip`、`.gz`、`.dem.gz`、`.bz2`。
  - 自动读取 Demo 文件头协议版本并与本地 CS2 `steam.inf` 客户端版本比对，旧协议录像在启动前即发出提示与分支切换指引。
- **3K+ 高光自动筛选与灵活导出**
  - 自动剔除热身与拼刀局，按 SteamID64 聚合统计，识别全场或指定回合的全部 **3杀 / 4杀 / 5杀 (ACE)** 片段及 `1vN` 残局信息。
  - 支持 **分视频独立导出**、**合并为一条总合集 MP4** 或 **同时输出**。
- **零 AI 多视角战术导演引擎 (`core/strategy_engine.py`)**
  - **主视角连杀**：按时间簇保留完整击杀信息叠层。
  - **敌方第一视角穿插**：基于视线夹角、距离、先手伤害等数学条件自动筛选正面对枪/反杀镜头。
  - **3D 运镜与转场策略**：开场 3D 跟拍/环绕拉入第一人称；多杀内部使用 **闪白 / 动态模糊** 随机衔接以保持节奏紧凑；不同多杀片段之间支持基于全图行走轨迹图的 **「移步换境」** 3D 走廊穿梭过渡。
  - **爆头子弹时间慢放与战术 HUD**：自动生成动态 `libass` 角标、击杀横幅与低血量残局氛围。
- **HLAE 原生全屏 4:3 拉伸录制与环境保护 (`core/hlae_runner.py`)**
  - 默认读取用户 Steam 账号的 `cs2_video.txt`，支持 **原生独占全屏 4:3 拉伸录制**（与实战观感一致），结束后按字节自动还原用户原有的显示与 `.vcfg` 配置。
  - 通过 `AdvancedfxCVar` 在 C++ 引擎内存级锁定 `cl_demo_predict=0`、`cl_spectator_predict=0`（修复完美平台 Demo 下 TrueView 导致第一视角朝向归零的问题）以及 `sv_grenade_trajectory_prac_pipreview=false`（消除 5E Demo 左下角道具落点画中画），并隐藏回放控制栏与性能浮层。
  - 全程使用 Win32 内存进程快照与 `CREATE_NO_WINDOW` 启动子进程，避免黑框闪烁。
- **多音源并发搜歌、后台试听与自动踩点 (`core/music_search.py` / `core/audio_engine.py`)**
  - 并发检索国内高速直连音源 + Hearthis.at + Audius，支持无弹窗 Windows 原生 `winmm.dll` 后台秒开试听与下载至本地 `music_library/`。
  - 内置高潮副歌能量包络分析与鼓点检测，自动对齐击杀/爆头帧与音乐重拍；同时提供内置 808 战歌与残局心跳音效方案。
- **单盘隔离与缓存配额管理 (`core/config.py`)**
  - 临时文件、解压缓存、录制分片与成片输出统一收口于软件所在目录（默认锁定 `E:\CS2_AutoFragmovie` 下的 `5 GB` 配额），合成结束后自动清理中间素材。

## 目录结构

```text
CS2_AutoFragmovie/
├── app.py                         # 桌面端启动入口（强制 E 盘临时目录隔离）
├── 启动_CS2高光自动剪辑器.vbs      # Windows 静默无黑框启动脚本
├── requirements.txt               # Python 依赖清单
├── core/
│   ├── config.py                  # 路径发现、CS2 视频配置读取/备份、磁盘配额管理
│   ├── demo_analyzer.py           # Demo 解压解析、3K+ 高光提取、版本预检、行走轨迹图
│   ├── strategy_engine.py         # 多视角镜头规划、3D 移步换境、随机内切转场与慢放策略
│   ├── hlae_runner.py             # HLAE JS 状态机生成、CVar 内存锁与全自动批量录制
│   ├── video_composer.py          # FFmpeg 剪辑拼接、转场合成、动态 libass HUD 压制
│   ├── audio_engine.py            # 外部音乐鼓点分析、副歌定位与多轨混音
│   ├── music_search.py            # 多音源并发搜歌、后台试听与本地下载
│   └── map_data.py                # 常见地图中文名、点位 callout 与残局机位数据
├── ui/
│   ├── main_window.py             # CustomTkinter 深色战术风桌面界面
│   └── assets/cs2_bg.jpg          # CS2 战术背景视觉素材
└── tools/
    └── hlae/                      # 便携版 HLAE（不随仓库提交，需自行放入）
```

## 快速开始

### 1. 环境准备

- **操作系统**：Windows 10 / 11（64 位）
- **Python**：3.10+（推荐 3.11）
- **游戏客户端**：已安装 Steam 及 Counter-Strike 2

安装 Python 依赖：

```bash
pip install -r requirements.txt
```

### 2. 配置便携版 HLAE

本仓库不包含第三方二进制文件，请前往 [advancedfx/advancedfx Releases](https://github.com/advancedfx/advancedfx/releases) 下载最新版 **HLAE** 便携包，解压至项目目录：

```text
CS2_AutoFragmovie/tools/hlae/
├── HLAE.exe
└── x64/AfxHookSource2.dll
```

### 3. 启动软件

```bash
python app.py
```

或在 Windows 上直接双击 `启动_CS2高光自动剪辑器.vbs` 静默启动（若 Python 路径不同，请先编辑该 `.vbs` 文件中的 `pythonw.exe` 路径）。

### 4. 使用流程

1. 确保 CS2 客户端处于**关闭**状态，Steam 客户端已在后台登录。
2. 选择 **官匹 / 5E / 完美** Demo 文件（或点击「载入最新对局」）。
3. 在左侧高光列表中勾选需要剪辑的 `3K / 4K / 5K` 回合。
4. 在右侧选择导出模式（独立分片 / 合并总合集 / 同时输出）、画幅与帧率、多视角策略以及背景音乐（内置或联网搜歌下载）。
5. 点击「开始全屏拉伸内录与剪辑」，等待 HLAE 自动拉起 CS2 完成录制并导出成片。

## 注意事项

- 录制旧版 CS2 协议的 Demo 时（如跨大版本更新前的录像），需在 **Steam 库 → 右键 Counter-Strike 2 → 属性 → 测试版 (Betas)** 中切换对应的旧版回放兼容分支。
- 本仓库 `.gitignore` 已排除 `cache/`、`outputs/`、`music_library/`、`settings.json`、`tools/hlae/` 以及所有 `.dem` / `.mp4` / `.mp3` / `.wav` 文件，避免提交大体积录像与本地私有配置。
