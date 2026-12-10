# 前端同镜像替换的生产接入

服务仅操作登记的博客前端镜像、Docker 网络和 Caddy 上游。启用前从已通过 CI 的交付提交安装部署模块、Python 3.10+ 与 OpenSSL 3。工作树的一次性签名测试资料只用于隔离验收。

## 宿主登记

- 在 root 管理的 `/usr/local/lib/luohao-blog/frontend-host/` 部署同一 Git 提交中的 `deploy/frontend_*.py`。服务入口为 `frontend_host_daemon.py`，启动方式见 [systemd unit](../../../deploy/systemd/luohao-blog-frontend-host.service)。
- 私有 Caddy 端点准备后，以 `python3 -I frontend_host_daemon.py --inspect-profile` 只读采集登记草案。核对容器、网络及路由归属后，管理员在 `/etc/luohao-blog/frontend-host.json` 登记 `HostProfile`。记录环境 `production`、Docker daemon ID、原前端容器 ID、镜像 ID 与博客 GHCR RepoDigest、前端配置摘要、网络 ID、Caddy ID、同组无关容器 ID（含 Caddy）。镜像和网络从登记现场核验。配置摘要算法见 [Linux 适配器](../../../deploy/frontend_linux_host.py)。
- 登记两条前端路由的结构路径、Caddy 配置摘要、私有管理 socket、经 Caddy 请求前端 `/health` 的私有 socket 及对应的 Host 头。登记时确认上游为 `frontend:3000`。两个 socket 需指向同一受控 Caddy 实例并限制为宿主用户。私有探针的反向代理应覆盖响应头 `X-Blog-Frontend-Upstream` 为实际 `{http.reverse_proxy.upstream.address}`，供适配器校验回执。Caddy 应从持久配置卷恢复活动上游，切换启动来源和首次写入该卷须单独批准。
- `/var/lib/luohao-blog/frontend-host/` 保存宿主账本与锁；`/var/lib/luohao-blog/frontend-replacement/` 保存命令端计划和恢复记录。目录使用 root 所有、0700 权限。未知宿主写入会保留待核实记录，原始 Docker/Caddy 请求仍可能生效时应停止。

### Caddy 初次接入与回退

用与当前 Caddy 相同的镜像和站点变量运行 `caddy adapt`，再用 [离线配置工具](../../../deploy/frontend_caddy_bootstrap.py) 为适配的 JSON 加入私有 socket。登记 `smoke_host=caddy`，私有路径采用 `/run/luohao-blog-caddy/admin.sock` 和 `/run/luohao-blog-caddy/smoke.sock`。输出配置核验后放在 `/etc/luohao-blog/caddy-bootstrap.json`。端点目录由 [tmpfiles 配置](../../../deploy/systemd/luohao-blog-frontend-host.conf) 以 0700 权限创建，存活的端点须属于 root 且仅供本机受信执行方访问。

[可选 Compose 覆盖配置](../../../deploy/compose.frontend-host.yml) 与生产 Compose 一起使用。预检核对 `CADDY_FRONTEND_IMAGE` 为本机已加载的准确 Caddy 镜像摘要。覆盖配置重用原 TLS 数据卷，另用专用配置卷保存切流后的路由。首次读取 bootstrap，此后从专用卷恢复。切换或撤回启动来源都会涉及 Caddy 服务，需要独立批准；撤回前先核对当前前端和代理基线。原配置卷继续保留。

## 审批与操作

由单独登记的受保护审批方持有签发密钥，宿主只登记其 Ed25519 公钥。部署 `/etc/luohao-blog/frontend-approval.der`（SPKI DER）与 root 控制的收件目录 `/var/lib/luohao-blog/frontend-approvals/`。审批凭证及签名通过受控渠道投递，本机命令和仓库都不签发生产审批。

先运行 `frontend_replacement_cli.py preflight`。签发方通过 `review --plan-id <计划摘要>` 核对环境、组件、镜像和原容器。批准后，使用 `execute --plan-id <计划摘要> --grant-id <授权编号>`。若需要回切，用 `review --operation-id <原操作编号>` 查看待恢复候选和恢复计划摘要，另行批准后用 `restore --operation-id <原操作编号> --grant-id <恢复授权编号>`。host 与 CLI 使用独立的一次性核销账本。

凭证文件为 `<grant-id>.json` 和 `<grant-id>.sig`。UTF-8 JSON 包含 `grant_id`、`plan_digest`、`environment`、`target`、`issued_at`、`expires_at`；时间为精确到秒的 UTC 字符串，签名窗口最长五分钟。发行方签名的原文为 [验签器](../../../deploy/frontend_approval.py) 中的 `SIGNATURE_DOMAIN` 字节加 JSON 原始字节，分离签名为 64 字节。票据不能跨计划、环境或动作复用。

## 运行边界

真实生产操作以当次受信配置、当前基线和独立授权为准。已启动的容器保留在现场。生产前端健康、检查命令成功或测试环境切换通过均不能替代真实发布许可。
