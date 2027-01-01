# 用原理图开始，让模型在已有铜线上继续工作

> 本页记录旧版 MCP 入口，需使用 `--legacy`。当前默认流程见 [R71 原生工程指南](../layoutcraft-agent/P8-decision.md)。

[返回首页](../README.md) · [查看一次实际续布与调长](stm32-usb.md)

## 1. 选择入口

| 目标 | 入口 | 对已有工作的处理 |
| --- | --- | --- |
| 纯内核或通用模型 API | `python3 -B -m layoutcraft design` | 新任务，支持内核基线对照 |
| Claude Code 中的 DeepSeek 独立设计 | `python3 -B -m layoutcraft.review_run --legacy` | 从原理图创建独立作业目录 |
| 电路分析、选版和自主返工 | 同一入口加 [`--engineering`](engineering.md) | 从新原理图会话开始，在同一会话内比较与回退 |
| 从部分布线继续 | 同一入口加 `--strict-continuation` 和 `--checkpoint` | 复制已封存历史，仅从指定分支继续，禁用整板布线工具 |
| 给已交付板局部调长 | 再加 `--post-review` 和 `--tune-spec` | 锁定交付板、端点与可改网络，仅允许原生调长 |

本页命令均在 `layoutcraft-agent` 目录执行。环境依赖见[首页](../README.md#本地运行)。复核过的组合为 macOS、Python 3.13、KiCad 10.0.8、MCP Python SDK 1.28.1 和 Claude Code 2.1.112。其他环境需要自行验证兼容性。

## 2. 准备一个独立设计任务

使用本机已有的 Claude Code，确保 `claude` 位于 PATH 中。启动器读取本地 `~/.claude/settings.json` 的 `env`。它需要以下设置。

| 名称 | 要求 |
| --- | --- |
| `ANTHROPIC_BASE_URL` | `https://api.deepseek.com/anthropic` |
| `ANTHROPIC_MODEL` | 以 `deepseek-` 开头的可用模型名，本案例为 `deepseek-flash` |
| `ANTHROPIC_AUTH_TOKEN` 或 `ANTHROPIC_API_KEY` | 工程模式下须在本地 Claude 设置的 `env` 中配置其中一项。基础模式缺省时可读取进程环境变量 `DEEPSEEK_API_KEY` |

仅在拥有相应数据授权时运行。模型会收到器件、封装、网表、约束、几何与评审上下文，可能产生 API 费用。不要把凭证写入命令行目标、原理图、仓库或输出报告。运行目录可能包含设计副本、路径和模型会话，建议保存在仓库外。

此入口只复制指定原理图，优先使用能独立打开的单页 KiCad 原理图和已安装的标准封装。多页工程、自定义相对库路径和依赖项目目录的资料需先核对。指定的输出目录必须尚不存在。

```sh
export BOARD="/path/to/your-board.kicad_sch"
export WORK="$HOME/LayoutCraft-runs"
python3 -B -m layoutcraft.review_run --legacy "$BOARD" "$WORK/review-01" --seconds 1200
```

模型自行提出机电方案、元件位姿和走线策略。框架提供文字化观测、确定性计算和独立验证。默认项目约束包括 MCU 本体投影内禁过孔铜环，晶振与 MCU 同面且振荡线不换层。适用器件的识别依据见 [mcu_rules.py](../layoutcraft-agent/layoutcraft/mcu_rules.py)。这些是本框架的设计约束，使用前应确认符合目标项目。

| 在输出目录查看 | 用途 |
| --- | --- |
| `jobs/<编号>/request.json` 和 `result.json` | 模型的动作、父作业、实际状态与失败信息 |
| `jobs/<编号>/seal.json` | 复用历史前校验快照 |
| `evidence/` | 宿主、工具调用与运行证据，保留在本地 |
| `selection.json` 和 `delivery/` | 模型明确交付后生成，分别记录选版与可编辑文件 |

先看选版状态及作业对应的验证报告。模型进程退出、找到部分路径或完成预检，都不足以认定交付成功。未经明确授权，请勿启用 `--authorized-continuation`。有条件版本标为 `CONDITIONAL`，不能作为严格调长的起点。

## 3. 从失败点继续

若一次严格运行结束时还未交付，查找具备 `partial_map` 且状态为 `SEARCH_FAILED` 或 `TIMEOUT` 的封存作业。将示例中的编号替换为自己的编号，保持原理图和模型相同。

```sh
PARTIAL_JOB=11
python3 -B -m layoutcraft.review_run --legacy "$BOARD" "$WORK/review-02" \
  --strict-continuation "$WORK/review-01" --checkpoint "$PARTIAL_JOB" --seconds 900
```

模型可以用 `retrospective` 查看反复失败的线索，借助 `plane_access` 核对平面网焊盘，再用 `move_group` 或 `rearrange` 提出整组移动与成员微调。通过 `resume` 的预览确定哪些铜线会失效，必要时显式释放网络。每个新分支保留父作业，便于比较、回退和复验。冲突计数只能用作排查线索。

## 4. 在已有成品上调长

当前适配器面向本框架已封存的同模型严格交付。需要完整运行历史和未经修改的文件，单个外部 PCB 文件无法直接作为起点。当前续接器还要求历史中至少有一项失败、超时或搜索失败的作业。第一次就成功且没有失败记录的历史不符合此入口条件。

原生调长依赖 macOS 的图形会话、可用的辅助功能权限和标准安装路径下的 KiCad 10 PCB 编辑器。仅在工作副本中启动独立进程。生成器以选中的直线区间为基线，铜线形状由 KiCad 的“更新所有调整规则”动作生成。随后重新填铜并从文件复量。若窗口状态不匹配、没有实际补长或越出允许范围，该候选会被拦截。

准备一份本地 JSON 规格。以下为结构示例，必须将哈希、网络名和引脚换成自己的实际值。`board` 对应 `selection.json` 的 `board_sha256`，`nets` 仅列入允许编辑的非平面网络。每一对端点必须在同一信号网上。若中间经过保护器件，按器件两侧分别提供端点对，程序将各段投影长度相加。

```json
{
  "board": "<board_sha256>",
  "nets": ["/D_MINUS", "/D_PLUS"],
  "paths": {
    "A": {"minus": [["J1.A7", "U1.2"]], "plus": [["J1.A6", "U1.3"]]},
    "B": {"minus": [["J1.B7", "U1.2"]], "plus": [["J1.B6", "U1.3"]]}
  }
}
```

将规格保存到 `$WORK/ports.json`，将下方编号换成已交付作业号。

```sh
SELECTED_JOB=87
python3 -B -m layoutcraft.review_run --legacy "$BOARD" "$WORK/tune-01" \
  --strict-continuation "$WORK/review-02" --checkpoint "$SELECTED_JOB" \
  --post-review --tune-spec "$WORK/ports.json" --seconds 480
```

`tuning_view` 提供当前作业的线段编号、几何和分插向路径长度。模型通过 `tune_native` 决定区间、方向、目标补长、幅度和间距。只允许修改指定区间及其允许的绕线范围。新作业必须重新查询线段编号。评审时核对实际补长、图案状态、线距、各方向端点长度和参考地铜。DRC 通过不能证明调长目标达到或阻抗合格。

## 实现位置

[宿主与任务模式](../layoutcraft-agent/layoutcraft/review_run.py) · [MCP 工具](../layoutcraft-agent/layoutcraft/review_mcp.py) · [作业与交付](../layoutcraft-agent/layoutcraft/review_session.py) · [铜线复用](../layoutcraft-agent/layoutcraft/review_repair.py) · [原生编辑器](../layoutcraft-agent/layoutcraft/review_kicad_editor.py) · [局部调长验收](../layoutcraft-agent/layoutcraft/review_tuning.py)
