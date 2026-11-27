# PDF2zh-next 后台中英对照

使用官方 [PDF2zh-next CLI](https://pdf2zh-next.com/getting-started/USAGE_commandline.html)，本版本实测 PDF2zh-next 2.9.0 和 OpenAI 服务。插件的 Compare 与左右布局（LR dual）一致，参见 [Zotero PDF2zh 官方文档](https://github.com/guaguastandup/zotero-pdf2zh/blob/v4.1.8/README.md)。脚本直接生成左右双语 PDF，然后使用 Zotero 10 本地 API 写入附件。日常执行无需启动插件 Server 或进行桌面操作。

在原文成功入库后，使用 `zotero_background_compare.py inspect --job 'JOB'` 核对同一原件的既有对照。对于需要新翻译的任务，先安装官方 PDF2zh-next 命令行，配置自己的 OpenAI 翻译服务并确认费用。以下路径仅为示例，改成自己的实际绝对路径：

```powershell
$env:ZOTERO_PDF2ZH_EXECUTABLE = 'C:/Tools/pdf2zh/pdf2zh_next.exe'
$env:ZOTERO_PDF2ZH_CONFIG = 'C:/Tools/pdf2zh/config.toml'
$env:ZOTERO_PDF2ZH_SERVICE = 'openai'
python zotero_background_compare.py run --job 'JOB' --approved-live-translation
```

上述变量仅用于当前调用；也可使用 `--executable`、`--config` 和 `--service` 参数。配置文件须由使用者预先安装和配置，不能输出密钥；CLI 显式使用相同服务和英文到简体中文的左右双语布局。会使用引擎的正常模型、字体及缓存，须允许当前服务处理原文。翻译时仍需要网络和可能的使用费用。不要把真实配置或引擎输出日志放入分享包。

脚本核对原文 SHA-256，按实际原附件标识保留任务记录。生成后验证中英文分栏、全部页数及文件可读性，再创建同一题录下的 compare PDF 附件并核对读回的 SHA-256。附件写入失败时，重跑同一 JOB 可恢复已验证文件的挂载。翻译结果不明时先核对任务记录及输出，避免再次调用产生费用。需要授权的弹窗仍由用户亲自处理。
