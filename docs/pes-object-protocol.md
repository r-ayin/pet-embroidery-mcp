# PE-DESIGN 私有对象记录：已逆向出的部分

目标：让生成的 `.pes` 里带上 PE-DESIGN 自己的**参数化对象记录**，使软件把设计当成可编辑的形状对象
（圆/线/矩形）、文本对象和针法对象，而不是一堆没有身份的针迹。

方法：对 Brother 官方样本（42 个 `Sample/**/*.pes` + `Design Database` 库，全部 `#PES0090`）做
字节级差分。每条结论都附文件、偏移、原始字节。

工具：`tools/pes-objects/pes_objects.py` 可直接列出任意 PES 里的对象记录。

## 1. 块框架（已验证）

对象段位于文件头 12 字节之后、PEC 段之前（PEC 偏移 = 文件偏移 8..12 的 u32）。每个对象记录以
固定标记开始：

```text
FF FF 00 00        <- 块标记
u16  name_len
char name[name_len]  <- "CEmbCirc" 等
u16  bounds[4]       <- left, top, right, bottom
u16  margin[4]       <- 同一个框按缝纫余量外扩
f32  transform[4]    <- scale_x, shear, shear, scale_y
...                  <- 该对象的缝纫设置
```

证据（`MotifOffset_Sample.pes`，偏移 0x4b1 起）：

```text
0004b1  ff ff 00 00 08 00 43 45 6d 62 43 69 72 63 26 02
0004c1  26 02 e8 03 ea 03 26 02 26 02 e8 03 ea 03 e9 5f
0004d1  19 3f ...
```

- `08 00` = 名称长度 8，`CEmbCirc`
- bounds = (0x0226, 0x0226, 0x03e8, 0x03ea) = (550, 550, 1000, 1002) → **5.50 / 5.50 / 10.00 / 10.02 mm**
- margin = 与 bounds 相同（该样本余量为 0）
- transform f32 = `e9 5f 19 3f` = 0.59912 → 与第二条 `20 ae 19 3f` = 0.60031 组成 (sx, sy)

## 2. 字段语义（已验证）

| 字段 | 类型 | 单位 | 验证方式 |
|---|---|---|---|
| bounds | u16×4 | 0.01 mm | 与 PEC 里的设计尺寸、以及样本肉眼尺寸一致 |
| margin | u16×4 | 0.01 mm | 与 bounds 的差值恒定等于该对象的缝纫余量（Flower +5、LineSew +47、FloralLine1 +25） |
| transform | f32×4 | 比例 | 同一文件内多个对象共享 (sx, sy)，等于该设计在 PEC 缩放后的比例；Angel = 1.0 |

18 个 `CEmbCirc` 的实测样本（`circ_diff.py`）：

| 文件 | bbox (mm) | transform |
|---|---|---|
| Angel | 6.90 5.90 13.35 7.37 | 1.000, 1.000 |
| Flower | 12.01 6.17 13.96 8.13 | 1.076, 1.076 |
| FloralLine1 | 0.37 2.92 14.35 16.57 | 5.275, 5.149 |
| LineSew_Sample | 5.55 11.84 9.10 14.51 | 0.834, 1.185 |
| Rudolph | 9.17 9.54 9.66 10.01 | 1.741, 1.741 |
| MotifOffset_Sample | 5.50 5.50 10.00 10.02 | 0.599, 0.600 |

## 3. 对象类型词表（语料实测）

出现在对象段、且我们生成的文件里**完全没有**的名称：

`CEmbCirc`（圆）、`CEmbLine`（线）、`CEmbRect`/`CEmbRectF`（矩形，F 疑为填充）、
`CEmbSpecialShape`（特殊形状）、`CEmbPunch`（打孔针）、
`CEmbAText`/`CEmbNText`/`CEmbDText`/`CEmbSText`/`CEmbMText`（内置字体文本）、
`CLetter[A-Z]`（逐字母记录）、`CSewFigSeg`（图形缝纫段）。

官方样本里对象数远少于色块数（ShapeTool 3 个对象、Angel 4 个），说明对象记录只覆盖"形状/文本"
这类可参数化编辑的单元，其余是纯针迹。

## 4. 尚未解出的部分

1. 设置块的逐字段语义（`0x4ef` 起的 u16 序列：20/45/50/100 等，疑似针距、密度、角度、重复次数）。
2. 对象与 `CSewSeg` 针迹段的绑定规则（谁引用谁、顺序是否等于缝制顺序）。
3. 文本对象的字符码/字体/字号编码。
4. 写入时的校验字段（尚未发现校验和，但未穷举）。

完成 1–2 之后即可实现"生成带对象记录的 PES"，再用 PE-DESIGN 打开验证是否呈现为可编辑形状。
