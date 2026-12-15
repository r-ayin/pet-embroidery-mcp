# 宠物照片转刺绣 MCP 服务 · 使用手册

版本 1.0.0 · 服务地址 `https://emb.34-3-98-2.sslip.io`

---

## 1. 概览

| 项 | 值 |
|---|---|
| MCP 端点 | `https://emb.34-3-98-2.sslip.io/mcp` |
| REST 端点 | `https://emb.34-3-98-2.sslip.io/api/v1/` |
| 交互文档 | `https://emb.34-3-98-2.sslip.io/docs` |
| 健康检查 | `https://emb.34-3-98-2.sslip.io/health`（无需令牌） |
| 鉴权 | HTTP 头 `Authorization: Bearer <令牌>` |
| 频率限制 | 生成接口 `12 次/分钟`，通用 API 与 `/mcp` `120 次/分钟`（按客户端 IP 滑动窗口，超限返回 `429`） |
| 上传大小上限 | 25 MB |

服务本身跑在本地机器上，通过谷歌云主机（34.3.98.2）做公网出口与 TLS。
数据、PE-DESIGN 模板（已本地化至 `data/templates/`，不依赖 E 盘）、模型密钥都留在本地，云主机只转发流量。

---

## 2. 访问密钥

```text
<在此填入你的令牌，见部署机器的 .env.public>
```

用法：任何请求带上请求头

```http
Authorization: Bearer <在此填入你的令牌，见部署机器的 .env.public>
```

命令行验证：

```bash
curl -s -H "Authorization: Bearer <在此填入你的令牌，见部署机器的 .env.public>" \
  https://emb.34-3-98-2.sslip.io/api/v1/presets | head -c 300
```

更换令牌（在服务所在机器执行）：

```bash
sed -i "s/^API_AUTH_TOKEN=.*/API_AUTH_TOKEN=$(openssl rand -hex 24)/" \
  "/root/dsh coding/pet-embroidery-mcp/.env.public"
sudo systemctl restart pet-embroidery
```

---

## 3. MCP 接入

### 3.1 Claude Desktop

配置文件位置：

| 系统 | 路径 |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |

```json
{
  "mcpServers": {
    "pet-embroidery": {
      "type": "http",
      "url": "https://emb.34-3-98-2.sslip.io/mcp",
      "headers": {
        "Authorization": "Bearer <在此填入你的令牌，见部署机器的 .env.public>"
      }
    }
  }
}
```

改完完全退出 Claude Desktop（不是关窗口）再打开。

### 3.2 Cursor

`~/.cursor/mcp.json`：

```json
{
  "mcpServers": {
    "pet-embroidery": {
      "url": "https://emb.34-3-98-2.sslip.io/mcp",
      "headers": { "Authorization": "Bearer <在此填入你的令牌，见部署机器的 .env.public>" }
    }
  }
}
```

### 3.3 Cline / Roo Code（VS Code 插件）

插件设置 → MCP Servers → 添加：

```json
{
  "pet-embroidery": {
    "type": "streamableHttp",
    "url": "https://emb.34-3-98-2.sslip.io/mcp",
    "headers": { "Authorization": "Bearer <在此填入你的令牌，见部署机器的 .env.public>" }
  }
}
```

### 3.4 自研客户端（Python）

```python
import json, urllib.request

BASE = "https://emb.34-3-98-2.sslip.io"
TOKEN = "<在此填入你的令牌，见部署机器的 .env.public>"

def rpc(method, params=None, sid=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    req = urllib.request.Request(BASE + "/mcp", data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    req.add_header("Authorization", "Bearer " + TOKEN)
    if sid:
        req.add_header("Mcp-Session-Id", sid)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode(), r.headers.get("Mcp-Session-Id")

print(rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                          "clientInfo": {"name": "demo", "version": "0"}}))
```

---

## 4. 可用工具（9 个）

| 工具 | 作用 |
|---|---|
| `list_style_presets_and_options` | 列出 6 种风格预设及其推荐参数 |
| `preview_embroidery_prompt` | 预演：看某个预设/提示词最终会拼成什么 |
| `create_upload_session` | 生成一次性上传链接（网页拖图，1 小时有效） |
| `start_embroidery_project` | 建项目并异步跑完整管线 |
| `revise_embroidery_project` | 基于已有版本做增量修改（只重跑必要阶段） |
| `get_job_status` | 轮询作业进度 |
| `list_project_revisions` | 列出某项目的所有版本 |
| `export_embroidery_bundle` | 打包导出（zip 下载链接） |
| `get_embroidery_setup_guide` | 返回绣花机/绣线/绣框设置建议 |

---

## 5. 标准流程

### 第 1 步：把照片送进去

**方式 A：网页上传（推荐手机用）**

```text
调用 create_upload_session
→ 返回 studio_url
→ 浏览器打开，拖入照片
→ 得到 asset_id
```

**方式 B：直接给图片链接**

```json
{ "image_source": "https://example.com/cat.jpg" }
```

**方式 C：本机路径（仅本机模式，公网部署已禁用）**

### 第 2 步：启动项目

```json
{
  "image_source": "asset_xxxxx",
  "style_preset": "korean_soft",
  "max_colors": 6,
  "width_mm": 80,
  "stitch_style": "fill",
  "outline_mode": "none",
  "fabric_preset": "cotton",
  "thread_brand": "brother"
}
```

返回 `project_id`、`revision_id` 与 `job_id`，作业在后台跑。

### 第 3 步：轮询

```json
{ "job_id": "xxxx" }
```

状态依次为 `queued → running → completed`（或 `failed`，带错误原因）。

### 第 4 步：导出

```json
{ "project_id": "xxxx", "revision_id": "rev_1", "formats": ["pes"] }
```

返回 `bundle_url`，一个 zip。

---

## 6. 产出文件

| 文件 | 说明 | 用途 |
|---|---|---|
| `design.pes` | 可编辑对象层（`#PES0090`） | PE-DESIGN 里每个色块是独立对象，可改密度/角度/线色 |
| `design.stitch-only.pes` | 纯针迹（`#PES0060`） | 直接给绣花机或只吃针迹的软件 |
| `stitch_preview.png` | 成品预览图 | 先看效果再决定绣不绣 |
| `design_editable.svg` | 矢量分区图 | 自己改颜色、改形状 |
| `regions.json` | 分区元数据（颜色/角度/密度/面积） | 二次加工或统计 |
| `worksheet.html` / `.json` | 绣法清单（色序、针数、尺寸） | 交绣花店时对照 |
| `metadata.json` | 本次全部参数快照 | 复现同一结果 |

两种 `.pes` 的区别：

```text
design.pes            → 打开后默认 100% 为区域填充对象，全部统一在「区域缝制」面板改密度/角度/线色
design.stitch-only.pes → 打开后是一条死针迹，只能看不能调
```

### 6.1 对象覆盖范围与工艺优化

`design.pes` 默认采用 **全量区域填充 + 内洞切分 + 走线优化** 策略（以三花猫 `rev_7` 为例，共 **235 个独立可编辑对象**）：

| 触发条件 | 对象写法与 PE-DESIGN 编辑位置 | 说明 |
|---|---|---|
| **默认（未在提示词特别要求勾边）** | **全部对象统一为区域填充**（`+0x02A=0, +0x066=1`） | 选中任意对象（或全选）都在右侧 **区域缝制** 面板改密度、角度、线色、针长；窄条自动关闭底衬（`+0x072=0`）且密度系数 `1.0`，避免针数暴涨 |
| **提示词显式要求勾边/描边/线稿**（或选用 `minimal_lineart`） | 填充类用区域填充，线迹类切换为 **平针轮廓跑针**（`+0x02A=1, +0x02C=1, +0x066=0`） | 线迹类在 **轮廓线缝制** 面板可调线色/针法/针距；自动识别「无勾边 / outline-free」等否定词，不会误触发 |

已内置的三项自动优化：

1. **显著内洞自动布尔切分（`--split-holes`，默认开启）**：由于 PE-DESIGN `CEmbLine` 仅支持简单单环多边形，管线会自动对面积 `≥ 1.5 mm²` 的内洞沿最窄实心桥切分为无洞多边形（接缝处保留 ~0.15 mm 重合防拉缩裂隙；极小微孔自动豁免防碎针）。
2. **对象重算针数贴合原设计**：窄条区域填充取消 1.6× 密度倍率并关闭底衬后，三花猫 235 对象在 PE-DESIGN NEXT 实测 **13,282 针**（与原机绣 PEC 13,018 针仅差 2%，旧版曾高达 30,239 针）。如需在 CLI 手动覆盖，可传 `--stroke-mode outline` 或 `--no-strokes`。
3. **保 Z 序同色聚合与质心最近邻路由（`--route-optimize`，默认开启）**：严格保持 `z_layer` 遮挡与「同层先填充后细部」，将同色块聚合后按质心最近邻排序，实测三花猫跳针距离减少约 **62%**（`7,891 → 2,987 mm`）、换色次数减少 **66%**（`47 → 16 次`）。

> 提示：SVG 源轮廓为折线（`M/L/Z`），未做贝塞尔曲线拟合；对绝大多数 55–90 mm 绣片实绣观感无明显影响。

---

## 7. 风格调整

### 7.1 用预设（最省事）

| 预设 id | 中文名 | 特点 |
|---|---|---|
| `korean_soft` | 韩系柔绘 | 无勾边、粉彩色块、最像文具插画 |
| `flat_patch` | 平涂布贴 | 4–6 色、粗轮廓、新手友好 |
| `minimal_lineart` | 极简线稿 | 单色等宽线稿、针数最少 |
| `vintage_badge` | 复古徽章 | 圆形/盾形、低饱和 |
| `kawaii_chibi` | 可爱 Q 版 | 大头比例、粗描边 |
| `painterly_thread_blocks` | 线绘色块 | 方向性硬边色带，榻榻米填充效果最好 |

### 7.2 自定义提示词

```json
{
  "generation_mode": "ai_custom_prompt",
  "custom_prompt": "水彩绘本风，米白底，棕橘主色，耳尖带一点粉，眼睛小而圆，无勾边，纯平涂色块",
  "style_ref_source": "asset_参考图id"
}
```

**写提示词的三条经验**：

1. **先说保留什么**：不写「保留真实脸型、耳朵形状、花色分布，不要 Q 版化」，模型容易把宠物画成卡通大头
2. **说清色块数量**：「4 个纯色块」比「颜色简单点」有效
3. **明确要不要描边**：写「无勾边、色块直接相接」，否则默认会加轮廓线

可套用的三个模板：

```text
【绘本风】水彩绘本插画风，米白底，{主色}主调，纯平涂色块无渐变，无勾边，
保留真实脸型与花色分布，眼睛小而圆，留白边距充足

【徽章风】圆形复古徽章构图，外圈粗边框，最多 6 个低饱和线色，
中心是宠物正面头像，边缘做一点做旧质感（用色块表现，不用渐变）

【极简风】单色等宽线条勾勒宠物轮廓与五官，无填充，背景留白，
线条粗细一致适合单线跑针，比例忠于原照片
```

### 7.3 工艺参数（决定绣出来什么样）

| 参数 | 取值 | 影响 |
|---|---|---|
| `max_colors` | 3–12 | 换色次数与成本 |
| `stitch_style` | `fill` / `ripple` / `contour` / `meander` / `cross_stitch` / `centre_line` | 填充肌理 |
| `outline_mode` | `none` / `single_run` / `triple_run` / `satin_border` | 轮廓有无与粗细 |
| `density_mm` | 如 `0.4` | 线间距，越密越饱满也越贵 |
| `width_mm` | 如 `80` | 成品宽度（毫米） |
| `auto_fit` | `true` / `false` | 自动适配绣框 |
| `fabric_preset` | `cotton` / `knit` / `cap` / `fleece` / `felt` | 面料，影响补偿 |
| `thread_brand` | `brother` / `dmc` / `madeira` / `none` | 线号换算 |
| `bg_removal` | `auto_white` / `rembg` / `none` | 去背景方式 |
| `min_region_px` | 如 `120` | 小于此面积的分区会被合并 |
| `hoop_size_mm` | 如 `130x180` | 绣框尺寸校验 |
| `output_format` | `pes` / `dst` / `jef` / `vp3` / `exp` | 机器格式 |

### 7.4 迭代成本（重要）

```text
改 style_preset / custom_prompt  → 重跑 1+2+3 阶段（重新调用图像模型，花钱）
改 max_colors / bg_removal       → 只重跑 2+3 阶段（复用已有美术图，不花钱）
改 stitch_style / 密度 / 尺寸     → 只重跑 3 阶段（最便宜）
```

增量修改用 `revise_embroidery_project`：

```json
{
  "project_id": "xxxx",
  "base_revision_id": "rev_1",
  "prompt_delta": "把耳朵改成更深的棕色，眼睛再小一点"
}
```

`prompt_delta` 是增量描述，不用重写整段提示词。

---

## 8. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `401 Unauthorized` | 令牌缺失或错误 | 检查 `Authorization: Bearer ...` 拼写 |
| `429 Too Many Requests` | 触发滑动窗口限流 | 按响应头 `Retry-After` 稍后重试，或在 `.env.public` 调整 `RATE_LIMIT_GENERATE_PER_MIN` / `RATE_LIMIT_API_PER_MIN`（设 `0` 可关闭） |
| `502 Bad Gateway` | 本地服务或隧道断了 | 在服务机器执行 `systemctl status pet-embroidery frpc-emb` |
| 连接超时 | Windows 休眠 / WSL 关闭 | 唤醒机器，等 10 秒重试 |
| 作业 `failed` | 图像模型报错或余额不足 | 看返回的错误信息，换 `provider` 或补余额 |
| 导出的 pes 降级为纯针迹 | 本地模板缺失 | 确认 `data/templates/` 下存在 `tutorial_6-autopunch.pes` 与 `StemAndCandlewick_Sample.pes`（可通过 `/health` 检查 `pes_v9_objects.ready`） |
| 分区颜色混乱 | 背景没去干净 | 改 `bg_removal: "rembg"` 或换更干净的源图 |

---

## 9. 服务端运维（服务所在机器）

```bash
# 状态
systemctl status pet-embroidery frpc-emb --no-pager

# 重启服务
sudo systemctl restart pet-embroidery

# 重启隧道（网络抖动后）
sudo systemctl restart frpc-emb

# 日志
journalctl -u pet-embroidery -f
tail -f /root/pc-relay-dsh/frpc-emb.log

# 本地自测
curl -s http://127.0.0.1:8100/health

# 批量按最新对象层规则重转全部存量项目
cd "/root/dsh coding/pet-embroidery-mcp"
.venv/bin/python scripts/upgrade_existing_projects_v9.py --force
```

---

## 10. 安全建议

1. 令牌等同密码，不要贴到公开仓库、群聊、截图里
2. 怀疑泄露立刻执行第 2 节的更换命令
3. 服务端已关闭本机路径访问（`ALLOW_LOCAL_PATHS=false`），不要为了省事打开
4. 云主机只开放 80/443，隧道端口仅监听回环，不要额外放行
5. 服务端已内置滑动窗口限流（默认生成 `12/min`、通用 API `120/min`），避免令牌异常暴露时刷光图像模型额度
6. 长期不使用时停掉服务：`sudo systemctl stop pet-embroidery frpc-emb`