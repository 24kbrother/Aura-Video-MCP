# Docker Compose 安装和配置

Aura Video MCP 是 Aura Grid Pro 的配套服务。若要在 AI 管家中使用影视查询与资源搜索，请准备一套可用的 Aura Grid Pro，并确保其后端能访问本文部署的 `/mcp` 地址。Web 管理页用于配置上游服务和接入凭据。

当前发布包支持 `linux/amd64`。准备 Docker Engine、Docker Compose v2.24 或更新版本，以及两个可用的宿主机 TCP 端口。

## 下载并启动

推荐先看 [README 的一键安装](../README.md#一键安装)。默认容器名为 `video-mcp` 和 `video-web`，同一宿主机安装第二套时，分别设置 `VIDEO_CONTAINER_PREFIX`、部署目录和宿主机端口。

[README](../README.md#docker-首次安装) 提供可直接复制的完整 Compose。离线 Compose 默认只使用已载入的镜像。

在 Docker 宿主机创建部署目录。命令下载同一个版本的镜像与校验文件，以及当前维护的 Compose 配置。

```sh
mkdir -p aura-video-mcp
cd aura-video-mcp
curl -fLO https://raw.githubusercontent.com/24kbrother/Aura-Video-MCP/main/compose.yaml
curl -fLO https://github.com/24kbrother/Aura-Video-MCP/releases/download/v0.1.1/aura-video-mcp-v0.1.1-linux-amd64.tar.gz
curl -fLO https://github.com/24kbrother/Aura-Video-MCP/releases/download/v0.1.1/aura-video-mcp-v0.1.1-linux-amd64.tar.gz.sha256
sha256sum -c aura-video-mcp-v0.1.1-linux-amd64.tar.gz.sha256
docker load -i aura-video-mcp-v0.1.1-linux-amd64.tar.gz
```

示例为受控局域网的 HTTP 管理配置。把 `192.168.1.50` 替换为实际运行 Docker 的主机地址。若 Docker 运行在 LXC 中，填写 LXC 自己的局域网 IP。创建 `.env`：

```dotenv
VIDEO_IMAGE=aura-video-mcp:0.1.1
VIDEO_WEB_BIND_IP=192.168.1.50
VIDEO_WEB_PORT=8081
VIDEO_MCP_BIND_IP=192.168.1.50
VIDEO_MCP_PORT=8080
VIDEO_ALLOW_INSECURE_WEB=true
VIDEO_WEB_URL=http://192.168.1.50:8081/setup
VIDEO_PUBLIC_MCP_URL=http://192.168.1.50:8080/mcp
```

```sh
install -d -m 0700 -o 10001 -g 10001 ./data
docker compose config --images
docker compose up -d --pull never --wait
docker compose ps
```

从电脑或手机打开 `http://192.168.1.50:8081/setup`，从 Docker 面板查看 `aura-video-web` 日志中的初始化码，或执行 `docker compose logs aura-video-web`。日志不可用时，可执行 `docker compose exec -T aura-video-mcp python settings.py claim-code` 取码。创建管理员密码后配置上游服务，再将 `http://192.168.1.50:8080/mcp` 和独立令牌填入 MCP 客户端。HTTPS 管理请保持 `VIDEO_ALLOW_INSECURE_WEB=false`，参照[反向代理配置](../README.md#自定义端口与-https)。

## 端口和镜像选择

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `VIDEO_IMAGE` | `aura-video-mcp:0.1.1` | 两个服务共用的镜像 |
| `VIDEO_WEB_PORT` | `8081` | 浏览器访问管理页的宿主机端口 |
| `VIDEO_MCP_PORT` | `8080` | 客户端访问 MCP 的宿主机端口 |
| `VIDEO_WEB_BIND_IP`、`VIDEO_MCP_BIND_IP` | `0.0.0.0` | 各自绑定的宿主机接口 |

遇到端口冲突可改用 `18081` 和 `18080`，同时更新两个 URL。服务内部端口由 Compose 固定。

### 使用 GHCR 的 latest 跟随稳定版

把 `.env` 中的镜像改为：

```dotenv
VIDEO_IMAGE=ghcr.io/24kbrother/aura-video-mcp:latest
```

镜像包尚未公开时，需先用有读取权限的账户执行 `docker login ghcr.io`。之后首次启动及每次升级使用同一组命令：

```sh
docker compose pull --policy always
docker compose up -d --wait
```

`latest` 指向已发布的稳定版。正在运行的容器会在执行这组命令后使用新镜像。需要固定或者回退到此版本时，将 `VIDEO_IMAGE` 改成 `ghcr.io/24kbrother/aura-video-mcp:0.1.1`，再执行这两条命令。

如果报 `pull access denied for aura-video-mcp`，先检查 `docker compose config --images`。旧 Compose 使用的 `aura-video-mcp:setup` 是本地标签。使用上面的发行版 Compose 和离线安装步骤。若目录内已有 `docker-compose.yml`，请选择一个文件保留，或每次明确使用 `docker compose -f compose.yaml`。

如果出现 `bind source path does not exist`，或创建了 `data` 后服务变成 `unhealthy`，运行 `docker compose logs aura-video-mcp`。若提示无法写入 `/data/emby.json.setup.json.lock`，在部署目录以宿主机管理员身份运行以下命令，修复目录权限后重新启动。已有数据文件会保留。

```sh
install -d -m 0700 -o 10001 -g 10001 ./data
docker compose up -d --force-recreate --wait
```

## 更新、回退和停用 Web

更新时先载入并校验目标版本，再把 `VIDEO_IMAGE` 改为对应标签，运行 `docker compose up -d --pull never --wait`。回退时改回之前的标签。保持部署目录和 `./data`。管理员、上游配置和 MCP 令牌都保存在这里。

如果配置完成后只需要 MCP，可运行 `docker compose up -d --pull never --scale aura-video-web=0 --wait`。MCP 继续使用独立宿主机端口。

## 从旧版命名卷迁移到 data

在原部署目录操作，先保留原 Compose 文件的副本。以下命令以宿主机管理员身份运行，适用于默认的 rootful Docker。

```sh
mcp_container=$(docker compose ps -q aura-video-mcp)
volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$mcp_container")
test -n "$volume"
source_dir=$(docker volume inspect --format '{{.Mountpoint}}' "$volume")
test -f "$source_dir/emby.json.setup.json"
test ! -e ./data

docker compose stop
install -d -m 0700 -o 10001 -g 10001 ./data
cp -a "$source_dir"/. ./data/
chmod 0700 ./data
cmp "$source_dir/emby.json.setup.json" ./data/emby.json.setup.json
```

确认复制成功后，覆盖原 Compose 文件为新版，在原目录运行 `docker compose up -d --wait`。核对原管理员配置和 MCP 令牌仍可使用。保留旧卷作为回退备份。如需回退，停止服务，恢复旧 Compose 后再启动。
