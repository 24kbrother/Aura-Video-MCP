import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from mcp.server.fastmcp.exceptions import ToolError

from movie_download import MovieDownloads
from moviepilot import MoviePilot


class MovieDownloadTest(IsolatedAsyncioTestCase):
    async def test_scoped_candidate_and_default_directory(self):
        downloads = MovieDownloads(MoviePilot("http://mp.test/api/v1/mcp", "test"))
        writes = []
        fail = False

        def upstream(request):
            if request.url.path.endswith("/tools/call"):
                return httpx.Response(200, json={"success": True, "result": [
                    {"title": "星际穿越", "year": 2014, "type": "movie", "tmdb_id": 157336},
                ]})
            if "/search/media/" in request.url.path:
                return httpx.Response(200, json={"success": True, "data": [{
                    "media_info_is_target": True,
                    "media_info": {"type": "电影", "tmdb_id": 157336},
                    "torrent_info": {"title": "Interstellar IMAX", "enclosure": "private-torrent-link"},
                }]})
            self.assertTrue(request.url.path.endswith("/download/add"))
            writes.append(json.loads(request.content))
            return httpx.Response(503 if fail else 200, json={"success": True, "data": {"download_id": "test-id"}})

        with patch.object(downloads, "_client", side_effect=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(upstream)
        )):
            candidate, = await downloads.prepare("session-a", "星际穿越", 2014)
            self.assertNotIn("private-torrent-link", candidate.model_dump_json())
            with self.assertRaisesRegex(ToolError, "CANDIDATE_UNAVAILABLE"):
                await downloads.submit("session-b", candidate.candidate_id)
            self.assertEqual(await downloads.submit("session-a", candidate.candidate_id), "test-id")
            self.assertEqual(await downloads.submit("session-a", candidate.candidate_id), "test-id")
            self.assertEqual(len(writes), 1)
            self.assertEqual(set(writes[0]), {"torrent_in", "tmdbid"})
            other, = await downloads.prepare("session-a", "星际穿越")
            fail = True
            for _ in range(2):
                with self.assertRaisesRegex(ToolError, "STATUS_UNCONFIRMED"):
                    await downloads.submit("session-a", other.candidate_id)
            self.assertEqual(len(writes), 2)

    async def test_active_queue_projects_only_unfinished_movies(self):
        downloads = MovieDownloads(MoviePilot("http://mp.test/api/v1/mcp", "test"))
        responses = [[
            {"media": {"type": "电影", "title": "星际穿越"}, "state": "paused", "progress": 3.3,
             "hash": "private-hash", "save_path": "/private/path", "username": "private-user"},
            {"media": {"type": "movie", "title": "等待中"}, "state": "queued", "progress": 0},
            {"media": {"type": "电影", "title": "完成"}, "state": "paused", "progress": 100},
            {"media": {"type": "电视剧", "title": "剧集"}, "state": "downloading", "progress": 10},
        ], {"message": "unexpected envelope"}]

        def upstream(request):
            self.assertEqual((request.method, request.url.path), ("GET", "/api/v1/download/"))
            return httpx.Response(200, json=responses.pop(0))

        with patch.object(downloads, "_client", side_effect=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(upstream)
        )):
            queue = await downloads.list_active()
            self.assertEqual(queue.model_dump(), {"items": [
                {"title": "星际穿越", "state": "paused", "progress": 3.3},
                {"title": "等待中", "state": "queued", "progress": 0},
            ], "total": 2})
            with self.assertRaisesRegex(ToolError, "MOVIE_DOWNLOAD_QUEUE_UNAVAILABLE"):
                await downloads.list_active()
