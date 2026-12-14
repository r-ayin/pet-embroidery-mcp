# 打版输出接进 v9 生成器 — 我们的设计（kiss-v6-final）→ #PES0090 实测报告

产物目录 `/root/zzwork/re4/`；Windows 验证目录 `C:\temp\pe-test\`。
模板 `StemAndCandlewick_Sample.pes`（#PES0090，PE-DESIGN NEXT 自带样本）。
源设计 `/mnt/c/Users/admin/Downloads/kiss-hybrid-v6-final/kiss-v6-final.pes`（#PES0060，8 色块 15607 针，pyembroidery 读 8 blocks / 15703 STITCH）。

## 0. 结论

1. 8 个色块 → 8 个 CEmbLine 元素，`kiss-v6-v9.pes` 被 PE-DESIGN NEXT 正常打开并重算针迹：
   **总计 宽度 61.20 mm、高度 78.00 mm、针迹 = 7490**，绣花顺序 8 项，无 Runtime Error。
2. `split_elements.py --verify` 全绿：count 8/8、元素末+残块==表起、拼回 27317 B 逐字节一致。
3. 元素定位用**仿射 m4/m5**（点列 = 局部坐标），实测生效；等价写法（identity + 绝对点）同在 v1..v3 上验证过，本设计用仿射版。
4. 另出 800 点/色块的高密度版 `kiss-v6-v9-hd.pes`：针迹 16227（≈源 15607），同样被接受。

## 1. 口径（与 re3 生成器一致，全部沿用已跑通公式）

```
[模板头 0 .. count_off)][u16 N][N 个 CEmbLine][残块 16+24N][对象表 12N][模板 PEC]
元素 = tag(首 FF FF 00 00 + u16 08 + "CEmbLine"；其余 0x8001) + 体
体   = 0x142 定长头 + u16 n + n*14 点组 (i16 x, y, h1x, h1y, h2x, h2y, u16 flag)
```

本设计写死的字段：

| 偏移 | 值 |
|---|---|
| +0x00 bbox1 | affine 后的设计坐标 bbox（整数 0.1mm） |
| +0x08 bbox2 | bbox1 四周各 +8（模板实测的描边外扩量，5..18 视元素而异） |
| +0x10 仿射 | `(1,0,0,1, 699, 594)`：m4/m5 = 平移，点列写局部坐标 |
| +0x12E / +0x13A | `n - 2`（模板 delta=2，StemAndCandlewick 的 candlewick 线） |
| +0x142 | u16 n |
| 点组 flag | 0（折线点，手柄不用） |

仿射语义实测（模板 28 元素全部核对）：`设计坐标 = m0*x + m2*y + m4, m1*x + m3*y + m5`，
代入后 27 条 CEmbLine 的 affine(points) bbox 与体里 bbox1 逐元素吻合（模板自身 m0..m3 是旋转 63.4°+1.28 缩放）。

## 2. 源设计 → 点列

`design_lib.py`：pyembroidery 读 STS/JUMP/TRIM/COLOR_CHANGE，按色块切、块内按 trim/jump 切 run。

| 块 | 线名 | 针迹 | run 数 | 抽取后点数 |
|---|---|---|---|---|
| B0 | Beige | 2442 | 6 | 199 |
| B1 | Light Brown | 48 | 1 | 48 |
| B2 | Black | 6289 | 19 | 198 |
| B3 | Dark Brown | 4763 | 50 | 200 |
| B4 | Pewter | 1549 | 10 | 199 |
| B5 | Khaki | 326 | 6 | 200 |
| B6 | Black | 101 | 1 | 101 |
| B7 | Dark Brown | 185 | 3 | 185 |

抽稀 = `path_uniform`：run 间按长度比例分 200 点预算，每 run 至少首尾 2 点，run 内均匀采样；
run 先用贪心最近邻重排（`order_runs_nn`），把块内跳线距离压短（B3 原始 gap 合计 384mm）。

平移：源 bbox 0..606 x 0..775（60.6 x 77.5 mm），模板内容区 583..1421 x 527..1436（58.3..142.1 x 52.7..143.6 mm），
取中心对齐 `(tx,ty)=(699,594)` → 设计落在 **69.9..130.5 x 59.4..136.8 mm**，在模板页面区内。

y 方向：pyembroidery 的 y = 画布 y（向下为正）。判据两条：① 源数据 y-down 渲染与 `design-preview.png` 一致；
② 既有 v2_three 渲染图（三角形@78,95 / 矩形@122,95 / 锯齿@100,125）里锯齿在下方，即设计 y 向下增大。故点列 y 原样写入，无需翻转。

## 3. 自检（`split_elements.py` 反解，外部复核）

```
cd /root/zzwork/re2 && python split_elements.py /root/zzwork/re4/kiss-v6-v9.pes --verify
文件 kiss-v6-v9.pes  大小 27317  PEC=0x550E
对象段: count 在 0xE4 (值 8)，首个元素 0xE6，对象表 0x54AE..0x550E
元素结束 0x53DE；残块 0x53DE..0x54AE (208 B)；对象表 8 行
自检: count=8 切出=8 -> OK | 元素末=0x53DE 残块=208 表起=0x54AE -> OK | 拼回 27317 B 逐字节一致=True
```

生成器内置自检 11 项全 OK：count / 元素数 / 类名 / 体长 `0x142+2+14n` / `0x12E=0x13A=n-2` /
残块 `16+24N`(208) / 末元素+残块==表起 / 表起==PEC-12N / 3N 行对象表 / 拼回一致 / PEC 偏移自洽。

| 元素 | 类 | 体长 | n | bbox（mm） |
|---|---|---|---|---|
| e0 | CEmbLine | 2788 | 199 | 72.0..114.7 x 81.5..135.3 |
| e1 | CEmbLine | 674 | 48 | 104.7..110.5 x 95.9..98.7 |
| e2 | CEmbLine | 2774 | 198 | 70.9..128.7 x 60.6..136.8 |
| e3 | CEmbLine | 2802 | 200 | 69.9..129.8 x 61.0..136.8 |
| e4 | CEmbLine | 2788 | 199 | 76.4..128.6 x 101.7..134.7 |
| e5 | CEmbLine | 2802 | 200 | 94.0..114.8 x 82.1..102.1 |
| e6 | CEmbLine | 1416 | 101 | 88.9..101.6 x 63.4..71.9 |
| e7 | CEmbLine | 2592 | 185 | 87.2..110.0 x 96.4..117.1 |

## 4. PE-DESIGN NEXT 实测（三件套）

打开脚本 `C:\temp\pe-test\pe_capture.ps1`（kill 旧进程 → 启动 → PrintWindow 抓窗口 → UIA 全树 dump）。

| 文件 | 点数/块 | 标题 | Runtime Error | 状态栏（原文） | 绣花顺序 | 截图 |
|---|---|---|---|---|---|---|
| kiss-v6-v9.pes | 200 | `kiss-v6-v9.pes - Layout & Editing` | 无（UIA 22 项，无 CV++ 对话框） | `总计: 宽度 = 61.20 毫米, 高度 = 78.00 毫米, 针迹 = 7490` | 8 项 | `C:\temp\pe-test\kiss-v6-v9.png` |
| kiss-v6-v9-hd.pes | 800 | 同名规则 | 无 | `宽度 = 61.00 毫米, 高度 = 79.20 毫米, 针迹 = 16227` | 8 项 | `C:\temp\pe-test\v9_a800_aff.png` |
| v9_c200_aff.pes | 200 | 同上 | 无 | 同上 7490 | 8 项 | `C:\temp\pe-test\v9_c200_aff.png` |

尺寸比输入 60.6 x 77.5 mm 大 0.5~1.5mm 是 candlewick 线描边外扩（与 re3 findings §4 同一现象），不是坐标错误。
针迹 7490 / 16227 是 PE-DESIGN **按对象重算**的结果（模板 PEC 只有 2139 针，与本设计无关），证明 PEC 仅作容器占位。

## 5. 已知限制

1. **颜色**：8 个元素全部套用模板第一条 CEmbLine 的 0x142 属性头，因此整幅只有一个线色（模板线 #FDD9DE）。
   按 per-object 字节差异扫描（27 条 CEmbLine 里只有 32 个字节会变，全部是 bbox/两个坐标块/`0x2C 0x60 0x6A 0x6C 0x6E 0x72` 标志/`0x12E 0x13A` 计数），**属性头里没有颜色索引字段**；
   多色需要重建线程表（模板头 4 线程）+ 找到对象→线程的映射，属下一阶段。
2. 每色块压成**一条**折线（run 之间用直线连），因此块内跳线处会留下连接直线；点预算 200 时可见稀疏，800 时纹理接近原图。
3. 线程表数量（4）与对象数（8）不相等——与 re3 findings §6.5 一致，PE-DESIGN 接受。

## 6. 复现

```bash
PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
cd /root/zzwork/re4
$PY build_v9.py --out kiss-v6-v9.pes --budget 200 --mode uniform --order nn --place affine --preview kiss-v6-v9.png
cd /root/zzwork/re2 && $PY split_elements.py /root/zzwork/re4/kiss-v6-v9.pes --verify
cp /root/zzwork/re4/kiss-v6-v9.pes /mnt/c/temp/pe-test/
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -ExecutionPolicy Bypass \
  -File "C:/temp/pe-test/pe_capture.ps1" "C:/temp/pe-test/kiss-v6-v9.pes" \
  "C:/temp/pe-test/kiss-v6-v9.png" "C:/temp/pe-test/kiss-v6-v9.uia.txt" 30
```

辅助脚本：`design_lib.py`（读源/切块/抽稀/预览）、`build_v9.py`（装配+自检）、`probe_*.py`（结构探查）、
`t1_orient.py`（y 方向判定）、`t2_sample.py`（抽稀策略对比）、`crop.py`（截图裁剪）、`run_pe.sh`（抓窗口一键）。

## 7. 颜色实验（负结果，留给下一阶段）

想让截图更可读，试过直接改头部线程表里那条 `#FDD9DE` 的 24bit RGB（定位 0xB2..0xB4，改成 `#333333`），
文件结构不变、PE-DESIGN 仍正常打开（标题=文件名、无错误对话框、状态栏 61.20 x 78.00 / 7490 一致），
但**画布颜色逐字节没变**（`kiss-v6-dark.png` 与 `kiss-v6-v9.png` 的 canvas 裁剪 sha256 相同）。
结论：对象渲染色不取自 v9 头线程表那 4 条记录，需要在「对象 → 线程/颜色」的映射上继续挖；本设计暂时全部使用模板单色。

不生效的改法已回滚，无残留文件。