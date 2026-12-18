# MakerHao 官网升级与验证

对应 [M6 实施计划](../../plans/MAKERHAO-M6.md)。不含线上授权。先确认待发布版本、环境、停写窗口、备份及回退版本。

## 数据与顺序

1. 按 [UTC 时间契约](utc-time-contract.md) 核实状态和数据库标记。保留 MySQL 数据、媒体卷、原始 About 配置、独立 UTC 状态及配置备份。在隔离库验证恢复、表清单和旧作品。缺失、dirty、未就绪或版本不受支持时停止。
2. 先升级备份与恢复工具和全部后端，再启用新管理端。空库先建立 UTC 21。普通后端启动前检查 UTC，就绪后按顺序应用 [22 动态](../../../backend/migrations/000022_moments.up.sql) 和 [23 作品](../../../backend/migrations/000023_project_showcase.up.sql)。确认版本 23、非 dirty、健康检查及已有作品。混合版本期间暂停编辑，旧后端不会过滤隐藏账号。
3. 在获准写入的环境核验社交配置排序与隐藏、动态草稿和公开分页、下架、项目类型、状态、视频链接。公开媒体地址不随隐藏而失效。管理接口仅管理员可访问。契约见 [About](../../../backend/api/blog/v1/about.proto)、[动态](../../../backend/api/blog/v1/moment.proto)、[作品](../../../backend/api/blog/v1/project.proto)。
4. 先回退页面并停止写入，保留新增数据。后端优先使用兼容版本前滚修复。旧后端不识别新 schema 和隐藏标志。必须整库回退时，单独核准停写、导出增量与隐藏配置、恢复到兼容库并核对媒体和 UTC 证据。不可直接执行删除表或列的 down 迁移。

## 可选流量统计

Compose 的 BLOG_ANALYTICS_ENABLED 默认为 false。明确启用后，后端读取该值，Web 读取 NUXT_PUBLIC_ANALYTICS_ENABLED。独立部署需两端一致。检查隐私告知和访问日志策略，确认事件请求和代理日志均符合使用环境要求。关闭时先停后端采集，再关闭 Web 开关。已存汇总按 TTL 自然过期。

[事件与报表](../../../backend/api/blog/v1/analytics.proto)采用上海自然日。来源按页面浏览计数，首次进入识别允许的 utm_source 或来源域名，站内跳转记为 internal。外链按去向分组，成功搜索仅汇总固定主题。浏览器每日轮换随机标识，启用 DNT、GPC、页脚停采或无法使用本地存储时不报送。Redis 按天保存计数和 HyperLogLog，最后写入后保留 30 天。UV 为浏览器估算值，不代表真实人数。后台 7/30 天视图展示单日峰值；Redis 故障、用户停采、限流和清空数据都会影响完整性。

本地验证使用 Web 构建后的 scripts/e2e/moments_e2e.cjs 和 scripts/e2e/analytics_e2e.cjs，另用 scripts/test_time_contract_integration.py 在隔离 MySQL 运行恢复演练。浏览器用例使用模拟数据，不能替代真实平台验收。

## 保留既有问答入口

替换前端之前核实当前运行时的 `NUXT_PUBLIC_CHAT_MASCOT_SRC` 及对应素材供应路径。Compose 透传该设置，未提供时默认为空。仓库不含该图片，单独传入路径不能保证图片存在。需要保留原形象时，在切换前验证候选服务的同源素材能加载、画布有帧变化并能打开问答；见[预览检查](../../../scripts/e2e/README.md)。不满足时保留现有服务。
