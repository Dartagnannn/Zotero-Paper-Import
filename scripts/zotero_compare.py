"""Gate and verify PDF2zh Compare around its supported Zotero menu action."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

import pymupdf

import zotero_import as zi
from paper import digest, read_job, report
from settings import local_path, local_port, pdf2zh_settings

PLUGIN_ID = "pdf2zh@guaguastandup.com"
PLUGIN_VERSION = "4.1.8"
SERVER_VERSION = "4.1.7"
SUMMARY = "原文已入库，对照版未生成或尚未验证"
DERIVED = re.compile(r"(?:[._-]|\b)(?:crop-compare|compare|mono(?:-cut)?|dual(?:-cut)?|cut)\.pdf$", re.I)


def server_get(path, conf):
    # The add-on submits via its own menu; this script only probes the loopback server.
    conn = build_opener(ProxyHandler({}), zi.NoRedirect())
    port = local_port(conf.get("port", 8890))
    with conn.open(Request(f"http://127.0.0.1:{port}" + path), timeout=3) as response:
        return json.load(response)


def server_health(conf):
    output = local_path(conf.get("output_dir"), "pdf2zh.output_dir")
    try:
        data = server_get("/health", conf)
    except OSError:
        return False
    if (data.get("status") != "ok" or data.get("version") != SERVER_VERSION
            or not data.get("outputDir") or Path(data["outputDir"]).resolve() != output):
        raise ValueError("翻译服务的身份、版本或输出目录与已核对的配置不一致。")
    return True


def plugin_profile(settings):
    profile = local_path(settings.get("profile_dir"), "pdf2zh.profile_dir")
    port = local_port(settings.get("port", 8890))
    addons = json.loads((profile / "extensions.json").read_text(encoding="utf-8"))["addons"]
    plug = next((p for p in addons if p.get("id") == PLUGIN_ID and p.get("active")), {})
    if plug.get("version") != PLUGIN_VERSION:
        raise ValueError("未发现已核对版本的 Zotero PDF2zh；请重新核对受支持的菜单和输出。")
    keys = {"new_serverip","sourceLang","targetLang","engine","service","next_service"}
    conf = {"new_serverip":"http://localhost:8890", "sourceLang":"en", "targetLang":"zh-CN",
            "engine":"pdf2zh_next", "service":"bing", "next_service":"siliconflowfree"}
    for line in (profile / "prefs.js").read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r'user_pref\("extensions\.zotero\.pdf2zh\.([^"]+)", (.+)\);', line)
        if m and m[1] in keys:
            conf[m[1]] = json.loads(m[2])
    url = urlsplit(conf["new_serverip"])
    if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost") or url.port != port
            or url.username or url.password or url.path.rstrip("/") or url.query or url.fragment):
        raise ValueError("插件指向的服务不是已核对的本地 Server；未调用翻译。")
    if not str(conf["sourceLang"]).lower().startswith("en") or not str(conf["targetLang"]).lower().startswith("zh"):
        raise ValueError("插件当前不是英文到中文；未改动翻译设置。")
    if conf["engine"] not in ("pdf2zh", "pdf2zh_next"):
        raise ValueError("插件当前使用了未经核对的翻译引擎。")
    service = conf["service" if conf["engine"] == "pdf2zh" else "next_service"]
    label = service if isinstance(service, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,35}", service) else "自定义服务"
    return conf["engine"], label


def start_or_reuse(conf):
    if server_health(conf):
        return "already_running"
    port = local_port(conf.get("port", 8890))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            raise ValueError(f"{port} 已有进程，但 PDF2zh 健康检查未通过；不会启动第二个服务。")
    except (ConnectionRefusedError, TimeoutError):
        pass
    if not conf.get("launcher_path"):
        raise ValueError("服务未运行。请手动启动 PDF2zh Server，或填写并核对自己的启动器。")
    launcher = local_path(conf["launcher_path"], "pdf2zh.launcher_path")
    reviewed = conf.get("launcher_sha256", "")
    if (launcher.suffix.lower() not in (".bat", ".cmd") or not isinstance(reviewed, str)
            or not re.fullmatch(r"[a-fA-F0-9]{64}", reviewed) or not launcher.is_file()
            or digest(launcher) != reviewed.lower()):
        raise ValueError("启动器缺失、格式不符或哈希未获核对；未运行。")
    path = str(launcher)
    if any(ch in path for ch in '\r\n"%!^&|<>()'):
        raise ValueError("启动器路径中有批处理特殊字符；请手动启动 PDF2zh Server。")
    # Pin the reviewed local file; cmd's /s consumes one outer pair of quotes.
    comspec = str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe")
    process = subprocess.Popen(f'"{comspec}" /d /v:off /s /c ""{path}""', executable=comspec,
                               cwd=launcher.parent,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(20):
        if server_health(conf):
            return "started"
        if process.poll() is not None:
            break
        time.sleep(1)
    raise ValueError("启动脚本后服务未通过健康检查。它可能仍在启动，或需要在桌面处理初始化提示。")


def wait_same_library(job, before):
    for i in range(20):
        try:
            current = context(job)
        except ValueError as e:
            if "无法连接本机 Zotero" not in str(e) or i == 19:
                raise
            time.sleep(1)
            continue
        z, key, source, fingerprint, path, _ = current
        if (z.server_id, key, source["key"], fingerprint, path) != before:
            raise ValueError("启动后原文所属的 Zotero 文库或附件不一致。")
        return current


def context(job):
    p = read_job(job)
    state = p.get("zotero") or {}
    if not state.get("verified") or not all(state.get(s) for s in ("server_id","item_key","attachment_key")):
        raise ValueError("缺少已核验的 Zotero 原文导入记录；先完成原文挂载及程序核验。")
    z = zi.Zotero()
    if z.server_id != state["server_id"]:
        raise ValueError("当前 Zotero 不是原文挂载时的文库实例。")
    key, child = state["item_key"], state["attachment_key"]
    d = z.item(key)
    if not d or d.get("deleted") or not zi.matches([d], p):
        raise ValueError("无法在同一 Zotero 文库读回对应题录。")
    rows = z.pdfs(key)
    original = next((r for r in rows if r["key"] == child and r.get("local_path")), None)
    if not original or DERIVED.search(original["filename"] or Path(original["local_path"]).name):
        raise ValueError("无法确认记录中的附件是可读的原文 PDF。")
    zi.open_attachment(original, key)
    fingerprint = digest(original["local_path"])
    # An exact file chosen for import/repair is also the source of translation.
    if fingerprint != (p.get("archive") or {}).get("sha256"):
        raise ValueError("Zotero 原文与已核验归档不是同一副本，请确认要翻译的版本。")
    identity = sha256(f"{z.server_id}:{key}:{fingerprint}".encode()).hexdigest()
    return z, key, original, fingerprint, zi.STATE / (f"compare-{identity}.json"), rows


def is_compare(row):
    filename = row["filename"] or ""
    title = (row["title"] or "").casefold()
    return not (re.search(r"crop[-_. ]compare", filename, re.I) or "crop-compare" in title) and (
        bool(re.search(r"[.-]compare\.pdf$", filename, re.I)) or title.endswith("-compare"))


def verify_bilingual(row, original, key):
    pages = zi.open_attachment(row, key)
    def english_fragments(s):
        words = re.findall(r"[a-z]{2,}", s.casefold())
        return set(zip(words, words[1:], words[2:], words[3:]))

    with pymupdf.open(original["local_path"]) as src, pymupdf.open(row["local_path"]) as compare:
        # The Compare operation directly joins the original/translation side by side.
        has_bilingual_lr = False
        for i in sorted({*range(min(8, len(compare))), (len(compare) - 1)//2}):
            page = compare[i]
            ref = src[min(i,len(src)-1)].rect
            r = page.rect
            if r.width / r.height < 1.45 * ref.width / ref.height:
                continue
            mid = (r.x0 + r.x1) / 2
            left = page.get_text(clip=pymupdf.Rect(r.x0, r.y0, mid, r.y1))
            right = page.get_text(clip=pymupdf.Rect(mid, r.y0, r.x1, r.y1))
            original_words = english_fragments(src[min(i,len(src)-1)].get_text())
            for english, chinese in ((left, right), (right, left)):
                if len(original_words & english_fragments(english)) >= 2 and len(re.findall(r"[\u3400-\u9fff]", chinese)) >= 4:
                    has_bilingual_lr = True
                    break
            if has_bilingual_lr:
                break
        if not has_bilingual_lr:
            raise ValueError("无法核验为左右中英对照；请打开实际附件人工确认，不重跑翻译。")
    return pages


def save_marker(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def matching_job_in_progress(original, conf):
    leaf = Path(original["local_path"]).name.casefold()
    return any(row.get("active") is True and str(row.get("fileName","")).casefold() == leaf
               for row in server_get("/api/tasks", conf).get("tasks", []))


def workflow(args):
    with zi.library_lock():
        z, key, original, fingerprint, marker_path, rows = context(args.job)
        args.original_confirmed = True
        marker = json.loads(marker_path.read_text(encoding="utf-8")) if marker_path.is_file() else {}
        valid = [(r, Path(r["local_path"])) for r in rows if is_compare(r) and r.get("local_path")]
        candidates = [r for r in rows if is_compare(r)]
        stem = Path(original["local_path"]).stem.casefold()
        expected = {f"{stem}.compare.pdf", f"{stem}-compare.pdf"}
        for row, local in valid:
            same_named_output = (local.name.casefold() in expected and
                                 (not marker or (marker.get("phase") == "armed"
                                  and row["key"] not in marker.get("prior_children", []))))
            recorded_output = marker.get("result_key") == row["key"] and marker.get("result_sha256") == digest(local)
            if not (same_named_output or recorded_output):
                continue
            if digest(local) == fingerprint:
                raise ValueError("对照附件与原文完全相同，不能报告翻译成功。")
            pages = verify_bilingual(row, original, key)
            save_marker(marker_path, {"phase":"verified", "result_key":row["key"], "result_sha256":digest(local)})
            report(status="compare_verified", original_complete=True, compare_complete=True,
                   item_key=key, original_attachment_key=original["key"], compare_attachment_key=row["key"],
                   compare_path=str(local), pages=pages, pdf_link=f"zotero://open-pdf/library/items/{row['key']}")
            return 0
        if candidates:
            raise ValueError("条目下已有 compare 候选，但来源或可读性未确认；为避免重复翻译，请人工核对附件。")
        if marker:
            raise ValueError("已有一次对照调用准备或历史核验记录；暂未读回可验证结果。请检查原任务，不要重复点击。")
        if args.command == "verify":
            raise ValueError("没有读回 compare 附件；先检查插件进度或警告。")
        conf = pdf2zh_settings()
        engine, service = plugin_profile(conf)
        if args.command == "inspect" or not args.approved_live_translation:
            report(status="awaiting_service_approval", original_complete=True, compare_complete=False,
                   summary=SUMMARY, engine=engine, service=service, server_ready=server_health(conf),
                   plugin_version=PLUGIN_VERSION, server_version=SERVER_VERSION,
                   detail="费用未确认。服务器从原文翻译时可能重写其共享服务配置；冷启动也可能迁移配置。",
                   next_step="取得对本篇服务、费用和内建配置写入的明确许可后，再执行 arm。")
            return 2
        boot = start_or_reuse(conf)
        _, _, _, _, _, current = wait_same_library(args.job, (z.server_id,key,original["key"],fingerprint,marker_path))
        if plugin_profile(conf) != (engine, service):
            raise ValueError("启动后插件服务或引擎发生变化；请重新核对使用范围。")
        if any(is_compare(r) for r in current) or matching_job_in_progress(original, conf):
            raise ValueError("已有对照附件或同名任务正在运行；请先核验结果。")
        save_marker(marker_path, {"phase":"armed", "prior_children":[r["key"] for r in current],
                                 "armed_unix":int(time.time())})
        report(status="ready_for_plugin_menu", original_complete=True, compare_complete=False,
               server=boot, item_key=key, original_attachment_key=original["key"],
               original_filename=Path(original["local_path"]).name,
               next_step="在同一 Zotero 文库确认只选中此原文附件，执行一次 PDF2zh → 双语对照，再运行 verify。")
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "arm", "verify"))
    parser.add_argument("--job", required=True, type=lambda x: Path(x).resolve())
    parser.add_argument("--approved-live-translation", action="store_true",
                        help="Use only after user explicitly accepts provider charges and built-in Server config writes.")
    args = parser.parse_args()
    try:
        status = workflow(args)
    except Exception as e:
        original_confirmed = getattr(args, "original_confirmed", False)
        report(status="compare_incomplete", original_complete=original_confirmed, compare_complete=False,
               summary=SUMMARY if original_confirmed else "原文未通过本次核验，未启动对照",
               error=str(e) or type(e).__name__,
               next_step="若原文已核验，保留原文；核对插件任务与附件后再决定下一步。")
        status = 1
    sys.exit(status)


if __name__ == "__main__":
    main()
