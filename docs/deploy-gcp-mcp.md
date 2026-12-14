# 部署方案：把整条管线做成公网 MCP 服务（Google Cloud）

目标：任何地点的任何 MCP 客户端（Claude Desktop、Cursor、DSH、自写脚本）都能通过
`https://<域名>/mcp` 调用完整管线：照片 → 分色 → 刺绣化 → PES 导出（含可编辑对象层）。

---

## 0. 先确认一件事：这个服务在云上缺什么

本地能跑，靠了三样云上没有的东西。**不先解决这三项，部署上去也只会输出半成品。**

| 本地依赖 | 云上状态 | 处置 |
|---|---|---|
| PE-DESIGN 样本（`StemAndCandlewick_Sample.pes`、`tutorial_6-autopunch.pes`）作为 v9 属性头模板 | 无 PE-DESIGN，样本受 Brother 授权约束，不可随镜像分发 | **部署时挂载**：私有 GCS 桶 → VM 启动脚本拉到 `/data/templates` → `V9_TEMPLATE`/`V9_FILL_TEMPLATE` 指过去。缺失时自动降级为 `V9_MODE=runs` 并仍输出 `#PES0060` 针迹文件 |
| 图像 provider 密钥（`LK888_API_KEY` 等） | 需注入 | Secret Manager + 运行期注入环境变量 |
| `/data`（projects/assets/exports） | 容器内是临时盘 | 挂持久磁盘（GCE PD）或 GCS 桶 |

> 关键判断：**没有模板 ≠ 服务不可用**，但**没有模板 = 拿不到可编辑对象层**。
> 因此模板属于"上线前置条件"，写在 P1。

---

## 1. 架构选型

| 方案 | 优点 | 缺点 | 适用 |
|---|---|---|---|
| **GCE 单机 + 持久磁盘 + Docker Compose**（推荐） | 磁盘与模板天然持久；作业队列在进程内即可；成本可预测；运维只需 SSH | 单点；需自己做 TLS 与备份 | 个人/小团队，长期在线 |
| Cloud Run（容器托管） | 免运维、自动 HTTPS、按需伸缩 | 默认无持久盘（需挂 GCS 或用 gcsfuse）；冷启动会丢内存态；请求 60 分钟上限 | 调用量稀疏、可接受冷启动 |
| GKE | 弹性最好 | 为单服务上集群，运维成本远高于收益 | 不建议 |

**推荐 P0 用 GCE `e2-medium`（2 vCPU / 4 GB）+ 30 GB 持久磁盘 + 静态 IP + 域名**。
理由是这条管线是 CPU 打满的批处理（zigzag 会话、Rust 针迹器），且产物文件多、需要长期留存。

---

## 2. 分阶段实施

### P0 镜像与自检（本机完成，1 小时）

1. 现有 `Dockerfile` 已含 Rust 构建阶段与 `pet-embroidery` 二进制，需补两处：
   - `HEALTHCHECK` 指向 `/healthz`；
   - 把 `tools/pes-objects` 的模板查找逻辑改为「环境变量优先，缺失则跳过对象层并记录 warning」。
2. 本地构建并跑通一次冷启动：

```bash
docker build -t pet-embroidery-mcp:cloud .
docker run --rm -p 8000:8000 -e DATA_DIR=/data -v emb:/data \
  -e LK888_API_KEY=sk-xxx pet-embroidery-mcp:cloud
curl -s localhost:8000/healthz
```

3. 用 MCP 客户端连本地 `http://127.0.0.1:8000/mcp`，确认工具列表可见（这一步不通，云端一定不通）。

### P1 云资源与模板（1 小时）

```bash
gcloud config set project PROJECT_ID
gcloud compute instances create pet-emb   --zone=asia-east1-b --machine-type=e2-medium \
  --image-family=debian-12 --image-project=debian-cloud \
  --boot-disk-size=30GB --tags=http-server,https-server

gcloud compute disks create pet-emb-data --size=50GB --zone=asia-east1-b
gcloud compute instances attach-disk pet-emb --disk=pet-emb-data --zone=asia-east1-b

gcloud compute firewall-rules create allow-80-443 \
  --allow=tcp:80,tcp:443 --target-tags=http-server,https-server --source-ranges=0.0.0.0/0

# 模板桶（私有）
gsutil mb -l asia-east1 gs://pet-emb-templates
gsutil cp "StemAndCandlewick_Sample.pes" "tutorial_6-autopunch.pes" gs://pet-emb-templates/
```

启动脚本（`--metadata startup-script`）负责：装 Docker、挂载磁盘到 `/data`、
`gcloud storage cp` 拉模板到 `/data/templates`、起 compose。

### P2 TLS 与域名（30 分钟）

- 静态 IP：`gcloud compute addresses create pet-emb-ip --region=asia-east1`
- DNS：`A` 记录 `emb.example.com → 静态 IP`
- Caddy（自动签证书）反向代理到 `127.0.0.1:8000`，同时做：
  - 请求体上限（上传照片 25 MB）
  - 基础限流（`rate_limit`，防公网扫描打满 CPU）

```caddyfile
emb.example.com {
  encode zstd gzip
  request_body { max_size 30MB }
  reverse_proxy 127.0.0.1:8000
}
```

### P3 鉴权与 MCP 对外（30 分钟）

1. 生成强 token 存 Secret Manager：
```bash
printf '%s' "$(openssl rand -hex 32)" | gcloud secrets create mcp-token --data-file=-
```
2. 容器环境注入：`API_AUTH_TOKEN`、`UPLOAD_TOKEN_SECRET`、`PROTECT_FILES=true`、`ALLOW_LOCAL_PATHS=false`、`PUBLIC_BASE_URL=https://emb.example.com`
3. 客户端配置（Claude Desktop / Cursor 通用）：
```json
{
  "mcpServers": {
    "pet-embroidery": {
      "type": "http",
      "url": "https://emb.example.com/mcp",
      "headers": { "Authorization": "Bearer <TOKEN>" }
    }
  }
}
```

### P4 可观测与备份（1 小时）

| 项 | 做法 |
|---|---|
| 日志 | `docker logs` → `journald` 上限 200 MB；关键事件（作业失败、provider 5xx）单独打 `WARN` |
| 健康检查 | 每分钟 curl `/healthz`，连续 3 次失败写 `/data/alerts.log` 并发邮件 |
| 备份 | 每日 `gcloud compute disks snapshot` 保留 7 份；`/data/exports` 每周同步到 GCS |
| 升级 | `git pull && docker compose build && docker compose up -d`；保留上一镜像 tag 便于回滚 |

### P5 安全加固（持续）

- `API_AUTH_TOKEN` 轮换（季度）；泄露即吊销重建
- 关闭 `ALLOW_LOCAL_PATHS`（容器内禁止读宿主路径）
- Cloud Armor 或 Caddy 层按 IP 限速（如 60 req/min）
- 上传大小与图片格式强校验（已有 `max_upload_mb`）
- 仅暴露 80/443；SSH 仅 IAP（`gcloud compute ssh --tunnel-through-iap`）

---

## 3. 验收清单（可执行，逐条打勾）

| # | 验收 | 命令/方式 | 通过标准 |
|---|---|---|---|
| 1 | 冷启动 | 重启 VM 后等 60 s | `curl /healthz` 返回 200 |
| 2 | MCP 握手 | MCP 客户端连接 | `tools/list` 列出全部工具 |
| 3 | 端到端作业 | 调 `digitize` → 轮询 → `export` | 返回 `design.pes` 且头 8 字节 `#PES0090`（有模板）/ `#PES0060`（无模板） |
| 4 | 对象层 | 下载后本地 `pes_objects.py design.pes` | 对象数 > 0，含 density/angle 字段 |
| 5 | 鉴权 | 无 token 调 `/mcp` | 401 |
| 6 | 持久化 | 重启后查历史作业 | 记录与文件仍在 |
| 7 | 备份 | 从快照新建实例 | 数据可读 |

---

## 4. 成本（asia-east1，按月）

| 项 | 规格 | 估算 |
|---|---|---|
| e2-medium | 2 vCPU / 4 GB 常开 | ≈ $25 |
| 持久磁盘 | 50 GB 标准 | ≈ $2 |
| 静态 IP（挂载中） | 1 个 | ≈ $3 |
| 出网流量 | 每份导出约 0.2–0.5 MB | 可忽略 |
| 图像 provider | 按调用计费 | 取决于用量 |

合计基础设施约 **$30/月**。

---

## 5. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 模板授权 | 无对象层 | 模板仅存私有桶，不入镜像、不进仓库 |
| provider 余额/限流 | 作业失败 | 多 provider 顺序回退（已有 gemini/openai/fal/lk888 四家配置项） |
| 单机故障 | 服务中断 | 每日快照 + 启动脚本可 10 分钟重建；关键期可临时升配 |
| 公网扫描 | CPU 被打满 | 限流 + token + 仅 443 |
| 作业积压 | 响应变慢 | `JOB_WORKERS` 提到 2–4，长任务走异步轮询（协议本身如此） |

---

## 6. 时间表

| 阶段 | 内容 | 预计 |
|---|---|---|
| P0 | 镜像 + 本地 MCP 自检 | 1 h |
| P1 | 建机、挂盘、拉模板 | 1 h |
| P2 | 域名 + TLS | 0.5 h |
| P3 | 鉴权 + 客户端接入 | 0.5 h |
| P4 | 观测 + 备份 | 1 h |
| P5 | 加固与压测 | 0.5 h |

**合计约 4.5 小时**，可分两次做完（P0–P1 / P2–P5）。

---

## 7. 之后可选的增强

- **对象顺序优化**：84 个对象按质心最近邻 + 同色聚合排序，压缩跳线
- **产物直传 GCS + 签名 URL**：VM 不再承担下载流量
- **多机**：Cloud Run 承载 MCP 层、GCE 专职批处理，用任务队列串联
- **模板合成**：用自有写入器生成属性头，彻底摆脱对 Brother 样本的依赖（当前最大外部耦合）
