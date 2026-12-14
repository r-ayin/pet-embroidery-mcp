# PEC 移植（#PES0090 / v9 容器）实测报告

> 子 agent pes-pec，2026-12-14。产物目录 /root/zzwork/re7/；Windows 验证目录 C:/temp/pe-test/。
> re2 / re3 / re4 / re5 / re6 全部只读引用，未改动其中任何文件。
> 唯一改动的共享文件：pet-embroidery-mcp/rust/crates/audit/src/lib.rs（gate1 对 v9 的误判，14+/5-，见 §6；cargo test -p audit 6/6 通过）。

## 0. 一句话结论

**机器读到的针迹 = 我们的设计**：v9 容器的模板占位 PEC（1 色 / 2079 针 / 84.7x92.6 mm）已整体替换为设计 kiss-v6-final.pes 的真实 PEC（8 色 / 15703 针 / 60.6x77.5 mm）。除 16 B 设计名外，新文件的 PEC 核心与源设计**逐字节一致**；pyembroidery 重读 15968 个事件**逐针零偏差**；PE-DESIGN 打开正常（155 对象、61.90x79.90 mm、29974 针、无 Runtime Error）；Rust audit 对 v9 原生容器的 gate1 报错是**闸门误判**（官方 42 个 v9 样本有 24 个同样被判 FAIL），修正后 hybrid 变体四门全 PASS。

## 1. 交付物

| 文件 | 作用 | 大小 | sha256 |
|---|---|---|---|
| graft_pec.py | 移植器（带 16 项内置自检） | 26,822 B | — |
| kiss-v6-v9-runs-pec.pes | **纯 v9 容器**（机器母版，PEC 后无附加） | 312,975 B | b611a632...6f3f18 |
| kiss-v6-v9-runs-pec-hybrid.pes | v9 + hybrid SVG payload（audit 用；PE-DESIGN 已验） | 434,913 B | bf5b2d4a...c8c9f1 |
| gate1-pes0090.patch | gate1 修正补丁（1 hunk） | 1,428 B | d76b31c1... |
| findings-pec.md | 本文件 | — | — |

辅助脚本（复现/取证用）：probe.py header_map.py fixed2_probe.py geom_check.py ratio_check.py palette_check2.py mk_patched_audit.py apply_gate_fix.py mk_status_probe.py cemb_probe.py。
实验文件（**PE-DESIGN 拒绝**，仅作证据保留）：kiss-v6-v9-runs-pec-csew.pes / kiss-v6-v9-runs-pec-csew-svg.pes。

## 2. 结构差异表

| 项 | 模板 StemAndCandlewick_Sample.pes | 设计 kiss-v6-final.pes | 输出 kiss-v6-v9-runs-pec.pes |
|---|---|---|---|
| 签名 | #PES0090 | #PES0060 | #PES0090 |
| 文件大小 | 18,597 B | 223,525 B | 312,975 B |
| PEC 偏移（+0x08） | 0x32FE | 0x10093 | **0x43A99（277,145）** |
| PEC 段长 | 5,543 B | 35,830 B | **35,830 B** |
| ├ 512 B PEC 头 | 有 | 有 | 有 |
| ├ stitch block | 4,295 B | 31,960 B | **31,960 B** |
| ├ 图形块 (cc+2)x228 | 2x228 | 9x228 | **9x228** |
| └ 尾块 | 280 B | 1,306 B | **1,306 B** |
| PEC 设计名 | StemAndC | Untitled | **KISSV6** |
| color_changes / 色数 | 0 / 1 | 7 / 8 | **7 / 8** |
| PEC 调色板 | 39 | 2F 1A 14 18 13 23 14 18 | **同上** |
| 设计宽x高（0x208/0x20A） | 847x926（84.7x92.6 mm） | 606x775（60.6x77.5 mm） | **606x775** |
| STITCH / JUMP / TRIM | 2,079 / 15 / 14 | 15,703 / 129 / 128 | **15,703 / 129 / 128** |
| COLOR_CHANGE / END | 1 / 1 | 7 / 1 | **7 / 1** |
| 头部线程表 | 4 条 | 8 条 | **8 条（== palette）** |
| 对象数 | 28 | —（v6 是 CEmbOne/CSewSeg） | **155** |
| 绣框（固定区2 #1/#2） | 200x200 mm | — | 200x200 mm（未改） |

## 3. 字段对应表（改了什么、为什么）

| 层 | 位置 | 处理 | 依据 |
|---|---|---|---|
| 文件头 | +0x008 u32 PEC 偏移 | **重算**（PEC 段长度变了） | split_elements 与 pyembroidery 都从这里进 PEC |
| 文件头 | +0x015 7xu16 | 不动（[0,0,0,100,100,39,39]，全语料 42 个 v9 恒定） | re/findings-header.md 第2节 |
| 文件头 | +0x024 15xu16 #1/#2 **绣框 W/H（mm）** | 默认不动；--hoop WxH 可改 | **实测语义**：42 个官方 v9 样本里该字段取 1000x1000 / 200x200 / 170x170 / 140x240 / 230x330 / 472x516，与 PEC 尺寸无关 —— 是绣框，不是设计尺寸 |
| 文件头 | +0x024 15xu16 #0/#3..#14 | 不动 | 同语料恒定或语义未定 |
| 线程表 | u16 count + 记录 | **必须 == PEC palette 数量**（本设计 8=8，无需重建；不一致时按源设计 RGB 重建，name 写 C1..Cn 强制走 RGB 通道） | re5/findings-color.md |
| PEC | +0x003..0x012 16 B 名 | **改写**为 --pec-name（缺省取输出文件名前 8 字符） | 机器显示用；不影响针迹 |
| PEC | +0x022/+0x023 stride/icon_h | 照搬源（6 / 38） | — |
| PEC | +0x030 cc、+0x031 palette | **照搬源**（8 色） | 不重算，避免颜色索引漂移 |
| PEC | +0x202 block 长度 | **照搬源**（31,960） | 与 stitch 流一致 |
| PEC | +0x208/0x20A 宽/高 | **照搬源**（606x775 = 60.6x77.5 mm） | **机器读到的设计尺寸** |
| PEC | +0x210 起 stitch 流 | **照搬源** | 15703 针 + 129 jump + 128 trim + 7 色变 |
| PEC | 图形块 | **照搬源**（9x228） | pyembroidery 读 cc+2 张 |
| PEC | 尾块（PEC graphics palette） | **照搬源**（1,306 B） | 见 §5.3 |
| 对象段 | count / 元素 / 残块 / 对象表 | **不动**（155 对象原样） | 结构自检 S2 |

**关键结论：v9 头里没有「设计尺寸」字段。** 设计尺寸由对象几何实时计算（re2 的 diag_aff 实验已证；本报告 §5.1 的换 PEC 实验再次证明）。头里唯一和「框」有关的标量是固定区2 #1/#2（绣框，mm）。机器的设计尺寸与外形只认 PEC 的 0x208/0x20A 与 stitch 流。

## 4. 四件套实测

### 4.1 (a) 结构：split_elements.py --verify（全绿）

    $ python /root/zzwork/re2/split_elements.py kiss-v6-v9-runs-pec.pes --verify
    文件 kiss-v6-v9-runs-pec.pes  大小 312975  PEC=0x43A99
    对象段: count 在 0x151 (值 155)，首个元素 0x153，对象表 0x43355..0x43A99
    已见类表: 1=CEmbLine
    自检: count=155 切出=155 -> OK | 元素末=0x424BD 残块=3736 表起=0x43355 -> OK | 拼回 312975 B 逐字节一致=True

移植器内部 16 项自检同时全 OK（S1/S2/S3/S4/S5/S6，见 §4.3/§4.6）。

### 4.2 (b) PE-DESIGN NEXT：标题 / 无错 / 状态栏

打开脚本 C:/temp/pe-test/pe_capture.ps1（kill 旧进程 -> 启动 -> PrintWindow -> UIA 全树），等待 55 秒。

| 检查项 | 实测（kiss-v6-v9-runs-pec.pes） |
|---|---|
| 窗口标题 | kiss-v6-v9-runs-pec.pes - Layout & Editing  [通过] |
| Runtime Error / 打开失败 | **无**（UIA 194 控件，0 处 runtime/error/错误/异常/打开文档失败） [通过] |
| 绣花顺序 | **155 项**（Pane/SubWnd = 155，与对象数一致） [通过] |
| 状态栏 | **宽度 = 61.90 毫米，高度 = 79.90 毫米，针迹 = 29974** |
| 对照：模板本尊 | 宽度 = 84.70 毫米，高度 = 92.60 毫米，针迹 = **2079** |

**注意：状态栏显示的是「按对象重算」的针迹（29974），不是 PEC 的 15703。** 证据见 §5.1：把 PEC 换成模板的 2079 针 PEC，状态栏仍是 29974。check (b) 的「不是模板的 4908」在「不是模板」这个意义上成立（实测模板本尊状态栏是 2079，不是 4908；4908 这个数本轮没有复现出来），但它**不能用来验证 PEC 是否换成我们的**。

### 4.3 (c) 机器侧：pyembroidery 逐针比对

    import pyembroidery as pe
    a = pe.read(源设计); b = pe.read(输出)
    A = [(int(x),int(y),int(c)) for x,y,c in a.stitches]
    B = [(int(x),int(y),int(c)) for x,y,c in b.stitches]
    # 实测输出
    pyembroidery: src=15968 out=15968 same_len=True maxdx=0 maxdy=0 mismatch=0
    threads src=[EFE3B9,B27624,000000,2A1301,4F5556,D0A660,000000,2A1301]
            out=[EFE3B9,B27624,000000,2A1301,4F5556,D0A660,000000,2A1301]
    # 事件构成（两边完全相同）
    STITCH 15703 / JUMP 129 / TRIM 128 / COLOR_CHANGE 7 / END 1  = 15968

**最大偏差 0，不一致 0 针**（不是「在误差内」，是逐字段相等）。我们自己的 Rust 引擎读同一文件：

    $ pet-embroidery info kiss-v6-v9-runs-pec.pes
    pec_color_count 8 / pec_width_mm 60.6 / pec_height_mm 77.5 /
    pec_stitch_count 15832 / pec_color_changes 7 / has_end_marker true / thumbnail_bytes 2052
    $ pet-embroidery info kiss-v6-final.pes     # 源设计
    ... 完全相同的 8 / 60.6 / 77.5 / 15832 / 7 / true / 2052

（pec_stitch_count 15832 是本仓扫描器口径：把 jump/trim 的端点对也算一组；pyembroidery 口径的 STITCH 是 15703，两边对同一份 PEC 一致。）

### 4.4 (d) 我们自己的 Rust 审计

**未修正前（纯 v9 / hybrid 都一样）**：

    $ pet-embroidery audit kiss-v6-v9-runs-pec.pes --hoop 130x180
    [FAIL] gate1 PES / PE-Design binary compliance
           error: missing CEmbOne block (truncated PES will fail in Brother PE-Design)
           error: missing CSewSeg block (truncated PES will fail in Brother PE-Design)
    [FAIL] gate2 ZigZag native SVG editability
           error: no embedded SVG payload to audit
    [FAIL] gate3 Hybrid PES packaging and consistency
           error: no ZZSVG001 payload found in the container
    [PASS] gate5 Adversarial boundary and fault tolerance
    overall: FAIL

gate1 的 PEC 级断言**全部通过**（audit --json 的 info）：pec_color_count 8、pec_width_mm 60.6、pec_height_mm 77.5、has_end_marker true、pec_stitch_count 15832、无「single stitch step > 12.1 mm」、无「design exceeds hoop」。即：**FAIL 的两条与 PEC 无关，是 v9 原生容器天然没有 CEmbOne/CSewSeg。**

**闸门误判的证据**（见 §6）：官方 PE-DESIGN NEXT 的 42 个 v9 样本里 **24 个 gate1 FAIL**（ShapeTool_Sample.pes 就是其中之一，它是 PE-DESIGN 自己保存的文件）；CEmbOne/CSewSeg 只在「导入针迹」类 v9 文件里出现（20/42）。

**修正 gate1 后**（gate1-pes0090.patch，已落到 pet-embroidery-mcp/rust/crates/audit/src/lib.rs 并重建）：

    $ pet-embroidery audit kiss-v6-v9-runs-pec-hybrid.pes --hoop 130x180
    [PASS] gate1 PES / PE-Design binary compliance
    [PASS] gate2 ZigZag native SVG editability
           warn : 2 path(s) carry over 3000 points; simplify before saving
    [PASS] gate3 Hybrid PES packaging and consistency
    [PASS] gate5 Adversarial boundary and fault tolerance
    overall: PASS

    # 回归：官方 ShapeTool_Sample.pes 的 gate1 由 FAIL 变 PASS；
    # 42 个官方 v9 样本 gate1 失败数 24 -> 6（剩下 6 个是超框/单针超 12.1mm 等真实问题）。

纯 v9（不带 SVG payload）在修正后仍是 gate1 PASS / gate2+gate3 FAIL / overall FAIL —— 因为 hybrid 门要求 payload，这是格式语义，不是缺陷；要四门全绿就用 -hybrid.pes。

### 4.5 附加：对象几何 vs PEC 点集（证明不是「外来的 PEC」）

    objects: 15762 points, 14855 unique
    pec    : 15960 points, 14888 unique      # 含 jump/trim 端点
    shift (tx,ty) = (699,594)                # 与生成器的仿射平移一致
    object-unique points also in shifted PEC set: 14855 / 14855   # 100%
    shifted PEC points also in object set       : 14855 / 14888   # 差 33 个 jump/trim 锚点

### 4.6 附加：颜色通道一致性

PEC 调色板索引 -> pyembroidery 的 PEC 色表 -> RGB，与头部线程表 RGB **逐条零差**：

    47 #EFE3B9 / 26 #B27624 / 20 #000000 / 24 #2A1301 / 19 #4F5556 / 35 #D0A660 / 20 #000000 / 24 #2A1301

即：机器按 PEC 调色板上色 = PE-DESIGN 按线程表显示的颜色，没有色偏。

## 5. 三个关键机制（本轮实测）

### 5.1 状态栏不是 PEC 读数（决定性实验）

把**我们的对象容器**保留、只把 PEC 换回模板的 2,079 针 PEC（status_probe.pes），PE-DESIGN 打开后状态栏仍是：

    总计：宽度 = 61.90 毫米，高度 = 79.90 毫米，针迹 = 29974

-> 状态栏与 PEC 完全无关，是按对象几何重算的。模板本尊显示 2079，是因为**模板的 PEC 本来就是 PE-DESIGN 从它自己的对象生成的**，两个数恰好相同。所以：

- 不能用状态栏验证 PEC 移植；
- 我们的 v9 文件状态栏 29974 != 机器 15703，是「对象是 candlewick 线型（每点约 1.9 针）」与「PEC 是源设计的平针路径」两个不同口径，不是 graft 出错。

### 5.2 29974 / 15703 / 15607 三个数字的关系

- **15703**：PEC 里的 STITCH 记录数 = 机器针数（针点）。
- **15607**：按「段」计（每条 run 的 n 点算 n-1 段）：15703 - 96（run 数）= 15607。lead 手里的 15607 是这个口径。
- **29974**：PE-DESIGN 按 155 个 candlewick 对象重算的针数（15762 点 x 1.9017），只在 PE-DESIGN 界面/重存时生效。

### 5.3 PEC 尾块（PEC graphics palette）

PE-DESIGN 官方 PEC 的尾块长度 = 280 + 150 x cc（官方样本 42 个里 38 个精确吻合；cc=0 -> 280、cc=1 -> 430、cc=5 -> 1030 ...）。本设计 cc=7，官方公式会是 1330 B，但我们源文件的尾块是 **1306 B**（128 B 色头 + 1152 B + 26 B 线程 RGB 表，少了 24 B）—— 这是生成本设计的旧工具写出来的形状。本工具默认**整段照搬源尾块**（PE-DESIGN 已接受），不重算；--tail template|none 可切换做对照。

## 6. (d) 的闸门问题与修正

**问题**：audit 的 gate1 对 #PES0090 也强制要求 CEmbOne/CSewSeg 两个块，而 v9 原生对象容器（PE-DESIGN Layout & Editing 直接保存的格式）多数没有这对记录。

**证据**：

| 事实 | 数据 |
|---|---|
| 官方 v9 样本数 | 42 |
| 含 CEmbOne/CSewSeg 的 | 20（都是「导入针迹 / PrintStitch / 文字」类） |
| 不含的 | 22（纯矢量对象，例如 ShapeTool_Sample.pes） |
| 旧 gate1 判 FAIL 的 | **24 / 42**（含 ShapeTool_Sample.pes） |

**修正**（gate1-pes0090.patch，1 hunk，14+/5-）：

    // #PES0090 的原生对象容器允许没有 CEmbOne/CSewSeg（官方 42 个 v9 样本 24 个没有）。
    // 但 CSewSeg 必须与 CEmbOne 成对（官方 35/35 含 CSewSeg 的文件都紧跟 CEmbOne）。
    if info.magic != "#PES0090" {
        // 原逻辑：缺 CEmbOne / CSewSeg 各报一条（v1/v6 截断检测保持不动）
    } else if info.has_csew_seg && !info.has_cemb_one {
        errors.push("CSewSeg present without CEmbOne (v9 stitch container must be paired)");
    }

cargo test -p audit：6/6 通过（truncated_pes_fails_gate1、healthy_hybrid_passes_every_gate 等都保持）。重建后 42 样本 gate1 失败 24 -> 6。回滚：git checkout -- rust/crates/audit/src/lib.rs && cargo build --release -p pet-embroidery。

**另一条歧路（已证伪）**：为了不改闸门，试过在 v9 对象段前插入一对「空」CEmbOne + CSewSeg（0 段，对象数不变）—— Rust audit 的四门确实全 PASS，但 **PE-DESIGN 直接「打开文档失败」**（窗口标题变「无标题」）：

    # kiss-v6-v9-runs-pec-csew.pes：插入 +94 B（CEmbOne 73 B + CSewSeg 21 B）
    # Rust:  [PASS] gate1 / [FAIL] gate2 / [FAIL] gate3 / [PASS] gate5
    # PE-DESIGN: WINDOW|无标题 - Layout & Editing  +  Pane|打开文档失败。

所以「为过 gate1 而塞空容器」不可行，正确做法是修 gate1 对 v9 的判定。

## 7. 失败路径的「第一处差异」

| 路径 | 第一处差异 | 结论 |
|---|---|---|
| 移植本身（a/b/c） | 无差异：逐字节（PEC 核心，除 16 B 名字）+ 逐针（15968 事件，0 偏差） | 通过 |
| 纯 v9 跑**未修正**的 audit | gate1 第一行：missing CEmbOne block (truncated PES will fail in Brother PE-Design) | 闸门误判（官方样本 24/42 同病），非文件问题 |
| 纯 v9 跑 audit（任何版本） | gate2 第一行：no embedded SVG payload to audit | 纯 v9 不带 payload；要四门全绿用 -hybrid.pes |
| csew 变体（塞空容器过 gate1） | PE-DESIGN：窗口标题 无标题 + 弹窗 打开文档失败。 | 该变体被 PE-DESIGN 拒绝，废弃 |

## 8. 已知限制 / 下一步

1. **PE-DESIGN 里「保存/另存」会按对象重算并覆盖 PEC**：对象是 candlewick 属性头（每点约 1.9 针），重存后 PEC 会变成约 29974 针。要保住我们的 PEC：不要把本文件在 PE-DESIGN 里再保存；直接拷给机器，或用 graft_pec.py 在重存后的文件上再移植一次。
2. 对象描边仍套模板第一条 CEmbLine 的 candlewick 属性头（外扩 0.7~1.9 mm，re6 已知）；PEC 的 60.6x77.5 与对象渲染的 61.90x79.90 差 1.3~2.4 mm 由此而来，**机器的 60.6x77.5 才是设计原尺寸**。
3. 状态栏 29974 不能当 PEC 校验（§5.1）；校验请用 pyembroidery / Rust info 的 PEC 字段或逐针比对。
4. PEC 尾块只做到「整段照搬 + PE-DESIGN 接受」，未逐字段解（官方规律 280+150xcc，我们的源文件 1306 少 24 B）。
5. 本工具的 v9 头字段只覆盖到「线程表 / 绣框 / PEC 偏移 / PEC 名」；固定区1 与固定区2 的其余 u16 未动（42 个官方样本里恒定或语义未定）。

## 9. 复现

    PY="/root/dsh coding/pet-embroidery-mcp/.venv/bin/python"
    SRC=/mnt/c/Users/admin/Downloads/kiss-hybrid-v6-final/kiss-v6-final.pes
    SVG=/mnt/c/Users/admin/Downloads/kiss-hybrid-v6-final/design-editable.svg
    cd /root/zzwork/re7

    # 1) 生成（纯 v9 / hybrid 两版）
    "$PY" graft_pec.py --src "$SRC" --container /root/zzwork/re6/runs_full.pes \
        --out kiss-v6-v9-runs-pec.pes --pec-name KISSV6 --verify
    "$PY" graft_pec.py --src "$SRC" --container /root/zzwork/re6/runs_full.pes \
        --out kiss-v6-v9-runs-pec-hybrid.pes --pec-name KISSV6 --verify --svg "$SVG"

    # 2) (a) 结构
    "$PY" /root/zzwork/re2/split_elements.py kiss-v6-v9-runs-pec.pes --verify

    # 3) (b) PE-DESIGN（PowerShell）
    PS="/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    cp kiss-v6-v9-runs-pec.pes /mnt/c/temp/pe-test/
    "$PS" -NoProfile -ExecutionPolicy Bypass -File "C:/temp/pe-test/pe_capture.ps1" \
      "C:/temp/pe-test/kiss-v6-v9-runs-pec.pes" "C:/temp/pe-test/final.png" "C:/temp/pe-test/final.uia.txt" 55
    grep -c "Pane|SubWnd" /mnt/c/temp/pe-test/final.uia.txt     # 155

    # 4) (c) 逐针（脚本见 §4.3）
    # 5) (d) 审计（修正 gate1 后）
    "/root/dsh coding/pet-embroidery-mcp/rust/target/release/pet-embroidery" \
        audit kiss-v6-v9-runs-pec-hybrid.pes --hoop 130x180

    # 6) 如需回滚闸门修正
    cd "/root/dsh coding/pet-embroidery-mcp" && git checkout -- rust/crates/audit/src/lib.rs \
      && cargo build --release -p pet-embroidery
