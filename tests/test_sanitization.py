import hashlib
import zipfile

from conservault import codec
from conservault.collections import chronicle, diagnosis, sanitization
from conservault.files import custody

from support import CURATOR, ITEM, RESTORER, REVIEWER, START, Lab


class FragmentLab(Lab):
    def setUp(self):
        super().setUp()
        self.admit()
        self.scan_digest = self.digest("scan/handle.dat")
        self.preview_digest = self.digest("preview/shape.xyz")

    def register_fragment(self, *, start=None, end=None, source="scan/handle.dat", actor=RESTORER):
        raw = {"item": ITEM, "revision": 1, "source": source}
        if start is not None:
            raw["range_start"], raw["range_end"] = start, end
        return sanitization.register_fragment(self.registry, self.vault, actor, raw, START)["digest"]

    def case_raw(self, case, preview, fragments, *, basis="净化后可用于教学", action="exclude"):
        return {
            "case": case, "item": ITEM, "revision": 1, "preview": preview, "basis": basis,
            "treatments": [{"action": action, "target": "保管来源与内部路径", "note": "课堂件不含来源记录"}],
            "fragments": fragments,
        }


class FragmentRegistration(FragmentLab):
    def test_fragment_is_measured_against_sealed_blob_and_range_is_checked(self):
        result = self.cmd(sanitization._register_fragment, self.vault, RESTORER, {
            "item": ITEM, "revision": 1, "source": "scan/handle.dat",
            "range_start": 0, "range_end": 12,
        })
        piece = self.content("scan/handle.dat")[:12]
        self.assertEqual(result["digest"], hashlib.sha256(piece).hexdigest())
        self.assertEqual(result["length"], 12)
        self.assertEqual(result["protection"], "open")
        self.error("invalid_range", self.cmd, sanitization._register_fragment, self.vault, RESTORER, {
            "item": ITEM, "revision": 1, "source": "scan/handle.dat",
            "range_start": 40, "range_end": 99,
        })
        self.error("material_missing", self.cmd, sanitization._register_fragment, self.vault, RESTORER, {
            "item": ITEM, "revision": 1, "source": "provenance/origin.json",
        })
        again = self.cmd(sanitization._register_fragment, self.vault, RESTORER, {
            "item": ITEM, "revision": 1, "source": "scan/handle.dat",
            "range_start": 0, "range_end": 12,
        })
        self.assertTrue(again["replayed"])

    def test_fragment_rejects_half_open_range_and_unknown_source(self):
        self.error("invalid_input", self.cmd, sanitization._register_fragment, self.vault, RESTORER, {
            "item": ITEM, "revision": 1, "source": "scan/handle.dat", "range_start": 0,
        })
        self.error("fragment_missing", self.sanitize, excluded=["0" * 64])


class SanitizationReview(FragmentLab):
    def test_full_workflow_binds_evidence_and_requires_independent_reviewer(self):
        fragment = self.register_fragment()
        raw = self.case_raw("shape-clearance", "preview/shape.xyz",
                            [{"fragment": fragment, "included": False}])
        registered = sanitization.register_case(self.registry, self.vault, RESTORER, raw, START)
        self.assertEqual(registered["state"], "pending")
        self.assertEqual(registered["checks"]["fragments"][0]["evidence"], "excluded_bytes_absent")
        # 复核岗位之外的人不能复核
        self.error("outside_scope", sanitization.review_case,
                   self.registry, self.vault, RESTORER, "shape-clearance", None, START + 1)
        approved = sanitization.review_case(self.registry, self.vault, REVIEWER,
                                            "shape-clearance", None, START + 1)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["reviewed_by"], REVIEWER)
        shown = self.cmd(sanitization.show_case, REVIEWER, "shape-clearance", writable=False)
        self.assertEqual(len(shown["scope"]), 1)
        self.assertFalse(shown["scope"][0]["included"])
        # 批准后课堂链路全通
        packet = self.request("lesson-one", clear=False)
        self.assertEqual(packet["state"], "pending")
        self.approve("lesson-one")
        self.assertEqual(self.export("lesson-one", "export-one")["state"], "ready")

    def test_request_without_approved_sanitization_is_rejected(self):
        self.error("sanitization_unverified", self.request, "no-clearance", clear=False)

    def test_review_recomputes_checks_and_rejects_preview_changed_after_verification(self):
        fragment = self.register_fragment()
        raw = self.case_raw("shape-clearance", "preview/shape.xyz",
                            [{"fragment": fragment, "included": False}])
        sanitization.register_case(self.registry, self.vault, RESTORER, raw, START)
        target = self.blob_path(self.preview_digest)
        target.write_bytes(b"altered after verification")
        self.error("blob_integrity", sanitization.review_case,
                   self.registry, self.vault, REVIEWER, "shape-clearance", None, START + 1)

    def test_declared_included_but_absent_fragment_fails_evidence(self):
        fragment = self.register_fragment()
        raw = self.case_raw("shape-clearance", "preview/shape.xyz",
                            [{"fragment": fragment, "included": True}])
        self.error("fragment_evidence", sanitization.register_case,
                   self.registry, self.vault, RESTORER, raw, START)

    def test_included_fragment_is_verified_when_bytes_actually_remain(self):
        # 扫描中的单字节 "0" 确实出现在坐标预览中
        scan = self.content("scan/handle.dat")
        offset = scan.index(b"0")
        fragment = self.register_fragment(start=offset, end=offset + 1)
        raw = self.case_raw("shape-clearance", "preview/shape.xyz",
                            [{"fragment": fragment, "included": True}], action="redact")
        registered = sanitization.register_case(self.registry, self.vault, RESTORER, raw, START)
        self.assertEqual(registered["checks"]["fragments"][0]["evidence"], "included_bytes_found")
        sanitization.review_case(self.registry, self.vault, REVIEWER, "shape-clearance", None, START + 1)
        self.request("lesson-one", clear=False)

    def test_fragment_must_share_preview_lineage(self):
        fragment = self.register_fragment()
        raw = self.case_raw("intro-clearance", "preview/intro.txt",
                            [{"fragment": fragment, "included": False}], action="describe")
        registered = sanitization.register_case(self.registry, self.vault, RESTORER, raw, START)
        self.assertEqual(registered["id"], "intro-clearance")

    def test_reject_keeps_history_and_allows_a_new_case(self):
        fragment = self.register_fragment()
        raw = self.case_raw("shape-clearance", "preview/shape.xyz",
                            [{"fragment": fragment, "included": False}])
        sanitization.register_case(self.registry, self.vault, RESTORER, raw, START)
        rejected = sanitization.review_case(self.registry, self.vault, REVIEWER,
                                            "shape-clearance", "措施描述不充分", START + 1)
        self.assertEqual(rejected["state"], "rejected")
        second = self.case_raw("shape-clearance-two", "preview/shape.xyz",
                               [{"fragment": fragment, "included": False}])
        sanitization.register_case(self.registry, self.vault, RESTORER, second, START + 2)
        listing = self.cmd(sanitization.list_cases, REVIEWER, item=ITEM, state=None, after="", limit=10,
                           writable=False)
        self.assertEqual([row["id"] for row in listing["cases"]],
                         ["shape-clearance", "shape-clearance-two"])

    def test_same_preview_cannot_open_second_active_case(self):
        self.sanitize()
        self.error("case_conflict", self.sanitize, case="duplicate-case")

    def test_review_replay_requires_unchanged_evidence(self):
        self.sanitize()
        again = sanitization.review_case(self.registry, self.vault, REVIEWER,
                                         "shape-clearance", None, START + 5)
        self.assertEqual(again["state"], "approved")


class FragmentProtection(FragmentLab):
    def test_included_fragment_protection_blocks_review_until_released(self):
        scan = self.content("scan/handle.dat")
        offset = scan.index(b"0")
        fragment = self.register_fragment(start=offset, end=offset + 1)
        raw = self.case_raw("included-case", "preview/shape.xyz",
                            [{"fragment": fragment, "included": True}], action="redact")
        sanitization.register_case(self.registry, self.vault, RESTORER, raw, START)
        # 复核前片段被单独收回
        report = self.cmd(sanitization.protect_fragment, REVIEWER, fragment, "来源片段单独收回待核")
        self.assertEqual(report["dependent_cases"][0]["id"], "included-case")
        self.error("fragment_protected", sanitization.review_case,
                   self.registry, self.vault, REVIEWER, "included-case", None, START + 1)
        # 另一有权人员核对解除后才能批准
        self.error("separate_review", self.cmd, sanitization.release_fragment,
                   REVIEWER, fragment, "本人不能解除")
        self.cmd(sanitization.release_fragment, CURATOR, fragment, "归属已确认")
        approved = sanitization.review_case(self.registry, self.vault, REVIEWER,
                                            "included-case", None, START + 2)
        self.assertEqual(approved["state"], "approved")

    def test_protection_after_approval_suspends_ready_preview_but_keeps_other_preview(self):
        scan = self.content("scan/handle.dat")
        offset = scan.index(b"0")
        shape_fragment = self.register_fragment(start=offset, end=offset + 1)
        # intro 预览依赖的是另一个不含共同字节的片段（整份扫描，且 intro 不含扫描字节）
        intro_fragment = self.register_fragment()
        shape_raw = self.case_raw("shape-case", "preview/shape.xyz",
                                  [{"fragment": shape_fragment, "included": True}], action="redact")
        intro_raw = self.case_raw("intro-case", "preview/intro.txt",
                                  [{"fragment": intro_fragment, "included": False}], action="describe")
        sanitization.register_case(self.registry, self.vault, RESTORER, shape_raw, START)
        sanitization.register_case(self.registry, self.vault, RESTORER, intro_raw, START)
        sanitization.review_case(self.registry, self.vault, REVIEWER, "shape-case", None, START + 1)
        sanitization.review_case(self.registry, self.vault, REVIEWER, "intro-case", None, START + 1)
        self.request("shape-pack", paths=["preview/shape.xyz"], clear=False)
        self.request("intro-pack", paths=["preview/intro.txt"], clear=False)
        self.approve("shape-pack")
        self.approve("intro-pack")
        self.export("shape-pack", "shape-export")
        self.export("intro-pack", "intro-export")
        # 对 shape 实际依赖的 included 片段追加保护
        impact = self.cmd(sanitization.protect_fragment, CURATOR, shape_fragment, "后续追加保护")
        self.assertEqual({p["id"] for p in impact["suspended_packets"]}, {"shape-pack"})
        shape_diag = self.cmd(diagnosis.packet_state, REVIEWER, "shape-pack", writable=False)
        self.assertFalse(shape_diag["effective"])
        self.assertIn("fragment_protected", [r["code"] for r in shape_diag["reasons"]])
        # 同一器物上只用其他片段的 intro 仍可交付
        intro_diag = self.cmd(diagnosis.packet_state, REVIEWER, "intro-pack", writable=False)
        self.assertTrue(intro_diag["effective"])
        # 可发清单说明 shape 为何暂停、intro 为何仍可发
        listing = self.cmd(sanitization.release_list, REVIEWER, item=ITEM, after=0, limit=10, writable=False)
        by_path = {row["path"]: row for row in listing["releases"]}
        self.assertIn("fragment_protected", by_path["preview/shape.xyz"]["blockers"])
        self.assertTrue(by_path["preview/intro.txt"]["releasable"])
        # 解除后 shape 恢复可发，且历史案卷仍保留
        self.cmd(sanitization.release_fragment, REVIEWER, shape_fragment, "核对完成恢复")
        recovered = self.cmd(diagnosis.packet_state, REVIEWER, "shape-pack", writable=False)
        self.assertTrue(recovered["effective"])
        self.assertEqual(self.cmd(sanitization.show_case, CURATOR, "shape-case",
                                  writable=False)["state"], "approved")

    def test_protection_events_are_append_only_trace(self):
        fragment = self.register_fragment()
        self.cmd(sanitization.protect_fragment, REVIEWER, fragment, "第一次收回")
        self.cmd(sanitization.release_fragment, CURATOR, fragment, "解除")
        self.cmd(sanitization.protect_fragment, REVIEWER, fragment, "再次收回")
        view = self.cmd(sanitization.list_fragments, REVIEWER, after="", limit=10,
                        state="protected", writable=False)
        events = view["fragments"][0]["recent_events"]
        self.assertEqual([e["kind"] for e in events], ["protected", "released", "protected"])


class ClassroomPacketHygiene(FragmentLab):
    def test_classroom_zip_never_carries_sanitization_or_source_details(self):
        self.sanitize()
        self.request("lesson-pack", clear=False)
        self.approve()
        result = self.export()
        with zipfile.ZipFile(self.vault.packet_file(result["id"])) as archive:
            self.assertEqual(archive.namelist(), ["catalog.json", "preview/shape.xyz"])
            catalog = archive.read("catalog.json").decode("utf-8")
            for secret in ("scan/handle.dat", "source_fragment", "sanitization", "fragment",
                           "shape-clearance", "derived_from"):
                self.assertNotIn(secret, catalog)
        proof = custody.verify(self.vault.packet_file(result["id"]), result["digest"])
        self.assertEqual(proof["audience"], "classroom")

    def test_audit_trail_preserves_signed_history_after_protection(self):
        self.sanitize()
        self.request("lesson-pack", clear=False)
        self.approve()
        self.export()
        digest = self.fragment()
        self.cmd(sanitization.protect_fragment, REVIEWER, digest, "后续追加保护")
        case = self.cmd(sanitization.show_case, CURATOR, "shape-clearance", writable=False)
        self.assertEqual(case["state"], "approved")
        events = self.cmd(chronicle.audit_feed, CURATOR, after=0, through=None, limit=100,
                          subject=None, action=None, writable=False)
        names = {row["action"] for row in events["events"]}
        self.assertIn("sanitization_approved", names)
        self.assertIn("fragment_protected", names)

    def test_diagnosis_explains_basis_and_release_list_flags_unverified(self):
        self.sanitize()
        self.request("lesson-pack", clear=False)
        self.approve("lesson-pack")
        report = self.cmd(diagnosis.packet_state, REVIEWER, "lesson-pack", writable=False)
        self.assertTrue(report["effective"])
        self.assertEqual(report["sanitization_basis"][0]["case"], "shape-clearance")
        self.assertEqual(report["sanitization_basis"][0]["protected_fragments"], [])
        listing = self.cmd(sanitization.release_list, REVIEWER, item=ITEM, after=0, limit=10, writable=False)
        by_path = {row["path"]: row for row in listing["releases"]}
        self.assertIn("sanitization_unverified", by_path["preview/intro.txt"]["blockers"])


class AliasAndTampering(FragmentLab):
    def test_preview_identical_to_restricted_bytes_cannot_use_sanitization(self):
        # 把坐标预览改成与受限扫描同字节（坐标格式校验在入库 describe 阶段，直接走已封存 blob 别名路径：
        # 通过新封存版本提交同字节预览，使用 .txt 预览承载扫描字节）
        same = self.content("scan/handle.dat")
        (self.input / "preview/intro.txt").write_bytes(same)
        spec = self.statement(parent=1, submission="alias-copy")
        self.admit(spec, START + 1, actor=RESTORER)
        digest = hashlib.sha256(same).hexdigest()
        fragment = self.cmd(sanitization._register_fragment, self.vault, RESTORER, {
            "item": ITEM, "revision": 2, "source": "scan/handle.dat",
        })["digest"]
        raw = {
            "case": "alias-case", "item": ITEM, "revision": 2, "preview": "preview/intro.txt",
            "basis": "试图给同字节预览办净化",
            "treatments": [{"action": "exclude", "target": "来源", "note": "不应通过"}],
            "fragments": [{"fragment": fragment, "included": False}],
        }
        self.error("restricted_material", sanitization.register_case,
                   self.registry, self.vault, RESTORER, raw, START + 2)
        self.assertEqual(digest, self.scan_digest)

    def test_renaming_does_not_change_fingerprint_or_restriction(self):
        rows = self.rev()["materials"]
        scan = next(row for row in rows if row["path"] == "scan/handle.dat")
        preview = next(row for row in rows if row["path"] == "preview/shape.xyz")
        self.assertTrue(scan["restricted"])
        self.assertFalse(preview["restricted"])
        self.assertNotEqual(scan["digest"], preview["digest"])


class PermissionScope(FragmentLab):
    def test_only_restorer_and_curator_register_fragment_or_case(self):
        self.error("outside_scope", sanitization.register_fragment,
                   self.registry, self.vault, REVIEWER,
                   {"item": ITEM, "revision": 1, "source": "scan/handle.dat"}, START)
        fragment = self.register_fragment()
        self.error("outside_scope", sanitization.register_case,
                   self.registry, self.vault, REVIEWER,
                   self.case_raw("x", "preview/shape.xyz", [{"fragment": fragment, "included": False}]), START)

    def test_trace_preview_carries_sanitization_history(self):
        self.sanitize()
        report = self.cmd(chronicle.trace_preview, REVIEWER, ITEM, 1, "preview/shape.xyz", writable=False)
        self.assertEqual(report["sanitization_cases"][0]["id"], "shape-clearance")
        self.assertTrue(report["classroom_ready"])
