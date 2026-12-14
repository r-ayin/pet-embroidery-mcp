# PES v9 对象记录点流：布局、坐标基准、编码器

> 语料：`/mnt/c/.../PE-DESIGN NEXT/Sample/**/*.pes` 中 **42 个 #PES0090 文件**（另有 #PES0080/#PES0100/#PES0110 的 20 个文件仅作对照，**不参与结论**——它们的记录布局不同，见 §7）。
> 42 个 v9 文件共 **49 条形状记录**：CEmbCirc 18、CEmbLine 18、CEmbSpecialShape 8、CEmbRect 5。
> 每条结论都带「文件 + 偏移 + 原始字节」；未证实的写「未定」。产物：`pointstream.py`（解码/编码/自检）。

## 0. 一页结论

1. 记录 = **322 字节定长头 + u16 n（+0x142）+ n×14 字节点组 + 可选 suffix**。
   - 首 322 字节：`+0x00` bbox1/bbox2（8×i16）、`+0x10` 2×3 仿射（6×f32）、`+0x28` 起属性区。
   - **`+0x142` 的 u16 就是点组个数**：CEmbLine/CEmbSpecialShape 共 26 条记录，`324+14n ≤ 记录长` 全部成立，且 24 条含点组的记录里 **658 个点 100% 落在 bbox2 内**（设计坐标，见 §3）。
2. **点组 14 字节 = 路径点 + 两个贝塞尔手柄 + 标志字**：`i16 x, i16 y, i16 h1x, i16 h1y, i16 h2x, i16 h2y, u16 flag`。不是 3 个独立坐标点。
3. **坐标基准**：`x_design = a·x + c·y + tx`，`y_design = b·x + d·y + ty`（`[a b c d tx ty]` = `+0x10` 的 6 个 f32），设计坐标单位 0.1 mm，与 PEC 针迹同一空间。
   - `bbox1` = 变换后点集的包围盒：24 条记录里 20 条误差 ≤ 4.6 单位，4 条 14.4…32.0（有手柄外扩）。
4. **标志字是位域**（658 组统计）：`0x10`=手柄1有效、`0x01`=手柄2有效、`0x08`=两手柄独立（非对称角）。`0x0000` 时手柄字节是**垃圾**（PE-Design 忽略），编码器写 0 即可。
5. **记录尾部（suffix）**：7/49 条记录恰好止于点组末尾（suffix=0），说明**「头 + u16 + 点组」本身就是合法记录**；其余 42 条的 suffix 是「子对象列表 + 索引表」，语法只解出一部分（§5）。
6. 子代理 A 的「u32 计数 + count×u32 数组」**不成立**为通用收尾结构：只在 8/40 字节的最短记录上凑巧配平，长记录立刻崩（§6）。

## 1. 记录布局（v9，已逐字节验证）

| 相对记录体 | 长度 | 类型 | 含义 | 证据 |
| --- | --- | --- | --- | --- |
| +0x000 | 8 | i16×4 | bbox1 `(x1,y1,x2,y2)` | 见 §3 误差表 |
| +0x008 | 8 | i16×4 | bbox2（bbox1 逐边外扩，恒 ⊇ bbox1） | dog.pes CEmbCirc `(601,562,1396,1357)` / `(571,532,1426,1387)` |
| +0x010 | 24 | f32×6 | 仿射 `[a b c d tx ty]` | §3 |
| +0x028 | 281 | — | 属性区（默认模板 + 可变段） | 非本次范围 |
| +0x142 | 2 | u16 | **点组个数 n** | 24 条 Line/SpecialShape 记录全部自洽 |
| +0x144 | 14n | 点组 | 见 §2 | — |
| +0x144+14n | 变长 | bytes | suffix（可为 0） | §5 |

**n 的三重校验**（42 文件 / 24 条含点组的 Line+SpecialShape）：

- `324 + 14n ≤ 记录长`：24/24 成立；其中 7 条恰好取等（suffix=0）。
- 变换后点全部落在 bbox2 内（±60 单位容差）：**24/24 条记录、658/658 个点**。
- 7 条 suffix=0 的记录里，点组末尾正好落在下一个块锚点（`FF FF 00 00`）上：
  `MotifStitch_Sample.pes` CEmbLine body=0x0E76、len=394 = 324+2+5×14；
  `ShapeTool_Sample.pes` CEmbSpecialShape body=0x0226、len=464 = 324+2+10×14；
  `tropical_fish.pes` CEmbLine body=?、len=758 = 324+2+31×14。

## 2. 点组 14 字节：字段表

```
偏移  类型   字段        含义（已证实）
 +0   i16    x           路径点 X（对象坐标系）
 +2   i16    y           路径点 Y（对象坐标系）
 +4   i16    h1x         手柄 1 X（对象坐标系）
 +6   i16    h1y         手柄 1 Y
 +8   i16    h2x         手柄 2 X
+10   i16    h2y         手柄 2 Y
+12   u16    flag        位域，见下
```

### 2.1 三个点不是「3 个坐标点」，是「1 个路径点 + 2 个手柄」

证据 A（重复/退化）：`ShapeTool_Sample.pes` CEmbLine body=0x0566，n=2，点组原始字节：

```
rec+0x144: c7 03 e0 03 c6 03 f3 03 c6 03 f3 03 00 00   = (967,992) h1=(966,1011) h2=(966,1011) flag=0
rec+0x152: c7 03 11 05 c7 03 09 05 c7 03 09 05 00 00   = (967,1297) h1=(967,1289) h2=(967,1289) flag=0
```

该对象 bbox1=(1006,950,1006,1271)、aff=(1.0681,0,0,1.0507,-27.29,-91.93)。两个「路径点」变换后 = (1005.6,950.3) 与 (1005.6,1270.8)，**正好是 bbox1 的两端**；手柄与路径点共线（直线段）。若按「3 个连续针迹点」解释，15 点应连成一条线，实际 h1=h2 且都贴在路径点旁边 8…19 单位处——只能解释为控制手柄。

证据 B（手柄对称）：`ShapeTool_Sample.pes` CEmbSpecialShape（10 组八边形）g0：

```
obj: P=(1064,1054) h1=(1099,1099) h2=(1021,1099) flag=0x19
|P-h1| = 57.1, |P-h2| = 62.4, h1-P 与 h2-P 方向相反
```

证据 C（垃圾手柄被忽略）：`Flower.pes` CEmbLine body=0x080A3，22 组的 h1/h2 **全部相同**：

```
g0..g21: h1=(6679,3670)  h2=(-27249,31777)  flag=0x0000
P 值正常（1259,581)(1240,669)(1171,604)…，变换后 bbox = (1102.0,510.6)-(1488.0,915.7) = bbox1
```

22 组共用同一对手柄、且数值远超 bbox（-27249）→ 这是内存残留，`flag=0` 时 PE-Design 不读。**这条对合成器很重要：flag=0 时手柄写 0 即可，不必求「正确值」**。

### 2.2 标志字位域（658 组统计）

| flag | 组数 | \|h1-P\| 中位 | \|h2-P\| 中位 | cos(h1-P, h2-P) 均值 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 0x0000 | 233 | 0.0 | 0.0 | +0.08 | 两手柄无效（折线点） |
| 0x0011 | 400 | 38.3 | 37.7 | **-0.999** | 两手柄有效且**镜像对称** |
| 0x0010 | 6 | 15.6 | 0.0 | — | 只有手柄 1 |
| 0x0001 | 7 | 0.0 | 15.6 | — | 只有手柄 2 |
| 0x0019 | 10 | 59.0 | 57.6 | +0.245 | 两手柄独立（非对称角） |
| 0x0015 | 1 | 14.8 | 14.8 | -1.000 | 两手柄有效且对称 |

位含义：`bit4 (0x10) = 手柄1有效`、`bit0 (0x01) = 手柄2有效`、`bit3 (0x08) = 两手柄独立`。
直接在全部 658 组上做「位是否置位 ⇔ 手柄是否 ≠ 路径点」的判定，命中率 82%（540/658、541/658）——**未命中的 118 组全部是 flag=0 但手柄位置留着垃圾**（Flower 式），不是反例，而是「位清 0 即忽略」的正面证据。

## 3. 坐标基准：与 bbox / 仿射的关系

### 3.1 公式

```
[x_design]   [a c] [x]   [tx]        a,b,c,d,tx,ty = rec[+0x10 .. +0x28] 的 6 个 f32（小端）
[y_design] = [b d] [y] + [ty]        单位 0.1 mm，与 PEC 针迹同一坐标系

逆变换（合成器用）：
  det = a*d - b*c
  x = ( (x_d-tx)*d - (y_d-ty)*c ) / det
  y = ( (y_d-ty)*a - (x_d-tx)*b ) / det
```

`bbox1` 就是变换后路径点的包围盒（`bbox2` 是逐边外扩版）。

### 3.2 验证一：bbox1 复算（24 条含点组的记录）

| 文件 | 类型 | n | 复算 bbox − bbox1（x1,y1,x2,y2，单位 0.1 mm） |
| --- | --- | --- | --- |
| girl-face1 / girl-face3 / girl / tropical_fish（Line） | Line | 36/8/36/31 | **0,0,0,0** |
| Rudolph.pes | Line | 47 | 0.0, 0.0, 0.0, 0.0 |
| Flower.pes | Line | 22 | 0.0, -0.4, 0.0, -0.3 |
| FloralLine2.pes | Line | 167 | -0.1, -0.2, -0.4, -0.4 |
| Gradation_Sample.pes | Line | 36 | -0.2, 0.0, -0.3, 0.2 |
| MotifStitch_Sample.pes | Line / Special | 5 / 8 | -0.5,1.4,-0.1,-0.2 / -0.4,0.2,0.3,-0.2 |
| ShapeTool_Sample.pes | Line / Special | 2 / 10 | -0.4,0.3,-0.4,-0.2 / **4.5,0.2,-4.6,-18.6** |
| Bear_PrintStitch.pes | Line / Special | 11 / 15 | **3.0,21.0,-32.0,0.0** / **1.7,21.8,-31.2,0.0** |
| FloralLine1.pes | Line | 121 | 0.4, **14.4**, -3.3, 0.2 |
| pansy1.pes | Line | 24 | 2.0,1.0,-1.0,-1.0 |

即：**20/24 条 ≤ 4.6 单位（≤0.46 mm），4 条 14.4…32.0**。偏差只出现在「手柄伸出点集之外」的对象（Bear_PrintStitch / ShapeTool 的圆角形状），说明 bbox1 是按**含手柄的曲线**算的，不是纯点集——这与 §2 的贝塞尔解释一致。

### 3.3 验证二：与 PEC 针迹位置比对（要求「至少两个文件」）

方法：把点组路径点变换到设计坐标，取该对象 bbox1 ±25 内的 PEC 针迹，算每个针迹到「路径折线」的最近距离（锯齿/缎面针迹应分布在线两侧，距离 ≈ 半个针宽）。

| 文件 | 对象 | n | 对象内针迹 | 中位距离 | 平均 | p90 | 最大 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| MotifStitch_Sample.pes | CEmbSpecialShape | 8 | 759 | **30.3** | 42.0 | 89.1 | 114.4 |
| Bear_PrintStitch.pes | CEmbSpecialShape | 15 | 581 | **33.4** | 40.2 | 86.6 | 116.2 |
| girl-face3.pes | CEmbLine | 8 | 1642 | 53.7 | 66.2 | 142.1 | 217.8 |
| tropical_fish.pes | CEmbLine | 31 | 514 | 100.9 | 105.9 | 173.8 | 206.6 |

前两例中位 30–33 单位 ≈ 3 mm，正好是缎面针宽量级（针迹在路径两侧 ±3 mm 摆动），路径落在针迹带**中央**；后两例针迹带更宽（线宽/多道填缝），中位随之变大但仍同量级。**结论：点组路径点 = 该对象针迹的中心线**。

另一个更硬的对照：`MotifStitch_Sample.pes` 的 CEmbLine（bbox1 = (552,1119,1471,1189)）在 PEC 里 **0 条针迹**——线对象未参与缝制，只作为对象记录存在；同一文件 CEmbSpecialShape 的 bbox 内有 668 条针迹。说明 PEC 与对象记录是两套数据（与「v9 画面由对象记录驱动」的受控实验一致）。

## 4. 各类型的尾部分支

| 类型 | 记录数 | 尾部形态 | 说明 |
| --- | --- | --- | --- |
| CEmbLine | 18 | `u16 n + n×14` (+suffix) | 7 条 suffix=0；其余 suffix 见 §5 |
| CEmbSpecialShape | 8 | `u16 n + n×14` (+suffix) | 同上 |
| CEmbRect | 5 | **8 字节 = 两个角点**（2 条），其余 2 条走点组形态、1 条（Stamp）未解 | 见下 |
| CEmbCirc | 18 | **16 字节圆头**（2×u32 + 4×i16） | 见下 |

### 4.1 CEmbRect：尾部就是两个角点

- `MotifStitch_Sample.pes` CEmbRect body=0x0D1C，len=332 → rec+0x144: `3b 04 a9 02 aa 05 10 04` = (1083,681),(**1450**,1040)。
  变换（aff = 2.2792,0,0,0.4,-1885.90,256.68）：(1083,681) → **(582.5,529.1)** = bbox1 左上角 (582,529)；(1450,1040) → **(1418.9,672.7)** = bbox1 右下 (1419,673)。**四边误差 ≤ 0.5 单位**。
- `zebra.pes` CEmbRect len=332 → rec+0x144: `82 02 0f 02 57 05 c3 05` = (642,527),(1367,1475)。
  变换（aff = 0.9548,0,0,1.0070,41.45,-7.96）：(642,527) → **(654.4,522.7)** vs bbox1 (654,523)；(1367,1475) → **(1346.6,1477.4)** vs bbox1 (1347,1477)。**四边误差 ≤ 0.5 单位**。
- 这两条的 `+0x142` 分别是 0 和 50 —— **对 CEmbRect 该字段不是点组数**，别拿它推长度。
- `Stamp_Sample.pes` CEmbRect（len=1300）尾部 976 字节是另一种编码（形如 `(x,y)` + 常量对的小表），**未解**。

### 4.2 CEmbCirc：16 字节圆头 + 变长 suffix

18 条 Circ 记录的 suffix 都以 16 字节开头：`2×u32` + `4×i16`。其中后 8 字节（4 个 i16）在 **15/18 条**上精确等于 `inv_affine(bbox1)`（对象坐标系包围盒）：

| 文件 | 4×i16 | inv(bbox1) 四边 | 最大误差 |
| --- | --- | --- | --- |
| dog.pes | (603,606,1398,1401) | (603,606,1398,1401) | 0.0 |
| ShapeTool_Sample.pes | (543,683,700,840) | (543,683,700,840) | 0.4 |
| Flower.pes | (1163,665,1344,847) | (1163,665,1344,847) | 0.2 |
| Rudolph.pes | (942,951,970,978) | (942,951,970,978) | 0.1 |
| bouquet.pes | (761,1384,788,1410) | (761,1384,788,1410) | 0.3 |
| pansy2.pes | (756,1057,769,1083) | (756,1057,769,1083) | 0.2 |
| Angel.pes | (601,677,1445,1445) | (710,677,1355,824) | **621** |
| LineSew / RegionSew | (267,500,500,925) | (499,500,925,725) | **425** |
| Text_Sample.pes | (1231,929,649,1266) | (929,649,1266,860) | **617** |

前 8 字节（2×u32）取值不定：`dog`=(6093,5682)、`ShapeTool`=(915,0xFFFFFE0A)、`pansy1`=(53150528,58524518)，而 `Angel`=(219.49f,324.52f)、`tropical_fish`=(59.14f,206.3f)、`StemAndCandlewick`=(1117f,1399f) —— 既有整数也有浮点，**语义未定**。

## 5. 记录尾部（suffix）到底有什么

### 5.1 事实一：suffix 可以不存在

7/49 条记录在点组之后立刻结束（下一个字节就是下一块的 `FF FF 00 00`）：Flower CEmbLine、MotifStitch CEmbLine、tropical_fish CEmbLine、PipingStitch CEmbSpecialShape、Bear_PrintStitch CEmbSpecialShape、Bear_PrintStitch CEmbLine、ShapeTool CEmbSpecialShape。
其中 Bear_PrintStitch 的两条在 PEC 里各有 364 / 362 条针迹 → **suffix 不是缝制数据，省略它记录依然完整**。

### 5.2 事实二：suffix 内部是「子对象列表 + 索引表」

`ShapeTool_Sample.pes` CEmbLine（n=2，suffix=1468 字节），在 rec+0x160 起出现标记 `01 80`（u16 0x8001），随后是 16 字节包围盒 + 24 字节仿射 + 属性区：

```
rec+0x160: 01 80 | 24 04 d2 03 21 05 cb 04 15 04 c6 03 36 05 d6 04   <- 包围盒 8×i16
rec+0x172: 43 b8 88 3f | 00 00 00 00 | 00 00 00 00 | 14 7c 86 3f | 00 2c b8 c1 | 90 b3 00 c3
           = 1.0681, 0, 0, 1.0507, -23.02, -128.70                          <- 仿射
rec+0x18A 起：属性区（与记录头 +0x28 的同构模板）
```

同一记录里 `01 80` 出现在 **rec+0x160 / +0x308 / +0x4B0**，间距恒 0x1A8 = 424 字节 → 子对象定长；`1468 − 3×424 = 196` 字节尾表。

尾表是**小整数表**，不是「计数 + 值数组」。例：`ProgFillStitch_Sample.pes` CEmbRect suffix 末尾 24 字节：

```
0b 00 00 00 02 00 00 00 01 00 00 00 0b 00 00 00 01 00 00 00 01 00 00 00
= u32 [11,2,1,11,1,1]  /  u16 [(11,0),(2,0),(1,0),(11,0),(1,0),(1,0)]
```

`ShapeTool_Sample.pes` CEmbLine 末尾：`u32 [5,2,1,5,1,1]`，与上例同构（首项 11→5 随子对象数变化，后两位 2/1、1/1 恒定）。

### 5.3 事实三：suffix 不是「点」的存储地，但可能是「参数缓存」

- 有多条记录（如 `BigFlower.pes` CEmbLine，n=27，suffix=30608）点组只有 27 个点却带了 30 KB suffix；suffix 里的坐标不参与 bbox 计算（bbox1 完全由 27 个点复算出来，误差 0.6/0.3/-0.2/-2.2）。
- `boy`/`girl` 等照片针迹文件的 Circ 记录 suffix 达 131 KB，同样是参数缓存。
- 结论：**点流语义上只由 `u16 n + n×14` 决定**；suffix 是「已转换/已应用效果」的附加数据。

## 6. 对子代理 A「u32 计数 + count×u32 数组」的裁决

**不成立（作为通用收尾结构）**，但有一个真实的内核。

- 反例 1：`ShapeTool_Sample.pes` CEmbLine suffix 1468 字节，末尾 u32 = `[0,2,1,0,1,1,1,0,1,1,2,1,1,1,1,2,0,1,2,2,1,5,0,1,5,2,1,5,1,1]`——按「计数+数组」解，首元素 0，后面全成孤儿，无法配平。
- 反例 2：`ProgFillStitch_Sample.pes` CEmbRect suffix 4154 字节，末尾 u32 = `[589824,65536,65536,589824,0,65536,…]`——数值是 0x00090000 这类**打包 u16 对**，不是计数。
- 成立的部分：把 `suffix` 末尾当 **u16 小整数三元组表**（首项=子对象数/序号，后两项 ∈{0,1,2}）能稳定读出，且与 `01 80` 子对象个数一致（ProgFill 11、ShapeTool Line 5）。
- 为什么短记录「成立」：最短的 CEmbRect 尾部只有 8 字节，按 u32 读正好是 `[1083,681]` / `[642,527]` 这类小整数，看起来像「计数+数组」；实际是**两个角点坐标**（§4.1）。

## 7. 版本差异（重要，别跨版本套用）

`/mnt/e/Design Database Transfer/Library/*.pes` 里 #PES0080 / #PES0100 / #PES0110 的记录布局与 v9 **不同**：

- `Deco01.pes`（#PES0100）CEmbLine 记录体 1090 字节，`+0x142` = 123 —— 若按 v9 的 n 解读需要 2046 字节，立刻越界；其头部在 `+0x28` 处也不是 v9 的模板。
- `33101627.pes`（#PES0001）、`multihoopdata.pes`（#PES0110）同理。
- **本报告与管理脚本只对 `#PES0090` 负责**；`pointstream.py` 对非 v9 文件仍能枚举块，但点组字段不可信。

## 8. 交付物与复现

`/root/zzwork/re/pointstream.py`：

```bash
PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
cd /root/zzwork/re
"$PY" pointstream.py FILE.pes                 # 每个对象：前 5 组 + 组数 + 设计坐标范围
"$PY" pointstream.py FILE.pes --json          # 机器可读（含全部点组、suffix 长度）
"$PY" pointstream.py --selftest DIR           # round-trip 自检
```

API：

```python
import pointstream as ps
data, pec, ver, objs = ps.parse_pes("x.pes")
o = objs[k]                      # o["groups"], o["affine"], o["bbox1"], o["n"]
ps.transform(o["affine"], g["x"], g["y"])          # 对象坐标 -> 设计坐标
ps.inverse_transform(o["affine"], xd, yd)          # 设计坐标 -> 对象坐标
ps.encode(groups, suffix=b"")                      # 点组 -> 尾部字节（u16 n + n*14 + suffix）
ps.encode_from_design(points, o["affine"])         # 针迹点列 -> 尾部字节（自动逆变换+取整）
ps.encode_rect([(x1,y1),(x2,y2)])                  # CEmbRect 尾部
```

### round-trip 自检结果（42 个 v9 文件）

```
round-trip: 48/49 字节一致, 1 条跳过(Stamp 的 CEmbRect, 未解尾部), 失败 0
设计坐标<->对象坐标 往返: 657 点, 最大误差 0.000
```

（脚本内置统计是 657：差的那个点是 `Angel.pes` CEmbCirc 的 n=1 —— 那条是圆头格式，其"点组"是伪组，见 §4.2；只数 Line/SpecialShape 的 24 条记录是 658 点。）

即：**48 条记录 decode→encode 逐字节还原**（CEmbLine/SpecialShape 26 条、CEmbCirc 18 条、CEmbRect 4 条），唯一跳过的是 `Stamp_Sample.pes` 的 CEmbRect（976 字节未知尾部）。

再加一层**语义 round-trip**（比字节还原更强，因为它走完整的坐标换算）：

```
设计坐标往返：24/24 条记录、658/658 个点，经
  p_obj --affine--> p_design --inverse_affine--> round() -->
精确落回原 i16；浮点最大误差 4.5e-13
```

这条验证的意义：合成器拿到的针迹坐标（设计空间）可以无损搬回对象空间，i16 量化不丢信息。

### 合成器用法（给定针迹序列生成记录尾部）

1. 取/造一条同类型的 322 字节头（bbox1/bbox2 按 §3.2 复算，仿射按需要填）。
2. `p_obj = ps.inverse_transform(affine, x_stitch, y_stitch)`，逐点取整。
3. `tail = ps.encode([(x, y, 0, 0, 0, 0, 0) for ...])` 或 `ps.encode_from_design(stitch_pts, affine)` —— flag=0、手柄填 0（§2.1 证据 C 证明 PE-Design 忽略）。注意 `encode_from_design` 只重建 x/y，手柄与标志字一律写 0：这是「折线」语义，与例语料里 suffix=0 的 7 条记录同构。
4. CEmbRect 用 `encode_rect`；CEmbCirc 必须带 16 字节圆头（§4.2），不能只用点组。
5. 头里的 bbox1 必须与点集一致（否则 PE-Design 会按 bbox 裁剪，见 lead 的「记录+某字段一起改才生效」实验）。

## 9. 未解项（诚实清单）

1. **suffix 的完整语法**：`01 80 (0x8001)` 子对象的语义、子对象定长 424 的构成、尾表三元组各字段含义。只知道「省略它记录仍成立」「它不影响 bbox 复算」。
2. **CEmbCirc 前 8 字节**（2×u32）语义：既有整数也有浮点，与几何无稳定关系。
3. **CEmbCirc 3 条例外**（Angel / LineSew / RegionSew / Text_Sample 中的 3 条）：16 字节圆头的后 4 个 i16 不等于 inv(bbox1)，可能因为该对象被旋转后 bbox 按轴对齐重算。
4. **CEmbRect 的 `+0x142`**：在 Rect 里取 0/50/652，明显不是点组数；本报告对 Rect 一律按「尾部 8 字节=两角点」处理，Stamp 例外。
5. **属性区 0x28–0x141**：跨类型共享模板、55/160 个 u16 随对象变化，字段语义未展开（不属于点流交付范围）。
6. **手柄的精确几何**（是 (in,out) 还是 (out1,out2)、`flag 0x08` 的「独立」如何影响曲线）——只在「镜像对称 / 独立」层面验证，没有做曲线拟合验证。

## 10. 附：本报告用到的原始字节索引

| 引用 | 文件 | 偏移 | 原始字节 |
| --- | --- | --- | --- |
| 点组（Line，退化手柄） | ShapeTool_Sample.pes | body=0x0566, rec+0x144 | `c703 e003 c603 f303 c603 f303 0000` |
| 点组（Line，n=5） | MotifStitch_Sample.pes | body=0x0E76, rec+0x144 | `2f02 1f04 1102 c004 3802 ef03 1100` |
| 点组（Line，垃圾手柄） | Flower.pes | body=0x080A3, rec+0x144 | flag=0，h1=(6679,3670) h2=(-27249,31777) 22 组恒定 |
| 点组（Special，非对称） | ShapeTool_Sample.pes | body=0x0226, rec+0x144 | `2804 1e04 4b04 4b04 fd03 4b04 1900`（g0） |
| Rect 两角点 | MotifStitch_Sample.pes | body=0x0D1C, rec+0x144 | `3b04 a902 aa05 1004` |
| Rect 两角点 | zebra.pes | body=?, rec+0x144 | `8202 0f02 5705 c305` |
| Circ 圆头 | ShapeTool_Sample.pes | body=0x0404, rec+0x144 | `9303 0000 0afe ffff 1f02 ab02 bc02 4803` |
| Circ 圆头 | dog.pes | body=0x031A, rec+0x144 | `cd17 0000 3216 0000 5b02 5e02 7605 7905` |
| Circ 圆头 | Flower.pes | body=0x08329, rec+0x144 | `0000 0000 0000 0100 8b04 9902 4005 4f03` |
| suffix 子对象标记 | ShapeTool_Sample.pes | body=0x0566, rec+0x160 | `0180`（另有 +0x308 / +0x4B0，间距 424） |
| suffix 尾表 | ProgFillStitch_Sample.pes | CEmbRect, 末 24B | `0b000000 02000000 01000000 0b000000 01000000 01000000` |