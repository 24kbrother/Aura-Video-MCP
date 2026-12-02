import time
import html
import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse

from moviepilot import MoviePilot
from settings import SESSION_AGE


PAGE = Path(__file__).with_name("setup.html")
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


def valid_url(value: str) -> str:
    value = value.strip().rstrip("/")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError("请输入有效的 HTTP(S) 地址。") from None
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or "?" in value or "#" in value or "\\" in value or any(c.isspace() for c in value)
            or port == 0):
        raise ValueError("请输入有效的 HTTP(S) 地址，地址中请勿包含凭据或查询参数。")
    return value


def emby_base(value: str) -> str:
    value = valid_url(value)
    return value if urlsplit(value).path.endswith("/emby") else value + "/emby"


def setup_hint(enabled, with_setup=True):
    web_url = os.getenv("VIDEO_WEB_URL", "").strip()
    link = "./setup" if enabled and with_setup else ""
    if enabled and not with_setup and web_url:
        try:
            link = valid_url(web_url)
        except ValueError:
            pass
    detail = '<p>请在部署时设置的 Web 管理端口打开 /setup，登录后复制 MCP 地址与访问令牌。</p>'
    if link:
        detail = f'<p><a href="{html.escape(link, quote=True)}">打开影视 MCP 配置页</a>，登录后复制 MCP 地址与访问令牌。</p>'
    elif not enabled:
        detail = '<p>请向部署管理员获取 MCP 地址与访问令牌。</p>'
    return HTMLResponse(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>影视 MCP 接入</title>'
        '<main><h1>影视 MCP 接入</h1><p>此地址供 AG Pro 的 MCP 客户端使用。</p>'
        + detail + '</main></html>', headers=HEADERS,
    )


async def validate_connection(name, fields, previous):
    raw_url = str(fields.get("url", "")).strip()
    token = str(fields.get("token", "")).strip()
    if not token:
        if raw_url.rstrip("/") != previous["url"].rstrip("/"):
            raise ValueError("修改服务地址时，请重新填写该服务的 API 密钥。")
        token = previous["token"]
    if not token or not token.isascii() or any(c.isspace() or not c.isprintable() for c in token):
        raise ValueError("请输入有效的 API 密钥。")
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        if name == "moviepilot":
            url = valid_url(raw_url)
            if not urlsplit(url).path.endswith("/api/v1/mcp"):
                url += "/mcp" if urlsplit(url).path.endswith("/api/v1") else "/api/v1/mcp"
            upstream = MoviePilot(url, token)
            response = await client.get(upstream.mcp_url + "/tools", headers={"X-API-KEY": token})
            response.raise_for_status()
            if not isinstance(response.json(), list):
                raise ValueError("Aura Video Manager 返回格式不正确。")
            return {"url": url, "token": token}

        base = emby_base(raw_url)
        user = str(fields.get("user", "")).strip()
        if not user:
            raise ValueError("请输入 Emby 用户名或用户 ID。")
        headers = {"X-Emby-Token": token}
        try:
            UUID(user)
        except ValueError:
            users = await client.get(f"{base}/Users", headers=headers)
            if users.status_code in {401, 403}:
                raise ValueError("此密钥无法按用户名查找用户，请填写 Emby 用户 ID。") from None
            users.raise_for_status()
            matches = [entry["Id"] for entry in users.json()
                       if entry.get("Name", "").casefold() == user.casefold()
                       or entry.get("Id") == user]
            if len(matches) != 1:
                raise ValueError("找不到唯一的 Emby 用户，请核对用户名或用户 ID。") from None
            user = matches[0]
        response = await client.get(
            f"{base}/Users/{quote(user, safe='')}/Items", headers=headers,
            params={"IncludeItemTypes": "Movie", "Recursive": "true", "Limit": 1},
        )
        response.raise_for_status()
        if not isinstance(response.json().get("Items"), list):
            raise ValueError("Emby 返回格式不正确。")
        return {"url": base, "user": user, "token": token}


def setup_route(config):
    allow_lan_http = os.getenv("VIDEO_ALLOW_INSECURE_WEB", "").lower() == "true"
    failures = []
    active = 0
    cookie = "aura_video_admin"

    def transport(request):
        secure = request.url.scheme == "https"
        return secure, secure or allow_lan_http or request.url.hostname in {"localhost", "127.0.0.1", "::1"}

    def result(payload, status=200):
        return JSONResponse(payload, status_code=status, headers=HEADERS)

    def snapshot():
        data = config.read()
        values = {}
        for name in ("emby", "moviepilot"):
            connection = config.connection(name)
            values[name] = {**{key: item for key, item in connection.items() if key != "token"},
                            "configured": all(connection.values()), "verified": name in data}
        return {**values, "public_url": data.get("public_url", config.public_url)}

    async def setup(request):
        secure, allowed = transport(request)
        if request.method == "GET":
            return HTMLResponse(PAGE.read_text().replace("__ALLOW_LAN_HTTP__", "true" if allow_lan_http else "false"),
                                headers=HEADERS)
        if not allowed:
            return result({"error": "请通过 HTTPS 或本机 SSH 隧道打开管理页。"}, 403)
        origin = request.headers.get("origin")
        scheme = "https" if secure else request.url.scheme
        if origin is not None and origin != f"{scheme}://{request.url.netloc}":
            return result({"error": "请求来源无效。"}, 403)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return result({"error": "请求格式不正确。"}, 415)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 8192:
                return result({"error": "请求过大。"}, 413)
        try:
            fields = json.loads(body)
            action = fields.get("action")
            nonlocal active
            session = request.cookies.get(cookie, "")
            if action == "session":
                data = config.read()
                return result({"claimed": bool(data.get("password")),
                               "claim_code_in_logs": bool(data.get("claim_code_in_logs")),
                               "authenticated": config.authorized(session)})
            if action in {"claim", "login"}:
                password = fields.get("password")
                code = fields.get("code")
                if not isinstance(password, str) or not 1 <= len(password) <= 256:
                    return result({"error": "请输入有效的密码。"}, 400)
                if action == "claim" and (not isinstance(code, str) or not 12 <= len(password)):
                    return result({"error": "请输入初始化码和至少 12 个字符的密码。"}, 400)
                now = time.monotonic()
                failures[:] = [stamp for stamp in failures if now - stamp < 60]
                if len(failures) + active >= 5:
                    return result({"error": "尝试次数过多，请一分钟后重试。"}, 429)
                active += 1
                try:
                    token = await (run_in_threadpool(config.claim, code, password) if action == "claim"
                                   else run_in_threadpool(config.login, password))
                finally:
                    active -= 1
                if not token:
                    failures.append(now)
                    return result({"error": "初始化码或密码有误，或初始化码已失效。"}, 401)
                failures.clear()
                response = result(snapshot())
                response.set_cookie(cookie, token, max_age=SESSION_AGE, httponly=True, secure=secure,
                                    samesite="strict", path="/")
                return response
            if not config.authorized(session):
                return result({"error": "请先登录管理员账户。"}, 403)
            if action == "logout":
                config.logout(session)
                response = result({"authenticated": False})
                response.delete_cookie(cookie, path="/", secure=secure, httponly=True, samesite="strict")
                return response
            if action == "status":
                return result(snapshot())
            if action == "token":
                return result({"token": config.token})
            if action == "address":
                address = valid_url(str(fields.get("url", "")))
                if not urlsplit(address).path.endswith("/mcp"):
                    raise ValueError("请输入完整的 MCP 地址，路径须以 /mcp 结尾。")
                config.update("public_url", address)
                return result({"public_url": address})
            name = fields.get("service")
            if action not in ("test", "save") or name not in ("emby", "moviepilot"):
                return result({"error": "未知的操作。"}, 400)
            connection = await validate_connection(name, fields, config.connection(name))
            if action == "save":
                config.update(name, connection)
            return result(snapshot())
        except httpx.HTTPStatusError as error:
            return result({"error": f"服务验证失败（HTTP {error.response.status_code}）。请核对地址和密钥权限。"}, 422)
        except httpx.TimeoutException:
            return result({"error": "连接超时，请检查 Docker 主机到该服务的网络。"}, 422)
        except (httpx.RequestError, AttributeError, KeyError, TypeError):
            return result({"error": "验证失败，请检查地址、网络和服务返回格式。"}, 422)
        except ValueError as error:
            message = str(error) if type(error) is ValueError else "请求或服务返回格式不正确。"
            return result({"error": message}, 422)
        except OSError:
            return result({"error": "无法保存配置，请检查数据卷权限。"}, 500)

    return setup
