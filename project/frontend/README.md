# 前端开发

React + TypeScript + Vite，中文界面，真实数据与任务状态来自后端 `/api`。

在 `project` 下先构建前端，再使用 `scripts/desktop.py` 启动同源服务。开发热更新时，分别运行：

```powershell
.\.venv\Scripts\python.exe scripts/run.py --port 5202
npm.cmd --prefix frontend run dev
```

开发网页为 `http://127.0.0.1:5201`，代理 API 到 `5202`。端口定义在 `config/runtime.json`，严格检查占用；不要同时运行使用同一资料库的桌面实例与开发 worker。

主导航为今日汇报、历史归档、论文库、文档与下载、API 接口和设置。任务与来源位于论文库，帮助与桌面重启/退出位于左下角。

`src/design-tokens.css` 管理视觉变量，`src/ui-system.css` 统一控件与主题。通用组件包括 `HelpHint`、`ConfirmAction`、`LoadingState` 和 `EmptyState`，设计与视觉回归见 [UI_DESIGN.md](UI_DESIGN.md)。

```powershell
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m tests.e2e.ui_audit
```

测试和截图保存在被忽略的 `tests/.artifacts/`。网页不会自动执行模型测试；模型配置密码框不回显密钥，留空保存会保留已有密钥。来源外链只允许 HTTP/HTTPS，Markdown 不执行原始 HTML。
