# 接口与文件边界 v1

本项目本地运行。主进程 FastAPI，独立持久化 worker，SQLite WAL。所有 JSON 使用 UTF-8，时间 UTC ISO8601，report_date 使用 Asia/Shanghai。

## 采集接口

`collectors.collect(config: dict, since: str, until: str, cache_dir: Path, emit: Callable[[str, dict], None], cancelled: Callable[[], bool], historical: bool=False) -> dict`

返回 `{papers: list[Work], coverage: list[Coverage]}`。Work：`id` 可省略；`title, authors: list[str], abstract, published, updated, url, pdf_url, arxiv_id, version, doi, venue, venue_status, track, source, source_ids: dict`；可增加资源、证据字段。覆盖记录：`source, query, status(success/empty/blocked/failed/truncated/unconfigured), checked_at, window_start, window_end, count, error, next_cursor, records`。原始记录缓存并保留路径。必须真实访问，失败如实报告。每次 emit(message, data) 提供确定事实；来源间共享限流。

`collectors.classify(paper: dict) -> dict` 返回 `tags: {domain: list[str], task: list[str], method: list[str]}, relevance: {score, reason}, capabilities: dict, tag_evidence: list[dict]`。规则候选分类，不假装模型或正文结论。

`collectors.verify(paper: dict, cache_dir: Path, cancelled: Callable[[], bool]) -> dict` 返回更新字段 dict（资源核验和来源证据），避免无来源录用判断。

config 使用 YAML，config 加载后原样传入 dict：`{sources:..., queries:..., taxonomy:..., preferences:...}`。预算字段由 main 适配，collectors 可定义默认值并记录。

## 分析接口

`analysis.status() -> dict` 返回 mode/configured/可诊断缺失项，不返回 secret。

`analysis.read_paper(paper: dict, data_dir: Path, cancelled: Callable[[], bool], emit: Callable[[str, dict], None]) -> dict`

返回 `{id, paper_id, paper_version, status(completed/pending/failed/cancelled), reading_level, markdown, evidence: list[{id,source_url,locator,excerpt,claim,verified}], coverage: dict, gaps: list[str], error, model, content_hash, created_at}`。无凭据时 pending；允许先下载正文保存并返回 fulltext_partial，不生成伪精读。缓存包含 prompt/schema/taxonomy/版本；安全 subprocess 参数数组，无 shell 拼接。精读支持 CLI 和 compatible API，至少一个真实实现。

## 前端 API

- `GET /api/status` → `{today, timezone, active_job: Job|null, latest_report: Report|null, model: dict, counts: dict}`
- `POST /api/jobs` body `{report_date?: YYYY-MM-DD, idempotency_key: string, refresh?:bool, kind?:daily|historical|reading, paper_id?:string}` → `{job_id, job:Job, reused:bool, report?:Report}` (202 queued /200 reused)
- `GET /api/jobs` → `{items:Job[]}`; `GET /api/jobs/{id}` → Job
- `POST /api/jobs/{id}/cancel`, `POST /api/jobs/{id}/retry` → Job
- Job：`id,report_date,kind,status(queued/running/completed/partial/failed/cancelled),stage,created_at,updated_at,started_at,finished_at,error,counts:dict,events:list[{id,time,message,data}],paper_id`。
- `GET /api/reports` → `{items: Report[]}`；`GET /api/reports/{date}?revision=...` → Report
- Report：`schema_version,id,report_date,revision_id,status,created_at,job_id,summary:{new_papers,updates,deep_reads,deferred,total},highlights:string[],items:Work[],readings:Reading[],coverage:Coverage[],gaps:string[],markdown,manifest:dict`
- `GET /api/reports/{date}/revisions` → `{items:[{revision_id,created_at,status,summary}]}`
- `GET /api/reports/{date}/export?format=markdown|json|manifest&revision=...` 下载
- `GET /api/papers?q=&domain=a,b&task=a,b&method=a,b&reading_status=&venue=&source=&year=&track=&openness=&input=&output=&duplex=&runtime_av_only=&capability=&untagged=&page=1&page_size=20` → `{items:Work[],total,page,page_size}`；同轴 OR 跨轴 AND；`untagged=true` 只返回三个标签轴都为空（人工标签优先）的论文。
- Work 额外字段：`id,tags:{domain,task,method},relevance,capabilities,resources,reading_level,annotation:{reading_status,notes,manual_tags},readings:Reading[],evidence:[],versions:[]`（详情字段可只在详情返回）。
- `GET /api/papers/{id}` → Work
- `PATCH /api/papers/{id}/annotation` body `{reading_status?,notes?,manual_tags?:{domain:[],task:[],method:[]}}` → Work；reading_status 为 unread/read/favorite/irrelevant/later。
- `POST /api/papers/{id}/read` body `{idempotency_key}` → `{job_id,job,reused}`
- `GET /api/taxonomy` → `{version,domain:Tag[],task:Tag[],method:Tag[]}`；Tag `{id,name,aliases,definition,...}`
- `GET /api/paper-filters?trash=false` → `{sources,years,venues,tags:{domain,task,method},groups:{domain,task,method},total,untagged}`；`tags` 为粗读标签计数（人工标签优先），`groups.method` 按顶层方法族聚合，`untagged` 为三轴都为空的论文数。
- `GET /api/sources` → `{items:Coverage[],registry:dict}`
- `GET /api/settings` → `{preferences,ranges,model,sources,queries,saved_views}`，无 secret。
- `PATCH /api/settings` body `{preferences?:dict,saved_views?:list}` → 同 GET。禁止从设置改变密钥、URL 或执行命令。

生产构建由后端服务 frontend/dist，默认 http://127.0.0.1:5201。开发Vite前端固定5201，/api代理到独立开发后端5202；端口配置统一来自config/runtime.json。日期缺省由服务器计算；未来日期拒绝；旧日期手动日报可用。相同日期任何 active job 在 DB 唯一索引阻止并发，同日完成默认复用报告，refresh 明确新修订。取消后取消标志先持久化，不再发新模型请求。

## 使用手册

`GET /api/desktop-control` 返回当前桌面实例是否可控制及本实例的短期控制令牌（no-store）。`POST` 请求 `{action:restart|quit,confirmed:true,token}` 仅接受当前实例令牌；活动任务返回409。请求经数据目录中的实例专属命令文件传给桌面主进程。主进程停止子进程并释放锁后，按需启动新实例；重启使用独立PyInstaller环境。待重启/退出期间Store.create_job拒绝新任务。源码直接API模式不提供进程控制。

GET /api/manual 返回 {title, markdown}，正文来源为 docs/USER_MANUAL.md。HTTP入口只负责返回与短错误，manual.py负责文档选择和读取；本机project文档优先，独立EXE回退内置文档。不接受任意文件路径参数，不包含用户配置或密钥。前端仅渲染Markdown，不执行原始HTML，内部链接使用已有页面路由。


## 模板及资料管理

- `GET /api/prompt-templates` → `{templates, bindings, features}`；bindings 是各功能固定的模板版本及 enabled，template 包含版本摘要。
- `POST /api/prompt-templates` body `{name,feature,body,description?}` 创建自建模板；feature 为 screen/classify/deep_read/verify/synthesize。
- `GET /api/prompt-templates/{id}?version=N`、`GET /api/prompt-templates/{id}/versions` 查看正文及版本。
- `PUT /api/prompt-templates/{id}` body `{name,body,description?,expected_version}` 使用乐观锁创建不可变版本。内置模板不可编辑。
- `DELETE /api/prompt-templates/{id}` 删除未绑定自建模板，绑定中（包括关闭状态）409。
- `PUT /api/prompt-templates/bindings/{feature}` body `{template_id,version,enabled,confirmed:true}` 返回新目录；有排队/运行任务409。编辑草稿不改变绑定。
- `PUT /api/prompt-templates/enable-all` body `{confirmed:true}` 原子启用五个日报步骤并将调用预算提高到至少12，保留用户已有模板版本；有活动任务409。新数据库默认五项均启用，既有启停状态在用户显式操作前保留。目录返回call_budget；每日精读为最后的摘要步骤保留1次预算。
- Job checkpoint 与 Report 记录 `prompt_bindings` 全量快照、`prompt_runs` 实际阶段状态/原因/调用次数/引文/模板引用。Report.ai_summary 保存已完成 synthesize 阶段；manifest 保存版本哈希引用。
- `GET /api/papers` 增加 `trash=true` 查询回收站，默认排除；`selection=ids` 返回当前全部筛选的 `{ids,total}`（最多10000），忽略分页。
- `POST /api/papers/batch` body `{ids,action,confirmed?}`，action 为 trash/restore/unread/read/favorite/later/irrelevant。trash 要求 confirmed:true。去重后原子处理，缺少论文404且全部不修改，活动任务409。只改变回收站或人工阅读状态，保留笔记、人工标签、版本、历史日报。
- `DELETE /api/reports/{date}?revision=...` body `{confirmed:true}` 删除单份修订；省略 revision 删除整日。`POST /api/reports/batch-delete` body `{dates,confirmed:true}` 原子删除所选日期全部修订。活动任务409、任一目标不存在404且全不删。
- 归档删除返回 `{deleted,dates,cleanup_pending}`，数据库先提交删除及 tombstone。磁盘清理在同一写锁下执行，中断由启动 reconcile 重试；单份删除重建最新文件，整日清除日期目录。累计汇总只引用仍存在的日报，已删任务检查点不重新引入；旧物化请求不会复活删除版本。


## 研究方案和论文文档

- `GET /api/research-plan` 返回 `{revision,sources,topics,catalog}`；`PUT` 请求 `{expected_revision,sources,topics}`，校验成功后递增修订，有活动任务或版本冲突返回 409。已保存方案是后续检索配置的来源。
- `POST /api/research-plan/suggest` 请求 `{text,idempotency_key}`，返回 202 任务；当前模型生成通过 schema 和来源校验的完整建议，存入 `checkpoint.planning_result`，不会自动保存。`planning_base_revision` 标记建议依据的已保存方案。
- `GET /api/document-templates` 返回 `{templates,bindings,kinds,engine_status}`；`POST` 请求 `{name,kind,prompt,layout?,description?}`，kind 为 explanation/translation/slides；layout 支持字号、强调色、比例、提纲、中英对照。
- `GET/PUT/DELETE /api/document-templates/{id}` 提供版本读取、乐观锁编辑及删除；内置只读，已绑定不可删。`PUT /api/document-templates/bindings/{kind}` 请求 `{template_id,version,confirmed:true}` 固定版本用于后续文档。
- `POST /api/papers/{id}/documents` 请求 `{kind,idempotency_key,template_id?,template_version?}`，在主服务创建 document 任务并固定模板版本；复用任务权限、幂等键、日期槽、取消与重试机制。不存在或回收站论文拒绝生成。
- `GET /api/papers/{id}/documents`、`GET /api/documents` 返回文档任务和固定产物。`GET /api/documents/{id}/download?format=pdf|tex|source|manifest` 下载已有格式，source 是含 Beamer 样式及主题资源的 ZIP。没有产物返回 409。
- 文档存于 `data/documents/{job_id}/revisions/{artifact_id}/`，缩短路径以兼容 Windows；日期及论文身份记录在 manifest。正文分块结果校验引文后缓存，覆盖不足明确标 partial；原文及模型文本先转义，再进入可信 TeX 结构。XeLaTeX 编译禁止 shell escape 和自动安装宏包。
- `POST /api/papers/batch` 还支持 `action:purge,confirmed:true`，只允许回收站论文；永久删除列表和独占文件，保留已有日报/文档所引用证据与历史产物，并记录排除标识以防下一次检索重新入库。

## 查询、任务与迁移约束

- `GET /api/task-history` 支持q/kind/status/date_from/date_to/trash/page/page_size；page_size≤100，selection=ids跨页返回最多10000条可整理记录并报告跳过活动任务数。统一列表包含真实job和手动记录，不读取完整任务检查点/事件。
- `POST /api/task-history` 创建手动记录 `{title,notes,record_date}`；`GET/PATCH /api/task-history/{id}` 读取/修改名称备注，PATCH要求expected_revision。真实任务日期和状态不可改写，修订冲突409。
- `POST /api/task-history/batch` 接收 `{ids,action:trash|restore|purge,confirmed:true}`。事务内逐个检查目标状态，含活动任务409且全不修改，其他任务活动不阻止整理。purge仅回收站；保留报告引用的checkpoint.papers、FK/幂等存根和文档；清理事件/计数/备注/旧来源日志，最新来源覆盖及持久游标保留。purge之后job详情/取消/重试410，原幂等键拒绝复活。独占jobs临时目录在写锁外清理，中断由worker补做。
- 旧版接口（已停用，返回409并指向论文库）：`POST /api/reports/{date}/documents`原接收 `{paper_ids,kinds?}`，只允许当前日报推荐，默认三类；`POST /api/papers/{id}/documents/queue`接收kind/idempotency_key，用于网页先排队。队列固定论文与模板版本，去重后等待该日期活动槽释放，worker每次事务内只派发一个任务。`POST /api/document-queue/{id}/cancel`取消未开始的项，自动日报刷新不复活取消项；手动生成可重新排队。
- `GET /api/documents` 返回产物与等待队列，补充paper_title/report_date/job_status/job_purged，支持report_date筛选，并返回engine_status。文档任务仍受每任务调用预算和取消/重试约束。
- `GET /api/documents/{id}/location`返回已生成文件位置，`POST /api/documents/{id}/open-folder`和`POST /api/reports/{date}/open-folder?revision=...`要求JSON对象并打开校验后的输出目录；不接受客户端任意路径。
- `auto_document_outputs`是布尔常规设置，缺省true；只决定主动精读时的文档默认选择；日报和历史检索不再自动精读或生成文档。精读完成后按该次选择排队。
- 同日refresh在研究方案/分析模板未变时启用增量：未变化资料保留已有派生分析；无变化直接复用已有prompt_runs/readings，当前调用计数为0；变化论文单独筛选、分类、核验，综合摘要仍基于累计推荐。成功来源用一天重叠，待续游标保留，失败/新来源保留原窗口。改变方案/绑定后按新配置处理。
- 兼容模型传输解析仅规范化BOM、完整JSON代码围栏和文本块，仍执行原schema和逐字引文校验。空回复、只有推理内容、length截断、无效JSON分别报可读错误，无隐式付费重试。

论文列表由paper_query.py在SQL中完成受控筛选、总数及分页，固定两次SELECT；返回页才解码论文/标注，精读只提取当前版本的阅读等级。FTS按bm25相关度排序。ids选择只返回标识，仍受10000上限；HTTP层负责把查询范围错误映射为422。

GET /api/settings的ranges是各可编辑预算的[min,max]，与PATCH校验共用preferences.BUDGET_RANGES。前端仅维护中文标签，输入框范围取服务返回值。

进度统一使用轮询GET /api/status、GET /api/jobs及GET /api/jobs/{id}；无SSE接口。所有daily/historical/reading/planning/document任务共用同日唯一活动槽和单worker：同日有不同任务排队或运行时提交返回409；已取消的运行任务释放槽位后才能提交。

partial/completed的daily任务不原地重试，需创建新日报修订。historical部分完成后的重试保留窗口、偏好和固定模板，清除本轮派生检查点，从source_checkpoints继续待续游标；失败/取消恢复仍复用未完成的阶段。历史检索不生成日报。

SQLite是任务日志与检查点的唯一恢复来源。新版不再写data/jobs/{id}/events.jsonl或checkpoint.json；旧镜像留作历史资料且不参与恢复。job_source_counts维护每任务/来源/查询的最新计数，替换重复查询值后聚合，不扫描全部job_events；模型调用预留通过带索引的事件COUNT读取。

migrations.apply_migrations读取schema_migrations，只执行未记录的编号SQL。每文件BEGIN IMMEDIATE内重查版本，DDL/回填/版本记录一起提交，失败一起回滚；脚本不得自行COMMIT或修改其他数据库。支持API和worker同时初始化。


## 当前粗读与手动精读流程

- daily/historical固定为摘要粗读，忽略旧deep_read_limit的自动精读含义。deep_read记录skipped，不调用正文分析；新日报reading_mode=coarse，不累计旧精读，不以未精读为缺口。报告修订保持不可变。
- POST /api/reading-queue请求{paper_ids,document_kinds?,retry?}，最多100篇；document_kinds可为空表示只精读，缺省按auto_document_outputs选择。校验全部论文及启用模板后事务内入队；论文版本/提示词/所选文档确定去重ID，文档类型次序不影响去重。失败后需明确retry:true；不会自动付费重试。
- GET /api/reading-queue返回当前版本精读进度；POST /api/reading-queue/{id}/cancel取消等待或向运行任务发出取消请求。旧版本记录不覆盖新版本的精读状态。
- worker先派发文档，再派发精读，均遵守活动任务槽及桌面退出请求。精读队列固定提示词和所选论文版本，版本变化时不调用模型，要求重新选择。只在精读成功后排队所选文档。
- 文档的直接API、任务创建和等待队列均要求存在对应论文版本的完成精读；粗读论文返回409。GET /api/documents增加readings轻量元数据，前端按paper_id合并为论文卡片，主操作为PDF下载/目录，源码与旧版本为次级操作。
- 左下角问号/重启/电源图标使用aria-label、title和可见焦点；活动任务期间重启与退出禁用，后端仍做事务内检查。


## 完整粗读与正式库准入

文档库管理使用document_library覆盖表，不改写reports和document_artifacts中的研究快照。GET /api/document-library合并粗读、精读及导入文件，支持q/kind/trash分页；POST /upload以原始请求体上传最多50MB的PDF、PPT/PPTX、DOCX、TeX或ZIP。PATCH /{id}修改名称并校验expected_revision；DELETE默认移入回收站，permanent=true仅允许清理回收站里的文件副本；POST /{id}/restore恢复。配套download/open-folder均根据已知记录解析路径，不接受外部文件路径。任务记录清理与文档库相互独立。

GET /api/briefing-files提供轻量、分页的粗读下载索引：每日保留最近有内容的汇报，每次历史回查单独列出；直接读取reports，不因任务日志移入回收站或永久清理而隐藏文件。文档下载默认粗读PDF标签，精读输出保留在精读文件标签。

官方会议范围独立于arXiv/GitHub的日期窗口。conference_year_limit默认3（届数，含双年会），conference_scan_seconds默认60秒/来源；conference_detail_limit默认0表示不设篇数限制，不再硬截为3/15篇。HTML论文集以scope指纹+page_offset/detail_offset续查，标题弱匹配也可进入摘要获取；来源错误保留已取得资料并停在失败位置。OpenReview按已发现的年度录用组连续翻页，API v2来源身份与录用检查不降级。覆盖记录range_kind=conference_editions及edition_years，时长耗尽只标待续，不宣称穷尽。

GET /api/task-history增加history_days、report_revision、reviewed_count；GET /api/jobs/{id}增加coarse_report轻量链接。独立#tasks恢复主导航，旧#papers?tab=tasks兼容跳转并保留job参数。historical任务结果由GET /api/history-reports/{job_id}按任务读取，配套export/open-folder/DELETE仅作用于这次结果；#history/{job_id}独立呈现。历史结果不参与日报latest、日期归档列表、日报修订列表或按日删除；daily完成不再自动排回查。任务请求可单独提供history_days，参与幂等校验，同一天不同请求均可执行，仍共享单任务运行队列。

独立回查的来源游标命名空间为plan:{revision}|historical:{history_scan_id}|source|query；新建任务获得新history_scan_id，不继承另一次回查的未完游标或日期窗口。“继续/重试”保留history_scan_id与冻结窗口，并在已有结果时创建新的任务结果，旧结果不变。

Report增加reviewed_items完整粗读快照、reviewed_count及summary.reviewed_count。items仍是优先推荐子集，受近期事件、来源比例和report_limit控制；reviewed_items包含合格的旧文与复查，不受这些展示条件裁剪。JSON/Markdown/PDF和页面均用同一完整快照，旧schema缺字段时只使用其原items，不拼接之后的数据库版本。

采集合并使用Store.upsert_paper(..., candidate=True)，新记录payload.library_state=candidate，列表/搜索/全选/过滤器/status计数排除候选。已在正式库的论文不会被降级；admit_papers(ids,job_id,owner,db=...)在归档写事务内把完整粗读论文标记为reviewed，添加coarse_review来源，不制造内容版本或覆盖用户笔记。历史补检先持久化粗读ID与检查点，再准入。

启用screen/classify时，准入要求已校验的screen.overview及classify.tags，只有原始摘要或规则标签不计完成。按report_limit挑选并以MAX_PAPERS分批，持久化每批结果且共享任务调用预算；刷新会重新处理未完成的未变化候选。selection.pending_review_count仅计本轮选择但未完成的论文。admit_papers硬性检查本任务已保存的reports.reviewed_items包含全部待入库ID，缺失则整批拒绝；daily和historical均先保存各自结果再入库，coarse_review.report_kind区分来源。旧库启动时执行一次来源核对，不符合要求的移回候选，不删笔记、精读、文件或内容版本；回收站不变。

POST /api/reports/{today}/reconcile-library对当前正式库建立新的粗读修订，仅使用已有资料，不发网络/模型请求。内容指纹幂等，保留旧修订，活动任务返回409，历史日期不能拼入未来库状态。索引接口只返回reviewed_count而不发送reviewed_items全集。

永久删除引用检查覆盖reports.reviewed_items，即使某篇未列入items推荐，也保留仍被历史粗读引用的证据目录。
