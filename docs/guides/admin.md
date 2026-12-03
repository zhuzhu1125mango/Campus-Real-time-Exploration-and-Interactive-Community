# 管理后台操作手册

管理后台基于 Django Admin，入口为 `/admin/`，用于内容审核、课程维护、用户支持与基础数据管理。
后台仅面向运营与管理员；所有写操作直接落库，部分修改会触发异步索引或通知，操作前请阅读
[只读与谨慎字段](#6-只读与谨慎字段)。

## 1. 访问与账号

### 1.1 登录

| 环境 | 地址 |
|---|---|
| 本地开发 | `http://localhost:8000/admin/` |
| Docker Compose | `http://localhost/admin/`（经 Nginx） |
| 生产 | `https://<域名>/admin/` |

后台界面为简体中文，时区为 `Asia/Shanghai`（`USE_TZ=True`，页面显示本地时间）。

### 1.2 创建超级用户

```bash
# 本地
cd backend
uv run python manage.py createsuperuser

# Docker Compose
docker compose exec django-http uv run python manage.py createsuperuser
```

### 1.3 权限规则

- 能登录后台的前提是 `is_staff=True` 且 `is_active=True`。
- `is_superuser=True` 拥有全部权限；普通运营账号应只分配所需模型的增/改/查/删权限。
- 用户被取消 `is_active` 后无法登录 API，WebSocket 认证也会拒绝（关闭码 `4001`）。

> 安全建议：生产环境为 `/admin/` 配置 Nginx IP 白名单或仅内网访问，
> 运营账号开启强密码，不要共用超级用户。

## 2. 模块总览

### 2.1 已注册模型

| 应用 | 模型 | 主要用途 |
|---|---|---|
| 用户 | `User`（含 `UserProfile` 内联） | 账号、权限、资料、头像 |
| 院校 | `School`、`Major`、`SchoolMajor` | 院校与专业基础数据 |
| 院校 | `SchoolRating`、`MajorRating`、`AdmissionScore` | 评分与历年分数线 |
| 院校 | `Event`、`EventRegistration`、`Place`、`CheckIn` | 校园活动、报名、地点与打卡 |
| 论坛 | `Category`、`Board`、`Topic`、`Post` | 板块、主题、帖子 |
| 论坛 | `Attachment`、`Like`、`Tag`、`Report`、`Bookmark` | 附件、点赞、标签、举报、收藏 |
| 内容 | `ContentType`、`Category`、`Tag`、`Content`、`Comment`、`ContentRevision` | 内容中心与审核 |
| 学习 | `Category`、`Course`、`CourseCategory`、`Chapter`、`Lesson` | 课程结构 |
| 学习 | `Enrollment`、`Progress`、`Review`、`LearningResource` | 报名、进度、评价、资料 |
| 学习 | `PaymentOrder`、`Certificate`、`StudyReminder` | 订单、证书、学习提醒 |
| 聊天 | `ChatMessage` | 公共聊天室消息（取证/治理） |

### 2.2 未注册后台的模型

以下模型没有注册到 Admin，需要通过前台接口、Django shell 或运维脚本处理：

- `notifications.Notification`
- `private_messages.Message`
- `friendships.FriendRequest`、`friendships.Friend`
- `favorites.Favorite`
- `activities.Activity`、`ActivityLike`、`ActivityComment`
- `content.ContentLike`、`ContentReport`、`ContentImage`
- `forum.Comment`、`CommentLike`
- `users.VerificationCode`、`UserActivity`、`PointsRecord`

> 不要直接修改数据库来“补数据”：缓存、搜索索引、实时通知都不会同步更新。

## 3. 内容审核

1. 进入 **内容 → 内容**，右侧筛选“状态”选择“待审核”，可配合搜索框按标题或作者检索。
2. 打开条目，核对标题、正文、分类、标签与特色图片。
3. 审核通过：将“状态”改为“已发布”并保存。
   `Content.save()` 会自动同步 `is_published=True`，并在发布时间为空时写入当前时间。
4. 审核拒绝：将“状态”改为“已拒绝”并保存，`is_published` 会自动置为 `False`。
5. 只改“是否发布”而不改“状态”会造成两者不一致，请以“状态”为准。
6. 后台编辑正文同样会经过 `sanitize_html` 清洗，脚本等危险标签会被移除；如需保留样式，请使用允许的 HTML 子集。
7. 历史版本在 **内容修订** 中查看，修订记录仅供追溯，不参与展示。
8. 评论审核进入 **内容 → 评论**，按“是否通过”筛选后编辑。

## 4. 论坛管理

| 操作 | 位置 | 说明 |
|---|---|---|
| 置顶/公告 | 主题 `Topic.status` | `normal`/`pinned`/`announcement`/`closed`/`hidden` |
| 关闭回复 | 主题 `is_closed` | 与状态独立，关闭后不再允许回复 |
| 帖子审核 | 帖子 `Post.content_status` | `pending`/`approved`/`rejected`/`flagged` |
| 举报处理 | 论坛 → 举报 `Report` | `pending`→`investigating`→`resolved`/`rejected` |
| 版主设置 | 板块 `Board.moderators` | 多选，保存后立即生效 |

删除主题会级联删除其帖子、附件与点赞；治理时优先使用“隐藏/关闭”而非删除。

## 5. 学习模块

### 5.1 课程结构

按 **分类 → 课程 → 章节 → 课时** 的顺序维护：

- 课程勾选“是否发布”后保存，`publish_date` 会自动写入当前时间。
- `is_free=True` 或价格为 0 视为免费课程，用户可直接报名。
- 课时 `is_free` 控制试看；学习资料在 `LearningResource` 中维护。
- 课程评价审核使用 `Review.is_approved`。

### 5.2 订单

- `order_no`、`created_at`、`paid_at` 为只读字段。
- 状态机为 `pending → paid / cancelled / refunded`。
- **在后台直接改状态不会创建报名、也不会发放积分**。正式支付请走
  `POST /api/learning/orders/{id}/pay/`。
- 若订单已支付但缺少报名记录，应核对 `Enrollment`，不要盲目重复创建。

### 5.3 证书

- `number`、`issued_at` 为只读字段。
- 撤销证书优先使用管理员接口
  `POST /api/learning/certificates/{id}/revoke/`，会同时写入 `revoked_at` 与备注。
- 直接在后台把状态改为“已撤销”不会补写 `revoked_at`。

### 5.4 学习提醒

- `remind_time` 为每日提醒时间，`is_active` 控制是否生效。
- Celery Beat 每 10 分钟扫描一次，关闭提醒后不再发送站内通知/订阅消息。

## 6. 只读与谨慎字段

| 模型 | 字段 | 原因 |
|---|---|---|
| `PaymentOrder` | `order_no`、`paid_at`、`created_at` | 订单号与支付时间由系统生成，只读 |
| `Certificate` | `number`、`issued_at` | 证书编号与发证时间只读；撤销走接口 |
| `Content` | `is_published`、`publish_date` | 由 `status` 自动同步 |
| `Course` | `publish_date` | 首次发布时自动写入 |
| `Enrollment`、`Progress` | 全部业务字段 | 由报名与学习流程维护，手工修改会破坏进度/证书计算 |
| 各类计数 | `view_count`、`like_count`、`enroll_count`、`download_count` | 由业务代码累加，手工修改会导致统计失真 |

## 7. 数据修改的异步副作用

- 保存或删除 `School`、`Topic`、`Post`、`Content`、`Course`、`User` 会触发
  Elasticsearch 索引任务；Celery Worker 不在线时搜索不会更新。
- 全量重建索引：

```bash
cd backend
uv run python manage.py rebuild_search_index
# 仅重建某个模型
uv run python manage.py rebuild_search_index --model schools.School
# 重建前删除已有索引
uv run python manage.py rebuild_search_index --delete
```

- 学校列表等热点数据使用缓存，后台修改后可能短暂读到旧数据；等待缓存过期或在运维侧清理对应键。
- 后台直接新增通知记录（需通过 shell）同样会触发异步推送。

## 8. 常见问题

| 现象 | 排查 |
|---|---|
| 无法登录后台 | 确认账号 `is_staff=True`、`is_active=True`，且密码正确 |
| 登录后看不到模型 | 当前账号缺少该模型权限，或该模型未注册（见 2.2） |
| 后台样式/脚本 404 | 确认已执行 `collectstatic`，Nginx `/static/` 挂载正确 |
| 修改后搜索无变化 | 检查 Celery Worker 与 ES，必要时执行 `rebuild_search_index` |
| 证书撤销时间为空 | 通过 `revoke` 接口撤销，而非直接改状态 |
| 订单已支付但没有报名 | 后台改状态不会触发报名；核对 `Enrollment` 或走支付接口 |

## 9. 权限分配建议

| 角色 | 建议权限 |
|---|---|
| 内容运营 | 内容、内容评论、内容修订、论坛帖子/主题/举报：增改查（慎给删除） |
| 课程运营 | 课程、章节、课时、资料、评价、证书：增改查；订单只读 |
| 院校维护 | 院校、专业、分数线、活动、地点：增改查 |
| 用户支持 | 用户与用户资料：查看与修改（不含授权）；不要授予超级权限 |

后台默认只提供“删除所选”批量动作，没有额外的批量审核/状态变更动作；批量处理请通过接口或管理命令完成。
