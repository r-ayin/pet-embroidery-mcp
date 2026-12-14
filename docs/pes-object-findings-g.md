# PES v9 自造几何生成器 — 生成规则与 PE-DESIGN 实测

产物目录 `/root/zzwork/re3/`；Windows 验证目录 `C:\temp\pe-test\`。
模板：`StemAndCandlewick_Sample.pes`（PE-DESIGN NEXT 自带样本，拷到 `/root/zzwork/re3/` 使用）。
验证器：PE-DESIGN NEXT（Embedit.exe，中文界面）+ `/mnt/c/temp/pe-test/open_pes.ps1`、`uia_by_title.ps1`、`cap_by_title.ps1`。

## 0. 结论速览

1. `build_shape_pes.py` 已可用：**模板头 + u16 N + N 个 CEmbLine 元素 + 残块 16+24N + 对象表 12N + 模板 PEC**，全部按公式生成。
2. 三个变体全部被 PE-DESIGN NEXT 接受并正确渲染：标题=文件名、状态栏有内容尺寸与针迹数、画面上是自造几何（不是模板图）。
3. `split_elements.py --verify` 反解全绿：count/元素数/体长/末元素+残块==表起点/拼回逐字节一致。
4. **关键坑**：CEmbLine 属性头里的两个 u16（体 +0x12E、+0x13A）是点数派生字段，值 = n - delta（candlewick 线 delta=2）。n 变化时必须同步改，否则打开瞬间 CRT Runtime Error 崩溃。
5. **更关键**：**标题=文件名不等于成功**。崩溃时窗口标题依然是文件名，必须同时看 ①UIA 里有没有 `Microsoft Visual C++ Runtime Library / Runtime Error!` 对话框 ②状态栏有没有尺寸/针迹 ③画面。

## 1. 文件结构（生成口径）

```
#PES0090 头 [0x000 .. count_off)
u16 N                      # count_off = 首个元素 tag 前 2 字节
N 个元素                    # 见下
残块 16 + 24*N             # 16 x 0x00 + 每对象 2 行 (id, item, 1)，item 依次 0,2,1
对象表 12*N                # 每对象 1 行（同一行序列的第 3 行）
PEC 段                     # 原样复制模板；文件 8..12 的 u32 改指新 PEC 起点
```

注意：残块和「对象表」在物理上是**同一条 12 字节行序列**（16 字节 0x00 + 3N 行）；
`split_elements.py` 只是把最后 N 行切出来叫对象表。完整行序列 = `(id, 0, 1) (id, 2, 1) (id, 1, 1)`，id = 0..N-1。

### 元素

```
首个对象： FF FF | 00 00 | u16 08 | "CEmbLine" | 体
后续对象： 01 80 (0x8001)                        | 体      # 引用第 1 个已注册类
体 = 0x142 字节定长头 + u16 n + n * 14 字节点组
点组 = i16 x, i16 y, i16 h1x, i16 h1y, i16 h2x, i16 h2y, u16 flag
       flag=0 时手柄不读；折线点手柄全 0、flag 全 0
```

体长公式（实测校准，生成器自检逐元素核对）：

| 类 | 体长 |
|---|---|
| CEmbLine | `0x142 + 2 + 14*n`（5 点=394，6 点=408，200 点=3124） |

定长头里必须写对的字段：

| 偏移 | 内容 | 生成值 |
|---|---|---|
| +0x00 | bbox1 (4 x i16) | 设计坐标点集 bbox (x1,y1,x2,y2) |
| +0x08 | bbox2 (4 x i16) | 同 bbox1 |
| +0x10 | 仿射 6 x f32 | `(1,0,0,1,0,0)`，点直接写设计坐标（0.1mm） |
| +0x12E | u16 点数派生 | `n - delta` |
| +0x13A | u16 点数派生 | `n - delta` |
| +0x142 | u16 n | 点组个数 |

`delta` 从模板元素反推：`delta = 模板元素 n - u16@+0x12E`。
实测：StemAndCandlewick（candlewick 线）delta=2；Gradation（渐变填充线）delta=1，但渐变填充头对 n 变化还有别的派生状态，见 §5。

## 2. 生成器用法

```bash
PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
cd /root/zzwork/re3

# 一条折线：点列 mm（相对坐标，bbox 中心会平移到 --pos）
"$PY" build_shape_pes.py --template StemAndCandlewick_Sample.pes --out v1_line.pes \
    --points "0,-15;20,-15;20,5;0,15;-20,5;-20,-15" --pos 100,100

# N=3：--points/--pos 成对出现，顺序即对象顺序
"$PY" build_shape_pes.py --template StemAndCandlewick_Sample.pes --out v2_three.pes \
    --points "0,-12;22,0;0,12;0,-12"        --pos 78,95 \
    --points "0,-10;30,-10;30,10;0,10;0,-10" --pos 122,95 \
    --points "0,0;12,12;24,0;36,12;48,0"     --pos 100,125

# 200 点曲线（--shape rect/star/zigzag/curve，--n 控制点数）
"$PY" build_shape_pes.py --template StemAndCandlewick_Sample.pes --out v3_curve200.pes \
    --shape curve --n 200 --size 60x16 --pos 100,100
```

输入三要素与要求一致：**模板 sample + 一组点（也可 `--shape` 自动生成矩形/星形/锯齿/曲线）+ 目标 mm 位置**。
输出：模板头 + count=1 或 N + CEmbLine 元素 + 残块 + 对象表 + 模板 PEC，并自动跑自检。

模板选择要点：模板必须含 CEmbLine（StemAndCandlewick / Gradation / ShapeTool 都可以取到属性头），
且**属性头与文件头应来自同一个模板**（颜色/线程表索引才自洽）。

## 3. 自检数字（`split_elements.py --verify`，外部工具复核）

| 文件 | 大小 | PEC | count | 元素体长 | 末元素 | 残块 | 表起 | 拼回 |
|---|---|---|---|---|---|---|---|---|
| v1_line.pes | 6247 B | 0x2C0 | 1 | 408 (n=6) | 0x28C | 40 = 16+24 | 0x2B4 | 6247 B 逐字节一致 |
| v2_three.pes | 7083 B | 0x604 | 3 | 380(n=4) / 394(n=5) / 394(n=5) | 0x588 | 88 = 16+24*3 | 0x5E0 | 7083 B 逐字节一致 |
| v3_curve200.pes | 8963 B | 0xD5C | 1 | 3124 (n=200) | 0xD28 | 40 = 16+24 | 0xD50 | 8963 B 逐字节一致 |

生成器内置自检（全部 OK）：count、元素数、类名、体长 `0x142+2+14n`、`0x12E/0x13A==n-2`、
残块 `16+24N`、末元素+残块==表起点、表起==PEC-12N、残块+表==PEC、3N 行对象表、拼回一致、PEC 偏移自洽。

PEC 偏移核对：v1 0x2C0、v2 0x604、v3 0xD5C，与文件 8..12 的 u32 一致。

## 4. PE-DESIGN 打开结果

判定方式：`uia_by_title.ps1` 查错误对话框 + `cap_by_title.ps1`（PrintWindow）抓窗口 + 读状态栏。

| 变体 | 窗口标题 | 状态栏（原文） | 画面 | 截图 |
|---|---|---|---|---|
| v1_line.pes（1 条 6 点折线，40x30mm @ (100,100)） | `v1_line.pes - Layout & Editing` | `总计: 宽度 = 41.50 毫米, 高度 = 32.10 毫米, 针迹 = 145` | 自造五边形折线 | `C:\temp\pe-test\v1f_win.png` |
| v2_three.pes（3 条折线 @ (78,95)/(122,95)/(100,125)） | `v2_three.pes - Layout & Editing` | `总计: 宽度 = 72.30 毫米, 高度 = 49.70 毫米, 针迹 = 342` | 三角形 + 矩形 + 锯齿，三处独立 | `C:\temp\pe-test\v2f_win.png` |
| v3_curve200.pes（200 点正弦曲线，60x16mm） | `v3_curve200.pes - Layout & Editing` | `总计: 宽度 = 62.80 毫米, 高度 = 17.80 毫米, 针迹 = 104` | 一条完整正弦曲线 | `C:\temp\pe-test\v3f_win.png` |

尺寸比输入大 1.5mm 左右是 candlewick 线的针迹宽度外扩（40x30 → 41.50x32.10；60x16 → 62.80x17.80），不是坐标错误。
v2 的 72.30 宽 = 右组 30mm 宽 + 左组 22mm + 间距，与三点位置一致；针迹 342 = 145 量级的 3 条线累加。

## 5. 失败复盘：第一版为什么打开就崩

### 症状

第一版（模板 `Gradation_Sample.pes`，5 点闭环矩形）打开后窗口标题仍是 `v1_line.pes - Layout & Editing`，
但 UIA 里出现：

```
Window | Microsoft Visual C++ Runtime Library
Pane   | Runtime Error!
       | This application has requested the Runtime to terminate it in an unusual way.
```

画布空白、绣花顺序为空、状态栏没有尺寸/针迹。**只看标题会误判为成功。**

### 第一个结构差异字节

崩溃文件 `t3_n5.pes`（首版同构造）：

```
元素体起点 0xCE；
0x1FC (体+0x12E) = 35          <-- 派生字段还停在模板的 n=36 时代
0x208 (体+0x13A) = 7
0x210 (体+0x142) = 5           <-- 实际点数 n=5
```

即「点数派生字段 = 35、真实点数 = 5」，是整份文件里第一处违反公式的字段。

### 分级实验（同目录，均可复现）

| 编号 | 模板/属性头 | n | +0x12E / +0x13A | 结果 |
|---|---|---|---|---|
| t2_count1 | Gradation，元素体原字节 | 36 | 35 / 7（原样） | 打开正常 |
| t5d | Gradation | 36（点全换） | 35 / 0 | 打开正常，1758 针（闭环填充） |
| t5e | Gradation | 35 | 34 / 0 | 打开正常 |
| t3_n5 | Gradation | 5 | 35 / 7（未改） | **CRT Runtime Error** |
| t4a | Gradation | 5 | 4 / 0 | **CRT Runtime Error** |
| t4c | Gradation | 5 | 3 / 3 | **CRT Runtime Error** |
| t8a | Gradation | 5（闭环） | 5 / 0 | **CRT Runtime Error** |
| t6_zig5 | Gradation | 5（开折线） | 4 / 0 | 打开，但针迹 = 0 |
| s1/s2/s3 | **StemAndCandlewick** | 4 / 5 / 10 | n-2 | 打开正常，分别为 142 / 167 / 182 针 |
| v1/v2/v3 | StemAndCandlewick | 6 / 4,5,5 / 200 | n-2 | 打开正常，见 §4 |

### 修复

1. 属性头改用 `StemAndCandlewick_Sample.pes` 里第一条 CEmbLine 的 0x142 字节（candlewick 线，输出的是真正的线迹）；
2. 生成时把 +0x12E、+0x13A 写成 `n - delta`，delta 从模板元素反推（Stem=2）；
3. 文件头（含线程表/四个变长节）与 PEC 也取自同一个模板，颜色索引自洽。

### 仍未定

- Gradation（渐变填充）属性头对 n 变化**还有别的派生状态**：把 +0x12E/+0x13A 改成 n-1、n、n-2 都崩；
  同属性头配 n=35/36 正常。结论：**渐变填充头不适合直接套任意点数**，本次不用它。
- +0x12E / +0x13A 的确切语义（「段数/针迹段数」哪种）还没有反汇编证据，只有「= n-delta」的强相关实测。

## 6. 已知边界与注意事项

1. n ≥ 2；`--points` 每个对象至少 2 点。
2. 点坐标是设计坐标（0.1mm）。模板的设计页大致在 58..142mm 区间（Stem 内容 bbox 58.4..142.1 / 52.7..143.2），
   点放这个区间才会落在画布页面内；放 30..70mm 也能打开，但图形跑到页面外。
3. 对象表行序采用 `(id,0,1)(id,2,1)(id,1,1)`（与 MotifOffset/Gradation/StemAndCandlewick 一致）；
   行顺序似乎表示绣花顺序，N 个对象按 id 顺序即可。
4. PEC 原样复制，只改 8..12 的偏移。PE-DESIGN 打开时按对象重算针迹：证据是 v2 三个对象的针迹 342、
   v1 145，与模板 PEC 的 4908 针完全不同；且绣花顺序面板按对象列出 1/2/3。
5. 线程表数量不必等于对象数（Gradation 3 线程 / 2 对象；MotifOffset 5 线程 / 4 对象），生成器不动头部线程表。
6. 判定成功必须三件套：标题 + 无 Runtime Error 对话框 + 状态栏尺寸/针迹（或画面）。

## 7. 复现命令

```bash
PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
cd /root/zzwork/re2 && "$PY" split_elements.py /root/zzwork/re3/v{1,2,3}*.pes --verify
cp /root/zzwork/re3/v1_line.pes /mnt/c/temp/pe-test/
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -ExecutionPolicy Bypass \
  -File "C:\temp\pe-test\open_pes.ps1" "C:\temp\pe-test\v1_line.pes" "C:\temp\pe-test\v1f.png" 26
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -ExecutionPolicy Bypass \
  -File "C:\temp\pe-test\uia_by_title.ps1" "v1_line.pes"
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -ExecutionPolicy Bypass \
  -File "C:\temp\pe-test\cap_by_title.ps1" "v1_line.pes" "C:\temp\pe-test\v1f_win.png"
```

辅助脚本（都在 `/root/zzwork/re3/`）：`probe*.py` 结构探查、`gen_tests.py` / `gen_t4.py` / `gen_t5.py` / `gen_t6.py` / `gen_t7.py` / `gen_t8.py` 分级实验。
