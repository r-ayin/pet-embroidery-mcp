# 本机运行 + 谷歌云出口：公网 MCP 使用手册

一句话：服务跑在这台 WSL 机器上（127.0.0.1:8100），通过 frp 隧道 + Caddy 借用
谷歌云主机 `pc-relay`（34.3.98.2）的公网 IP 与证书，对外暴露为
`https://emb.34-3-98-2.sslip.io/mcp`。

## 链路

```text
MCP 客户端
   │ HTTPS 443
   ▼
pc-relay (34.3.98.2) Caddy          emb.34-3-98-2.sslip.io 自动证书
   │ reverse_proxy → 127.0.0.1:8082
   ▼
frps (VM) ──► frpc (本机) 隧道
   │
   ▼
uvicorn 127.0.0.1:8100             pet-embroidery-mcp
```

云主机只做转发，不跑业务、不存数据；模板、数据、模型密钥全部留在本机。

## 本机组件（均已 systemd 托管）

| 单元 | 作用 | 状态命令 |
|---|---|---|
| `pet-embroidery.service` | 跑 uvicorn（127.0.0.1:8100） | `systemctl status pet-embroidery` |
| `frpc-emb.service` | 反向隧道，VM:8082 → 本机:8100 | `systemctl status frpc-emb` |

配置文件：

| 文件 | 内容 |
|---|---|
| `/root/dsh coding/pet-embroidery-mcp/.env.public` | 运行环境（token、模板路径、provider 密钥、PUBLIC_BASE_URL） |
| `/root/pc-relay-dsh/frpc-emb.toml` | 隧道配置（frps token 单独一份，勿与 dsh 隧道混用） |

## 云主机侧改动（只此两处）

1. `/etc/caddy/Caddyfile` 追加站点块（原文件已备份为 `Caddyfile.bak-*`）：

```caddyfile
emb.34-3-98-2.sslip.io {
    encode zstd gzip
    handle {
        reverse_proxy 127.0.0.1:8082 {
            flush_interval -1
        }
    }
}
```

`flush_interval -1` 是给 MCP 的 SSE 流用的，去掉会变成缓冲响应。

2. frps 的 `allowPorts = 8080..8082` 已有 8082，无需改动；`proxyBindAddr = 127.0.0.1`
   保证 8082 只监听回环，公网打不进来，只能由 Caddy 转发。

## 客户端接入

令牌在 `.env.public` 的 `API_AUTH_TOKEN` 字段（48 位十六进制）：

```bash
grep '^API_AUTH_TOKEN=' "/root/dsh coding/pet-embroidery-mcp/.env.public" | cut -d= -f2
```

MCP 配置（Claude Desktop / Cursor / 自研客户端通用）：

```json
{
  "mcpServers": {
    "pet-embroidery": {
      "type": "http",
      "url": "https://emb.34-3-98-2.sslip.io/mcp",
      "headers": { "Authorization": "Bearer <从上面命令取到的 48 位令牌>" }
    }
  }
}
```

可用工具（9 个）：

```text
list_style_presets_and_options   create_upload_session      start_embroidery_project
revise_embroidery_project        get_job_status             list_project_revisions
export_embroidery_bundle         get_embroidery_setup_guide preview_embroidery_prompt
```

## 日常操作

```bash
# 看状态
systemctl status pet-embroidery frpc-emb --no-pager

# 重启服务（改了代码/配置后）
sudo systemctl restart pet-embroidery

# 重启隧道（改 v9 模板或网络抖动后）
sudo systemctl restart frpc-emb

# 看日志
journalctl -u pet-embroidery -f
tail -f /root/pc-relay-dsh/frpc-emb.log

# 换令牌
sed -i "s/^API_AUTH_TOKEN=.*/API_AUTH_TOKEN=$(openssl rand -hex 24)/" \
  "/root/dsh coding/pet-embroidery-mcp/.env.public"
sudo systemctl restart pet-embroidery
```

## 验证脚本

```bash
# 1. 本机健康
curl -s http://127.0.0.1:8100/health | head -c 200

# 2. 公网健康（不需要令牌）
curl -s https://emb.34-3-98-2.sslip.io/health | head -c 200

# 3. MCP 握手（需要令牌，脚本见 /tmp/mcp_test.py）
python3 /tmp/mcp_test.py
```

## 已知边界

| 项 | 说明 |
|---|---|
| 可用性依赖本机 | Windows 休眠 / WSL 关闭 → 公网 502。云端只做转发，没有兜底副本 |
| 模板依赖本机 Windows 盘 | `V9_*` 指向 `/mnt/e/PE-DESIGN-CN/...`，E 盘卸载则降级为纯针迹输出 |
| 云主机带宽 | e2-micro 出口带宽有限，大文件导出会比本地慢 |
| 暴露面 | 仅 443 暴露，接口一律校验 Bearer；`ALLOW_LOCAL_PATHS=false` 禁止读本机路径 |
| 证书 | 由 Caddy 自动续期（sslip.io 域名解析到该 IP） |
