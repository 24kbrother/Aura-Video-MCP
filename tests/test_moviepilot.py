from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from mcp.server.fastmcp.exceptions import ToolError

from moviepilot import MoviePilot


class MoviePilotTest(IsolatedAsyncioTestCase):
    async def test_fixed_search_and_safe_output(self):
        upstream = {"success": True, "data": [{"torrent_info": {
            "title": "Movie 1080p", "site_name": "Example", "size": 123, "seeders": 2,
            "enclosure": "private link", "site_cookie": "private cookie",
        }}]}
        real_client = httpx.AsyncClient

        def handle(request):
            self.assertEqual(request.url.path, "/api/v1/search/title")
            self.assertEqual(request.headers["X-API-KEY"], "test")
            self.assertEqual(request.method, "GET")
            self.assertEqual(dict(request.url.params), {"keyword": "Movie", "mtype": "movie", "page": "1"})
            return httpx.Response(200, json=upstream)

        with patch("moviepilot.httpx.AsyncClient", side_effect=lambda **kwargs: real_client(
            transport=httpx.MockTransport(handle), **kwargs
        )):
            client = MoviePilot("http://mp.test/api/v1/mcp", "test")
            response = await client.search("Movie", 5)
            self.assertEqual(response.model_dump(), {"items": [
                {"title": "Movie 1080p", "site": "Example", "size_bytes": 123, "seeders": 2}
            ]})
            upstream = {"success": False, "message": "未搜索到任何资源"}
            self.assertEqual((await client.search("Movie", 5)).items, [])
            upstream = {"success": False, "message": "Other failure"}
            with self.assertRaisesRegex(ToolError, "MOVIEPILOT_SEARCH_FAILED"):
                await client.search("Movie", 5)

    async def test_chinese_title_falls_back_to_confirmed_movie_id(self):
        real_client = httpx.AsyncClient
        paths = []
        matches = [{"title": "星际穿越", "type": "movie", "tmdb_id": 157336},
                   {"title": "星际穿越中的科学", "type": "movie", "tmdb_id": 336592}]

        def handle(request):
            path = request.url.path
            paths.append(path)
            if path.endswith("/search/title"):
                return httpx.Response(200, json={"success": False, "message": "未搜索到任何资源"})
            if path.endswith("/tools/call"):
                return httpx.Response(200, json={"success": True, "result": matches})
            self.assertTrue(path.endswith("/search/media/tmdb:157336"))
            return httpx.Response(200, json={"success": True, "data": [
                {"torrent_info": {"title": "Interstellar 1080p"}}
            ]})

        with patch("moviepilot.httpx.AsyncClient", side_effect=lambda **kwargs: real_client(
            transport=httpx.MockTransport(handle), **kwargs
        )):
            client = MoviePilot("http://mp.test/api/v1/mcp", "test")
            self.assertEqual((await client.search("星际穿越", 5)).items[0].title, "Interstellar 1080p")
            self.assertEqual(len(paths), 3)
            paths.clear()
            matches.append({"title": "星际穿越", "type": "movie", "tmdb_id": 2})
            self.assertEqual((await client.search("星际穿越", 5)).items, [])
            self.assertEqual(len(paths), 2)

    async def test_sequel_alias_requires_an_unambiguous_subtitle_boundary(self):
        movies = [
            {"title": "复仇者联盟3：无限战争", "year": "2018", "type": "movie", "tmdb_id": 299536},
            {"title": "复仇者联盟4：终局之战", "year": "2019", "type": "movie", "tmdb_id": 299534},
            {"title": "复仇者联盟30：其他电影", "year": "2099", "type": "movie", "tmdb_id": 2},
        ]
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"success": True, "result": movies})
        )
        adapter = MoviePilot("http://mp.test/api/v1/mcp", "test")
        async with httpx.AsyncClient(transport=transport) as client:
            self.assertEqual(await adapter.identify_movie(client, "复仇者联盟三"), (299536, "复仇者联盟3：无限战争"))
            movies.append({"title": "复仇者联盟3：重拍版", "year": "2050", "type": "movie", "tmdb_id": 3})
            self.assertIsNone(await adapter.identify_movie(client, "复仇者联盟3"))
            self.assertEqual(await adapter.identify_movie(client, "复仇者联盟3", 2018), (299536, "复仇者联盟3：无限战争"))
