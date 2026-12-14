# PES v9（#PES0090）对象段「按元素切分」实测结论

产物目录：/root/zzwork/re2/
- split_elements.py  按公式切元素 + 自检（--verify）
- move_circles.py    基于切分结果改 bbox / 仿射平移，体长与 count 不变
- sweep.py           全语料覆盖率扫描
- findings-split.md  本文件

样例目录（只读，未改动）：/mnt/c/Program Files (x86)/Common Files/BIL/PE-DESIGN NEXT/Sample/Layout & Editing/

---

## 1. 结论速览

1. 元素切分可以完全按公式做，不需要在体里搜 0xFFFF / 0x8001。两个指定样本都走通：
   MotifOffset 4/4、ShapeTool 6/6，元素数 == 头部 count。
2. **lead 给的前提「末元素终点 == 对象表起点」实测不成立**：元素之后、对象表之前
   还有一段残块（MotifOffset 112 B、ShapeTool 166 B）。正确关系是
   末元素终点 + 残块 == 对象表起点，见 §5。
3. 把元素按原字节拼回文件，在全部走通的样本上逐字节等于原件（cmp 级别）。
4. CEmbCirc 的体长公式被校准为「定长 0x142 + 18 B 尾」= 340 B，
   不是 lead 给的 16+24+266+…+18 = 350 那种形式，见 §6。
5. 几何修改：5 个改后文件全部被 PE-DESIGN NEXT 接受，窗口标题都是文件名
   （不是「无标题」），见 §8。

---

## 2. 对象段布局（实测）

    [PES 头][... "EMBROIDERY\0" 等][u16 count][count 个元素][残块][对象表 12*count][PEC ...]

- count 就在首个元素（第一个 0xFFFF 新类标记）之前 2 字节。
- 对象表 = PEC 起点往前 12*count 字节，每行 <u32 object_id, u32 item_id, u32 1>。
- 元素 = 2 字节 class tag + 体：
  - tag == 0xFFFF：新类，紧跟 u16 schema(=0)、u16 namelen、类名
  - tag == 0x8000|k：引用第 k 个已注册的新类（1 基）
    MotifOffset 里首个元素注册 CEmbCirc，后面 3 个用 0x8001 引用它 → 1 基成立。

---

## 3. 校准后的体长公式表

所有形状体共用同一个定长头：

    +0x000  8 x i16   两个 RECT（bbox1 / bbox2）
    +0x010  6 x f32   仿射 m0..m5，x_design = m0*x + m2*y + m4
                                y_design = m1*x + m3*y + m5
    +0x028 .. +0x142  逐对象属性区（定长）
    +0x142  u16 n     点组个数（CEmbCirc 这一位不是点数）

| 类 | 体长（实测校准） | 说明 |
|---|---|---|
| CEmbCirc | 0x142 + 18 = 340（定长） | 圆没有点组；0x142 起 18 B 私有尾：u16(=0) + u32 + u32 + 4 x i16 矩形 |
| CEmbLine | 0x142 + 2 + 14*n | 0x142 是点数 n，随后 n 个 14 B 点组 |
| CEmbSpecialShape | 0x142 + 2 + 14*n | 同上 |
| CEmbRect | 0x142 + 8 | 尾部两个角点（4 x i16），无点组 |

CEmbCirc 另有 342 B 变体（LineSew / RegionSew / PipingStitch），多出的 2 字节
在 0x28..0x142 属性区里，不在尾部。当前实现走到那里会报「非法 tag 0x02D5」，见 §9。

---

## 4. 元素表（两个指定样本）

### MotifOffset_Sample.pes（11275 B，PEC=0xAB5，count=4）

    #  tag     类型  类名       体起点     体长   元素起止
    0  0xFFFF  new  CEmbCirc   0x0004BF   340   0x0004B1..0x000613 (354 B)
    1  0x8001  ref  CEmbCirc   0x000615   340   0x000613..0x000769 (342 B)
    2  0x8001  ref  CEmbCirc   0x00076B   340   0x000769..0x0008BF (342 B)
    3  0x8001  ref  CEmbCirc   0x0008C1   340   0x0008BF..0x000A15 (342 B)

    元素结束 0xA15 → 残块 0xA15..0xA85 (112 B) → 对象表 0xA85..0xAB5
    对象表：(2,1,1) (3,0,1) (3,2,1) (3,1,1)

### ShapeTool_Sample.pes（25214 B，PEC=0xC82，count=6）

    #  tag     类型  类名                  体起点     体长   元素起止
    0  0xFFFF  new  CEmbSpecialShape      0x000226   464   0x000210..0x0003F6 (486 B)
    1  0xFFFF  new  CEmbCirc              0x000404   340   0x0003F6..0x000558 (354 B)
    2  0xFFFF  new  CEmbLine              0x000566   352   0x000558..0x0006C6 (366 B)
    3  0x8001  ref  CEmbSpecialShape      0x0006C8   422   0x0006C6..0x00086E (424 B)
    4  0x8001  ref  CEmbSpecialShape      0x000870   422   0x00086E..0x000A16 (424 B)
    5  0x8001  ref  CEmbSpecialShape      0x000A18   380   0x000A16..0x000B94 (382 B)

    元素结束 0xB94 → 残块 0xB94..0xC3A (166 B) → 对象表 0xC3A..0xC82
    对象表：(1,1,1) (2,0,1) (2,2,1) (5,0,1) (5,2,1) (5,1,1)

类注册顺序（1 基）：1=CEmbSpecialShape 2=CEmbCirc 3=CEmbLine（0x8001 指 CEmbSpecialShape）。

---

## 5. 自检（实测输出）

命令行：python split_elements.py MotifOffset_Sample.pes ShapeTool_Sample.pes --verify

### 自检 1：切出的元素数 == 头部 count

    MotifOffset_Sample.pes  count=4 切出=4 -> OK
    ShapeTool_Sample.pes    count=6 切出=6 -> OK

### 自检 2：末元素终点 vs 对象表起点

    MotifOffset: 元素末=0xA15 残块=112 表起=0xA85 -> OK（0xA15+112 == 0xA85）
    ShapeTool:   元素末=0xB94 残块=166 表起=0xC3A -> OK（0xB94+166 == 0xC3A）

**与 lead 前提的偏差（重要）**：残块不为 0，所以「末元素终点 == 对象表起点」
在原始字节上不成立。残块实测结构：

- 前 16 字节在 MotifOffset / Gradation / StemAndCandlewick 三个文件里都是 16 个 0x00；
- 之后是 12 字节 x 2 x count 的三元组表，每行 <u32 X, u32 item, u32 1>，
  item 在 0/1/2 里循环（样例里 8 行 / 12 行 / 56 行 = 2 x count）；
- ShapeTool 例外：166 = 16 + 24*6 + 6，多 6 字节（00 00 03 00 03 00），
  末元素是 CEmbSpecialShape，疑为该类的收尾字段，尚无第二个样本可对照。

结论：24*count + 16 这个规律在 3 个文件上精确成立（Gradation 64、MotifOffset 112、
StemAndCandlewick 688），ShapeTool 多 6 字节。

### 自检 3：按原字节拼回 == 原件（cmp 级别）

    MotifOffset_Sample.pes  拼回 11275 B  逐字节一致=True
    ShapeTool_Sample.pes    拼回 25214 B  逐字节一致=True

拼回方式：PES头 + u16 count + 各元素原字节 + 残块原字节 + 对象表原字节 + PEC及之后，
再与源文件逐字节比较（reassemble() 在 split_elements.py 里）。

### 覆盖率（全语料 23 个 .pes）

    Gradation_Sample.pes          count=2   OK   残块 64
    MotifOffset_Sample.pes        count=4   OK   残块 112
    ShapeTool_Sample.pes          count=6   OK   残块 166
    StemAndCandlewick_Sample.pes  count=28  OK   残块 688
    其余 19 个失败（未校准的类），失败点都带精确偏移，见 §9。

---

## 6. 与 lead 给的 CEmbCirc 公式的差异（校准结果）

lead 给的：body = 16(两 RECT) + 24(仿射) + 266(固定) + (2+2k)(CGradPat)
                 + (2+n*|CTilePat|)(tile) + 18 = 350 + 变长部分。
对 MotifOffset 会得到 >= 350，与实测 340 差 10 字节以上。

实测校准（MotifOffset 4 个圆、ShapeTool 1 个圆、FloralLine1/2 各 2 个圆，全部 340）：

    CEmbCirc body = 0x142(322) + 18 = 340        圆无点组
    (0x142 起的 18 B = u16(0) + u32 + u32 + 4 x i16 矩形)

验证方式不是靠猜：MotifOffset 里 4 条圆的边界由后一条元素的 class tag 钉死
（0x613 / 0x769 / 0x8BF 三处都是 0x8001，且其后 bbox 合法），
相邻 tag 间距恒为 342 = 2(tag) + 340(body)。

与 lead 模型的差异点：
- 「两 RECT + 仿射」= 40 B，对；
- 属性区不是 266：0x28..0x142 共 282 B 全算进定长头（266 + 16 的 4 个 f32 单位矩阵）；
- 「(2+2k)(CGradPat) + (2+n*|CTilePat|)」在 MotifOffset/ShapeTool 上不存在
  （k=0、tile 数=0），所以体长恒定 340；
- 「18(私有尾)」对，就是 0x142 之后那 18 字节；
- 342 变体多出的 2 字节在属性区，不是尾部。

---

## 7. 可用的几何字段（这次改动用到的）

单个 CEmbCirc 体里会随「圆的位置」变化的字段（4 个圆两两对比得出）：

    0x00..0x0F   bbox1 / bbox2（8 x i16，各 4 x i16）
    0x10..0x27   仿射 m0..m5（m4,m5 是设计坐标下的平移，单位 0.1 mm）
    0x2a 0x2e 0x40 0x72 0x96 0xbc 0xc8   个别单字节（推测是 motif 序号一类）

关键实测：**m4/m5 是绝对平移，1 单位 = 0.1 mm**。把某个圆的 m4 加 400（+40 mm），
设计宽度从 89.50 mm 变成 129.50 mm，高度 89.30 mm 不变，针迹数 3057 不变 ——
精确 +40.00 mm。

bbox 改动只带动很小的变化（+0.3 mm 级别）：bbox 更像缓存/裁剪框，不是位置真源。
所以「把圆搬到某个设计坐标」要用仿射平移；bbox1/bbox2 跟着平移改是为了保持自洽。

另外：PE-DESIGN 打开时不会把设计重新归零 —— 四个圆一起 +30 mm 后，内容相对固定
画布框整体右下移，但状态栏报的「宽度/高度」是内容尺寸，平移不变，仍是 89.50 x 89.30。

---

## 8. 几何修改 + PE-DESIGN NEXT 打开验证

验证方式：pe_print.ps1（PrintWindow 抓窗口，不抢前台）+ 读进程 MainWindowTitle。
判定口径：标题 = 文件名 → 接受；显示「无标题」→ 被拒。
（注：Program Files 下的样本只读，PE-DESIGN 打不开，必须先拷到可写目录。）

| 文件 | 改动 | 改了哪些字节 | 窗口标题 | 状态栏 |
|---|---|---|---|---|
| base.pes（基线） | 无 | 0 | base.pes - Layout & Editing | 89.50 x 89.30，3057 针 |
| mv_bbox.pes | 4 个圆按目标改 bbox1/bbox2 | 60 B，全在 4 个体内 | mv_bbox.pes - Layout & Editing | 89.50 x 89.60，3052 针 |
| mv_affine.pes | 4 个圆 m4/m5 平移到 (10,10)(30,10)(10,30)(30,30) mm | 32 B，全在 4 个体内 | mv_affine.pes - Layout & Editing | 92.40 x 52.60，3012 针 |
| mv4.pes | 同上相对布局，整体挪到 50..70 mm（为了看得见） | 31 B | mv4.pes - Layout & Editing | 92.40 x 52.60，3012 针 |
| diag_aff.pes | 只把 e2 的 m4 +400（+40 mm） | 1 B | diag_aff.pes - Layout & Editing | 129.50 x 89.30，3057 针 |
| uniform.pes | 4 个圆一起 +300/+300（+30 mm） | 32 B | uniform.pes - Layout & Editing | 89.50 x 89.30，3057 针 |

**全部 5 个改后文件都被接受（标题都是文件名，没有「无标题」）。**

其中 diag_aff 是最干净的证据：只改了 1 个字节（m4 浮点值），宽度精确 +40.00 mm，
针迹数和高度不变，画面上被移动的那个圆（浅蓝轮廓）正好右移 40 mm。

mv4 的画面上可以清楚看到 4 个圆从「2 组各 2 个重叠」变成「4 个互相错开」，
说明 4 条元素各自平移成功。

mv_affine（严格按要求的目标坐标）画布内看不到图形：4 个圆落在 10..30 mm 这一小块，
被画在固定画布框的左上角外侧（视图没有自动跟随）；但文件本身被接受，状态栏尺寸
也从 89.50 x 89.30 变成 92.40 x 52.60，即几何确实变了。mv4 是同相对布局挪到
可视图区后的对照文件。

说明：状态栏 92.40 x 52.60 与「4 个圆 200 单位间距 + 约 215 单位直径」推出来的
41.5 x 41.5 不一致 —— 因为这个文件是 MotifOffset（motif 图案按绝对设计坐标平铺），
圆一移动，被生成的 motif 数量/范围就跟着变，所以内容尺寸不等于圆的包围盒。
这是 PE-DESIGN 的生成行为，不是改动出错。

产物（都在 C:\temp\pe-test\，Windows 侧）：
base.pes / mv_bbox.pes / mv_affine.pes / mv4.pes / diag_aff.pes / uniform.pes
pw_base.png / pw_bbox.png / pw_affine.png / pw_mv4.png / pw_diag.png / pw_uniform.png

---

## 9. 未闭合项

1. **未校准的类**（19/23 样本卡在这里），失败点精确到偏移：

        CEmbOne     ChristmasTree@0x17C, Largelace@0x8A, Lily@0x17C
        CEmbNText   MotifStitch@0x5E0, Text@0x1D8
        CEmbPunch   pansy1@0x96A, pansy2@0x317, bouquet@0x289E
        CEmbSText   SmallFont@0xA4
        CEmbDText   TransformLetter@0xA4

   这些是容器/文字/打孔类，体内还套着别的对象（例如 CEmbOne 后面紧跟 CSewSeg），
   体长不是单一公式能给的，需要递归解析。

2. **类引用索引跨容器**：BigFlower 在第 38 个元素处出现 0x8027（引用第 39 类）
   但只见过 2 类 —— 说明索引空间是整个归档里注册过的全部类（含容器内部嵌套注册的），
   不递归解析容器就无法把这张类表建全。

3. **CEmbCirc 的 342 变体**：多出的 2 字节在属性区，具体哪一段还没定位；
   需要一对 340/342 的同源样本（同图不同存法）才能钉死。

4. **ShapeTool 残块多 6 字节**：只有 CEmbSpecialShape 末尾这一个样本，
   待第二个同样收尾的文件确认。

5. 残块语义（那 12 字节 x 2 x count 的三元组到底是什么）没解出来，只确定了尺寸
   规律和字段形状。它不影响「按元素切分」和本轮的几何改动，因为改动全部落在
   元素体内部、长度不变。
