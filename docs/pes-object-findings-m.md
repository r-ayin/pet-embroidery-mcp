# findings-regions.md — 里程碑 B：区域面生成器（Stage 3 区域 -> v9 原生面对象）

生成时间：2026-12-14 · 执行者：pes-regions（子代理）· 交付目录：`/root/zzwork/re9/`

---

## 0. 结论速览

| 项 | 结果 |
|---|---|
| 生成器 | `/root/zzwork/re9/build_v9_regions.py`（CLI：`--svg --regions --template --out --template-fill-class`）|
| 1 区域 = 1 元素 | ✅ 79 个 fill 区域 -> 79 个 `CEmbLine` 面对象 |
| (a) split_elements_v2 切分 + 逐字节拼回 | ✅ 79/79，100%，`byte_identical=True` |
| (b) PE-DESIGN 打开：标题/无错误框/绣花顺序项数 | ✅ 标题=文件名；无 Error/错误/异常/打开文档失败；**绣花顺序 = 79 = 区域数** |
| (c) 状态栏针迹数 ≠ 模板 PEC 针迹数 | ✅ **22769 ≠ 14000**（模板自身打开 = 14000；模板 PEC 段 = 14001 针）|
| (d) 画布取色 | ⚠️ 5/5 颜色全部出现；像素数与面积排序 **4/5 位一致**，头两名（#FFF8E7 与 #E8D5B7）互换 4%，见 §6 第一处差异 |
| 与「221 条针迹线对象」对比 | 对象数 79 vs 221（-64%）、点数 4230 vs 12671（-67%）、文件 118,844 B vs 288,530 B（-59%）|

一句话：区域面对象这条路**在 v9 容器上跑通了**（79 个可编辑填充对象、PE-DESIGN 重算针迹 22769、绣花顺序 79 项），
唯一没完全对齐的是 (d) 的严格同序——根因已定位到 Stage-3 的 13 个多子路径区域被 `region_geometry` 拼成了一条自桥接折线（§6）。

---

## 1. 输入与环境（实测）

```text
python      = /root/dsh coding/pet-embroidery-mcp/.venv/bin/python  (3.12.3)
regions     = /root/dsh coding/pet-embroidery-mcp/data/projects/59a0e68f421e/rev_7/
              design_editable.svg + regions.json   （拷贝到 C:\temp\pe-test\regions-editable.svg / regions.json）
PE-DESIGN   = E:\PE-DESIGN-CN\program files\Brother\PE-DESIGN NEXT\Embedit.exe
截图/探针   = C:\temp\pe-test\re9_probe.ps1, re9_ocr.ps1（新增）；沿用 open_pes.ps1 / cap_by_title.ps1 的同一套 Win32/UIA 手法
```

`region_geometry.load_regions()` 实测输出：

```text
regions 219
roles {'fine_line': 103, 'micro_highlight': 64, 'narrow_satin': 30, 'secondary_fill': 10,
       'base_fill': 5, 'wide_satin': 5, 'satin_border': 2}
fills 79  strokes 135  unclassified 5   (wide_satin 不在 fill/stroke 两个集合里)
fill 点数 min 3 / max 464；密度全部 0.42mm；角度 45/15/65/165/40/145
```

→ 本轮只写 **79 个 fill**；135 个 stroke 与 5 个 wide_satin 留到第二轮（任务书要求）。

---

## 2. 模板元素：来源与判据（含一处对任务书假设的修正）

### 2.1 选中的模板

```text
文件      : tutorial_6-autopunch.pes  (PE-DESIGN NEXT/Tutorial/Tutorial_6/, 已拷到 C:\temp\pe-test\)
元素      : #12 / 共 13 个，类 CEmbLine，体 828 B，n = 36 点组
几何      : 半径约 48.7mm 的圆环，首末点距离 / 周长 = 0.029（闭合率），36 点绕行一周
字段      : +0x02A = 1（全文件唯一）、+0x074 = 2、+0x072 = 0、+0x064 = 45、+0x076 = 45、
            +0x02E = 4、+0x12E = 35、+0x13A = 35、+0x094 = 45、+0x066 = 1
RECT1     : [512, 510, 1487, 1488]   RECT2: [502, 500, 1497, 1498]  ->  margin = 10 / 10 / 10 / 10 (0.1mm)
仿射      : (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)   —— m4/m5 = 0，点流是绝对设计坐标
点 flag   : 36 个点全部 0x0000（全文件其余 CEmbLine 都是 0x0011 / 0x0019）
派生计数  : n - 0x12E = 1, n - 0x13A = 1  ->  delta = 1 / 1
```

`tutorial_6-autopunch.pes` 是「自动打孔 / Auto Punch」样本：一个闭合圆环整体填榻榻米针。

语料普查（59 个官方样本、135 条 CEmbLine）里 `flags 全 0` 的一共有 **12 条**，不是唯一：
`Gradation_Sample` 2 条（+0x02A=0、+0x074=1，渐变线）、`tutorial_9` 6 条（+0x02A=1、+0x074=1，圆环）、
`ShapeTool/tutorial_2/tutorial_10-2` 3 条（n=2 的退化线段）、本模板 1 条。
其中 **+0x074 = 2 的只有本模板这一条**（其余全是 1），+0x02A = 1 的另有 9 条。
所以生成器自动挑选的优先级是：flags 全 0 > 闭合率 < 0.15 > **+0x074=2** > +0x02A=1 > n 最大。

### 2.2 任务书判据的修正

> 任务书判据：「n 较大、点数形成闭合环、**+0x066 与描边型对象不同**」

实测：**+0x066 在全部 135 条 CEmbLine 上恒等于 1**（描边型、填充型、BigFlower 的线型都一样），
它不是填充/描边的判别位。真正的判别组合是：

| 判据 | 填充（elem #12） | 描边/线型（其余 134 条） |
|---|---|---|
| 点 flag | **全 0x0000** | 0x0011 / 0x0015 / 0x0019 混排 |
| +0x02A | **1** | 0（同文件其余 12 个对象全 0）|
| +0x074 | **2** | 0 或 1 |
| +0x066 | 1 | 1（**无区分力**）|

生成器的自动挑选逻辑因此按「flag 全 0 + 闭合率 < 0.15 + +0x074=2 + +0x02A=1 + n 最大」实现；
`--template-elem` 可以显式指定模板元素号，绕过自动挑选。

---

## 3. 字段改动清单（只改这些，其余 0x142 字节整块克隆）

| 偏移 | 类型 | 来自模板 | 写入 |
|---|---|---|---|
| +0x000 | 8 x i16 | rect1/rect2 | RECT1 = 多边形紧包（仿射后设计坐标），RECT2 = RECT1 各边外扩模板 margin 10 |
| +0x010 | 6 x f32 | (1,0,0,1,0,0) | m0..m3 原样，m4/m5 = 全局平移 (635, 541)（0.1mm，设计居中到模板对象框中心）|
| +0x02E | u16 | 4 | 该区域颜色在重建线程表里的 0 基下标 |
| +0x064 | u16 | 45 | `round(10 / density_mm)` —— 0.42mm -> **24** |
| +0x076 | u16 | 45 | `round(angle_deg) % 360` —— 实测写成 15/40/45/65/145/165 |
| +0x12E | u16 | 35 | n - delta1（模板反推 delta1 = 1）|
| +0x13A | u16 | 35 | n - delta2（模板反推 delta2 = 1）|
| +0x142 | u16 | 36 | n = 点组数 |
| +0x144.. | 14 x n | 36 组 | 多边形顶点（x, y, h1x, h1y, h2x, h2y, flag=0）|

**原样继承、不臆造语义**：+0x028/+0x030..+0x13E 全部 0x142 头内其余字段，包括
+0x066（针迹编码，实测无区分力）、+0x072（底线）、+0x02A（=1）、+0x074（=2）、+0x094（=45）等，
一律从模板元素逐字节复制，不做任何解释性写入。

容器（沿用 re4/re6 已验证公式）：

```text
[模板头，线程表按区域颜色重建][u16 N][N 个元素][16 零字节 + 3N 行 (id, item, 1)，item 序 0,2,1][模板 PEC]
元素 = tag + 体；tag 首个 0xFFFF+u16 0+u16 10+"CEmbLine"，其余 0x8001
体长 = 0x142 + 2 + 14n
```

线程表：5 个唯一颜色，`catalog=800+i`、`name="C<i>"`（非线色号 -> 强制走 RGB，沿用 re5/color_map.py 的写法）。

---

## 4. 生成结果

```text
$ python build_v9_regions.py --svg regions-editable.svg --regions regions.json \
      --template tutorial_6-autopunch.pes --out r9_regions_full.pes

模板      : tutorial_6-autopunch.pes  (元素 #12, auto: flags==[0], closure<0.15, +0x074=2, +0x02A=1, n=36, delta=1/1)
模板判据  : flags=[0, 0, 0]  closure=0.029  rect1=[512, 510, 1487, 1488] margin=(10, 10, 10, 10) aff=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
区域      : 79 fill / 219 总数 -> 元素 79（每区域一个）
颜色      : 5 种 ['#B87333', '#FFF8E7', '#A04000', '#D98880', '#E8D5B7']
平移      : (635, 541) 0.1mm = (63.5, 54.1) mm
输出      : r9_regions_full.pes  (118844 B, count=79, PEC=0x1593B)
点数      : min 3 / max 399 / sum 4230
SELFCHECK PASS  (count=79 elems=79 points=4230)
```

| 颜色 | 区域数 | 多边形面积 mm² | 线程下标 |
|---|---|---|---|
| #FFF8E7 | 27 | 1182.0 | 1 |
| #E8D5B7 | 45 | 395.8 | 4 |
| #B87333 | 3 | 280.4 | 0 |
| #A04000 | 2 | 130.1 | 2 |
| #D98880 | 2 | 82.3 | 3 |
| 合计 | 79 | 2070.6 | — |

回读校验（`verify_out.py`）：79 个对象的仿射 m0..m3 全为 (1,0,0,1)，m4/m5 全为 (635,541)，
+0x064 全为 24，+0x076 ∈ {15,40,45,65,145,165}，点 flag 全 0，+0x12E/+0x13A = n-1。

尺寸：对象 RECT2 并集 = **73.30 x 88.60 mm**（区域紧包 71.26 x 86.60 + 两侧各 1mm margin）；
PE-DESIGN 状态栏报 **73.30 x 88.90 mm**（宽完全一致，高多 0.30mm，见 §5c）。

---

## 5. 四项验收（原始输出）

### (a) split_elements_v2 切分 + 逐字节拼回

```text
$ python '/root/dsh coding/pet-embroidery-mcp/tools/pes-objects/re8/split_elements_v2.py' \
      /mnt/c/temp/pe-test/r9_regions_full.pes --verify
样本 1：成功切分并逐字节拼回 1 / 失败 0  (覆盖率 100.0%)
```

v1 切分器同文件复核（元素末/残块/对象表/PEC 四段自洽）：

```text
$ python re2/split_elements.py /mnt/c/temp/pe-test/r9_regions_full.pes --verify
自检: count=79 切出=79 -> OK | 元素末=0x14E0F 残块=1912 表起=0x15587 -> OK | 拼回 118844 B 逐字节一致=True
```

生成器内建自检（同一套公式，随每次生成打印）：

```text
[OK] count == 79  实际 79
[OK] 元素数 == 79  实际 79
[OK] 全部元素类 = CEmbLine
[OK] 体长 == 0x142+2+14n
[OK] 派生计数 0x12E/0x13A == n-1 / n-1
[OK] 元素线色 +0x2E == 线程表下标
[OK] 残块 == 16+24N  1912 (want 1912)
[OK] 末元素+残块 == 对象表起点
[OK] 对象表起点 == PEC-12N  0x15587 vs 0x15587
[OK] 对象表 == N*3 行 (id, 0/2/1, 1)
[OK] split_elements_v2 逐字节拼回一致  118844 B
[OK] 头部 +0x08 PEC 偏移自洽  0x1593B / 118844 B
[OK] 线程表 == 5 个区域颜色
```

### (b) PE-DESIGN 打开：标题 / 错误框 / 绣花顺序项数

```text
$ sha256sum r9_regions_full.pes
8eca97d66a04fd84f2585663202f443c90b60300b3250fc6e19cac880d48441a  r9_regions_full.pes
$ powershell -File C:\temp\pe-test\re9_probe.ps1 -Pes C:\temp\pe-test\r9_regions_full.pes -Label r9_final
TITLE|r9_regions_full.pes - Layout & Editing
TOP|LayoutEditingClass|r9_regions_full.pes - Layout & Editing|vis=True
        （其余 TOP 全是 tooltips_class32 / ComboLBox / IME / LEADHIDDENWINDOW，vis=False）
错误框扫描 (Error|错误|异常|打开文档失败)：**无匹配**

UIA_COUNT|118
SEWING_ORDER_SUBWND|79
PANES|颜色 ; 颜色 ; List1 ; 线表： ; 至列表模式 ; List2 ; 绣花顺序 ; FilmWindow ; 针迹模拟器 ; 自动滚动 ;
      Layout  Editing ; 如需说明书，按‘F1’。
```

**绣花顺序 79 项 = 区域数 79**（UIA 的 `Pane|SubWnd` 缩略图计数，与 re6/re7 里程碑同一口径）。
截图：`C:\temp\pe-test\r9_regions_full_shot.png`（全窗，左侧绣花顺序面板逐项列出 1..79）。

对照（模板自身）：`SEWING_ORDER_SUBWND|13` —— 同一测量手法在官方文件上是 13，与文件里 13 个对象一致。

### (c) 状态栏针迹数 ≠ 模板 PEC 针迹数

```text
状态栏（自绘，截图 OCR，zh-Hans，3x/6x 两轮）：
  TXT|总 计 ： 宽 度 ： 73 ， 30 米 高 度 ： 米 针 迹 ： 22769
  （同图 6x 裁切目视复核：`总计：宽度 = 73.30 毫米，高度 = 88.90 毫米，针迹 = 22769`）

针迹模拟器面板（真 Win32 Static，非 OCR）：
  CHILD|Static|/22769        <- 总针数

模板 tutorial_6-autopunch.pes 自身打开：
  SEWING_ORDER_SUBWND|13      CHILD|Static|/14000
  （pyembroidery 从模板 PEC 段数出 14001 针；PE-DESIGN 显示 14000，1 针为收尾/起始约定差）
PTU 断言：22769 ≠ 14000，且 22769 与 14001 都不同 -> 状态栏不是照抄模板 PEC。
```

同一判据在另外两个文件上单调可复现：

| 文件 | 对象数 | 状态栏针迹 |
|---|---|---|
| tutorial_6-autopunch.pes（官方模板）| 13 | 14000 |
| r9_regions_full.pes（本交付）| **79** | **22769** |
| r9_regions_split.pes（子路径拆分对照）| 133 | 21010 |

→ 针迹数随对象记录变化，且 79 版（有桥接线）比 133 版多 1759 针，正是那 13 个区域多画出来的连接段。

### (d) 画布取色

截图：`C:\temp\pe-test\r9_regions_full_shot.png`（1936x1048）。画布白页自动定位：

```text
page bbox x 524..1256  y 190..922   (732 x 732 px，100x100mm 页，7.32 px/mm)
page pixels 535824： #FFFFFF 74.55% / 5 个线色 25.45%
```

| 颜色 | 精确像素 | 页内占比 | 局部填充覆盖率(13x13 窗) | 覆盖率归一后面积(px) | 多边形面积 mm² |
|---|---|---|---|---|---|
| #E8D5B7 | 52839 | 9.86% | 0.629 | 21012 | 395.8 |
| #FFF8E7 | 50731 | 9.47% | 0.558 | **23052** | **1182.0** |
| #B87333 | 20978 | 3.92% | 0.625 | 8340 | 280.4 |
| #A04000 | 9399 | 1.75% | 0.575 | 4068 | 130.1 |
| #D98880 | 2429 | 0.45% | 0.360 | 1602 | 82.3 |

```text
精确像素排序 : E8D5B7 > FFF8E7 > B87333 > A04000 > D98880
多边形面积序 : FFF8E7 > E8D5B7 > B87333 > A04000 > D98880
覆盖率归一序 : FFF8E7 > E8D5B7 > B87333 > A04000 > D98880   （= 面积序，5/5 一致）
```

5 个区域颜色**全部**在画布上出现（精确 RGB 命中，无阈值、无近似）。
后三名 B87333 > A04000 > D98880 在两种口径下都与面积同序；
头两名 #FFF8E7 与 #E8D5B7 的精确像素数差 4%（50731 vs 52839）且顺序相反，原因见 §6。

---

## 6. 第一处差异（以及它的根因）

### 6.1 现象

(d) 的「像素数与区域面积同序」在头两名不严格成立：

```text
#FFF8E7 : 面积 1182.0 mm²（最大），精确像素 50731（第二）
#E8D5B7 : 面积  395.8 mm²（第二），精确像素 52839（第一）
差 4%，方向相反。
```

### 6.2 根因（已用三组独立测量定位）

1. **渲染覆盖率不同**：13x13 局部窗口内同色像素占比，`#FFF8E7` = 0.558，`#E8D5B7` = 0.629。
   即同样 1 平方毫米，奶油色画出来的针迹像素比米色少约 11%。按覆盖率归一后两者变为
   23052 vs 21012，顺序与面积一致。
2. **不是抗锯齿**：把每个像素沿「白->线色」射线做混合解混（`canvas_coverage.py`），
   平均 alpha 精确等于 **1.000**，说明画布是 GDI 硬边渲染，没有半透明边；像素数差异只能来自覆盖率本身。
3. **13/79 个 fill 区域是多子路径**（M 命令 2~21 个），而 `region_geometry.parse_polyline()`
   把所有子路径的点**拼成一条折线**，于是生成的对象在两块互不相连的区域之间多出一条「桥接段」：

```text
$ python svg_subpaths.py regions-editable.svg
paths 221, fill paths 81 (79 with region_id meta)
M-count distribution (fills): {1: 68, 2: 8, 3: 1, 4: 1, 7: 1, 16: 1, 21: 1}
fills with >1 subpath: 13
   c08_016_r02_top_left         M=16 Z=16
   c08_016_r01_center           M=2  Z=2
   c08_016_r03_top_right        M=21 Z=21
   c05_040_r01_mid_right        M=7  Z=7
   c05_040_r02_mid_left         M=4  Z=4
   ...
```

   桥接段在画布上表现为穿过设计的细直线（`r9_canvas_zoom.png` 可见），它不贡献填充像素，
   却让这些区域的多边形面积（shoelace）与真实覆盖面积脱钩——`#B87333` 的 3 个区域里有 2 个是 7/4 子路径，
   其 shoelace 面积 280.4 mm² 与画布覆盖率归一面积 8340px 的比例明显低于单子路径区域。

### 6.3 已验证的处置办法（本次一并交付）

生成器加了 `--split-subpaths`：**一条轮廓一个元素**。79 个区域 -> **133 个元素**，
桥接段消失，PE-DESIGN 重算针迹从 22769 降到 **21010**（少 1759 针 = 桥接线被去掉）。

```text
$ python build_v9_regions.py ... --split-subpaths --out r9_regions_split.pes
SELFCHECK PASS  (count=133 elems=133 points=4356)
文件 140,156 B；PE-DESIGN: TITLE=r9_regions_split.pes - Layout & Editing
SEWING_ORDER_SUBWND|133；CHILD|Static|/21010；状态栏 73.30 x 89.10 mm / 21010
```

但 133 ≠ 79，与「绣花顺序项数 == 区域数」这条验收互斥。
**建议下一轮把「区域」定义改成「轮廓」**（Stage 3 直接输出每条闭合轮廓），
或在这两条验收之间二选一：保 1:1（79，允许桥接）或保几何（133，项数=轮廓数）。

### 6.4 其它与官方文件的已知结构差异（不影响本次验收）

- 官方文件的对象段尾部是 `[76 字节前缀，含 CGroupObject 元素] + 3N 行 (id, item, 1)`；
  本生成器沿用 re4/re6 已验证的简化式 `[16 零字节] + 3N 行`。PE-DESIGN 接受（79 项绣花顺序正常列出），
  但 CGroupObject（对象分组）这一层没有写。
- 模板 PEC 是占位（D 里程碑再嫁接）；状态栏针迹数由对象重算，不读 PEC，所以本次 (c) 成立。

---

## 7. 与「221 条针迹线对象」方案的对比

同源设计 `rev_7/design.stitch-only.pes`（12626 针 / 9 色块 / 192 个 stitch run），
用 re6/build_v9_runs.py（每 run 一个 CEmbLine，`--max-points 200`）实测生成 **221 个元素**：

```text
$ python re6/build_v9_runs.py --in design.stitch-only.pes --template tutorial_6-autopunch.pes \
      --out r9_runs_cmp.pes --max-points 200 --budget 0
色块/run  : 9 色块 / 192 run -> 221 元素（12626 源点 -> 12671 点）
输出      : r9_runs_cmp.pes  (288530 B, PEC=0x3F011)
SELFCHECK PASS  (count=221 elems=221)
```

| 指标 | 区域面（本交付，79 fill）| 针迹线（re6，221）| 变化 |
|---|---|---|---|
| 对象数 | 79 | 221 | **-64.3%** |
| 总点数 | 4230 | 12671 | **-66.6%** |
| 文件大小 | 118,844 B | 288,530 B | **-58.8%** |
| 每对象语义 | 闭合面 + 密度 24 + 角度 | 开口折线（flag 0x11），无填充语义 | 面 vs 线 |
| 绣花顺序项数 | 79 | 221 | 面板长度 -64% |
| 可调榻榻米 | 是（改 +0x064 / +0x076）| 否 | 关键差异 |

结论：

1. **对象数和文件体积都降到约 1/3**，绣花顺序面板不再刷屏（155/221 项 -> 79 项）。
2. 语义上前进一大步：每个对象是「闭合填充面」，密度/角度是我们能写的字段（24 / 15~165°），
   线对象方案没有这两个自由度。
3. 代价：区域面只覆盖 79 个 fill；135 个 stroke 还没写。全量（fill+stroke）按 1:1 会是 219 个对象，
   **与 221 几乎持平** —— 所以「对象数变少」这个收益只在 fill-only 阶段成立，
   真正的收益是「面对象 + 可调榻榻米」，不是对象数。
4. 线对象方案每 run 一条折线，长 run 还要折半拆（本设计最长 run 1607 点，拆成多段）；
   面对象直接把轮廓写成一个闭包，没有这种拆分。

---

## 8. 未证实项（本轮刻意不碰）

| 偏移 | 本轮处理 | 说明 |
|---|---|---|
| +0x066 | 继承模板值 1 | 全语料 135 条 CEmbLine 恒为 1，无区分力 |
| +0x072 | 继承模板值 0 | 疑似底色/underlay，未证实 |
| +0x02A | 继承模板值 1 | 疑似「闭合/描边开关」，闭合填充样本里唯一为 1 |
| +0x074 | 继承模板值 2 | 与 0x02A 同步变化，疑似针法类型 |
| +0x094 | 继承模板值 45 | 取值分布像角度但基线对不上，未证实 |
| PE-DESIGN 渲染时的 fill 覆盖率差异（§6.1）| 只测量不解释 | 为什么 #FFF8E7 的覆盖率比 #E8D5B7 低 11%，需要看渲染器 |

另外：PE-DESIGN 保存（Ctrl+S）不会按对象重算 PEC（re8 里程碑 A 已证），所以本次验收全部走
「打开后由对象重算的状态栏 / 绣花顺序 / 画布」这三条，不用「改字节->重开->面板变化」。

---

## 9. 交付物

```text
/root/zzwork/re9/build_v9_regions.py     生成器（CLI: --svg --regions --template --out
                                        --template-fill-class [--template-elem] [--max-points]
                                        [--place affine|abs] [--offset dx,dy] [--split-subpaths]
                                        [--close-point] [--limit] [--report]）
/root/zzwork/re9/findings-regions.md    本文件
/root/zzwork/re9/scan_templates.py      59 个官方样本的 CEmbLine 字段普查（找模板用）
/root/zzwork/re9/analyze_scan.py, dump_points.py, dump_header.py, dump_tail.py, check_rows.py,
                 probe_frame.py, compare_bbox.py, svg_subpaths.py, area_by_color.py,
                 area_contours.py, verify_out.py, run_stats.py     —— 本次全部取证脚本
/root/zzwork/re9/analyze_canvas.py, canvas_vs_area.py, classify_canvas.py, canvas_coverage.py,
                 density_probe.py                                  —— 画布取色/覆盖率测量

C:\temp\pe-test\r9_regions_full.pes      交付样本（79 对象）
C:\temp\pe-test\r9_regions_full.report.json
C:\temp\pe-test\r9_regions_split.pes     对照（133 对象，子路径拆分）
C:\temp\pe-test\r9_runs_cmp.pes          对照（221 对象，re6 run 方案）
C:\temp\pe-test\tutorial_6-autopunch.pes 模板副本（只读样本）
C:\temp\pe-test\regions-editable.svg / regions.json
C:\temp\pe-test\r9_regions_full_shot.png 验收截图（全窗：绣花顺序 79 项 + 画布填充 + 状态栏 22769）
C:\temp\pe-test\r9_regions_split_shot.png
C:\temp\pe-test\r9_template_shot.png     模板自身打开（13 项 / 14000 针）
C:\temp\pe-test\r9_status_full.png        状态栏裁切（73.30 x 88.90 / 22769）
C:\temp\pe-test\r9_canvas_zoom.png        画布 2x 放大（可见填充纹路与桥接线）
C:\temp\pe-test\re9\*.txt                 探针原始输出（TITLE/TOP/CHILD/UIA/SEWING_ORDER_SUBWND）
```

仓库内文件零改动：`git status --porcelain` = 0 行（re2/re4/re5/re6/re8 全部只 import 未修改）。
