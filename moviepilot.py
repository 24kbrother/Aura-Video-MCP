import re
import unicodedata
import json
from urllib.parse import urlsplit

import httpx
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field, ValidationError


class Resource(BaseModel):
    title: str = Field(max_length=300)
    site: str | None = Field(default=None, max_length=120)
    size_bytes: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    seeders: int | None = Field(default=None, ge=0)


class Resources(BaseModel):
    items: list[Resource]


def movie_lookup_title(title: str) -> str:
    return re.sub(r"(?<=[\u4e00-\u9fff])([一二三四五六七八九])(?=$|[\s:：·-])",
                  lambda m: str("一二三四五六七八九".index(m.group(1)) + 1),
                  unicodedata.normalize("NFKC", title).strip())


def normalize_movie_title(title: str) -> str:
    return re.sub(r"[^\w]", "", movie_lookup_title(title).casefold()).replace("_", "")


class MoviePilot:
    def __init__(self, endpoint: str, token: str):
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.query or parsed.fragment
                or not parsed.path.rstrip("/").endswith("/api/v1/mcp")):
            raise ValueError("MOVIEPILOT_MCP_URL must point to /api/v1/mcp")
        self.mcp_url = endpoint.rstrip("/")
        self.api_url = self.mcp_url.removesuffix("/mcp")
        self.token = token

    async def search(self, keyword: str, limit: int, year: int | None = None) -> Resources:
        try:
            async with httpx.AsyncClient(
                timeout=8, trust_env=False, headers={"X-API-KEY": self.token},
            ) as client:
                if year is not None:
                    match = await self._identify_movie(client, keyword, year)
                    rows = await self._search_rows(client, f"/search/media/tmdb:{match}", {"mtype": "movie"}) if match else []
                else:
                    rows = await self._search_rows(
                        client, "/search/title", {"keyword": keyword, "mtype": "movie", "page": 1},
                    )
                    if not rows and not keyword.isascii():
                        match = await self._identify_movie(client, keyword)
                        if match:
                            rows = await self._search_rows(client, f"/search/media/tmdb:{match}", {"mtype": "movie"})
            items = []
            for row in rows[:limit]:
                torrent = row["torrent_info"]
                items.append(Resource(
                    title=torrent["title"][:300],
                    site=torrent.get("site_name"),
                    size_bytes=torrent.get("size"),
                    seeders=torrent.get("seeders"),
                ))
            return Resources(items=items)
        except httpx.TimeoutException:
            raise ToolError("MOVIEPILOT_TIMEOUT") from None
        except httpx.HTTPStatusError as error:
            if error.response.status_code in {401, 403}:
                raise ToolError("MOVIEPILOT_AUTH_FAILED") from None
            raise ToolError("MOVIEPILOT_UNAVAILABLE") from None
        except (httpx.RequestError, ValidationError, ValueError, TypeError, KeyError, AttributeError):
            raise ToolError("MOVIEPILOT_UNAVAILABLE") from None


    async def _search_rows(self, client: httpx.AsyncClient, path: str, params: dict) -> list:
        response = await client.get(self.api_url + path, params=params)
        response.raise_for_status()
        result = response.json()
        if result.get("success") is False:
            if result.get("message") == "未搜索到任何资源" and not result.get("data"):
                return []
            raise ToolError("MOVIEPILOT_SEARCH_FAILED")
        if result.get("success") is not True or not isinstance(result.get("data"), list):
            raise ValueError
        return result["data"]

    async def _identify_movie(self, client: httpx.AsyncClient, keyword: str, year: int | None = None) -> int | None:
        identity = await self.identify_movie(client, keyword, year)
        return identity[0] if identity else None

    async def identify_movie(self, client: httpx.AsyncClient, keyword: str, year: int | None = None) -> tuple[int, str] | None:
        response = await client.post(self.mcp_url + "/tools/call", json={
            "tool_name": "search_media",
            "arguments": {"title": movie_lookup_title(keyword), "media_type": "movie", **({"year": str(year)} if year else {})},
        })
        response.raise_for_status()
        data = response.json()
        if data.get("success") is not True:
            raise ToolError("MOVIEPILOT_IDENTIFICATION_FAILED")
        rows = data["result"]
        if isinstance(rows, str):
            rows = json.loads(rows)
        if not isinstance(rows, list):
            raise ValueError
        key = normalize_movie_title(keyword)
        if not key:
            return None
        movies = [row for row in rows if isinstance(row, dict) and row.get("type") == "movie"
                  and (year is None or str(row.get("year")) == str(year))]
        matches = [row for row in movies if any(
            normalize_movie_title(str(row.get(field) or "")) == key for field in ("title", "en_title")
        )]
        if not matches and re.search(r"[0-9]$", key):
            # Accept a short sequel title only at an explicit subtitle boundary.
            matches = [row for row in movies if any(
                normalize_movie_title(re.split(r"[:：·]", str(row.get(field) or ""), maxsplit=1)[0]) == key
                for field in ("title", "en_title")
            )]
        identities = {}
        for row in matches:
            media_id = str(row.get("tmdb_id"))
            title = row.get("title") or row.get("en_title")
            if media_id.isascii() and media_id.isdigit() and int(media_id) > 0 and isinstance(title, str) and title.strip():
                identities[int(media_id)] = title.strip()
        return next(iter(identities.items())) if len(identities) == 1 else None
