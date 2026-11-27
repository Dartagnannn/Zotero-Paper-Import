---
name: zotero-paper-import
description: Find a paper's full-text PDF from its title, DOI, or arXiv ID/link, prioritizing the verified journal or proceedings version of record. Archive the PDF in a configurable directory with a bilingual filename, import it into Zotero on Windows, and optionally use the Zotero PDF2zh Compare menu after the original is verified and service use is approved. Use for requests like 找这篇论文并入库 or DOI 下载归档, not for citations or standalone literature searches.
---

# 论文查找与 Zotero 归档

一次请求可有多篇。分别处理，某篇不确定时继续处理其他篇。脚本与 `SKILL.md` 同目录下的 `scripts/` 中；用 `python`，命令前设置 `$env:PYTHONUTF8='1'`。在当前聊天的 `work/` 内为每篇创建独立工作目录，用于保留 `paper.json` 和下载进度。以下 `JOB` 表示该目录的绝对路径。归档目录由本机配置决定，默认 `~/Documents/Original_pdf`；参考 [配置和安装说明](README.md)。只查找或归档时无需连接 Zotero，可直接使用 discover、fetch 和 archive。

1. **认准文章并查正式发表记录。** `paper.py discover '标题、DOI 或 arXiv ID/链接' --job 'JOB'`。正式 DOI 必须精确匹配；arXiv 和其他预印本 DOI 默认是检索线索。优先找同一论文的期刊或正式会议论文集版本（含出版社标明的在线正式版）。脚本先查预印本登记的正式版 DOI，缺少关联时按原题及作者查正式记录；仍要查 arXiv 的 `Journal reference` / `DOI`、出版社、会议官网或正式论文集。改题或作者变动时用出版方信息或版本关联互证；区分后续扩展论文、勘误、同名论文和未正式发布的会议投稿。多个候选不能确认时，请用户选择。核准正式 DOI 后用它在独立 `JOB` 中重跑；无 DOI 的正式会议论文，可从已确认关联的预印本用 `discover ... --proceedings-url '论文集页面' --proceedings-venue '会议名' --proceedings-year YYYY` 登记，改题才加 `--proceedings-title '正式题名'`。明确只要 arXiv 预印本时才加 `--keep-preprint`（支持指定 `vN`）。
2. **按版本找全文：正式版 → 作者录用稿 → 预印本。** `zotero_import.py inspect --job 'JOB'` 可查已有 PDF 和实时收藏夹；同步尚未落地的附件不算本地 PDF。检查 `archive_dir`；已核验的同版文件可重用，已有预印本不应结束正式版查找。`paper.py fetch --job 'JOB'` 探测 DOI、出版社、开放获取索引、PMC 和仓储链接。只找到较早版本或未确认版本时，继续查正式题名与 DOI、出版社或会议官网、作者或机构仓储，以及用户已有的图书馆访问；尊重登录、订阅和访问控制。把授权浏览器下载的全文用 `--file '路径' --version published|accepted|preprint|unknown` 接回流程，或用 `--url 'HTTPS URL' --version ...` 补查。`published` 需要有出版方或可信全文来源的版本证据；有正式题录或 PDF 印有正式 DOI 未必是正式版。拒绝登录页、摘要、补充材料、损坏 PDF 或题录不符的 PDF。扫描版可核对题名、作者、DOI 和正文后用 `--verified-manually --file ...`，并说明。正式全文不可得时，用已核验的次选版本，并标明「已发表但正式全文未获取」或「尚未核实正式发表」；两版改题导致预印本无法匹配时另建 `JOB` 核验。全部失败时列出查过的来源；未经用户另行要求，不创建只有题录的条目。
3. **存档并命名。** `paper.py archive --job 'JOB' --title-zh '自然准确的简体中文译名'`。默认 `中文译名 (原文标题).pdf`，原题为中文时用原题；转换 Windows 禁用字符。已存在的同文存档可用 `--reuse '存档目录内已核验的文件'`，不重命名旧文件或覆盖任何文件。多个版本以实际文件内容区分。档案始终留在 `archive_dir`。
4. **归类并导入。** 用第 2 步的实时收藏夹名和同类条目判断。明确指定时以用户为准；依据使用者实际存在的收藏夹，明显匹配时可直接归类。多个收藏夹都合适时，先归档，再请用户选择。按正式 DOI、预印本 DOI、两版题名和作者查重；只有旧预印本条目时，先报告并问用户如何处理，避免重复建条目或擅改 DOI。运行 `zotero_import.py import --job 'JOB' --collection KEY`（明确放文库根目录可传 `root`）。有多个候选时核对后用 `--item-key KEY` 指定原条目。用户只要求补 PDF 时，用 `zotero_import.py import --job 'JOB' --attach-only --item-key KEY`，只补挂，不新建题录，也不改标题、DOI 或收藏夹。同题名的旧预印本不算已挂正式版；可向核实的正式条目补挂正式版，保留旧附件。若确认旧附件就是所需版本，优先用它作为 `fetch --file` 的输入，避免重复挂载。
5. **核验原文。** 脚本返回 `complete: true` 才能报告「原文已入库」。它读回 Zotero 的父条目和实际附件，用 PDF 引擎打开并渲染首尾页；按已核验版本归档时，核对附件和归档的 SHA-256。给出原题、期刊或会议名、正式 DOI（如有）、实际 PDF 的来源及版本、归档路径和收藏夹。只有录用稿或预印本时明确标注。脚本核验文件不等于已在内置阅读器打开或已同步到云端。
6. **可选后台中英对照。** 用户要求生成对照版时，优先按 [PDF2zh-next 后台流程](references/pdf2zh-background.md) 执行。核对用户服务授权、可能费用及实际配置后，用官方命令行生成左右双语 PDF，再通过 Zotero 本地 API 挂回原条目并验证。用户明确需要插件或后台方式不适用时，可以按 [PDF2zh 插件流程](references/pdf2zh-compare.md) 执行。已有合格对照版直接复用；调用结果不明先核对，避免重复费用。仅有 compare_complete: true 才报告对照成功，失败则如实报告并保留原文。

写入只用 Zotero 10 支持的、经授权的本地 API（`127.0.0.1:23119`）。首次写入前提示用户：若出现「Codex · 论文查找与 Zotero 归档」授权弹窗，在 Zotero 桌面窗口选择「始终允许」。授权由当前 Windows 用户加密保存。未获得授权时停住并告诉用户在哪个窗口操作；不要切换到 Connector 绕过弹窗，也不要直接改 Zotero 数据库。

失败时保留 `JOB` 和归档，按脚本 `stage`、`summary` 与 `next_step` 回报，例如「仅归档」「题录已存在，PDF 未挂或未通过验证」。超时后读回状态，再重跑同一 `JOB`，复用原条目和已预留的附件，避免重复创建。Zotero 未运行或接口不可用时，先确认已启动 Zotero 10 并启用本地 API。不要输出授权密钥。
