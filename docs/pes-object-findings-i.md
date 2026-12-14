# PES v9（#PES0090）对象元素 → 线色 映射 — 解出并实测通过

子 agent `pes-color`，2026-12-14。产物：`/root/zzwork/re5/color_map.py`、本文件、截图证据。
测试样本：`/root/zzwork/re4/kiss-v6-v9.pes`（8 个 CEmbLine 元素，模板 StemAndCandlewick，原为单色 #FDD9DE）。

## 0. 一句话结论

1. **对象色号在元素体 +0x2E（u16）**：0 基线程表下标。CEmbObject::Serialize 里 `ConvToSewID(this+0xF4)` 写出的就是这个 u16（属性块第 4 个 u16，紧跟 RECT1/RECT2/仿射之后）。
2. **线程表在 PES 头**（不是 PEC、不是对象表），结构见 §2；对象数 N 与线程数可以不同，但色号必须 < 线程数，否则被夹到最后一色。
3. **显示颜色由线程记录的 `name` 字符串决定**：name 是 PE-DESIGN 线色表的有效色号（如 `"5"`/`"13"`/`"57"`）→ 用线色表颜色，**文件里的 RGB 被忽略**；name 不是有效色号（如 `C1`/空串/`999`）→ **直接用记录里的 RGB**。
   - 这解释了上一轮的负结果：模板线程 2 的 name=`"57"` 是有效色号，改 0xB2 的 RGB 当然不生效。
   - 反过来给了「任意 RGB」通道：把 name 改成非色号串，8 个对象就能显示 8 个精确 RGB（已实测到逐像素一致）。
4. **8 个对象 8 种颜色已实现**：`c8.pes` 打开后绣花顺序 8 项各自一色，画布上 8 个 RGB 精确命中；单对象改色（只改 e3 → #FF00FF）只影响该对象的像素。

## 1. 对象色号字段

元素体（CEmbLine/CEmbCirc/... 共用的 CEmbObject 属性块）+0x2E，u16 小端：

```
body+0x00  8 x i16   RECT1 / RECT2
body+0x10  6 x f32   仿射 m0..m5
body+0x28  u16       attr +0xE8
body+0x2A  u16       attr +0xEC
body+0x2C  u16       attr +0xF0
body+0x2E  u16       ConvToSewID(attr+0xF4) & 0xFFFF  <== 线色号（0 基线程表下标）
body+0x30  ...       其余属性
```

`kiss-v6-v9.pes`（未改色）里 8 个元素的字段位置与值：

| 元素 | 体起点 | 色号字段文件偏移 | 值 |
|---|---|---|---|
| e0 | 0x0000F4 | 0x000122 | 2 |
| e1 | 0x000D1C | 0x000D4A | 2 |
| e2 | 0x001102 | 0x001130 | 2 |
| e3 | 0x001D1C | 0x001D4A | 2 |
| e4 | 0x002952 | 0x002980 | 2 |
| e5 | 0x00357A | 0x0035A8 | 2 |
| e6 | 0x0041B0 | 0x0041DE | 2 |
| e7 | 0x00487C | 0x0048AA | 2 |

8 个对象都是 2 → 全图 #FDD9DE，这与实测完全一致；也说明为什么上一轮「27 条 CEmbLine 逐字节差分」找不到颜色字段——**样本内所有对象本来就是同色**，字段根本不变化。

## 2. 头部线程表结构（文件偏移）

```
u16 count                       @0x77（本模板；由解析器按结构自动定位，不写死）
count 条记录，每条：
    CString catalog   (1 字节长度 + 3 位数字，如 "800"/"205"/"124"/"328")
    u24 RGB           (大端，如 ED 17 1F)
    u8  0
    u32 0x0000000A
    CString name      (1 字节长度 + 字符串；这是线色号/色名，如 "5"/"13"/"57"/"15")
    CString "EMBROIDERY"
    CString ""        (长度 0)
记录区正好止于「对象数 u16」之前；PEC 起点在文件 +0x08（u32）。
加记录 = 在对象数前插入字节，并把 +0x08 的 PEC 偏移 + 增量。
```

kiss-v6-v9 实测四条（count=4，0x79..0xE4，正好 0xE4 处是对象数 8）：

| # | catalog | RGB | name | 显示色 |
|---|---|---|---|---|
| T0 | 800 | #ED171F | "5" | #ED171F |
| T1 | 205 | #FFFF00 | "13" | #FFFF00 |
| T2 | 124 | #FDD9DE | "57" | #FDD9DE |
| T3 | 328 | #BA9800 | "15" | #BA9800 |

## 3. 显示颜色的判定规则（三组对照实验）

| 实验 | 改动 | 结果 | 结论 |
|---|---|---|---|
| A | 只把 T0 的 RGB 改成 #00FF00（catalog 800 / name "5" 不动） | 画布仍是 #ED171F | RGB 被忽略 |
| B | 只把 name 改掉："5"→"2"、"13"→"20"、"57"→"12"、"15"→"5" | 变成 #0A55A3 / 黑 / #FEBA35 / #ED171F | **name 决定颜色** |
| C | name 用非色号串（"999"/"998"/"0"/空串），RGB 设 #00FF00/#FF00FF/#00FFFF/#FF8000 | 画布**精确**出现这四个 RGB | 非色号 name → 用记录 RGB（任意色通道） |
| D | 只有 4 条线程时把对象色号设 4..7 | 4..7 全部显示成第 4 色（夹到 count-1） | 色号必须 < 线程数；要 8 色必须有 8 条线程 |

已知 name→色 对照（实测，来自样本线程表）：

| name | 色 | name | 色 |
|---|---|---|---|
| 2 | #0A55A3 | 5 | #ED171F |
| 9 | #915FAC | 11 | #E8A900 |
| 12 | #FEBA35 | 13 | #FFFF00 |
| 15 | #BA9800 | 20 | #000000 |
| 43 | #F993BC | 56 | #2F7E20 |
| 57 | #FDD9DE | 60 | #F0F970 |

## 4. 验证（PE-DESIGN NEXT，三件套 + 取色）

打开方式：`C:/temp/pe-test/pe_capture.ps1 <pes> <png> <uia> 32`（kill 旧进程 → 启动 → PrintWindow → UIA 全树）。

### 4.1 `c8.pes` — 8 对象 8 色

| 项 | 结果 |
|---|---|
| 标题 | `c8.pes - Layout & Editing` |
| 错误框 | 无（UIA 22 项，只有正常 Pane；无 CV++ Runtime Error 对话框） |
| 状态栏原文 | `总计: 宽度 = 61.20 毫米, 高度 = 78.00 毫米, 针迹 = 7490` |
| 绣花顺序 | 8 项，缩略图颜色各不相同（截图 `c8_canvas.png` 左侧面板） |

画布逐像素取色（整窗 1936x1048，其中 #000000 含界面文字，其余精确命中）：

| 元素 | 设定色 | 画布像素数 |
|---|---|---|
| e0 | #EFE3B9 | 24186 |
| e1 | #B27624 | 539（细线） |
| e2 | #000000 | 80527（含界面黑字，扣掉 UI 后与同位置对象面积一致） |
| e3 | #2A1301 | 36933 |
| e4 | #4F5556 | 20691 |
| e5 | #D0A660 | 4398 |
| e6 | #C0392B | 1575 |
| e7 | #1F7A1F | 2356 |

截图：`/mnt/c/temp/pe-test/c8.png`（副本 `/root/zzwork/re5/c8.png`）、裁剪 `c8_canvas.png` / `c8_status.png` / `c8_panel.png`。

### 4.2 `c8_elem.pes` — 只改 e3 → #FF00FF

- 改前：`#2A1301` 36933 像素（e3 的深棕）；改后：`#2A1301` **0** 像素、`#FF00FF` **36933** 像素，其余 7 色像素数一字不差。
- 全图逐像素 diff：只有 e3 的笔画位置变化（主差异对 `#2A1301 → #FF00FF`，采样 9246 点；其余是抗锯齿过渡色）。
- 标题 `c8_elem.pes - Layout & Editing`；状态栏与 c8 逐像素相同（仍 61.20 x 78.00 / 7490）。

截图：`/mnt/c/temp/pe-test/c8_elem.png`（副本 `/root/zzwork/re5/c8_elem.png`）。

## 5. 工具：`color_map.py`

```bash
PY='/root/dsh coding/pet-embroidery-mcp/.venv/bin/python'

# 查看当前线程表 + 每个元素的色号
$PY color_map.py --list kiss-v6-v9.pes

# 按元素顺序给 8 个颜色（线程表自动重建成 8 条，name 用 C1..C8 强制走 RGB 通道）
$PY color_map.py --in kiss-v6-v9.pes --out out.pes \
  --colors "#EFE3B9,#B27624,#000000,#2A1301,#4F5556,#D0A660,#C0392B,#1F7A1F"

# 只改第 3 个元素（其余保留原色）
$PY color_map.py --in out.pes --out out2.pes --elem 3 --color "#FF00FF"
```

实现要点：
1. 线程表定位不写死 0x77：按「u16 count + count 条合法记录」结构扫描。
2. 重建表后把文件 +0x08 的 PEC 偏移加上增量；元素区随之整体后移，元素色号按 `split_elements.parse()` 重新解析后写入（不依赖固定文件偏移）。
3. 记录里 name 写 `C1..C8`（非色号）→ PE-DESIGN 用 RGB；catalog 写 800..807 占位。
4. 写完自检：重新解析、回读每个元素 +0x2E 值，断言等于目标下标。

## 6. 失败/陷阱（含第一个差异字节）

1. **只改线程表 RGB 不生效**（上一轮的负结果）：改的是 0xB2..0xB4（T2 的 RGB），但 T2 的 name=`"57"` 是有效色号，PE-DESIGN 用线色表颜色覆盖了 RGB。**第一个差异字节就是 0xB2**，但画布差异为 0。
2. **只改 catalog 不生效**：把 catalog 800/205/124 改成 999/000/001，颜色不变（c_cat 实验）。说明 catalog 只是标签。
3. **色号越界不报错**：只有 4 条线程时色号 4..7 全部被夹到 T3（c_idx8 实验里 #BA9800 面积 = 5 个对象），不会弹错，容易误判「改不进去」。
4. **不要照搬固定偏移**：加线程后整个对象区后移（本设计 +109 B），所有元素体偏移都变；用解析器而不是 0x122 这类硬编码。

## 7. 复现命令

```bash
PY='/root/dsh coding/pet-embroidery-mcp/.venv/bin/python'
cd /root/zzwork/re5
$PY color_map.py --in /root/zzwork/re4/kiss-v6-v9.pes --out c8.pes \
  --colors "#EFE3B9,#B27624,#000000,#2A1301,#4F5556,#D0A660,#C0392B,#1F7A1F"
cp c8.pes /mnt/c/temp/pe-test/
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -ExecutionPolicy Bypass \
  -File C:/temp/pe-test/pe_capture.ps1 C:/temp/pe-test/c8.pes C:/temp/pe-test/c8.png C:/temp/pe-test/c8.uia.txt 32
```

高密度版同样通过：`color_map.py --in kiss-v6-v9-hd.pes ...` 解析/回读无异常（PEC=0xDF9F，8 色号 0..7）。