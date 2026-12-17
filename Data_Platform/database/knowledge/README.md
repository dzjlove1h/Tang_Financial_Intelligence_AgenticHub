# 021 私人知识库数据字典

同一部署序列中的 [002_community.sql](migrations/002_community.sql) 新增独立社区 schema。[023 公开讨论 ER 与约束](023-企业讨论数据字典.md) · [社区字段](社区表字段索引.md)。下方图表仅涵盖 001 私人记录和迁移账本。

[003_activity.sql](migrations/003_activity.sql) 新增阅读位置、检索权限与审计、互动、消息、举报。见[024 ER 图和约束](024-互动与阅读数据字典.md)及[实施手册](../../docs/024-互动与个人知识实施手册.md)。

[004_groups.sql](migrations/004_groups.sql) 追加自定义群组、成员和变更记录。当前社区 13 表、个人知识 10 表。[ER 图与行级权限](024-企业群组数据设计.md) · [接口与运维](../../docs/024-企业群组实施手册.md)。

[005_public_notes.sql](migrations/005_public_notes.sql) 在 021 私人笔记与 023 文章讨论间增加单向关联。个人库只在 `knowledge.notes.public_id` 记录公开评论 ID，无外键。社区端不存私人 ID、选文或上下文。可见范围是企业内有本文阅读权的成员，不进入广场，不签发引用授权。

- `PUT /v1/knowledge/notes/{id}/visibility` 接收布尔字段 `public` 和笔记修订号 `If-Match`。公开上限 5000 字，私人上限 10000 字。状态和列表按本人副本实时返回 `private`、`public`、`hidden`。下架不可再公开。
- `GET /v1/community/articles/{id}/notes?version=N` 返回最近 300 条已公开笔记。顶层评论 `kind=note`，`group_id` 为空。划线只存版本和 1–100 组坐标，文章笔记的 `segments` 为空。服务用读者权限在指定版本还原位置，只有成功时返回该版本的选文。文章评论按各自版本还原选文。
- 修改正文同步 `edited_at`，重新定位同步版本和坐标。保留笔记删除划线时清空坐标，撤回、删除或下架时清空正文和坐标。社区先提交，私人后提交，重试按笔记和修订号去重。回退镜像时保留 005。

[使用与部署](../../docs/021-私人知识实施手册.md) · [运行架构](../../docs/021-私人知识架构.svg) · [迁移 001](migrations/001_private_reading.sql) · [知识库字段索引](表字段索引.md) · [跨阶段方案](../021-身份与知识社区数据设计.md)

沿用 PostgreSQL 16。身份键 M 表示 `(org_id,user_id)`，C 表示中台的 `content_id`。实线对应数据库外键，虚线由中台按会话校验，不在知识表保存文章正文。为便于阅读，图中省略部分时间、成员以及修订字段。

```mermaid
erDiagram
    memberships ||--o{ folders : owns
    memberships ||--o{ bookmarks : saves
    memberships ||--o{ highlights : marks
    memberships ||--o{ notes : writes
    memberships ||--o{ operations : retries
    folders o|--o{ bookmarks : contains
    contents ||..o{ bookmarks : readable
    contents ||..o{ highlights : original
    content_versions ||..o{ anchors : validates
    highlights ||--|{ anchors : revisions
    highlights o|--o{ notes : attached
    content_versions ||..o{ notes : created_at_version
    memberships {
        uuid org_id PK
        uuid user_id PK
    }
    contents {
        uuid id PK
        int version
    }
    content_versions {
        uuid content_id PK
        int version PK
        jsonb snapshot
    }
    folders {
        uuid id PK
        text name
        int sort_order
        bigint revision
    }
    bookmarks {
        uuid org_id PK
        uuid user_id PK
        uuid content_id PK
        uuid folder_id FK
        bigint revision
    }
    highlights {
        uuid id PK
        uuid content_id
        int original_version
        text color
        int anchor_no FK
        bigint revision
    }
    anchors {
        uuid org_id PK
        uuid user_id PK
        uuid content_id PK
        uuid highlight_id PK
        int anchor_no PK
        int version
        text reason
        jsonb segments
    }
    notes {
        uuid id PK
        uuid content_id
        int content_version
        uuid highlight_id FK
        uuid public_id
        text body
        bigint revision
    }
    operations {
        uuid org_id PK
        uuid user_id PK
        uuid operation_id PK
        bytea request_hash
        uuid resource_id
    }
```

独立文章笔记允许 `highlight_id` 为空。每个划线可有多条笔记。另有 `knowledge.migrations`，仅记迁移文件、归一化 LF 后的 SHA-256 和执行时刻，无成员数据。

## 数据不变量

| 业务关系 | 数据库与服务的共同约束 |
| --- | --- |
| 本人可见 | 六张业务表强制 RLS，读写策略都要求 M 与事务内 `knowledge.org`、`knowledge.member` 匹配。作用域在每次事务开始由已验证会话设置。组织管理员没有旁路 |
| 个人收藏夹 | 名称按 M、去两端空格、转小写唯一。排序值越小越靠前。组合外键限制只能移到本人的夹，同文章、同成员只保存一次。删除夹时先将文章移至未分类 |
| 划线修订 | 不对段落或位置设唯一约束。划线上的 `anchor_no` 用延迟外键指向同 M、C、划线 ID 下的唯一修订。新增修订后修改当前指针。删除划线级联清理专属锚点，没有通向公开内容的外键 |
| 片段数组 | 每个修订有 1–100 个段内区间。数组存 `paragraph_id, start, end`。后端从获准的不可变版本复建选文和上下文，私有库不会在原文不可读时留下另一份可搜索的摘录。颜色和自写笔记单独保存 |
| 笔记 | M、C、划线 ID 组成复合外键。失去文章可见性时列表和搜索不返回对应记录。用户自写文字在解除关联后仍属于本人 |
| 操作与冲突 | 写入按成员取得事务级咨询锁，复核有效会话并对成员和会话加共享锁。创建操作只存操作号、请求摘要和资源 ID，重放不重复写。修订号对应 If-Match，收藏使用独立序列防止取消后重建误覆盖 |
| 查询路径 | 划线按 M、C 和 ID 唯一索引查询，笔记按 M、C 和划线 ID 查询。个人列表按 M、更新时间及 ID 倒序，按夹过滤有独立索引。深页使用最后一行的资源 ID 作游标 |

## 发布与回退

- [迁移程序](../../../Knowledge%26Community/service/knowledge/migrate.py) 独立加锁并逐个验证编号、摘要。迁移、授权与登记在一个事务内。005 为已发布的笔记建立部分索引。主库现有 `dp_meta.migrations` 不重排。
- 迁移角色为 `kn_owner`，没有登录权。运行角色 `kn_app` 不能直接读取中台正文和身份凭据，只有业务表的必要权限。中台的 `dp_app` 没有读私人笔记的权限。当前知识服务同时承载中台只读适配器和身份校验模块，依赖这两个模块各自的连接权限，进程和秘密配置应放在中台可信边界内。
- 升级前使用 [019 备份恢复流程](../../docs/019-备份恢复演练.md)。停止知识写入流量后按需执行 [暂停写入](pause.sql)，回退应用，保留所有新旧修订和操作号。恢复兼容镜像、核对数据后执行 [恢复写入](resume.sql)。脚本不删除表，不修改中台权限，不重新分配私人数据。
- 在 Data_Platform 目录使用 PowerShell 7.4 和 Docker Compose 运行 `./scripts/export-schema.ps1 -Knowledge`，再加 `-Check` 与安装结果比较。主库其他表仍用原导出命令。
