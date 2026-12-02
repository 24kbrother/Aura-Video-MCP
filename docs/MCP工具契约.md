# MCP 工具契约

以下为待实现的项目契约。首版只注册 `search_movies`，通过 MCP `tools/list` 发现，通过 `tools/call` 调用。

## search_movies

搜索当前授权范围内的 Emby 电影。按标题匹配，年份传入时作为过滤条件。

| 输入 | 类型 | 约束 |
| --- | --- | --- |
| `query` | string | 必填。去掉首尾空白后 1–120 字符 |
| `year` | integer | 可选，四位正整数 |
| `limit` | integer | 可选，默认 5，上限 20 |

拒绝未知字段。媒体库范围由部署配置或经认证的调用上下文确定。服务端固定媒体服务器地址，电影查询使用电影类型与递归筛选，分页和数量限制由适配器执行。

```json
{
  "items": [
    { "id": "12345", "title": "星际穿越", "year": 2014 }
  ],
  "total": 1
}
```

`id` 是当前媒体服务器的条目标识，仅在其所属实例内使用。缺失年份返回 `null`。若上游未给可靠总数，`total` 返回 `null`。总数统计应与实际查询条件一致。返回项仅保留回答所需字段，凭据和媒体文件路径留在服务端。默认语音可念前三条，Web 可使用返回的完整列表。

成功无匹配返回空数组。查询失败通过 MCP 工具错误返回，记录稳定的错误码。Pro 根据错误码生成用户可读回复。

| 错误码 | 含义 |
| --- | --- |
| `INVALID_ARGUMENT` | 输入不符合契约 |
| `FORBIDDEN` | 调用者或当前渠道没有权限 |
| `UPSTREAM_AUTH_FAILED` | Emby 或 MoviePilot 凭据被拒绝 |
| `UPSTREAM_TIMEOUT` | 上游请求超时 |
| `UPSTREAM_UNAVAILABLE` | 上游不可达或响应无法解析 |

## 后续工具

| 工具 | 最低输入或前置条件 | 状态与结果 |
| --- | --- | --- |
| `summarize_movie_library` | 可选媒体库范围需经服务校验 | 总数与主要类型，注明统计范围 |
| `search_movie_resources` | 已确认的影视身份、可选清晰度等偏好 | 返回短时有效的候选 ID 与版本摘要。长任务可返回查询 ID |
| `submit_movie_download` | 精确候选 ID、明确下载意图、调用者授权、幂等键 | 返回提交状态与可追踪任务标识 |
| `create_movie_subscription` | 明确订阅意图、影视身份、可选偏好、调用者授权、幂等键 | 返回订阅 ID 或已有订阅 |
| `get_movie_request_status` | 当前调用者有权查看的请求标识 | 返回搜索、下载、整理和 Emby 可见等已核实状态 |

写入规则由 Pro 和影视服务共同执行。Pro 校验用户、设备授权和确认；影视服务校验所选候选与先前查询、有效期和授权上下文的绑定。幂等键按授权范围与操作保存结果，同键不同参数应拒绝。超时后先核查下游真实状态，状态未知时保留待核对记录。底层 MoviePilot 只允许明确映射的操作，调用参数中的站点地址、凭据、保存路径和任意操作名由服务端配置决定。

## MoviePilot 资源搜索联调

`search_movie_resources` 在同时配置 `MOVIEPILOT_MCP_URL` 和 `MOVIEPILOT_API_KEY` 后注册。地址以 `/api/v1/mcp` 结尾。当前适配器调用 MoviePilot 的 `GET /api/v1/search/title` 并读取同一次请求的返回值，查询范围沿用 MoviePilot 配置。查询参数为片名 `query` 和返回上限 `limit`，默认 5，最大 10。结果包含候选标题、站点名、字节数和做种数。站点 Cookie、种子链接和上游凭据留在服务端。

真机已验证站点搜索授权和返回结构。AG Pro 菜单的只读影视开关同时启用已发现的查库与资源搜索工具。AG 等待资源搜索最多 12 秒，超时会反馈暂时无法搜索。后续可通过异步任务支持耗时较长的站点搜索。

中文片名搜索无候选时，当前真机适配器通过 MoviePilot 的 `search_media` 确认唯一同名电影，再用 TMDB ID 发起精确搜索。候选有歧义时跳过自动匹配。该流程已针对测试实例的兼容接口开发，升级 MoviePilot 后须回归确认。

### 下载适配器

下载候选通过已确认的电影身份单独搜索，仅保留 MoviePilot 明确关联到该电影的版本。服务端用随机候选 ID 保存对应种子信息，绑定调用方会话，10 分钟后过期。正式接入时，AG 应从经过授权的会话派生范围，并按实际播报的顺序记录候选。用户选择「第一个」时，由 AG 解析序号，工具接收对应候选 ID。

首版电影提交采用 `POST /api/v1/download/add` 并传入服务端保存的种子信息和 TMDB ID。省略下载器和路径参数，沿用 MoviePilot 的配置。同一会话重复提交同一候选时，已确认成功则返回同一个任务 ID。结果不明时禁止自动重发，后续由只读任务核验收口。候选当前保存在实例内存，重启后需重新搜索。写入工具默认隐藏。受信任的测试实例可通过 `VIDEO_MOVIE_DOWNLOADS=true` 启用 `prepare_movie_download` 和 `submit_movie_download`。AG 后端计算会话范围、检查音箱授权并解析明确的下载序号。候选 ID 和会话范围不进入模型上下文。管理员关闭音箱授权后，后端会拦截下一次提交。

### 下载提交回执的状态查询

`submit_movie_download` 返回 `download_id` 和 `tmdb_id`。AG 在本地保存这两个标识、电影名、所选版本、提交时间和原设备授权，并在查询前校验成员归属。

`get_movie_download_status` 使用 `download_id`、`tmdb_id` 和电影名，随 `VIDEO_MOVIE_DOWNLOADS=true` 仅供受信任的 AG 后端调用。该接口返回结构化的 `download`、`progress`、`transfer` 和 `emby`。MoviePilot 按任务哈希匹配下载及整理记录，Emby 返回的电影必须有匹配的 TMDB Provider ID 才能确认可见。各阶段可独立返回 `unknown`。

### 家庭电影下载队列

`list_active_movie_downloads` 无输入参数，以只读方式读取 MoviePilot 下载队列。返回的 `items` 最多 20 条，仅包括未完成电影的片名、状态和进度。`total` 是本次查询匹配的电影任务数，供管家说明列表截断。读取失败返回工具错误。配置的 MoviePilot 凭据需要有全局下载查看权限，才能覆盖家庭所有下载任务。

AG 只在正式登录的管理员 App 或 Web 会话暴露这个工具，并在实际调用时再次检查权限。成员、配对音箱和临时票据均不能读取全家队列。MoviePilot 已配置即可发现该只读工具。
