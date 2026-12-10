# luohao-blog 本地基础设施

> 生产栈与监控栈见本目录 `compose.prod.yml` / `compose.monitoring.yml`：
> 监控（Kuma 拨测 + Prometheus/Grafana）的启停、访问隧道和告警配置见
> `docs/operations/runbooks/RUNBOOK-monitoring.md`；本文件其余部分讲本地开发依赖。

## 启动

```bash
docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml ps   # 等待全部 healthy
```

| 服务 | 地址 | 说明 |
|---|---|---|
| MySQL 8.4 | `127.0.0.1:3307` | 库 `blog`，root/root123（本地占位）；宿主机 3306 被本机已有 MySQL 占用，故映射 3307 |
| Redis 7.4 | `127.0.0.1:6379` | 无密码（本地占位） |
| Elasticsearch 8.17.4 | `http://127.0.0.1:9200` | 单节点，安全特性关闭（本地占位） |
| MinIO | API `:9000` / 控制台 `:9001` | minioadmin/minioadmin（本地占位） |

数据持久化在命名卷 `luohao-blog-dev_*` 中；重置数据用 `docker compose down -v`（会删除全部本地数据）。

## Caddy（生产反代，M5 启用）

`caddy/Caddyfile` 已启用：所有请求先到 Nuxt（:3000），由 Nuxt BFF 把 `/api/v1/*` 代理至 Kratos（:8000），同时处理 refresh cookie 路径。当前公开入口为 `https://makerhao.cn`；生产通过 `SITE_ADDRESS` 和域名配置启用 Caddy HTTPS，`AUTH_SECURE_COOKIE=true` 明确开启安全会话。

域名模式的生产字段、DNS、验收及回退见 [域名切换 Runbook](../docs/operations/runbooks/domain-cutover.md)。生产模板默认 makerhao.cn HTTPS；本地 HTTP 冒烟需按该指南覆盖五个入口字段。

## 前端同镜像替换

[项目内替换逻辑](frontend_replacement.py)提供只读 `prepare` 和受信宿主调用的 `execute`。预检绑定当前前端容器、镜像身份、配置、路由及其他服务基线。审批验证层向宿主提供已验证票据，SQLite 账本按计划摘要、环境和组件核对并原子核销。执行先检查候选健康，再条件更新代理。已确认的切流故障在原容器仍健康、获得单独恢复授权且路由仍指向该候选时恢复。两条路径均保留原容器。

宿主将 `execute(..., journal=...)` 和 `restore(..., journal=...)` 绑定到同一本机 SQLite 文件。创建候选前，账本先保存计划和操作标识，取得候选身份后在切流前补齐记录。宿主以该操作标识定位候选及关联请求。若切流结果或恢复审批中断，异常的 `operation_id` 指向待结案记录，宿主也应保留该记录的可查询入口。恢复先要求受信宿主证明此前的创建和路由写入均已结束，或已确认无法再生效，然后重读当前路由。仅看到健康路由不能证明旧请求已经结束。已验证的原路由或健康候选可以只读结案。路由仍指向已确认故障的候选时，恢复需要针对该次操作的新审批。 当代理无法给出来自候选的有效响应时，宿主可独立核实受管路由与准确候选的退出状态。只有证据一致才确认故障。路由更新由宿主在读取版本后核验目标容器的准确身份和健康，再按版本条件更新。

[Caddy 路由适配器](frontend_caddy_route.py)会固定域名配置中公网站点与内部探针的两个前端上游，在一个带版本条件的请求里更新。受信宿主应使用私有管理入口，并持久保留 Caddy 的自动保存配置。隔离验收使用持久卷和 `--resume` 验证切流完成后重启仍使用同一上游。生产启动目前仍以 Caddyfile 为配置来源，接入时须明确配置变更的权威来源和恢复方式。

### 服务器命令

`frontend_replacement_cli.py` 提供三种操作。 `preflight` 从登记宿主采集现场并在本机保存计划。 `execute --plan-id … --grant-id …` 只执行与审批绑定的同一计划。 `restore --operation-id … --grant-id …` 读取原操作记录并请求独立恢复授权。机器可读输出包含计划或操作标识。

默认使用同一部署用户控制的 `/run/luohao-blog/frontend-replacement.sock` 和私有目录 `/var/lib/luohao-blog/frontend-replacement`。命令通过该 socket 获取经宿主验证的审批声明，同一连接持有执行锁。宿主需将允许的操作固定在该博客的前端容器及路由范围，并确保断线后的旧请求可以追踪到终态。[执行服务](frontend_host_service.py)从登记配置取得受信 Docker/Caddy 适配器和审批验证器。它使用独立账本核销审批，记录操作与批准计划的绑定，拒绝越过命令直接发送的未批准写入。Linux Docker/Caddy 适配器、签名审批验证器及 systemd 启动方式见 [生产接入手册](../docs/operations/runbooks/frontend-same-image.md)。生产环境须单独部署并登记可信参数。

本机隔离验收使用专用 Docker 网络、测试容器和回环 Caddy 端口。准备本机已有的 `node:24-alpine` 与 `caddy:2` 镜像后，可运行：

```sh
BLOG_REPLACEMENT_DOCKER=1 python3 -B -m unittest discover -s deploy/tests -v
```

生产接入状态见 [运维索引](../docs/operations/README.md) 和 [迁移验收](../docs/plans/FRONTEND-SAME-IMAGE-REPLACEMENT-2026-12.md)。原 `retained_frontend_release.py` 留作历史证据，运行边界见 [2026-11 迁移记录](../docs/plans/RETAINED-FRONTEND-RELEASE-2026-11.md)。
