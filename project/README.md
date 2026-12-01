# 开发说明

项目总体说明见上一级 README.md。日常程序为上一级 ResearchHub.exe，正式资料为上一级 data。

## 本机环境

Python 依赖统一在 requirements.txt。新环境运行 `python -m venv .venv`，再执行 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`，一次安装应用、测试和手动构建所需工具，不再区分多份清单。前端依赖由 package.json 和 package-lock.json 管理，执行 `npm.cmd --prefix frontend ci` 即可。

新环境使用独立 .venv，安装 requirements.txt 即可；本机已有虚拟环境不会进入 Git。

## 运行与测试

```powershell
.\.venv\Scripts\python.exe scripts\run.py
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

workspace.json 指向上一级工作区，启动器保持既有 data/... 相对证据路径有效。pytest 配置在 pyproject.toml，默认只收集 tests，所有缓存和临时文件进入 tests/.artifacts。测试默认隔离正式模型配置与环境密钥。

## 手动端到端验证

需要 Playwright Chromium：

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m tests.e2e.desktop
.\.venv\Scripts\python.exe -m tests.e2e.management
.\.venv\Scripts\python.exe tests\e2e\browser_ui.py
.\.venv\Scripts\python.exe tests\e2e\api_form.py
.\.venv\Scripts\python.exe -m tests.e2e.daily_report
```

- desktop：独立测试数据库与本地模型 HTTP fixture，验证网页保存、加密、批量收藏/回收站、归档文件删除、模板绑定和重启；不使用生产密钥。
- management：启动隔离源码后端，真实浏览器写入24篇合成夹具，验证分页全选、删除与恢复、归档删除、模板草稿/确认接入；不访问真实模型。
- browser_ui：本地服务的只读页面检查，不创建任务。
- api_form：浏览器拦截的表单契约验证，不修改真实配置。
- daily_report：默认只读现有日报；--generate / --refresh 会进行真实检索。
- tests.e2e.reading：--extract-only 只提取真实正文；省略该参数会使用配置的模型，可能产生费用。

## 打包

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

先停止正在使用的启动器。中间文件位于 build，发行程序复制到上一级 ResearchHub.exe。程序仅打包明确列出的网页、默认配置和资源，不包含 .env、data、测试或本机密钥。

正常维护只需要修改源码并运行测试，不需要生成额外的包。Git 忽略规则排除正式 data、密钥、EXE、依赖目录和测试输出。GitHub 工作流只运行无凭据的测试和前端构建。

用户手册正文仅维护 docs/USER_MANUAL.md，由 GET /api/manual 提供给前端。页面保留操作与简短状态，详细提示写入手册。整体架构决策与当前边界见 docs/ARCHITECTURE.md。


## 端口

日常EXE和源码同源模式默认打开 http://127.0.0.1:5201。统一端口配置在config/runtime.json。EXE遇到占用时使用系统分配的空闲端口，启动器和自动打开的网址显示实际值，不停止其他项目。

需要前端热更新时，分别运行两个终端：

```powershell
.\.venv\Scripts\python.exe scripts\run.py --port 5202
npm.cmd --prefix frontend run dev
```

开发网页仍为5201，后端5202。Vite的strictPort禁止静默换到旁边的端口。请不要同时运行同源模式或EXE与这个开发模式，以免同时使用同一个资料库和worker。
