<p align="center"><a href="README.zh-CN.md">简体中文</a> | <strong>English</strong></p>

# Zotero Paper Import

**A Codex Skill for researchers that finds academic papers, prioritizes their published editions, verifies full-text PDFs, organizes them with bilingual filenames, and imports them into Zotero.** Provide a title, DOI, arXiv ID, or publisher link to get started.

![Windows](https://img.shields.io/badge/platform-Windows-blue)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![Zotero](https://img.shields.io/badge/Zotero-10-red)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

## Features

| Feature | Description |
| --- | --- |
| Multi-source discovery | Searches Crossref, DataCite, Europe PMC, OpenAlex, Semantic Scholar, and Unpaywall when available. Supports multiple papers in a single request. |
| Published version first | Looks for the same paper's official journal or conference proceedings edition, even when the input is an arXiv link. Falls back to a verified accepted manuscript or preprint and reports the version actually obtained. |
| PDF verification | Checks readability, paper identity, and extractable content. Filters out login pages, abstracts, corrections, and supplementary materials. Supports manual verification for difficult PDFs. |
| Bilingual titles and archiving | Saves papers with `Chinese title (Original title).pdf` filenames and writes the full bilingual title into new Zotero records. Verifies the displayed title through the local API. |
| Zotero integration | Detects existing records, uses the current library's collections, and imports verified PDF attachments. Supports adding a missing PDF to an existing item. |
| Import verification | Reads back the parent item and actual attachment, checks the file, and reports the stage of any incomplete import. |
| Optional bilingual translation | Uses the official PDF2zh-next CLI to generate a side-by-side English–Chinese PDF in the background, attaches it to the same Zotero item, and verifies it. The Zotero PDF2zh menu is also supported. |

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/zotero-paper-import-workflow-en-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/zotero-paper-import-workflow-en-light.png">
    <img alt="Zotero Paper Import workflow" src="assets/zotero-paper-import-workflow-en-light.png" width="100%">
  </picture>
</p>

## Installation

### Requirements

- Windows 10 or 11.
- [Python 3.11 or later](https://www.python.org/downloads/windows/).
- [Zotero Desktop 10](https://www.zotero.org/download/) with local API access enabled, if you want to import papers.
- [PDF2zh-next](https://pdf2zh-next.com/) is optional, for bilingual translation.

Install the Python dependency:

```powershell
python -m pip install -r requirements.txt
```

### Install the Skill

1. Clone this repository or use **Code → Download ZIP** on GitHub and extract it.
2. Place the repository's contents in a folder named `zotero-paper-import` inside your Codex skills directory. For a user installation, use `$env:CODEX_HOME\skills\zotero-paper-import` if `CODEX_HOME` is configured, or `$HOME\.codex\skills\zotero-paper-import` otherwise. The resulting directory should contain `SKILL.md` at its root. For a project-specific installation, use `.agents\skills\zotero-paper-import` in your workspace.
3. Open a new Codex chat and invoke the skill. If it does not appear, check the installation path and restart Codex.

See the [Codex Skills documentation](https://developers.openai.com/codex/skills) for details.

## Quick Start

Use natural language in Codex:

> Use $zotero-paper-import to find the officially published version of this paper, archive the PDF, and import it into Zotero: https://arxiv.org/abs/1810.04805

Additional examples:

- Find a paper by its title or DOI and archive the full text without importing it.
- Add a missing original PDF to an existing Zotero item while preserving its metadata and collection.
- Import the original PDF, then generate a side-by-side English–Chinese comparison.
- Process several DOIs and organize the papers into the appropriate collections.

The search and archive stages work independently of Zotero.

## Configuration

### Local archive directory

The default directory is `~/Documents/Original_pdf`. To customize it, copy `settings.example.toml` to `%LOCALAPPDATA%\Codex\zotero-paper-import\settings.toml` and edit the setting below.

```toml
archive_dir = 'D:/Papers/Original_pdf'
```

To use a configuration file in another location, set `ZOTERO_PAPER_IMPORT_CONFIG` to its absolute path before launching Codex.

```powershell
$env:ZOTERO_PAPER_IMPORT_CONFIG = 'D:/Papers/settings.toml'
```

The archive directory must be writable by the current user. A local NTFS volume is recommended. Use forward slashes or single-quoted strings for Windows paths in TOML. This skill also recognizes `~` and environment variables such as `%APPDATA%`.

### Zotero authorization

In Zotero 10, open **Settings → Advanced** and enable communication with other applications on the same computer. The skill connects to the local API at `http://127.0.0.1:23119`.

Read-only inspections and duplicate checks do not require write authorization. On the first write, check the authorization dialog in Zotero and grant permission to the application labeled `Codex · 论文查找与 Zotero 归档`. Choosing **Always Allow** permits the multi-step import and subsequent runs. The remembered authorization is protected locally with Windows DPAPI.

See the [Zotero Local API documentation](https://www.zotero.org/support/dev/web_api/v3/local_api).

## Command-line Usage

You can also run the scripts directly from the skill directory in PowerShell.

```powershell
$env:PYTHONUTF8 = '1'
$job = Join-Path (Get-Location).Path 'work/paper-01'

python scripts/paper.py discover 'https://arxiv.org/abs/1810.04805' --job $job
python scripts/paper.py fetch --job $job
python scripts/paper.py archive --job $job --title-zh 'BERT：深度双向 Transformer 的语言理解预训练'
python scripts/zotero_import.py inspect --job $job
python scripts/zotero_import.py import --job $job --collection root
```

Replace `root` with a collection key from the inspection output to import into a particular collection. To attach a PDF to an existing record, use `--attach-only --item-key <existing-item-key>` with the import command.

If you have already obtained the full-text PDF through an authorized source, pass it to the verification stage:

```powershell
python scripts/paper.py fetch --job $job --file 'D:/Downloads/article.pdf' --version published
```

Set `--version` according to the actual PDF. Supported labels are `published`, `accepted`, `preprint`, and `unknown`. Use `--keep-preprint` when you specifically want an arXiv revision, such as `arXiv:1810.04805v1`. Conference publications without a DOI can be registered with the verified proceedings URL, venue, and year.

Optional environment variables `OPENALEX_API_KEY` and `UNPAYWALL_EMAIL` enable additional index access. Full-text availability depends on publisher access, your institutional subscriptions, and network conditions.

## Optional Bilingual PDF Translation

### Background CLI workflow (recommended)

Install and configure [PDF2zh-next](https://pdf2zh-next.com/) with your own translation service. The background implementation has been validated with PDF2zh-next 2.9.0 and an OpenAI service.

Once the original PDF has been successfully imported, configure the executable and TOML file paths:

```powershell
$env:ZOTERO_PDF2ZH_EXECUTABLE = 'C:/Tools/pdf2zh/pdf2zh_next.exe'
$env:ZOTERO_PDF2ZH_CONFIG = 'C:/Tools/pdf2zh/config.toml'
$env:ZOTERO_PDF2ZH_SERVICE = 'openai'

python scripts/zotero_background_compare.py inspect --job $job
python scripts/zotero_background_compare.py run --job $job --approved-live-translation
```

Run the last command after approving the configured translation service and any applicable charges. Translation runs in the background without desktop automation or a Zotero PDF2zh Server. Zotero Desktop must remain running with authorized local API access. The original stays attached, and the verified `compare` PDF is added to the same item. Repeated runs reuse a verified result.

Read the [background workflow guide](references/pdf2zh-background.md) for details.

### Zotero PDF2zh plugin workflow

The alternative workflow uses the [Zotero PDF2zh plugin](https://github.com/guaguastandup/zotero-pdf2zh/releases/tag/v4.1.8). The verified combination is plugin 4.1.8 and Server 4.1.7. Configure the `[pdf2zh]` section in your local settings file with your Zotero profile directory, translation output directory, and local server port. An optional reviewed `.bat` or `.cmd` launcher can be configured with its SHA-256 hash.

Inspect the existing result and service configuration first:

```powershell
python scripts/zotero_compare.py inspect --job $job
python scripts/zotero_compare.py arm --job $job --approved-live-translation
```

After approval and a successful readiness check, select the original PDF attachment in Zotero, invoke **PDF2zh → Compare PDF** once, and verify the result.

```powershell
python scripts/zotero_compare.py verify --job $job
```

See the [plugin workflow guide](references/pdf2zh-compare.md) for configuration, authorization, and recovery instructions.

A `compare` PDF places the original and translated text side by side. Translation is optional and may send paper content to the configured provider, consume paid usage, or involve the translation service's own configuration updates. A translation failure leaves the original paper available.

## Troubleshooting

| Issue | What to check |
| --- | --- |
| `ModuleNotFoundError: pymupdf` | Install the requirements using the same Python interpreter that runs the skill. |
| Zotero unavailable, HTTP 403, or authorization dialog missing | Make sure Zotero 10 is running with local API access enabled and check its application window for an authorization request. |
| Archive path or hard-link error | Use a writable absolute path on a local NTFS volume and check for conflicting filenames. |
| Verified full text unavailable | Try the publisher, official proceedings, institutional repository, or your library access. Use `fetch --file` for an independently obtained PDF. |
| Record exists but PDF is missing | Inspect the actual item and retry with the same job directory or the `--attach-only` option to avoid duplicates. |
| Comparison unavailable or incomplete | Check the configured service, translation output, and existing task records before retrying. If using the plugin, verify its version, server health, and menu availability. |

## Repository Structure

```text
zotero-paper-import/
├── SKILL.md
├── agents/
│   └── openai.yaml
├── assets/
│   └── workflow diagrams
├── references/
│   ├── pdf2zh-background.md
│   └── pdf2zh-compare.md
├── scripts/
│   ├── paper.py
│   ├── settings.py
│   ├── zotero_import.py
│   ├── zotero_background_compare.py
│   └── zotero_compare.py
├── requirements.txt
├── settings.example.toml
└── LICENSE
```

## License

This project is released under the [MIT License](LICENSE). Third-party dependencies are subject to their own licenses. PyMuPDF offers AGPL and commercial licensing options. Access to this skill does not convey redistribution rights for academic papers. Obtain third-party programs and translation services from their official sources.
