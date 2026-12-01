# 数据模型与边界

- papers / identities：学术工作和 arXiv 基础 ID、DOI、官方标识映射；规范化标题仅在作者集合也一致时作为精确候选键。相似标题不直接合并，标识冲突进入 merge_candidates。
- paper_versions：内容哈希和不可变 JSON 快照。抓取时间、机器分类不制造论文新版本。资源核验结果变化可产生快照。
- evidence / readings：定位、摘录、版本、模型输出及覆盖表。模型分析必须经过结构化和确定性摘录核验，图表尚未视觉核查时最多 fulltext_partial。
- annotations：独立用户阅读状态、笔记和逐轴人工分类。人工分类优先于候选分类。
- jobs / job_events / job_paper_events：任务请求、阶段检查点、租约、取消、真实进度和按任务固定的论文发现事件。完成日期由创建时的 report_date 固定。
- source_checks / source_checkpoints：每来源/查询实际检查及成功水位。失败不推进；分页截断保留未完成窗口和 next_cursor。
- reports：按日期保留所有不可变修订。每任务最多一个修订，幂等键唯一。同日默认复用既有报告，显式 refresh 新建修订。
- settings：非凭据预算和保存视图。FTS5 为原题与摘要提供全文搜索。
- prompt_templates / prompt_template_versions / prompt_bindings：内置与自建模板、不可变版本、明确确认后的功能绑定。任务检查点及日报保留完整绑定快照，草稿编辑不自动生效。
- paper_trash：独立删除标记，保留身份、笔记、精读和证据，重复检索不会解除删除；从回收站显式恢复。
- deleted_report_revisions：用户明确删除的修订标记，记录日期及原任务，阻止旧物化请求与累计汇总重建已删归档。磁盘清理可在重启后继续。

资源和会议证据保存在 Work/Version JSON 中，不因共享底层表而抹去证据语义。文件按稳定 ID 保存。所有来源原时间字段保留，规范化时间采用 UTC，界面显示上海时间。

JSON schema_version 当前为 1.0。数据库迁移位置 backend/migrations，任务/API 契约见 CONTRACT.md，完整 OpenAPI 在 /docs。

- schema_migrations：已成功提交的迁移版本；启动先读记录，未应用SQL才执行，失败不留下版本标记。
- job_source_counts：每任务/来源/查询最后一次报告的计数；升级从旧事件一次性回填，以后与事件事务内更新，避免事件总量增长导致重复扫描。
- task_history：真实任务的名称、备注、修订及回收/永久清理标记，不修改执行状态；永久清理保留不可重试的幂等与外键存根。task_journal是独立的手动日志，可完整删除。
- document_queue：固定论文/模板版本的等待文档；日期、论文版本、类型和模板版本确定去重ID。job_id为空时等待可用日期槽；派发与jobs插入在同一事务。取消标记防止自动刷新复活，用户再次生成可创建新执行任务。

- reading_queue：用户主动选择的正文精读队列，固定论文版本、提示词快照和精读后文档选择。未派发时job_id为空，取消记录保留；派发事务创建reading任务，成功精读保存paper_version_id并使所选文档入队。
