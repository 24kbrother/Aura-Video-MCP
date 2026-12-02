# Aura Video MCP

**Aura Video MCP 是 Aura Grid Pro AI 管家的配套影视服务。** 要在 AI 管家里查询自家影视库或搜索影视资源，需要同时部署 Aura Grid Pro 和本服务，并在 Pro 的「设置 → 管家与语音 → MCP 工具 → 影视库 MCP」中配置本服务的 `/mcp` 地址和访问令牌。

本服务单独通过 Docker 部署，管理页用于配置上游服务和接入凭据。首发支持 Emby 电影库存查询，以及可选的 MoviePilot 资源搜索。Plex、Jellyfin、飞牛影视、极影视和绿联影视可作为后续适配项。

## 一键安装

在装有 Docker 和 Compose 的 `linux/amd64` 宿主机，以 root 运行：

```sh
curl -fsSLO https://raw.githubusercontent.com/24kbrother/Aura-Video-MCP/main/install.sh
bash install.sh
```

脚本默认安装到 `/root/Aura-Video-Mcp`。首次安装自动选择 GitHub 最新正式版，下载并校验镜像、载入 Docker、创建 `./data` 并启动。默认容器名为 **`video-mcp`** 和 **`video-web`**，对外端口为 **8080** 和 **8081**。检测到私有 IPv4 后，脚本将新安装绑定到该地址，允许在受控局域网用 HTTP 配置。也可在同一条命令显式指定 `VIDEO_LAN_IP`。正式部署可关闭 HTTP 并配置 HTTPS。

启动后打开脚本输出的 Web 地址，在 Docker 面板查看 `video-web` 日志中的一次性初始化码。再次运行脚本会沿用已有 `.env` 和镜像版本。升级及回退可按安装文档手动选择版本。需要自定义安装位置时，可运行 `VIDEO_INSTALL_DIR=/目标路径 bash install.sh`。

## Docker 首次安装

下面是手动安装步骤，适用于 `linux/amd64` 和 Docker Compose v2.24 或更新版本。已有部署请继续在原目录操作，更新前查看下方的旧版数据迁移说明。

### 1. 保存完整 Compose 文件

新安装将下面内容保存为 `compose.yaml`。如果目录里已经有 `docker-compose.yml`，直接更新那个文件，保留一份 Compose。

```yaml
x-runtime: &runtime
  # 在 .env 设置 VIDEO_IMAGE 可选用 GHCR 的 latest 或固定版本。
  image: ${VIDEO_IMAGE:-aura-video-mcp:0.1.1}
  pull_policy: never
  restart: unless-stopped
  env_file:
    - path: .env
      required: false
  volumes:
    - type: bind
      source: ./data
      target: /data
      bind:
        create_host_path: false
  healthcheck:
    test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).close()"]
    interval: 10s
    timeout: 5s
    start_period: 5s

services:
  aura-video-mcp:
    <<: *runtime
    container_name: "${VIDEO_CONTAINER_PREFIX:-video}-mcp"
    ports:
      - "${VIDEO_MCP_BIND_IP:-${VIDEO_BIND_IP:-0.0.0.0}}:${VIDEO_MCP_PORT:-${VIDEO_PORT:-8080}}:8080"

  aura-video-web:
    <<: *runtime
    container_name: "${VIDEO_CONTAINER_PREFIX:-video}-web"
    environment:
      VIDEO_LOG_SETUP_CODE: "${VIDEO_LOG_SETUP_CODE:-true}"
    depends_on:
      aura-video-mcp:
        condition: service_healthy
    command: ["/app/.venv/bin/uvicorn", "server:create_web_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
    ports:
      - "${VIDEO_WEB_BIND_IP:-${VIDEO_BIND_IP:-0.0.0.0}}:${VIDEO_WEB_PORT:-8081}:8080"
```

### 2. 下载并载入镜像

在 Compose 文件所在目录运行以下命令。**离线镜像用 `docker load` 安装，这一步跳过 `docker compose pull`。**

```sh
curl -fLO https://github.com/24kbrother/Aura-Video-MCP/releases/download/v0.1.1/aura-video-mcp-v0.1.1-linux-amd64.tar.gz
curl -fLO https://github.com/24kbrother/Aura-Video-MCP/releases/download/v0.1.1/aura-video-mcp-v0.1.1-linux-amd64.tar.gz.sha256
sha256sum -c aura-video-mcp-v0.1.1-linux-amd64.tar.gz.sha256
docker load -i aura-video-mcp-v0.1.1-linux-amd64.tar.gz
```

### 3. 启动并打开管理页

新安装请在部署目录以宿主机管理员身份创建数据目录。容器以 UID/GID `10001:10001` 运行。 **请使用下面的 `install -d`，单独执行 `mkdir data` 会留下 root 所有的目录，容器将因无法写入而启动失败。**已有命名卷的部署请先按下方说明迁移，再启动。

```sh
install -d -m 0700 -o 10001 -g 10001 ./data
```

如果是在受控局域网内直接用 HTTP 管理，把下列两行加入同目录的 `.env` 文件。已有同名配置时请更新对应的行。

```dotenv
VIDEO_ALLOW_INSECURE_WEB=true
VIDEO_PUBLIC_MCP_URL=http://192.168.1.50:8080/mcp
```

将 `192.168.1.50` 替换成 Docker 宿主机的地址。如果 Docker 跑在 LXC 内，就用 LXC 自己的局域网 IP。正式部署的 HTTPS 配置见下方说明。

```sh
docker compose up -d --wait
docker compose ps
```

浏览器访问 `http://宿主机IP:8081/setup`，AG Pro 使用 `http://宿主机IP:8080/mcp`。完成以下设置即可接入。

1. 打开 Web 管理地址的 `/setup`，浏览器会自动显示首次设置页。生产环境推荐在它前面配置 HTTPS 反向代理。可信的专用局域网也可以显式设置 `VIDEO_ALLOW_INSECURE_WEB=true`，此时浏览器可直接打开 `http://Docker宿主机IP:8081/setup`。HTTP 会明文传输管理凭据，请仅在受控网络采用。
2. 在 Docker 面板查看 `aura-video-web` 容器的日志，找到「一次性初始化码」。用终端查看日志只需运行 `docker compose logs aura-video-web`。将码填入网页，为 `admin` 设置至少 12 个字符的密码。之后直接用密码登录。
3. 填写 Emby 地址、用户名或用户 ID、API 密钥，点击「验证并保存」。MoviePilot 可以稍后单独配置。
4. 在「接入 AG Pro」保存并复制 AG 后端可达的完整 MCP 地址，例如 `http://192.168.1.50:8080/mcp`，再复制 MCP 访问令牌。
5. 在 AG Pro 打开「设置 → 管家与语音 → MCP 工具 → 影视库 MCP」，填入地址与令牌，启用并保存，再点击「测试连接并发现工具」。

Compose 默认在首次启动的 Web 日志中打印一次初始化码。认领后立即失效。集中采集日志的部署可设置 `VIDEO_LOG_SETUP_CODE=false`。日志轮转或关闭提示时，点击网页里的取码说明，或执行 `docker compose exec -T aura-video-mcp python settings.py claim-code`。

忘记密码时，运行 `docker compose exec -T aura-video-mcp python settings.py reset-admin`，撤销管理员会话并签发新初始化码。AG Pro 可以继续使用现有令牌。

## 数据持久化

Compose 将项目目录下的 `./data` 挂载到 Web 和 MCP 两个容器的 `/data`。这个目录保存管理员密码哈希、MCP 访问令牌、Emby 和 MoviePilot 的配置与密钥，以及保存过的 MCP 地址。

升级或重建时保留 `./data`。换主机时复制 `./data` 和 `.env`，保留文件权限。备份应按密钥文件保管。

**从旧版命名卷升级**时，先停止两个服务，把旧 `settings` 卷复制到 `./data`，再启用新的 Compose。完整命令见 [旧版数据迁移](docs/Docker-Compose.md#从旧版命名卷迁移到-data)。

在线更新、回退和排错见 [Docker Compose 安装和配置](docs/Docker-Compose.md)。

## 自定义端口与 HTTPS

| 用途 | 默认端口 | 配置 |
| --- | --- | --- |
| Web 管理和认领 | 8081 | `VIDEO_WEB_PORT`、`VIDEO_WEB_BIND_IP` |
| AG Pro MCP 调用 | 8080 | `VIDEO_MCP_PORT`、`VIDEO_MCP_BIND_IP` |

修改端口后运行 `docker compose up -d --pull never --wait`。配置完成后，可以在宿主机删除 `aura-video-web` 的整个 `ports` 段并重新应用 Compose，也可运行 `docker compose up -d --scale aura-video-web=0 --wait` 停用 Web 服务。若通过反向代理发布了 Web，同时移除对应代理规则。MCP 继续使用自己的端口和数据目录。

同机 HTTPS 代理可将 `VIDEO_WEB_BIND_IP` 设为 `127.0.0.1`，将独立的 HTTPS 管理域名反代至 `http://127.0.0.1:8081`。代理须转发原始 Host、设置 `X-Forwarded-Proto: https`，并在应用环境变量 `FORWARDED_ALLOW_IPS` 中只配置容器实际看到的代理源 IP。需要经代理发布 MCP 时，把 MCP 域名映射到独立的 8080 端口并转发 Authorization 和 MCP 请求头。只有 AG 后端可访问的地址应填入 `VIDEO_PUBLIC_MCP_URL`。

升级旧 Compose 时，原 `VIDEO_PORT` 继续作为 MCP 端口的后备值。管理页改用 `VIDEO_WEB_PORT`。已有管理密码、MCP 令牌和上游配置随数据目录保留。环境变量或无人值守部署详见[部署与联调](docs/部署与联调.md)。

```sh
uv run --locked python -m unittest discover -s tests -v
```

维护者可参照 [镜像构建与发布指南](docs/Image-Release.md)。

本项目采用 [MIT 许可证](LICENSE)。
