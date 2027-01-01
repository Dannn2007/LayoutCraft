# 从原理图开始一次工程评审

> 本页记录旧版 MCP 入口，需使用 `--legacy`。当前默认流程见 [R71 原生工程指南](../layoutcraft-agent/P8-decision.md)。

[返回首页](../README.md) · [运行环境和凭证](review.md) · [陌生模块与电气预测](../layoutcraft-agent/P7-guidance.md)

工程模式让模型负责机电方案、布局、布线策略与选版。程序保存设计目标，测量实际铜线，在每次修改后提供可比较的证据。如果一次返工缩短了供电路径，却让采样回流与负载电流共用更多铜线，模型能看到两项变化，再决定是否保留这版。

## 启动前

在 `layoutcraft-agent` 目录下执行。需要 KiCad、封装库、Python 依赖、Claude Code 和本机配置的 DeepSeek。请先确认有权把电路信息发给所用服务。设计会话和独立复审都会使用模型额度，读取厂商 PDF 时会向对应站点请求资料。首次运行宜选能独立打开、封装完整的单页原理图。

```sh
export BOARD="/path/to/your-board.kicad_sch"
export WORK="$HOME/LayoutCraft-runs"
mkdir -p "$WORK"
python3 -B -m layoutcraft.review_score --template converter --out "$WORK/goals.json"
```

模板有 `general`、`motor`、`converter` 和 `tec` 四种。上例用于电源变换器。先查看目标文件，按项目核实工况、限值与硬性要求，保存后再开始设计。命令会保护已有目标文件。每次运行请选择新的输出目录。

```sh
python3 -B -m layoutcraft.review_run --legacy "$BOARD" "$WORK/power-01" \
  --engineering --compact --scorecard "$WORK/goals.json" --seconds 1200
```

省略 `--scorecard` 时采用通用设计模板。`--compact` 表达紧凑和可行时优先双层的偏好。`--no-guidance` 关闭本轮的电气提示与模块 Skill，仍保留工程复审。工程模式要求从原理图独立启动。跨会话续布和 KiCad 原生调长请使用[基础模式](review.md)。

## 一次返工如何判断得失

| 环节 | 设计模型做什么 | 可以核实什么 |
| --- | --- | --- |
| 理解与方案 | 读取空间网表，提出板框、叠层、功能模块和需保护的关系 | 区分引脚连接、模型假设和厂商文档实读记录。陌生模块的建议保留在本次工程内 |
| 布局 | 确定器件朝向、模块位置，提出不同候选 | 检查几何冲突、可识别端子的进线空间和关键焊盘间关系。未知封装仍需人工核实 |
| 布线与复量 | 确认供电与回流两端，按风险选择仿真，检查候选 | 对照多焊盘触点、实际路径、模型声明的负载与可测副作用。缺失的工况标为未知 |
| 返工与选版 | 在已有作业上移动功能组、微调器件、重新布线或退回先前版本 | 用 `assess` 比较前后变化。独立复审使用同一个模型的新上下文，禁用工具。超时或缺少证据不能视为同意 |

内置 11 类分析方法。遇到陌生模块，工程模式会提供 [Skill](../layoutcraft-agent/.agents/skills/layoutcraft-module/SKILL.md) 的分析步骤。要在未来项目复用建议，可以按[模块扩展说明](../layoutcraft-agent/module-guides/README.md)加入 JSON 条目。条目在会话开始时加载，外部资料和提示需要核实。

## 验收时看哪些文件

1. 从 `selection.json` 找到模型选中的作业，核对 `delivery/` 中的可编辑文件。模型进程结束不保证选版成功。
2. 在 `jobs/` 核对相应作业的请求、结果和验证记录。对照父作业，看优化是否引入新的开路、机械冲突或关键路径退化。运行记录与凭证留在本机。
3. [评分程序](../layoutcraft-agent/layoutcraft/review_score.py)分别报告功能与连接、机械与使用、供电回流与热、关键路径与信号、制造装配测试与接手、成本与资源。硬要求失败为 `FAIL`，硬要求缺证据或待复核为 `HOLD`。即使硬要求通过，只要仍有未计分项，就不参与完整排名。

[局部仿真](../layoutcraft-agent/layoutcraft/review_spice.py)可使用本机 ngspice 或兼容的 KiCad 仿真库。厂商模型、KiCad-Happy 和第三方板卡需另行准备。局部端口脉冲与直流铜阻估算依赖电流、触点和寄生参数假设。板级稳定性、EMI、温升和传感器精度还需要相应验证。
