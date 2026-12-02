"""MoviePilot download preparation and submission for a trusted AG caller."""
import asyncio
import json
from dataclasses import dataclass
from math import isfinite
from typing import Literal
from urllib.parse import quote
from secrets import token_urlsafe
from time import monotonic

import httpx
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel

from moviepilot import MoviePilot, Resource


class ActiveMovieDownload(BaseModel):
    title: str
    state: Literal["downloading", "paused", "queued", "checking", "stalled", "unknown"]
    progress: float | None


class ActiveMovieDownloads(BaseModel):
    items: list[ActiveMovieDownload]
    total: int


class DownloadCandidate(Resource):
    candidate_id: str
    movie_title: str


@dataclass
class _Candidate:
    scope: str
    expires_at: float
    tmdb_id: int
    torrent: dict
    state: str = "ready"
    download_id: str | None = None


class MovieDownloads:
    """Keep private torrent payloads in memory and submit a selection at most once."""

    def __init__(self, moviepilot: MoviePilot):
        self.moviepilot = moviepilot
        self._candidates: dict[str, _Candidate] = {}

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=8, trust_env=False, headers={"X-API-KEY": self.moviepilot.token}
        )

    async def prepare(self, scope: str, title: str, year: int | None = None) -> list[DownloadCandidate]:
        """Resolve a unique movie, then retain only resources explicitly matched to it."""
        try:
            async with self._client() as client:
                identity = await self.moviepilot.identify_movie(client, title, year)
                if not identity:
                    raise ToolError("MOVIE_IDENTITY_REQUIRED")
                media_id, movie_title = identity
                rows = await self.moviepilot._search_rows(
                    client, f"/search/media/tmdb:{media_id}", {"mtype": "movie"},
                )
        except httpx.HTTPError:
            raise ToolError("MOVIEPILOT_UNAVAILABLE") from None
        except (KeyError, TypeError, AttributeError, ValueError):
            raise ToolError("MOVIEPILOT_UNAVAILABLE") from None

        now = monotonic()
        self._candidates = {key: value for key, value in self._candidates.items() if value.expires_at > now}
        result = []
        for row in rows:
            if not isinstance(row, dict) or row.get("media_info_is_target") is not True:
                continue
            media = row.get("media_info") or {}
            torrent = row.get("torrent_info") or {}
            if (str(media.get("tmdb_id")) != str(media_id) or media.get("type") not in {"movie", "电影"}
                    or not torrent.get("enclosure") or not isinstance(torrent.get("title"), str)):
                continue
            if len(self._candidates) >= 200:
                raise ToolError("MOVIE_DOWNLOAD_CANDIDATE_LIMIT")
            key = token_urlsafe(24)
            candidate = DownloadCandidate(
                candidate_id=key, movie_title=movie_title[:120], title=torrent["title"][:300], site=torrent.get("site_name"),
                size_bytes=torrent.get("size"), seeders=torrent.get("seeders"),
            )
            self._candidates[key] = _Candidate(scope, now + 600, media_id, torrent)
            result.append(candidate)
            if len(result) >= 5:
                break
        return result

    def movie_id(self, scope: str, candidate_id: str) -> int:
        candidate = self._candidates.get(candidate_id)
        if not candidate or candidate.scope != scope:
            raise ToolError("MOVIE_DOWNLOAD_CANDIDATE_UNAVAILABLE")
        return candidate.tmdb_id

    async def submit(self, scope: str, candidate_id: str) -> str:
        """Submit the exact candidate with MoviePilot's configured downloader and directory."""
        candidate = self._candidates.get(candidate_id)
        if not candidate or candidate.scope != scope or candidate.expires_at <= monotonic():
            raise ToolError("MOVIE_DOWNLOAD_CANDIDATE_UNAVAILABLE")
        if candidate.download_id:
            return candidate.download_id
        if candidate.state != "ready":
            raise ToolError("MOVIE_DOWNLOAD_STATUS_UNCONFIRMED")

        candidate.state = "submitting"
        try:
            async with self._client() as client:
                response = await client.post(self.moviepilot.api_url + "/download/add", json={
                    "torrent_in": candidate.torrent,
                    "tmdbid": candidate.tmdb_id,
                })
                response.raise_for_status()
            body = response.json()
            data = body.get("data")
            download_id = data.get("download_id") if isinstance(data, dict) else None
            if body.get("success") is True and isinstance(download_id, str) and download_id:
                candidate.download_id = download_id
                return download_id
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
        raise ToolError("MOVIE_DOWNLOAD_STATUS_UNCONFIRMED")


    async def list_active(self) -> ActiveMovieDownloads:
        """Read the downloader queue and project only movie titles and status."""
        try:
            async with self._client() as client:
                response = await client.get(self.moviepilot.api_url + "/download/")
                response.raise_for_status()
                rows = response.json()
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError
        except (httpx.HTTPError, ValueError):
            raise ToolError("MOVIE_DOWNLOAD_QUEUE_UNAVAILABLE") from None

        items = []
        for row in rows:
            media = row.get("media")
            if not isinstance(media, dict) or media.get("type") not in ("movie", "电影"):
                continue
            progress = row.get("progress")
            if type(progress) not in (int, float) or not 0 <= progress <= 100:
                progress = None
            state = str(row.get("state")).lower()
            if progress == 100 or state in {"completed", "seeding"}:
                continue
            if state == "stopped":
                state = "paused"
            if state not in {"downloading", "paused", "queued", "checking", "stalled"}:
                state = "unknown"
            title = media.get("title") or row.get("name")
            title = " ".join(title.split())[:120] if isinstance(title, str) else ""
            items.append(ActiveMovieDownload(title=title or "未识别片名", state=state, progress=progress))
        return ActiveMovieDownloads(items=items[:20], total=len(items))

    async def status(self, download_id: str, tmdb_id: int, title: str, emby: dict) -> dict:
        async with self._client() as client:
            task, transfer, visible = await asyncio.gather(
                self._task(client, download_id),
                self._transfer(client, download_id, title),
                self._visible(emby, tmdb_id),
            )
        progress = task.get("progress") if task else None
        exact_complete = progress == 100
        if isinstance(progress, str) and progress.endswith("%"):
            try:
                progress = float(progress[:-1])
            except ValueError:
                progress = None
        if (type(progress) not in (int, float) or not isfinite(progress) or not 0 <= progress <= 100):
            progress = None
        elif not exact_complete and progress == 100:
            progress = None
        if task and (exact_complete or str(task.get("state")).lower() in {"seeding", "completed"}):
            download = "complete"
        elif task and str(task.get("state")).lower() in {"paused", "stopped"}:
            download = "paused"
        elif task and str(task.get("state")).lower() in {"downloading", "stalled", "queued", "checking"}:
            download = "downloading"
        else:
            download = "unknown"
        return {"download": download, "progress": progress, "transfer": transfer, "emby": visible}

    async def _task(self, client: httpx.AsyncClient, download_id: str) -> dict | None:
        try:
            response = await client.get(self.moviepilot.api_url + "/download/")
            response.raise_for_status()
            rows = response.json()
            current = self._match_task(rows, download_id)
            if current is not None:
                return current
            response = await client.post(self.moviepilot.mcp_url + "/tools/call", json={
                "tool_name": "query_download_tasks", "arguments": {"hash": download_id},
            })
            response.raise_for_status()
            body = response.json()
            if body.get("success") is not True:
                return None
            rows = body.get("result")
            if isinstance(rows, str):
                start = rows.find("\n[")
                rows = json.JSONDecoder().raw_decode(rows[start + 1:])[0] if start >= 0 else json.loads(rows)
            return self._match_task(rows, download_id)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return None

    @staticmethod
    def _match_task(rows, download_id: str) -> dict | None:
        if not isinstance(rows, list):
            return None
        matches = [row for row in rows if isinstance(row, dict) and row.get("hash") == download_id]
        return matches[0] if len(matches) == 1 else None

    async def _transfer(self, client: httpx.AsyncClient, download_id: str, title: str) -> str:
        try:
            response = await client.get(self.moviepilot.api_url + "/history/transfer",
                                        params={"title": title, "count": 50})
            response.raise_for_status()
            body = response.json()
            if body.get("success") is True:
                data = body["data"]
                for row in data["list"]:
                    if row.get("download_hash") == download_id and row.get("status") is True:
                        return "complete"
                if any(row.get("download_hash") == download_id and row.get("status") is False
                       for row in data["list"]):
                    return "failed"
                if data["total"] == len(data["list"]):
                    return "pending"
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            pass
        return "unknown"

    @staticmethod
    async def _visible(settings: dict, tmdb_id: int) -> str:
        from setup_ui import emby_base

        try:
            base = emby_base(settings["url"])
            user = quote(settings["user"], safe="")
            token = settings["token"]
            if not user or not token:
                return "unknown"
            async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                response = await client.get(f"{base}/Users/{user}/Items", headers={"X-Emby-Token": token},
                    params={"IncludeItemTypes": "Movie", "Recursive": "true", "Fields": "ProviderIds",
                            "AnyProviderIdEquals": f"tmdb.{tmdb_id}", "Limit": 10})
                response.raise_for_status()
            rows = response.json()["Items"]
            if not isinstance(rows, list):
                return "unknown"
            if any(any(key.lower() == "tmdb" and str(value) == str(tmdb_id)
                       for key, value in (row.get("ProviderIds") or {}).items()) for row in rows):
                return "visible"
            return "unknown" if rows else "absent"
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            return "unknown"
