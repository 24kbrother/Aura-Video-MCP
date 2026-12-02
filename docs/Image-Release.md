# 镜像构建与发布指南

本指南面向维护者。用户首次部署只需使用 [README 的一键安装](../README.md#一键安装)。

## 版本约定

- Git 标签和 GitHub Release 使用 `vX.Y.Z`。
- Docker 离线镜像使用 `aura-video-mcp:X.Y.Z`。
- Release 必须提供 `aura-video-mcp-vX.Y.Z-linux-amd64.tar.gz` 和同名 `.sha256` 文件。
- 一键脚本从 GitHub 的 `releases/latest` 识别最新正式版，再按约定生成下载地址。预发行版本不要设为 Latest。现有安装的 `.env` 固定当时的版本。
- `pyproject.toml`、`uv.lock`、Compose 的离线默认镜像和手动安装示例应在发版提交中同步。维护者无需在安装脚本内改版本号或替换链接。

## 1. 准备版本

在发版提交中更新 `pyproject.toml` 的版本号，用 `uv lock` 更新锁文件，同时更新 Compose、README 中的 Compose 示例、`.env.example` 和手动安装文档。确认 README 的 Compose 与仓库文件一致。

```sh
uv run --locked python -m unittest discover -s tests -v
bash -n install.sh
git diff --check
```

提交后为候选版本创建本地标签。以下用 `0.1.2` 示范。

```sh
VERSION=0.1.2
git tag -a "v$VERSION" -m "Aura Video MCP v$VERSION"
```

## 2. 在 Debian 构建并导出

在项目的 Debian 12 x86_64 构建机上，从该标签对应的源码构建。使用独立目录，避免把本机 `.env`、数据目录或内部资料带进构建上下文。

```sh
VERSION=0.1.2
git fetch --tags
git checkout --detach "v$VERSION"

IMAGE="aura-video-mcp:$VERSION"
ARCHIVE="aura-video-mcp-v$VERSION-linux-amd64.tar.gz"

set -o pipefail
docker build --platform linux/amd64 \
  --label "org.opencontainers.image.version=$VERSION" \
  -t "$IMAGE" .
mkdir -p dist
docker save "$IMAGE" | gzip -c > "dist/$ARCHIVE"
(cd dist && sha256sum "$ARCHIVE" > "$ARCHIVE.sha256")
```

若标签尚未推送，可以先把 `git archive "v$VERSION"` 产生的源码传到构建机，在解包目录执行从 `IMAGE=...` 开始的命令。这样构建仍对应同一提交。

## 3. 验证离线安装

在测试宿主机准备独立部署目录、容器名前缀和空闲端口。校验并加载刚构建的文件，再用该版本的 Compose 启动。

```sh
VERSION=0.1.2
ARCHIVE="aura-video-mcp-v$VERSION-linux-amd64.tar.gz"
sha256sum -c "$ARCHIVE.sha256"
docker load -i "$ARCHIVE"
install -d -m 0700 -o 10001 -g 10001 ./data
VIDEO_IMAGE="aura-video-mcp:$VERSION" VIDEO_CONTAINER_PREFIX=video-release-check \
  VIDEO_MCP_BIND_IP=127.0.0.1 VIDEO_WEB_BIND_IP=127.0.0.1 \
  VIDEO_MCP_PORT=18080 VIDEO_WEB_PORT=18081 \
  docker compose -p video-release-check up -d --pull never --wait
```

验证 Web 与 MCP 都通过健康检查、首次码只打印一次、认领后可登录、重建后保存数据和令牌、关闭 Web 后 MCP 仍可发现工具。用旧版数据另做一次升级验证。

## 4. 发布

1. 测试通过后推送对应 Git 标签。用该标签新建 GitHub Release 草稿，把镜像包及 SHA-256 文件一起上传。
2. 确认两个附件都上传成功，再发布为正式版并设为 Latest。同步 `main` 上的 Compose 和手动安装文档。若新版 Compose 改变了运行契约，发布前须验证它能与当前正式镜像配合，或将依赖新版镜像的 Compose 变更随正式版一起交付。
3. 用未登录 GHCR 的测试机重跑一键安装，确认它识别新标签并从 Release 下载。手动安装用户仍可选择旧版本。
4. 如同时维护 GHCR，给同一镜像打上 `ghcr.io/24kbrother/aura-video-mcp:X.Y.Z`，先推版本标签。确认拉取后再更新 `latest`。GitHub Release 的离线安装无需 GHCR 凭据。

如需回退，用户可重新载入上一版镜像，把 `.env` 的 `VIDEO_IMAGE` 指回旧标签，再重建容器。保留原部署目录、`./data` 和 `.env`。
