# AnyRouter 接口

> 测试者本地 cookie / token / 账号值已替换为 `<...>`，其余原样。

## POST https://anyrouter.top/api/user/checkin

```json
{
    "data": {
        "checkin_date": "2026-11-30",
        "quota_awarded": 25000000
    },
    "message": "Check-in successful",
    "message_key": "Check-in successful",
    "success": true
}
```

## GET https://anyrouter.top/api/user/checkin?month=2026-11

```json
{
    "data": {
        "enabled": true,
        "max_quota": 25000000,
        "min_quota": 25000000,
        "stats": {
            "checked_in_today": true,
            "checkin_count": 1,
            "records": [
                {
                    "checkin_date": "2026-11-30",
                    "quota_awarded": 25000000
                }
            ],
            "total_checkins": 1,
            "total_quota": 25000000
        }
    },
    "success": true
}
```

## POST https://anyrouter.top/api/user/auth/refresh

### 请求 URL

```
https://anyrouter.top/api/user/auth/refresh
```

### Request method

```
POST
```

### Status code

```
200 OK
```

### Remote address

```
<remote-address>
```

### Referrer policy

```
strict-origin-when-cross-origin
```

### 响应头

```
cache-control
no-store
content-encoding
gzip
content-length
983
content-type
application/json; charset=utf-8
date
Mon, 30 Nov 2026 03:06:16 GMT
eagleid
<eagleid>
expires
0
pragma
no-cache
server
ESA
set-cookie
new_api_refresh=<session_sid>.<rotated_hash>; Path=/api/user/auth; Expires=Tue, 29 Dec 2026 09:55:26 GMT; Max-Age=2530149; HttpOnly; SameSite=Strict
set-cookie
new_api_has_session=1; Path=/; Expires=Tue, 29 Dec 2026 09:55:26 GMT; Max-Age=2530149; SameSite=Strict
timing-allow-origin
*
vary
Accept-Encoding
via
1.1 Caddy, ens-cache7.l2hk12[10,0,DP], ens-cache2.hk57[14,0,DP], ens-cache2.hk57[14,0]
x-new-api-version
v1.0.0-rc.52
x-oneapi-request-id
<request-id>
x-site-cache-status
DYNAMIC
```

### 请求头

```
:authority
anyrouter.top
:method
POST
:path
/api/user/auth/refresh
:scheme
https
accept
application/json, text/plain, */*
accept-encoding
gzip, deflate, br, zstd
accept-language
zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6
cache-control
no-cache, no-store
content-length
0
cookie
new_api_refresh=<session_sid>.<hash>; session=<session>; new_api_has_session=1; acw_tc=<acw_tc>; cdn_sec_tc=<cdn_sec_tc>; acw_sc__v2=<acw_sc__v2>
dnt
1
origin
https://anyrouter.top
pragma
no-cache
priority
u=1, i
referer
https://anyrouter.top/wallet
sec-ch-ua
"Chromium";v="158", "Not.A/Brand";v="24", "Microsoft Edge";v="158"
sec-ch-ua-mobile
?0
sec-ch-ua-platform
"Windows"
sec-fetch-dest
empty
sec-fetch-mode
cors
sec-fetch-site
same-origin
user-agent
Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0
```

### 响应 JSON

```json
{
    "data": {
        "access_expires_at": 1796008876,
        "access_token": "<access_token>",
        "session": {
            "sid": "<session_sid>",
            "current": true,
            "login_method": "oauth:linuxdo",
            "ip": "<client_ip>",
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0",
            "created_at": 1795946126,
            "last_active_at": 1796007975,
            "expires_at": 1798538126
        },
        "token_type": "Bearer",
        "user": {
            "aff_code": "<aff_code>",
            "aff_count": 0,
            "aff_history_quota": 0,
            "aff_quota": 0,
            "discord_id": "",
            "display_name": "",
            "email": "",
            "github_id": "<github_id>",
            "group": "default",
            "has_password": false,
            "id": "<user_id>",
            "inviter_id": 0,
            "linux_do_id": "<linux_do_id>",
            "oidc_id": "",
            "permissions": {
                "admin_permissions": {
                    "audit": {
                        "read": false
                    },
                    "channel": {
                        "operate": false,
                        "read": false,
                        "secret_view": false,
                        "sensitive_write": false,
                        "write": false
                    },
                    "task_plugin": {
                        "bind": false
                    }
                },
                "sidebar_modules": {
                    "admin": false
                },
                "sidebar_settings": true
            },
            "quota": "<quota>",
            "request_count": "<request_count>",
            "role": 1,
            "setting": "",
            "sidebar_modules": "",
            "status": 1,
            "stripe_customer": "",
            "telegram_id": "",
            "used_quota": "<used_quota>",
            "username": "<username>",
            "wechat_id": ""
        }
    },
    "message": "",
    "success": true
}
```

## v1.0.0-rc.52 鉴权变更（2026-11-30 实测）

服务端响应头 `x-new-api-version: v1.0.0-rc.52`。新版本已从旧的 Gin `session` Cookie 鉴权切换为
“短期 Access Token + HttpOnly Refresh Cookie + 服务端登录会话”模型。

### 关键结论

- 旧 `session` Cookie 已不再参与鉴权；升级后旧登录会话全部失效，必须重新登录。
- 所有用户接口（`GET /api/user/self`、`GET/POST /api/user/checkin` 等）需要
  `Authorization: Bearer <access_token>`，不再需要 `New-Api-User` 请求头。
- `access_token` 是有效期约 15 分钟的 JWT，只保存在前端内存中，不落盘。
- `new_api_refresh` 是 HttpOnly、`Path=/api/user/auth`、`SameSite=Strict` 的轮换
  Refresh Cookie，格式为 `<session_sid>.<secret>`；每次调用 refresh 都会旋转 secret。
- `new_api_has_session=1` 只是前端提示 Cookie，不含凭据，可伪造但没有任何鉴权作用。

### POST /api/user/auth/refresh

请求：

```http
POST /api/user/auth/refresh
Cookie: new_api_refresh=<session_sid>.<refresh_secret>; session=<legacy_session>; new_api_has_session=1
Content-Length: 0
```

成功响应（200）：

```json
{
  "success": true,
  "message": "",
  "data": {
    "access_token": "<jwt>",
    "token_type": "Bearer",
    "access_expires_at": 1796008876,
    "session": {
      "sid": "<session_sid>",
      "current": true,
      "login_method": "oauth:linuxdo",
      "ip": "<client_ip>",
      "user_agent": "<user_agent>",
      "created_at": 1795946126,
      "last_active_at": 1796007975,
      "expires_at": 1798538126
    },
    "user": {}
  }
}
```

响应会通过 `Set-Cookie` 轮换 `new_api_refresh`，同时写入 `new_api_has_session=1`。
刷新竞争返回 `409 AUTH_REFRESH_RACE`，可短暂重试；Refresh Cookie 无效返回
`401 AUTH_UNAUTHORIZED`，会话已被轮换/吊销返回 `401 AUTH_SESSION_REVOKED`，两种 401
都会在响应中清除两个 Cookie，需要重新登录获取最新 `new_api_refresh`。

### 签到接口

- `GET /api/user/checkin?month=YYYY-MM`：查询当月签到状态。
  - `data.stats.checked_in_today`：今天是否已签到。
  - `data.stats.records[]`：`{checkin_date, quota_awarded}`。
  - `data.stats.total_checkins` / `total_quota` / `checkin_count`。
- `POST /api/user/checkin`：执行签到；若站点开启 Turnstile，则需
  `POST /api/user/checkin?turnstile=<token>`。
  - 成功：`data.checkin_date`、`data.quota_awarded`。
  - 重复签到：`success: false`，`message` 为 `Already checked in today`（或中文提示）。

### 错误响应字段

新接口统一为：

```json
{
  "code": "AUTH_UNAUTHORIZED",
  "message": "Unauthorized, invalid access token",
  "message_key": "Unauthorized, invalid access token",
  "success": false
}
```

处理时应优先读取 `message`，其次 `message_key`；签到失败还要兼容旧的 `msg` 字段。

### 本次 Cookie 实测

使用提供的旧 `session` Cookie 调用 `POST /api/user/auth/refresh`：

```text
401 {"code":"AUTH_UNAUTHORIZED","message":"Unauthorized","success":false}
Set-Cookie: new_api_refresh=; Max-Age=0
Set-Cookie: new_api_has_session=; Max-Age=0
```

说明该 Cookie 属于升级前的旧会话。新版工作流需要重新登录后导出
`new_api_refresh`（HttpOnly，Path=/api/user/auth）；`session`-only 配置无法恢复。

### 个人访问令牌（PAT）验证

源码 `middleware/access_token_routes.go` 中：

- `GET /api/user/checkin` 需要 scope `wallet:read`
- `POST /api/user/checkin` 需要 scope `wallet:write`

实测 `Authorization: Bearer nap_...`：

```text
GET  /api/user/self                 -> 200
GET  /api/user/checkin?month=2026-11 -> 200，checked_in_today=true
POST /api/user/checkin              -> 200，message="Already checked in today"
```

说明 PAT 不依赖 `new_api_refresh` 或 `session`，可直接用于签到；PAT 需要
`wallet:read` + `wallet:write` scope。若站点开启 Turnstile，POST 仍需
`?turnstile=<token>`。
