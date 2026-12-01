# 来源覆盖

连接器实现在 backend/app/collectors.py；注册表、查询簇和预算分别位于 config/sources.yaml、queries.yaml、preferences.yaml。

- arXiv：Atom元信息、版本、摘要、按最新更新检索，保留首次发表日期；独立查询簇、重叠窗口、分页与共享限流。
- GitHub：公开仓库检索，读取明确论文链接后关联；记录仓库commit、文件证据与权限，不按star判断论文质量。无token也可使用，但受公开限流限制。
- 八会：CVPR、ICCV、ECCV、ICLR、ICML、NeurIPS、AAAI、ACL，从官方目录及详情获取。按实际发现的年份/venue识别，不能把submission当录用。目录和详情解析均有预算，不宣称穷尽。
- 资源：在允许的官方域名核验代码、权重文件清单、许可及访问状态；文件存在不代表已运行或复现，不下载大型权重。

最近一次真实采集的 ICLR/OpenReview 遇到浏览器验证，明确记录blocked，不绕过挑战。其他来源可能截断或限流，当前每项窗口、数量、错误和待续游标以日报coverage和数据库检查记录为准；没有找到和没有检查成功必须区分。

HTTP只访问固定HTTPS允许列表，逐跳验证重定向和DNS全局IP，限制大小、超时、重试和页数。原始响应保存于正式data/cache/http，入库引用另存data/evidence，不随测试清理删除。失败不推进水位，历史索引使用独立命名空间。GitHub搜索1000条上限当前不会自动递归拆分时间窗。

分类为摘要规则候选，能力字段缺证据保持未知。正文精读当前不包含图表视觉核验、扫描PDF OCR或代码复现，最高fulltext_partial。历史采集probe和临时调试库已移除；正式原始证据与日期归档保留。
