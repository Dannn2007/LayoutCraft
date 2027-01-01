# LayoutCraft 固定布局联合布线内核

这是可单独调用的第一阶段内核。模块入口为 python3 -m layoutcraft.unified。已有 Agent 路由和交付默认行为保持原样。当前验证范围是带预定义工艺与禁区的 OI401 双层固定布局。示例的主板、项目、四张原理图与剖面配置见实验包中的 source 和 profile.json。

## 运行

在包含 layoutcraft 的目录执行，最后一个参数使用尚不存在的目录。实验包所需依赖为 Python 3.13、NumPy、SciPy、Shapely 2、C++17 编译器与带 pcbnew 的 KiCad 10。macOS 上默认使用 KiCad.app，其他位置可通过 KC、KICAD_PYTHON、CXX 指定。不要关闭断言。源码、配置及输入哈希在计算前写入 frozen.json。

~~~sh
python3 -m unittest tests.test_unified_router -v
python3 -m layoutcraft.unified source/moco-oi401.kicad_pcb --profile profile.json --out experiment-new
~~~

默认启动六次独立搜索，最多三路并行，每次 52 轮和 72 秒的软预算，随后对本次生成的新路径做一次组合。建模、编译、验证与 KiCad 回读另计。C++ 搜索的时间限制按检查点生效，外层另设进程超时。每次搜索可以按不同种子生成新树，最终结果可能随平台和时序变化。只接受清线输入，不读取已完成板的路径，不在线调用模型。请勿用正式工程作为输出路径。

- 返回 0 表示全部多引脚网完整且原生未连接项为零。返回 3 表示有可检查的部分候选，仍有未接通项目。返回 2 表示拒收或命令行输入无效。其他错误中止，不能作为成功。任何一种状态都不表示可以投产。
- result.json 包含 winner、state、complete、status、isolated 与每次求解审计。candidate 目录保存可编辑副本。ranking.json 列出候选和拒绝原因。读取实际物理焊盘分组使用各快照的 physical.json。不要拿 active_trees 充当 KiCad 完整网络数。
- 每个 start 目录的 initial.txt、step-*.txt、paths.txt、events.csv 分别是初选树、提交点、最终树和事件。事件中的网号是 pins.json 从 1 开始的索引，掩码按 1 左移网号。unknown 和 timeout 不能转成几何无解。snap-* 目录保存每次提交经过独立重建和重填的板。
- 若更换板或布局，必须重新提取对应的器件包络、保护铜区、特殊铜图形、遮罩窗口与工艺约束。本次输入由项目和板文件摘要绑定。不能单改摘要套用旧参数。当前网格限两层，线宽 0.14 mm，孔 0.56/0.30 mm，0.05 mm 步长，上限 62 个网格网络、每网 62 个接入点、每网 62 个可选树，允许一个存在孤立端点的部分网络。三相端点和方阻接口沿用此电机板的命名。自定义规则文件、额外叠层或其他工艺需要扩展适配器。

## 核心实现

- adapter.py 用 KiCad 读取清线板，求两种方向的焊盘多边形近似。boundary.py 用内轮廓推导禁孔区内被异网包围的端点。grid.py 用外轮廓生成障碍，margin.py 搜索能让功率地单网逃出的最小试验退让量。孤立端点单列并保留在物理验收中。
- native/maze.hpp、grow.hpp 与 select.hpp 负责带历史拥塞的 A*、整网树候选、相互冲突和剩余候选域估计、分支限界。保留能减少后续网络选择损失的树。
- geography.hpp 自动寻找公共分隔集，在三条旧网以内按代价从小到大检查。force.hpp、planes.hpp 和 detect.hpp 处理条件删点、必经过孔、代表冲突和有界分支。有限预算不保证找出全局最小改动或全部可行路径。
- quotient.hpp、slice.hpp、memory.hpp 与 replay.hpp 负责批量条件割、外部依赖、跨拆线组合的极小支持集合和更换走线后的增量更新。证明仅在单次相同永久网格的求解会话内复用。一般分支结论只供当轮参考，不跨版本借用整棵推导树。
- negotiate.hpp 用独立占用计数临时重排目标网和拆线网。所有义务满足才提交。geometry.py 用独立树遍历、KD 树和遮挡重建复核已提交几何与条件割使用前提，audit.cpp 在未收缩图上重新检验证明。KiCad 复验失败的分支不会入选，原输入不动。
- phase.py 建立两种分辨率的二维方阻网络，按试探电位给出离散电阻下界，用修正散度的可行流计算上界。双精度计算有舍入影响。acceptance.py 优先比较整网连通和原生未连接项，再比较最差三相方阻相对值、过孔和长度。未给定实际铜厚和温度，不声称已核实绝对压降或载流。电源线宽需要进一步工程处理。

## 无铜区双层板试验入口

在 LayoutCraft 项目根目录运行以下命令。INPUT 指向同名 KiCad 工程文件配套的清线板，OUT 是新目录。

~~~sh
python3 -m layoutcraft.unified.twolayer "$INPUT" --out "$OUT" --seed 20261231 --seconds 45
python3 -m unittest tests.test_unified_router tests.test_guarded_route tests.test_protected tests.test_twolayer
~~~

本入口只接受 LC2L 统一试验工程，具体配置见 two_worker.py 中的 project()。只允许两个铜层，无铜区、规则区、自由铜图形、已有走线、过孔或自定义规则。保留输入工程，拒绝不匹配的项目。线宽 0.14 mm，默认间距 0.20 mm，过孔 0.56/0.30 mm，孔到铜 0.33 mm，孔到孔 0.50 mm，铜到板边 0.35 mm。焊盘或封装存在更大的间距时从严。网格 0.05 mm，最多 62 个多端网，每网 62 个物理焊盘。与带铜区的电机板入口分别调用。两者都读局部间距，电机板的保护策略保持原样。

- 内核先生成整网候选。首次失败时，在忽略其他走线的固定网格上检查端点可达性。分隔只针对选定接入点和网格，连通不保证可布。发生拥塞时调整换层代价和重搜顺序。联合拆线成功后保存完整网络，再锁定邻网尝试减孔，最后为部分网络补接仍可达的端点。
- 每次最多 52 轮初始寻路，默认单次进程 45 秒，内层预留 2 秒。建模、编译和 KiCad 验收另计。超时只允许取已完成的初始检查点。已有结果目录禁止覆盖。
- run/result.json 包含 winner、checks、separated_on_grid 与 status。0 表示相对输入未新增 DRC 错误、未损失已接通焊盘对、固定对象和规格未变且整板接通。3 表示只得到合规的部分候选。2 表示无合规候选或参数错误。异常退出表示验证未完成。候选的 zero 字段额外要求 DRC 错误总数为零。警告增量另列。任何一种结果都不能代替电气和生产评审。
- run/candidate 包含可编辑工程、DRC 和物理焊盘回读信息。run/refine.csv 记录每次减孔结果。run/forest.txt 保存部分补线，不能用行数或 active_trees 推定板上实际连通性。部分方案会与优化前快照比较，完整方案若未通过读回则回退。

### 完整网络的拓扑优化

无铜区双层入口在所有网络都有完整树时，默认追加 joint 优化。带铜区的 OI401 入口及 Agent 的默认流程保持原样。通过 --topology 切换模式。

| 参数 | 执行内容 |
|---|---|
| off | 旧算法，保留原有减孔和部分补线 |
| local | 在固定邻网条件下生成分支和整树替代方案，检查候选之间的冲突 |
| joint | 增加可协商占用空间的多网候选，允许个别网络增加过孔 |
| guarded | 使用联合候选，并要求每个网络的过孔数不超过其优化前的数量 |

~~~sh
python3 -m layoutcraft.unified.twolayer "$INPUT" --out "$OUT" --topology guarded
python3 -m unittest tests.test_twolayer tests.test_topology
~~~

分支重连把走线树拆成以焊盘和分支点为界的路径。移除一段后，从两侧仍连通的铜线上搜索新的连接点。每次接受替换后重建分支。整网重建按实际可走的距离逐次接入焊盘，自带的镀通孔可连接两层。联合模式在临时占用图中生成多套候选树，利用已有的候选冲突位集排除无支持的选择。每网保留原树以便回退。

在当前候选池中，每网选一棵完整树，限制整板总线长不超过本轮 polished 快照，优先减少过孔，同孔数时优先缩短走线。初始选择、分支点、单网波前和候选数量均有限。每次组合搜索最多访问 65,000 个节点，时限或节点上限触发后只采用此前找到的合法解。不能由此宣称全局最优或物理无解。

完整候选由 KiCad 重新生成、回读、验收。新结果不通过、有新增警告或超出基准总线长、过孔数时会保留旧快照。guarded 模式还逐网检查回读过孔数量。单网线长、电阻、阻抗、回流和差分约束没有自动保证。必须在适用工程规则下另做检查。

run/polished.txt 是本次求解产生的旧版快照，run/topology.txt 是新候选。run/topology.csv 记录候选数、剪枝、冲突、是否达到搜索上限、重连次数和各阶段耗时。run/result.json 的 proposed_extra_vias 是候选逐网增加的过孔数，winner 为最终选择。若优化阶段硬超时，忽略可能只写了一部分的拓扑文件。只把 run/candidate 中的板作为验收后的候选。
