"""Configure and start Aura Video MCP on a Docker host."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent


def main() -> None:
    subprocess.run(["docker", "compose", "version"], cwd=ROOT, check=True)
    data = ROOT / "data"
    if not data.exists():
        project = subprocess.check_output(["docker", "compose", "config", "--format", "json"], cwd=ROOT, text=True)
        volumes = subprocess.check_output([
            "docker", "volume", "ls", "-q", "--filter",
            f'label=com.docker.compose.project={json.loads(project)["name"]}', "--filter",
            "label=com.docker.compose.volume=settings",
        ], cwd=ROOT, text=True)
        if volumes.strip():
            raise SystemExit("发现旧版 settings 数据卷，请先按 docs/Docker-Compose.md 迁移到 ./data。")
        if os.geteuid() != 0:
            raise SystemExit("请在项目目录以宿主机管理员身份运行：install -d -m 0700 -o 10001 -g 10001 ./data")
        data.mkdir(mode=0o700)
        os.chown(data, 10001, 10001)
    images = subprocess.check_output(["docker", "compose", "config", "--images"], cwd=ROOT, text=True)
    if any(image.startswith("ghcr.io/") for image in images.splitlines()):
        subprocess.run(["docker", "compose", "pull", "--policy", "always"], cwd=ROOT, check=True)
    subprocess.run(["docker", "compose", "up", "-d", "--pull", "never", "--wait"], cwd=ROOT, check=True)
    for service, suffix, label in (
        ("aura-video-web", "setup", "Web 管理"),
        ("aura-video-mcp", "mcp", "MCP 接口"),
    ):
        binding = subprocess.check_output(
            ["docker", "compose", "port", service, "8080"], cwd=ROOT, text=True
        ).strip()
        host, port = binding.rsplit(":", 1)
        print(f"{label}发布于 {binding}，路径 /{suffix}。")
        if host == "0.0.0.0":
            print(f"局域网使用 Docker 宿主机的地址和端口 {port}。")
    print("Web 登录使用 HTTPS；可信局域网可显式设置 VIDEO_ALLOW_INSECURE_WEB=true。")
    print("读取一次性初始化码：docker compose exec -T aura-video-mcp python settings.py claim-code")


if __name__ == "__main__":
    main()
