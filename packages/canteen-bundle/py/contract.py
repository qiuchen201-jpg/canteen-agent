"""raw-v1 契约校验。

设计原则：宁可显式拒绝，也不静默丢弃。
- 单行缺必填 → 计入 rejects（带文件、行号、原因），不中断整体。
- manifest 缺字段 → 该源整批标记 failed。
"""
import os
import re

import common

CONTRACT_REL = os.path.join("contracts", "raw-v1.json")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")

_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "date": lambda v: isinstance(v, str) and bool(_DATE_RE.match(v)),
    "datetime": lambda v: isinstance(v, str) and bool(_DATETIME_RE.match(v)),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


class Contract(object):
    def __init__(self, path=None):
        self.path = path or os.path.join(common.repo_root(), CONTRACT_REL)
        self.doc = common.load_json(self.path)
        self.version = self.doc["version"]
        self.sources = set(self.doc["sources"])
        self.channels = set(self.doc["channels"])
        self.entities = self.doc["entities"]

    # ---- 行级 ----
    def validate_row(self, entity, row):
        spec = self.entities.get(entity)
        if spec is None:
            return ["unknown-entity:%s" % entity]
        problems = []
        for key in spec.get("required", []):
            # _source_run 是元字段：源系统通常不写，允许缺省，由 etl 用文件名回填
            if key == "_source_run":
                continue
            if key not in row or row[key] is None:
                problems.append("missing:%s" % key)
        props = spec.get("properties", {})
        for key, value in row.items():
            field = props.get(key)
            if field is None:
                continue  # 契约允许额外字段（源系统常带冗余列），但会记录到样本里
            if value is None or value == "":
                continue
            expected = field.get("type")
            check = _TYPE_CHECKS.get(expected)
            if check and not check(value):
                problems.append("type:%s expected %s" % (key, expected))
                continue
            if "enum" in field and value not in field["enum"]:
                problems.append("enum:%s=%s" % (key, value))
            ref = field.get("enum_ref")
            if ref == "channels" and value not in self.channels:
                problems.append("channel-not-declared:%s" % value)
            if ref == "sources" and value not in self.sources:
                problems.append("source-not-declared:%s" % value)
        return problems

    def validate_manifest(self, manifest):
        spec = self.doc["manifest"]
        problems = []
        for key in spec["required"]:
            if key not in manifest or manifest[key] is None:
                problems.append("missing:%s" % key)
        if manifest.get("version") != self.version:
            problems.append("version:%r != %r" % (manifest.get("version"), self.version))
        if manifest.get("source") not in self.sources:
            problems.append("source-not-declared:%r" % (manifest.get("source"),))
        status = manifest.get("status")
        if status not in ("ok", "partial", "failed"):
            problems.append("status:%r" % (status,))
        window = manifest.get("window")
        if not (isinstance(window, list) and len(window) == 2 and all(isinstance(x, str) for x in window)):
            problems.append("window:expected [from,to]")
        return problems

    def entity_for_file(self, filename, source=None):
        """`<source>_<entity>_<yyyymmdd>_<seq>.ndjson` → entity。

        source 名可能含下划线（mt_waimai / tb_shangou），因此优先按 source 前缀剥离，
        再丢掉末尾的 `<yyyymmdd>_<seq>` 两段。
        """
        stem = filename[:-len(".ndjson")] if filename.endswith(".ndjson") else filename
        if source and stem.startswith(source + "_"):
            stem = stem[len(source) + 1:]
        parts = stem.split("_")
        if len(parts) < 3:
            return None
        entity = "_".join(parts[:-2])
        return entity if entity in self.entities else None


def load(path=None):
    return Contract(path)
