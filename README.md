# LayoutCraft

**面向大语言模型的 KiCad PCB 布局布线框架**　·　R71 研究版

从一张已验收的原理图开始，模型直接编辑 KiCad 工程。它可以试摆第二套核心布局，在不同方案间借鉴局部设计，也可以发现调整损害了另一模块，恢复到更合适的版本。框架保留每次选择的依据，布线内核在独立副本上求解。

[快速运行](#本地运行) · [R71 设计与选稿](layoutcraft-agent/P8-decision.md) · [联合重布](layoutcraft-agent/layoutcraft/unified/resistive/eco/) · [历史工程模式](docs/engineering.md) · [扩展模块](layoutcraft-agent/module-guides/README.md) · [续布与调长](docs/review.md) · [STM32 USB 实例](docs/stm32-usb.md) · [布线算法研究](research/joint-routing-loss/) · [TPS63070 看图复盘](docs/tps63070-review/)

## R71 如何处理一次返工

电机驱动器旁边增加两个功率地过孔，可能改善回流，也可能挤窄相线铜皮。设计者需要同时看这两条路径，判断具体工况下哪一项更重要。

| 环节 | 模型做什么 | 程序负责什么 |
| --- | --- | --- |
| 读图 | 说明器件、接口各针和不同电容服务的对象 | 核对原理图端点、多焊盘和遗漏的返回段 |
| 重排 | 改变核心器件关系，比较其他功能为此付出的代价 | 保存各稿，区分真实重排与单纯改线 |
| 布线 | 自定保护对象，可按实板提出局部几何走法 | 提供 FreeRouting 初布、自研增量补线和受约束的双层联合重布 |
| 选稿 | 先看整板找反例，再决定保留、试做、恢复或暂停 | 将历史疑点与本次变化分开，缺证时集中补答，恢复前后核实版本 |

[查看设计流程、可用命令和验证范围](layoutcraft-agent/P8-decision.md) · [查看固定布局对照的结果与局限](layoutcraft-agent/P8-decision.md#已验证到哪一步)

## 同一张原理图，排针为什么摆在这里？

[TPS63070 升降压板图文复盘](docs/tps63070-review/) 收录七份主对照和两份极简提示样本。对齐顶层、背面与内层后，能看出原评审漏掉的取舍。排针在下方的 B1，输入线却在背面绕远。排针靠左的 B3，输出有整片内层铜面。文中保留了人工质疑、复核后的修正，以及同板返工实际改变的部分。

## 初期研究成果 · 多网联合布线

**两条各自合法的走线，同时落下会不会堵死第三条网？** LayoutCraft 的[联合损害算法](research/joint-routing-loss/)在固定候选集合中估计一次换路会让多少条其他网络失去同时接通的机会。设计模型可以据此决定是否再找一条路线，或退回布局阶段。

研究目录提供 [C++ 三网示例](research/joint-routing-loss/native/README.md)、[Python 穷举验证](research/joint-routing-loss/README.md)、[数学推导](research/joint-routing-loss/theory.md)和[实验结果与限制](research/joint-routing-loss/results.md)。这个原型独立运行，现有 Agent 的默认布线流程保持不变。

## 早期工程模式与模块指导

- **先判断电路需要保护什么**。模型按功能分组，记录关键引脚、供电和回流路径。遇到陌生芯片时，可以用 [模块分析 Skill](layoutcraft-agent/.agents/skills/layoutcraft-module/SKILL.md) 查阅原厂资料，把依据和设计注意事项留在本次工程中。
- **改动前预测，改动后复量**。模型可以跨模块调整器件，比较候选的供电压降、采样干扰风险、端子进线空间与原有设计目标。发现副作用时，可以沿用先前的合格版本。
- **分开看布通和工程验收**。工程模式支持六维评分、同一模型的独立复审和可选的局部 ngspice 仿真。报告单列失败项、待核实项和证据覆盖率。

## 保留的设计能力

- **评审驱动**。模型查看文字化空间网表、分层字符地图、堵塞焊盘和连接证据，决定下一步如何修改。程序负责几何计算、执行和独立读回。
- **模块重排与器件微调**。同一次提案可以移动整个功能组，再调整组内个别器件。续布前可以预览受影响的网络。
- **可回溯的局部修复**。从已有作业派生分支，保留未受影响的铜线，比较修复前后的连接和供电路径，选定可继续编辑的 KiCad 文件。
- **KiCad 原生调长**。在单独的复审模式下，仅开放指定网络的单线调长，按实际端点复量两种插向。此模式不提供整板重布工具。

### 一次实际调长

![同一尺度下 USB 顶层铜线调长前后对照](docs/stm32-usb-tuning.png)

在这个已布通的 STM32 USB 案例中，DeepSeek 选择了两处局部调长，只有一条网络的走线几何变化。两种插向中较大的长度差由 3.894 mm 降至 2.030 mm，另一插向的长度差由 0.193 mm 增至 1.671 mm。两个图案都没有补足目标长度。[案例记录](docs/stm32-usb.md)列出了实际补长、线距变化和未验证项。

## 工作流程

| 阶段 | 模型与工具的分工 | 代码入口 |
| --- | --- | --- |
| 电路理解 | 解析引脚和网络，识别功能组、关键信号和供电关系 | [project](layoutcraft-agent/layoutcraft/project.py) · [circuits](layoutcraft-agent/layoutcraft/circuits.py) |
| 方案与布局 | 评估板框、叠层和机械约束，通过文本空间网表检查候选 | [engineering](layoutcraft-agent/layoutcraft/engineering.py) · [views](layoutcraft-agent/layoutcraft/views.py) |
| 模块调整 | 选择模块、移动器件、尝试旋转和局部重排 | [chief](layoutcraft-agent/layoutcraft/chief.py) · [modules](layoutcraft-agent/layoutcraft/modules.py) |
| 布线与返工 | 执行搜索，保留可复用的铜线，处理局部冲突 | [router](layoutcraft-agent/layoutcraft/router.py) · [incremental](layoutcraft-agent/layoutcraft/incremental.py) |
| 评审与续布 | 记录分支、检查失败现场、保护未变铜线、评审后交付 | [review_session](layoutcraft-agent/layoutcraft/review_session.py) · [review_repair](layoutcraft-agent/layoutcraft/review_repair.py) |
| 原生调长 | 限制调长区域、调用 PCB 编辑器、复量实际端点路径 | [review_tuning](layoutcraft-agent/layoutcraft/review_tuning.py) · [review_paths](layoutcraft-agent/layoutcraft/review_paths.py) |
| 验收 | 对比候选、复核关键网络和电气几何指标，检查 KiCad 成品 | [challenge](layoutcraft-agent/layoutcraft/challenge.py) · [verify](layoutcraft-agent/layoutcraft/verify.py) |

规则库包含 150 条规则记录，覆盖布线几何、回流、供电以及制造约束等。部分项目需要人工确认。详见[规则目录](layoutcraft-rules/corpus/rules.txt)、[适用范围](layoutcraft-rules/docs/policy.md)和[来源](layoutcraft-rules/corpus/sources.json)。

## 本地运行

保留 `layoutcraft-agent` 与 `layoutcraft-rules` 的同级目录关系。发布检查使用 Python 3.13 和 KiCad 10。完整设计需要 KiCad CLI、可导入 `pcbnew` 的 KiCad Python、匹配的封装库及项目依赖。可以使用 C++17 编译器加速波前搜索。

从仓库根目录进入已准备好的 Python 环境，执行以下命令。

```sh
python3 -m pip install numpy scipy 'shapely>=2,<3' pymupdf 'mcp>=1.28,<2'
cd layoutcraft-agent
python3 -B -m layoutcraft design --help
python3 -B -m layoutcraft.review_run --help
python3 -B -m unittest discover -v
```

如果 KiCad 位于非默认目录，请按实际安装设置 `KICAD_CLI`、`KICAD_PYTHON` 和 `KICAD_FOOTPRINT_DIR`。默认路径见 [project.py](layoutcraft-agent/layoutcraft/project.py)。

### 原生 KiCad 整板设计

默认入口需要 macOS、KiCad 10、Claude Code 和已配置的 DeepSeek 服务。开始前阅读[设计材料与模型配置](layoutcraft-agent/P8-decision.md#运行前)。模型会接收工程内容，调用可能产生费用。请使用获准的原理图和全新输出目录。

```sh
export BOARD="/path/to/your-board.kicad_sch"
python3 -B -m layoutcraft.review_run "$BOARD" "$HOME/LayoutCraft-runs/project-01" \
  --objective "填写实际工况、机械边界和硬性要求"
```

检查输出中的 `input.kicad_pcb`、`project.json` 和 `end.json`。有工作稿不保证设计者成功选稿，也不代表整板可以生产。使用旧版 MCP 的 [工程模式](docs/engineering.md) 或 [续布与调长](docs/review.md) 时，命令需显式带 `--legacy`。

### 通用 API 单模型设计

将 `BOARD` 指向自己的 KiCad 原理图，保持项目子页和自定义封装可用。使用兼容 Chat Completions 的服务时，设置下列环境变量。

| 变量 | 用途 |
| --- | --- |
| `LAYOUTCRAFT_A_BASE_URL` | API 根地址，程序会追加 `/chat/completions` |
| `LAYOUTCRAFT_A_MODEL` | 服务端模型名 |
| `LAYOUTCRAFT_A_FAMILY` | 模型系列标识 |
| `LAYOUTCRAFT_A_KEY` | 需要认证时在本机注入 |

```sh
python3 -B -m layoutcraft design "$BOARD" \
  --adaptive --driver api --no-b --datasheets off \
  --seconds 720 --calls 14 --tool-budget 16 --reviews 0 \
  --optimize-rounds 2 --out runs/model-01
```

`api` 模式会向所选服务发送任务上下文，可能含电路信息。使用受限设计前先核对数据授权。宿主程序可用 `--driver stdio` 逐行接收 JSON 请求，并为每次请求返回一行 JSON。接口见 [models.py](layoutcraft-agent/layoutcraft/models.py)。

### 纯内核对照

使用相同的输入和预算，以独立的输出目录运行。

```sh
python3 -B -m layoutcraft design "$BOARD" \
  --adaptive --driver rules --no-b --datasheets off \
  --seconds 720 --calls 14 --tool-budget 16 --reviews 0 \
  --optimize-rounds 2 --out runs/kernel-01
```

每次运行使用新目录。查看输出目录中的 `manifest.json`，当状态为 `DELIVERED` 时，可运行 `python3 -B -m layoutcraft verify runs/model-01` 复验对应的模型设计。失败时检查原因、约束和缺失的封装资料。

## 发布范围与验证边界

本次公开 R71 框架源码、自研布线内核、配套规则和可独立运行的离线测试。测试板工程、模型会话、运行目录、私有工艺文件、凭证和第三方可执行程序均不随包提供。内核文档中的实验路径代表调用者自己的输入。

公开包在本地通过 347 项离线测试。R71 的整板模型运行尚未完成，当前没有选稿成功率、Token 降幅或稳定交付的验证结果。历史固定布局实验与本版从原理图开始的任务范围不同。电气估算仍需结合实物、热和动态测试复核。

[第一阶段快照](https://github.com/Dannn2007/LayoutCraft/tree/6d0369137cad0cc1aac43ed480488b29a3ebdea4) · [第四阶段快照](https://github.com/Dannn2007/LayoutCraft/tree/5f7025821c9e58d33d4ae68901d20f4a62be16a3)
