"""월간 돈 약속 리포트 PDF (G) — 기존 수행 기록 PDF 글꼴·표 도우미를 재사용한다.

숫자는 monthly_report.build_report 결과를 그대로 그린다 (PDF 가 따로 계산하지 않음).
예상·실제·잠재 예방을 각각 다른 표로 분리해 합산처럼 보이지 않게 한다.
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
    ReportPdf,
    _clean,
    _heading,
    _paragraph,
    _short_dt,
    _table,
    _won,
)

KIND_LABEL = {
    "refund_partial": "환불 일부 입금",
    "refund_final": "환불 마지막 입금",
    "refund_total": "환불 입금(누적)",
    "loan_repayment": "차용 상환(증빙 확인)",
    "refund_expected": "환불 예상 잔액",
    "loan_expected": "차용 잔액",
    "expiry_risk_prevented": "만료 위험 예방 추정",
}


def render_monthly_pdf(report: dict[str, Any]) -> bytes:
    month = str(report.get("month") or "")
    title = f"{month} 월간 돈 약속 리포트"
    pdf = ReportPdf(goal_id=f"monthly-{month}", title=title)
    pdf.add_page()

    pdf.set_font(FONT_NAME, size=19)
    pdf.set_text_color(*FOREST)
    pdf.multi_cell(CONTENT_W, 9.5, _clean(title), align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    pdf.set_font(FONT_NAME, size=10.5)
    pdf.set_text_color(*INK)
    period = report.get("period") or {}
    pdf.cell(
        CONTENT_W,
        6.5,
        _clean(f"기간 {period.get('start')} ~ {period.get('end')} · 기준일 {report.get('as_of')}"),
    )
    pdf.ln(7)
    pdf.set_font(FONT_NAME, size=8.3)
    pdf.set_text_color(*INK_MUTE)
    pdf.cell(CONTENT_W, 5, _clean(f"만든 시각 {_short_dt(report.get('generated_at'))}"))
    pdf.ln(7.5)

    _paragraph(
        pdf,
        str(report.get("separation_note") or "예상·실제·잠재 예방 금액은 합치지 않아요."),
        size=8.6,
        color=INK_SUB,
        h=5,
    )

    totals = report.get("totals") or {}
    _heading(pdf, "이번 달 한눈에")
    _table(
        pdf,
        ["구분", "금액", "성격"],
        [
            ["실제 수령액", _won(totals.get("actual")), "사용자가 확인한 입금만"],
            ["예상 회수액", _won(totals.get("expected")), "아직 받지 못한 예상 금액 (실제 아님)"],
            [
                "잠재적 예방 금액",
                _won(totals.get("prevented_potential")),
                "위험 예방 추정 (확정 아님)",
            ],
        ],
        [34, 34, 108],
        size=8.6,
    )

    actual = report.get("actual") or {}
    _heading(pdf, "실제 수령액 (확인된 입금)")
    _table(
        pdf,
        ["날짜", "종류", "금액", "근거"],
        [
            [
                it.get("date"),
                KIND_LABEL.get(str(it.get("kind")), str(it.get("kind"))),
                _won(it.get("amount")),
                it.get("basis") or "",
            ]
            for it in actual.get("items") or []
        ],
        [22, 30, 26, 98],
        empty_text="이번 달에 확인된 입금이 없어요",
    )

    expected = report.get("expected") or {}
    _heading(pdf, "예상 회수액 (아직 받지 못함)")
    _table(
        pdf,
        ["종류", "예정일·기한", "금액", "근거"],
        [
            [
                KIND_LABEL.get(str(it.get("kind")), str(it.get("kind"))),
                it.get("expected_refund_on") or it.get("due_on") or "—",
                _won(it.get("amount")),
                it.get("basis") or "",
            ]
            for it in expected.get("items") or []
        ],
        [28, 26, 26, 96],
        empty_text="예상 회수액으로 잡을 기록이 없어요",
    )

    prevented = report.get("prevented") or {}
    _heading(pdf, "잠재적 예방 금액 (추정 · 확정 아님)")
    _table(
        pdf,
        ["이용권", "만료일", "금액", "근거"],
        [
            [
                it.get("pass_id") or "—",
                it.get("expires_on") or "—",
                _won(it.get("amount")),
                it.get("basis") or "",
            ]
            for it in prevented.get("items") or []
        ],
        [30, 22, 26, 98],
        empty_text="예방으로 지킨 금액으로 잡을 기록이 없어요",
    )

    pdf.ln(4)
    pdf.set_font(FONT_NAME, size=7.8)
    pdf.set_text_color(*INK_MUTE)
    pdf.multi_cell(
        CONTENT_W,
        4.6,
        _clean(
            "이 리포트는 떼돈이 저장한 환불 확인 이력·증빙 확인된 상환·"
            "실측 이용 기록만으로 만들었어요. "
            "확인되지 않은 금액은 실제 성과로 표시하지 않아요."
        ),
        align="L",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    out = pdf.output()
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")


LEVEL_LABEL = {"red": "위험(빨강)", "amber": "주의(노랑)", "green": "양호(초록)"}
VERIFY_LABEL = {"confirmed": "계약서 문구에서 확인", "estimated": "문구 없음(추정)"}


def render_check_report_pdf(report: dict[str, Any]) -> bytes:
    """안심 점검(/check) 잠금해제 리포트 PDF. 같은 글꼴·표 도우미를 재사용한다."""
    check_id = str(report.get("check_id") or "")
    title = "떼돈 안심 체크 리포트"
    pdf = ReportPdf(goal_id=f"check-{check_id}", title=title)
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
        _clean(f"점검 번호 {check_id} · 기준일 {report.get('as_of') or '—'}"),
        align="L",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)
    summary = report.get("summary") or {}
    _heading(pdf, "한눈에")
    _table(
        pdf,
        ["신호등", "요약", "주의 건수", "확인/추정"],
        [
            [
                LEVEL_LABEL.get(str(summary.get("overall")), str(summary.get("overall"))),
                summary.get("headline") or "",
                summary.get("caution_count", 0),
                f"{summary.get('confirmed_count', 0)}/{summary.get('estimated_count', 0)}",
            ]
        ],
        [30, 94, 22, 30],
        size=8.6,
    )
    _heading(pdf, "항목별 점검")
    rows = []
    for it in report.get("items") or []:
        quotes = " / ".join(
            str(ev.get("quote") or "") for ev in (it.get("evidence") or []) if isinstance(ev, dict)
        )
        rows.append(
            [
                it.get("label") or "",
                LEVEL_LABEL.get(str(it.get("level")), str(it.get("level"))),
                VERIFY_LABEL.get(str(it.get("verification")), str(it.get("verification"))),
                f"{it.get('headline') or ''} — {it.get('summary') or ''}",
                quotes or "근거 조항 없음(추정)",
            ]
        )
    _table(
        pdf,
        ["항목", "신호등", "근거 구분", "판단", "근거 조항"],
        rows,
        [24, 20, 24, 66, 42],
        size=7.8,
        empty_text="점검 항목이 없어요",
    )
    _heading(pdf, "안내")
    _paragraph(
        pdf,
        str(report.get("disclaimer") or ""),
        size=8.4,
        color=INK_SUB,
        h=5,
    )
    _paragraph(
        pdf,
        "이 리포트는 계약서 문구를 규칙으로 분석한 사전 점검이며 법률 자문·거래 보증이 아니에요. "
        "실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에 따릅니다.",
        size=7.8,
        color=INK_MUTE,
        h=4.8,
    )
    out = pdf.output()
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")


__all__ = ["render_check_report_pdf", "render_monthly_pdf"]
