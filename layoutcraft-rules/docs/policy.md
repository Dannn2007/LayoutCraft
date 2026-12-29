# LayoutCraft 规则来源与适用范围

本版面向布局布线开发和设计复核。所有规则的发布状态均为 candidate，复核人留空。项目可在隔离环境中启用候选拦截。发布审核、生产放行与该次检查的 PASS 分开记录。

## 资料怎样进入规则库

1. 优先读取批准的项目约束、器件型号与版本、订单工艺和实测条件。核对每条限制的对象、单位与例外。互相冲突的硬约束必须暴露给工程师。
2. 参考原厂应用资料提取工程意图。把能量化的部分写成几何量，把工况、回流阻抗、器件角色和有效性留给外部复核。每一个几何预算都由绑定记录给出依据。
3. 用开源项目寻找典型漏判和可复现反例，保留来源链接与版本信息。没有采用第三方源码或把开源样例参数当作项目默认阈值。
4. 按电气角色、适用对象、判定方法、阶段和量纲合并同义条目。不同角色保留不同的规则编号，判定方法复用。制造档位和项目加严值可以同时生效。完全重复的参数绑定直接拒绝。
5. 先跑正反测试，再进入项目试用。提升到正式硬规则前，需补齐该项目的来源页码、适用条件、一份良好 PCB 和一份仅违反该项的 PCB、漏报与误报复盘、审核人和版本号。当前 370 条合成用例不替代逐规则实板验证。

## 本地 OpenPE 盘点

原目录位于与本库同级的 OpenPE-工具链交付-20261130/workflow。原件保持不变。

| 原资料 | 采用的部分 | 这版边界 |
| --- | --- | --- |
| OpenPE-全板布线总规则.md §1 | [全板基线摘录](OpenPE-baseline.md)，单段方向与接点内角分开 | 方向和转角是本项目选定的布线规范。不能据此推导所有直角都必然造成电气故障。 |
| 同文 §2 与 §2.1 | I²C、UART、SPI、高速差分、晶振、反馈、驱动、去耦、固定连接器等按对象绑定 | 未自动推断元件角色。网络名相似不能自动激活一条硬规则。 |
| 同文 §2.2 至 §2.4 | 偏好可按项目条件升级，未知条件单列，限制不得被后写入的配置静默覆盖 | 当前由外部给出布尔条件。完整的尺度计算、样机与量产分级审批仍需项目提供。 |
| OpenPE-尺度验收/whole_board.py 第 161 行起 | 独立读取 KiCad 中心线和焊盘面，按同网同层接点统计 | 新实现识别线段内部的 T、X 接入点。分支和孔中心不自动套普通二度接点判据。 |
| OpenPE-尺度验收/test_scale_check.py 第 191 行 | 135° 最小内角与 0.2° 容差 | 搜索使用精确八方向。容差只用于复核读回坐标。 |
| OpenPE-全板布线规则实测/原图-90度反例、A/board、B/board | 连同对应项目、封装和自定义规则复制到 fixtures | 保留原生报告，区分工具的多条违规记录和唯一物理位置。 |
| layoutcraft-agent/runs/qa1/delivery | 旧四层样板及同名原理图，另附 examples/four-layer.json | 仅用于复现此前漏过的直角。原布线器未被修改或自动接入。 |

## GitHub、原厂及板厂来源

[来源表](../corpus/sources.json) 包含 20 项本地及外部资料。以下链接对应规则的不同用途。

- [KiCad 10 自定义规则](https://docs.kicad.org/10.0/en/pcbnew/pcbnew.html#custom_design_rules) 与 [10.0.8 的转角检查实现](https://github.com/KiCad/kicad-source-mirror/blob/10.0.8/pcbnew/drc/drc_test_provider_track_angle.cpp#L55-L67) 用来核对原生检查的启用条件。保留独立的 GEO-002，以便在工程缺少角度规则时仍能检查。
- [KiCad 八方向构造](https://github.com/KiCad/kicad-source-mirror/blob/776015ddfbd142445c0df4c06d9bddf3d603653b/libs/kimath/src/geometry/direction_45.cpp#L24) 和 [Freerouting 的方向限制](https://github.com/freerouting/freerouting/blob/79d9e32953c5837dc83e9ceb981880c1f4eaaa02/src/main/java/app/freerouting/board/model/structure/AngleRestriction.java) 用于比较方向表示。候选过滤器在状态中显式传入上一段方向。
- [pcbx 的案例](https://github.com/CK20000/pcbx/tree/2572cedea7e9d1c6d89b925c1985bf997770f52c/knowledge/cases)、[tscircuit 孔距复现](https://github.com/tscircuit/tscircuit-autorouter/blob/a663b5945bef98c0cc0fe20a7ead2ad60b6f84e0/docs/repros/pipeline9-t113-hdmi-ddc-via-spacing.md)、[kicad-happy 参考铜测试](https://github.com/aklofas/kicad-happy/blob/84dd153ff6bb4f9489d8d2d1876bdc94b338bda1/tools/tests/test_pcb_return_path_reference.py) 分别用于设计分层禁区、旋转焊盘、同网钻孔和填铜覆盖检查。
- [pcbx 规则组织](https://github.com/CK20000/pcbx/blob/2572cedea7e9d1c6d89b925c1985bf997770f52c/knowledge/hard_rules.yaml) 与 [kicad-druid](https://github.com/Cimos/kicad-druid/blob/8af046d6a1839320a360a4b6790ac11eb27a78ae/README.md) 用来参考来源、工艺参数与测试夹具的组织方式。
- [TI LM62435-Q1 布局说明](https://www.ti.com/lit/ds/symlink/lm62435-q1.pdf#page=44)、[ST AN2867](https://www.st.com/resource/en/application_note/cd00221665.pdf#page=45)、[ADI 混合信号布局](https://www.analog.com/en/resources/analog-dialogue/articles/what-are-the-basic-guidelines-for-layout-design-of-mixed-signal-pcbs.html) 用于解释回路、晶振和去耦的工程意图。绑定前需重新确认目标芯片与电路拓扑。
- [JLCPCB 工艺能力表](https://jlcpcb.com/capabilities/Capab) 与 [PCBWay 工艺能力表](https://www.pcbway.com/capabilities.html) 供项目选择工艺时核查。四个 JLCPCB 示例仅涵盖常规走线的最小宽度和同层异网直线间距。使用前应按当次订单确认层数、铜厚与特殊工艺。

## 冲突与变更

硬性下限取最大值，上限取最小值，允许集合取交集。编译时检查同网允许层的完整交集以及同一对器件的最小和最大距离。其他规则逐条保留、逐条判定，尚无覆盖所有规则组合的可满足性证明。未指定的项目条件不得由 AI 随意填写。

同一项目改版后重新读取快照。缺失或歧义的位号、焊盘、层名及基准板会触发待验或配置错误。旧证据与本次工程或参数指纹不一致时不可复用。批准变更、跨版本位号映射和 ECO 仍由上层工程流程管理。

## 工程边界

- 原生 DRC 采用当前工程实际启用的约束，保留 ignored_checks 与警告。原生零错误的范围由当前工程决定。未启用的规则、外部库环境和被排除的违规仍需单独检查。
- 直线以整数纳米端点建图。中心线交点、距离、角度和多边形运算使用浮点几何。焊盘用 KiCad 向内逼近多边形，最大误差参数为 1 µm。临界铜距须结合原生 DRC 和原始形状复核。
- 支持同名、单页原理图一致性检查。缺图或层次原理图时相关项回到待验。当前未自动展开跨目录子图，也未提供 ERC、BOM 真伪、完整 DFM、热、SI、PI 或 EMC 验证。
- 对于 T/X 接点、过孔中心和圆弧，单独保留待验记录。弧线存在且直线未发现违规时，相关硬几何检查保持待验。只有同网同层焊盘内的适用接点自动单列为例外。
- 装配边界使用器件所在面的 courtyard。跨面实体、异形连接器运动范围和实际器件高度需额外复核。参考层覆盖率按重填后的铜区几何投影计算，无法独立证明回流可用。
- 数量约束允许合法的零个对象。原生检查和禁区检查在没有命中时可返回 PASS。需要实测量但缺对象的项按 PENDING 处理。未绑定项另列，不计入通过数。

