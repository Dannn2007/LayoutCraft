# LayoutCraft

**第一阶段 · v0.32**　面向大语言模型的 KiCad PCB 布局布线框架。

LayoutCraft 以已核对的原理图、封装映射和设计约束为输入。模型负责判断电路功能、提出布局方案、选择需要重排的模块和网络。程序执行几何计算、布线、读回和复核。目标是交付工程师可以继续编辑和验证的 KiCad PCB。

## 工作流程

| 阶段 | 模型与工具的分工 | 代码入口 |
| --- | --- | --- |
| 电路理解 | 解析引脚和网络，识别功能组、关键信号和供电关系 | [project](layoutcraft-agent/layoutcraft/project.py) · [circuits](layoutcraft-agent/layoutcraft/circuits.py) |
| 方案与布局 | 评估板框、叠层和机械约束，通过文本空间网表检查候选 | [engineering](layoutcraft-agent/layoutcraft/engineering.py) · [views](layoutcraft-agent/layoutcraft/views.py) |
| 模块调整 | 选择模块、移动器件、尝试旋转和局部重排 | [chief](layoutcraft-agent/layoutcraft/chief.py) · [modules](layoutcraft-agent/layoutcraft/modules.py) |
| 布线与返工 | 执行搜索，保留可复用的铜线，处理局部冲突 | [router](layoutcraft-agent/layoutcraft/router.py) · [incremental](layoutcraft-agent/layoutcraft/incremental.py) |
| 验收 | 对比候选、复核关键网络和电气几何指标，检查 KiCad 成品 | [challenge](layoutcraft-agent/layoutcraft/challenge.py) · [verify](layoutcraft-agent/layoutcraft/verify.py) |

规则库包含 150 条规则记录，覆盖布线几何、回流、供电以及制造约束等。部分项目需要人工确认。详见[规则目录](layoutcraft-rules/corpus/rules.txt)、[适用范围](layoutcraft-rules/docs/policy.md)和[来源](layoutcraft-rules/corpus/sources.json)。

## 本地运行

保留 `layoutcraft-agent` 与 `layoutcraft-rules` 的同级目录关系。发布检查使用 Python 3.13 和 KiCad 10。完整设计需要 KiCad CLI、可导入 `pcbnew` 的 KiCad Python、匹配的封装库及项目依赖。可以使用 C++17 编译器加速波前搜索。

从仓库根目录进入已准备好的 Python 环境，执行以下命令。

```sh
python3 -m pip install numpy scipy 'shapely>=2,<3' pymupdf
cd layoutcraft-agent
python3 -B -m layoutcraft design --help
python3 -B -m unittest discover -v
```

如果 KiCad 位于非默认目录，请按实际安装设置 `KICAD_CLI`、`KICAD_PYTHON` 和 `KICAD_FOOTPRINT_DIR`。默认路径见 [project.py](layoutcraft-agent/layoutcraft/project.py)。

### 单模型设计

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

此快照保留第一阶段 v0.32 的模型接口、执行器、规则库和一组独立的合成测试。历史板级案例、原始设计文件、模型密钥、运行日志和后续阶段的工具均未随附。规则说明中的历史样板用于交代来源。

发布检查覆盖命令行入口与 46 项合成测试。真实项目仍需逐板做原理图一致性、设计规则、机械配合和电气实测。软件检查通过不能证明实物的信号完整性、温升或可靠性。
