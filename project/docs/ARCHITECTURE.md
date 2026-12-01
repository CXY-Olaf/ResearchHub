# Architecture

## 决策

本项目采用单仓库、前后端分离开发、同源交付的模块化单体。单人本地运行，API与worker共用代码和SQLite，由一个EXE统一启动和停止。独立worker承担耗时任务，不是可独立部署的业务微服务。

| 术语 | 本项目的用法 |
| --- | --- |
| Modular Monolith | 采纳。按真实业务明确边界，继续作为一个本地应用交付。现有边界尚未全部收紧。 |
| Layered Architecture | 轻量采纳。HTTP校验、应用编排、业务规则、存储与外部能力分工；不要求每项简单功能都建三层目录。 |
| Feature-based | 渐进采用。同一业务的代码尽量靠近；修改相关页面或服务时再拆分，不一次搬动全部文件。 |
| Decoupled Frontend/Backend | 已具备。React通过稳定HTTP API调用FastAPI，开发时Vite代理，正式版同源服务。无需拆成独立部署。 |
| Monorepo | 已具备。project内维护前后端、配置、契约和测试，运行数据独立且不提交。 |
| Clean Architecture | 借用依赖隔离原则，不套完整框架。目前并非严格整洁架构。 |
| Microservices | 暂不采用。当前没有独立业务部署需求，拆分会增加通信、部署和一致性维护成本。 |

## 业务边界

- 任务：幂等、领取、租约、取消、检查点与重试；不负责具体论文解释规则。
- 采集与来源：检索、分页、水位、原始响应和资源核验；不生成日报。
- 论文库：工作身份、去重、固定版本、候选分类、人工标注与交叉查询。
- 精读：正文提取、模型调用、阅读覆盖、证据校验和分析缓存。
- 日报与归档：日期累计汇总、不可变修订、导出和文件恢复。
- 配置与凭据：非密预算、模型快照、DPAPI存储；不向前端返回密钥。
- 桌面运行：进程启停、健康检查、数据目录与浏览器入口。
- 使用手册：docs/USER_MANUAL.md作为单一正文，manual.py读取，GET /api/manual提供给前端。源目录存在时可直接更新手册；独立EXE使用内置文档回退。

## 当前实现和依赖

React页面 → HTTP API → 应用操作/流水线 → 业务规则 → 存储、来源、模型能力。

现有应用入口main.py，异步编排pipeline.py，持久化与事务db.py，采集collectors.py，分析analysis.py，归档reports.py，凭据model_config.py。新手册功能已将HTTP处理与文档读取分开。前端按页面拆出ReportView、ModelConfigPage、SettingsPage和HelpPage，主题偏好与说明正文不混入业务数据。

当前仍有混合：Store.upsert_paper包含去重和事件判断，reports.archive同时汇总和写入。不能仅凭文件名就宣称所有层次已分离。

## 下一步改进顺序

1. 已将论文列表查询移入paper_query.py；后续随实际需要再为高频JSON条件增加索引，不复制一套人工标签规则。
2. 将采集和精读共用的网络限流能力放入共享设施，避免analysis依赖collectors的私有函数。
3. 随功能修改逐步拆出App.tsx里的论文库、详情和任务组件，收紧Work、Job、Report类型。

暂不引入消息总线、依赖注入容器、抽象仓储框架或新的构建系统。已有函数参数、Store、事件与取消回调足以支持当前规模，需要新增可替换实现时再提炼接口。

## 必须保持的约束

- 同日唯一活动任务、幂等请求、租约所有权和取消检查点。
- 报告按点击日期归档，固定论文/分析版本；失败或旧任务重放不能回退成功报告。
- 数据库先提交修订，再物化文件；重启可重建丢失文件。
- 笔记与人工分类独立保存；密钥采用当前用户DPAPI和固定调用快照。
- 外部正文不作为执行指令；不自动运行论文项目、训练或下载权重。
- 不自动检索或安装定时任务；测试不读取正式密钥、不写入正式资料。

任何架构拆分都需继续通过上述归档、幂等、恢复、凭据和来源回归。

## 取舍参考

- [Martin Fowler: Monolith First](https://martinfowler.com/bliki/MonolithFirst.html)：微服务有额外维护成本，先理解业务边界再决定是否拆分。
- [Microsoft: Common web application architectures](https://learn.microsoft.com/en-us/dotnet/architecture/modern-web-apps-azure/common-web-application-architectures)：单体部署与内部模块、分层可以并存。

本项目的具体取舍依据当前单人、本地、SQLite与EXE交付约束，不表示所有项目都应使用相同架构。


## 模板与管理模块

prompt_api.py处理模板HTTP校验，prompt_templates.py负责版本、绑定和快照；prompt_analysis.py承接可选摘要模型阶段，analysis.py负责正文精读。pipeline.py串联真实执行并共享持久化调用预算；模板不能改写外部执行权限、输出schema及证据校验。内置模板来自prompts，自建版本和绑定保存在SQLite，而非覆盖源文件。

management_api.py集中论文批量操作和归档删除，使用Store事务与排队检查保持原子行为；paper_trash防止重复检索重新出现，deleted_report_revisions保证文件清理可恢复。reports.snapshot_daily_papers统一摘要输入与归档日期范围。历史内容在正常更新中保持固定，只在用户明确删除指定修订时移除。

前端ConfirmAction统一删除范围确认；ReportActions复用于今日和历史详情。论文筛选默认折叠，阅读状态与回收站使用直接可见的入口，详细约束保留在后端使用手册。


## 审查后的运行边界

paper_query.py统一SQL筛选和分页、FTS排序；preferences.py提供预算范围单一来源；migrations.py负责按版本事务化迁移。任务进度只保留轮询，删除未接入的SSE路径；任务恢复只读SQLite，删除未消费的JSONL/检查点镜像写入。

当前保留所有任务共用同日活动槽与单worker，包含追加精读。它使共享预算、配置切换保护和归档一致性保持简单；暂不引入并发精读槽。精读要与日报并行时，需要同时设计独立预算、配置快照与取消策略。

当前TrustedHostMiddleware使用精确localhost/127.0.0.1/[::1]/testserver白名单，没有*.localhost。实际回归中evil.localhost返回400，不需要为此扩大或新增Host规则。


完整粗读使用report.reviewed_items与正式库准入对齐，优先推荐items只承载展示策略。新候选是恢复用暂存，尚未通过摘要筛查时不出现在正式库。日报INSERT与论文准入复用一个写事务；旧空日报可通过review_repair.py创建幂等的新修订修复，不改变原日期论文事实或调用模型。

LaTeX运行时在documents/latex_runtime.py隔离MiKTeX用户配置、格式与文件锁；正常可用安装保持原路径，配置失败才启用应用本地配置。受控编译子进程禁维护和ShellEscape，并保持取消/超时的进程树清理。
