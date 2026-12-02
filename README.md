# ResearchHub · 研究工作台

[![Windows](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square)](#快速开始)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/windows/)
[![Node.js 24](https://img.shields.io/badge/Node.js-24-417E38?style=flat-square&logo=nodedotjs&logoColor=white)](https://nodejs.org/en/download)
[![CI](https://github.com/CXY-Olaf/ResearchHub/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/CXY-Olaf/ResearchHub/actions/workflows/ci.yml)

ResearchHub 是一个在电脑上运行的论文跟踪与阅读工具，适合需要持续关注研究进展的学生、研究者和研发人员。输入关注的主题与关键词后，可以收集相关论文、阅读每日摘要，再挑选值得深入研究的论文，生成中文解读、译文和汇报材料。

使用流程：**设置研究方向 → 收集论文 → 浏览摘要 → 选择精读 → 下载文档**。

## 能用它做什么？

- **跟进研究方向**：从 arXiv、GitHub 和支持的会议来源查找资料，按日期保存汇报。
- **快速判断是否值得阅读**：查看论文基本信息、摘要介绍、相关性与分类标签。
- **整理个人论文库**：搜索、筛选、收藏、记笔记，批量整理论文和阅读状态。
- **导入自己的论文**：批量上传 PDF，检索发表时间、论文来源和代码链接，按研究范围粗读、贴标签，在“我上传的”中管理，再按需选择精读。
- **辅助深入阅读**：获取论文正文，分析研究问题、方法、实验和局限。
- **准备阅读与汇报材料**：生成中文解读 PDF、中文译文 PDF、汇报演示 PDF，并下载可编辑的 LaTeX 源码。

这里的“粗读”是基于标题和摘要的快速介绍；“精读”是在获取正文后进行的进一步分析。你可以先浏览每日粗读，再决定哪些论文需要精读。

![论文库：集中查看论文介绍、标签与阅读状态](project/docs/images/library.png)

<details>
<summary>查看设置界面</summary>

![常规设置](project/docs/images/settings.png)

</details>

截图使用演示数据。界面支持浅色、深色和跟随系统主题。

## 快速开始

当前桌面启动器面向 **Windows**，以下步骤使用 PowerShell。仓库提供源码安装方式。

### 1. 准备环境

| 环境 | 使用版本 / 要求 | 用途 |
| --- | --- | --- |
| [Python](https://www.python.org/downloads/windows/) | 3.12 | 运行后端和桌面启动器 |
| [Node.js](https://nodejs.org/en/download) | 24，包含 npm | 安装和构建网页界面 |
| [Git](https://git-scm.com/install/windows) | 可在终端执行 `git` | 下载项目源码 |
| 模型接口 | 支持项目所需结构化 JSON 输出的 OpenAI 兼容接口 | AI 摘要分析、精读和文档内容生成 |
| XeLaTeX | 仅生成 PDF 时需要 | 将文档排版为 PDF |

安装前三项后，重新打开 PowerShell，确认版本：

```powershell
python --version
node --version
npm.cmd --version
git --version
```

请确认 `python` 指向 Python 3.12，`node` 为 24.x。暂时没有模型接口或 LaTeX 环境，也可以先完成安装并打开界面。

### 2. 下载源码并安装依赖

```powershell
git clone https://github.com/CXY-Olaf/ResearchHub.git
cd ResearchHub/project

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

这些命令会创建独立的 Python 环境、安装依赖并构建界面，不需要提前准备数据库或论文文件。

### 3. 启动应用

仍在 `ResearchHub/project` 目录中执行：

```powershell
.\.venv\Scripts\python.exe scripts\desktop.py
```

启动器会自动打开应用窗口。默认地址为 `http://127.0.0.1:5201`；端口被占用时，会使用其他空闲端口并打开正确地址。看到“今日汇报”“论文库”“设置”等导航，即可开始配置。

以后使用时，进入同一目录再次运行这条启动命令即可。退出应用可点击左下角电源图标。

### 4. 配置模型接口

在应用中打开 **API 接口 → 添加接口**，填写以下内容：

| 设置项 | 如何填写 |
| --- | --- |
| 执行方式 | 选择“OpenAI 兼容接口” |
| 接口地址 | 模型服务提供的 API 基础地址；是否包含 `/v1` 以该服务的要求为准 |
| 模型名称 | 服务提供的模型 ID |
| API 密钥 | 对应服务的密钥；本地免密接口可留空 |

点击“保存并生效”。密钥在界面中填写即可，无需修改源码。也支持选择本机已登录的 Codex CLI 作为模型调用方式。

如只想先体验资料收集，可以选择“仅资料汇报”；这种模式不会进行 AI 精读或生成 AI 文档内容。AI 调用的费用取决于所用模型服务，使用前可在“设置 → 常规”调整单次任务的调用次数与时间预算。

## 生成第一份研究汇报

### 设置你想关注的内容

打开 **设置 → 研究方案**：

1. 在“研究主题”中添加自己的方向，删除不需要的默认主题。
2. 填写主题名称、关注的问题和检索关键词。
3. 在“检索来源”中选择相关平台与会议，然后点击“保存研究方案”。

例如，关注视频长期记忆时，可以填写：

| 项目 | 示例 |
| --- | --- |
| 主题名称 | 视频长期记忆 |
| 关注的问题 | 模型如何保留过去的视频信息，并在后续问答中使用 |
| 检索关键词 | `video memory, long-term memory, streaming video understanding` |

默认主题偏向音视频与多模态研究，首次使用时请先按自己的方向调整。关键词可填写中英文；搜索式由程序生成，不需要编辑 JSON。配置模型后，也可以在“AI 帮我设置”中用自然语言生成方案草稿，再检查并保存。

### 收集并阅读

1. 打开 **今日汇报**，点击“生成今日汇报”。
2. 等待任务完成；进度与来源状态可在 **论文库 → 任务与来源** 查看。
3. 在汇报中浏览论文介绍，感兴趣的论文可点进详情；汇报 PDF 保存到 **文档库**，任务记录保存在 **任务进度**，收录的论文保存在 **论文库**。
4. 之后使用“检查新增”补查新增或变化资料，已有汇报继续保留。

推荐篇数是目标上限，实际结果可能更少。相关性筛选、重复资料、来源访问情况和检索预算都会影响数量；页面会说明本次结果与缺额原因。

当前还有一项来源比例规则：**arXiv 与 GitHub 合计最多占最终推荐数量的 50%**。如果只有这些来源有合适结果，其他来源不足，汇报可能不足额或没有推荐论文；已收集的资料仍可在论文库中查看。

## 精读与文档下载

在 **论文库** 找到一篇论文，点击“选择精读”，再选择需要生成的文档。首次使用可以只选一篇；如果尚未安装 LaTeX，也可以取消全部文档选项，先查看精读结果。

| 内容 | 获取位置 | 输出形式 |
| --- | --- | --- |
| 每日与回查粗读 | 文档库 | 粗读 PDF |
| 论文精读结果 | 论文详情 | 正文分析、证据与阅读缺口 |
| 中文解读 | 文档库 | 按问题、方法、实验、局限和复现组织的精读 PDF、LaTeX 源码 |
| 中文译文 | 文档库 | 连续译文 PDF、LaTeX 源码 |
| 汇报演示稿 | 文档库 | 带流程图、结果表与讲稿备注的 Beamer PDF、LaTeX 源码 |

粗读 PDF 包含独立封面、目录，以及每篇论文一页的介绍。任务进度统一显示运行、排队和已结束记录；文档库集中保存粗读与精读文件。列表中的“全选全部”覆盖当前筛选结果的所有分页。

精读先整理全文证据，再组织整篇论证；解读与汇报共用阅读缓存。解读区分论文事实、读者解读和实验建议，实验表保留比较条件与来源。汇报默认按15–20分钟组织，每页一个结论。三类输出的提示词可在“设置 → 文档模板”分别修改，自建模板不会被内置模板升级覆盖。译文和分析范围仍取决于实际获取的正文；无法可靠提取的公式或图像不以模型猜补。

### 准备 PDF 生成环境

可按 [MiKTeX 的 Windows 安装说明](https://miktex.org/howto/install-miktex) 安装 TeX 环境。安装后重新打开终端，确认：

```powershell
xelatex --version
```

除了编译器，还需要中文字体及模板使用的宏包，例如 `ctex`、`fontspec`；演示稿还会使用 Beamer 与 TikZ。缺失的宏包需提前通过 TeX 发行版的包管理器安装，应用编译时不会自动联网安装。

在 **设置 → 文档模板 → 文件生成检查** 查看编译器状态。找到编译器后仍需字体和宏包齐全；若生成失败，可按页面提示查看具体原因。

文档的章节安排、翻译要求、演示结构与排版，可在 **设置 → 文档模板** 修改。演示稿输出格式为 PDF，可下载 LaTeX 源码继续编辑。

## 数据保存在哪里？

首次运行后，项目根目录会创建 `data/`，保存论文库、研究方案、笔记、历史汇报和生成文件。以后启动会继续读取这些资料。

- **备份**：按[运行与备份说明](project/docs/OPERATIONS.md)备份数据。
- **换电脑**：迁移资料时保留完整 `data/`；Windows 保存的密钥与原用户绑定，换电脑或用户后需重新填写。
- **模型请求**：使用外部模型时，任务所需的摘要、正文片段或生成要求会发送给所选服务。
- **启动行为**：打开应用不会自动开始检索，也不会自动安装每日定时任务；任务由你点击发起。

## 常见问题

**没有找到论文，是否安装失败？**

不一定。先检查研究主题是否已保存、来源是否启用，再查看任务记录中的来源状态和日报数量说明。来源访问受限或当期符合条件的资料不足，都可能使结果减少。

**精读是否一定能获取完整论文？**

取决于来源是否提供可访问的正文，以及任务预算。扫描件 OCR、图表视觉核验和公式完整还原尚未覆盖；AI 解读用于辅助阅读，重要结论仍需对照原文。

**没有 LaTeX，可以先用吗？**

可以先使用论文收集、网页阅读和论文库管理。AI 精读另需模型配置，PDF 下载另需可用的排版环境。

**支持 macOS 或 Linux 吗？**

当前桌面启动器和界面中的加密密钥保存依赖 Windows。其他系统尚未提供相同的桌面启动与密钥保存体验；CI 中的跨平台单元测试不代表完整桌面功能均已适配。

## 开发与进一步了解

前端使用 React、TypeScript 和 Vite，后端使用 FastAPI 与 SQLite，文档通过 LaTeX 排版。

在 `ResearchHub/project` 中运行代码检查：

```powershell
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

若要在 Windows 上构建可双击的 `ResearchHub.exe`，先关闭已运行的实例，再执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```

生成的程序位于 `ResearchHub/ResearchHub.exe`。后续双击即可启动，无需再输入 Python 启动命令。

[使用手册](project/docs/USER_MANUAL.md) · [开发说明](project/README.md) · [测试说明](project/tests/README.md) · [界面规范](project/frontend/UI_DESIGN.md) · [接口文档](project/docs/CONTRACT.md)

LaTeX/Beamer 模板包含第三方组件，相应许可见[模板许可证](project/backend/latex/LICENSE)。
