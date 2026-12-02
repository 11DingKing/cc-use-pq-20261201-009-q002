from __future__ import annotations

import hashlib

from .. import codec as c
from ..files import safeio
from ..registry import audit
from . import accessions, staff

MAX_TREATMENTS = 40
MAX_FRAGMENTS = 40


def treatment_entry(raw):
    return c.data_object(raw, {
        "action": c.options("exclude", "redact", "describe"),
        "target": c.text(160),
        "note": c.text(240),
    })


def fragment_ref(raw):
    def included(value):
        c.required(type(value) is bool, "invalid_input", "included 需要布尔值")
        return value

    return c.data_object(raw, {
        "fragment": c.sha,
        "included": included,
    })


def fragment_form(raw):
    return c.data_object(raw, {
        "item": c.identifier,
        "revision": c.sequence,
        "source": safeio.relative,
        "range_start": c.Optional(c.cursor, None),
        "range_end": c.Optional(c.cursor, None),
    })


def case_form(raw):
    return c.data_object(raw, {
        "case": c.identifier,
        "item": c.identifier,
        "revision": c.sequence,
        "preview": safeio.relative,
        "basis": c.text(240),
        "treatments": c.array(treatment_entry, 1, MAX_TREATMENTS),
        "fragments": c.array(fragment_ref, 1, MAX_FRAGMENTS),
    })


def scan_material(desk, item, revision, path):
    rows = {row["path"]: row for row in accessions.material_records(desk, item, revision)}
    row = rows.get(path)
    c.required(row is not None and row["classification"] == "scan",
               "material_missing", "来源片段须指向该封存版本中的原始扫描", path=path)
    return row


def preview_material(desk, item, revision, path):
    rows = {row["path"]: row for row in accessions.material_records(desk, item, revision)}
    row = rows.get(path)
    c.required(row is not None and row["classification"] == "preview",
               "material_missing", "该版本没有此预览", path=path)
    return row


def fragment_record(desk, digest):
    row = desk.row("SELECT * FROM source_fragment WHERE digest=?", (c.sha(digest),))
    if row is None:
        raise c.Error("fragment_missing", "未登记此来源片段")
    return row


def register_fragment(registry, vault, actor, raw, now):
    with registry.transaction(now) as desk:
        return _register_fragment(desk, vault, actor, raw)


def _register_fragment(desk, vault, actor, raw):
    staff.require(desk, actor, "restorer", "curator")
    form = fragment_form(raw)
    has_start = form["range_start"] is not None
    c.required(has_start == (form["range_end"] is not None), "invalid_input",
               "片段范围须同时给出起点和终点")
    source = scan_material(desk, form["item"], form["revision"], form["source"])
    c.required(not source["held"], "blob_held", "来源扫描正在隔离，不能登记片段", digest=source["digest"])
    data = vault.check_blob(source["digest"], source["length"])
    if has_start:
        start, end = form["range_start"], form["range_end"]
        c.required(0 <= start < end <= source["length"], "invalid_range",
                   "片段范围超出原件边界")
        piece = data[start:end]
        digest = hashlib.sha256(piece).hexdigest()
        length = end - start
    else:
        start = end = None
        digest, length = source["digest"], source["length"]
    former = desk.row("SELECT * FROM source_fragment WHERE digest=?", (digest,))
    if former:
        c.required((former["item"], former["revision"], former["source_path"],
                    former["range_start"], former["range_end"])
                   == (form["item"], form["revision"], form["source"], start, end),
                   "fragment_conflict", "同内容片段已绑定其他来源位置")
        return {**dict(former), "replayed": True}
    desk.run(
        "INSERT INTO source_fragment(digest,item,revision,source_path,source_length,range_start,range_end,"
        "length,registered_by,registered_at,protection) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (digest, form["item"], form["revision"], form["source"], source["length"], start, end, length,
         actor, desk.now, "open"),
    )
    audit(desk, "fragment_registered", actor, digest, {
        "item": form["item"], "revision": form["revision"], "source": form["source"],
        "range": None if start is None else [start, end],
    })
    return {**dict(fragment_record(desk, digest)), "replayed": False}

def fragment_view(desk, row):
    events = desk.list(
        "SELECT id,kind,reason,actor,tick FROM fragment_event WHERE fragment=? ORDER BY id DESC LIMIT 5",
        (row["digest"],),
    )
    return {**dict(row), "protected": row["protection"] == "protected", "recent_events": [dict(e) for e in events]}


def list_fragments(desk, actor, *, after, limit, state):
    staff.require(desk, actor, "curator", "reviewer", "restorer")
    clauses = ["digest>?"]
    args = [after]
    if state is not None:
        clauses.append("protection=?")
        args.append(state)
    rows = desk.list("SELECT * FROM source_fragment WHERE " + " AND ".join(clauses)
                     + " ORDER BY digest LIMIT ?", (*args, limit + 1))
    entries = [fragment_view(desk, row) for row in rows[:limit]]
    return {"fragments": entries, "next": entries[-1]["digest"] if len(rows) > limit else None}


def open_protection_event(desk, digest):
    return desk.row(
        "SELECT * FROM fragment_event WHERE fragment=? AND kind='protected' "
        "ORDER BY id DESC LIMIT 1", (digest,),
    )


def protect_fragment(desk, actor, digest, reason):
    staff.require(desk, actor, "curator", "reviewer")
    row = fragment_record(desk, digest)
    if row["protection"] == "protected":
        return {**fragment_view(desk, row), "replayed": True, **impact(desk, digest)}
    desk.run("UPDATE source_fragment SET protection='protected' WHERE digest=?", (digest,))
    desk.run("INSERT INTO fragment_event(fragment,kind,reason,actor,tick) VALUES (?,'protected',?,?,?)",
             (digest, reason, actor, desk.now))
    result = impact(desk, digest)
    audit(desk, "fragment_protected", actor, digest, {
        "reason": reason,
        "dependent_cases": len(result["dependent_cases"]),
        "suspended_packets": len(result["suspended_packets"]),
    })
    return {**fragment_view(desk, fragment_record(desk, digest)), "replayed": False, **result}


def release_fragment(desk, actor, digest, reason):
    staff.require(desk, actor, "curator", "reviewer")
    row = fragment_record(desk, digest)
    c.required(row["protection"] == "protected", "invalid_state", "片段当前未受保护")
    event = open_protection_event(desk, digest)
    c.required(event["actor"] != actor, "separate_review", "解除保护须由另一名有权限人员核对")
    desk.run("UPDATE source_fragment SET protection='open' WHERE digest=?", (digest,))
    desk.run("INSERT INTO fragment_event(fragment,kind,reason,actor,tick) VALUES (?,'released',?,?,?)",
             (digest, reason, actor, desk.now))
    audit(desk, "fragment_released", actor, digest, {"reason": reason, "protection_event": event["id"]})
    return fragment_view(desk, fragment_record(desk, digest))


def impact(desk, digest, actor=None):
    if actor is not None:
        staff.require(desk, actor, "curator", "reviewer", "restorer")
    cases = desk.list(
        "SELECT c.id,c.item,c.revision,c.preview_path,c.state FROM sanitization_case c "
        "JOIN sanitization_scope s ON s.case_id=c.id "
        "WHERE s.fragment=? AND s.included=1 ORDER BY c.id", (digest,),
    )
    if not cases:
        return {"dependent_cases": [], "suspended_packets": []}
    packets = desk.list(
        "SELECT p.id,p.state,p.item,p.revision,c.id AS case_id,c.preview_path AS blocked_preview "
        "FROM packet p JOIN sanitization_case c ON c.item=p.item AND c.revision=p.revision "
        "JOIN sanitization_scope s ON s.case_id=c.id "
        "WHERE s.fragment=? AND s.included=1 AND p.audience='classroom' "
        "AND p.state IN ('pending','approved') AND p.until>? ORDER BY p.id", (digest, desk.now),
    )
    suspended = []
    for packet in packets:
        chosen = c.decode(desk.row("SELECT selection FROM packet WHERE id=?", (packet["id"],))["selection"])
        if any(item["path"] == packet["blocked_preview"] for item in chosen):
            suspended.append(dict(packet))
    return {"dependent_cases": [dict(row) for row in cases], "suspended_packets": suspended}


def case_document(form, preview_digest, treatments, fragments):
    return {
        "item": form["item"],
        "revision": form["revision"],
        "preview": form["preview"],
        "preview_digest": preview_digest,
        "basis": form["basis"],
        "treatments": sorted(treatments, key=c.encode),
        "fragments": sorted(fragments, key=lambda row: c.encode(row)),
    }


def verify_fragment_evidence(desk, vault, fragment_digest, included, preview_bytes):
    row = fragment_record(desk, fragment_digest)
    source = scan_material(desk, row["item"], row["revision"], row["source_path"])
    data = vault.check_blob(source["digest"], source["length"])
    if row["range_start"] is None:
        piece = data
    else:
        piece = data[row["range_start"]:row["range_end"]]
    c.required(hashlib.sha256(piece).hexdigest() == row["digest"] and len(piece) == row["length"],
               "fragment_integrity", "来源片段无法由封存原件重现", fragment=row["digest"])
    present = piece in preview_bytes
    c.required(present == included, "fragment_evidence",
               "片段在预览中的实际留存情况与申报范围不符", fragment=row["digest"],
               declared_included=included)
    return {
        "fragment": row["digest"], "included": included, "blob_verified": True,
        "evidence": "included_bytes_found" if included else "excluded_bytes_absent",
    }


def compute_checks(desk, vault, preview, fragments):
    preview_bytes = vault.check_blob(preview["digest"], preview["length"])
    alias = desk.row(
        "SELECT 1 FROM material WHERE digest=? AND classification<>'preview' LIMIT 1", (preview["digest"],),
    )
    c.required(alias is None and not preview["restricted"] and not preview["held"],
               "restricted_material", "预览与受限或隔离对象同字节，不能按净化件办理",
               digest=preview["digest"])
    entries = [
        verify_fragment_evidence(desk, vault, ref["fragment"], ref["included"], preview_bytes)
        for ref in fragments
    ]
    return {
        "preview_blob_verified": True,
        "preview_held": bool(preview["held"]),
        "preview_restricted": bool(preview["restricted"]),
        "restricted_alias_present": alias is not None,
        "fragments": entries,
    }


def register_case(registry, vault, actor, raw, now):
    with registry.transaction(now) as desk:
        return _register_case(desk, vault, actor, raw)


def _register_case(desk, vault, actor, raw):
    staff.require(desk, actor, "restorer", "curator")
    form = case_form(raw)
    preview = preview_material(desk, form["item"], form["revision"], form["preview"])
    c.required(not preview["held"], "blob_held", "预览正在隔离，不能建立净化案卷", digest=preview["digest"])
    c.required(not preview["restricted"], "restricted_material",
               "预览与受限内容同字节，不能按净化件办理", path=preview["path"])
    existing = desk.row("SELECT * FROM sanitization_case WHERE id=?", (form["case"],))
    fragments = sorted(form["fragments"], key=lambda row: row["fragment"])
    c.required(len({row["fragment"] for row in fragments}) == len(fragments),
               "invalid_input", "来源片段重复登记")
    lineage = preview["derived_from"]
    for ref in fragments:
        row = fragment_record(desk, ref["fragment"])
        c.required((row["item"], row["revision"]) == (form["item"], form["revision"]),
                   "fragment_scope", "片段与案卷不属于同一封存版本", fragment=ref["fragment"])
        c.required(row["source_path"] == lineage, "fragment_scope",
                   "片段来源与预览登记的原件不一致", fragment=ref["fragment"])
    treatments = sorted(form["treatments"], key=c.encode)
    c.required(len({c.encode(row) for row in treatments}) == len(treatments),
               "invalid_input", "净化措施重复登记")
    document = case_document(form, preview["digest"], treatments, fragments)
    fingerprint = c.checksum(document)
    if existing:
        c.required(existing["fingerprint"] == fingerprint and existing["submitted_by"] == actor,
                   "case_conflict", "案卷编号已被其他办理占用")
        return {**case_view(existing), "replayed": True}
    prior = desk.row(
        "SELECT id,state FROM sanitization_case WHERE item=? AND revision=? AND preview_path=? "
        "ORDER BY id LIMIT 1", (form["item"], form["revision"], form["preview"]),
    )
    c.required(prior is None or prior["state"] == "rejected",
               "case_conflict", "该预览已有在办或已批准的净化案卷")
    checks = compute_checks(desk, vault, preview, fragments)
    desk.run(
        "INSERT INTO sanitization_case(id,item,revision,preview_path,preview_digest,submitted_by,submitted_at,"
        "treatment,checks,fingerprint,state) VALUES (?,?,?,?,?,?,?,?,?,?,'pending')",
        (form["case"], form["item"], form["revision"], form["preview"], preview["digest"], actor, desk.now,
         c.serialize({"basis": form["basis"], "treatments": treatments}),
         c.serialize(checks), fingerprint),
    )
    desk.db.executemany(
        "INSERT INTO sanitization_scope(case_id,fragment,included) VALUES (?,?,?)",
        [(form["case"], ref["fragment"], int(ref["included"])) for ref in fragments],
    )
    audit(desk, "sanitization_registered", actor, form["case"], {
        "item": form["item"], "revision": form["revision"], "preview": form["preview"],
        "fragments": len(fragments),
    })
    return {**case_view(desk.row("SELECT * FROM sanitization_case WHERE id=?", (form["case"],))),
            "replayed": False}


def case_view(row):
    treatment = c.decode(row["treatment"])
    return {
        **{key: row[key] for key in ("id", "item", "revision", "preview_path", "preview_digest",
                                     "submitted_by", "submitted_at", "reviewed_by", "reviewed_at",
                                     "fingerprint", "state", "reject_reason")},
        "basis": treatment["basis"], "treatments": treatment["treatments"],
        "checks": c.decode(row["checks"]),
    }


def lookup_case(desk, code):
    row = desk.row("SELECT * FROM sanitization_case WHERE id=?", (c.identifier(code),))
    if row is None:
        raise c.Error("case_missing", "不存在此净化案卷")
    return row


def scope_rows(desk, case_id):
    return [
        {"fragment": row["fragment"], "included": bool(row["included"]),
         "protection": desk.row("SELECT protection FROM source_fragment WHERE digest=?",
                                (row["fragment"],))["protection"]}
        for row in desk.list("SELECT * FROM sanitization_scope WHERE case_id=? ORDER BY fragment", (case_id,))
    ]


def show_case(desk, actor, code):
    staff.require(desk, actor, "curator", "reviewer", "restorer")
    row = lookup_case(desk, code)
    view = case_view(row)
    view["scope"] = scope_rows(desk, code)
    return view


def review_case(registry, vault, actor, code, reject_reason, now):
    with registry.transaction(now) as desk:
        return _review_case(desk, vault, actor, code, reject_reason)


def _review_case(desk, vault, actor, code, reject_reason):
    staff.require(desk, actor, "reviewer", "curator")
    row = lookup_case(desk, code)
    c.required(row["submitted_by"] != actor, "separate_review", "经办人不能复核本人净化案卷")
    if row["state"] == "approved" and row["reviewed_by"] == actor and reject_reason is None:
        preview = preview_material(desk, row["item"], row["revision"], row["preview_path"])
        c.required(preview["digest"] == row["preview_digest"], "selection_changed",
                   "预览在核验后已改动，既有审批不能沿用")
        scope = [{"fragment": item["fragment"], "included": bool(item["included"])}
                 for item in desk.list("SELECT * FROM sanitization_scope WHERE case_id=?", (code,))]
        current_checks = compute_checks(desk, vault, preview, scope)
        c.required(current_checks == c.decode(row["checks"]), "sanitization_changed",
                   "实际核验结果与登记依据不一致，须重新登记案卷")
        return show_case(desk, actor, code)
    c.required(row["state"] == "pending", "invalid_state", "案卷不处于待复核状态")
    preview = preview_material(desk, row["item"], row["revision"], row["preview_path"])
    c.required(preview["digest"] == row["preview_digest"], "selection_changed",
               "预览在核验后已改动，既有审批不能沿用")
    scope = [{"fragment": item["fragment"], "included": bool(item["included"])}
             for item in desk.list("SELECT * FROM sanitization_scope WHERE case_id=?", (code,))]
    for ref in scope:
        fragment = fragment_record(desk, ref["fragment"])
        c.required(fragment["protection"] != "protected" or not ref["included"],
                   "fragment_protected", "案卷依赖的来源片段已被单独收回，须先核对",
                   fragment=ref["fragment"])
    current_checks = compute_checks(desk, vault, preview, scope)
    c.required(current_checks == c.decode(row["checks"]), "sanitization_changed",
               "实际核验结果与登记依据不一致，须重新登记案卷")
    if reject_reason is not None:
        desk.run("UPDATE sanitization_case SET state='rejected',reviewed_by=?,reviewed_at=?,reject_reason=? WHERE id=?",
                 (actor, desk.now, reject_reason, code))
        audit(desk, "sanitization_rejected", actor, code, {"reason": reject_reason})
    else:
        desk.run("UPDATE sanitization_case SET state='approved',reviewed_by=?,reviewed_at=? WHERE id=?",
                 (actor, desk.now, code))
        audit(desk, "sanitization_approved", actor, code, {
            "item": row["item"], "revision": row["revision"], "preview": row["preview_path"],
        })
    return show_case(desk, actor, code)


def list_cases(desk, actor, *, item, state, after, limit):
    staff.require(desk, actor, "curator", "reviewer", "restorer")
    clauses = ["id>?"]
    args = [after]
    if item is not None:
        clauses.append("item=?")
        args.append(item)
    if state is not None:
        clauses.append("state=?")
        args.append(state)
    rows = desk.list("SELECT * FROM sanitization_case WHERE " + " AND ".join(clauses)
                     + " ORDER BY id LIMIT ?", (*args, limit + 1))
    entries = [case_view(row) for row in rows[:limit]]
    return {"cases": entries, "next": entries[-1]["id"] if len(rows) > limit else None}


def approved_case(desk, item, revision, path, digest):
    return desk.row(
        "SELECT * FROM sanitization_case WHERE item=? AND revision=? AND preview_path=? "
        "AND preview_digest=? AND state='approved' ORDER BY reviewed_at DESC,id DESC LIMIT 1",
        (item, revision, path, digest),
    )


def protected_in_scope(desk, case_id):
    return desk.list(
        "SELECT f.digest,f.source_path,f.range_start,f.range_end FROM sanitization_scope s "
        "JOIN source_fragment f ON f.digest=s.fragment "
        "WHERE s.case_id=? AND s.included=1 AND f.protection='protected' ORDER BY f.digest",
        (case_id,),
    )


def classroom_entitlement(desk, item, revision, path, digest):
    """课堂预览的净化放行判定；不通过时抛出业务错误。"""
    case = approved_case(desk, item, revision, path, digest)
    c.required(case is not None, "sanitization_unverified",
               "预览没有绑定实际核验内容的已批准净化审核", path=path)
    blocked = protected_in_scope(desk, case["id"])
    c.required(not blocked, "fragment_protected",
               "预览依赖的来源片段已收回或归属待核，课堂交付暂停", path=path,
               fragments=[row["digest"] for row in blocked])
    return case


def release_list(desk, actor, *, item, after, limit):
    staff.require(desk, actor, "curator", "reviewer", "restorer")
    if item is None:
        rows = desk.list(
            "SELECT m.*,b.held,b.restricted,b.length FROM material m JOIN blob b USING(digest) "
            "JOIN item i ON i.code=m.item "
            "WHERE m.classification='preview' AND m.revision=i.head "
            "ORDER BY m.item,m.path LIMIT ? OFFSET ?", (limit + 1, after),
        )
    else:
        info = accessions.item_record(desk, item)
        rows = desk.list(
            "SELECT m.*,b.held,b.restricted,b.length FROM material m JOIN blob b USING(digest) "
            "WHERE m.classification='preview' AND m.item=? AND m.revision=? "
            "ORDER BY m.path LIMIT ? OFFSET ?", (item, info["head"], limit + 1, after),
        )
    entries = []
    for row in rows[:limit]:
        case = approved_case(desk, row["item"], row["revision"], row["path"], row["digest"])
        blockers = []
        if row["held"]:
            blockers.append("blob_held")
        if row["restricted"]:
            blockers.append("restricted_material")
        if case is None:
            blockers.append("sanitization_unverified")
            protected = []
        else:
            protected = [dict(item) for item in protected_in_scope(desk, case["id"])]
            if protected:
                blockers.append("fragment_protected")
        entries.append({
            "item": row["item"], "revision": row["revision"], "path": row["path"], "digest": row["digest"],
            "case": case["id"] if case else None, "protected_fragments": protected,
            "releasable": not blockers, "blockers": blockers,
        })
    return {"releases": entries, "next": after + limit if len(rows) > limit else None}
