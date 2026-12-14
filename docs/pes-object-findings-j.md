# 每 run 一个对象 — #PES0090 生成器 v2（build_v9_runs.py）实测报告

子 agent `pes-runs`，2026-12-14。产物目录 `/root/zzwork/re6/`，Windows 验证目录 `C:\temp\pe-test\`。
**未改动** `/root/zzwork/re4`、`/root/zzwork/re5` 下任何文件（只 import 其中的库）。

## 0. 一句话结论

源设计的 96 个 run（trim/jump 分隔）现在各自成为 1 个 CEmbLine 对象，按 `--max-points 200`
折半拆分后共 **155 个对象**、15762 点；`split_elements.py --verify` 全绿，PE-DESIGN NEXT 正常打开
（标题=文件名、无 Runtime Error、绣花顺序 155 项），状态栏 **宽度 61.90 毫米 / 高度 79.90 毫米 / 针迹 29974**。
块内跳线不再被连成假线：旧版单折线在这 96 个 run 之间画了 **88 段连接线、合计 808.6 mm**，新版为 0。

## 1. 假线是怎么来的（结构性证明）

| 项 | 旧版 `build_v9.py` | 新版 `build_v9_runs.py` |
|---|---|---|
| 每色块对象数 | 1（整块压成 1 条折线） | = 该块 run 数（超长 run 再折半拆） |
| 块内 run 之间 | 用直线相连 → 画出原设计没有的线 | 各自独立对象，无连接段 |
| 对象总数 | 8 | 155（96 run + 59 次折半拆分） |
| 点总数 | 1330（budget 200/块） | 15762（全量源点，共享端点重复计数） |

连接线段长度（按源 run 端点实测，`gapstat.py`）：

| 块 | 线名 | run 数 | 旧版假线合计 | 最长单段 |
|---|---|---|---|---|
| B0 | Beige | 6 | 64.8 mm | 21.6 mm |
| B1 | Light Brown | 1 | 0 | — |
| B2 | Black | 19 | 213.4 mm | **43.3 mm** |
| B3 | Dark Brown | 50 | 384.4 mm | 35.2 mm |
| B4 | Pewter | 10 | 65.1 mm | 13.9 mm |
| B5 | Khaki | 6 | 52.6 mm | 15.3 mm |
| B6 | Black | 1 | 0 | — |
| B7 | Dark Brown | 3 | 28.3 mm | 22.6 mm |
| **合计** | | **96** | **808.6 mm** | 43.3 mm（B2） |

旧版每条折线内部有 `run数-1` 段是「上一 run 终点 → 下一 run 起点」的跳线直连，8 个块共 **88 段**；
新版把这些位置变成对象边界（PE-DESIGN 只画对象外跳线，不属于任何对象的描边），因此画面上没有假线。

## 2. 对象段结构（公式未变，N 换成元素数）

```
[模板头 0 .. count_off)][u16 N][N 个 CEmbLine][残块 16+24N][对象表 12N][模板 PEC]
元素 = tag + 体；体 = 0x142 定长头 + u16 n + n*14 点组
  首个对象 tag = FF FF | u16 0 | u16 9 | "CEmbLine"；其余 tag = 0x8001（引用第 1 个类）
  +0x00  8 x i16   bbox1(仿射后设计坐标) / bbox2(四周 +8)
  +0x10  6 x f32   仿射 (1,0,0,1, 699, 594)，点列写局部坐标
  +0x2E  u16       线色号 = 线程表下标 = 该 run 所属色块下标（0 基）
  +0x12E / +0x13A  u16 = n - delta（本模板 delta=2）
  +0x142 u16 n
```

本设计的实测值：`count=155`，元素末 `0x424BD`，残块 `3736 = 16+24*155`，对象表 `0x43355`，PEC `0x43A99`。

**颜色**：头部线程表重建成「每个色块 1 条」（8 条），`name` 写非色号的 `C1..C8` 强制走 RGB 通道
（依据 re5/findings-color.md），元素 `+0x2E` 写所属色块下标。B2/B6 同为 Black、B3/B7 同为 Dark Brown，
因此 8 条线程里有两对 RGB 相同——这与源设计 8 个色块一致，不是 bug。

## 3. 三个验收

### 3.1 验收 a：`split_elements.py --verify`（外部反解）

```
$ python /root/zzwork/re2/split_elements.py /root/zzwork/re6/runs_full.pes --verify
文件 runs_full.pes  大小 282688  PEC=0x43A99
对象段: count 在 0x151 (值 155)，首个元素 0x153，对象表 0x43355..0x43A99
已见类表: 1=CEmbLine
  #  tag       类型  类名      体起点     体长   元素起止
  0  0xFFFF   new  CEmbLine  0x000161   2550  0x000153..0x000B57 (2564 B)
  1  0x8001   ref  CEmbLine  0x000B59   2550  0x000B57..0x00154F (2552 B)
  ...（共 155 行）
  表[154] object_id=154 item_id=1 1

自检: count=155 切出=155 -> OK | 元素末=0x424BD 残块=3736 表起=0x43355 -> OK | 拼回 282688 B 逐字节一致=True
```

生成器内置自检 12 项全 OK（`runs_full.pes` 实测输出）：

```
  [OK] count == 155  实际 155
  [OK] 元素数 == 155  实际 155
  [OK] 全部元素类 = CEmbLine
  [OK] 体长 == 0x142+2+14n
  [OK] 派生计数 0x12E/0x13A == n-2
  [OK] 元素色号 +0x2E == 所属色块下标
  [OK] 残块 == 16+24N  3736 (want 3736)
  [OK] 末元素+残块 == 表起点  0x424BD+3736 vs 0x43355
  [OK] 表起 == PEC-12N  0x43355 vs 0x43355
  [OK] 对象表 == N*3 行 (id,0/2/1,1)
  [OK] 拼回逐字节一致  282688 B
  [OK] 头部 PEC 偏移自洽  0x43A99 / 282688 B
SELFCHECK PASS  (count=155 elems=155)
```

### 3.2 验收 b：PE-DESIGN NEXT 三件套

打开方式 `pe_capture.ps1`（kill 旧进程 → 启动 → PrintWindow → UIA 全树 dump），等待 60 秒。

| 检查项 | 实测 |
|---|---|
| 标题 | `runs_full.pes - Layout & Editing` |
| Runtime Error 框 | **无**（UIA 194 个控件，全是正常 Pane；全文无 runtime/error/错误/异常 关键词） |
| 状态栏 | **宽度 61.90 毫米，高度 79.90 毫米，针迹 29974** |
| 绣花顺序 | **155 项**（UIA `Pane|SubWnd` 缩略图 = 155，与对象数一致） |
| 截图 | `C:\temp\pe-test\runs_full.png` |

状态栏读法：PE-DESIGN 状态栏是自绘的（Win32 子窗口里没有 `msctls_statusbar32`，UIA/MSAA 都不暴露文字），
因此用 Windows 自带 OCR（`Windows.Media.Ocr`）：文字标签用 zh-Hans-CN、纯数字用 en-US，先裁到文字行再放大 16~30 倍。
该方法用旧版文件做了标定：旧版识别出 `61.20 / 78.00 / 7490`，与 re4/findings-integrate.md 已记录的完全一致；
`29974` 在 zh-Hans-CN 与 en-US 两个引擎下读数一致，故可信。

### 3.3 验收 c：与旧单折线版对比

对比对象 = `c8.pes`（re5 产物：与旧版 `kiss-v6-v9.pes` 几何完全相同，只是改成 8 色，便于同色对比）。

| 指标 | 旧单折线版 c8.pes | 新每-run版 runs_full.pes | 变化 |
|---|---|---|---|
| 对象数 | 8 | 155 | +147 |
| 点数 | 1330 | 15762 | +14432 |
| 绣花顺序项数 | 8 | 155 | +147 |
| 宽度 | 61.20 mm | 61.90 mm | +0.70 mm |
| 高度 | 78.00 mm | 79.90 mm | +1.90 mm |
| **针迹** | **7490** | **29974** | **+22484（×4.0）** |
| 块内假线 | 88 段 / 808.6 mm | 0 | 全消除 |

尺寸略增 0.7~1.9 mm 是 candlewick 线描边外扩（每个对象四周都外扩，对象变多后并集略大），不是坐标错误。
针迹上升是因为点数从 1330 涨到 15762（全量保留源点），PE-DESIGN 按对象重算针迹。

截图：`C:\temp\pe-test\compare_old_new.png`（1814x1219）

- 上半：两版全窗截图并排，可看到状态栏针迹数与绣花顺序面板；
- 下半：自动定位「旧版有墨、新版无墨」最集中的像素框 (350,470)-(650,690)，同一框 3 倍放大并排——
  旧版这些笔画在新版里根本不存在（就是 run 之间被连起来的假线），新版同位置只剩真实折线。

客观量：把两版画布逐像素比对，**旧版独有墨迹（新版 6px 邻域内找不到对应）约 1584 像素**，
集中在 B2/B3 的跳线区；这就是 808.6 mm 假线在画面上对应的墨迹。

## 4. 变体实测（--budget / --max-points / --colors 三个旋钮都验过）

| 文件 | 参数 | 对象数 | 点数 | PE-DESIGN | 状态栏 | 绣花顺序 |
|---|---|---|---|---|---|---|
| `runs_full.pes` | `--budget 0 --max-points 200` | 155 | 15762 | 通过 | 61.90 x 79.90 mm，29974 针 | 155 项 |
| `runs_b2400.pes` | `--budget 2400 --max-points 200` | 97 | 2401 | 通过 | 61.90 x 78.80 mm，12001 针 | 97 项 |
| `runs_mp80.pes` | `--budget 0 --max-points 80` | 289 | 15896 | 通过 | 61.90 x 80.00 mm，30463 针 | 289 项 |
| `runs_mono.pes` | `--budget 0 --colors "#1560BD"` | 155 | 15762 | 结构自检通过（未单开窗口） | — | — |

`--budget 2400` 这版专门用来压测「小元素」：97 个对象里 15 个点数 <10（最小 7 点），
PE-DESIGN 仍正常打开与重算（无 Runtime Error），说明 `+0x12E/+0x13A = n-2` 在 n=7 时也安全。

`--max-points` 的拆分效果（全量点数下）：`--max-points 200` → 155 对象；`--max-points 80` → 289 对象，
点数 15896（比 15762 多 134，来自相邻段共享端点）。两个文件 `split_elements --verify` 都全绿，
`--max-points 80` 那版也在 PE-DESIGN 里实测打开过：289 项绣花顺序、61.90 x 80.00 mm、30463 针、无错误框——
说明对象数量到 289 仍然稳定。

## 5. 命令行

```bash
PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
cd /root/zzwork/re6

# 最高保真：全量源点，每 run 一个对象，单对象最多 200 点（超出折半拆）
"$PY" build_v9_runs.py \
  --in  "/mnt/c/Users/admin/Downloads/kiss-hybrid-v6-final/kiss-v6-final.pes" \
  --out runs_full.pes --budget 0 --max-points 200 \
  --palette-from-design --preview runs_full.png

# 限预算（按 run 长度比例分配，每 run 至少 6 点）
"$PY" build_v9_runs.py --in design.pes --out out.pes --budget 2400 --max-points 200

# 指定颜色：1 个 = 全部同色；8 个 = 每个色块一色
"$PY" build_v9_runs.py --in design.pes --out out.pes \
  --colors "#EFE3B9,#B27624,#000000,#2A1301,#4F5556,#D0A660,#C0392B,#1F7A1F"

# 反解复核（独立工具）
"$PY" /root/zzwork/re2/split_elements.py /root/zzwork/re6/runs_full.pes --verify
```

参数说明：

| 参数 | 含义 | 缺省 |
|---|---|---|
| `--in` | 源设计（pyembroidery 可读的任意格式，按 STITCH/JUMP/TRIM/COLOR_CHANGE 切块切 run） | 必填 |
| `--out` | 输出 #PES0090 | 必填 |
| `--budget N` | 总点数预算，按 run 长度比例分配；**0 = 全量保留源点** | 0 |
| `--max-points M` | 单元素点数上限，超长 run 折半拆成多个对象（相邻段共享端点，保持连续） | 200 |
| `--colors` | 逗号分隔 #RRGGBB；1 个=全部同色，N 个=按色块 | `--palette-from-design` |
| `--order seq\|nn` | 块内 run 顺序：原序 / 贪心最近邻（缩短对象间跳线） | seq |
| `--place affine\|abs` | 点写局部坐标+仿射平移 / 点写绝对坐标 | affine |
| `--template` | 取 0x142 属性头、头、PEC 的模板 | `re3/StemAndCandlewick_Sample.pes` |
| `--preview` | 另存一张我们自己的几何预览 PNG（不含 PE-DESIGN 渲染） | 无 |

退出码 0 = 全部自检通过；1 = 有 FAIL（会跳过预览）。

## 6. 每色块的对象/点数明细（runs_full.pes）

| 块 | 线名 | 源 run 数 | 生成元素数 | 点数 | 画布范围（mm） |
|---|---|---|---|---|---|
| B0 | Beige | 6 | 17 | 2453 | 72.0..115.0 x 78.0..135.3 |
| B1 | Light Brown | 1 | 1 | 48 | 104.7..110.5 x 95.9..98.7 |
| B2 | Black | 19 | 58 | 6328 | 70.6..130.1 x 60.3..136.9 |
| B3 | Dark Brown | 50 | 56 | 4769 | 69.9..130.5 x 59.4..136.9 |
| B4 | Pewter | 10 | 13 | 1552 | 76.4..128.6 x 101.7..134.9 |
| B5 | Khaki | 6 | 6 | 326 | 94.0..114.8 x 82.1..102.1 |
| B6 | Black | 1 | 1 | 101 | 88.9..101.6 x 63.4..71.9 |
| B7 | Dark Brown | 3 | 3 | 185 | 87.2..110.0 x 96.4..117.1 |
| **合计** | | **96** | **155** | **15762** | |

元素数 > run 数的块（B0 6→17、B2 19→58、B3 50→56、B4 10→13）是有 run 超过 200 点被折半拆开，
拆分出的相邻段共享端点，因此点数合计 15762 略多于源 15703（多 59）。

## 7. 已知限制 / 下一步

1. **PEC 段仍是模板占位**：PE-DESIGN 打开时按对象重算针迹，所以状态栏数字是重算值；若要导出
   直接可绣的 PEC，需要我们自己写 PEC 编码（本轮没做）。
2. **素材仍是 candlewick 线型**：所有对象套用模板第一条 CEmbLine 的 0x142 属性头，描边会外扩
   0.7~1.9 mm。要精确尺寸需换属性头 / 换模板。
3. **对象数量级未压测**：289 对象已验证通过；再往上（几千对象）没测，PE-DESIGN 打开时间会线性增长。
4. **绣花顺序面板会很长**：155 个对象逐项列出（旧版 8 项），这是「每个 run 一个对象」的必然结果；
   若要面板简洁，只能回到「每色块一个对象」，两者不可兼得。
5. **线程表按色块建**（8 条）而不是按对象（155 条）：同色块的对象共用一条线程，符合刺绣机的换色逻辑；
   若需要每对象独立线色，可把 155 条记录全建出来再用 `+0x2E` 逐对象指到自己的下标。

## 8. 复现全部验收

```bash
PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
PS="/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"

# a) 结构自检 + 外部反解
cd /root/zzwork/re6 && "$PY" build_v9_runs.py --in /mnt/c/Users/admin/Downloads/kiss-hybrid-v6-final/kiss-v6-final.pes \
  --out runs_full.pes --budget 0 --max-points 200
"$PY" /root/zzwork/re2/split_elements.py /root/zzwork/re6/runs_full.pes --verify

# b) PE-DESIGN 三件套
cp runs_full.pes /mnt/c/temp/pe-test/
"$PS" -ExecutionPolicy Bypass -File "C:/temp/pe-test/pe_capture.ps1" \
  "C:/temp/pe-test/runs_full.pes" "C:/temp/pe-test/runs_full.png" "C:/temp/pe-test/runs_full.uia.txt" 60
grep -c "Pane|SubWnd" /mnt/c/temp/pe-test/runs_full.uia.txt      # 155
# 状态栏 OCR：先裁文字行，再 16~30 倍放大；数字用 en-US 引擎，标签用 zh-Hans-CN
"$PY" one.py /mnt/c/temp/pe-test/runs_full.png /mnt/c/temp/pe-test/tail.png 296 350 1018 1035 30
"$PS" -ExecutionPolicy Bypass -File "C:/temp/pe-test/ocr2.ps1" "C:\temp\pe-test\tail.png" en-US    # 29974
"$PY" one.py /mnt/c/temp/pe-test/runs_full.png /mnt/c/temp/pe-test/wh.png 40 235 1016 1036 16
"$PS" -ExecutionPolicy Bypass -File "C:/temp/pe-test/ocr2.ps1" "C:\temp\pe-test\wh.png" zh-Hans-CN # 61.90 x 79.90

# c) 对比截图
cd /root/zzwork/re6 && "$PY" crop.py /mnt/c/temp/pe-test/c8.png && "$PY" crop.py /mnt/c/temp/pe-test/runs_full.png
"$PY" compare_shot.py /mnt/c/temp/pe-test/compare_old_new.png
```

## 9. 本轮新增文件（全部在 /root/zzwork/re6/）

| 文件 | 作用 |
|---|---|
| `build_v9_runs.py` | 交付物：每 run 一个 CEmbLine 的 #PES0090 生成器（含 12 项内置自检） |
| `findings-runs.md` | 本文件 |
| `gapstat.py` | 量化旧版块内连接线（假线）长度 |
| `probe_runs.py` | 源设计 block/run 结构统计 |
| `crop.py` / `crop_status.py` / `crop_band.py` / `rowscan.py` / `ascii_status.py` / `one.py` | 截图裁剪与状态栏定位（OCR 前处理） |
| `compare_shot.py` | 新旧对比图（全窗并排 + 差异最热区放大） |
| `runs_full.pes` / `runs_b2400.pes` / `runs_mp80.pes` / `runs_mono.pes` | 生成的样本 |

Windows 侧新增：`C:\temp\pe-test\ocr.ps1`（Windows 自带 OCR 读取自绘状态栏）、
`readstatus.ps1`（Win32 子窗口枚举，本轮确认 PE-DESIGN 状态栏不可枚举）、`msaa.ps1`（MSAA 探测，无子节点）。

