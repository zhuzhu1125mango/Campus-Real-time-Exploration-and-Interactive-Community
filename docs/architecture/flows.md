# 关键流程时序图

本文用 Mermaid 时序图描述跨组件的关键流程，作为 [架构总览](overview.md) 的补充。
图中路径与字段均以当前代码为准；修改相关实现时请同步更新本文。

> 渲染说明：GitHub / GitLab / VS Code Markdown 预览均支持 Mermaid。

## 1. 登录与鉴权

```mermaid
sequenceDiagram
    participant C as 客户端（H5/小程序）
    participant H as django-http
    participant DB as MySQL
    participant Q as Celery

    C->>H: POST /api/users/users/login/（用户名/密码 或 验证码）
    H->>H: UserLoginSerializer 校验凭据
    H->>DB: 更新 last_login
    H->>Q: 异步发放每日首次登录积分
    H->>H: RefreshToken.for_user(user)
    H-->>C: 200 {refresh, access, user}
    Note over C: 保存 token；H5 支持多账号槽位
    C->>H: 后续请求 Authorization: Bearer ACCESS_TOKEN
    H-->>C: 业务响应

    Note over C,H: 也可通过 /api/token/ 获取 JWT；WebSocket 使用子协议 ['jwt', access]
```

- 登录入口：`users/views.py` 的 `UserViewSet.login`；通用 JWT 端点在 `config/urls.py`。
- 退出登录会把 refresh token 加入黑名单（`logout`）。

## 2. WebSocket 连接与离线补推

```mermaid
sequenceDiagram
    participant C as 客户端
    participant N as Nginx
    participant W as django-ws
    participant M as TokenAuthMiddleware
    participant K as ChatConsumer
    participant DB as MySQL
    participant R as Redis

    C->>N: WSS /ws/chat/public/ [jwt, ACCESS_TOKEN]
    N->>W: Upgrade 转发
    W->>M: 读取 scope.subprotocols
    M->>DB: 解析 AccessToken 并查询用户
    alt token 有效且用户启用
        M-->>K: scope.user = User
        K->>R: group_add chat、user_{id}
        K->>K: accept(subprotocol=jwt)
        K->>R: record_connection（指标计数）
        K-->>C: auth_success
        K->>DB: 未读通知数 + build_offline_payload
        K-->>C: unread_notifications、offline_replay
        K-->>C: welcome（online_users）
    else 未提供或无效 token
        M-->>K: scope.user = AnonymousUser
        K->>R: record_auth_failure
        K-->>C: close(4001)
    end
```

- 公共聊天室要求登录；未认证直接 `close(4001)`。
- `offline_replay` 包含未读通知数、未读私信数与按发送者聚合的会话摘要。
- 私聊连接（`/ws/chat/private/<user_id>/`）在好友校验通过后额外下发
  `offline_messages`，补推该联系人最多 50 条未读私信。
- 补推不自动标记已读，客户端按消息 `id` 去重合并。

代码：`chat/middleware.py`、`chat/consumers.py`、`chat/offline.py`。

## 3. 私信发送

```mermaid
sequenceDiagram
    participant A as 发送者
    participant W as django-ws
    participant H as django-http
    participant DB as MySQL
    participant Q as Celery
    participant B as 接收者

    alt REST 发送
        A->>H: POST /api/users/messages/
        H->>DB: Message.objects.create
        H->>DB: 创建 message 类型通知
        H->>W: group_send private_{minId}_{maxId}
        W-->>B: private_message
        H-->>A: 201 消息数据
    else WebSocket 发送
        A->>W: {"type": "private_message", "content": "..."}
        W->>W: 频率限制 + sanitize_html + 长度校验
        W->>DB: Message.objects.create
        W->>DB: 创建 message 类型通知
        W->>W: group_send private_{minId}_{maxId}
        W-->>B: private_message
        W-->>A: message_received
    end
```

- 私聊组名按用户 ID 排序：`private_{minId}_{maxId}`，跨副本仍能正确广播。
- 通知创建后由 `notifications.signals` 异步推送，见下一节。
- 撤回通过 `POST /api/users/messages/{id}/recall/` 触发 `message_recalled`。

## 4. 站内通知推送

```mermaid
sequenceDiagram
    participant Biz as 业务代码
    participant DB as MySQL
    participant Sig as post_save 信号
    participant Q as Celery Worker
    participant R as Redis Channel Layer
    participant K as ChatConsumer
    participant C as 客户端

    Biz->>DB: create_notification(...)
    DB-->>Sig: post_save(created=True)
    Sig->>Sig: transaction.on_commit
    Sig->>Q: send_notification_async.delay(id)
    Sig->>Q: send_wechat_subscribe_async.delay(id)
    Q->>DB: 读取通知与接收者
    Q->>R: group_send user_{id} {type: notification}
    Q->>R: group_send user_{id} {type: unread_notifications}
    R-->>K: 投递到该用户的所有连接
    K-->>C: notification / unread_notifications
```

- 延迟到事务提交后再派发，避免 Worker 读取不到未提交数据。
- 微信订阅消息未配置时任务自动跳过。

代码：`notifications/signals.py`、`notifications/notification_sender.py`、`users/tasks.py`。

## 5. 学习支付、报名与证书

```mermaid
sequenceDiagram
    participant U as 用户
    participant H as django-http
    participant DB as MySQL
    participant Q as Celery

    U->>H: POST /api/learning/orders/ {course}
    H->>DB: 校验课程已发布、非免费、未报名、无待支付订单
    H->>DB: 创建 PaymentOrder(status=pending)
    H-->>U: 201 订单
    U->>H: POST /api/learning/orders/{id}/pay/
    H->>DB: select_for_update 锁定订单
    H->>DB: ensure_enrollment：锁定课程行、创建报名、enroll_count+1、初始化进度
    H->>Q: 异步发放报名积分
    H->>DB: 订单置为 paid 并写入 paid_at
    H-->>U: 200 {order, enrollment_id}
    Note over U,H: 课时全部完成时 complete_enrollment 发放证书与完成积分
```

- 当前为模拟支付：`pay` 成功即完成报名。
- 证书编号形如 `CERT-20261202-1A2B3C4D`，可通过编号公开校验。

代码：`learning/views.py`（`PaymentOrderViewSet`）、`learning/services.py`。

## 6. 内容审核

```mermaid
sequenceDiagram
    participant A as 作者/管理员
    participant H as django-http
    participant DB as MySQL
    participant Q as Celery
    participant ES as Elasticsearch

    A->>H: POST /api/content/contents/
    H->>DB: 保存内容 + 创建 ContentRevision
    H->>Q: 异步发放发布积分
    H->>ES: post_save 信号 → index_object.delay
    H-->>A: 201（草稿）
    A->>H: POST /api/content/contents/{id}/submit/
    H->>DB: status = pending
    alt 管理员通过
        A->>H: POST /api/content/contents/{id}/approve/
        H->>DB: status = published
    else 管理员拒绝
        A->>H: POST /api/content/contents/{id}/reject/
        H->>DB: status = rejected
    end
    H->>ES: 保存后重新索引
    H-->>A: 审核结果
```

- 作者只能提交自己的内容；审核接口要求管理员权限。
- 举报处理独立于审核：`/api/content/reports/{id}/approve|reject/`。

## 7. 搜索索引与降级

```mermaid
sequenceDiagram
    participant C as 客户端
    participant H as django-http
    participant S as SearchService
    participant ES as Elasticsearch
    participant DB as MySQL
    participant Q as Celery

    Note over Q: 模型保存/删除 → index_object / remove_object_from_index<br/>失败自动重试（最多 3 次）
    C->>H: GET /api/search/?q=关键词
    H->>S: global_search
    alt ES 可用
        S->>ES: multi_match（ik 分词）
        ES-->>S: 命中 id
        S->>DB: 按 id 回表
    else ES 不可用且允许降级
        S->>DB: icontains 查询
    end
    S-->>C: 统一结构结果
```

代码：`search/signals.py`、`search/tasks.py`、`search/services.py`。

## 8. 上传与病毒扫描

```mermaid
sequenceDiagram
    participant U as 用户
    participant H as django-http
    participant V as validate_upload
    participant CA as ClamAV clamd
    participant ST as 存储（本地 / S3）

    U->>H: 上传头像/图片/附件
    H->>V: 序列化器字段校验
    alt ANTIVIRUS_ENABLED=True
        V->>CA: zINSTREAM 流式扫描
        alt 返回 OK
            CA-->>V: OK
        else 命中病毒或服务不可用
            CA-->>V: FOUND / 超时 / 异常
            V-->>H: ValidationError（fail-closed）
            H-->>U: 400 上传被拒绝
        end
    end
    H->>ST: 保存文件
    H-->>U: 201 文件地址
```

- 默认关闭病毒扫描；启用后采用 fail-closed 策略。
- 存储后端由 `STORAGE_BACKEND=local|s3` 切换，S3 兼容 OSS/COS/MinIO。

代码：`core/antivirus.py`、`core/storage.py`。
