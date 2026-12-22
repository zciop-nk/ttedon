"""본전 영수증 PDF — 기존 수행 기록 PDF 글꼴·표 도우미(``app.reports.pdf``)를 재사용한다.

C안 장부/영수증 리듬: 문서 번호·기준일 → 확인된 사실 → 회당 단가·본전 → 장부 행 →
절약·소멸 위험(추정) → 확인 근거 → 안내. 숫자는 ``build_receipt`` JSON의 값을 그대로
그린다(PDF가 따로 계산하지 않는다).
"""

from __future__ import annotations

from typing import Any

from app.reports.pdf import (
    CONTENT_W,
    FONT_NAME,
    FOREST,
    INK,
    INK_MUTE,
    INK_SUB,
    LINE,
    ReportPdf,
    _clean,
    _heading,
    _paragraph,
    _short_dt,
    _table,
    _won,
)

VERIFY_LABEL = {"confirmed": "확인", "estimated": "추정"}


# NanumGothic에 없는 수학 빼기(U+2212)는 PDF에서 ASCII 하이픈으로 바꾼다(글자 빠짐 방지).
_MISSING_GLYPHS = str.maketrans({"\u2212": "-", "\u2013": "-"})


def _deep_safe(value: Any) -> Any:
    if isinstance(value, str):
        return value.translate(_MISSING_GLYPHS)
    if isinstance(value, dict):
        return {k: _deep_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_safe(v) for v in value]
    return value


class ReceiptPdf(ReportPdf):
    """수행 기록 PDF 생성기(ReportPdf)를 상속해 머리글·꼬리말 문구만 바꾼다."""

    def __init__(self, *, document_no: str, title: str) -> None:
        super().__init__(goal_id=document_no, title=title)
        self.set_title(f"{title} — 떼돈")
        self.set_subject("떼돈 본전 영수증")

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font(FONT_NAME, size=8)
        self.set_text_color(*INK_MUTE)
        self.cell(CONTENT_W, 6, _clean(f"{self.doc_title} · 본전 영수증"), align="L")
        self.set_draw_color(*LINE)
        self.set_line_width(0.2)
        self.line(16, 17.5, 194, 17.5)
        self.ln(7)

    def footer(self) -> None:
        self.set_y(-13)
        self.set_font(FONT_NAME, size=8)
        self.set_text_color(*INK_MUTE)
        self.cell(
            CONTENT_W, 6, _clean(f"떼돈 · {self.goal_id} · {self.page_no()}/{{nb}}쪽"), align="C"
        )


def _item_party(p: dict[str, Any]) -> str:
    name = str(p.get("business_name") or "").strip()
    branch = str(p.get("branch") or "").strip()
    return f"{name} {branch}".strip() or "—"


def render_receipt_pdf(receipt: dict[str, Any]) -> bytes:
    """본전 영수증 PDF 바이트. 같은 JSON이면 같은 내용을 그린다."""
    receipt = _deep_safe(receipt)
    document_no = str(receipt.get("document_no") or receipt.get("pass_id") or "receipt")
    title = "떼돈 본전 영수증"
    pdf = ReceiptPdf(document_no=document_no, title=title)
    pdf.add_page()

    pdf.set_font(FONT_NAME, size=19)
    pdf.set_text_color(*FOREST)
    pdf.multi_cell(CONTENT_W, 9.5, _clean(title), align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    pdf.set_font(FONT_NAME, size=9.2)
    pdf.set_text_color(*INK_SUB)
    pdf.multi_cell(
        CONTENT_W,
        5,
        _clean(
            f"문서 번호 {document_no} · 기준일 {receipt.get('as_of') or '—'} · "
            f"발급 {_short_dt(receipt.get('issued_at'))}"
        ),
        align="L",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)
    pdf.set_font(FONT_NAME, size=9)
    pdf.set_text_color(*INK)
    pdf.multi_cell(
        CONTENT_W,
        5.2,
        _clean(f"{receipt.get('business_name') or '—'} · {receipt.get('product_name') or '—'}"),
        align="L",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)

    # ---- 확인된 사실
    _heading(pdf, "확인된 사실")
    confirmed = receipt.get("confirmed") or {}
    payment = confirmed.get("payment") or {}
    contract = confirmed.get("contract") or {}
    usage = confirmed.get("usage") or {}
    rows: list[list[Any]] = [
        [
            "실제 결제 금액",
            _won(payment.get("amount_krw")),
            f"{payment.get('method_label') or ''} · 결제일 {payment.get('paid_on') or '—'}",
        ],
        [
            "계약서상 금액",
            _won(contract.get("price_krw")),
            f"계약일 {contract.get('signed_on') or '—'} · 계약 v{contract.get('version') or 1}",
        ],
        [
            "사용 횟수",
            (
                f"{usage.get('used_sessions')} / {usage.get('total_sessions')}회"
                if usage.get("used_sessions") is not None
                else "미기재"
            ),
            f"남은 {usage.get('remaining_sessions')}회 · 마지막 사용 "
            f"{usage.get('last_used_on') or '—'}",
        ],
        [
            "만료일",
            contract.get("expires_on") or "미기재",
            f"남은 일수 {receipt.get('pass', {}).get('days_left')}일"
            if receipt.get("pass", {}).get("days_left") is not None
            else "만료일 없음",
        ],
    ]
    _table(pdf, ["항목", "값", "근거"], rows, [30, 40, 100], size=8.4)

    # ---- 회당 단가 · 본전
    _heading(pdf, "회당 단가 · 본전")
    per_session = receipt.get("per_session") or {}
    break_even = receipt.get("break_even") or {}
    _table(
        pdf,
        ["구분", "금액/값", "설명"],
        [
            [
                "회당 단가 (실제 결제 기준)",
                _won(per_session.get("payment_per_session_krw")),
                "실제 결제 금액 ÷ 총 횟수",
            ],
            [
                "회당 단가 (계약서 기준)",
                _won(per_session.get("contract_per_session_krw")),
                "계약서상 금액 ÷ 총 횟수",
            ],
            [
                "지금까지 실제 사용 기준",
                _won(per_session.get("realized_per_session_krw")),
                "실제 결제 금액 ÷ 지금까지 사용 횟수",
            ],
            [
                "본전 진행률",
                (
                    f"{break_even.get('progress_pct')}%"
                    if break_even.get("progress_pct") is not None
                    else "—"
                ),
                (
                    f"남은 본전 {break_even.get('remaining_sessions_to_break_even')}회 · "
                    f"주당 필요 {break_even.get('weekly_uses_required')}회"
                )
                if break_even.get("remaining_sessions_to_break_even") is not None
                else str(break_even.get("basis") or ""),
            ],
        ],
        [44, 30, 96],
        size=8.2,
    )

    # ---- 장부 행 (합산 금지)
    _heading(pdf, "장부")
    ledger = receipt.get("ledger") or []
    _table(
        pdf,
        ["항목", "금액", "근거 구분", "근거"],
        [
            [
                row.get("label") or "",
                _won(row.get("amount_krw")),
                VERIFY_LABEL.get(str(row.get("verification")), str(row.get("verification"))),
                row.get("basis") or row.get("source") or "",
            ]
            for row in ledger
        ],
        [42, 28, 20, 80],
        size=8.1,
        empty_text="장부 행이 없어요",
    )
    totals_policy = receipt.get("totals_policy") or {}
    _paragraph(
        pdf,
        str(totals_policy.get("note") or "확인된 금액과 추정 금액은 더하지 않아요."),
        size=8,
        color=INK_SUB,
        h=4.8,
    )

    # ---- 절약 · 소멸 위험 (추정)
    _heading(pdf, "절약 · 소멸 위험 (추정)")
    savings = receipt.get("savings") or {}
    risk = receipt.get("expiry_risk") or {}
    risk_30 = risk.get("horizon_30d") or {}
    risk_90 = risk.get("horizon_90d") or {}
    _table(
        pdf,
        ["구분", "금액/상태", "근거"],
        [
            [
                "확인된 절약 (계약가 - 실결제)",
                _won(savings.get("confirmed_savings_krw")),
                str(savings.get("confirmed_basis") or ""),
            ],
            [
                "쓴 만큼의 추정 가치",
                _won(savings.get("estimated_used_value_krw")),
                str(savings.get("estimated_basis") or ""),
            ],
            [
                "남은 횟수 추정 가치",
                _won(savings.get("estimated_remaining_value_krw")),
                "실제 결제 금액 ÷ 총 횟수 × 남은 횟수 (추정)",
            ],
            [
                "만료 시 최대 위험(아무것도 더 안 쓸 때)",
                _won(risk.get("max_risk_if_unused_krw")),
                str(risk.get("max_risk_basis") or ""),
            ],
            [
                "30일 소멸 위험 (추정)",
                _won(risk_30.get("estimated_loss_krw")),
                str(risk_30.get("basis") or ""),
            ],
            [
                "90일 소멸 위험 (추정)",
                _won(risk_90.get("estimated_loss_krw")),
                str(risk_90.get("basis") or ""),
            ],
        ],
        [44, 30, 96],
        size=8.0,
    )

    # ---- 확인 근거
    _heading(pdf, "확인 근거")
    _table(
        pdf,
        ["근거", "출처", "구분", "내용"],
        [
            [
                ev.get("label") or "",
                ev.get("source") or "",
                VERIFY_LABEL.get(str(ev.get("verification")), str(ev.get("verification"))),
                ev.get("summary") or "",
            ]
            for ev in (receipt.get("evidence") or [])
        ],
        [30, 34, 16, 90],
        size=7.9,
        empty_text="확인 근거가 없어요",
    )

    _heading(pdf, "안내")
    for note in receipt.get("notes") or []:
        _paragraph(pdf, str(note), size=8.1, color=INK_SUB, h=4.8)
    _paragraph(
        pdf,
        "이 영수증은 저장된 기록과 결정형 계산으로 만든 참고 자료이며 법률 자문·확정 환불액이 "
        "아니에요. 실제 환불·양도·만료 조건은 계약서 원문과 센터의 최신 정책을 확인해 주세요.",
        size=7.7,
        color=INK_MUTE,
        h=4.6,
    )
    out = pdf.output()
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")


__all__ = ["ReceiptPdf", "render_receipt_pdf"]
