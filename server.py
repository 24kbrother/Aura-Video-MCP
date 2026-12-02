import hmac
import logging
import os
from typing import Annotated, Literal
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from starlette.applications import Starlette
from starlette._utils import get_route_path
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

from movie_download import ActiveMovieDownloads, DownloadCandidate, MovieDownloads
from moviepilot import MoviePilot, Resources
from settings import Settings
from setup_ui import emby_base, setup_route, setup_hint, valid_url


class Movie(BaseModel):
    id: str
    title: str
    year: int | None


class Movies(BaseModel):
    items: list[Movie]
    total: int | None


class EmbyItem(BaseModel):
    Id: str
    Name: str
    ProductionYear: int | None = None


class EmbyResult(BaseModel):
    Items: list[EmbyItem]
    TotalRecordCount: int | None = Field(default=None, ge=0)


class MovieDownloadStatus(BaseModel):
    download: Literal["complete", "paused", "downloading", "unknown"]
    progress: float | None
    transfer: Literal["complete", "failed", "pending", "unknown"]
    emby: Literal["visible", "absent", "unknown"]


def health(_request):
    return JSONResponse({"status": "ok"})


def create_web_app():
    config = Settings()
    if config.enabled and os.getenv("VIDEO_LOG_SETUP_CODE", "").lower() == "true":
        code = config.take_startup_code()
        if code:
            web_url = os.getenv("VIDEO_WEB_URL", "").strip()
            print("Aura Video MCP 首次认领：打开 Web 管理端口的 /setup。", flush=True)
            if web_url:
                try:
                    print(f"管理入口：{valid_url(web_url)}", flush=True)
                except ValueError:
                    pass
            print(f"一次性初始化码：{code}", flush=True)
    routes = [Route("/healthz", health)]
    if config.enabled:
        routes.extend([
            Route("/", lambda _: RedirectResponse("setup")),
            Route("/setup", setup_route(config), methods=["GET", "POST"]),
        ])
    return Starlette(routes=routes)


def create_mcp_app():
    return create_app(with_setup=False)


def create_app(with_setup=True):
    config = Settings()
    downloads_enabled = os.getenv("VIDEO_MOVIE_DOWNLOADS") == "true"
    download_state = None
    download_tools = {"prepare_movie_download", "submit_movie_download", "get_movie_download_status"}
    logging.getLogger("httpx").setLevel(logging.WARNING)

    class VideoMCP(FastMCP):
        async def call_tool(self, name, arguments):
            try:
                return await super().call_tool(name, arguments)
            except ToolError as error:
                message = str(error).replace("MOVIEPILOT_", "AURA_VIDEO_MANAGER_")
                if message == str(error):
                    raise
                raise ToolError(message) from None

        async def list_tools(self):
            tools = await super().list_tools()
            connected = moviepilot() is not None
            return [tool for tool in tools
                    if (tool.name not in download_tools or downloads_enabled and connected)
                    and (tool.name not in {"search_movie_resources", "list_active_movie_downloads"} or connected)]

    def moviepilot():
        settings = config.connection("moviepilot")
        if settings["url"] and settings["token"]:
            try:
                return MoviePilot(settings["url"], settings["token"])
            except ValueError:
                pass
        return None

    mcp = VideoMCP("Aura Video MCP", host="0.0.0.0", stateless_http=True, json_response=True)

    @mcp.tool()
    async def search_movies(
        query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)],
        year: Annotated[int, Field(ge=1000, le=9999)] | None = None,
        limit: Annotated[int, Field(ge=1, le=20)] = 5,
    ) -> Movies:
        """按片名和可选年份查询家庭 Emby 库当前可见的电影。"""
        try:
            settings = config.connection("emby")
            base = emby_base(settings["url"])
            user = quote(settings["user"], safe="")
            emby_token = settings["token"]
            if not user or not emby_token:
                raise ValueError
        except (ValueError, OSError, KeyError, TypeError):
            raise ToolError("EMBY_NOT_CONFIGURED") from None

        params = {
            "SearchTerm": query,
            "IncludeItemTypes": "Movie",
            "Recursive": "true",
            "Limit": limit,
            "EnableTotalRecordCount": "true",
        }
        if year is not None:
            params["Years"] = year
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                response = await client.get(
                    f"{base}/Users/{user}/Items", params=params, headers={"X-Emby-Token": emby_token}
                )
            if response.status_code in {401, 403}:
                raise ToolError("UPSTREAM_AUTH_FAILED")
            response.raise_for_status()
            result = EmbyResult.model_validate_json(response.content)
        except httpx.TimeoutException:
            raise ToolError("UPSTREAM_TIMEOUT") from None
        except (httpx.HTTPError, ValidationError):
            raise ToolError("UPSTREAM_UNAVAILABLE") from None

        return Movies(
            items=[Movie(id=item.Id, title=item.Name, year=item.ProductionYear) for item in result.Items[:limit]],
            total=result.TotalRecordCount,
        )

    @mcp.tool()
    async def search_movie_resources(
        query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)],
        limit: Annotated[int, Field(ge=1, le=10)] = 5,
        year: Annotated[int, Field(ge=1000, le=9999)] | None = None,
    ) -> Resources:
        """从 Aura Video Manager 已配置的站点搜索电影版本，返回候选摘要。"""
        client = moviepilot()
        if client is None:
            raise ToolError("MOVIEPILOT_NOT_CONFIGURED")
        return await client.search(query, limit, year)

    @mcp.tool()
    async def list_active_movie_downloads() -> ActiveMovieDownloads:
        """只读查询 Aura Video Manager 当前可见的电影下载队列，供 AG 管理员使用。"""
        client = moviepilot()
        if client is None:
            raise ToolError("MOVIEPILOT_NOT_CONFIGURED")
        return await MovieDownloads(client).list_active()

    def downloads() -> MovieDownloads:
        nonlocal download_state
        client = moviepilot()
        if not downloads_enabled or client is None:
            raise ToolError("MOVIE_DOWNLOAD_UNAVAILABLE")
        if (download_state is None or download_state.moviepilot.api_url != client.api_url
                or download_state.moviepilot.token != client.token):
            download_state = MovieDownloads(client)
        return download_state

    @mcp.tool()
    async def prepare_movie_download(
        scope: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")],
        query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)],
        year: Annotated[int, Field(ge=1000, le=9999)] | None = None,
    ) -> dict[str, list[DownloadCandidate]]:
        """准备已确认电影的候选版本，由受信任的 AG 后端绑定会话。"""
        return {"items": await downloads().prepare(scope, query, year)}

    @mcp.tool()
    async def submit_movie_download(
        scope: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")],
        candidate_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{32}$")],
    ) -> dict[str, str | int]:
        """提交 AG 后端已授权且已明确选择的电影候选。"""
        service = downloads()
        tmdb_id = service.movie_id(scope, candidate_id)
        return {"download_id": await service.submit(scope, candidate_id), "tmdb_id": tmdb_id}

    @mcp.tool()
    async def get_movie_download_status(
        download_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")],
        tmdb_id: Annotated[int, Field(gt=0)],
        title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)],
    ) -> MovieDownloadStatus:
        """按可信 AG 提交回执只读核实下载、整理和 Emby 状态。"""
        try:
            emby = config.connection("emby")
        except (OSError, ValueError):
            emby = {}
        return MovieDownloadStatus.model_validate(await downloads().status(download_id, tmdb_id, title, emby))

    app = mcp.streamable_http_app()
    app.router.routes.insert(0, Route("/healthz", health))
    if with_setup and config.enabled:
        app.router.routes.insert(0, Route("/setup", setup_route(config), methods=["GET", "POST"]))

    async def authenticated_app(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            path = get_route_path(scope)
            if path == "/healthz" or (with_setup and config.enabled and path == "/setup"):
                await app(scope, receive, send)
                return
            if not with_setup and path != "/mcp":
                await JSONResponse({"error": "NOT_FOUND"}, status_code=404)(scope, receive, send)
                return
            if (path == "/mcp" and scope["method"] == "GET"
                    and b"text/html" in headers.get(b"accept", b"")):
                await setup_hint(config.enabled, with_setup)(scope, receive, send)
                return
            origin = headers.get(b"origin", b"")
            if origin:
                await JSONResponse({"error": "FORBIDDEN"}, status_code=403)(scope, receive, send)
                return
            if not hmac.compare_digest(headers.get(b"authorization", b""), b"Bearer " + config.token.encode()):
                await JSONResponse(
                    {"error": "UNAUTHORIZED"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )(scope, receive, send)
                return
        await app(scope, receive, send)

    return authenticated_app
