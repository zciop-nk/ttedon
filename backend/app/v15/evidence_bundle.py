"""F04-08 · F09-07 증빙 묶음 — 사건·이용권의 증빙을 ZIP 한 파일로 내려받는다.

- 이용권(pass_id): 그 이용권에 연결된 증빙을 모은다.
- 사건(case_id): 그 사건에 연결된 증빙 + 사건의 이용권에 연결된 증빙을 모은다.
- 선택(evidence_ids): 고른 증빙만 모은다.

정직하게: 떼돈은 원본 사진·PDF 파일을 저장하지 않는다(마스킹한 원문만 저장).
그래서 ZIP에는 증빙마다 저장된 마스킹 원문·요약을 텍스트로 담고, 무엇이 왜 들어갔는지
`manifest.json` · `README.txt`로 함께 적는다. 없는 원본을 있는 척 채우지 않는다
(`has_original: false`).

묶음 기록은 `evidence_bundle` 문서로 남기고, 내려받기는 만든 시점의 증빙 ID 목록으로
다시 만든다(내용은 항상 마스킹된 저장소 값 그대로).
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from typing import Any

from app.approval.store import new_id, now
from app.p0b import ocr_guard
from app.passes import pauses
from app.passes import registration as reg
from app.v15 import evidence_links as ev

EVIDENCE_BUNDLE = "evidence_bundle"  # doc_id = bundle_id
MAX_BUNDLE_ITEMS = 100
MAX_TEXT_CHARS = 50_000

KIND_LABEL = {
    "contract": "계약서",
    "receipt": "영수증",
    "sms": "문자",
    "notice": "공지",
    "usage_record": "이용 기록",
}
STATUS_LABEL = {
    "linked": "연결됨",
    "needs_confirmation": "확인 대기",
    "unmatched": "연결 안 됨",
    "unlinked": "연결 해제",
}
SCOPE_LABEL = {"case": "사건", "pass": "이용권", "custom": "선택"}

DISCLAIMER = (
    "떼돈은 원본 사진·PDF 파일을 저장하지 않아요. 이 묶음에는 저장된 마스킹 원문과 요약만 담겨요."
)


class BundleError(Exception):
    def __init__(self, status: int, code: str, detail: str, extra: dict | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def _iso(dt=None) -> str:
    return (dt or now()).isoformat()


def _masked(text: str | None) -> str:
    if not text:
        return ""
    masked, _ = ocr_guard.mask_pii(str(text))
    return masked[:MAX_TEXT_CHARS]


def _safe_name(name: str | None, fallback: str) -> str:
    """ZIP 안에 넣을 파일 이름. 경로 구분자·제어문자·상위 폴더(..)를 지운다."""
    raw = (name or "").strip() or fallback
    raw = raw.replace("\\", "/").split("/")[-1]
    raw = re.sub(r'[\x00-\x1f\x7f:*?"<>|]', "_", raw)
    raw = raw.replace("..", "_")
    raw = raw.strip(" .")
    if not raw:
        raw = fallback
    return raw[:60]


def _item_text(store, item: dict[str, Any]) -> tuple[str, str]:
    """(검색·묶음에 쓸 원문, 출처) — 업로드 문서는 마스킹 원문 전체, 수동 증빙은 저장된 기록."""
    parts: list[str] = []
    source = "none"
    intake_id = item.get("intake_id")
    if intake_id:
        hit = store.get_doc(reg.PASS_INTAKE, intake_id)
        if hit is not None:
            text = str(hit[1].get("source_text_masked") or "").strip()
            if text:
                parts.append(text)
                source = "full_text"
    if item.get("text_excerpt") and source == "none":
        parts.append(str(item["text_excerpt"]))
        source = "excerpt"
    if not parts:
        return "", source
    return "\n\n".join(parts), source


def _has_search_text(store, evidence_id: str) -> bool:
    hit = store.get_doc("evidence_text", evidence_id)
    return bool(hit and str(hit[1].get("text") or "").strip())


def _full_item_text(store, item: dict[str, Any]) -> tuple[str, str]:
    """원문 텍스트와 출처. 예전에 가리지 않고 저장한 기록도 있어 내보낼 때 다시 가린다."""
    text, source = _stored_item_text(store, item)
    return _masked(text), source


def _stored_item_text(store, item: dict[str, Any]) -> tuple[str, str]:
    """업로드 원문 → 수동 증빙 전문 → 300자 요약 순으로 고른다."""
    text, source = _item_text(store, item)
    if source == "full_text":
        return text, source
    hit = store.get_doc("evidence_text", item["evidence_id"])
    if hit is not None and str(hit[1].get("text") or "").strip():
        return str(hit[1]["text"]), "full_text"
    return text, source


def _bundle_items(
    store,
    *,
    pass_id: str | None,
    case_id: str | None,
    evidence_ids: list[str] | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """묶음에 넣을 증빙(병합 view). (items, resolved_pass_id)."""
    if case_id:
        case = store.get_case(case_id)
        if case is None:
            raise BundleError(404, "case_not_found", f"사건 없음: {case_id}")
        resolved_pass = pass_id or case.pass_id
        rows: dict[str, dict[str, Any]] = {}
        for item in ev.list_evidence(store, pass_id=resolved_pass):
            rows[item["evidence_id"]] = {**item, "_scope_match": "pass"}
        for item in ev.list_evidence(store):
            if item.get("case_id") == case_id:
                rows[item["evidence_id"]] = {**item, "_scope_match": "case"}
        return list(rows.values()), resolved_pass
    if pass_id:
        if store.get_pass(pass_id) is None:
            raise BundleError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        rows = [
            {**item, "_scope_match": "pass"} for item in ev.list_evidence(store, pass_id=pass_id)
        ]
        return rows, pass_id
    if evidence_ids:
        ids = list(dict.fromkeys(str(x) for x in evidence_ids if str(x).strip()))
        if len(ids) > MAX_BUNDLE_ITEMS:
            raise BundleError(
                422,
                "too_many_items",
                f"한 묶음에는 증빙을 {MAX_BUNDLE_ITEMS}개까지 넣을 수 있어요",
            )
        rows = []
        pass_ids: set[str] = set()
        for eid in ids:
            try:
                item = ev.get_evidence(store, eid)
            except ev.EvidenceError as e:
                raise BundleError(e.status, e.code, e.detail) from e
            rows.append({**item, "_scope_match": "selected"})
            if item.get("pass_id"):
                pass_ids.add(str(item["pass_id"]))
        return rows, (next(iter(pass_ids)) if len(pass_ids) == 1 else None)
    raise BundleError(
        422, "scope_required", "묶을 범위(pass_id · case_id · evidence_ids)를 골라 주세요"
    )


def _pass_summary_text(store, p) -> str:
    c, pay, u = p.contract, p.payment, p.usage
    lines = [
        "[이용권 요약]",
        f"이용권 ID: {p.pass_id}",
        f"업체: {p.business.name}" + (f" {p.business.branch}" if p.business.branch else ""),
        f"상품: {c.product_name}",
        f"총 횟수: {c.total_sessions if c.total_sessions is not None else '확인 못 함'}",
        f"사용 횟수: {u.used_sessions if u.used_sessions is not None else '확인 못 함'}",
        f"결제 금액: {pay.amount:,}원 · 결제일 {pay.paid_on.isoformat()}",
        f"계약일: {c.signed_on.isoformat()}",
        f"만료일: {c.expires_on.isoformat() if c.expires_on else '적혀 있지 않음'}",
        f"계약 버전: {c.version}",
    ]
    state = pauses.pause_state(store, p.pass_id)
    if state["history"]:
        lines.append("")
        lines.append("[휴회·연장 이력]")
        for row in state["history"]:
            lines.append(
                f"- {row['kind_label']} {row['starts_on']}~{row['ends_on']} ({row['days']}일) · "
                f"{row['status_label']} · 만료일 {row['expires_on_before']} → "
                f"{row['expires_on_after']}"
            )
    if c.clauses:
        lines.append("")
        lines.append("[계약 조항]")
        for cl in c.clauses:
            lines.append(f"- {cl.title}: {_masked(cl.text)}")
    return "\n".join(lines)


def _case_summary_text(store, case) -> str:
    lines = [
        "[사건 요약]",
        f"사건 ID: {case.case_id}",
        f"이용권 ID: {case.pass_id}",
        f"판단: {case.decision}",
        f"요약: {_masked(case.summary)}",
        f"사유: {', '.join(str(r) for r in case.reasons)}",
        f"접수 시각: {case.created_at.isoformat()}",
    ]
    notice = store.get_notice(case.notice_id)
    if notice is not None and getattr(notice, "body", ""):
        lines.append("")
        lines.append("[받은 소식 원문]")
        lines.append(_masked(notice.body))
    return "\n".join(lines)


def _manifest_item(store, item: dict[str, Any], index: int) -> tuple[dict[str, Any], str, str]:
    text, text_source = _full_item_text(store, item)
    filename = ocr_guard.mask_filename(item.get("filename"))
    kind = str(item.get("kind") or "contract")
    fallback = f"{kind}_{item.get('evidence_id')}.txt"
    base = _safe_name(filename, fallback)
    base = re.sub(r"\.(pdf|jpe?g|png|webp|gif|heic|docx?|xlsx?|txt)$", "", base, flags=re.I)
    name = f"evidence/{index:02d}_{base}_{item.get('evidence_id')}.txt"
    entry = {
        "index": index,
        "evidence_id": item.get("evidence_id"),
        "kind": kind,
        "kind_label": KIND_LABEL.get(kind, kind),
        "filename": filename,
        "source": item.get("source"),
        "status": item.get("status"),
        "status_label": STATUS_LABEL.get(str(item.get("status")), str(item.get("status"))),
        "pass_id": item.get("pass_id"),
        "case_id": item.get("case_id"),
        "scope_match": item.get("_scope_match"),
        "has_original": False,
        "has_text": bool(text),
        "text_source": text_source,
        "text_chars": len(text),
        "created_at": item.get("created_at"),
        "file": name,
    }
    body = _item_body(entry, item, text, text_source)
    return entry, name, body


def _item_body(entry: dict[str, Any], item: dict[str, Any], text: str, text_source: str) -> str:
    ident = item.get("identifiers") or {}
    ident_lines = [
        f"- {key}: {_masked(str(ident.get(key)))}"
        for key in sorted(ident)
        if ident.get(key) is not None
    ]
    lines = [
        "[증빙]",
        f"증빙 ID: {entry['evidence_id']}",
        f"종류: {entry['kind_label']}",
        f"파일 이름: {entry['filename'] or '기록 없음'}",
        f"연결 상태: {entry['status_label']}",
        f"연결 이용권: {entry['pass_id'] or '없음'}",
        f"연결 사건: {entry['case_id'] or '없음'}",
        f"넣은 시각: {entry['created_at']}",
        "원본 파일 저장 여부: 저장하지 않음 (마스킹 원문만 보관)",
        f"원문 출처: {text_source}",
    ]
    if ident_lines:
        lines.append("")
        lines.append("[증빙의 핵심 정보]")
        lines.extend(ident_lines)
    conflicts = item.get("conflicts") or []
    if conflicts:
        lines.append("")
        lines.append("[이용권과 다른 부분]")
        lines.extend(f"- {_masked(c.get('message') or c.get('field'))}" for c in conflicts)
    lines.append("")
    lines.append("[원문 또는 저장된 요약]")
    lines.append(
        text if text else "원문 텍스트가 저장되어 있지 않아요 (파일 이름과 핵심 정보만 있어요)."
    )
    return "\n".join(lines)


def create_bundle(
    store,
    *,
    pass_id: str | None = None,
    case_id: str | None = None,
    evidence_ids: list[str] | None = None,
    title: str | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """증빙 묶음 기록을 만든다(파일은 내려받을 때 만든다)."""
    stamp = as_of or now()
    with store.lock:
        rows, resolved_pass = _bundle_items(
            store, pass_id=pass_id, case_id=case_id, evidence_ids=evidence_ids
        )
        if len(rows) > MAX_BUNDLE_ITEMS:
            raise BundleError(
                422,
                "too_many_items",
                f"한 묶음에는 증빙을 {MAX_BUNDLE_ITEMS}개까지 넣을 수 있어요 ({len(rows)}개)",
            )
        rows.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("evidence_id") or "")))
        bundle_id = new_id("bundle")
        scope = "case" if case_id else ("pass" if pass_id else "custom")
        if scope == "custom" and len(rows) == 0:
            raise BundleError(422, "empty_bundle", "묶을 증빙이 없어요")

        entries: list[dict[str, Any]] = []
        for i, item in enumerate(rows, 1):
            entry, _name, _body = _manifest_item(store, item, i)
            entries.append(entry)

        if scope == "case":
            case = store.get_case(case_id)
            p = store.get_pass(case.pass_id) if case else None
            default_title = (
                f"{p.business.name} · 사건 증빙 {len(entries)}개"
                if p is not None
                else f"사건 증빙 {len(entries)}개"
            )
        elif scope == "pass":
            p = store.get_pass(pass_id)
            default_title = (
                f"{p.business.name} · {p.contract.product_name} 증빙 {len(entries)}개"
                if p is not None
                else f"이용권 증빙 {len(entries)}개"
            )
        else:
            default_title = f"선택한 증빙 {len(entries)}개"

        record = {
            "bundle_id": bundle_id,
            "scope": scope,
            "scope_label": SCOPE_LABEL[scope],
            "pass_id": resolved_pass,
            "case_id": case_id,
            "title": _masked((title or "").strip()[:120] or default_title),
            "filename": f"ttedon-evidence-{bundle_id}.zip",
            "item_count": len(entries),
            "items": entries,
            "created_at": _iso(stamp),
            "disclaimer": DISCLAIMER,
        }
        store.put_doc(EVIDENCE_BUNDLE, bundle_id, record)
        return _view(record)


def _view(record: dict[str, Any]) -> dict[str, Any]:
    out = dict(record)
    out["download_url"] = f"/api/evidence-bundles/{record['bundle_id']}/download"
    return out


def get_bundle(store, bundle_id: str) -> dict[str, Any]:
    hit = store.get_doc(EVIDENCE_BUNDLE, bundle_id)
    if hit is None:
        raise BundleError(404, "bundle_not_found", f"증빙 묶음 없음: {bundle_id}")
    return _view(hit[1])


def list_bundles(
    store, *, pass_id: str | None = None, case_id: str | None = None
) -> dict[str, Any]:
    rows = []
    for _id, _v, body in store.list_docs(EVIDENCE_BUNDLE):
        if pass_id is not None and body.get("pass_id") != pass_id:
            continue
        if case_id is not None and body.get("case_id") != case_id:
            continue
        rows.append(_view(body))
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"count": len(rows), "items": rows, "disclaimer": DISCLAIMER}


def _zip_time(iso: str | None) -> tuple[int, int, int, int, int, int]:
    try:
        dt = datetime.fromisoformat(str(iso))
        return (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)
    except (TypeError, ValueError):
        return (2026, 1, 1, 0, 0, 0)


def build_zip(store, bundle_id: str) -> tuple[bytes, str]:
    """묶음 기록의 증빙 ID로 ZIP 파일을 만든다. (bytes, filename)."""
    record = get_bundle(store, bundle_id)
    stamp = _zip_time(record.get("created_at"))
    buf = io.BytesIO()
    manifest = {
        "bundle_id": record["bundle_id"],
        "scope": record["scope"],
        "scope_label": record["scope_label"],
        "pass_id": record.get("pass_id"),
        "case_id": record.get("case_id"),
        "title": record["title"],
        "created_at": record.get("created_at"),
        "item_count": record.get("item_count"),
        "has_original_files": False,
        "note": DISCLAIMER,
        "items": record.get("items") or [],
    }

    readme = [
        "떼돈 증빙 묶음",
        f"묶음 ID: {record['bundle_id']}",
        f"제목: {record['title']}",
        f"만든 시각: {record.get('created_at')}",
        f"범위: {record['scope_label']}"
        + (f" · 이용권 {record.get('pass_id')}" if record.get("pass_id") else "")
        + (f" · 사건 {record.get('case_id')}" if record.get("case_id") else ""),
        f"증빙 수: {len(manifest['items'])}개",
        "",
        DISCLAIMER,
        "",
        "[증빙 목록]",
    ]

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:

        def put(name: str, data: str) -> None:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data.encode("utf-8"))

        for entry in manifest["items"]:
            if entry["index"] <= MAX_BUNDLE_ITEMS:
                readme.append(
                    f"{entry['index']:02d}. {entry['kind_label']} · "
                    f"{entry['filename'] or entry['evidence_id']}"
                    f" · {entry['status_label']} · {entry['file']}"
                    f" ({'원문' if entry['has_text'] else '원문 없음'}, {entry['text_chars']}자)"
                )
        put("README.txt", "\n".join(readme) + "\n")
        put("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")

        p = store.get_pass(record["pass_id"]) if record.get("pass_id") else None
        if p is not None:
            put("pass_summary.txt", _pass_summary_text(store, p) + "\n")
        if record.get("case_id"):
            case = store.get_case(record["case_id"])
            if case is not None:
                put("case_summary.txt", _case_summary_text(store, case) + "\n")

        for entry in manifest["items"]:
            try:
                item = ev.get_evidence(store, entry["evidence_id"])
            except ev.EvidenceError:
                continue
            text, text_source = _full_item_text(store, item)
            put(entry["file"], _item_body(entry, item, text, text_source) + "\n")

    return buf.getvalue(), record["filename"]


def evidence_text_for_search(store, item: dict[str, Any]) -> tuple[str, str]:
    """검색에 쓸 원문과 출처. evidence_bundle과 같은 규칙을 쓴다."""
    return _full_item_text(store, item)


__all__ = [
    "DISCLAIMER",
    "EVIDENCE_BUNDLE",
    "KIND_LABEL",
    "MAX_BUNDLE_ITEMS",
    "MAX_TEXT_CHARS",
    "SCOPE_LABEL",
    "STATUS_LABEL",
    "BundleError",
    "build_zip",
    "create_bundle",
    "evidence_text_for_search",
    "get_bundle",
    "list_bundles",
]
