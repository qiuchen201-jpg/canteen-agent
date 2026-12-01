"""公共工具：只依赖 Python 标准库。

约定：
- 所有金额单位为元（float）。
- 所有日期为 YYYY-MM-DD 字符串；时间为 ISO-8601 字符串。
- 仓库根目录由 contracts/ 目录标记，允许用 CANTEEN_REPO 覆盖。
"""
import datetime as _dt
import hashlib
import json
import os
import sqlite3

SALT_DEFAULT = "canteen-local-v1"


def repo_root():
    env = os.environ.get("CANTEEN_REPO")
    if env:
        return os.path.abspath(env)
    here = os.path.abspath(os.path.dirname(__file__))
    cur = here
    for _ in range(8):
        if os.path.isdir(os.path.join(cur, "contracts")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return here


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def dump_json(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def today():
    return _dt.date.today()


def parse_date(value):
    if isinstance(value, _dt.date):
        return value
    return _dt.date.fromisoformat(str(value)[:10])


def date_range(start, end):
    cur = parse_date(start)
    stop = parse_date(end)
    while cur <= stop:
        yield cur
        cur += _dt.timedelta(days=1)


def business_days(end, n):
    """以 end 为最后一天，返回 n 天的日期列表（保证按时间升序）。"""
    stop = parse_date(end)
    return [stop - _dt.timedelta(days=i) for i in range(n - 1, -1, -1)]


def hash_member(raw):
    salt = os.environ.get("CANTEEN_HASH_SALT", SALT_DEFAULT)
    digest = hashlib.sha256((salt + "|" + str(raw)).encode("utf-8")).hexdigest()
    return "m_" + digest[:16]


def money(value):
    if value is None:
        return None
    return round(float(value) + 0.0, 2)


def connect_ro(path):
    """只读打开；路径不存在时抛错，绝不隐式创建。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    uri = "file:%s?mode=ro&immutable=1" % path.replace("\\", "/")
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def connect_rw(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema(conn, sql_path):
    with open(sql_path, "r", encoding="utf-8") as fh:
        conn.executescript(fh.read())
    conn.commit()


def list_sources(raw_dir):
    if not os.path.isdir(raw_dir):
        return []
    return sorted(
        name
        for name in os.listdir(raw_dir)
        if os.path.isdir(os.path.join(raw_dir, name))
    )


def ndjson_reader(path):
    """逐行读取 ndjson；坏行不静默丢弃，返回 (row, None) 或 (None, reason)。"""
    with open(path, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception as exc:  # noqa: BLE001
                yield None, {"file": os.path.basename(path), "line": lineno, "reason": "json: %s" % exc}
                continue
            if not isinstance(obj, dict):
                yield None, {"file": os.path.basename(path), "line": lineno, "reason": "not-an-object"}
                continue
            yield obj, None


def iter_raw_files(raw_dir, source=None):
    """产出 (source, path)；包含 _manifest.json。"""
    sources = [source] if source else list_sources(raw_dir)
    for src in sources:
        src_dir = os.path.join(raw_dir, src)
        for dirpath, _dirnames, filenames in os.walk(src_dir):
            for name in sorted(filenames):
                # macOS 在非原生文件系统上会生成 AppleDouble 影子文件（._xxx），必须忽略
                if name.startswith("._") or name.startswith("~$") or name == ".DS_Store":
                    continue
                if name.endswith(".ndjson") or name == "_manifest.json":
                    yield src, os.path.join(dirpath, name)
