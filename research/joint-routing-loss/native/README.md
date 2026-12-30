# 在三条网络上检查联合堵塞

[研究首页](../README.md) · [数学推导](../theory.md)

这个例子演示一次选路如何影响其他网。网络 A、B、C 各有两条候选路线，编号为 0 和 1。A0 与 C0 冲突，B0 与 C1 冲突，其余跨网组合都允许。

| 固定的路线 | C 还可以走 | 剩余网最多能接通 | 损害 |
| --- | --- | --- | --- |
| 只选 A0 | C1 | 2 条，B1 和 C1 | 0 |
| 只选 B0 | C0 | 2 条，A1 和 C0 | 0 |
| 同时选 A0 和 B0 | 无 | 0 条 | 1 |
| 同时选 A0 和 B1 | C1 | 1 条，C1 | 0 |

每行比较前后都剔除该行已指定的网。若只比较对 C 的影响，前两行也都能保住 C，第三行会堵死 C。只需让 B 换路，就可以恢复 C 的通路。

## 从源码复现

从仓库根目录运行。需要 POSIX shell、Python 3、支持 C++17 的 Clang 或 GCC 和 32 位 `int`。保留断言，原型用断言读入和检查受信任的研究数据。请勿设置 `-DNDEBUG`，也不要向原型传入外部不可信文件。以下操作仅在新的临时目录生成输入、可执行文件和结果。

```sh
(
  set -eu
  src="$PWD/research/joint-routing-loss/native"
  work=$(mktemp -d)
  echo "$work"
  mkdir -p "$work/run/queries" "$work/run/probes"
  cd "$work/run"
  for name in probe pair dp; do
    c++ -std=c++17 -O2 "$src/$name.cpp" -o "$name"
  done

  python3 -B - <<'PY'
from pathlib import Path
import struct

for name, count, anchor in [('full', 6, 0), ('partial', 4, -1)]:
    root = Path('../LC-kernel-audit/joint') / name
    root.mkdir(parents=True)
    (root / 'bank.txt').write_text(
        f'3 0 {count}\n1 2 1\n0 0 1\n0 0 0\n2 2 1\n0 0 2\n0 0 0\n'
        f'3 2 {anchor}\n1 0 0\n0 1 0\n')
    (root / 'trees.bin').write_bytes(b''.join(
        struct.pack('=iii', net, 0, 1) for net in (1, 1, 2, 2, 3, 3)))
    (Path('queries') / name).write_text(
        ''.join(f'{net} {option} -1 -1\n' for net in range(3) for option in range(2))
        + '0 0 1 0\n0 0 1 1\n')
PY

  ./probe measure full
  ./pair partial
  ./dp partial
  cut -d, -f1,2,11,12 probes/full.csv
  cut -d, -f2,15,16,17,18 dp.csv
)
```

## 读结果

两组共享冲突关系。`full` 给出一套已知能同时布通的路线 A1、B1、C0。`partial` 只给 A1、B1，故意隐藏 C 的选择，检验没有全通见证时的计算。

- [probe.cpp](probe.cpp) 的 `n` 是剩余网数，`v2` 与 `u2` 是 128 节点局部搜索给出的可布通数量下界和上界。仅在已有全通见证的前提下，可换算成损害区间 `[n-u2, n-v2]`。
- [pair.cpp](pair.cpp) 输出快速区间到 `paired.csv`。[dp.cpp](dp.cpp) 调用[截断计数动态规划](coupled_dp.hpp)计算更紧的区间。看 `dpL`、`dpU` 和两个精确性标志。标志为 0 表示对应方向达到了计算预算，返回保守界。
- 查询 0–5 分别固定 A0、A1、B0、B1、C0、C1。查询 6 固定 A0、B0，查询 7 改为 A0、B1。最后两行的预期值如下。

| 查询 | `n,v2,u2` | `dpL,dpU,exactL,exactU` |
| --- | --- | --- |
| 6 | `1,0,0` | `1,1,1,1` |
| 7 | `1,1,1` | `0,0,1,1` |

输入格式由 [base.hpp](base.hpp) 定义。`bank.txt` 第一行记录网数、保留位和已选网数的两倍。每网先写从 1 开始的网号、候选数和从 0 开始的已选编号，缺失用 −1 表示。随后每条候选用一行位掩码表示与各网的冲突。`trees.bin` 只提供读取器需要的树头，示例省略几何点。`queries` 中的网号与候选编号均从 0 开始。原型使用定长位集，网络数和每网候选数都不超过 62。
