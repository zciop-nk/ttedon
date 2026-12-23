"""B16 정산 대사 골격 — PG 정산 내역(CSV) ↔ 내부 결제 기록 결정형 대조.

원칙
- PG 정산 API를 호출하지 않는다. 운영자가 PG 관리자 콘솔에서 내려받은 정산 CSV를 올리면
  서버가 파싱해 저장하고, 내부 결제 기록(``billing_store`` 의 ``payment``)과 결정형으로 맞춘다.
- 분류는 네 가지뿐이다: ``matched``(일치) · ``amount_mismatch``(금액불일치) ·
  ``internal_missing``(내부누락: PG 정산에는 있는데 내부 결제 기록이 없음) ·
  ``pg_missing``(PG누락: 내부 결제 기록은 있는데 PG 정산 내역에 없음).
- 대조 대상 내부 기록은 실제로 돈이 오간 상태(``paid`` · ``partially_refunded`` · ``refunded``)만
  본다. ``pending`` · ``failed`` · ``cancelled`` 는 대조에서 뺀다.
- 대조 금액은 결제 금액(``amount_krw``) 기준이다. 환불액은 행에 따로 표시만 한다
  (PG 정산 파일에 수수료·차감 항목이 생기면 그때 규칙을 확정한다 — 아직 가설).
- 같은 CSV(같은 행 내용)를 다시 올리면 새 배치를 만들지 않고 처음 배치를 돌려준다(멱등).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime
from typing import Any

from app.v15.common import now_kst

COLLECTION_SETTLEMENT = "settlement_batch"
COLLECTION_RECON_RUN = "reconciliation_run"

MATCHED = "matched"
AMOUNT_MISMATCH = "amount_mismatch"
INTERNAL_MISSING = "internal_missing"
PG_MISSING = "pg_missing"

CLASSIFICATIONS = (MATCHED, AMOUNT_MISMATCH, INTERNAL_MISSING, PG_MISSING)
CLASSIFICATION_LABEL = {
    MATCHED: "일치",
    AMOUNT_MISMATCH: "금액불일치",
    INTERNAL_MISSING: "내부누락",
    PG_MISSING: "PG누락",
}

# 대조 대상 내부 결제 상태 (돈이 실제로 오간 기록)
INTERNAL_PAID_STATUSES = ("paid", "partially_refunded", "refunded")

MAX_CSV_BYTES = 1_000_000
MAX_ROWS = 5_000

# CSV 헤더 별칭 (소문자·공백 제거 후 비교)
_PAYMENT_ID_HEADERS = ("payment_id", "order_id", "주문번호", "가맹점주문번호")
_AMOUNT_HEADERS = ("amount_krw", "amount", "settlement_amount", "정산금액", "금액")
_TX_ID_HEADERS = ("pg_tx_id", "tx_id", "transaction_id", "거래번호")
_SETTLED_AT_HEADERS = ("settled_at", "settlement_date", "정산일", "정산일자")
REQUIRED_COLUMNS = ("payment_id", "amount_krw")
OPTIONAL_COLUMNS = ("pg_tx_id", "settled_at")
COLUMN_LABEL = {
    "payment_id": "결제번호(payment_id)",
    "amount_krw": "금액(amount_krw)",
    "pg_tx_id": "PG 거래번호(pg_tx_id)",
    "settled_at": "정산일(settled_at)",
}


class ReconciliationError(Exception):
    """정산 대사 거절 사유(HTTP 상태 + 코드 + 안내 + 추가 필드)."""

    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def _iso(moment: datetime | None = None) -> str:
    return (moment or now_kst()).isoformat()


def _norm_header(value: str) -> str:
    return "".join(str(value or "").strip().lower().split())


def _map_headers(header_row: list[str]) -> dict[str, int]:
    """CSV 헤더 → (표준 열 이름, 열 index). 모르는 열은 무시한다."""
    normalized = [_norm_header(h) for h in header_row]
    mapping: dict[str, int] = {}
    for canonical, aliases in (
        ("payment_id", _PAYMENT_ID_HEADERS),
        ("amount_krw", _AMOUNT_HEADERS),
        ("pg_tx_id", _TX_ID_HEADERS),
        ("settled_at", _SETTLED_AT_HEADERS),
    ):
        for idx, name in enumerate(normalized):
            if name in aliases:
                mapping[canonical] = idx
                break
    missing = [c for c in REQUIRED_COLUMNS if c not in mapping]
    if missing:
        names = ", ".join(COLUMN_LABEL[c] for c in missing)
        raise ReconciliationError(
            422,
            "invalid_settlement_csv",
            (
                f"정산 CSV에 필요한 열이 없어요: {names}. "
                "첫 줄에 헤더(payment_id, amount_krw)를 넣어 주세요"
            ),
            {"missing_columns": missing, "required_columns": list(REQUIRED_COLUMNS)},
        )
    return mapping


def _parse_amount(raw: str, row_no: int) -> int:
    text = str(raw or "").strip().replace(",", "").replace("원", "").replace("₩", "").strip()
    if not text:
        raise ReconciliationError(
            422,
            "invalid_settlement_row",
            f"{row_no}번째 행의 금액이 비어 있어요",
            {"row": row_no, "column": "amount_krw"},
        )
    try:
        amount = int(text)
    except ValueError as exc:
        raise ReconciliationError(
            422,
            "invalid_settlement_row",
            f"{row_no}번째 행의 금액을 숫자로 읽을 수 없어요: {raw!r}",
            {"row": row_no, "column": "amount_krw"},
        ) from exc
    if amount < 0:
        raise ReconciliationError(
            422,
            "invalid_settlement_row",
            f"{row_no}번째 행의 금액은 0원 이상이어야 해요",
            {"row": row_no, "column": "amount_krw"},
        )
    return amount


def parse_settlement_csv(raw: bytes | str) -> list[dict[str, Any]]:
    """정산 CSV를 결정형으로 읽는다. 헤더·행 검증 실패는 422 ReconciliationError."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_CSV_BYTES:
            raise ReconciliationError(
                413,
                "settlement_file_too_large",
                f"정산 CSV는 {MAX_CSV_BYTES:,}바이트 이하여야 해요",
                {"max_bytes": MAX_CSV_BYTES},
            )
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ReconciliationError(
                422,
                "invalid_settlement_csv",
                "정산 CSV는 UTF-8 텍스트여야 해요",
            ) from exc
    else:
        text = raw.lstrip("\ufeff")
    if not text.strip():
        raise ReconciliationError(422, "invalid_settlement_csv", "정산 CSV가 비어 있어요")

    reader = csv.reader(io.StringIO(text))
    rows = [row for row in reader if any(str(cell).strip() for cell in row)]
    if not rows:
        raise ReconciliationError(422, "invalid_settlement_csv", "정산 CSV가 비어 있어요")
    mapping = _map_headers(rows[0])
    data_rows = rows[1:]
    if not data_rows:
        raise ReconciliationError(
            422, "invalid_settlement_csv", "정산 CSV에 헤더만 있고 행이 없어요"
        )
    if len(data_rows) > MAX_ROWS:
        raise ReconciliationError(
            413,
            "settlement_file_too_large",
            f"정산 CSV는 한 번에 {MAX_ROWS:,}행까지 올릴 수 있어요",
            {"max_rows": MAX_ROWS},
        )

    def cell(row: list[str], key: str) -> str:
        idx = mapping.get(key)
        if idx is None or idx >= len(row):
            return ""
        return str(row[idx]).strip()

    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for offset, row in enumerate(data_rows):
        row_no = offset + 2  # 헤더가 1번째 줄
        payment_id = cell(row, "payment_id")
        if not payment_id:
            raise ReconciliationError(
                422,
                "invalid_settlement_row",
                f"{row_no}번째 행의 결제번호(payment_id)가 비어 있어요",
                {"row": row_no, "column": "payment_id"},
            )
        if len(payment_id) > 120:
            raise ReconciliationError(
                422,
                "invalid_settlement_row",
                f"{row_no}번째 행의 결제번호가 너무 길어요(최대 120자)",
                {"row": row_no, "column": "payment_id"},
            )
        if payment_id in seen:
            raise ReconciliationError(
                422,
                "duplicate_settlement_row",
                f"같은 결제번호가 정산 CSV에 두 번 있어요: {payment_id} ({row_no}번째 행)",
                {"row": row_no, "payment_id": payment_id},
            )
        seen.add(payment_id)
        amount = _parse_amount(cell(row, "amount_krw"), row_no)
        pg_tx_id = cell(row, "pg_tx_id")[:200] or None
        settled_at = cell(row, "settled_at")[:40] or None
        parsed.append(
            {
                "payment_id": payment_id,
                "pg_tx_id": pg_tx_id,
                "amount_krw": amount,
                "settled_at": settled_at,
            }
        )
    return parsed


def _batch_id(rows: list[dict[str, Any]]) -> str:
    canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "stl-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def upload_settlement(
    reg,
    *,
    raw: bytes,
    filename: str | None = None,
    uploaded_by: str | None = None,
    now_dt: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """정산 CSV를 읽어 배치로 저장한다. 같은 내용이면 처음 배치를 돌려준다(중복 False)."""
    rows = parse_settlement_csv(raw)
    batch_id = _batch_id(rows)
    with reg.lock:
        existing = reg.get(COLLECTION_SETTLEMENT, batch_id)
        if existing is not None:
            return dict(existing), False
        moment = _iso(now_dt)
        batch = {
            "batch_id": batch_id,
            "filename": (str(filename or "").strip()[:200]) or None,
            "row_count": len(rows),
            "total_krw": sum(int(r["amount_krw"]) for r in rows),
            "uploaded_at": moment,
            "uploaded_by": str(uploaded_by or "").strip()[:80] or None,
            "rows": rows,
            "note": (
                "운영자가 올린 PG 정산 CSV를 파싱해 저장한 배치예요. 원본 파일은 보관하지 않아요"
            ),
        }
        reg.put(COLLECTION_SETTLEMENT, batch_id, batch)
    return dict(batch), True


def _batch_summary(batch: dict[str, Any]) -> dict[str, Any]:
    return {
        "batch_id": batch.get("batch_id"),
        "filename": batch.get("filename"),
        "row_count": int(batch.get("row_count") or 0),
        "total_krw": int(batch.get("total_krw") or 0),
        "uploaded_at": batch.get("uploaded_at"),
        "uploaded_by": batch.get("uploaded_by"),
    }


def list_settlements(reg) -> dict[str, Any]:
    batches = [dict(b) for b in reg.list(COLLECTION_SETTLEMENT)]
    batches.sort(
        key=lambda b: (str(b.get("uploaded_at") or ""), str(b.get("batch_id") or "")), reverse=True
    )
    return {
        "count": len(batches),
        "batches": [_batch_summary(b) for b in batches],
        "note": "PG 정산 CSV로 올린 배치 목록이에요(최신 순)",
    }


def get_settlement(reg, batch_id: str) -> dict[str, Any]:
    batch = reg.get(COLLECTION_SETTLEMENT, batch_id)
    if batch is None:
        raise ReconciliationError(
            404,
            "settlement_batch_not_found",
            f"정산 배치를 찾을 수 없어요: {batch_id}",
            {"batch_id": batch_id},
        )
    return dict(batch)


def _latest_batch(reg) -> dict[str, Any] | None:
    batches = [dict(b) for b in reg.list(COLLECTION_SETTLEMENT)]
    if not batches:
        return None
    batches.sort(key=lambda b: (str(b.get("uploaded_at") or ""), str(b.get("batch_id") or "")))
    return batches[-1]


def reconcile(
    reg,
    *,
    batch_id: str | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """정산 배치 1개와 내부 결제 기록을 결정형으로 대조한다."""
    if batch_id:
        batch = get_settlement(reg, batch_id)
    else:
        batch = _latest_batch(reg)
        if batch is None:
            raise ReconciliationError(
                409,
                "settlement_required",
                "대조할 PG 정산 내역이 없어요. 먼저 정산 CSV를 올려 주세요",
            )
    settlement_rows = [dict(r) for r in batch.get("rows") or []]

    internal = [
        dict(p)
        for p in reg.list("payment")
        if p.get("status") in INTERNAL_PAID_STATUSES and int(p.get("amount_krw") or 0) > 0
    ]
    by_payment_id = {str(p["payment_id"]): p for p in internal}
    by_tx_id = {str(p.get("pg_tx_id")): p for p in internal if str(p.get("pg_tx_id") or "").strip()}

    matched_internal_ids: set[str] = set()
    out_rows: list[dict[str, Any]] = []

    for srow in settlement_rows:
        payment_id = str(srow.get("payment_id") or "")
        settlement_amount = int(srow.get("amount_krw") or 0)
        tx_id = str(srow.get("pg_tx_id") or "").strip() or None
        payment = by_payment_id.get(payment_id)
        matched_by = "payment_id" if payment is not None else None
        if payment is None and tx_id:
            payment = by_tx_id.get(tx_id)
            matched_by = "pg_tx_id" if payment is not None else None
        if payment is None:
            out_rows.append(
                {
                    "payment_id": payment_id,
                    "pg_tx_id": tx_id,
                    "classification": INTERNAL_MISSING,
                    "label": CLASSIFICATION_LABEL[INTERNAL_MISSING],
                    "settlement_amount_krw": settlement_amount,
                    "internal_amount_krw": None,
                    "difference_krw": settlement_amount,
                    "internal_payment_id": None,
                    "internal_status": None,
                    "internal_refunded_krw": 0,
                    "internal_test_mode": False,
                    "matched_by": None,
                    "settled_at": srow.get("settled_at"),
                    "note": "PG 정산에는 있는데 내부 결제 기록에서 찾지 못했어요",
                }
            )
            continue
        internal_id = str(payment["payment_id"])
        matched_internal_ids.add(internal_id)
        internal_amount = int(payment.get("amount_krw") or 0)
        diff = settlement_amount - internal_amount
        classification = MATCHED if diff == 0 else AMOUNT_MISMATCH
        out_rows.append(
            {
                "payment_id": payment_id,
                "pg_tx_id": tx_id or payment.get("pg_tx_id"),
                "classification": classification,
                "label": CLASSIFICATION_LABEL[classification],
                "settlement_amount_krw": settlement_amount,
                "internal_amount_krw": internal_amount,
                "difference_krw": diff,
                "internal_payment_id": internal_id,
                "internal_status": payment.get("status"),
                "internal_refunded_krw": int(payment.get("refunded_krw") or 0),
                "internal_test_mode": bool(payment.get("test_mode")),
                "matched_by": matched_by,
                "settled_at": srow.get("settled_at"),
                "note": (
                    "금액이 다르게 정산됐어요. 차액을 확인해 주세요"
                    if classification == AMOUNT_MISMATCH
                    else None
                ),
            }
        )

    for payment in internal:
        internal_id = str(payment["payment_id"])
        if internal_id in matched_internal_ids:
            continue
        internal_amount = int(payment.get("amount_krw") or 0)
        out_rows.append(
            {
                "payment_id": internal_id,
                "pg_tx_id": payment.get("pg_tx_id"),
                "classification": PG_MISSING,
                "label": CLASSIFICATION_LABEL[PG_MISSING],
                "settlement_amount_krw": None,
                "internal_amount_krw": internal_amount,
                "difference_krw": -internal_amount,
                "internal_payment_id": internal_id,
                "internal_status": payment.get("status"),
                "internal_refunded_krw": int(payment.get("refunded_krw") or 0),
                "internal_test_mode": bool(payment.get("test_mode")),
                "matched_by": None,
                "settled_at": None,
                "note": "내부 결제 기록은 있는데 이 정산 내역에서 찾지 못했어요",
            }
        )

    order = {name: idx for idx, name in enumerate(CLASSIFICATIONS)}
    out_rows.sort(
        key=lambda r: (order.get(r["classification"], 99), str(r.get("payment_id") or ""))
    )

    counts = {name: 0 for name in CLASSIFICATIONS}
    for row in out_rows:
        counts[row["classification"]] = counts.get(row["classification"], 0) + 1
    settlement_total = sum(int(r.get("amount_krw") or 0) for r in settlement_rows)
    internal_total = sum(int(p.get("amount_krw") or 0) for p in internal)
    matched_total = sum(
        int(r["settlement_amount_krw"] or 0) for r in out_rows if r["classification"] == MATCHED
    )
    mismatch_difference = sum(
        int(r["difference_krw"] or 0)
        for r in out_rows
        if r["classification"] in (AMOUNT_MISMATCH, INTERNAL_MISSING, PG_MISSING)
    )
    executed_at = _iso(now_dt)
    run_id = (
        "rec-"
        + hashlib.sha256(f"{batch['batch_id']}|{executed_at}|{len(out_rows)}".encode()).hexdigest()[
            :12
        ]
    )
    result = {
        "run_id": run_id,
        "batch_id": batch["batch_id"],
        "executed_at": executed_at,
        "summary": {
            "settlement_row_count": len(settlement_rows),
            "internal_paid_count": len(internal),
            "matched_count": counts[MATCHED],
            "amount_mismatch_count": counts[AMOUNT_MISMATCH],
            "internal_missing_count": counts[INTERNAL_MISSING],
            "pg_missing_count": counts[PG_MISSING],
            "needs_review_count": counts[AMOUNT_MISMATCH]
            + counts[INTERNAL_MISSING]
            + counts[PG_MISSING],
            "settlement_total_krw": settlement_total,
            "internal_total_krw": internal_total,
            "matched_total_krw": matched_total,
            "difference_krw": settlement_total - internal_total,
            "unmatched_amount_difference_krw": mismatch_difference,
        },
        "counts": counts,
        "rows": out_rows,
        "notes": [
            "대조 금액은 결제 금액(amount_krw) 기준이에요. 환불액은 따로 표시만 해요",
            "내부 결제 기록 중 돈이 오간 상태(paid·partially_refunded·refunded)만 대조했어요",
            "PG 정산 API는 호출하지 않았어요. 올려 주신 CSV와 내부 기록만 비교했어요",
        ],
        "pg_api_called": False,
        "hypothesis": True,
    }
    with reg.lock:
        reg.put(COLLECTION_RECON_RUN, str(batch["batch_id"]), result)
    return result


def latest_run_for(reg, batch_id: str) -> dict[str, Any] | None:
    hit = reg.get(COLLECTION_RECON_RUN, batch_id)
    return dict(hit) if hit is not None else None


def overview(reg, *, payment_connected: bool, billing_provider: str) -> dict[str, Any]:
    """``/admin/reconciliation`` 화면이 처음 읽는 요약(배치 목록 + 마지막 대조 결과)."""
    listed = list_settlements(reg)
    batches = listed["batches"]
    latest_run = None
    if batches:
        latest_batch_id = batches[0]["batch_id"]
        latest_run = latest_run_for(reg, latest_batch_id)
        if latest_run is None:
            latest_run = reconcile(reg, batch_id=latest_batch_id)
    internal_paid = [p for p in reg.list("payment") if p.get("status") in INTERNAL_PAID_STATUSES]
    return {
        "generated_at": _iso(),
        "billing_provider": billing_provider,
        "payment_connected": bool(payment_connected),
        "internal_paid_count": len(internal_paid),
        "internal_test_mode_count": sum(1 for p in internal_paid if p.get("test_mode")),
        "settlement_batch_count": len(batches),
        "batches": batches,
        "latest_run": latest_run,
        "hypothesis": True,
        "pg_api_called": False,
        "note": (
            "PG 정산 CSV를 올리면 내부 결제 기록과 일치·금액불일치·내부누락·PG누락으로 "
            "결정형 대조해요. 실제 PG 정산 API는 호출하지 않아요"
        ),
    }


__all__ = [
    "AMOUNT_MISMATCH",
    "CLASSIFICATIONS",
    "CLASSIFICATION_LABEL",
    "COLLECTION_RECON_RUN",
    "COLLECTION_SETTLEMENT",
    "INTERNAL_MISSING",
    "INTERNAL_PAID_STATUSES",
    "MATCHED",
    "MAX_CSV_BYTES",
    "MAX_ROWS",
    "PG_MISSING",
    "ReconciliationError",
    "get_settlement",
    "latest_run_for",
    "list_settlements",
    "overview",
    "parse_settlement_csv",
    "reconcile",
    "upload_settlement",
]
