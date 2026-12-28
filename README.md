<div align="center">

# 弈连 · Yilian Gomoku

**Windows 五子棋后台无感连线引擎与东方美学复盘工作台**

后台静默截屏与落子 · 世界冠军级 Rapfi NNUE 对接 · 智能圆环抗遮挡识别 · Lizzie 胜率曲线与棋谱导出

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078D6?style=flat-square&logo=windows&logoColor=white)](#快速上手5-步体验全自动连线)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#快速上手5-步体验全自动连线)
[![Protocol](https://img.shields.io/badge/Protocol-Gomocup-8B5A2B?style=flat-square)](#外接世界冠军级引擎rapfi--yixin)
[![License](https://img.shields.io/badge/License-MIT-2E7D32?style=flat-square)](LICENSE)

[实机预览](#实机效果预览) · [核心亮点](#核心亮点一览) · [快速上手](#快速上手5-步体验全自动连线) · [Rapfi 指南](#外接世界冠军级引擎rapfi--yixin) · [目录结构](#完整目录结构) · [微信适配贴士](#微信小游戏与实战平台适配贴士) · [合规声明](#合规与免责声明)

</div>

---

> **平台说明**：本项目专为 **Windows 10 / 11** 深度打造（基于 Win32 `PrintWindow`、`PostMessage`、`SetProcessDPIAware` 与鼠标穿透透明窗口），**仅面向 Windows 平台发布与维护**。

---

## 实机效果预览

内置三套东方器物美学主题（**宣纸浅色 / 青瓷宋韵 / 墨砚深色**），支持顶栏一键丝滑切换与配置持久化；并配备 **340×196 迷你置顶悬浮条模式**，挂在屏幕角落即可随时掌握胜率与推荐落点。

| 宣纸浅色 · Paper（主工作台） | 青瓷宋韵 · Celadon（胜率曲线复盘） | 墨砚深色 · Ink（夜间专注模式） |
| :---: | :---: | :---: |
| ![宣纸浅色主题](docs/screenshots/theme_paper.png) | ![青瓷宋韵主题](docs/screenshots/theme_celadon.png) | ![墨砚深色主题](docs/screenshots/theme_ink.png) |
| 温润宣纸底色配暖调榧木盘面，日间清晰通透 | 天青素瓷质感配 Lizzie 胜率折线图，点击直达复盘 | 胡桃墨砚深色工作台，低眩光持久对局不累眼 |

---

## 核心亮点一览

- **后台无感连线（PrintWindow + PostMessage）**
  - 标定棋盘后自动绑定所属顶层窗口句柄并记录相对偏移，拖动目标窗口自动跟随。
  - 开启**后台无感模式**后通过 `PrintWindow` 静默截取盘面、`PostMessage` 发送点击消息——**不抢占鼠标与键盘焦点、部分遮挡不断线**，边看视频或聊天边让引擎稳定运行。
- **世界冠军级 Rapfi NNUE 对接 + 开箱即用内置 AI**
  - 完整实现标准 **Gomocup 协议**（`START / INFO / BOARD...DONE / END`），每步同步完整盘面，天然抗漏帧与悔棋；无缝挂接 **Rapfi**、**Yixin（弈心）** 等顶级引擎，并附带 `tools/download_rapfi_helper.py` 自动探测本机 CPU 指令集（AVX2 / AVX-512）与下载指引。
  - 内置 AI（`core/builtin_ai.py`）集成 **8 重对称 15×15 开局定式库**、**VCF 连续冲四杀棋搜索**、双活三/活四必杀必防与 Alpha-Beta 置换表，零外接依赖也能毫秒开局、稳健应战。
- **象棋级智能圆环视觉识别（`smart`）**
  - 采用外环采样 + 自适应背景估计 + 亮度/饱和度/外缘对比度三重判定，**免疫腾讯欢乐五子棋大红十字、落子红点/高光与对局结算弹窗遮挡**。
  - 同步提供**透视调试视图**（实时叠加识别圆环）、**亮度阈值模式（`luma`，支持一键自动校准）**与**三色吸管采样模式（`color`）**，轻松通吃各类棋盘皮肤。
- **开局自动识别先手黑 / 后手白（支持头像棋标 0 延迟）**
  - 执棋设为**自动**时，可标定我方头像旁的黑白棋子图标实现 **0 延迟瞬时判色**；未设置棋标时也可在空盘自动观察对手首手落子动态切边。
- **Lizzie 风格实时胜率条与走势图**
  - `core/eval_parser.py` 统一解析 Rapfi `Eval` / `±M` 必杀步数与内置引擎评分，实时换算为黑方视角胜率与中文局势评语（如 `黑 +M3`、`黑优 +4.8`）。
  - 棋盘左侧紧贴嵌入垂直黑白胜率条（`WinrateBar`），右侧**复盘**页提供交互式胜率折线走势图（`WinrateChart`），点击折线任意位置直接跳至该手复盘。
- **手数复盘回放与 SGF / 高清 PNG 棋谱导出**
  - 自动追踪完整落子序号并在对局结束或重开时归档 JSON 到 `records/`；棋盘底栏支持 `|<` / `<` / `>` / `>|` 任意步数回放与棋子手数编号开关。
  - 一键导出标准五子棋 **SGF 棋谱**（`GM[4]SZ[15]`）或带手数编号、A–O/15–1 坐标与胜负底栏的 **高清 PNG 棋谱图**。
- **屏幕穿透提示圈 · 拟人化节奏 · 多平台预设 · 迷你悬浮条**
  - **辅助模式屏幕穿透红圈**（`ui/hint_overlay.py`）：基于 Win32 `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`，直接在目标棋盘推荐交叉点悬浮朱砂准星环，鼠标完全穿透、绝不抢焦点。
  - **拟人化节奏**：可选开启落子前随机自然停顿与 ±2px 像素微抖动。
  - **多平台配置预设**（`core/profiles.py`）：内置「微信小程序·欢乐五子棋」「本地测试棋盘」模板，支持保存与一键切换个人场景配置。
  - **内置本地模拟测试棋盘**（`test_board.py`）：含原木黄（`wood`）/ 护眼墨绿（`green`）/ 暗黑（`dark`）三皮肤与内置陪练对手，本地零风险跑通全流程。

---

## 完整目录结构

```text
gomoku_connector/
├── main.py                         # Windows DPI 感知入口（支持 --test-board 切换测试盘）
├── test_board.py                   # 本地多皮肤模拟测试棋盘（支持 --skin / --opponent）
├── build_exe.py                    # Windows 独立免安装 .exe 封装与 .ico 图标生成脚本
├── start.bat                       # Windows 一键启动主连线器（自动检测 Python 与依赖）
├── start_test_board.bat            # Windows 一键启动本地模拟测试棋盘
├── requirements.txt                # Python 第三方依赖清单
├── LICENSE                         # MIT 开源许可证
├── README.md                       # 项目文档
├── .gitignore                      # Git 忽略规则（排除引擎二进制、打包产物、个人配置与日志）
├── .github/
│   └── workflows/
│       └── ci.yml                  # GitHub Actions Windows 严格自动化测试流水线
├── assets/
│   └── yilian.ico                  # 应用窗口与独立 .exe 专属棋子图标
├── core/                           # 核心引擎、视觉与分析模块
│   ├── paths.py                    # 源码态 / PyInstaller 单文件 .exe 态统一路径解析
│   ├── config.py                   # 配置数据模型与向后兼容的 config.json 读写
│   ├── engine_base.py              # 棋盘常量、引擎抽象基类与五连胜负检测
│   ├── opening_book.py             # 15×15 开局定式库（8 重对称归一化匹配）
│   ├── builtin_ai.py               # 内置 AI（开局库 + VCF 杀棋 + Alpha-Beta 搜索）
│   ├── gomocup_engine.py           # 标准 Gomocup 协议外接引擎驱动（Rapfi / Yixin）
│   ├── eval_parser.py              # Rapfi / 内置引擎胜率与必杀步数统一解析器
│   ├── game_record.py              # 对局手数记录、复盘回放与 SGF / 高清 PNG 导出
│   ├── profiles.py                 # 多平台配置预设管理（防路径穿越安全存储）
│   ├── vision.py                   # 智能圆环 (smart) / luma / color 识别与防抖、透视标注
│   ├── window_binder.py            # Win32 窗口句柄绑定、PrintWindow 截屏与 PostMessage 落子
│   ├── auto_detect.py              # OpenCV 自动棋盘网格推断与亮度阈值校准
│   ├── hotkeys.py                  # 全局后台热键管理（F8 / F9 / F10）
│   └── controller.py               # 连线主控状态机（自动判色、遮挡恢复、拟人节奏、棋谱归档）
├── ui/                             # 东方美学桌面图形界面
│   ├── theme.py                    # 三套东方美学主题体系（Paper / Celadon / Ink）
│   ├── widgets.py                  # 自绘现代控件、WinrateBar 胜率条与 WinrateChart 走势图
│   ├── board_canvas.py             # 仿真榧木棋盘画布（手数编号、复盘角标、推荐落点）
│   ├── overlay.py                  # Snipaste 级全屏标定层、三色吸管与棋标取点层
│   ├── hint_overlay.py             # Win32 鼠标穿透透明悬浮准星提示圈
│   └── app.py                      # 旗舰工作台主窗口与迷你悬浮条模式（GomokuConnectorApp）
├── tools/                          # 实用辅助脚本
│   └── download_rapfi_helper.py    # Rapfi 本地检查、CPU 指令集探测与下载指引助手
├── docs/
│   └── screenshots/                # 三主题高清展示截图（随仓库版本管理）
│       ├── theme_paper.png
│       ├── theme_celadon.png
│       └── theme_ink.png
└── tests/                          # 自动化测试套件
    ├── test_core.py                # 引擎、协议、视觉、胜率解析、棋谱与控制器单元测试
    └── test_integration.py         # AI 战术、热键、三主题 UI、无裁切与文档一致性集成测试
```

> **运行时/打包自动生成的本地目录与文件（已纳入 `.gitignore`，不会污染仓库）**：
> `engines/`（外接引擎与 NNUE 权重）、`config.json`（本机标定与偏好）、`records/`（自动归档对局 JSON）、`profiles/*.json`（个人导出预设）、`connector.log`（运行日志）、`build/`、`dist/`、`release_dist/`、`*.spec`（独立 `.exe` 构建产物）。

---

## 快速上手（5 步体验全自动连线）

> **运行方式二选一**（专为 **Windows 10 / 11 x64** 打造）：
> - **方式 A · 免安装独立 `.exe`（推荐普通用户）**：前往 GitHub **Releases** 页面下载 `YilianGomoku-v3.0.0-win64.zip`，解压后双击 **`YilianGomoku.exe`** 即可直接运行，无需安装 Python！配置、棋谱与外接引擎目录均保存在 `.exe` 同级文件夹中，便携不丢数据。
> - **方式 B · 源码运行（推荐开发者）**：需 Windows 10 / 11（64 位）与 Python 3.10+（兼容 3.9+，安装时请勾选 **Add Python to PATH**），克隆仓库后双击 `start.bat` 或终端运行 `python main.py`。

### 第 1 步：启动本地模拟测试棋盘
- **独立 `.exe` 用户**：打开 `YilianGomoku.exe` 后直接点击驾驶舱中的**「测试盘」**按钮（或在终端运行 `YilianGomoku.exe --test-board`）。
- **源码用户**：双击根目录的 **`start_test_board.bat`**，或在终端执行：

```powershell
python test_board.py
```

也支持直接测试不同棋盘皮肤与自动陪练对手：

```powershell
python test_board.py --skin green
python test_board.py --skin dark --opponent white
```

在测试棋盘顶部开启**内置陪练对手**（例如陪练执白，让连线器执黑或自动判色）。

### 第 2 步：启动「弈连」主工作台
- **独立 `.exe` 用户**：直接双击 **`YilianGomoku.exe`**。
- **源码用户**：双击 **`start.bat`**（或终端运行 `python main.py`），脚本会自动检测本机 Python 环境并在缺少 `requirements.txt` 依赖时提示一键安装（支持自动回退清华镜像源）。

### 第 3 步：全屏标定棋盘交叉点
1. 点击驾驶舱中的**「标定棋盘」**进入全屏半透明标定层。
2. 第 1 次点击目标棋盘**最左上角交叉点 (A15)**，拖动鼠标核对 15×15 绿色网格与真实盘线重合后，第 2 次点击**最右下角交叉点 (O1)**（按 `ESC` 可随时取消）。
3. 标定完成后会自动尝试绑定目标窗口句柄，支持拖动窗口跟随与后台无感截屏。

### 第 4 步：单次预览扫描确认识别准确
点击**「单次扫描」**（或按 **`F8`**）：
- 核对左侧仿真棋盘显示的黑白子数与盘面是否一致，也可切到**透视视图**直观查看每个交叉点的识别圆环。
- 默认**智能圆环模式（`smart`）**已覆盖绝大多数棋盘；遇到极端深色或特效盘面时，可在**视觉**页切换为**吸管采样（`color`）**或调整参数。

### 第 5 步：选择执棋与模式，一键开始连线
1. 选择执棋方（**自动 / 执黑 / 执白**）与工作模式（**自动落子 `auto`** 或 **辅助提示 `assist`**）。
2. 按需开启**后台无感**（不抢鼠标）或**双击确认**（微信小程序推荐）。
3. 点击**「开始连线」**（或按 **`F9`**），即可欣赏实时胜率变化与全自动对局；对局结束后可直接在盘底拖动回放或一键导出 SGF / 高清棋图。

---

## 外接世界冠军级引擎（Rapfi / Yixin）

内置 AI 已满足日常娱乐与本地演练；若追求世界计算机五子棋锦标赛冠军级棋力与精准 `±M` 必杀分析，推荐接入开源 NNUE 引擎 **Rapfi**。

### 1. 运行内置 Rapfi 配置助手
在项目根目录执行：

```powershell
python tools/download_rapfi_helper.py --init-dir
```

助手会自动创建 `engines/` 目录、检测本机 CPU 指令集（AVX2 / AVX-512）并列出推荐的 Windows x64 Release 附件；若本地网络无法直连 GitHub，可加上 `--offline` 参数离线查看配置指引：

```powershell
python tools/download_rapfi_helper.py --offline --init-dir
```

### 2. 下载并放置引擎与权重文件
1. 前往官方仓库下载匹配本机 CPU 的 Windows x64 构建及配套 NNUE 权重：
   - Rapfi 引擎发布页：<https://github.com/dhbloo/rapfi/releases>
   - Rapfi NNUE 权重仓库：<https://github.com/dhbloo/rapfi-networks>
2. 将 **`.exe`、`config.toml` 与对应神经网络权重（`.bin.lz4` / `.bin`）放在同一目录**下：

```text
engines/
└── rapfi/
    ├── pbrain-rapfi-windows-x64-avx2.exe
    ├── config.toml
    └── mix9s_nnue.bin.lz4          # 以 config.toml 中实际配置的文件名为准
```

> **提示**：`core/gomocup_engine.py` 启动外接引擎时会自动将工作目录切换至 `.exe` 所在目录，因此 `config.toml` 与权重文件必须与 `.exe` 同处一个文件夹内。

### 3. 在工作台或配置文件中启用
- **工作台配置（推荐）**：切换到右侧**「引擎」**页 → 选择 **Gomocup 外接** → 浏览选中 `engines/rapfi/pbrain-*.exe` → 设置思考时间（建议 `1200`–`3000` ms）与对局规则 → 保存配置。
- **手动配置 `config.json` 示例**：
  ```json
  "engine": {
    "engine_type": "gomocup",
    "gomocup_path": "engines/rapfi/pbrain-rapfi-windows-x64-avx2.exe",
    "think_time_ms": 1500,
    "builtin_depth": 4,
    "rule": 0
  }
  ```

### 4. 规则参数（`rule`）速查
| 数值 | 规则名称 | 适用场景 |
| :---: | :--- | :--- |
| `0` | 无禁手自由规则（Freestyle） | 微信小游戏、QQ 五子棋、多数休闲平台（**默认**） |
| `1` | 标准五子棋（Standard，长连不胜） | 严格恰好五连判胜的对局平台 |
| `4` | Renju 禁手规则 | 专业竞技平台（黑棋三三、四四、长连禁手） |

---

## 微信小游戏与实战平台适配贴士

### 视觉识别模式对比
| 模式 | 原理 | 适用场景 |
| :--- | :--- | :--- |
| **智能圆环（`smart` · 推荐）** | 棋子外环多点采样 + 自适应底色估计 + 遮挡检测 | 腾讯欢乐五子棋、带红点/十字准星/高光与结算弹窗的实战平台 |
| **亮度阈值（`luma`）** | 交叉点中心平均灰度对比，支持一键自动校准 | 经典原木/浅色棋盘（如测试盘 `wood`） |
| **吸管采样（`color`）** | 采集黑子/白子/空盘参考 RGB，按欧氏距离归类 | 护眼绿（`green`）、暗黑（`dark`）及彩色特效盘面 |

### 微信小程序（欢乐五子棋等）最佳实践
- **双击确认落子**：微信小程序常需“先点预选、再点确认”，请保持驾驶舱**双击确认**开启（默认间隔 `0.20s`）。
- **后台无感模式**：开启后通过 `PrintWindow` + `PostMessage` 工作，微信窗口被部分遮挡仍可稳定连线，**唯一要求是不要将目标窗口最小化**。
- **0 延迟自动判色**：执棋切至**自动**后，点击下方**「取棋标」**点一下自己头像旁的黑白小棋标，开局瞬间即可确定己方颜色。
- **辅助模式不接管鼠标**：若希望纯手动落子仅看 AI 建议，将模式切为**辅助提示（`assist`）**并在**视觉**页打开**「屏幕悬浮提示圈」**，AI 推荐点会以鼠标穿透红圈直接浮在微信棋盘上。
- **权限隔离提示**：若目标游戏以管理员身份运行导致无法自动点击或拦截热键，请右键**以管理员身份运行 `start.bat`**。

### 全局热键与紧急停止
| 快捷键 / 操作 | 功能说明 |
| :--- | :--- |
| **`F8`** | 单次预览扫描，立即刷新左侧盘面便于标定与排错 |
| **`F9`** | 开始 / 停止连线 |
| **`F10`** | 快速切换 **自动落子（`auto`）** / **辅助提示（`assist`）** 模式 |
| **鼠标快速移至屏幕左上角 `(0, 0)`** | **PyAutoGUI 紧急急停（`FAILSAFE`）**：立即中断自动点击并安全停止连线 |

---

## 开发者验证与自动化测试

项目已配置 GitHub Actions Windows CI，本地可执行完整测试套件（含核心单元测试、AI 战术、UI 无裁切与文档一致性校验）：

```powershell
python -m unittest discover -s tests -v
```

发布前严格零警告验证：

```powershell
python -W error -m unittest discover -s tests -v
```

自行封装 Windows 独立免安装 `.exe` 与便携发布包（生成 `dist/YilianGomoku.exe` 与 `release_dist/YilianGomoku-v3.0.0-win64.zip`）：

```powershell
python build_exe.py
```

---

## 常见问题排查（FAQ）

1. **提示“棋盘被遮挡或出现弹窗” / “盘面异常”？**
   - 当识别到结算弹窗、大面积界面覆盖或黑白子差异常时，程序会自动暂停落子避免误点；弹窗关闭后会自动恢复。若持续误报，请按 `F8` 并切到**透视视图**检查网格是否对齐。
2. **外接 Rapfi 启动报错或提前退出？**
   - 请确认 `.exe` 同目录下存在配套权重文件与 `config.toml`；若老款 CPU 不支持 AVX-512 / AVX2，请改用 `sse` 或 `generic` 构建版本。
3. **点击“迷你”后想恢复完整工作台？**
   - 点击悬浮条上的**「展开工作台」**按钮即可立即还原，退出程序时也会自动恢复标准窗口并保存配置。

---

## 合规与免责声明

1. 本项目以 [MIT License](LICENSE) 开源，仅用于 **Windows 计算机视觉、桌面 GUI 工程化、博弈树搜索算法与标准 Gomocup 协议通信** 的技术学习、研究与个人单机复盘演练（如配合内置 `test_board.py` 模拟棋盘）。
2. **严禁**将本项目用于任何违反第三方平台服务条款（ToS）、在线排位作弊或破坏其他玩家公平对局体验的行为。
3. 使用本软件及外接第三方开源引擎所产生的一切后果与合规责任均由使用者自行承担；Rapfi、Yixin 等第三方引擎的版权与许可协议归其原作者所有。
