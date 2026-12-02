# Aura Video MCP

Aura Video MCP 为 Aura Grid Pro 提供 Emby 电影库存查询及可选的 MoviePilot 资源搜索。Plex、Jellyfin、飞牛影视、极影视和绿联影视可作为后续适配项，首次安装只显示当前支持的服务。

## Docker 首次安装

在装有 Docker Compose v2.24 或更新版本的 Docker 主机上，从项目目录运行。示例在宿主机发布两个独立端口，可在 `.env` 修改后再启动。

```dotenv
VIDEO_IMAGE=ghcr.io/24kbrother/aura-video-mcp:0.1.0
VIDEO_WEB_PORT=8081
VIDEO_MCP_PORT=8080
VIDEO_WEB_URL=https://video-admin.example.com/setup
VIDEO_PUBLIC_MCP_URL=http://192.168.1.50:8080/mcp
```

```sh
docker compose pull
docker compose up -d --wait
```

升级时，把 `.env` 的 `VIDEO_IMAGE` 改成目标发行版，再执行上面两条命令。需要回退时改回旧版本。保留 Compose 项目名和 `settings` 数据卷，管理员、上游配置与 MCP 令牌会随卷保留。

也可从 [GitHub Releases](https://github.com/24kbrother/Aura-Video-MCP/releases) 下载离线镜像。从当前 Compose 目录执行：

```sh
docker load -i aura-video-mcp-v0.1.0-linux-amd64.tar.gz
VIDEO_IMAGE=aura-video-mcp:0.1.0 docker compose up -d --pull never --wait
```

长期离线部署可在 `.env` 保存 `VIDEO_IMAGE=aura-video-mcp:0.1.0`。从源码构建时，执行 `docker build -t aura-video-mcp:local .`，然后用 `VIDEO_IMAGE=aura-video-mcp:local docker compose up -d --pull never --wait` 启动。

1. 打开 Web 管理地址的 `/setup`，浏览器会自动显示首次设置页。生产环境推荐在它前面配置 HTTPS 反向代理。可信的专用局域网也可以显式设置 `VIDEO_ALLOW_INSECURE_WEB=true`，此时浏览器可直接打开 `http://Docker宿主机IP:8081/setup`。HTTP 会明文传输管理凭据，请仅在受控网络采用。
2. 在部署目录执行 `docker compose exec -T aura-video-mcp python settings.py claim-code`。在网页输入一次性初始化码，为 `admin` 设置至少 12 个字符的密码。初始化码在认领后立即失效。以后直接用密码登录，默认会话最长 8 小时。
3. 填写 Emby 地址、用户名或用户 ID、API 密钥，点击「验证并保存」。MoviePilot 可以稍后单独配置。
4. 在「接入 AG Pro」保存并复制 AG 后端可达的完整 MCP 地址，例如 `http://192.168.1.50:8080/mcp`，再复制 MCP 访问令牌。
5. 在 AG Pro 打开「设置 → 管家与语音 → MCP 工具 → 影视库 MCP」，填入地址与令牌，启用并保存，再点击「测试连接并发现工具」。

家庭部署可在首次启动前设置 `VIDEO_LOG_SETUP_CODE=true`，然后运行 `docker compose logs aura-video-web` 读取启动时的一次性初始化码。每个数据卷至多打印一次，重启或密码恢复时也不会重新打印。集中采集日志的部署可保持默认关闭，通过上面的 `claim-code` 命令取码。

数据卷保存管理员密码哈希、MCP 令牌和上游配置，升级或停用 Web 时应保留。忘记密码可运行 `docker compose exec -T aura-video-mcp python settings.py reset-admin`，撤销所有管理员会话并签发新初始化码。已配置的 AG Pro 可以继续使用现有令牌。

## 自定义端口与 HTTPS

| 用途 | 默认端口 | 配置 |
| --- | --- | --- |
| Web 管理和认领 | 8081 | `VIDEO_WEB_PORT`、`VIDEO_WEB_BIND_IP` |
| AG Pro MCP 调用 | 8080 | `VIDEO_MCP_PORT`、`VIDEO_MCP_BIND_IP` |

修改端口后运行 `docker compose up -d --wait`。配置完成后，可以在宿主机删除 `aura-video-web` 的整个 `ports` 段并重新应用 Compose，也可运行 `docker compose up -d --scale aura-video-web=0 --wait` 停用 Web 服务。若通过反向代理发布了 Web，同时移除对应代理规则。MCP 继续使用自己的端口和数据卷。

同机 HTTPS 代理可将 `VIDEO_WEB_BIND_IP` 设为 `127.0.0.1`，将独立的 HTTPS 管理域名反代至 `http://127.0.0.1:8081`。代理须转发原始 Host、设置 `X-Forwarded-Proto: https`，并在应用环境变量 `FORWARDED_ALLOW_IPS` 中只配置容器实际看到的代理源 IP。需要经代理发布 MCP 时，把 MCP 域名映射到独立的 8080 端口并转发 Authorization 和 MCP 请求头。只有 AG 后端可访问的地址应填入 `VIDEO_PUBLIC_MCP_URL`。

升级旧 Compose 时，原 `VIDEO_PORT` 继续作为 MCP 端口的后备值。管理页改用 `VIDEO_WEB_PORT`。已有管理密码、MCP 令牌和上游配置随数据卷保留。环境变量或无人值守部署详见[部署与联调](docs/部署与联调.md)。

```sh
uv run --locked python -m unittest discover -s tests -v
```

本项目采用 [MIT 许可证](LICENSE)。
