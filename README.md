<p align="center">
  <a href="https://nonebot.dev/"><img src="https://raw.githubusercontent.com/nonebot/adapter-qq/master/assets/logo.png" width="200" height="200" alt="nonebot-adapter-qq"></a>
</p>

<div align="center">

# NoneBot-Adapter-QQ

_✨ QQ 协议适配 ✨_

</div>

## 与上游的差异

本仓库 `main` 在上游 [nonebot/adapter-qq](https://github.com/nonebot/adapter-qq) 的基础上继续开发，改动按主题保留在独立分支中。相对上游的主要变化：

- **新增接口**：单聊用户信息、流式消息、分享链接、全局菜单、指令面板、入群自动审批策略、素材图片管理（`qqbot-media`）、子频道在线人数、群公告/入群须知列表、群资料与机器人权限状态新字段。
- **新增事件/消息能力**：入站结构化卡片、嵌套消息元素、并行消息与聊天记录、戳一戳（`message_type=104`，含 `nudge` 发起/接收者信息）；FRIEND_ADD 的 `scene`/`scene_param`/`author.union_openid`/`short_code`；FRIEND_DEL 的 `author`；群事件的 `union_group_openid`；新增群事件 `GROUP_MEMBER_ROLE_CHANGE`/`GROUP_BOT_PERMISSION_CHANGE`/`GROUP_BOT_PROACTIVE_MSG_CHANGE`/`GROUP_BOT_RECV_SCOPE_CHANGE`；`SUBSCRIBE_MESSAGE_STATUS`；图文卡片（`msg_type=8`）、输入中状态（`msg_type=6`）、`is_wakeup`、自动建议（`suggest_prompt`，C2C 文本/Markdown 与流式消息）、流式 `input_state` 1/10/11/20 原样透传；C2C/群入站支持 `<qqbot-at-user>`/`<qqbot-at-everyone>` 新语法，仍兼容旧式 `<@id>`/`<@all>`（群/频道事件文档仍为旧式）。
- **发送路由与校验**：`send()` 支持 C2C/群消息、好友、互动、反应、论坛等事件的 `event_id` 被动回复（群聊最新文档仅列 `INTERACTION_CREATE`/`GROUP_ADD_ROBOT`，`GROUP_BOT_RECV_SCOPE_CHANGE` 保留历史兼容）；补齐卡片/输入中互斥、普通单聊消息 `is_wakeup` 与 `msg_id`/`event_id` 互斥（流式消息可搭配 `msg_id`/`event_id`，`is_wakeup=true` 时跳过有效期校验）、消息段互斥、键盘 5×5、按钮 `style`、菜单/面板、素材大小/类型/扩展名与默认扩展名、富媒体上传参数（`file_type` 可选，URL 与二进制分别校验 `file_name`/扩展名，二进制必填 `file_name`）、频道分组 `position`、身份组/音频/整数参数等本地校验；频道/DMS 不支持的消息段（含 `card`/`input_notify`）会被过滤或明确报错，C2C/群发送 `embed` 会提前报错；C2C/群文本自动转义；子频道/DMS 空内容与单聊普通消息 `is_wakeup` 冲突在 `send_to_*` 与 `post_*` 两层统一抛出 `MessageSegmentConflict`（同时继承 `ValueError`）。
- **REST 参数校验**：分页 `limit` 统一要求整数并按接口范围校验（频道列表 1-100、面板/群公告/入群申请/审批策略 1-50、群黑名单 1-100）；`get_reaction_users` 校验 `limit` 1-50 且带 `cookie` 时不再发送 `limit`；`post_guild_announces` 校验 `message_id` 需带 `channel_id`、推荐子频道最多 3 个；身份组 `color` 校验 uint32；入群审批策略与 `GroupAction` 将空列表视为未传（`group_openids`/`group_ids` 二选一）；`set_group_members_mute` 支持 RFC3339 `Z` 与小数秒，非法时间或非 `del` 空时间由静默放行改为报错；`role_id=5` 必须带 `channel_id`；`post_panel` 的 `target_type` 仅支持 `all`/`specific`，且仅 `target_type=specific` 时可带 openid 列表（空列表视为未传）。
- **上传与鉴权**：默认按媒体类型补 `file_name` 扩展名（群语音识别 silk/mp3/wav、图片识别 jpg、`.jpeg` 视为 png/jpg 别名），5MB 以上自动分片、合并保留 `file_type`、尺寸字段按文档发字符串、预上传/分片 PUT/分片完成/合并按 `upload_config` 的 `retry_timeout`/`retry_delay` 重试 `40093001`/`850027` 与网络错误（`upload_config` 缺省或字段省略时按文档默认 1/300/1 回退，预上传阶段用 300s/1s）、`md5_10m` 取前 10002432 字节；错误码优先读 `err_code`，2xx 带非零 `err_code` 视为失败，201/202 异步成功正常返回，`trace_id` 支持响应体回退；素材 PUT 携带 `Content-Type`，预签名 URL 直传不附带 QQ 鉴权头。
- **修复**：`speak_permission` 字段名、语音附件映射为 `audio` 并保留 WAV/ASR、批量禁言响应模型、禁言接口未传字段不再序列化为 `"None"`、审核响应 `data: null`、审核结果竞态与并发等待、非法 Webhook 签名与回调校验 `plain_token` 验签预言机、空 secret、Webhook opcode 12 ack、未知事件兜底、`ark_data` 段校验、Markdown 合并保留 `force_verify_image_resource`、@bot 前导空白与引用 mention 处理、频道 `@everyone` 去重、Python 3.10 枚举序列化、网关启动获取失败重试、`40011027` 刷新 access_token 后重试一次、`50000000~59999999` 指数退避重试、WebSocket `session_start_limit.remaining` 限制连接数、按 `reset_after` 重置、`max_concurrency` 并发限制与每 5 秒节流（含重连）、未消费许可在旧连接关闭后回滚、关闭码处理（4006/4007 及其他 4000~4999 QQ 错误码重置并重新 Identify，4008/4009 与普通关闭 Resume，4914/4915 致命关闭停止重连；文档错误码表把 4001/4002/4010~4014 标为不可重试 IDENTIFY，「简单处理逻辑」则称其他错误重新 Identify，当前按后者处理）、服务端心跳回复并同步最新序列号、消息按钮/互动事件模型字段修正。
- **兼容保留（文档已弱化/废弃）**：旧式 @ 解析、markdown 模板字段、键盘 `click_limit`、`Message.seq`、旧 POST 群成员接口（新文档为 `GET /v2/groups/{group_openid}/members`，对应 `get_group_members`）、已下线的 `GROUP_MSG_RECEIVE`/`GROUP_MSG_REJECT` 事件、频道公告/子频道公告接口、已下线的频道日程接口（`get_schedules`/`get_schedule`/`post_schedule`/`patch_schedule`/`delete_schedule` 及 `Schedule`/`RemindType` 模型，2026-12-23 下线）及 `patch_channel` 的 `type`/`sub_type` 兼容参数等，代码中均有注释。
- **模型兼容**：`GetGuildRolesReturn.role_num_limit` 改为 `str`（数字输入也会规范化为字符串），与上游的 `int` 不同；依赖整数比较的调用方需自行转换。

**尚待实机确认**：`ark`、2xx + 非零 `err_code`、`GROUP_MEMBER_ADD` 的 `event_id` 回复。仓库当前没有 release tag，部署建议 pin 到具体 commit。

## 配置

修改 NoneBot 配置文件 `.env` 或者 `.env.*`。

### Driver

如果使用 WebSocket 连接方式，请参考 [driver](https://nonebot.dev/docs/appendices/config#driver) 配置项，添加 `HTTPClient` 和 `WebSocketClient` 支持。如：

```dotenv
DRIVER=~httpx+~websockets
DRIVER=~aiohttp
```

如果使用 WebHook 连接方式，则需要添加 `ASGIServer` 和 `HTTPClient` 支持（适配器仍需请求 QQ API 与获取 token）。如：

```dotenv
DRIVER=~fastapi+~httpx
```

### QQ_BOTS

配置机器人帐号 `id` `secret`，intent 需要根据机器人类型以及需要的事件进行配置。

#### Webhook / WebSocket

通过配置项 `use_websocket` 来选择是否启用 WebSocket 连接，当前默认为 `True`。如果关闭 WebSocket 连接方式，则可以通过 WebHook 方式来连接机器人，请在 QQ 开放平台中配置机器人回调地址：`https://host:port/qq/webhook`。

#### 其他配置项

- `qq_verify_webhook`（环境变量 `QQ_VERIFY_WEBHOOK`，默认 `true`）：WebHook 回调是否校验 Ed25519 签名。
- `qq_custom_gateway_url`（`QQ_CUSTOM_GATEWAY_URL`，默认未设置）：覆盖 WebSocket 网关地址，仅支持 `ws://` 或 `wss://`。
- `qq_api_base`（`QQ_API_BASE`，默认 `https://api.bot.qq.com/`）：QQ API 基础地址。
- `qq_auth_base`（`QQ_AUTH_BASE`，默认 `https://api.bot.qq.com/app/getAppAccessToken`）：获取 access token 的地址。

#### Intent

Intent 仅对 WebSocket 连接方式生效。以下为所有 Intent 配置项以及默认值：

```jsonc
{
  // 频道事件
  "guilds": true,
  // 频道成员事件
  "guild_members": true,
  // 频道消息事件
  "guild_messages": false,
  // 频道消息表态事件
  "guild_message_reactions": false,
  // 频道私信事件
  "direct_message": false,
  // 频道公域论坛事件
  "open_forum_event": false,
  // 频道音频或直播成员事件
  "audio_live_member": false,
  // 群成员变更事件
  "group_members": false,
  // 私聊与群聊消息事件
  "c2c_group_at_messages": false,
  // 互动事件
  "interaction": false,
  // 频道消息审核事件
  "message_audit": false,
  // 频道私域论坛事件
  "forum_event": false,
  // 频道音频操作事件
  "audio_action": false,
  // 频道@机器人消息事件
  "at_messages": false
}
```

#### 示例

私域频道机器人示例

```dotenv
QQ_BOTS='
[
  {
    "id": "xxx",
    "secret": "xxx",
    "intent": {
      "guild_messages": true,
      "at_messages": false
    },
    "use_websocket": false
  }
]
'
```

公域群机器人示例

```dotenv
QQ_BOTS='
[
  {
    "id": "xxx",
    "secret": "xxx",
    "intent": {
      "c2c_group_at_messages": true,
      "group_members": true
    },
    "use_websocket": false
  }
]
'
```
