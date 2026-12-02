from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from support import CURATOR, FIXTURES, ITEM, RESTORER, REVIEWER


def affirm(condition, message):
    if not condition:
        raise RuntimeError(message)


class Acceptance:
    def __init__(self, root):
        self.root = root
        self.vault = root / "private"
        self.courier = root / "courier"
        self.courier.mkdir(mode=0o700)

    def step(self, *command, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "conservault", *map(str, command)],
            capture_output=True, text=True, timeout=12, check=success,
        )
        if success:
            return json.loads(result.stdout)
        affirm(result.returncode == 2, "错误操作没有因权限与状态受理而拒绝")
        return json.loads(result.stderr)

    def run(self, action, *arguments, actor=CURATOR, success=True):
        return self.step("vault", "--root", self.vault, action, *arguments,
                         "--actor", actor, success=success)

    def form(self, filename, data):
        target = self.root / filename
        target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return target

    def setup(self):
        self.step("vault", "--root", self.vault, "init", CURATOR)
        self.run("staff-set", RESTORER, "restorer")
        self.run("staff-set", REVIEWER, "reviewer")
        self.run("item-register", ITEM, "合成铜柄")
        item = FIXTURES / "model"
        described = self.step("describe", "--input", FIXTURES / "catalog.json", "--source", item)
        incoming = self.form("incoming.json", described)
        self.run("stage", "first-tray", "--input", incoming, "--source", item, actor=RESTORER)
        mark = self.run("stage-seal", "first-tray", actor=RESTORER)
        affirm(mark["revision"] == 1, "没有封存正式修复版本")
        self.run("manifest", ITEM, 1)
        return described

    def clearance(self):
        fragment_form = self.form("fragment.json", {
            "item": ITEM, "revision": 1, "source": "scan/handle.dat",
        })
        fragment = self.run("fragment-register", "--input", fragment_form, actor=RESTORER)
        case_form = self.form("sanitization.json", {
            "case": "shape-clearance", "item": ITEM, "revision": 1, "preview": "preview/shape.xyz",
            "basis": "去除仅保管来源信息后用于课堂",
            "treatments": [{"action": "exclude", "target": "保管来源与内部路径",
                            "note": "课堂件不含来源记录与原件路径"}],
            "fragments": [{"fragment": fragment["digest"], "included": False}],
        })
        registered = self.run("sanitization-register", "--input", case_form, actor=RESTORER)
        affirm(registered["checks"]["fragments"][0]["evidence"] == "excluded_bytes_absent",
               "净化登记没有实测来源片段是否排除")
        self.run("sanitization-review", "shape-clearance", actor=REVIEWER)
        # 未办理净化的预览不能进入课堂申请
        bad = self.form("bad-request.json", {
            "packet": "blocked", "item": ITEM, "revision": 1, "audience": "classroom",
            "paths": ["preview/intro.txt"], "label": "x", "until": int(time.time())+500,
        })
        stopped = self.run("packet-request", "--input", bad, actor=RESTORER, success=False)
        affirm(stopped["error"]["code"] == "sanitization_unverified", "未净化预览竟能进入课堂申请")
        return fragment["digest"]

    def release(self):
        record = {
            "packet": "classroom-december", "item": ITEM, "revision": 1, "audience": "classroom",
            "paths": ["preview/shape.xyz"], "label": "三维实训", "until": int(time.time())+500,
        }
        request = self.form("request.json", record)
        self.run("packet-request", "--input", request, actor=RESTORER)
        stopped = self.run("export-queue", record["packet"], "delivery-one", actor=RESTORER, success=False)
        affirm(stopped["error"]["code"] == "invalid_state", "没有独立复核的课堂文件可出库")
        self.run("packet-review", record["packet"], actor=REVIEWER)
        self.run("export-queue", record["packet"], "delivery-one", actor=RESTORER)
        return self.run("export-prepare", "delivery-one", actor=RESTORER)

    def fragment_protection_drill(self, fragment):
        # 已排除片段追加保护：登记在案但不阻塞该预览，可发清单仍可追溯
        self.run("fragment-protect", fragment, "来源归属追加核对", actor=REVIEWER)
        listing = self.run("release-list", "--item", ITEM, actor=CURATOR)
        shape = next(row for row in listing["releases"] if row["path"] == "preview/shape.xyz")
        affirm(shape["releasable"] and shape["case"] == "shape-clearance", "已批准净化预览被错误暂停")
        self.run("fragment-release", fragment, "归属核对完成", actor=CURATOR)
        trace = self.run("preview-source", ITEM, 1, "preview/shape.xyz", actor=REVIEWER)
        affirm(trace["classroom_ready"] and trace["sanitization_cases"][0]["id"] == "shape-clearance",
               "来源追查没有保留净化案卷依据")
        return True

    def protect_and_retry(self, document, issue):
        marker = next(row["digest"] for row in document["files"] if row["path"]=="preview/shape.xyz")
        cached = self.vault / "blobs" / marker[:2] / marker
        cached.write_bytes(b"local altered contents")
        checked = self.run("inspect-version", ITEM, 1, "--hold", actor=REVIEWER)
        affirm(not checked["all_valid"], "没有通过恢复操作发现篡改")
        blocked = self.run("handoff", "classroom-one", "delivery-one", "--directory", self.courier,
                           actor=RESTORER, success=False)
        affirm(blocked["error"]["code"] == "blob_held", "已隔离材料仍能从缓存交付")
        self.run("restore-object", marker, "已复核的原预览", "--source", FIXTURES/"model/preview/shape.xyz")
        issued = self.run("handoff", "classroom-one", "delivery-one", "--directory", self.courier, actor=RESTORER)
        repeated = self.run("handoff", "classroom-one", "delivery-one", "--directory", self.courier, actor=RESTORER)
        affirm(issued["created"] and repeated["replayed"], "重复交付未复用原副本")
        detached = self.courier / issued["file"]
        with zipfile.ZipFile(detached) as package:
            affirm(package.namelist()==["catalog.json", "preview/shape.xyz"], "课堂包含未选范围")
        self.step("verify-packet", "--source", detached, issue["digest"])
        stored = self.run("backup-index", "--output", self.courier/"catalog-copy.sqlite")
        checked_archive = self.step("verify-index", "--source", self.courier/"catalog-copy.sqlite",
                                    "--sha256", stored["sha256"])
        with zipfile.ZipFile(detached) as package:
            catalog = package.read("catalog.json").decode("utf-8")
            affirm("scan/handle.dat" not in catalog and "sanitization" not in catalog
                   and "fragment" not in catalog, "课堂包索引带出了受限来源或净化记录")
        return {
            "sealed_revision": 1, "classroom_scope_verified": True, "quarantine_stopped_handoff": True,
            "handoff_replayed": repeated["replayed"], "versions_in_backup": checked_archive["counts"]["revision"],
            "sanitization_cases_in_backup": checked_archive["counts"]["sanitization_case"],
        }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        work = Acceptance(Path(folder).resolve())
        rows = work.setup()
        fragment = work.clearance()
        package = work.release()
        result = work.protect_and_retry(rows, package)
        result["fragment_protection_drill"] = work.fragment_protection_drill(fragment)
        print(json.dumps(result, ensure_ascii=False))
