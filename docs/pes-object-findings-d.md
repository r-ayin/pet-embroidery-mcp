# PES v9（#PES0090）头部结构 + 对象数门控字段

> 语料 = `PE-DESIGN NEXT/Sample/**/*.pes`（42 个 #PES0090）+ `Design Database Transfer/Library/*.pes`（20 个，**实测全部不是 v9**）。
> 样本只读；所有产物写在 `/root/zzwork/re/`。
> 复现：`python3 header.py FILE.pes` / `python3 header.py --corpus <dir>`。

## 0. 结论（先给答案）

1. **对象数确实存在**：就是**首块前 2 字节的 u16**（文件偏移 `first_block-2`）。它不是块数，而是「设计对象（object）数 N」。
2. **验证 42/42 = 100%**：对象段末尾有一张 12 字节/条的「对象表」，其 `object_id` 取值恰好是 `0..N-1`（`max(id)+1 == N == 不同 id 个数`）。
3. **「块数」不是对象数**：块（`FF FF 00 00 len name`）是按类型打包的**容器**，一个块可含多个对象。`N == 块数` 只有 3/42 命中（NameDrop / girl / tropical_fish），所以之前「对象数-1」的假设从一开始口径就错了。
4. **头部真正分界 = `first_block-2`**：12..`first_block-2` 是头部；那 2 字节属于**对象段的前导计数**。42/42 文件头部恰好解析到该位置。
5. **0x2a 不是对象数**：它是「固定区2 #3」（设计页数），会随 metadata 字符串长度整体移位；把块数当对象数去对，只有 8/42 命中。BigFlower 的 29793 是字符串长度字节被误读。

## 1. 语料修正（重要）

实测 62 个文件的签名分布：

| 目录 | 文件数 | 签名分布 |
| --- | --- | --- |
| `PE-DESIGN NEXT/Sample/**` | 42 | `#PES0090` × 42 |
| `Design Database Transfer/Library/*` | 20 | `#PES0080` × 13、`#PES0100` × 5、`#PES0110` × 1、`#PES0001` × 1 |

命令：

```
python3 - <<'EOF'
import glob,os
from collections import Counter
for root in [SAMPLE, LIB]:
    c=Counter(open(f,"rb").read(8).decode("latin1") for f in glob.glob(root+"/**/*.pes",recursive=True))
    print(root,sum(c.values()),dict(c))
EOF
```

→ Library 那 20 个文件**不能**当作 v9 样本；本报告的所有 100% 结论均基于 42 个 v9 文件。

## 2. 12 .. first_block 字段表（v9）

以 ShapeTool_Sample.pes（首块 0x210，头部无字符串，字段位置最「干净」）为基准；偏移一律是**文件绝对偏移**。

| 偏移 | 类型 | 值（ShapeTool） | 含义 | 证据 |
| --- | --- | --- | --- | --- |
| 0x000 | char[8] | `#PES0090` | 版本签名 | 全语料 |
| 0x008 | u32 | 0x000c82 | **PEC 块偏移**（对象段终点） | 0xC82 处正是 `LA:ShapeToo` |
| 0x00C | u16 | 1 | 文件级标志/页类型（实测 1/2/4；4=多页） | Loader 0x4d6f4e 首个 Read16 |
| 0x00E | char[2] | `01` | 两位 ASCII（实测 `01`/`02`/`20`；写盘方写死 `02`） | Loader 0x4d6f5a `fread 2` |
| 0x010 | 5×str8 | 空 | name / category / author / keywords / comments | Loader 0x4d6f72..0x4d6fae 连续 5 次 ReadString8 |
| 0x015 | 7×u16 | 0,0,0,100,100,39,39 | 固定区1：hoop 宽高=100/100，39/39 为设计页尺寸 | Loader 0x4d6fba..0x4d700c 连续 7 次 Read16 |
| 0x023 | str8 | 空 | hoop name（绣花框名称） | Loader 0x4d701b |
| 0x024 | 15×u16 | 0,140,240,2,100,7,19,0,1,0,100,1,10,0,0 | 固定区2：设计宽高=140/240（0.1mm）、页数=2、背景色 7、前景色 19、网格间隔 100 … | Loader 0x4d7027..0x4d70cf 连续 15 次 Read16 |
| 0x042 | str8 | 空 | 背景图片路径 | Loader 0x4d710b |
| 0x043 | 6×f32 | 1,0,0,1,0,0 | 背景图 2×3 仿射矩阵 | 字节实测；对应 v9 reader 的 34 字节 gap 中的前 24B |
| 0x05B | 5×u16 | 0,0,0,0,4 | 设计页/标志（第 5 个=4 或 0；写盘方来自 getter 0x52a5c0） | Loader 0x4d7127..0x4d7173 连续 5 次 Read16 |
| 0x065 | 变长节 | fills→motifs→feathers→threads | 4 个「u16 计数 + 记录」节 | Loader 调 0x4cb230/0x4cb980/0x4cbe70/0x4cc210 |
| … | … | … | … | … |
| `first_block-2` | u16 | **6** | **对象数 N** | 见 §3 |

说明：0x0C 起的字段顺序与 `pyembroidery/PesWriter.py::write_pes_header_v6` 一一对应（u16 → 2 ASCII → 5 str8 → 22 个 u16，其中第 7 个之后插 hoop 字符串 → 图片字符串 → 6 f32 → 4+1 个 u16），只是 v9 在 14 字节处插入了 hoop name、在 30 字节处插入了 image path。pyembroidery v9 reader 的 `seek(14/30/34)` 正好对上本表：34 = 24B 矩阵 + 10B 的 5×u16。

### 2.1 变长区到底在哪结束

- **5 个 metadata 字符串**：`u8 len + len 字节`，空串占 1 字节。BigFlower 的首块因此从 0x1D2 起（名字 "Big Flower" 把它推后），所以任何「固定偏移字段」都不可跨文件推广。
- **hoop name / image path**：同样 str8，长度 0 时各占 1 字节。
- **4 个节**：`u16 计数` + 记录。线程记录可完整解析（见下），解析后恰好停在 `first_block-2`：42/42。
- **线程记录语法**（逆向实测）：

```
str8  chart_code      # 3 位数字，如 "800"
u8[3] rgb             # 颜色
u8    pad             # 0
u32   kind            # 10 或 2/1
str8  thread_no       # 1-2 位数字，如 "5"/"43"
str8  brand           # "EMBROIDERY"（PrintStitch 样本可含自定义串 "Flesh Tone(EMBROIDERY)"）
str8  tail            # 通常空串
```

记录长度 26/27 字节（由 thread_no 位数决定），`u16 count` 在表头。42/42 文件的线程表都能**精确**停在 `first_block-2`。

## 3. 对象数 N：位置、语义、验证

### 3.1 位置与字节证据

- ShapeTool_Sample.pes @0x204：`4d 42 52 4f 49 44 45 52 59 00 06 00 ff ff` → `EMBROIDERY` + `00` 后是 **`06 00`**，紧跟首块 `FF FF`。N=6。
- Angel.pes @0x180：`… 00 00 00 04 00 ff ff` → N=4。
- MotifOffset_Sample.pes @0x4A7：`… 44 45 52 59 00 04 00 ff ff` → N=4。

### 3.2 对象段结构（实测）

```
u16  N                       # 对象数（本字段）
repeat:  FF FF | 00 00 | u16 namelen | 段名(ASCII) | 记录体   # 块（容器）
N 组对象表: 12 字节/条 = (u32 object_id, u32 item_id, u32 1)  # object_id ∈ [0, N-1]
PEC 块（LA:…）
```

**三条独立自洽性**（42/42 全通过）：

| 校验 | 结果 |
| --- | --- |
| 头部（含线程表）解析终点 == `first_block-2` | 42/42 |
| 末块的记录体终点 == 对象表起点 | 42/42 |
| `N == max(object_id)+1 == object_id 去重个数` | 42/42 |

例：ShapeTool N=6，对象表 18 条 = 6 组 × 3 个 item；Angel N=4，对象表 38 条 = 4 组；bouquet N=495，对象表 1127 条 = 495 组。

### 3.3 与「块数」的吻合率（按要求统计）

| 判定的字段 | 与块数的吻合 | 结论 |
| --- | --- | --- |
| `u16 @ first_block-2`（N） | **3/42 = 7.1%** | 不是块数；块是容器 |
| `u16 @ 0x2a`（旧的固定偏移猜测） | **8/42 = 19.0%** | 假线索 |
| `g2[3]`（0x2a 的实际归属字段） | **8/42 = 19.0%** | 设计页数，非对象数 |
| `N` 与对象表组数 | **42/42 = 100%** | 真对象数 |
| 头部终点 == `first_block-2` | **42/42 = 100%** | 结构解出 |

N == 块数 的 3 个文件：NameDrop_Sample.pes（3/3）、girl.pes（6/6）、tropical_fish.pes（4/4）——都是「每个对象恰好一个块」的特例，不能当通则。

**不吻合的原因（逐类）**：

1. 容器块：`CEmbOne`/`CSewSeg`/`CSewFigSeg`/`CGroupObject` 等不承载独立对象，或承载多个对象（Angel 6 块→4 对象；ChristmasTree 2 块→1 对象）。
2. 复合块：一个形状块可含多个对象（MotifOffset 1 块 → 4 对象；ShapeTool 3 块 → 6 对象；BigFlower 2 块 → 58 对象）。
3. 文本块：`CEmbAText` + `CLetter` 是「文字对象 + 单字」，在对象表里按对象粒度而不是块粒度计数（Text_Sample 8 块 → 14 对象）。

## 4. 旧假设为什么错（0x2a 假线索）

`0x2a` 落在「固定区2 #3」（前文表：0x024+6）上：

| 文件 | u16@0x2a 实测 | 实际对象数 N | 说明 |
| --- | --- | --- | --- |
| ShapeTool_Sample.pes | 2 | 6 | 设计页数=2，纯巧合 |
| MotifOffset_Sample.pes | 0 | 4 | 巧合 |
| LineSew_Sample.pes | 1 | 8 | 巧合 |
| Angel.pes | 0 | 4 | 巧合 |
| BigFlower.pes | 29793 | 58 | 名字 "Big Flower" 把字段推后，0x2a 落在字符串长度+ASCII 上 |
| pansy1.pes | 101 | 68 | 同上 |

所以「对象数-1」只在 metadata 全空且设计页数恰好等于对象数-1 的文件上成立。真正的对象数在 `first_block-2`，与字符串长度无关。

## 5. 对「门控实验」的解释

把记录复制进另一个文件时，**必须同时改两处**（都在对象段里，不在 12..first_block 的头部里）：

1. `first_block-2` 的 u16 N（对象数）；
2. 对象段末尾的 12 字节/条对象表：为每个新对象追加 `(id, item, 1)` 行，`id` 必须覆盖 `0..N-1`。

只复制 `FF FF …` 块、不改 N 和对象表 → 应用读到的对象表里没有这些对象，画面上就是「忽略」。这正好解释「记录 + 头部某字段一起改才生效」：那个「字段」很可能就是 N（或与之一起被调整的对象表/块数）。

**验证门控的最省事实验**：把某文件的 N 改成 0（对象表保留或截掉），看 PE-Design 是否完全不读对象；再改回 N 看是否恢复。N 是唯一与对象表组数强绑定的标量。

## 6. 仍不定 / 未解

1. 对象表第 2 列 `item_id` 的语义（同一对象内 0..k 的枚举；形状类常见 3 个 item，文字类数量不定）。
2. 块与对象的**精确映射规则**（哪个块产出哪几个 object_id）：目前只能确定两侧数量关系，未见块内显式 object_id。
3. 固定区 1 的 #2/#5/#6（实测 #5=#6=39 恒定）与固定区 2 的 #0/#11/#12/#13/#14（#12=10 恒定）语义未定。
4. 0x0C 的 u16（1/2/4）与固定区2 #3（设计页数）的关系：多页样本（Largelace 4 页、multihoopdata 4 页、ChristmasTree/Lily 2 页）方向一致，但未做受控实验。
5. `g3[4]`（4/0）的语义：PrintStitch/StemAndCandlewick/multihoopdata/BigFlower 为 0，其余为 4。

## 7. 复现

```bash
cd /root/zzwork/re
PY='/root/dsh coding/pet-embroidery-mcp/.venv/bin/python'
# 单文件字段表
"$PY" header.py "/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample/Layout & Editing/ShapeTool_Sample.pes"
# 批量自洽率（本报告 §3.2 的三条校验）
"$PY" header.py --corpus "/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample"
# 原始统计脚本
"$PY" hdr_table3.py   # N == max(object_id)+1
"$PY" hdr_summary.py  # 末块终点 == 对象表起点
```

反汇编证据文件：`/root/zzwork/re/embedit.asm`（v9 读入分支 0x4d6f25 起；四个节解析器 0x4cb230/0x4cb980/0x4cbe70/0x4cc210；写盘 0x4c3e70）。
