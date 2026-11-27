"""Local-only configuration for the portable Zotero Paper Import skill."""
from functools import lru_cache
import os
from pathlib import Path
import tomllib


def default_state():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Codex" / "zotero-paper-import"


def local_path(value, field):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError(f"{field} 需要填写绝对路径。")
    p = Path(os.path.expandvars(str(value))).expanduser()
    if not p.is_absolute():
        raise ValueError(f"{field} 不接受相对路径。")
    return p.resolve()


@lru_cache(maxsize=1)
def settings():
    default = default_state() / "settings.toml"
    custom = os.getenv("ZOTERO_PAPER_IMPORT_CONFIG")
    path = local_path(custom, "ZOTERO_PAPER_IMPORT_CONFIG") if custom else default
    if not custom and not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ValueError("settings.toml 不是有效 TOML；Windows 路径请用正斜杠或单引号。") from e


def archive_dir():
    return local_path(settings().get("archive_dir", Path.home() / "Documents" / "Original_pdf"), "archive_dir")


def state_dir():
    return default_state()


def pdf2zh_settings():
    conf = settings().get("pdf2zh", {})
    if not isinstance(conf, dict):
        raise ValueError("请将 PDF2zh 设置放在 TOML 的 [pdf2zh] 部分。")
    return conf


def local_port(value):
    if type(value) is not int or not 1024 <= value <= 65535:
        raise ValueError("pdf2zh.port 必须是 1024–65535 的整数。")
    return value
