# Embedit.exe — PES v9 对象段 写入/读取 函数与字段语义（Ghidra 反编译）

作者：子 agent `embedit-ghidra`　日期：2026-12-14　样本：`/root/zzwork/re/Embedit.exe` (md5 2f56786dd08a640ba497b3221c264a8c, PE32 i386, 5.1MB, 链接 MFC9/VS2008)

## 0. 工具与产物

- Ghidra 12.1.4 headless（`/opt/ghidra_12.1.4_PUBLIC`，JDK21）。工程：`/root/zzwork/re/ghidra/proj/EmbeditProj`（已完整分析，`-process ... -noanalysis` 秒开）。
- 脚本：`/root/zzwork/re/ghidra/scripts/EgDump.java`（按地址反编译 / `sym:<子串>` 列符号）、`EgXref.java`（列交叉引用）、`EgScan.java`（按被调符号聚合调用者）。
- 反编译转储：`eg-decomp-base.log`(FUN_005432B0)、`eg-decomp-539.log`(FUN_00539190)、`eg-decomp-circ.log`(CEmbCirc::Serialize)、`eg-decomp-obj2.log`(FUN_004C84D0)、`eg-decomp-pes.log`(FUN_004C3E70)、`eg-decomp-reader.log`(FUN_004D6C80)。
- 辅助脚本：`eg-iat.py`(IAT 名表)、`eg-seg.py`(对象段切分)、`eg-fieldstat.py`(字段统计)、`eg-fields.py`(序列化顺序→文件偏移)。
- 说明：`rea analyze` 的 provider_timeout 未再复现；改用 Ghidra 12.1.4 直接完成（12.2 需要 JDK25，本机只有 17/21）。

## 1. 顶层结论（先看这三条）

1. **PES v9 对象段是 MFC `CObject` 序列化流**：每条记录 = `CArchive::WriteObject` 写出的「类标签 + 类名」，紧跟该对象虚函数 `Serialize(CArchive&)` 写出的字段体。
2. 因此 `FF FF | 00 00 | 07 00 | "CEmbOne"` 这个 6 字节前缀 **不是 Embedit.exe 手写的常量**，而是 mfc90.dll 内 `CArchive::WriteClass` 的输出：
   - `WORD 0xFFFF` = `wNewClassTag`（该 CRuntimeClass 首次在本 archive 中出现）
   - `WORD 0x0000` = `CRuntimeClass::m_wSchema`（这些类注册 schema=0）
   - `WORD namelen` + `char name[]`（无 NUL）
   - 证据 A：全 exe 只有 8 处 `mov $0xffff,%reg` 与 7 处 `push $0xffff`，全部是 `SendMessageA(hwnd,0x111,...)`、`CPtrArray::SetAtGrow` 之类实参，**没有任何一处把 0xFFFF 写进内存**（`grep -nE '\$0xffff([^0-9a-f]|$)' embedit.asm` 过滤 `and` 后余 15 行，逐条已核）。
   - 证据 B：类名字符串 `.rdata:0x7F907C "CEmbCirc"` 在整个镜像里**只有一个 4 字节指针引用**，位于 `.data:0x897B60` = `CRuntimeClass{m_lpszClassName=0x7F907C, m_nObjectSize=0x39C, m_wSchema=0, m_pfnCreateObject=0x4A0DD0, ...}`（原始字节 `7c 90 7f 00 | 9c 03 00 00 | 00 00 00 00 | d0 0d 4a 00 ...`）。所以写文件时只能通过 `pClass->m_lpszClassName` 取名字。
   - 证据 C：写对象列表的唯一路径是 `FUN_004C84D0` 里的 `CObList::Serialize(local_8c, param_1)`（mfc90 导入，Ghidra 已识别符号），`CObList::Serialize` 内部对每个元素调 `CArchive::WriteObject`。
3. **对象体按「派生→基类」链逐字段写出**，基类先写 = 文件里先出现。CEmb* 形状类的链是：
   `CEmbCirc::Serialize @0x4A1F30` → `CEmbObject::Serialize @0x005432B0` → `CEmbBase::Serialize @0x00539190`（下标即调用顺序，见 §3）。

## 2. 函数地址清单（均已反编译确认）

| 地址 | 名称/作用 | 证据 |
|---|---|---|
| `0x00428070` | **写 u16 到 CArchive**（内联版 `operator<<(WORD)`）：`ar[0x28]` 是当前写指针，空间不足调 `CArchive::Flush`，然后 `mov %cx,(%eax); ar[0x28]+=2` | asm `428070..4280d8`；`ret $0x4` |
| `0x004280E0` | **读 u16**（对应 `operator>>(WORD&)`） | 同上对称实现 |
| `0x0049F8F0` | **写 u32**（4 字节，用于 int/float 字段） | 被 FUN_005432B0/FUN_004A1F30 大量使用 |
| `0x004A08C0` | **读 u32** | 读分支成对出现 |
| `0x004C7FE0` | **写 u32**（另一份内联实现，末尾字段用） | 8 处调用 |
| `0x004EAA30` | 写 CString（`AfxWriteStringLength` + `CArchive::Write`） | 65 字节，唯一被 Ghidra 识别出 `AfxWriteStringLength` 的两个函数之一 |
| `0x00539190` | **记录头写入者**：8×u16（=2 个 RECT）+ 调用 `*(this+0x24)` 的 vtable[+8]（仿射矩阵 6×f32） | 全文 42 行，见下方伪码 |
| `0x005432B0` | **CEmb 形状类公共属性块**（115 个 u16 + 4 个 u32 + 嵌套子对象 + 版本开关） | 34.7KB，225 次 `FUN_00428070`、8 次 `FUN_0049F8F0`（两分支合计） |
| `0x004A1F30` | **CEmbCirc::Serialize**（vtable `0x7F908C` 第 3 项；ctor `0x4A0E70` 写 vptr）：先调基类 `0x5432B0`，再写 `+0x380..+0x398` 7 个字段 | 见 §3.3 |
| `0x004C84D0` | 文档级：把两个 CObList + 6 个 CWordArray 序列化（PES0090 分支由 `0x4C3E70` 调） | `CObList::Serialize` 调用点 |
| `0x004C3E70` | 文档 `Serialize(CArchive&)`（vtable `0x7FC4D4`）：写 `#PES`+版本，`0x5A`=PES0090 分支再调 `0x4C84D0` | 16343 字节，16 处 `CArchive::Write/Read` |
| `0x004D6C80` | 文档读入 `Serialize` 对称实现（`strncmp(buf,"#PES",4)`，字符串 `0x7FB710` 交叉引用 `0x4D6CE4`） | 5631 字节 |
| `0x004A0E50` / `0x004A0E60` | `CEmbCirc` 的 `GetRuntimeClass()`（静态/虚两份） | 各 8 字节：`mov $0x897B60,%eax` |
| `0x004A0DD0` | `CEmbCirc` 的 `CRuntimeClass::m_pfnCreateObject`（`new CEmbCirc`） | 由 `.data:0x897B6C` 指向 |

## 3. 反编译摘录（伪码）

### 3.1 记录头：`FUN_00539190`（0x539190，377 字节）

```c
void __thiscall CEmbBase::Serialize(int this, CArchive *ar) {
  if (ar->IsStoring()) {              // (*(uint*)(ar+0x18) & 1) == 0
    WriteU16(ar, *(u16*)(this+0x04));  // RECT1.left   低16位
    WriteU16(ar, *(u16*)(this+0x08));  // RECT1.top
    WriteU16(ar, *(u16*)(this+0x0C));  // RECT1.right
    WriteU16(ar, *(u16*)(this+0x10));  // RECT1.bottom
    WriteU16(ar, *(u16*)(this+0x14));  // RECT2.left
    WriteU16(ar, *(u16*)(this+0x18));  // RECT2.top
    WriteU16(ar, *(u16*)(this+0x1C));  // RECT2.right
    WriteU16(ar, *(u16*)(this+0x20));  // RECT2.bottom
  } else {
    ReadU16-> this+0x04 ... this+0x20 ; *(int*)(this+0x48) = 0;
  }
  (**(code**)(*(int*)(this+0x24) + 8))(ar);   // 成员对象（仿射）的 Serialize：vtable[2]
}
```

要点：
- 对象里 2 个 RECT 是 **32 位 int**（+0x04/+0x08/+0x0C/+0x10 与 +0x14/+0x18/+0x1C/+0x20，步长 4），落盘时只写低 16 位 —— 这正是文件里 8 个 i16。
- 紧随其后 `this+0x24` 的成员对象（首 dword 是 vptr）用 `vtable+8` 序列化；实测该成员输出 6 个 float = 24 字节（= 文件里 bbox 之后的 24 字节）。

### 3.2 属性块：`FUN_005432B0`（0x5432B0）

```c
void __thiscall CEmbObject::Serialize(int this, CArchive *ar) {
  CArchive::Flush(ar);
  int isMemFile = CObject::IsKindOf(*(CObject**)(ar+0x24), CMemFile::GetThisClass());
  FUN_00539190(ar);                      // ← 先调基类：写 RECT1/RECT2 + 仿射（见 3.1）
  if (ar->IsStoring()) {
    if (!isMemFile) {                     // 分支 A：m_Version = 1
      WriteU16(ar, *(u16*)(this+0xE8));   // ↕ 115 个这样的 u16 写
      WriteU16(ar, *(u16*)(this+0xEC));
      WriteU16(ar, *(u16*)(this+0xF0));
      WriteU16(ar, ConvToSewID(*(u32*)(this+0xF4)) & 0xFFFF);  // 颜色 ID（FUN_004CC170）
      ...
      (**(code**)(*(int*)(this+0x1B8) + 8))(ar);   // 嵌套子对象（点/参数数组）
      ...
      m_Version = 1;
      n = FUN_00560CE0(); WriteU16(ar, n & 0xFFFF);          // ← 计数
      for (i=0; i<n; i++) (**(code**)(*FUN_00561280(i) + 8))(ar);   // ← 逐元素 Serialize
    } else { ... m_Version = 2; 另一套字段顺序 ... }
  } else { /* 对称的读入分支，ReadU16 到 this+0xE8... */ }
}
```

字段顺序到文件偏移的换算（假定仿射 24 字节、属性块紧接其后）：

| 文件偏移 | 尺寸 | 对象成员 | 说明 |
|---|---|---|---|
| 0x00 | 4×i16 | +0x04,+0x08,+0x0C,+0x10 | RECT1（紧包围盒）|
| 0x08 | 4×i16 | +0x14,+0x18,+0x1C,+0x20 | RECT2（外扩包围盒）|
| 0x10 | 6×f32 | +0x24 成员对象 | 仿射 (a,b,c,d,tx,ty) |
| 0x28 | u16 | +0xE8 | 属性块第 1 项 |
| 0x2A | u16 | +0xEC | 第 2 项 |
| 0x2C | u16 | +0xF0 | 第 3 项 |
| 0x2E | u16 | +0xF4 → `CColData::ConvToSewID()` | **线色/线号**（写入前经调色板换算）|
| 0x30.. | 112×u16 + 4×u32 | +0xF8 … +0x364 | 见 `eg-fields.py` 生成的完整有序表 |

（完整有序表由 `eg-fields.py` 从反编译文本抽取：`u16 obj=… file=…`；两套分支各 124/113 项，差异仅在 `m_Version` 与少数跳过的字段。）

### 3.3 类私有尾块：`CEmbCirc::Serialize`（0x4A1F30）

```c
void __thiscall CEmbCirc::Serialize(int this, CArchive *ar) {
  FUN_005432B0(ar);                       // 先写基类（属性块）
  if (ar->IsStoring()) {
    WriteU16(ar, *(u16*)(this+0x380));
    WriteU32(ar, *(u32*)(this+0x384));
    WriteU32(ar, *(u32*)(this+0x388));
    WriteU16(ar, *(u16*)(this+0x38C));
    WriteU16(ar, *(u16*)(this+0x390));
    WriteU16(ar, *(u16*)(this+0x394));
    WriteU16(ar, *(u16*)(this+0x398));
  } else { 读回同样 7 项，且当 (非内存文件 && 版本<0x29) 时调 FUN_0055BF60() 做旧版修正 }
}
```

对象大小 0x39C（CRuntimeClass 记录） ⇒ 最后一个字段正好到 +0x39B，自洽。

## 4. 记录布局与实测证据（文件侧）

用 `eg-seg.py` 对 42+ 个样本按 `FF FF 00 00 <len> <已知类名>` 切分，得到每类记录体长度：

| 类 | 记录体长度（字节） | 样本数 |
|---|---|---|
| CEmbCirc | 682 = 0x2AA（恒定） | 14 |
| CEmbOne | 60 = 0x3C（恒定） | 21 |
| CEmbLine | 632 / 31310 / 12900 / 19628 …（可变） | 16 |
| CLetter | 810 / 948 …（可变） | 8 |
| CSewSeg / CSewFigSeg | 数万字节（可变） | 26 |

头部 40 字节在 21 条 CEmbOne + 14 条 CEmbCirc 上全部可解析为「两个 RECT + 6 个 float」：

- `Angel.pes` CEmbOne @0x18A：`63 02 70 02 57 05 9f 05 | 63 02 70 02 57 05 9f 05 | 00 00 80 3f 00 00 00 00 00 00 00 00 00 00 80 3f 00 00 99 43 00 80 a9 43`
  → RECT1=RECT2=(611,624,1367,1439)；仿射 = (1,0,0,1,306.0,339.5) = 恒等 + 平移。
- `FloralLine1.pes` CEmbCirc @0x264：RECT1=(37,292,1435,1657)，RECT2=(12,267,1460,1682)，仿射 a=5.275,d=5.148,tx=-8937,ty=-5170.5。
  → RECT2 = RECT1 各边外扩 25；`eg-fieldstat.py` 统计 34 条形状类记录：RECT2−RECT1 恒为对称外扩（0/5/25/28/46 等，随对象而定），**两组不是「设计坐标 vs 余量」两种坐标系，而是「紧包围盒 vs 外扩包围盒」**。

## 5. 确认 / 推测 分界

**已确认（有地址或字节证据）**
1. 记录前缀由 `CObList::Serialize → CArchive::WriteObject → WriteClass` 生成：tag=0xFFFF、schema=0、namelen、name（§1.2）。
2. 记录体第一个字段是 `this+0x04`，共 8 个 u16 = 2 个 RECT（§3.1 伪码逐行）。
3. RECT 之后是 6×f32 仿射，由 `this+0x24` 成员对象虚 Serialize 输出（§3.1 末尾一行）。
4. 属性块由 `FUN_005432B0` 顺序写 115 个 u16（含 1 处颜色 ID 换算 `FUN_004CC170`）+ 4 个 u32 + 至少 1 个嵌套子对象 Serialize + 1 个「计数 + 逐元素 Serialize」数组。
5. `CEmbCirc` 私有 7 字段在属性块之后（§3.3）。
6. 类名/对象大小：CEmbCirc 0x39C、schema=0、create=0x4A0DD0（§1 证据 B 原始字节）。

**推测（未逐字节对齐，需要下一轮验证）**
1. 属性块里的「计数 + 逐元素 Serialize」循环已定位到一个 0x38(56) 字节元素的数组（`FUN_00561280(i)` = `base + i*0x38`，`FUN_00560CE0()` = 计数），**这是 tile-pattern 数组，不是 14 字节点组**；14 字节点组应来自属性块中间那个嵌套子对象（`this+0x1B8` 的 vtable[+8]）或其后跟随的数组，尚未逐字节对上。我的算术：682 = 16 + 24 + 230(u16×115) + 16(u32×4) + 18(CEmbCirc 尾) + 378 → 378 里含嵌套子对象与 count+14n；`358 = 682−324` 与「2 + 14×25 + 12」或「12 + 14×24 + 10」都能凑，但只有一次实测（换成不同点数的样本）才能定死 0x144 边界。**建议用两条点数不同的 CEmbCirc 记录做差**（body 差 ÷ 14 = 点数差）。
2. 分隔字 0x0011：反编译里属性块没有 0x11 立即数；最可能是 14 字节元素结构中的最后一个 u16（元素 Serialize 自己写的常量），需要继续反编译该元素的类（`FUN_00561280(i)` 返回的对象的 vtable[2]）。
3. 属性块里 +0xF4→`CColData::ConvToSewID` 是**线色/线号**（色号换算），+0x108/+0x10C/+0x110/+0x1F4 一类小整数疑为针法/密度/角度，但**未逐个定名**。

## 6. 下一步（10 分钟内可完成）

1. 反编译 `FUN_00561280` / `FUN_00560CE0`（元素工厂 + 计数）→ 找到 14 字节元素的 Serialize → 直接读出 3 点 + 分隔字 0x0011 的写入代码。
2. 用两条 CEmbCirc 记录（不同点数）做体长差，反推 header 常量与元素步长。
3. 若需要「写」而不只是「读」：`FUN_004C3E70`(写) 与 `FUN_004D6C80`(读) 已定位，可直接给出 PES0090 文档级字段表。