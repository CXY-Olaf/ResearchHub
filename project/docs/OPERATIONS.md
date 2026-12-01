# 运行与备份

日常双击根目录 ResearchHub.exe，后台启动后自动打开浏览器。网页右上角提供“重启程序”和“退出程序”，无需额外控制窗口；关闭网页不会停止后台。网页启动与服务启动均不新建检索任务，没有默认定时任务。

## API 接口

网页支持添加、编辑和二次确认删除。保存立即作用于下一个调用；空白密钥保留已有值，显式清除才删除。删除整个接口同时清除地址、模型和密钥，不删除研究资料。有活动任务时禁止修改连接。

支持 OpenAI 兼容 Chat Completions，或已安装并登录的本机 Codex CLI。保存配置不证明接口可用；使用文档内的诊断可发送一次小调用，可能产生费用。密钥是 Windows 当前用户 DPAPI 密文，不回显，换电脑或 Windows 用户后重新输入。

## 日期与恢复

报告按点击时确定的上海日期归档：data/reports/YYYY/MM/YYYY-MM-DD/。同日刷新追加不可变修订，次日更新论文不改变旧日报。论文、证据、笔记和用户分类跨日期复用。

worker 每8秒续租，租约45秒。硬退出后重启会等待租约到期，再从检查点恢复。失败/取消可重试；已成功归档的部分报告通过检查新增产生新修订。模型请求前保存保守预算预留，恢复时不重置预算。来源失败不推进成功水位，分页截断保留待续游标。

报告先入数据库再写文件，写入中断可在重启时重建。不要手工删除 papers、evidence、reports、cache/http、SQLite WAL/SHM 文件来清缓存。

## 备份

先停止程序，在project目录运行：

```powershell
.\.venv\Scripts\python.exe -m scripts.backup backup ..\backups\snapshot
```

备份目录必须在工作区且不能覆盖已有目录。包含论文、原始证据、报告、笔记和加密模型配置。备份是私人运行资料，已被 Git 忽略，不提交到代码仓库。

恢复到新空目录，先设置 RESEARCH_DATA_DIR 为其绝对路径，再运行 scripts.backup restore。确认内容正确后再使用恢复目录，工具拒绝覆盖非空数据。日志在 data/desktop-*.log，故障记录在 data/desktop-error.log。


任务事件、检查点、源分页游标和模型调用预留均以SQLite为准，重启不依赖jobs目录的旧JSON镜像。新版停止重复写这些镜像；desktop日志继续用于启动故障诊断。

升级只执行schema_migrations中尚未记录的SQL，每个文件有独立事务并支持进程并发启动。新增迁移采用递增英文文件名；已经发布的迁移不要改写，需要变更时追加新编号。备份应保留整个数据库及其一致性，不只复制schema_migrations表。


默认网页5201，分离开发前端5201、API5202，统一配置在config/runtime.json。EXE遇占用不会停止其他程序；会自动打开实际地址，并记录在data/desktop-runtime.json。
