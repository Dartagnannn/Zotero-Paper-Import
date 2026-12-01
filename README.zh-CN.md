<p align="center"><strong>简体中文</strong> | <a href="README.md">English</a></p>

# Zotero Paper Import

**一个面向科研人员的 Codex Skill，将论文检索、正式版本优先下载、PDF 核验、双语命名和 Zotero 文献管理串成完整流程。** 输入论文标题、DOI、arXiv ID 或出版页即可开始，也支持一次处理多篇论文。

![Windows](https://img.shields.io/badge/platform-Windows-blue)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![Zotero](https://img.shields.io/badge/Zotero-10-red)

## 核心功能

| 功能 | 说明 |
| --- | --- |
| 多来源检索 | 查询 Crossref、DataCite、Europe PMC、OpenAlex 和 Semantic Scholar，并在可用时查询 Unpaywall。 |
| 正式版优先 | 即使输入 arXiv，也先查期刊或正式会议论文集，核对作者、题名及版本关联。正式全文不可得时依次考虑录用稿和预印本，报告具体版本。 |
| 全文核验 | 检查 PDF 可读性、标题或 DOI 和正文，过滤登录页、摘要、勘误及补充材料。无法自动确认时支持人工核验后接回流程。 |
| 双语标题与归档 | 使用「中文译名 (原文标题).pdf」命名归档文件，新建 Zotero 题录写入完整双语标题并通过本地 API 读回核验。 |
| Zotero 管理 | 查重、根据现有收藏夹归类、导入题录和附件，支持已有题录补挂原文。 |
| 入库验收 | 从 Zotero 读回父条目与附件，核对 PDF 内容和可读性。未通过验收时明确报告失败阶段。 |
| 可选中英对照 | 优先使用 PDF2zh-next 官方 CLI 后台生成左右中英对照 compare 附件，保留原文并核验结果；亦可使用插件菜单。 |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/zotero-paper-import-workflow-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/zotero-paper-import-workflow-light.png">
    <img alt="Zotero Paper Import 工作流程" src="assets/zotero-paper-import-workflow-light.png" width="100%">
  </picture>
</p>

## 解压和安装

1. 安装 [Windows Python 3.11 或更新版本](https://www.python.org/downloads/windows/)和 [Zotero Desktop 10](https://www.zotero.org/download/)。需要 Windows 10/11 和可由当前用户写入的本地归档目录，推荐 NTFS。用同一个 Python 安装 PDF 依赖：`python -m pip install 'PyMuPDF>=1.24'`（[安装说明](https://pymupdf.readthedocs.io/en/latest/installation.html)）。从 Codex 运行时也用这个 Python；若 `python` 不在 PATH，可以在命令中写解释器的绝对路径。
2. 克隆本仓库，或点击 GitHub 上的 **Code → Download ZIP** 并解压。将仓库内容放入 Codex 技能目录下名为 `zotero-paper-import` 的文件夹。对使用 Codex Home 的本地安装，放在 `$env:CODEX_HOME\skills`；未设置该变量时可使用 `$HOME\.codex\skills`。如果只想在一个工作区使用，也可放在该工作区的 `.agents\skills\zotero-paper-import` 下。最终应是 `…\skills\zotero-paper-import\SKILL.md`，避免多套一层同名目录。见 [Codex 技能文档](https://developers.openai.com/codex/skills)。
3. 在 Codex 新聊天输入 `用 $zotero-paper-import 查找 DOI <你的 DOI>，归档原文并导入 Zotero`。如果技能没有出现，核对上一步的目录并重新打开 Codex。也可以在解压后的技能目录直接运行下面的命令行示例。如果只需检索、下载、核验及归档，可以不安装 Zotero。

## 配置自己的归档目录

不配置时，默认保存到 `~/Documents/Original_pdf`。如果你用 OneDrive、重定向的“文档”或其他磁盘，建议填实际绝对路径。把包内的 `settings.example.toml` 复制为 `%LOCALAPPDATA%\Codex\zotero-paper-import\settings.toml`，再编辑。例如：

```toml
archive_dir = 'D:/Papers/Original_pdf'
```

若想把配置放在别处，为启动 Codex 的进程设置环境变量 `ZOTERO_PAPER_IMPORT_CONFIG`，直接指向该 TOML 文件的绝对路径。也可在 PowerShell 测试时设置：`$env:ZOTERO_PAPER_IMPORT_CONFIG = 'D:/Papers/settings.toml'`。路径用正斜杠或 TOML 单引号；脚本支持 `~` 和 `%APPDATA%` 这类变量。按自己的路径填写即可，配置文件不填任何密钥。不要转发你的实际 `settings.toml`、授权文件或任务目录。

## Zotero 首次授权

打开 Zotero，在 **设置 → 高级** 启用“允许本机其他应用与 Zotero 通信”。确认使用 Zotero 10、本地地址为 `http://127.0.0.1:23119`；这套脚本操作的是当前桌面 Zotero 的个人文库。单纯检查或查重只读，不需要授权。第一次入库时，切到 Zotero 桌面窗口，核对「Codex · 论文查找与 Zotero 归档」弹窗，由你自己选择「始终允许」才可完成多步写入。若拒绝或超时，先检查是否已经落盘或创建题录，再用同一任务目录重跑。授权在本机用 Windows DPAPI 保护，不存进技能或 ZIP。见 [Zotero 本地 API 说明](https://www.zotero.org/support/dev/web_api/v3/local_api)。

## 常见用法

- 有 DOI 或标题：`用 $zotero-paper-import 查找这篇文章并入库：<DOI 或完整标题>`。不确定收藏夹时先归档，再选收藏夹。
- 有 arXiv 链接：`用 $zotero-paper-import 找这篇论文正式发表的版本，归档并入库：https://arxiv.org/abs/1810.04805`。如果正式版不能获取，明确报告替代版本。
- 只需要 PDF：`用 $zotero-paper-import 查找并归档这篇论文的正式版全文，暂不导入 Zotero`。
- 已有题录：`复用原题录，只补原文 PDF 到这条；不要改字段或分类`。重复执行先检查已有附件。归档目录里的文件和 Zotero 附件是不同的验收项。
- 需要对照：`原文入库后再做 PDF2zh 的「双语对照」compare`。原文单独可用；生成的对照版是同一题录下的另一个文件。对照失败不会回滚原文。

从技能目录运行下列 PowerShell 命令时，将 DOI、译名和收藏夹键替换为实际内容。`inspect` 不写文库；`import` 会写入 Zotero。

```powershell
$env:PYTHONUTF8 = '1'
python scripts/zotero_import.py inspect
$job = Join-Path (Get-Location).Path 'work/paper-01'
python scripts/paper.py discover 'https://arxiv.org/abs/1810.04805' --job $job
python scripts/paper.py fetch --job $job
python scripts/paper.py archive --job $job --title-zh 'BERT：深度双向 Transformer 的语言理解预训练'
python scripts/zotero_import.py inspect --job $job
python scripts/zotero_import.py import --job $job --collection root
```

要放到具体收藏夹，把 `root` 改为 `inspect` 输出中的收藏夹键。只补附件则改用 `python scripts/zotero_import.py import --job $job --attach-only --item-key <现有条目键>`。如果浏览器已拿到可合法获得的全文，使用 `python scripts/paper.py fetch --job $job --file 'D:/Downloads/article.pdf' --version published`，按实际版本填写，之后归档、导入。

如明确需要原始预印本，可在独立任务目录中用 `discover 'arXiv:1810.04805v1' --keep-preprint --job <任务目录>`。无正式 DOI 的会议论文需要核对官方论文集后使用 `--proceedings-url`、`--proceedings-venue` 和 `--proceedings-year`。如正式题录已有旧预印本附件，先核对版本再补正式 PDF。已有单独的预印本题录时，应确认是否保留两版记录。

开放索引和出版社可用性因论文和网络而异。`OPENALEX_API_KEY` 和 `UNPAYWALL_EMAIL` 为可选的本地环境变量，各服务的规则及可用额度以其官方说明为准。可利用自己的图书馆授权，无法取得全文时报告已尝试的来源。

## 可选：PDF2zh 中英对照

优先使用 [后台命令行流程](references/pdf2zh-background.md)。安装 [PDF2zh-next](https://pdf2zh-next.com/)，准备自己的翻译服务配置。通过环境变量指定可执行文件、TOML 文件及服务，运行 zotero_background_compare.py。此方式无需 Computer Use 或启动 Zotero 插件 Server，Zotero 桌面应用仍需运行以使用已授权的本地 API。当前后台实现验证了 PDF2zh-next 2.9.0 配合 OpenAI 服务。其他服务需另行核对支持方式。

### 可选的插件菜单路径

从 [Zotero PDF2zh 官方发布页](https://github.com/guaguastandup/zotero-pdf2zh/releases/tag/v4.1.8)单独安装插件和 Server。此分享版核对过 **插件 4.1.8 + Server 4.1.7** 的菜单、健康检查和对照结果；遇到其他版本时需要重新核对，脚本不会猜测或强行运行。用 [Zotero profile 定位说明](https://www.zotero.org/support/kb/profile_directory) 找到当前运行的 profile（它不是 Zotero PDF 数据目录）。将插件指向本机 Server，例如 `http://127.0.0.1:8890`，语言由你在插件中设置为英文到简体中文或中文。

在本地 `settings.toml` 取消并填写 `[pdf2zh]` 下的 `profile_dir`、`output_dir`（Server 的实际 `translated` 路径）和 `port`。默认推荐先用上游说明手动启动 Server。如果需要由工作流启动，可用自己的已检查 `.bat` 或 `.cmd`，填写 `launcher_path`，并把 `(Get-FileHash -LiteralPath 'C:/Tools/PDF2zh/start-server.bat' -Algorithm SHA256).Hash` 的结果写入 `launcher_sha256`。先读懂启动器再计算哈希，确保它指向可信的本机服务并监听回环地址。不要把密钥写进启动器。服务已经健康运行时不会重复启动；启动器内容变化会拒绝执行。

使用 `python scripts/zotero_compare.py inspect --job $job` 查重并核对当前服务。只有你已明确同意本次或既定范围内的服务使用、可能费用及服务自身配置写入，才运行 `python scripts/zotero_compare.py arm --job $job --approved-live-translation`。然后只选原文 PDF 子附件，右键 **PDF2zh → 双语对照** 一次，再运行 `python scripts/zotero_compare.py verify --job $job`。已有结果会直接核验复用。未见产物先看任务状态，不要重复点击。详见 [对照流程](references/pdf2zh-compare.md)。

原文导入无需使用翻译服务。`compare` 是左右中英对照，不是纯中文 `mono`，也不是 `crop-compare`。新翻译可能将内容发送到你设置的服务并产生用量费用；本地运行 Server 不代表翻译免费。Server 4.1.7 处理原文时可能更新它自己的配置文件，冷启动可能迁移默认项。既不接受可能费用也不接受服务写配置时，可以只做原文入库。

## 常见故障

| 现象 | 怎么查 |
| --- | --- |
| `ModuleNotFoundError: pymupdf` | 用运行脚本的同一个 Python 安装 PyMuPDF。 |
| Zotero 连不上、403 或授权没弹出来 | 确认 Zotero 10 在当前桌面运行并启用本地 API；将 Zotero 窗口切到前台，核对授权弹窗。不要改走 Connector 绕过授权。 |
| 归档失败、路径找不到或硬链接不支持 | 确认 TOML 使用绝对路径或 `~`，目录可写且在本机 NTFS 上；查看是否有同名文件。 |
| 找不到可核验全文 | 摘要、登录页或补充材料不能当全文；可通过图书馆或出版社官网下载，再用 `fetch --file` 接回。 |
| 已归档或已有题录，但 Zotero 未见 PDF | 用 `inspect --job` 读回，按原任务目录重跑或用 `--attach-only`，不要建重复题录。 |
| Compare 未就绪、没有菜单、产物不可读 | 核对当前 profile、插件/Server 版本、Zotero 桌面菜单、本地端口及输出目录；查看插件进度或错误，避免盲目重提。原文可继续阅读。 |

包内只有技能说明、脚本及无秘密的配置示例。插件、模型、第三方程序、文库、论文和授权都由使用者在自己机器上准备。

## 文件结构

- `SKILL.md` 为 Codex 的入口和工作流。
- `scripts/paper.py` 负责题录发现、版本选择、全文验证及归档。
- `scripts/zotero_import.py` 负责本地 Zotero 架构的读写和附件验收。
- `scripts/zotero_background_compare.py` 负责 CLI 后台翻译及通过 Zotero API 挂载和核验。
- `scripts/zotero_compare.py` 负责插件服务检查和对照产物验证。
- `scripts/settings.py` 与 `settings.example.toml` 提供本机路径配置。
- `references/pdf2zh-compare.md` 说明插件菜单、授权及失败恢复。

## License

本项目代码采用 [MIT License](LICENSE)。PyMuPDF 等外部依赖适用各自的许可条款，PyMuPDF 提供 AGPL 及商业许可选项。本文献工作流不授予论文全文的再传播权。上游依赖请通过官方渠道安装。
