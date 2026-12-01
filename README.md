# ResearchHub · 研究工作台

在本机完成论文收集、每日粗读、按需精读与研究文档生成。研究方向、检索来源、提示词和文档模板均可在界面编辑。

## 工作流程

1. **今日汇报**：按研究主题检索，整理摘要、介绍、关键词与分类标签，完成后自动保存到历史归档。
2. **论文库**：搜索和筛选收录论文，维护笔记、收藏、稍后阅读，支持批量整理和回收站。
3. **主动精读**：挑选需要深入阅读的论文后，再读取正文并分析方法、实验与局限。
4. **文档与下载**：按论文下载中文解读 PDF、中文译文 PDF、LaTeX/Beamer 汇报演示 PDF 和可编辑源码。

每日粗读不会自动生成全文翻译或演示稿。粗读 PDF 按封面一页、目录一页、每篇论文一页排版。推荐数量不足时说明实际筛选原因；新日报限制 arXiv 与 GitHub 合计不超过最终推荐数量的 50%，其他来源不足时保留缺额。

## 界面

支持浅色、深色和跟随系统，适配桌面和窄窗口。任务记录与文档下载集中管理，说明收在标题旁的“！”中。

![论文库](project/docs/images/library.png)

![常规设置](project/docs/images/settings.png)

截图使用隔离的合成演示数据，不包含个人论文库或 API 密钥。

## 从源码启动

需要 **Python 3.12**、**Node.js 24** 和 Git。以下命令在 Windows PowerShell 中执行：

```powershell
git clone https://github.com/CXY-Olaf/ResearchHub.git
cd ResearchHub/project
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe scripts\desktop.py
```

启动后自动打开实际使用的本机地址，默认 `http://127.0.0.1:5201`。网页“API 接口”中配置模型；无需把密钥写入源码。仅运行 API 和 worker 时可使用 `scripts/run.py`。

**生成 PDF 还需要本机可用的 XeLaTeX、中文字体与相应宏包；演示稿使用 Beamer。** 环境状态可在“设置 → 文档模板 → 文件生成检查”查看。生成模型支持兼容 OpenAI 的接口，也可按配置使用本机已登录的 Codex CLI。

## 数据与配置

- `data/` 保存本机数据库、论文、归档、文档、笔记与加密模型配置，首次运行自动创建，仓库不附带用户资料。
- Windows 密钥使用当前用户的 DPAPI 加密；更换用户或电脑后需重新输入。
- `project/config/` 只提供默认主题、来源、分类和运行参数，实际研究方案可在设置中增删改。
- 已保存的归档保留对应修订，后续精读与文档独立保存，不回写旧日报。
- 打开界面不会自动检索、调用付费模型或安装定时任务。

## 验证与构建

在 `project` 中运行：

```powershell
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

GitHub Actions 在 Windows 和 Ubuntu 上运行无凭据的单元测试与前端构建，不调用真实模型。浏览器视觉与交互验收使用隔离数据库，见[测试说明](project/tests/README.md)和[界面规范](project/frontend/UI_DESIGN.md)。

Windows 本地构建桌面 EXE：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

仓库只发布源码与必要资源；EXE、运行数据、依赖环境、缓存和测试输出不提交。

## 项目结构

```text
project/
  backend/     FastAPI、worker、数据库迁移与 LaTeX 模板
  frontend/    React、TypeScript、Vite 与设计规范
  config/      默认研究主题、来源和分类
  prompts/     分析提示词
  schemas/     模型输出校验
  scripts/     启动、备份与构建
  tests/       后端、前端、浏览器测试
  docs/        使用、架构、接口与运维说明
```

## 文档

[使用手册](project/docs/USER_MANUAL.md) · [开发说明](project/README.md) · [架构](project/docs/ARCHITECTURE.md) · [接口](project/docs/CONTRACT.md) · [运行与备份](project/docs/OPERATIONS.md)

LaTeX/Beamer 模板包含第三方组件，相应许可保留在 [模板许可证](project/backend/latex/LICENSE) 中。
