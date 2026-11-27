"""Generate and attach a PDF2zh-next left/right comparison without desktop clicks."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

import pymupdf
import zotero_import as zi
from paper import digest, report
from zotero_compare import context, is_compare, save_marker, verify_bilingual


def engine_options(args):
    executable = args.executable
    if not executable or not executable.is_file():
        raise ValueError("请配置已安装的 pdf2zh_next 官方命令行程序。")
    config = args.config
    if not config or not config.is_file():
        raise ValueError("请配置已经核对的 PDF2zh-next TOML 路径。")
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    service = args.service
    if service != "openai":
        raise ValueError("当前后台适配器仅验证 OpenAI 服务；其他服务需核对 CLI 参数。")
    details = data.get("openai_detail", {})
    if not all(details.get(k) not in (None, "", "null") for k in
               ("openai_api_key", "openai_model", "openai_base_url")):
        raise ValueError("配置中的 OpenAI 服务信息不完整。")
    if any(k.startswith("term_") and v is True for k, v in data.items()):
        raise ValueError("配置另有术语提取服务；请核实其使用范围。")
    if data.get("basic", {}).get("input_files"):
        raise ValueError("翻译配置包含其他输入文件。")
    return executable, config, service


def validate_result(file, original, parent):
    if digest(file) == digest(original["local_path"]):
        raise ValueError("对照结果与原文相同。")
    row = {"local_path": str(file), "parent_item": parent}
    pages = verify_bilingual(row, original, parent)
    with pymupdf.open(original["local_path"]) as src, pymupdf.open(file) as dest:
        if pages != len(src) or len(dest) != len(src):
            raise ValueError("对照版页数与完整原文不符。")
        for source_page, translated_page in zip(src, dest):
            if translated_page.rect.width / translated_page.rect.height < 1.45 * source_page.rect.width / source_page.rect.height:
                raise ValueError("存在未形成左右对照的页面。")
    return pages


def complete(z, parent, original, row, marker_path):
    local = Path(row["local_path"])
    pages = validate_result(local, original, parent)
    save_marker(marker_path, {"phase":"verified", "result_key":row["key"],
                              "result_sha256":digest(local)})
    report(status="compare_verified", original_complete=True, compare_complete=True,
           item_key=parent, original_attachment_key=original["key"],
           compare_attachment_key=row["key"], compare_path=str(local), pages=pages,
           pdf_link=f"zotero://open-pdf/library/items/{row['key']}")


def workflow(args):
    with zi.library_lock():
        z, parent, original, fingerprint, marker_path, rows = context(args.job)
        args.original_confirmed = True
        marker = json.loads(marker_path.read_text(encoding="utf-8")) if marker_path.is_file() else {}
        stem = Path(original["local_path"]).stem
        name = stem + ".compare.pdf"
        for row in rows:
            if row["local_path"] and is_compare(row):
                local = Path(row["local_path"])
                matches_name = local.name.casefold() in {name.casefold(), (stem + "-compare.pdf").casefold()}
                fresh_plugin_result = marker.get("phase") == "armed" and row["key"] not in marker.get("prior_children", [])
                if (marker.get("result_key") == row["key"] and marker.get("result_sha256") == digest(local)
                    or matches_name and (not marker or fresh_plugin_result)
                    or marker.get("reserved_attachment") == row["key"] and marker.get("sha256") == digest(local)):
                    complete(z, parent, original, row, marker_path)
                    return
        if any(is_compare(row) and row["key"] != marker.get("reserved_attachment") for row in rows):
            raise ValueError("已有来源未核实的 compare 附件，请先核对。")
        if marker and marker.get("phase") != "background_staged":
            raise ValueError("存在翻译调用记录。请检查该任务结果，再决定是否重试。")
        if args.command == "inspect":
            report(status="background_ready" if not marker else "background_staged",
                   original_complete=True, compare_complete=False, item_key=parent)
            return
        if not marker:
            if not args.approved_live_translation:
                raise ValueError("需要确认已配置翻译服务的使用及费用。")
            executable, config, service = engine_options(args)
            run = args.job / ("compare-" + fingerprint[:16])
            run.mkdir(exist_ok=False)
            env = {k:v for k,v in os.environ.items() if not k.upper().startswith("PDF2ZH_")}
            env.update(PDF2ZH_NO_DUAL="false", PDF2ZH_USE_ALTERNATING_PAGES_DUAL="false",
                       PDF2ZH_DUAL_TRANSLATE_FIRST="false", PDF2ZH_DEBUG="false")
            config_hash = digest(config)
            cmd = [str(executable), original["local_path"], "--config-file", str(config),
                   "--" + service, "--lang-in", "en", "--lang-out", "zh-CN",
                   "--output", str(run), "--no-mono"]
            save_marker(marker_path, {"phase":"background_running", "run":str(run)})
            # CLI may emit service configuration in its own errors: keep it out of chat/logs.
            print("PDF2zh-next 后台翻译已启动。", file=sys.stderr, flush=True)
            result = subprocess.run(cmd, cwd=run, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if digest(config) != config_hash:
                raise ValueError("翻译期间服务配置发生变化，请核对。")
            outputs = list(run.glob("*.dual.pdf"))
            if result.returncode or len(outputs) != 1:
                raise ValueError(f"PDF2zh-next 未生成唯一 dual PDF（退出码 {result.returncode}）。")
            staged = run / name
            outputs[0].rename(staged)
            validate_result(staged, original, parent)
            marker = {"phase":"background_staged", "path":str(staged), "sha256":digest(staged),
                      "reserved_attachment":zi.next_key()}
            save_marker(marker_path, marker)
        staged = Path(marker["path"])
        if not staged.is_file() or digest(staged) != marker["sha256"]:
            raise ValueError("已验证对照文件缺失或内容变化。")
        validate_result(staged, original, parent)
        z2, key2, source2, hash2, path2, current = context(args.job)
        if (z2.server_id, key2, source2["key"], hash2, path2) != (z.server_id, parent, original["key"], fingerprint, marker_path):
            raise ValueError("Zotero 文库或原附件发生变化。")
        child = marker["reserved_attachment"]
        existing = z2.item(child)
        if any(is_compare(r) and r["key"] != child for r in current):
            raise ValueError("翻译期间出现另一份 compare，请先核对。")
        if not existing:
            z2.write(f"{zi.LIB}/items/{child}", "PATCH", {
                "itemType":"attachment", "parentItem":parent, "linkMode":"imported_file",
                "title":stem + "-compare", "contentType":"application/pdf", "filename":staged.name})
        elif (existing.get("parentItem"), existing.get("filename"), existing.get("linkMode")) != (parent, staged.name, "imported_file"):
            raise ValueError("预留附件键被占用。")
        row = next((r for r in z2.pdfs(parent) if r["key"] == child), None)
        if not row or not row["local_path"]:
            z2.upload(child, staged)
        row = next((r for r in z2.pdfs(parent) if r["key"] == child and r["local_path"]), None)
        if not row or digest(row["local_path"]) != marker["sha256"]:
            raise ValueError("对照附件尚未成功读回。")
        complete(z2, parent, original, row, marker_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "run"))
    parser.add_argument("--job", required=True, type=lambda x: Path(x).resolve())
    parser.add_argument("--executable", type=Path, default=os.getenv("ZOTERO_PDF2ZH_EXECUTABLE"))
    parser.add_argument("--config", type=Path, default=os.getenv("ZOTERO_PDF2ZH_CONFIG"))
    parser.add_argument("--service", default=os.getenv("ZOTERO_PDF2ZH_SERVICE", "openai"))
    parser.add_argument("--approved-live-translation", action="store_true")
    args = parser.parse_args()
    try:
        workflow(args)
    except Exception as exc:
        original_ok = getattr(args, "original_confirmed", False)
        report(status="compare_incomplete", original_complete=original_ok,
               compare_complete=False, error=str(exc),
               summary="原文已入库，对照版未完成或尚未核验" if original_ok else "原文未核验，未启动翻译")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
