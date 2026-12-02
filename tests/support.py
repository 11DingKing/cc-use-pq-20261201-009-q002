from __future__ import annotations

import copy
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from conservault import codec
from conservault.collections import accessions, condition, permissions, sanitization, staff, transfers, tray
from conservault.files import describe
from conservault.files.vault import Vault
from conservault.registry import Registry

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
START = 1_790_000_000
ITEM = "bronze-handle"
CURATOR = "archivist"
RESTORER = "workshop"
REVIEWER = "supervisor"
SECOND = "restorer-two"


class Lab(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.vault = Vault(self.root / "vault")
        self.registry = Registry(self.vault.root)
        self.vault.initialize()
        self.registry.initialize()
        with self.registry.transaction(START) as desk:
            staff.bootstrap(desk, CURATOR)
            staff.change(desk, CURATOR, RESTORER, "restorer", True)
            staff.change(desk, CURATOR, REVIEWER, "reviewer", True)
            staff.change(desk, CURATOR, SECOND, "restorer", True)
            accessions.register(desk, CURATOR, ITEM, "合成铜柄")
        self.input = self.root / "materials"
        shutil.copytree(FIXTURES / "model", self.input)
        self.output = self.root / "delivery"
        self.output.mkdir(mode=0o700)
        self.raw = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))

    def error(self, code, function, /, *args, **kwargs):
        with self.assertRaises(codec.Error) as context:
            function(*args, **kwargs)
        self.assertEqual(context.exception.code, code)
        return context.exception

    def cmd(self, operation, *args, now=START, writable=True, **kwargs):
        with self.registry.transaction(now, writable=writable) as desk:
            return operation(desk, *args, **kwargs)

    def statement(self, **changes):
        form = copy.deepcopy(self.raw)
        form.update(changes)
        return describe.produce(form, self.input)

    def admit(self, statement=None, now=START, actor=RESTORER):
        return accessions.intake(self.registry, self.vault, actor, statement or self.statement(), self.input, now)

    def stage(self, draft, statement=None, now=START, actor=RESTORER):
        return tray.put(self.registry, self.vault, actor, draft, statement or self.statement(), self.input, now)

    def request(self, identifier="lesson-pack", *, paths=None, number=1, audience="classroom", actor=RESTORER,
                now=START, until=START+1000, item=ITEM, clear=True):
        chosen_paths = paths if paths is not None else ["preview/shape.xyz"]
        if audience == "classroom" and clear:
            rows = {row["path"]: row for row in self.rev(number, item)["materials"]}
            for preview in chosen_paths:
                if rows[preview]["classification"] != "preview":
                    continue
                def lookup(desk):
                    return sanitization.approved_case(desk, item, number, preview, rows[preview]["digest"])
                if self.cmd(lookup, writable=False) is None:
                    self.sanitize(preview, preview.replace("/", "-").replace(".", "-") + "-case",
                                  number=number, actor=actor, now=now)
        raw = {
            "packet": identifier, "item": item, "revision": number, "audience": audience,
            "paths": chosen_paths, "label": "本地教学", "until": until,
        }
        return self.cmd(permissions.initiate, actor, raw, now=now)

    def fragment(self, *, source="scan/handle.dat", number=1, actor=RESTORER,
                 range_start=None, range_end=None, now=START):
        raw = {"item": ITEM, "revision": number, "source": source}
        if range_start is not None:
            raw["range_start"] = range_start
            raw["range_end"] = range_end
        result = sanitization.register_fragment(self.registry, self.vault, actor, raw, now)
        return result["digest"]

    def sanitize(self, preview="preview/shape.xyz", case="shape-clearance", *, number=1,
                 actor=RESTORER, reviewer=REVIEWER, included=None, excluded=None, now=START,
                 basis="去除仅保管来源信息后可用于教学"):
        included = included if included is not None else []
        if excluded is None:
            excluded = [self.fragment(number=number, now=now, actor=actor)]
        refs = [{"fragment": digest, "included": True} for digest in included]
        refs += [{"fragment": digest, "included": False} for digest in excluded]
        raw = {
            "case": case, "item": ITEM, "revision": number, "preview": preview, "basis": basis,
            "treatments": [{"action": "exclude", "target": "保管来源与内部路径", "note": "课堂件不含来源记录"}],
            "fragments": refs,
        }
        registered = sanitization.register_case(self.registry, self.vault, actor, raw, now)
        reviewed = sanitization.review_case(self.registry, self.vault, reviewer, case, None, now+1)
        return registered, reviewed

    def fragment_digest(self, source="scan/handle.dat", *, number=1):
        row = next(item for item in self.rev(number)["materials"] if item["path"] == source)
        return row["digest"]

    def approve(self, packet="lesson-pack", actor=REVIEWER, now=START):
        return self.cmd(permissions.approve, actor, packet, now=now)

    def export(self, packet="lesson-pack", export="first-export", *, now=START, actor=RESTORER, prepare=True):
        result = self.cmd(transfers.enqueue, actor, packet, export, now=now)
        return self.cmd(transfers.prepare, self.vault, actor, export, now=now) if prepare else result

    def hold(self, digest, *, now=START, actor=REVIEWER):
        return self.cmd(condition.hold, actor, digest, "待复核文件完整性", now=now)

    def content(self, relative):
        return (self.input / relative).read_bytes()

    def digest(self, relative):
        return hashlib.sha256(self.content(relative)).hexdigest()

    def blob_path(self, digest):
        return self.vault.root / "blobs" / digest[:2] / digest

    def rev(self, number=1, item=ITEM):
        return self.cmd(accessions.snapshot, CURATOR, item, number, writable=False)
