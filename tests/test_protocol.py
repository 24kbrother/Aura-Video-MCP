import os
from unittest import TestCase
from unittest.mock import patch

import httpx
from starlette.testclient import TestClient

from server import create_app


class ProtocolTest(TestCase):
    def test_search_over_streamable_http(self):
        upstream_status = 200
        upstream_body = {"Items": [{"Id": "01", "Name": "星际穿越", "ProductionYear": 2014}], "TotalRecordCount": 1}
        async_client = httpx.AsyncClient

        def upstream(request):
            self.assertEqual(request.url.path, "/emby/Users/household/Items")
            self.assertEqual(request.url.params["SearchTerm"], "星际穿越")
            self.assertEqual(request.url.params["Years"], "2014")
            self.assertEqual(request.headers["X-Emby-Token"], "emby-test")
            return httpx.Response(upstream_status, json=upstream_body)

        settings = {
            "VIDEO_MCP_TOKEN": "mcp-test",
            "EMBY_BASE_URL": "http://emby.test",
            "EMBY_USER_ID": "household",
            "EMBY_TOKEN": "emby-test",
        }
        headers = {
            "Authorization": "Bearer mcp-test",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25",
        }

        with (
            patch.dict(os.environ, settings),
            patch("server.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(
                transport=httpx.MockTransport(upstream), **kwargs
            )),
            TestClient(create_app()) as client,
        ):
            def rpc(method, params, request_id=1):
                envelope = {"jsonrpc": "2.0", "method": method, "params": params}
                if request_id is not None:
                    envelope["id"] = request_id
                return client.post("/mcp", headers=headers, json=envelope)

            self.assertEqual(client.post("/mcp").status_code, 401)
            init = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "test", "version": "1"}})
            self.assertEqual(init.json()["result"]["protocolVersion"], "2025-11-25")
            self.assertEqual(rpc("notifications/initialized", {}, None).status_code, 202)
            self.assertEqual([t["name"] for t in rpc("tools/list", {}).json()["result"]["tools"]], ["search_movies"])

            args = {"name": "search_movies", "arguments": {"query": " 星际穿越 ", "year": 2014}}
            result = rpc("tools/call", args).json()["result"]
            self.assertEqual(result["structuredContent"], {
                "items": [{"id": "01", "title": "星际穿越", "year": 2014}], "total": 1,
            })
            upstream_body = {"Items": [], "TotalRecordCount": 0}
            self.assertEqual(rpc("tools/call", args).json()["result"]["structuredContent"], {"items": [], "total": 0})
            upstream_status = 401
            result = rpc("tools/call", args).json()["result"]
            self.assertTrue(result["isError"])
            self.assertIn("UPSTREAM_AUTH_FAILED", result["content"][0]["text"])
            args["arguments"]["limit"] = 21
            self.assertTrue(rpc("tools/call", args).json()["result"]["isError"])

    def test_status_uses_exact_hash_and_requires_emby_identity(self):
        target = "a" * 40
        state = {"hash": target, "state": "paused", "progress": 3.3145}
        items = [{"ProviderIds": {"Tmdb": "157336"}}]
        async_client = httpx.AsyncClient

        def upstream(request):
            self.assertEqual(request.method, "GET")
            if request.url.path == "/api/v1/download/":
                return httpx.Response(200, json=[{"hash": "b" * 40, "progress": 100}, state])
            if request.url.path == "/api/v1/history/transfer":
                return httpx.Response(200, json={"success": True, "data": {"total": 1, "list": [
                    {"download_hash": "b" * 40, "status": True},
                ]}})
            self.assertEqual(request.url.params["AnyProviderIdEquals"], "tmdb.157336")
            return httpx.Response(200, json={"Items": items})

        settings = {
            "VIDEO_MCP_TOKEN": "mcp-test",
            "VIDEO_MOVIE_DOWNLOADS": "true",
            "MOVIEPILOT_MCP_URL": "http://moviepilot.test/api/v1/mcp",
            "MOVIEPILOT_API_KEY": "moviepilot-test",
            "EMBY_BASE_URL": "http://emby.test",
            "EMBY_USER_ID": "household",
            "EMBY_TOKEN": "emby-test",
        }
        headers = {
            "Authorization": "Bearer mcp-test",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25",
        }
        with (
            patch.dict(os.environ, settings),
            patch("movie_download.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(
                transport=httpx.MockTransport(upstream), **kwargs
            )),
            TestClient(create_app()) as client,
        ):
            def status():
                response = client.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "get_movie_download_status", "arguments": {
                        "download_id": target, "tmdb_id": 157336, "title": "星际穿越",
                    }},
                })
                return response.json()["result"]["structuredContent"]

            self.assertEqual(status(), {
                "download": "paused", "progress": 3.3145, "transfer": "pending", "emby": "visible",
            })
            state.update(progress=100)
            items[:] = [{"ProviderIds": {"Tmdb": "other"}}]
            self.assertEqual(status(), {
                "download": "complete", "progress": 100.0, "transfer": "pending", "emby": "unknown",
            })

    def test_resource_error_uses_public_service_name(self):
        settings = {
            "VIDEO_MCP_TOKEN": "mcp-test",
            "MOVIEPILOT_MCP_URL": "http://moviepilot.test/api/v1/mcp",
            "MOVIEPILOT_API_KEY": "moviepilot-test",
        }
        headers = {"Authorization": "Bearer mcp-test", "Accept": "application/json, text/event-stream"}
        async_client = httpx.AsyncClient
        with (
            patch.dict(os.environ, settings),
            patch("moviepilot.httpx.AsyncClient", side_effect=lambda **kwargs: async_client(
                transport=httpx.MockTransport(lambda request: httpx.Response(503)), **kwargs
            )),
            TestClient(create_app()) as client,
        ):
            response = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "search_movie_resources", "arguments": {"query": "影视资源"}},
            })
            result = response.json()["result"]
            self.assertTrue(result["isError"])
            message = result["content"][0]["text"]
            self.assertIn("AURA_VIDEO_MANAGER_UNAVAILABLE", message)
            self.assertNotIn("moviepilot", message.lower())
