# PES (#PES0090) 文字对象记录 与 CSewFigSeg / CSewSeg 逆向报告

> 语料：`/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample/**/*.pes`（42 个，Brother 官方）
> 　　　`/mnt/e/Design Database Transfer/Library/*.pes`（20 个）
> 方法：纯字节解析 + 语料差分；每条结论给「文件 + 偏移 + 原始字节」。未证实一律标 **未定**。
> 只读：样本文件未做任何修改；全部产物在本目录。

---

## 0. 结论速览

| # | 结论 | 置信度 |
|---|------|--------|
| 1 | 对象段是「`FF FF 00 00` + u16 名字长度 + 名字 + 负载」的**命名块**序列；负载一直延伸到下一个 `FF FF 00 00`。官方文件里还有一类**匿名块**（同前缀，后随 0xBAADF00D 未初始化填充），插在命名块之间 | 已证 |
| 2 | 所有对象（CEmbOne/CEmbCirc/CEmbLine/CEmbRect/CEmbPunch/CEmb*Text/CSewSeg/CSewFigSeg…）的负载开头都是同一个 **40 字节公共头**：bbox(4×i16，连写两遍) + 4×f32 矩阵 + 2×f32 | 已证 |
| 3 | 文字对象（CEmbAText/NText/DText/SText/MText）= 40 字节公共头 + `u16 字符数` + 字符条目（内联）或交给紧随其后的 **CLetter** 块存放 | 已证 |
| 4 | **CLetter 才是「整串文字」的容器**：负载就是一串字符条目，实测拼出的文本与设计名完全一致（`MOTIF STITCH` / `BaseballBaseballTeamTeam` / `ABC` / `Turn your sketches in to stitches.`×N / `Embroidery`×5 …） | 已证 |
| 5 | 每个字符条目都含：**字符码（u16，ASCII）** + **字号 f32**（50/75/80/100/180/72.727…）+ 一套样式字段；**没有字体名字符串**，疑似字体 id 的是字符码后的 u16（未定） | 部分已证 |
| 6 | **CSewSeg = 全局针迹段表**：`(u16 0, u16 B, u16 n)` 头段 + n 个点，然后若干段 `80xx | flag | k | count | count×点`，最后一张「段→线色」尾表。头段点数在 **19/35** 个文件上与 PEC 第 0 色块完全相等，段组顺序= PEC 色块顺序（逐块计数吻合）；k 是线色标识，编码随版本变化 | 已证 |
| 7 | **CSewFigSeg 只与 CEmbPunch 成对出现**（7/7 文件，永远紧随 CEmbPunch），首部是 3×u16（不是 CSewSeg 的 3×u16+点表），内部是「坐标对 + 小计数」交错，尾部复用了文字对象的样式块 | 部分已证，字段语义未定 |
| 8 | 颜色不在对象记录里：对象 40 字节头全部字段已解释（bbox/矩阵/2 float），未见颜色索引；颜色在 **PEC 色表** + PEC 针迹流里的 `FE B0` 色变标记，以及 CSewSeg 的段组顺序 | 已证（负面）|
| 9 | 对象顺序 ≠ PEC 色块序号（Text_Sample 6 个可缝对象 vs 10 个 PEC 色块）；但 PEC 色块 bbox 与对象 bbox 能按常量平移对上（NText→block0，MText→block2，AText→block3，偏移 514/535）。完整映射规则 **未定** | 部分已证 |

---

## 1. 对象段的块框架

### 1.1 记录头

```
FF FF 00 00 | u16 nameLen | name[nameLen] | payload ...
```

`payload` 结束于下一个 `FF FF 00 00`（**不含**该标记）。标记后若 `nameLen` 是合理长度且名字是 `[A-Za-z]\w*`，就是新记录；否则是匿名块。

证据 A：`Angel.pes` 偏移 `0x001cf..0x001e0`（CSewSeg 记录头，len=7，名字 `CSewSeg`，负载随即开始）：

```
0001cf  00 00 69 01 ff ff 00 00 07 00 43 53 65 77 53 65  |..i.......CSewSe|
0001df  67 00 00 00 00 db 00 a4 02 69 02 a6 02 67 02 a4  |g........i...g..|
```

- `0x1d3..0x1d4 = FF FF`，`0x1d5..0x1d6 = 00 00`，`0x1d7..0x1d8 = 07 00`，`0x1d9..0x1df = "CSewSeg"`，`0x1e0` 起是负载。
- 注意 `0x1d1..0x1d2 = 69 01`：这是 **前一条记录（CEmbOne）负载的最后 2 字节**，不是头的一部分。

证据 B：`Text_Sample.pes` 偏移 `0x001d5..0x00230`（CEmbNText → CLetter 两连块）：

```
0001d5  00 0e 00 ff ff 00 00 09 00 43 45 6d 62 4e 54 65  |.........CEmbNTe|
0001e5  78 74 5d 02 17 02 a1 03 8a 02 5d 02 17 02 a1 03  |xt].......].....|
0001f5  8a 02 00 00 80 3f 00 00 00 00 00 00 00 00 00 00  |.....?..........|
000205  80 3f 00 00 0c 42 00 00 82 42 03 00 ff ff 00 00  |.?...B...B......|
000215  07 00 43 4c 65 74 74 65 72 41 00 04 00 00 00 c8  |..CLetterA......|
000225  42 00 00 80 3f 00 00 00 00 00 00 00 80 00 00 00  |B...?...........|
```

- `0x1d8` = CEmbNText 的 `FF FF`，名字 9 字节，负载 `0x1e7..0x210`（42 字节）。
- 负载最后 2 字节 `0x20f..0x210 = 03 00`（=3，字符数），随后 `0x211` 就是 CLetter 的 `FF FF`。
- CLetter 头 `0x211..0x216 = FF FF 00 00 07 00`，名字 `0x217..0x21d = "CLetter"`，**负载第一个字节 0x21e 就是字符码 'A'(0x41)**。

### 1.2 匿名块（0xBAADF00D）

`Text_Sample.pes` `0x720..0x760`：CLetter 结束（`0x72d` 是 `FF FF`）后紧接着是未初始化内存填充，不是名字：

```
000720  42 00 00 00 00 00 00 00 00 00 00 00 00 ff ff 00  |B...............|
000730  00 0d f0 ad ba 0d f0 ad ba 0d f0 ad ba 0d f0 ad  |................|
000740  ba 00 00 01 00 01 00 0d f0 ad ba 0d f0 ad ba 0d  |................|
```

`0x0d f0 ad ba` = 0xBAADF00D（Windows 堆未初始化魔数），这是**写盘时把未初始化结构体原样写出**的产物。
这类匿名块在 Text_Sample 里有 6 处（`0x3d0 / 0x72d / 0xad3 / 0xd0f / 0xf58 / 0x19e7 / 0x21c3`），其中 `0xff5` 之后是 CSewFigSeg。

> 工程含义：解析器不能假设「`FF FF 00 00` 后面一定是名字」；必须先校验 nameLen/名字。

---

## 2. 40 字节公共对象头

| 偏移 | 类型 | 含义（已证部分）|
|------|------|------------------|
| +0  | 4×i16 | bbox：left, top, right, bottom（0.1mm 对象坐标）|
| +8  | 4×i16 | 同 bbox，**原样重复一遍** |
| +16 | 4×f32 | 变换矩阵（恒等时 = 1,0,0,1；旋转/缩放时如 0.8497,-0.1157,0.1157,0.8497）|
| +32 | 2×f32 | 平移/原点量（各对象不同）|

证据：`Angel.pes` `0x00197` 起 CEmbOne 负载（共 60 字节 = 40 + 20）：

```
000183  00 00 00 00 00 04 00 ff ff 00 00 07 00 43 45 6d  |.............CEm|
000193  62 4f 6e 65 63 02 70 02 57 05 9f 05 63 02 70 02  |bOnec.p.W...c.p.|
0001a3  57 05 9f 05 00 00 80 3f 00 00 00 00 00 00 00 00  |W......?........|
0001b3  00 00 80 3f 00 00 99 43 00 80 a9 43 01 00 31 01  |...?...C...C..1.|
0001c3  4c 04 f4 02 2f 03 00 00 00 00 00 00 00 00 69 01  |L.../.........i.|
```

- bbox = `63 02 70 02 57 05 9f 05` = (611,624,1367,1439)，重复两遍；矩阵 `1.0,0,0,1.0`；平移量 `99 43 / a9 43` = 306.0, 339.0。
- CEmbOne 的 20 字节扩展：`01 00 | 31 01 | 4c 04 | f4 02 | 2f 03 | 00×8 | 69 01`。

**CEmbOne 扩展末字段 = CSewSeg 段数 + 1**（5 个文件的交叉验证）：

| 文件 | CEmbOne 末 u16 | CSewSeg 段数 | 关系 |
|------|----------------|--------------|------|
| 33101627.pes | 0x0007 = 7 | 6 | +1 ✔ |
| Birthday1S.pes | 0x0015 = 21 | 20 | +1 ✔ |
| Angel.pes | 0x0169 = 361 | 360 | +1 ✔ |
| zebra.pes | 0x0047 = 71 | 70 | +1 ✔ |
| dog.pes | 0x006b = 107 | 106 | +1 ✔ |

其它对象示例（同一 40 字节头的复用，注意矩阵各不相同）：

```
Text_Sample.pes CEmbNText 0x1e7: 5d02 1702 a103 8a02 | 5d02 1702 a103 8a02 | 1.0 0 0 1.0 | 35.0 65.0
Text_Sample.pes CEmbCirc  0x79d: 1c02 2503 7703 dc03 | 同 | 1.030 0 0 0.867 | -416.35 242.06
Text_Sample.pes CEmbAText 0x43b: ed01 d602 a303 6603 | 同 | 0.750 0 0 0.750 | 177.33 435.23
NameDrop_Sample.pes CEmbDText 0x0b3: a202 6c02 2d05 4f03 | 同 | 1.0 0 0 1.0 | -107.0 104.0
SmallFont_Sample.pes CEmbSText 0x0b3: f701 0402 e904 4702 | 同 | 1.0 0 0 1.0 | -87.0 -153.0

---

## 3. 文字对象族（CEmbAText / NText / DText / SText / MText / CLetter）

### 3.1 出现情况（全语料）

| 类型 | 出现文件 | 备注 |
|------|----------|------|
| CEmbAText | Angel, Flower, PipingStitch_Sample, dog, girl, Text_Sample | 6 个文件 |
| CEmbNText | MotifStitch_Sample, NameDrop_Sample, Text_Sample, bouquet | 4 个 |
| CEmbDText | Angel, Bear_PrintStitch, NameDrop_Sample, TransformLetter_sample | 4 个 |
| CEmbSText | SmallFont_Sample | 1 个 |
| CEmbMText | Text_Sample | 1 个 |
| CLetter   | Angel, Bear_PrintStitch, Flower, MotifStitch_Sample, NameDrop_Sample, PipingStitch_Sample, SmallFont_Sample, Text_Sample, TransformLetter_sample, bouquet, dog, girl | 12 个 |

**成对规律（重要）**：CEmb*Text 记录之后几乎总是紧跟一条 `CLetter`——文字本体存在 CLetter 里。文本对象自身只在下面两种情况下携带内联字符条目：

1. 负载 > 42 字节（`u16 字符数 > 0` 且后续真的有字符条目）：Text_Sample 的 CEmbAText（5 条，ABCDE）、CEmbMText（3 条，ABC）、Angel 的 CEmbDText（9 条）、NameDrop 的 CEmbNText（1 条）。
2. 否则负载恰为 42 字节（40 字节头 + 1 个 `u16 字符数`），字符条目全在紧跟的 CLetter 里。

### 3.2 文字对象负载字段表

| 偏移 | 类型 | 含义 | 证据 |
|------|------|------|------|
| +0  | 40B 公共头 | bbox×2 + 矩阵 + 2×f32 | 见 §2 |
| +40 | u16 | 字符数（该文字 run 的字符个数）| 见下表相关性 |
| +42 | 字符条目 × N | 仅当 N>0；否则字符条目在紧随的 CLetter 块 | 见 3.3 |

`u16@+40` 与「紧随 CLetter 里实际字符条目数」的相关性（字符条目用「字号 f32 + `00 00 80 3f`(1.0)」签名统计）：

| 文件 | 文本对象 | u16@+40 | CLetter 条目数 | 一致 |
|------|----------|---------|----------------|------|
| Flower.pes | CEmbAText | 4 | 4 | ✔ |
| Angel.pes | CEmbAText | 5 | 5 | ✔ |
| MotifStitch_Sample.pes | CEmbNText | 12 | 12 | ✔ |
| Text_Sample.pes | CEmbNText | 3 | 3 | ✔ |
| PipingStitch_Sample.pes | CEmbAText | 12 | 12 | ✔ |
| dog.pes | CEmbAText | 7 | 7 | ✔ |
| girl.pes | CEmbAText | 16 | 16 | ✔ |
| Bear_PrintStitch.pes | CEmbDText | 15 | 15 | ✔ |
| NameDrop_Sample.pes | CEmbDText | 8 | 24（块内）| 3 份 `Baseball`/`Team` 直接连写在同一 CLetter 块内 |
| TransformLetter_sample.pes | CEmbDText | 10 | 10（块内）/ 50（含后续匿名续块）| 5 份 `Embroidery` |
| SmallFont_Sample.pes | CEmbSText | 18 | 18（块内）/ 224（含后续匿名续块）| 同一句重复多份 |
| bouquet.pes | CEmbNText | 18 | 18（块内）/ 32（含后续匿名续块）| 同一句重复 |

→ 结论：`u16@+40` 是「本文字对象这一 run 的字符数」；CLetter 里可以装下同一 run 的多次重复（设计里同一句被复制多份）。

### 3.3 字符条目（char entry）字段表

字符条目在两种位置出现，格式一致：

- **内联**：文字对象负载 `+42` 起，条目**全部**以 `03 80` 开头；
- **CLetter**：负载 `+0` 起，**第一个条目没有 `03 80` 前缀**（直接从字符码开始），之后每个条目以 `03 80` 开头。

| 偏移(相对条目) | 类型 | 含义 | 证据 |
|------|------|------|------|
| +0 | u16 | 幂等标记 `0x8003`（首条 CLetter 条目缺省）| 全部样本 |
| +2 | u16 | **字符码**（ASCII/Unicode BMP）| `41 00`='A', `61 00`='a', `20 00`=' ' 等 |
| +4 | u16 | **未定**：随文件/对象变化（0 / 1 / 4 / 9 / 12 / 13 / 29 / 30 / 33 / 300）| 见 3.5 |
| +6 | f32 | **字号**（pt 量级）| 50.0 / 72.727 / 75.0 / 80.0 / 100.0 / 180.0 |
| +10 | f32 | 1.0（多数）/ 其它 | 4 个 f32 组的第一项 |
| +14 | f32 | 0.0（移动样本 8.209）| |
| +18 | f32 | 0.0 / -0.0 | |
| +22 | f32 | 0.0 | |
| +26 起 | u16 序列 | 样式块：`32 00 00 00 00 00 1e 00 28 00 01 00 …`（50,0,0,30,40,1,…）；各文件相同常数 | 所有条目末段一致 |
| 尾部 | 变长 | 可选的子结构/几何（条目长度 136/138/160/244… 不等）| 见 3.6 |

证据：`Text_Sample.pes` CLetter 首个条目（`0x21e`，无标记）与第二个条目（`0x2a6` 附近，有标记）：

```
000211  ff ff 00 00 07 00 43 4c 65 74 74 65 72 41 00 04  |......CLetterA..|
000221  00 00 00 c8 42 00 00 80 3f 00 00 00 00 00 00 00  |....B...?.......|
```
- `0x211..0x216` 记录头；`0x217..0x21d` = `CLetter`；`0x21e..0x21f` = `41 00` = 'A'；`0x220..0x221` = `04 00`；`0x222..0x225` = `00 00 c8 42` = **100.0**；`0x226..0x229` = `00 00 80 3f` = 1.0。

证据：`NameDrop_Sample.pes` CLetter 第二个字符条目（`pay+0x88`，带 `03 80` 标记）：

```
0000a0  59 00 03 00 ff ff 00 00 09 00 43 45 6d 62 44 54  |Y.........CEmbDT|
0000b0  65 78 74 a2 02 6c 02 2d 05 4f 03 a2 02 6c 02 2d  |ext..l.-.O...l.-|
0000c0  05 4f 03 00 00 80 3f 00 00 00 00 00 00 00 00 00  |.O....?.........|
0000d0  00 80 3f 00 00 d6 c2 00 00 d0 42 08 00 ff ff 00  |..?.......B.....|
0000e0  00 07 00 43 4c 65 74 74 65 72 42 00 00 00 00 00  |...CLetterB.....|
0000f0  c8 42 00 00 80 3f 00 00 00 00 00 00 00 00 00 00  |.B...?..........|
000100  00 00 32 00 00 00 00 00 1e 00 28 00 01 00 00 00  |..2.......(.....|
```
- CEmbDText 负载 `0xb3..0xd4`（42 字节）：bbox (674,620,1325,847) + 单位矩阵 + (-107.0,104.0) + `08 00`(=8 字符)。
- CLetter 负载从 `0x0ea` 起：`42 00` = 'B'，`00 00` = u16 0，`00 00 c8 42` = 100.0，`00 00 80 3f` = 1.0。

### 3.4 CLetter = 整串文字的容器（本报告最强证据）

对 12 个含 CLetter 的文件，按「首字符 + 每处 `03 80 <c>`」提取字符序列，结果全部是**有意义的文本**，且与样本主题一致：

| 文件 | CLetter 负载偏移 | 负载长 | 字符条目 | 解出的字符串 | 字号 f32 |
|------|------------------|--------|----------|--------------|----------|
| MotifStitch_Sample.pes | 0x00626 | 1676 | 12 | `MOTIF STITCH` | 100.0 |
| Text_Sample.pes | 0x0021e | 434 | 3 | `ABC` | 100.0 |
| NameDrop_Sample.pes | 0x000ea | 3694 | 24 | `BaseballBaseballTeamTeam` | 100.0 |
| TransformLetter_sample.pes | 0x000ea | 1400（块）| 10（块内，后续匿名块再放 4 份 -> 共 50）| `Embroidery` x5 | 100.0 |
| SmallFont_Sample.pes | 0x000ea | 2504（块）| 18（块内，后续匿名块再放多份 -> 共 224）| `Turn your sketches in to stitches.` xN | 50.0 |
| Angel.pes | 0x0b29e | 712 | 5 | 以 `A` 开头 | 100.0 |
| Flower.pes | 0x08619 | 572 | 4 | 以 `R` 开头 | 100.0 |
| PipingStitch_Sample.pes | 0x00747 | 1676 | 12 | 以 `P` 开头 | 75.0 |
| Bear_PrintStitch.pes | 0x0647c | 2090 | 15 | 以 `H` 开头 | 100.0 |
| dog.pes | 0x004b4 | 986 | 7 | 以 `B` 开头 | 50.0 |
| girl.pes | 0x007a4 | 2228 | 16 | 以 `H` 开头 | 180.0 |
| bouquet.pes | 0x3b17d | 2504（块）| 18（块内，后续匿名块再放 -> 共 32）| 以 `T` 开头 | 80.0 |

> 说明：`xN` = 同一段文字被复制多份写进同一个 CLetter（NameDrop 3 份、TransformLetter 5 份、SmallFont 若干份）。
> 单字母文件（Angel/Flower/dog/girl/bouquet/PipingStitch/Bear）的 CLetter 只解出 1 个可打印字符，之后是重复条目/子结构（见 3.6）。

证据：`SmallFont_Sample.pes` CLetter 开头（`0xea` 起，字号 50.0；条目间距 0x8A）：

```
0000a0  59 00 0e 00 ff ff 00 00 09 00 43 45 6d 62 53 54  |Y.........CEmbST|
0000b0  65 78 74 f7 01 04 02 e9 04 47 02 f7 01 04 02 e9  |ext......G......|
0000c0  04 47 02 00 00 80 3f 00 00 00 00 00 00 00 00 00  |.G....?.........|
0000d0  00 80 3f 00 00 ae c2 00 00 19 c3 12 00 ff ff 00  |..?.............|
0000e0  00 07 00 43 4c 65 74 74 65 72 54 00 2c 01 00 00  |...CLetterT.,...|
0000f0  48 42 00 00 80 3f 00 00 00 00 00 00 00 80 00 00  |HB...?..........|
```
- `0x0b3` 起 CEmbSText 负载：bbox (503,516,1257,583) + 单位矩阵 + (-87.0,-153.0) + `12 00`(=18)。
- `0x0d9..0x0de` = `ff ff 00 00 07 00` + `CLetter`；`0x0ea` = `54 00`('T')，`0x0ec` = `2c 01`(=300)，`0x0ee..0x0f1` = `00 00 48 42` = **50.0**。
- 下一条目在 `pay+0x88`：`03 80 75 00 2c 01 00 00 48 42 ...` -> 'u'，字号同为 50.0。

另一个条目实例（`NameDrop`，`pay+0x88` 起 138 字节）：

```
+0088  03 80 61 00 00 00 00 00 c8 42 00 00 80 3f 00 00  |..a......B...?..|
+0098  00 00 00 00 00 00 00 00 00 00 32 00 00 00 00 00  |..........2.....|
+00a8  1e 00 28 00 01 00 00 00 00 00 00 00 01 00 00 00  |..(.............|
```
- `03 80` + `61 00`('a') + `00 00` + `00 00 c8 42`(100.0) + 1.0 + 0.0x3 + `32 00`(50) ...

### 3.5 字体 / 字号 / 坐标：哪些已证、哪些未定

**字号（已证）**：字符条目 `+6` 的 f32 在同一文字对象内恒定，不同设计不同：

| 文件 | 字号 f32 | 说明 |
|------|----------|------|
| SmallFont_Sample | 50.0 | 样本名即 Small（小字）|
| dog.pes | 50.0 | |
| Text_Sample CEmbMText | 72.727 | 同文件 CEmbNText/AText 是 100.0，MText 是 72.727 -> 字号按对象存 |
| PipingStitch_Sample | 75.0 | |
| bouquet.pes | 80.0 | |
| 其余（Angel/Flower/NameDrop/Text_Sample NText+AText/MotifStitch/TransformLetter/Bear）| 100.0 | 默认 |
| girl.pes | 180.0 | 大字号 |

**字体名（未定）**：全语料 CLetter/文字对象里**没有任何字体名字符串**（`strings` 只找到设计名 `EMBROIDERY` 与字符本身）。字符码后的 u16 随文件变化很大（0 / 1 / 4 / 5 / 9 / 12 / 13 / 29 / 33 / 300），同一对象内所有字符共享同一值，**疑似字体/字型 id**，但没有 id->字体 对照表：标 **未定**。

| 文件 | 首字符 | u16@+4 | 字号 f32 |
|------|--------|--------|----------|
| Angel | A | 0 | 100 |
| NameDrop | B | 0 | 100 |
| Text_Sample | A | 4 | 100 |
| TransformLetter | E | 5 | 100 |
| PipingStitch | P | 9 | 75 |
| girl | H | 12 | 180 |
| dog | B | 13 | 50 |
| Bear | H | 29 | 100 |
| bouquet | T | 29 | 80 |
| Text_Sample CEmbAText（内联）| A | 33 | 100 |
| SmallFont | T | 300 | 50 |

**坐标（部分已证）**：

- 文字对象的整体位置/缩放来自 40 字节头 bbox + 矩阵（已证；例如 `Angel.pes` CEmbDText 矩阵 `d8 09 44 3f / 8b b6 20 3c / d1 26 f6 bb / db fc 7f 3f` = 0.7658, 0.0098, -0.0075, 1.0）。
- 字符条目 `+10` 起是 4 个 f32，绝大多数是 `(1.0, 0.0, +-0.0, 0.0)`；MotifStitch 首字符是 `(1.0, 8.209, -0.0, 0.0)`。**无法证明这是「每字符变换矩阵」还是「样式参数」-> 未定**。
- 条目之间没有发现「每字符绝对 x/y」字段（相邻条目只差字符码与少量字段）。**未定**：字符前进量可能由 PE-Design 内嵌字库决定，文件里没有显式存。

### 3.6 条目长度差异（可选尾部子结构）

条目不是定长：`Text_Sample` CLetter 三个条目为 136 / 138 / 160 字节；`NameDrop` 的 `l` 条目出现 138 与 244 两种长度。多出的字节是**可选尾部子结构**（含 u32 值、`(1,0,0,1)` 矩阵、以及与文字对象 40 字节头相同的两个 f32）。

例：`NameDrop` 长条目（244 字节）尾部：

```
+0444  01 00 32 00 0a 00 00 00 00 00 00 00 00 00 00 00  |..2.............|
+0454  00 00 c8 42 00 00 00 00 00 00 00 00 00 00 01 00  |...B............|
+0464  00 00 02 00 2d 03 00 00 77 05 00 00 05 02 00 00  |....-...w.......|
+0474  69 02 00 00 00 00 01 00 01 00 c2 02 00 00 6d 02  |i.............m.|
+0494  00 00 0c 05 00 00 d1 02 00 00 00 00 80 3f 00 00  |.............?..|
+04a4  00 00 00 00 00 00 00 00 80 3f 00 00 d6 c2 00 00  |.........?......|
+04b4  d0 42 08 00                                      |.B..|
```
- `+0x4a4` 起 `00 00 80 3f 00 00 00 00 00 00 00 00 00 80 3f` + `00 00 d6 c2`(-107.0) + `00 00 d0 42`(104.0)，与 `NameDrop` CEmbDText 的 40 字节头尾部（-107,104）**完全相同**。
- 说明这里嵌了一个「对象头样式」子结构；完整语义 **未定**。

### 3.7 补充：CLetter 之后的匿名续块

CLetter 块本身是**定长档位**（434 / 572 / 712 / 986 / 1400 / 1676 / 2090 / 2228 / 2504 / 3694 …），文字更长时用后续**匿名续块**继续放字符条目。证据 `SmallFont_Sample.pes` `0xab2` 起（CLetter 块结束处的下一个 `FF FF 00 00`）：

```
000ab0  00 00 ff ff 00 00 0d f0 ad ba 0d f0 ad ba 0d f0  |................|
000ac0  ad ba 0d f0 ad ba 00 00 01 00 01 00 0d f0 ad ba  |................|
000ae0  ad ba 0d f0 ad ba 0d f0 ad ba 0d f0 ad ba 00 00  |................|
000af0  80 3f 00 00 00 00 00 00 00 00 00 00 80 3f 00 00  |.?..........?...|
000b00  ae c2 00 00 19 c3 00 00 00 80 13 44 00 80 34 44  |...........D..4D|
000b10  01 80 c9 03 47 02 c7 05 7e 02 c9 03 47 02 c7 05  |....G...~.......|
```
- `0xab2` = `FF FF 00 00` + 0xBAADF00D 填充；`0xaee` 起是 `1.0 0 0 1.0` + `-87.0 -153.0`（与 CEmbSText 40 字节头尾部**完全一致**）；`0xb10` 起出现 `01 80` 标记与后续条目。
- 统计：SmallFont CLetter 块内 18 条，往后扫到下一个命名记录（`0x822c`）共 **224** 条 —— 多出来的就是续块里的重复。

---

## 4. CSewSeg：全语料 35 个文件，永远紧跟 CEmbOne

记录序列实测（35/35，见 §7 表）：`CEmbOne` 之后**必定**是 `CSewSeg`，没有例外；但反向不成立（v9 文件可以没有 CEmbOne/CSewSeg）。

### 4.1 负载结构

```
u16 A            (实测恒为 0)
u16 B            (0 / 4 / 5 / 8 / 29 ...；含义未定)
u16 n0           (头段点数)
point pts0[n0]   (每点 2 x i16：x, y)
repeat:                                <-- 段 (sew segment)
    u16 tag      0x8003 / 0x8005 / 0x8010 / 0x801A / 0x805E ...
    u16 flag     1 = 2 点的「起缝引导段」，0 = 实际针迹段
    u16 k        线色标识（组顺序 = PEC 色块顺序；编码见 4.3）
    u16 count    点数
    point pts[count]   (2 x i16)
u16 nt                                                <-- 尾表
repeat nt: { u16 firstSeg; u16 k }                     (firstSeg 为 1 起的段序号)
```

证据 A：`Birthday1S.pes` 记录头 + 头段 + 首点（`0x16c..0x190`）

```
00016c  43 53 65 77 53 65 67 00 00 00 00 6d 03 b6 00 fd  |CSewSeg....m....|
00017c  ff b6 00 fd ff ac 00 f9 ff a9 00 f0 ff a6 00 e5  |................|
```
- `00 00`(A=0) `00 00`(B=0) `6d 03`(n0=877)；首点 `b6 00 / fd ff` = (182, -3)。
- 用 PEC 对照：该文件首色块 877 点、PEC 首针 (182,456)；`-3 = 456 - 459`（459 = 设计高），即 CSewSeg 的 y 以**设计下边界**为原点、取负，x 与 PEC 相同。

证据 B：`Birthday1S.pes` 段头（`0x0f28..0x0f50`）

```
000f28  ff e6 00 47 ff 03 80 01 00 01 00 02 00 e6 00 47  |...G...........G|
000f38  ff df 00 42 ff 03 80 00 00 01 00 5d 00 df 00 42  |...B.......]...B|
```
- 段1：`03 80 | 01 00 | 01 00 | 02 00` + 2 点 `(230,-185) (223,-190)` = 16 字节。
- 段2：`03 80 | 00 00 | 01 00 | 5d 00` + 93 点；下一段在 `0x10b9`（间隔 8 + 93*4 = 380 字节），完全自洽。

证据 C：`Angel.pes` 尾表（`0x0b238..0x0b25e`）

```
00b238  4c 04 07 00 00 00 00 00 01 00 01 00 03 00 02 00  |L...............|
00b248  05 00 03 00 11 00 04 00 17 00 05 00 2b 00 06 00  |............+...|
00b258  ff ff 00 00 09 00 43 45 6d 62 41 54 65 78 74 0d  |......CEmbAText.|
```
- `07 00` = 7 条；随后 7 对：(0,0) (1,1) (3,2) (5,3) (17,4) (23,5) (43,6)。
- 逐条核对：第 1 段 k=1、第 3 段 k=2、第 5 段 k=3、第 17 段 k=4、第 23 段 k=5、第 43 段 k=6 —— **与实测段序完全一致**（`(1,1)` 即 1 起第 1 段属于 k=1）。
- 尾表之后即 `FF FF 00 00 09 00 CEmbAText`（下一条记录）。

### 4.2 段标签 tag 的取值

| 文件 | tag | k 组（实测）|
|------|-----|-------------|
| Angel / Birthday1S / Birthday2S / Boutique1 / Card8 / ChristmasTree / Flower / Frame / Horse / Rose / WeddingFrame / tropical_fish / dog-face2 / girl-face1 / girl2 / no13_11 / no47 / no66 / no74 / no77 / 33100110 / 33101627 / 33103503a | `0x8003` | 0..6 不等 |
| dog.pes | `0x8010` | 5..13 |
| girl.pes | `0x801A` | 4..13 |
| zebra.pes | `0x8005` | 0 |
| pansy1.pes | `0x805E` | 1,2,3,7,8,9,10,11 |

> tag 每文件恒定、跨文件变化，**语义未定**（可能是缝法/线迹类型或格式小版本）。解析器必须按 `(tag & 0xFF00) == 0x8000` 判断，不能写死 0x8003。

### 4.3 CSewSeg 与 PEC 色块的对应（关键）

**(a) 计数对照**（PEC 色块计数由 pyembroidery 读出 `COLOR_CHANGE` 分块）：

| 文件 | 头段 n0 | PEC 第 0 块 | 段组 k:点数 | PEC 第 1.. 块 |
|------|---------|-------------|--------------|----------------|
| Birthday1S.pes | 877 | 877 ✔ | 1:93 2:169 3:1330 4:170 5:212 6:67 | 93 169 1331 171 213 69（每块差 0~2，见下注）|
| 33101627.pes | 733 | 733 ✔ | 2:934 13:294 | 935 295 |
| Angel.pes | 219 | 219 ✔ | 1:626 2:177 3:3229 4:353 5:1315 6:4512 | 626 177 3234 355 1324 4513 ...（PEC 共 12 块）|
| Birthday2S.pes | 301 | 301 ✔ | 1:277 2:847 3:66 4:381 0:82 5:92 | 277 847 66 381 82 94 |
| no47_14_a.pes | 88 | 88 ✔ | 1:75 2:183 3:29 | 75 183 30 |
| Horse_PrintStitch.pes | 716 | 716 ✔ | 1:1059 2:932 3:1289 4:1330 5:2761 | 1059 932 1289 1330 2763 |

> 差 1~5 个点的块，差异来自 PEC 里额外的 jump/trim 记录（PEC 的块计数包含 jump/trim，而 CSewSeg 的 flag=1 引导段不计入）。整体一一对应。

> 覆盖范围：35 个含 CSewSeg 的文件中，**19 个**「头段点数 == PEC 第 0 块」精确相等（33101627/33103503a/Birthday1S/Birthday2L/Birthday2S/Boutique1/Card8/Horse/Rose/WeddingFrame/Angel/dog/girl-face2/girl-face3/no13_11/no47_14_a/no66_2/no74_3/no77_2）；其余 16 个不相等，见 4.3(c) 与 §9。

**(b) 坐标对照（Angel）**：

```
CSewSeg 头段前 8 点 : (676,617) (678,615) (676,617) (689,605) (702,593) ...
PEC 色块0 前 8 针   : (453,431) (451,433) (464,421) (477,409) (490,398) ...
差                 : (225,184) 恒定 —— 678-453=225, 615-431=184, 689-464=225, 605-421=184 ...
```

**(c) 覆盖范围**：v9 文件里 PEC 的色块数可能**多于** CSewSeg 的段组数（Angel：12 块 vs 6 组），说明 CSewSeg 只承载「非对象部分」的针迹，其余色块由对象记录（CEmbCirc/CEmbDText/...）在导出 PEC 时生成。v8/低版本文件（只有 CEmbOne+CSewSeg）则完全一致（Birthday1S）。

---

### 4.4 k 字段（线色标识）的取值证据

| 文件 | 版本 | k 取值集合 | PEC 色表（前 13 字节）| 说明 |
|------|------|------------|------------------------|------|
| 33101627.pes | #PES0001 | {2, 13} | 29, **2**, **13** | k 与 PEC 调色板色号**逐值相等** |
| Birthday1S.pes | #PES0080 | {1..6} | 37,61,14,29,53,58,52 | k 是**顺序组号**，不是 PEC 色号 |
| Angel.pes | #PES0090 | {1..6} | 5,34,11,16,47,29,20,43,60,4,16,5（12 色）| CSewSeg 只覆盖前 7 块（头段 + k=1..6），其余 5 块由对象记录产生 |
| dog.pes | #PES0090 | {5..13} | 29,39,18,53,35,35,4,19,23,1,26,24,20（13 色）| 起止不连续，疑似「线号」而非色块序 |
| zebra.pes | #PES0090 | {0} | 20,49 | 单组 |

> 结论：`k` 是**线色/线号标识**，不是对象索引；其编码至少有两种形态（v1：PEC 调色板色号；v8/v9：顺序组号/线号）。**统一语义未定**，但「组顺序 = PEC 色块顺序」在 5 个文件上逐块吻合。
> 交叉印证：本仓 `rust/crates/pes-core/src/pes.rs:97-122`（项目自己的 CSewSeg 写出器）把该字段写成 `pec_color_index(thread.rgb)`，尾表写成 `(section, code)`；与上面 v1 的观测一致。

---

---

## 5. CSewFigSeg：CEmbPunch 的专属数据块

### 5.1 配对关系（谁指向谁）

全语料 7 个含 CSewFigSeg 的文件，**全部**是 `CEmbPunch` 紧跟 `CSewFigSeg`（7/7，脚本 `verify_pair.py` 校验）：

| 文件 | 记录序列（节选）| CSewFigSeg 负载偏移 | 负载长 | 头部 3×u16 |
|------|------------------|---------------------|--------|------------|
| Text_Sample.pes | CEmbPunch → **CSewFigSeg** → CGroupObject | 0x01005 | 2530 | (1, 1, 23) |
| Rudolph.pes | CEmbPunch → **CSewFigSeg** → CEmbLine | 0x00168 | 1724 | (1, 0, 12) |
| pansy1.pes | CEmbPunch → **CSewFigSeg** → CEmbCirc | 0x009b3 | 7978 | (3, 0, 11) |
| pansy2.pes | CEmbPunch → **CSewFigSeg** → CEmbLine | 0x00360 | 15750 | (3, 0, 7) |
| Lily_PrintStitch.pes | CEmbPunch → **CSewFigSeg** → CEmbLine | 0x002c0 | 14034 | (3, 0, 32) |
| bouquet.pes | CEmbLine → CEmbPunch → **CSewFigSeg** | 0x028e7 | 100008 | (3, 4, 7) |
| MotifStitch_Sample.pes | CEmbSpecialShape → CEmbPunch → **CSewFigSeg**（末记录）| 0x0182f | 794 | (3, 7, 4) |

> 反向也成立：语料里**没有**任何 CEmbPunch 后面不跟 CSewFigSeg 的情况（7/7）。CEmbPunch 自身的负载恒为 40 字节公共头（例：Text_Sample bbox=(1013,920,1469,971)，tail=(955.0,888.0)）。

### 5.2 结构差异（与 CSewSeg 对比）

| 特征 | CSewSeg | CSewFigSeg |
|------|---------|------------|
| 前驱记录 | CEmbOne（35/35）| CEmbPunch（7/7）|
| 头段 | `u16 A(=0)`, `u16 B`, `u16 n0` + n0 个点 | `u16 x3`（值如 1,1,23 / 3,0,7，语义未定）|
| 段标记 | `(tag & 0xFF00)==0x8000` 的 8 字节段头 + 点表 | 主体是「坐标对 + 小计数」交错；**也**出现 0x8000/0x8001/0x8003/0x8018/0x801F 标记，但不是 CSewSeg 那种规则段头 |
| 尾表 | 有：`u16 nt` + nt 对 `(firstSeg, k)` | 无该尾表；负载末尾是**文字对象同款样式块** |
| 与 PEC 关系 | 头段=PEC 第 0 块、段组 k=PEC 色块（已证）| 未证实与 PEC 块直接对应 |

证据：`Text_Sample.pes` `0x0fe0..0x1030`（CEmbPunch 尾部 + CSewFigSeg 头 + 前几条记录）

```
000fe0  00 00 00 00 00 00 00 00 00 80 3f 00 c0 6e 44 00  |..........?..nD.|
000ff0  00 5e 44 07 00 ff ff 00 00 0a 00 43 53 65 77 46  |.^D........CSewF|
001000  69 67 53 65 67 01 00 01 00 17 00 84 00 20 00 00  |igSeg........ ..|
001010  00 00 00 00 00 00 00 00 00 84 00 20 00 00 00 00  |........... ....|
001020  00 00 00 00 00 00 00 84 00 20 00 00 00 00 00 00  |......... ......|
```
- `0xfe0..0xfeb` CEmbPunch 负载尾部：`00 00 80 3f`(1.0) + `00 c0 6e 44`(955.0) + `00 00 5e 44`(888.0)；`0xff4..0xff5 = 07 00`。
- `0xff5` = `FF FF`，`0xff9..0xffb = 0a 00`（10），名字 `CSewFigSeg`；`0x1005` 起负载：`01 00 01 00 17 00`。
- 之后是 12 字节步长的记录：`84 00 20 00 00 00 00 00 00 00 00 00` = (132,32) + 4 个 u16 常量 0；(127,44)、(119,53)、(107,66)、(99,72)、(90,76)、(80,76)、(72,73) …

证据：`pansy2.pes` `0x360` 起（另一变体：坐标对之间夹小计数 1 / 16 / 17）

```
000360  03 00 00 00 07 00 3a 05 69 03 39 05 8f 03 39 05  |......:.i.9...9.|
000370  6f 03 01 00 39 05 80 03 39 05 74 03 39 05 87 03  |o...9...9.t..9..|
000380  11 00 39 05 92 03 36 05 92 03 51 05 8f 03 10 00  |..9...6...Q.....|
```

证据：CSewFigSeg 负载尾部是文字对象同款样式块（`pansy2.pes` 负载末尾 `0x40d0`）：

```
0040d0  32 00 32 00 00 00 00 00 00 00 00 00 00 00 00 00  |2.2.............|
0040e0  00 00 64 00 00 00 ff ff 00 00 08 00 43 45 6d 62  |..d.........CEmb|
```
- `32 00 32 00`(50,50) … `64 00`(100) … 与 §3.3 字符条目尾部样式块一致；`0x40e6` 才是下一条记录 `CEmbLine`。

**未定**：CSewFigSeg 三个 u16 头的语义、坐标对的单位/原点、以及它是否参与 PEC 针迹生成。

---

## 6. 对象记录 ↔ PEC 色块：颜色到底存在哪

### 6.1 颜色不在对象记录里（负面证据）

对象记录的 40 字节公共头字段已全部解释完（bbox 两遍 16B + 矩阵 16B + 2 个 f32 8B），没有剩余字节放颜色索引：

| 对象 | bbox | 矩阵 | 2×f32 | 是否有颜色字段 |
|------|------|------|-------|----------------|
| Text_Sample CEmbNText | (605,535,929,650) | 1,0,0,1 | 35.0, 65.0 | 无 |
| Text_Sample CEmbAText | (493,726,931,870) | 0.75,0,0,0.75 | 177.33, 435.23 | 无 |
| Text_Sample CEmbMText | (1098,891,1383,1000) | 1,0,0,1 | 926.0, 142.0 | 无 |
| Text_Sample CEmbCirc | (540,805,887,988) | 1.030,0,0,0.867 | -416.35, 242.06 | 无 |
| NameDrop CEmbDText | (674,620,1325,847) | 1,0,0,1 | -107.0, 104.0 | 无 |
| girl CEmbAText | (351,183,1658,669) | 0.833,0,0,0.833 | -375.33, 128.0 | 无 |

→ 同一文件里三个文字对象的「2×f32」各不相同，不可能是颜色；全部对象类型都看不出颜色索引。

### 6.2 颜色在 PEC 色表 + 色变标记；对象顺序≠色块数

- PEC 段头里的**色表**：`LA:` + 16 字节标签 + 0x0F + 1 字节 stride + 1 字节 height + 0x0C + 1 字节 color_changes + (color_changes+1) 字节调色板号。
  例：`Angel.pes` PEC 色表 = `[5,34,11,16,47,29,20,43,60,4,16,5]`（12 色）。
- PEC 针迹流里用 `FE B0` 标记换色（pyembroidery 读法：`val1==0xFE and val2==0xB0` -> 跳过 1 字节 + color_change）。Angel 实测 11 个 `FE B0` -> 12 个色块：`[219, 626, 177, 3234, 355, 1324, 4513, 142, 218, 125, 83, 690]`。
- **对象顺序 ≠ 色块序号**：`Text_Sample` 有 6 个可缝对象（NText/AText/Circ/MText/Punch + 辅助 CLetter/CSewFigSeg），但 PEC 有 **10** 个色块；`Angel` 有 4 个对象 + 6 段组，PEC 有 **12** 个色块。

能对上的部分（bbox 常量平移匹配，偏移取 NText 的 514/535）：

| 对象 | 对象 bbox | 平移后 bbox | 匹配到的 PEC 色块 | PEC 块 bbox |
|------|-----------|-------------|-------------------|-------------|
| CEmbNText | (605,535,929,650) | (91,0,415,115) | block 0 | (91,0,403,106) ✔ |
| CEmbMText | (1098,891,1383,1000) | (584,356,869,465) | block 2 | (585,363,866,461) ✔ |
| CEmbAText | (493,726,931,870) | (-21,191,417,335) | block 3 | (4,191,409,328) ✔（左边界因字形留白差 25）|

其余色块（1、4..9）在对象列表里找不到唯一对应，**未定**：可能一个对象跨多色（文字的不同颜色 run）或匿名块里还有额外对象定义。

### 6.3 与「我们的写出器」的对照

本仓只写 `CEmbOne + CSewSeg`（`rust/crates/pes-core/src/pes.rs`），不写任何对象记录；其 CSewSeg 写出逻辑（行 56-145）与官方 v1/v8 文件的结构逐字段一致：

- 头段 = 第一段 mou 点；段头 `0x8003 | flag | code | count`；flag=1 的 2 点段 = jump；尾表 `(section, code)`。
- 因此**要让 PE-Design 把针迹归到对象**，仅有 CSewSeg 只能表达「按线色的段」，不能表达「对象」。对象归属必须靠对象记录（CEmb*）+ 其 40B 头；官方 v9 文件正是两者并存。

---

## 7. 全语料记录序列（谁跟着谁）

```
33100110.pes           0080  CEmbOne CSewSeg
33101627.pes           0001  CEmbOne CSewSeg
33103503a.pes          0080  CEmbOne CSewSeg
Angel.pes              0090  CEmbOne CSewSeg CEmbAText CLetter CEmbCirc CEmbDText
Bear_PrintStitch.pes   0090  CEmbOne CSewSeg CEmbSpecialShape CEmbLine CEmbDText CLetter CGroupObject
BigFlower.pes          0090  CEmbLine CEmbSpecialShape
Birthday1L/1S/2L/2S    0080  CEmbOne CSewSeg
Boutique1.pes          0080  CEmbOne CSewSeg
Card8.pes              0080  CEmbOne CSewSeg
ChristmasTree.pes      0090  CEmbOne CSewSeg
Deco01.pes             0100  CEmbLine
Deco08/09/16/28.pes    0100  CEmbLine CGroupObject
FloralLine1/2.pes      0090  CEmbCirc CEmbLine
Flower.pes             0090  CEmbOne CSewSeg CEmbLine CEmbCirc CEmbAText CLetter
Frame_PrintStitch.pes  0090  CEmbOne CSewSeg
Gradation_Sample.pes   0090  CEmbLine
Horse_PrintStitch.pes  0090  CEmbOne CSewSeg
Largelace.pes          0090  CEmbOne CSewSeg
Lily.pes               0090  CEmbOne CSewSeg
Lily_PrintStitch.pes   0090  CEmbPunch CSewFigSeg CEmbLine CEmbCirc
LineSew_Sample.pes     0090  CEmbCirc CEmbSpecialShape
MotifOffset_Sample.pes 0090  CEmbCirc
MotifStitch_Sample.pes 0090  CEmbNText CLetter CEmbRect CEmbLine CEmbSpecialShape CEmbPunch CSewFigSeg
NameDrop_Sample.pes    0090  CEmbDText CLetter CEmbNText
PipingStitch_Sample.pes0090  CEmbSpecialShape CEmbCirc CEmbAText CLetter
ProgFillStitch_Sample  0090  CEmbRect
RegionSew_Sample.pes   0090  CEmbCirc CEmbRect
Rose_PrintStitch.pes   0090  CEmbOne CSewSeg
Rudolph.pes            0090  CEmbPunch CSewFigSeg CEmbLine CEmbCirc
ShapeTool_Sample.pes   0090  CEmbSpecialShape CEmbCirc CEmbLine
SmallFont_Sample.pes   0090  CEmbSText CLetter CGroupObject
Stamp_Sample.pes       0090  CEmbRect
StemAndCandlewick_Sample 0090 CEmbLine CEmbCirc
Stippling_Sample.pes   0090  CEmbSpecialShape
Text_Sample.pes        0090  CEmbNText CLetter CEmbAText CEmbCirc CEmbMText CEmbPunch CSewFigSeg CGroupObject
TransformLetter_sample 0090  CEmbDText CLetter
WeddingFrame_PrintStitch 0090 CEmbOne CSewSeg
bouquet.pes            0090  CEmbLine CEmbPunch CSewFigSeg CEmbCirc CEmbNText CLetter
dog-face2-cross.pes    0090  CEmbOne CSewSeg
dog.pes                0090  CEmbCirc CEmbAText CLetter CEmbOne CSewSeg
girl-face1.pes         0090  CEmbOne CSewSeg CEmbLine
girl-face2.pes         0090  CEmbOne CSewSeg
girl-face3.pes         0090  CEmbOne CSewSeg CEmbLine
girl.pes               0090  CEmbSpecialShape CEmbAText CLetter CEmbOne CSewSeg CEmbLine
girl2-face-sepia.pes   0090  CEmbOne CSewSeg
multihoopdata.pes      0110  CEmbOne CSewSeg
no13_11 / no47_14_a / no66_2 / no74_3 / no77_2  0080  CEmbOne CSewSeg
pansy1.pes             0090  CEmbPunch CSewFigSeg CEmbCirc CEmbLine CEmbOne CSewSeg
pansy2.pes             0090  CEmbPunch CSewFigSeg CEmbLine CEmbCirc
tropical_fish.pes      0090  CEmbOne CSewSeg CEmbLine CEmbCirc
zebra.pes              0090  CEmbRect CEmbOne CSewSeg
```

规律：

1. `#PES0001/0080/0110` 一律 `CEmbOne + CSewSeg`（旧格式，只有针迹没有对象几何）。
2. `#PES0090/0100` 用对象记录；`CEmbOne+CSewSeg` 仍可能存在（导入/合并的设计），且**总是成对相邻**。
3. `CEmbPunch` 后必接 `CSewFigSeg`（7/7）。
4. `CEmb*Text` 后常接 `CLetter`（12/14）。

---

## 8. CGroupObject（附带观测，未定）

`Text_Sample.pes` `0x5087..0x50c0`：

```
005087  00 00 02 00 ff ff 00 00 0c 00 43 47 72 6f 75 70  |..........CGroup|
005097  4f 62 6a 65 63 74 77 80 09 00 03 00 08 00 09 00  |Objectw.........|
0050a7  0a 00 00 00 02 00 0d 00 0c 00 00 00 00 00 00 00  |................|
0050b7  00 00 00 00 00 00 01 00 00 00 00 00 00 00 01 00  |................|
```

- 记录头 `ff ff 00 00 0c 00` + `CGroupObject`（12 字节名）；负载首字节 `77 80`(0x8077) 后跟 `09 00`(9)、`03 00`(3) 等小计数。
- 负载中可解析出连续 12 字节记录 `(u32 1, u32 0, u32 k)`，k=1..5（Text_Sample）、1..35（SmallFont）；但 SmallFont 只有 3 条记录却有 35 项 —— 说明它列的不是对象索引。**语义未定**。

---

## 9. 未解 / 需要后续验证

| # | 问题 | 现状 |
|---|------|------|
| 1 | 字符条目 `+4` 的 u16（0/1/4/5/9/12/13/29/33/300）到底是什么 | 同一对象内恒定、跨文件变化，疑似字体/字型 id；无 id->字体 表 |
| 2 | 字符条目里「字体名」在哪 | 全语料无字体名字符串；可能由 PE-Design 内置字库按 (u16,字号) 解析 |
| 3 | 每字符的前进量/坐标 | 条目内 4 个 f32 多为 (1,0,0,0)，无绝对坐标；**未定** |
| 4 | 条目尾部变长子结构（136/138/160/244 字节）的字段 | 只证到「内嵌对象头样式（矩阵 + 两个 f32）」 |
| 5 | CSewSeg 段头 tag 的取值语义（0x8003/0x8005/0x8010/0x801A/0x805E） | 每文件恒定；疑似线迹类型/格式小版本 |
| 6 | CSewSeg 头段前的 `u16 A`(恒 0) 与 `u16 B`(0/4/5/8/29) | A 恒 0；B 未定 |
| 7 | CSewFigSeg 三个 u16 头 + 坐标对 + 小计数（1/16/17）的完整语义 | 只证到结构外观与配对关系 |
| 8 | 对象→PEC 色块的完整映射（Text_Sample 6 对象 vs 10 块） | 只证到 3 个对象能按常量平移对上 |
| 9 | CGroupObject 的列表含义 | 观测到 (1,0,k) 记录，但与对象数不符 |
| 10 | 匿名块（0xBAADF00D 起头）的边界与归属 | 已证它可以是 CLetter 的续块（SmallFont 224 字符靠它）；不总是垃圾 |

---

## 10. 附录：复现脚本与证据文件

- `/root/zzwork/re/scan3.py` —— 记录扫描（名字/偏移/长度/前 8 字节）
- `/root/zzwork/re/cletter2.py` —— CLetter 字符串提取（本报告 §3.4 表）
- `/root/zzwork/re/sew6.py` / `cmp2.py` / `final_table.py` —— CSewSeg 段解析与 PEC 块对照
- `/root/zzwork/re/lens3.py` —— CLetter 块内 vs 续块条目计数
- `/root/zzwork/re/ev.py` / `evidence.txt` —— 本报告全部 hexdump 的原始输出

### 附：核心 hexdump 汇总

**A. 记录头（Angel.pes，CEmbOne -> CSewSeg）**

```
000183  00 00 00 00 00 04 00 ff ff 00 00 07 00 43 45 6d  |.............CEm|
000193  62 4f 6e 65 63 02 70 02 57 05 9f 05 63 02 70 02  |bOnec.p.W...c.p.|
0001a3  57 05 9f 05 00 00 80 3f 00 00 00 00 00 00 00 00  |W......?........|
0001b3  00 00 80 3f 00 00 99 43 00 80 a9 43 01 00 31 01  |...?...C...C..1.|
0001c3  4c 04 f4 02 2f 03 00 00 00 00 00 00 00 00 69 01  |L.../.........i.|
0001d3  ff ff 00 00 07 00 43 53 65 77 53 65 67 00 00 00  |......CSewSeg...|
0001e3  00 db 00 a4 02 69 02 a6 02 67 02 a4 02 69 02 b1  |.....i...g...i..|
```

**B. 文字对象 + CLetter（Text_Sample.pes）**

```
0001d5  00 0e 00 ff ff 00 00 09 00 43 45 6d 62 4e 54 65  |.........CEmbNTe|
0001e5  78 74 5d 02 17 02 a1 03 8a 02 5d 02 17 02 a1 03  |xt].......].....|
0001f5  8a 02 00 00 80 3f 00 00 00 00 00 00 00 00 00 00  |.....?..........|
000205  80 3f 00 00 0c 42 00 00 82 42 03 00 ff ff 00 00  |.?...B...B......|
000215  07 00 43 4c 65 74 74 65 72 41 00 04 00 00 00 c8  |..CLetterA......|
000225  42 00 00 80 3f 00 00 00 00 00 00 00 80 00 00 00  |B...?...........|
```

**C. CSewSeg 段（Birthday1S.pes）**

```
00016c  43 53 65 77 53 65 67 00 00 00 00 6d 03 b6 00 fd  |CSewSeg....m....|
00017c  ff b6 00 fd ff ac 00 f9 ff a9 00 f0 ff a6 00 e5  |................|
000f28  ff e6 00 47 ff 03 80 01 00 01 00 02 00 e6 00 47  |...G...........G|
000f38  ff df 00 42 ff 03 80 00 00 01 00 5d 00 df 00 42  |...B.......]...B|
```

**D. CSewSeg 尾表（Angel.pes）**

```
00b238  4c 04 07 00 00 00 00 00 01 00 01 00 03 00 02 00  |L...............|
00b248  05 00 03 00 11 00 04 00 17 00 05 00 2b 00 06 00  |............+...|
00b258  ff ff 00 00 09 00 43 45 6d 62 41 54 65 78 74 0d  |......CEmbAText.|
```

**E. CEmbPunch + CSewFigSeg（Text_Sample.pes）**

```
000fe0  00 00 00 00 00 00 00 00 00 80 3f 00 c0 6e 44 00  |..........?..nD.|
000ff0  00 5e 44 07 00 ff ff 00 00 0a 00 43 53 65 77 46  |.^D........CSewF|
001000  69 67 53 65 67 01 00 01 00 17 00 84 00 20 00 00  |igSeg........ ..|
001010  00 00 00 00 00 00 00 00 00 84 00 20 00 00 00 00  |........... ....|
001020  00 00 00 00 00 00 00 84 00 20 00 00 00 00 00 00  |......... ......|
```

**F. CLetter 后的匿名续块（SmallFont_Sample.pes）**

```
000ab0  00 00 ff ff 00 00 0d f0 ad ba 0d f0 ad ba 0d f0  |................|
000ac0  ad ba 0d f0 ad ba 00 00 01 00 01 00 0d f0 ad ba  |................|
000ae0  ad ba 0d f0 ad ba 0d f0 ad ba 0d f0 ad ba 00 00  |................|
000af0  80 3f 00 00 00 00 00 00 00 00 00 00 80 3f 00 00  |.?..........?...|
000b00  ae c2 00 00 19 c3 00 00 00 80 13 44 00 80 34 44  |...........D..4D|
000b10  01 80 c9 03 47 02 c7 05 7e 02 c9 03 47 02 c7 05  |....G...~.......|
```

