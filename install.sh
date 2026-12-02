#!/usr/bin/env bash
set -euo pipefail
umask 077

repo=24kbrother/Aura-Video-MCP
project_dir=${VIDEO_INSTALL_DIR:-/root/Aura-Video-Mcp}

if (( EUID != 0 )); then
    printf '请以宿主机管理员身份运行，例如 sudo bash install.sh。\n' >&2
    exit 1
fi
if [[ $(uname -m) != x86_64 ]]; then
    printf '当前离线镜像支持 linux/amd64。\n' >&2
    exit 1
fi
for command in docker curl sha256sum; do
    command -v "$command" >/dev/null || { printf '缺少命令：%s\n' "$command" >&2; exit 1; }
done
docker compose version >/dev/null
docker info >/dev/null

mkdir -p -- "$project_dir"
cd -- "$project_dir"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

if [[ ! -f compose.yaml && ! -f compose.yml && ! -f docker-compose.yml && ! -f docker-compose.yaml ]]; then
    curl -fsSL --retry 2 "https://raw.githubusercontent.com/$repo/main/compose.yaml" -o "$tmp/compose.yaml"
    install -m 0644 "$tmp/compose.yaml" compose.yaml
fi
if [[ -L data || ( -e data && ! -d data ) ]]; then
    printf '请先检查部署目录中 ./data 的类型。\n' >&2
    exit 1
fi
if [[ ! -d data ]]; then
    project=$(docker compose config | awk '/^name: / {print $2}')
    if [[ -n $(docker volume ls -q --filter "label=com.docker.compose.project=$project" --filter 'label=com.docker.compose.volume=settings') ]]; then
        printf '发现旧命名卷。请先按仓库 docs/Docker-Compose.md 迁移数据。\n' >&2
        exit 1
    fi
fi
fresh_install=false
version=
if [[ ! -f .env ]]; then
    fresh_install=true
    release_url=$(curl -fsSL --retry 2 -o /dev/null -w '%{url_effective}' "https://github.com/$repo/releases/latest")
    release_prefix="https://github.com/$repo/releases/tag/v"
    version=${release_url#"$release_prefix"}
    if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        printf '无法识别最新正式版，请查阅 https://github.com/%s/releases。\n' "$repo" >&2
        exit 1
    fi
    image="aura-video-mcp:$version"
    lan_ip=${VIDEO_LAN_IP:-}
    if [[ -z "$lan_ip" ]] && command -v ip >/dev/null; then
        lan_ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src") {print $(i+1); exit}}' || true)
    fi
    bind_ip=127.0.0.1
    allow_http=false
    if [[ "$lan_ip" =~ ^(10\.[0-9]{1,3}|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]{1,3}\.[0-9]{1,3}$ ]]; then
        bind_ip=$lan_ip
        allow_http=true
    elif [[ -n "${VIDEO_LAN_IP:-}" ]]; then
        printf 'VIDEO_LAN_IP 必须是宿主机的私有 IPv4 地址。\n' >&2
        exit 1
    fi
    printf 'VIDEO_IMAGE=%s\nVIDEO_MCP_BIND_IP=%s\nVIDEO_WEB_BIND_IP=%s\nVIDEO_ALLOW_INSECURE_WEB=%s\n' \
        "$image" "$bind_ip" "$bind_ip" "$allow_http" > "$tmp/install.env"
else
    image=$(docker compose config --images | sort -u)
    if [[ "$image" =~ ^aura-video-mcp:([0-9]+\.[0-9]+\.[0-9]+)$ ]]; then
        version=${BASH_REMATCH[1]}
    fi
fi

if [[ -n "$version" ]] && { "$fresh_install" || ! docker image inspect "$image" >/dev/null 2>&1; }; then
    archive="aura-video-mcp-v$version-linux-amd64.tar.gz"
    release="https://github.com/$repo/releases/download/v$version"
    printf '下载并校验 %s…\n' "$archive"
    curl -fsSL --retry 2 "$release/$archive" -o "$tmp/$archive"
    curl -fsSL --retry 2 "$release/$archive.sha256" -o "$tmp/$archive.sha256"
    (cd "$tmp" && sha256sum -c "$archive.sha256")
    docker load -i "$tmp/$archive"
fi

if "$fresh_install"; then
    install -m 0600 "$tmp/install.env" .env
fi
install -d -m 0700 -o 10001 -g 10001 data
docker compose up -d --pull never --wait
web=$(docker compose port aura-video-web 8080)
mcp=$(docker compose port aura-video-mcp 8080)
printf '\n已启动。安装和数据目录：%s\n' "$PWD"
if [[ "$web" == 127.0.0.1:* || "$web" == 0.0.0.0:* ]]; then
    printf 'Web 端口：%s，请按 .env 的绑定与 HTTPS 配置访问 /setup。\n' "$web"
else
    printf 'Web 配置：http://%s/setup\n' "$web"
fi
printf 'MCP 绑定：%s，接口路径 /mcp。\n' "$mcp"
printf '首次初始化码请查看 Docker 中的 Web 容器日志，或在此目录运行 docker compose logs aura-video-web。\n'
