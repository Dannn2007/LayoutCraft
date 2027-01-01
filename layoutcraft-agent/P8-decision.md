# R71 原生 KiCad 工程指南

[项目首页](../README.md) · [会话入口](layoutcraft/review_native.py) · [选稿流程](layoutcraft/review_native_flow.py) · [双层布线内核](layoutcraft/unified/resistive/)

LayoutCraft 把工程判断交给设计模型。程序提供独立工作目录、真实板稿、布线求解、证据读回和恢复。设计者可以直接编辑 PCB，重排已完成的模块，也可以质疑工具给出的建议。

## 运行前

在 macOS 上准备 KiCad 10、配套封装库、Python 3.13 和 PATH 中的 `claude`。保留 `layoutcraft-agent` 与 `layoutcraft-rules` 两个同级目录。先按[本地运行](../README.md#本地运行)安装 Python 依赖。原生工作流使用 macOS 的 `sandbox-exec` 和 KiCad.app 的 Python 环境。独立求解器还需要 C++17 编译器及支持 `milp` 的 SciPy。

默认原生入口的[模型配置读取逻辑](layoutcraft/review_run.py)使用本机 `~/.claude/settings.json` 中的 `env`。将 `ANTHROPIC_BASE_URL` 设为 `https://api.deepseek.com/anthropic`，`ANTHROPIC_MODEL` 使用可用的 DeepSeek 模型，例如 `deepseek-flash`。认证读取 `ANTHROPIC_AUTH_TOKEN` 或 `ANTHROPIC_API_KEY`，也可从本机环境变量 `DEEPSEEK_API_KEY` 读取。请勿提交任何凭证。

运行前确认有权将电路、技术资料和派生内容发给模型服务。设计会话可执行原生工具和脚本，服务调用可能产生费用。工程目录与会话日志包含设计信息，应留在仓库之外。

## 从原理图开始

以下命令在 `layoutcraft-agent` 下执行。保存原理图所需的子页。使用自定义封装时，加上 `--lib ./Parts.pretty`，多个库可重复指定。可用 `--rules-project` 提供配套工艺，或用 `--reference` 提供获准使用的 PDF、TXT。

```sh
BOARD="/path/to/input.kicad_sch"
WORK="$HOME/LayoutCraft-runs"
mkdir -p "$WORK"
python3 -B -m layoutcraft.review_run "$BOARD" "$WORK/design-a" \
  --objective "填写实际用途、工况、机械和电气要求"
```

每次使用新目录。若希望从已有归档继续，保持原理图路径一致。仅当相应快照存在时使用 `--from-version`。

```sh
python3 -B -m layoutcraft.review_run "$BOARD" "$WORK/design-b" \
  --resume "$WORK/design-a" --from-version V003
```

- `--layout-only` 配合 `--resume` 从未布线稿比较摆位，保留局部融合机会。这条路径不调用布线器。
- 默认由设计者自审。`--fresh-review` 为首对可比候选另开同模型的新上下文，`--review` 启用整板逐节点复审。二者互斥。复审仅提供意见，设计者可以反驳。
- `--seconds` 指定时限。自动仿真默认关闭，`--allow-simulation` 允许按需使用已有探针。`--allow-kicad-editor` 允许适用的局部调长，依赖本机编辑器环境。
- 旧 MCP 作业与原生项目的存档不能混用。旧命令见[历史工程模式](../docs/engineering.md)。只用 `--engineering` 会进入历史原生对照模式，不会启用默认 R71 工程流程。

## 评审如何改变设计

**理解电路。** 模型在 `intent.json` 里按工作状态描述关键功能，区分同网电容的服务对象、接口每个引脚的用途、去程和参考返回。程序核对连接和遗漏的另一端。相同网名无法证明两段电流实际经过同一片铜。

**试做和反证。** 模型查看完整板面，先用 `@look` 记录即使检查全过仍可能出错的区域，再查工具测量。首稿和重排稿分别归档。程序核对相对位置，避免把换线或整板平移当成新布局。跨模块冲突能反馈到模块内部。模型可在 `try` 中用 `base` 和 `sources` 借鉴其它稿的局部关系，整板再核实一次。每次运行最多试一次跨稿融合。

**对照与恢复。** `feedback-*.json` 保存全部历史差异、实际供回证据及其他受影响引脚。保留当前稿时对照本轮基稿，恢复旧稿时直接对照当前稿。按 `scope` 逐项回答直接变化和受保护的关系。共用铜和持续缺证可用 `related` 合答，其余未变项可用 `unchanged`。漏答时一次列出待补内容，未补齐保留 `selection_pending`。选择旧稿后，程序恢复并再次核对板文件。不同工况下的旧结论要重新复核。

## 按电气关系联合重布

可配置本地 `FREEROUTING_JAVA` 和 `FREEROUTING_JAR`，分别指向完整 JRE 的 java 可执行文件与 FreeRouting JAR。原生项目可以调用它初布，并用自研增量补线处理断点。两种工具均不随本仓库附送第三方二进制。

需要联合重布时，设计模型通过 `intent.json` 的 `checks.joint` 指出参考地、需保留的铜和有测量依据的端点。模型可按实际锚点提交至多两套局部走法，也可由内核搜索。程序在副本上检查连接、保护网络、铺铜变化与直流估算。原有工作稿仍可选。

当前联合路径面向受支持的双层工艺、直线段和配套工程。已有断点的板可能需要重建未保护的走线。超时或搜索失败不能证明布局无解。详见[原生接入与提案格式](layoutcraft/review_native_joint.py)、[电阻约束重布](layoutcraft/unified/resistive/)及[增量候选与验收](layoutcraft/unified/resistive/eco/)。历史实验路径和输入示例需由使用者自行提供。

## 接手结果

| 文件 | 首先核对什么 |
| --- | --- |
| `input.kicad_pcb` 与 `design.md` | 打开实际工作稿，核对使用目标、关键路径、返工代价与未证项 |
| `project.json` | 查看 `iterations`、`selection`、`selected_candidate` 和 `flow_gaps`，区分模型意向与程序确认 |
| `selected-evidence.json` | 如已生成，核对所选稿的去回路径、缺证以及逐项或合答的来源 |
| `end.json` | 分开看原生检查、工程决策、进程退出状态与 `designer_usage` |

`designer_usage` 按阶段累计结果事件报告的输出 Token。缺报单列，末次模型累计快照独立保存，两者不能相加。56,000 是节约提示的参考量，无法保证总用量。即使 `NATIVE_NO_ERRORS` 且已选稿，也仍需核对未自动验证的机械、电气与装配条件。

## 已验证到哪一步

公开包通过 **347 项本地离线检查**。测试包含合成案例与模拟回复，覆盖快照、受保护关系、候选比较、失败分支和求解约束。R71 从原理图开始的整板模型验证尚未完成，暂不报告节省比例或成功率。

此前有一次固定布局对照。相同起稿上，FreeRouting 2.5 配置得到 30/48 条完整网络，自研配置得到 48/48。后者启用了额外电阻反馈，差异代表这两套配置在该板的结果，无法推断裸算法的通用优劣。各稿都继承了 40 项孔距错误，未达到生产放行条件。

在同一自研首稿上，无框架模型选择调整线宽，旧框架模型增加两个功率地过孔，并注意到相铜受挤。30 µm 网格的静态估算显示，相较无框架稿，后者功率地等效铜阻降低约 15%，B 相等效铜阻上升约 10%。两者对应不同回路，不能相减得出净收益。旧框架未成功登记此次选稿，各组用量也不等。这项观察说明为什么要复核副作用，无法证明整板性能改善或 R71 已经解决该问题。动态回流、热表现与实机可靠性仍需独立验证。
