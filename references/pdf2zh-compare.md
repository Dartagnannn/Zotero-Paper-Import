# Zotero PDF2zh 中英对照后处理（本机 Windows）

适用：Zotero PDF2zh 插件 4.1.8、本机 PDF2zh Server 4.1.7。官方[输出说明](https://github.com/guaguastandup/zotero-pdf2zh/blob/v4.1.8/docs/zh/guide/translation-options.md)区分 `compare`、`crop-compare`、`dual` 和 `mono`。`compare` 是直接左右对照。本机支持的插件入口是原文附件右键 **PDF2zh → 双语对照**，未发现受支持的外部插件 CLI/API；服务端 `/compare` 是插件后端，不取代插件菜单。不要调用插件私有接口、Zotero 调试控制台或手工拼请求重放生产翻译。

在原文导入明确成功后，运行 `python zotero_compare.py inspect --job 'JOB'`。工具按 Zotero 实例、父条目和原文哈希标识任务；同一父条目下已有可信且可读的对照版直接回报路径。已有候选、暂未出现的任务或不明情况不重提。核验输入必须是实际挂在该条目下、与归档相同的原文 PDF。

若需新翻译，先告知当前引擎及服务和可能的用量费用。通过 inspect 读取当前配置，不输出凭据。另外，Server 4.1.7 从原文翻译会按请求重写其共享的 `config.toml`（旧引擎也可写其配置）；冷启动可能补齐缺失默认项。用户要求保持配置不变时，不启动会迁移配置的服务、不触发本机生产翻译。只有用户明确接受本篇或已约定范围内的可能费用、数据交给当前服务的范围及上述内建配置写入后，才运行 `python zotero_compare.py arm --job 'JOB' --approved-live-translation`。不自行改插件偏好、服务、凭据或配置文件；任何新授权弹窗由用户处理。

参照 [安装与配置说明](../README.md) 填写 Zotero profile、PDF2zh Server 输出目录和本机端口。默认手动启动 Server。可选配置已人工核对的 .bat 或 .cmd 启动器及 SHA-256。`arm` 仅在服务未运行且启动器哈希匹配时执行该脚本，健康检查通过的服务直接复用。若脚本变化、服务身份或输出目录异常、Zotero 不是原文所在实例，先重新核对。若启动器重启 Zotero，须等待同一文库、原附件及插件恢复就绪。

`arm` 返回 `ready_for_plugin_menu` 后，用电脑操作技能控制正确的 Zotero 窗口，定位脚本返回的父条目，展开并确认只选中该原文子附件。选 **PDF2zh → 双语对照** 一次。不要选父条目（插件可能选错附件），不要选「翻译PDF」或「双语对照(裁剪后拼接)」。菜单不可用就说明并交给用户；不要假定已经提交。就绪标记跨聊天保留；即使界面超时、触发结果不明或未收到产物，也不能再点一次。先检查活跃任务、失败提示和已有附件。需要重试时应先明确确认原调用已终止或从未触发并查明原因，再决定是否对该任务重置本地标记；没有自动重试。

在菜单提交后运行 `python zotero_compare.py verify --job 'JOB'`。它通过 Zotero 读回同一父条目下的已生成 `compare` 子附件，核验文件非原文副本、能渲染，并检测页面中相对独立的英文和中文区块。若扫描版导致文本检测不通过，可人工在阅读器检查，但不要只凭文件名、任务状态或 toast 报成功。核验通过返回 `compare_complete: true` 和实际 `compare_path`。同时保留原文与原文入库结果；翻译阶段的失败不要触发重导或回滚。
