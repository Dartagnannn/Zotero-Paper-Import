"""Read local Zotero collections and import a verified archival PDF through Zotero 10."""
import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import (HTTPRedirectHandler, ProxyHandler, Request, build_opener,
                            url2pathname)
from uuid import uuid4

from paper import MAX_PDF, canonical, digest, doi_value, read_job, report, verify_pdf, write_job
from settings import archive_dir, state_dir

BASE = "http://127.0.0.1:23119"
LIB = "/api/users/0"
STATE = state_dir()
KEY_RE = re.compile(r"[2-9A-Z]{8}\Z")
KEY_CHARS = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"
APP_NAME = "Codex · 论文查找与 Zotero 归档"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LocalHTTPError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(f"Zotero HTTP {status}: {message}")


class AuthorizationRequired(ValueError):
    """The Zotero desktop authorization dialog requires the user's action."""


class StageError(ValueError):
    def __init__(self, stage, error):
        self.stage = stage
        super().__init__(str(error) or type(error).__name__)


class Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data, decrypt=False):
    """Encrypt under the current Windows user, without arguments, logs or prompts."""
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    local_free = ctypes.WinDLL("kernel32").LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    inp = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    src = Blob(len(data), ctypes.cast(inp, ctypes.POINTER(ctypes.c_ubyte)))
    dst = Blob()
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        local_free(dst.pbData)


@contextmanager
def library_lock():
    import msvcrt
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "import.lock").open("a+b") as f:
        f.seek(0)
        if not f.read(1):
            f.write(b"\0")
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("另一个论文导入正在运行；请等它完成后重试。") from None
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


class Zotero:
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.token = ""
        self.prompted = False
        self.server, _ = self.call("/api/")
        self.server_id = self.server.get("Zotero-Server-ID")
        if not self.server_id:
            raise ValueError("本机 Zotero 未提供写入接口标识；请检查 Zotero 10 和本地 API。")
        self.token_path = STATE / (hashlib.sha256(self.server_id.encode()).hexdigest() + ".dpapi")

    def call(self, path, method="GET", *, data=None, headers=None, timeout=20):
        req = Request(BASE + path, data, headers or {}, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as r:
                body = r.read()
                return r.headers, body
        except HTTPError as e:
            msg = e.read(900).decode("utf-8", "replace").strip()
            raise LocalHTTPError(e.code, msg[:450] or e.reason) from None
        except (URLError, OSError):
            raise ValueError("无法连接本机 Zotero，或等待 Zotero 响应超时。请检查桌面应用与弹窗。") from None

    def get(self, path):
        _, body = self.call(path)
        return json.loads(body)

    def authorize(self):
        if self.prompted:
            raise AuthorizationRequired("一次性授权已用完；该流程需要多次 Zotero 本地写入。")
        self.prompted = True
        print(f"Zotero 授权待处理：请在 Zotero 桌面应用的「{APP_NAME}」弹窗选择「始终允许」。", file=sys.stderr, flush=True)
        try:
            _, raw = self.call("/api/local/authorize", "POST",
                data=json.dumps({"appName": APP_NAME}).encode(),
                headers={"Content-Type": "application/json", "Zotero-Server-ID": self.server_id},
                timeout=150)
        except LocalHTTPError as e:
            if e.status == 403:
                raise AuthorizationRequired("用户未授予 Zotero 本地写入权限 (HTTP 403)。") from e
            raise
        except ValueError as e:
            raise AuthorizationRequired(f"等待 Zotero 本地写入授权时未收到响应：{e}") from e
        data = json.loads(raw)
        key = data.get("key") or ""
        if not re.fullmatch(r"[A-Za-z0-9]{16,128}", key):
            raise AuthorizationRequired("Zotero 没有返回可用的本地授权。")
        self.token = key
        if data.get("remember"):
            STATE.mkdir(parents=True, exist_ok=True)
            tmp = self.token_path.with_suffix("." + uuid4().hex + ".tmp")
            try:
                tmp.write_bytes(dpapi(key.encode()))
                tmp.replace(self.token_path)
            finally:
                tmp.unlink(missing_ok=True)

    def write(self, path, method, data, *, form=False, extra=None):
        if not self.token and self.token_path.is_file() and not self.prompted:
            try:
                self.token = dpapi(self.token_path.read_bytes(), decrypt=True).decode()
            except (OSError, UnicodeError):
                self.token = ""
        headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
                   "Zotero-Server-ID": self.server_id, **(extra or {})}
        body = urlencode(data).encode() if form else json.dumps(data, ensure_ascii=False).encode("utf-8")
        if not self.token:
            self.authorize()
        for i in range(2):
            try:
                _, raw = self.call(path, method, data=body, headers={**headers, "Zotero-API-Key": self.token}, timeout=55)
                return json.loads(raw) if raw else None
            except LocalHTTPError as e:
                if e.status != 401 or i:
                    raise
                self.authorize()

    def item(self, key):
        if not KEY_RE.fullmatch(key):
            raise ValueError("Zotero 条目键格式错误。")
        try:
            return self.get(f"{LIB}/items/{key}")["data"]
        except LocalHTTPError as e:
            if e.status != 404:
                raise
            return None

    def collections(self):
        data = {x["key"]:x["data"] for x in self.get(LIB + "/collections")}

        def path(key):
            names, seen = [], set()
            while key in data and key not in seen:
                seen.add(key)
                names.append(data[key]["name"])
                key = data[key].get("parentCollection")
            return " / ".join(reversed(names))

        return {key:path(key) for key in data}

    def matches(self, paper):
        items = [x["data"] for x in self.get(LIB + "/items/top")
                 if x["data"].get("itemType") not in ("note", "attachment", "annotation") and not x["data"].get("deleted")]
        return matches(items, paper)

    def pdfs(self, key):
        rows = self.get(f"{LIB}/items/{key}/children")
        out = []
        for x in rows:
            d = x["data"]
            if (d.get("itemType") != "attachment" or d.get("contentType") != "application/pdf"
                    or d.get("parentItem") != key or d.get("deleted")):
                continue
            state = "unknown"
            try:
                _, raw = self.call(f"{LIB}/items/{d['key']}/file/view/url")
                p = urlsplit(raw.decode("utf-8").strip())
                file = Path(url2pathname(p.path)) if p.scheme == "file" and p.netloc in ("", "localhost") else None
                if file is not None:
                    state = "available" if file.is_file() else "missing"
                elif not raw.strip() and d.get("linkMode") in ("imported_file", "imported_url"):
                    state = "missing"
            except (LocalHTTPError, ValueError, OSError, UnicodeError):
                file = None
            out.append({"key":d["key"], "title":d.get("title"), "filename":d.get("filename"),
                        "parent_item":key, "link_mode":d.get("linkMode"), "file_state":state,
                        "local_path":str(file) if state == "available" else None})
        return out

    def upload(self, key, file):
        route = f"{LIB}/items/{key}/file"
        st = file.stat()
        if st.st_size > MAX_PDF:
            raise ValueError("PDF 超过 150 MiB")
        data = file.read_bytes()
        guard = {"If-None-Match": "*"}
        try:
            response = self.write(route, "POST", {
                "md5": hashlib.md5(data, usedforsecurity=False).hexdigest(),
                "filename": file.name, "filesize": len(data), "mtime": st.st_mtime_ns // 1_000_000,
                "contentType": "application/pdf",
            }, form=True, extra=guard)
        except AuthorizationRequired:
            raise
        except Exception as e:
            raise StageError("prepare_pdf_upload", e) from e
        if response.get("exists"):
            return
        url, upload = response.get("url"), response.get("uploadKey")
        if not upload or not re.fullmatch(r"[A-Za-z0-9]{16,128}", upload) or url != f"{BASE}/api/local/uploads/{upload}":
            raise StageError("prepare_pdf_upload", "Zotero 未返回有效的本机文件上传地址。")
        try:
            self.call(f"/api/local/uploads/{upload}", "POST",
                      data=data, headers={"Content-Type":"application/octet-stream"}, timeout=80)
        except Exception as e:
            raise StageError("transfer_pdf_bytes", e) from e
        try:
            self.write(route, "POST", {"upload": upload}, form=True, extra=guard)
        except AuthorizationRequired:
            raise
        except Exception as e:
            raise StageError("register_pdf_upload", e) from e


def item_doi(d):
    m = re.search(r"(?im)^doi:\s*(\S+)", d.get("extra", ""))
    return doi_value(d.get("DOI")) or (doi_value(m.group(1)) if m else "")


def display_title(paper):
    original = paper["title"]
    translated = " ".join((paper.get("title_zh") or "").split())
    if not canonical(translated):
        raise ValueError("新建题录需要完整中文译名。请先用 paper.py archive --title-zh 提供译名；已有存档可加 --reuse。")
    if canonical(translated) == canonical(original):
        return original
    return f"{translated} ({original})"


def original_title_matches(actual, original):
    actual = unicodedata.normalize("NFKC", actual or "").strip()
    expected = canonical(original)
    if not expected:
        return False
    if canonical(actual) == expected:
        return True
    # The original title itself may contain parentheses. Match its entire
    # suffix, and require a Chinese prefix as used by this workflow.
    if actual.endswith(")"):
        for match in re.finditer(r"\(", actual):
            if (re.search(r"[\u3400-\u9fff]", actual[:match.start()])
                    and canonical(actual[match.end():-1]) == expected):
                return True
    return False


def matches(items, paper):
    doi = paper["doi"]
    exact = [x for x in items if doi and item_doi(x) == doi]
    if exact:
        return exact
    return [x for x in items if original_title_matches(x.get("title"), paper["title"])
            and (not doi or not item_doi(x)) and ((x["itemType"] == "preprint") == (paper["kind"] == "preprint"))]


def prepare_item(z, paper, collection):
    typ = paper["kind"]
    fields = {x["field"] for x in z.get("/api/itemTypeFields?" + urlencode({"itemType": typ}))}
    info = paper["info"]
    venue_key = {"journalArticle":"publicationTitle", "conferencePaper":"proceedingsTitle",
                 "preprint":"repository", "bookSection":"bookTitle", "thesis":"university"}.get(typ)
    item = {"title":display_title(paper), "DOI":paper["doi"], "date":info.get("date") or paper["year"],
            "url":"https://doi.org/" + paper["doi"] if paper["doi"] else info.get("publicationUrl"),
            **{k:info.get(k) for k in ("abstractNote","volume","issue","pages","ISSN","publisher")}}
    if venue_key:
        item[venue_key] = info.get("venue")
    if paper["doi"] and "DOI" not in fields:
        item["extra"] = "DOI: " + paper["doi"]
    item = {k:v for k,v in item.items() if k in fields and v}
    item.update(itemType=typ, creators=[{"creatorType":"author", **x} for x in paper["authors"]],
                collections=[collection] if collection else [])
    return item


def inspect(args):
    z = Zotero()
    items, archive_candidates, related_preprints = [], [], []
    if args.job:
        paper = read_job(args.job)
        title = canonical(paper["title"])
        archive = archive_dir()
        if len(title) >= 10 and archive.is_dir():
            archive_candidates = [str(f) for f in sorted(archive.iterdir())
                                  if f.suffix.lower() == ".pdf" and f.is_file() and title in canonical(f.stem)]
        for d in z.matches(paper):
            items.append({"key":d["key"], "title":d["title"], "doi":item_doi(d),
                          "collections":d.get("collections", []), "pdfs":z.pdfs(d["key"])})
        if preprint := paper.get("related_preprint"):
            related_preprints = [{"key":d["key"], "title":d["title"], "doi":item_doi(d)}
                                 for d in z.matches({**preprint, "kind":"preprint"})]
    report(status="ready", collections=z.collections(), matches=items,
           related_preprint_matches=related_preprints, archive_candidates=archive_candidates)


def next_key():
    return "".join(secrets.choice(KEY_CHARS) for _ in range(8))


def same_or_original(row, file, paper):
    path = row["local_path"]
    if not path:
        return False
    try:
        if digest(path) == file["sha256"]:
            return True
        if (paper.get("pdf") or {}).get("version") in ("published", "accepted", "preprint"):
            # Same title does not establish the edition or arXiv revision.
            # Reuse only a byte-for-byte match when a version has been verified.
            return False
        if re.search(r"翻译|双语|译文|中文版|translat(?:ed|ion)", (row["title"] or "") + " " + (row["filename"] or ""), re.I):
            return False
        return verify_pdf(path, paper)["identity"] == "title"
    except Exception:
        return False


def open_attachment(row, parent_key):
    import pymupdf
    if not row or row.get("parent_item") != parent_key or not row.get("local_path"):
        raise ValueError("Zotero 未返回属于指定父条目且可读取的 PDF 文件。")
    with pymupdf.open(row["local_path"], filetype="pdf") as doc:
        if not doc.is_pdf or doc.is_repaired or doc.needs_pass or not len(doc):
            raise ValueError("Zotero 中的 PDF 损坏、加密或没有页面。")
        for index in {0, len(doc) - 1}:
            page = doc[index].get_pixmap(matrix=pymupdf.Matrix(.5, .5))
            if not page.width or not page.height:
                raise ValueError("Zotero 中的 PDF 页面无法渲染。")
        return len(doc)


def verified_existing(rows, archive, paper, key):
    for row in rows:
        if same_or_original(row, archive, paper):
            try:
                return row, open_attachment(row, key)
            except (ValueError, RuntimeError, OSError):
                continue
    return None, None


def import_paper(args):
    progress = {"stage":"verify_archive", "archive":None, "archived":False,
                "item_key":None, "parent_verified":False, "pdf_verified":False}
    try:
        return _import_paper(args, progress)
    except Exception as e:
        if isinstance(e, StageError):
            progress["stage"] = e.stage
        authorization = isinstance(e, AuthorizationRequired)
        if authorization:
            progress["blocked_on"] = "zotero_desktop_authorization"
        if progress.get("zotero") and progress.get("parent_candidate") and not progress["parent_verified"]:
            try:
                d = progress["zotero"].item(progress["parent_candidate"])
                if d and not d.get("deleted") and matches([d], progress["paper"]):
                    progress.update(item_key=d["key"], parent_verified=True)
            except Exception:
                pass
        action = (f"切到 Zotero 桌面窗口，在「{APP_NAME}」授权弹窗选择「始终允许」；"
                  "若弹窗已超时，重跑同一工作目录触发授权。" if authorization else
                  "按失败阶段排查后重跑同一工作目录；先读回原条目与附件。")
        if progress.get("parent_write_attempted") and not progress["parent_verified"] and not authorization:
            # A timeout cannot prove the server did not commit the parent write.
            summary = "归档已保留；题录写入结果未确认，PDF 未确认挂载"
        elif progress["parent_verified"]:
            summary = ("题录已存在，PDF 已核验；但本次操作尚未完成" if progress["pdf_verified"]
                       else "题录已存在，PDF 未挂或未通过验证")
        elif progress["archived"]:
            summary = "仅归档；未确认 Zotero 题录和 PDF 附件"
        else:
            summary = "归档未通过核验，未在 Zotero 写入"
        public = {k:v for k,v in progress.items() if k not in ("zotero", "paper", "parent_candidate", "parent_write_attempted")}
        report(status="incomplete", complete=False, summary=summary, error=str(e) or type(e).__name__,
               next_step=action, **public)
        return False


def _import_paper(args, progress):
    p = read_job(args.job)
    archive = p.get("archive") or {}
    file = Path(archive.get("path","")).resolve()
    if (file.parent != archive_dir() or not file.is_file() or file.suffix.lower() != ".pdf" or
        digest(file) != archive.get("sha256") or archive.get("sha256") != (p.get("pdf") or {}).get("sha256")):
        raise ValueError("找不到内容已核验的归档文件，请先执行 paper.py archive。")
    progress.update(archive=str(file), archived=True, stage="read_zotero", paper=p)
    with library_lock():
        z = Zotero()
        progress["zotero"] = z
        repair = bool(getattr(args, "attach_only", False))
        if repair and not args.item_key:
            raise ValueError("只补挂模式必须提供已确认的 --item-key。")
        if not repair and not args.collection:
            raise ValueError("请选择 --collection；仅补挂使用 --attach-only --item-key KEY。")
        dest = None if repair or args.collection == "root" else args.collection
        collections = z.collections()
        if dest and dest not in collections:
            raise ValueError("指定收藏夹不存在；请用 inspect 重新列出实际的键。")
        found = z.matches(p)
        if args.item_key:
            found = [x for x in found if x["key"] == args.item_key]
            if not found:
                raise ValueError("指定 Zotero 条目不符合当前题录。")
        if len(found) > 1:
            keys = ", ".join(x["key"] for x in found)
            raise ValueError(f"发现多个候选题录（{keys}）；先核对再用 --item-key 指定原条目。")
        state = p.setdefault("zotero", {})
        if state.get("server_id") and state["server_id"] != z.server_id:
            raise ValueError("此工作目录属于另一个 Zotero 文库实例，请核实后另建工作目录。")
        state.update(server_id=z.server_id, verified=False)
        state.pop("attachment_key", None)
        if found:
            d = found[0]
            key = d["key"]
        else:
            expected_title = display_title(p)
            key = state.get("reserved_parent") or next_key()
            progress.update(stage="create_parent", parent_candidate=key)
            if z.item(key):
                raise ValueError("预留的 Zotero 条目键已被占用，请检查此论文的既有条目。")
            state["reserved_parent"] = key
            write_job(args.job, p)
            progress["parent_write_attempted"] = True
            z.write(f"{LIB}/items/{key}", "PATCH", prepare_item(z, p, dest))
            d = z.item(key)
            if not d or not matches([d], p):
                raise ValueError("Zotero 新条目未通过题录核验。")
            if d.get("title") != expected_title:
                raise StageError("verify_parent_title", "Zotero 新条目的实际显示标题与完整双语标题不一致。")
        expected_title = display_title(p) if p.get("title_zh") else None
        ensure_title = not repair and expected_title and (
            not found or d.get("title") == p["title"] or d.get("title") == expected_title)
        if ensure_title and d.get("title") != expected_title:
            # Upgrade a plain original title during normal import. Leave an
            # existing custom title and attach-only requests untouched.
            z.write(f"{LIB}/items/{key}", "PATCH",
                    {"title":expected_title, "version":d["version"]})
            d = z.item(key)
            if not d or d.get("title") != expected_title:
                raise StageError("verify_parent_title", "双语标题更新后读回不一致。")
        progress.update(item_key=key, parent_verified=True, stage="find_pdf_attachment")
        state["item_key"] = key
        write_job(args.job, p)
        children = z.pdfs(key)
        old, pages = verified_existing(children, archive, p, key)
        if old:
            attachment = old["key"]
            result = "existing_pdf_reused"
        else:
            attachment = state.get("reserved_attachment") if state.get("attachment_parent") == key else None
            if (p["pdf"].get("version") in ("published", "accepted", "preprint") and
                any(x["key"] == attachment and x["local_path"] for x in children)):
                # Upgrading a staged fallback: keep the previous PDF and allocate a new key.
                attachment = None
            if not attachment:
                # Recover the one empty placeholder created by this workflow, even
                # with a new job directory. Never replace someone else's file.
                pending = [x["key"] for x in children if x["file_state"] == "missing"
                           and x["link_mode"] == "imported_file" and x["title"] == "全文 PDF"
                           and x["filename"] == file.name]
                if len(pending) > 1:
                    raise ValueError("有多个缺失的同名 PDF 附件；请先核对原条目。")
                attachment = pending[0] if pending else None
            if any(x["file_state"] == "unknown" for x in children):
                raise ValueError("无法判断已有附件是否落地；请先在 Zotero 检查附件，避免重复挂载。")
            attachment = attachment or next_key()
            progress.update(stage="create_attachment", attachment_candidate=attachment)
            existing_file = next((x for x in children if x["key"] == attachment and x["local_path"]), None)
            if existing_file:
                raise ValueError("预留附件已有文件且未通过核验；未覆盖。")
            state.update(reserved_attachment=attachment, attachment_parent=key)
            write_job(args.job, p)
            child = z.item(attachment)
            if not child:
                z.write(f"{LIB}/items/{attachment}", "PATCH", {
                    "itemType":"attachment", "parentItem":key, "linkMode":"imported_file",
                    "title":"全文 PDF", "contentType":"application/pdf", "filename":file.name,
                })
            elif child.get("deleted") or (child.get("parentItem"), child.get("linkMode"), child.get("contentType"), child.get("filename")) != (key, "imported_file", "application/pdf", file.name):
                raise ValueError("预留的附件键已被占用，未覆盖任何附件。")
            progress["stage"] = "upload_pdf"
            z.upload(attachment, file)
            progress["stage"] = "verify_attached_pdf"
            present = next((x for x in z.pdfs(key) if x["key"] == attachment and x["local_path"]), None)
            if not present or digest(present["local_path"]) != archive["sha256"]:
                raise ValueError("未能验证 Zotero 存储副本与归档 PDF 的 SHA-256 相同。")
            pages = open_attachment(present, key)
            result = "imported_pdf"
        progress.update(stage="verify_parent_and_collection", pdf_verified=True, attachment_key=attachment)
        d = z.item(key)
        if not d or d.get("deleted") or not matches([d], p):
            raise ValueError("PDF 验证后无法读回对应的父条目。")
        if dest and dest not in d.get("collections", []):
            z.write(f"{LIB}/items/{key}", "PATCH",
                    {"collections":[*d.get("collections", []), dest], "version":d["version"]})
            d = z.item(key)
        if not d or (dest and dest not in d.get("collections", [])):
            raise ValueError("未能验证指定收藏夹的归属")
        title_verified = (d.get("title") == expected_title) if expected_title else None
        if ensure_title and not title_verified:
            raise StageError("verify_parent_title", "导入完成后双语标题读回不一致。")
        state["attachment_key"] = attachment
        state["verified"] = True
        write_job(args.job, p)
        report(status=result, complete=True, title=d["title"], original_title=p["title"],
               expected_title=expected_title, title_verified=title_verified, doi=p["doi"], item_key=key,
               item_link=f"zotero://select/library/items/{key}", attachment_key=attachment,
               pdf_link=f"zotero://open-pdf/library/items/{attachment}", pages=pages,
               pdf_version=p["pdf"].get("version", "unknown"),
               verified_from="zotero_attachment_file", reader_ui_verified=False,
               archive=str(file), collections=[collections.get(c, c) for c in d.get("collections", [])])
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("--job", type=lambda x: Path(x).resolve())
    p.set_defaults(func=inspect)
    p = sub.add_parser("import")
    p.add_argument("--job", required=True, type=lambda x: Path(x).resolve())
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--collection")
    mode.add_argument("--attach-only", action="store_true")
    p.add_argument("--item-key")
    p.set_defaults(func=import_paper)
    args = parser.parse_args()
    try:
        if args.func(args) is False:
            sys.exit(1)
    except Exception as e:
        details = {}
        if args.job:
            try:
                job = read_job(args.job)
                details = {"archive": (job.get("archive") or {}).get("path"),
                           "item_key": (job.get("zotero") or {}).get("item_key")}
            except Exception:
                pass
        report(status="error", error=str(e), **details)
        sys.exit(1)


if __name__ == "__main__":
    main()
