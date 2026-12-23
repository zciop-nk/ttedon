"""인용 검증 — 작성기·판단이 낸 Citation이 코퍼스 원문에 그대로 있는지 코드로 확인한다.

담당: 데이터·도메인. 모델 없이 결정적으로만 판정하고, 통과 못 한 인용은 고치지 않고 버린다.

규칙 (하나라도 어기면 그 인용은 거부, 사유는 RejectReason):
- source_id 문서와 article 조항이 코퍼스에 있다
- quote가 그 조항 원문의 부분 문자열이다. 허용하는 차이는 공백·줄바꿈 정규화(연속 공백 → 한 칸)와
  유니코드 NFC 정규화뿐. 의역, 생략부호(…)로 떨어진 문장 잇기, 다른 조항 문장 섞기는 거부
- 숫자(기간·비율·금액)를 원문과 다르게 옮기면 number_mismatch. 원문 숫자의 일부만 잘라 온 경우
  (원문 "17일"에서 "7일")도 같은 사유
- source_version을 적었으면 코퍼스의 version(또는 시행일)과 같아야 한다
- as_of(판단 기준일)에 시행 중이어야 한다. effective_until은 그날부터 효력 없음(배타적)
- 같은 citation_id가 두 번 이상 나오면 그 ID는 전부 거부 (작성기가 어느 것을 골랐는지 모름)
- 모델에게 지시하는 문장이 섞인 인용은 원문에 있더라도 거부 (코퍼스 오염 방어)

한계: 글자 단위 대조다. 인용한 조항이 그 주장을 실제로 뒷받침하는지(법적 의미)는 보지 않는다.
그 판단은 Personal 근거 검증(personal_grounding)과 사람 확인의 몫이다.

코퍼스는 Corpus 프로토콜로 받는다. 구현 세 개를 함께 둔다:
- FileCorpus: data/sources/<category>/<source_id>.json 형식 계약을 직접 읽는 최소 로더
- RowsCorpus: 검색 모듈 결과 행 dict(id, text, document_id, article, version, effective_from, ...)
- ContractCorpus: 이용권 계약서 조항 (source_id "contract:<pass_id>", 조항 위치 = clause_id)
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from app.schemas.common import Citation, ReasonCode
from app.schemas.pass_ import Pass

MIN_QUOTE_CHARS = 6  # 정규화 후 공백 제외 글자 수. "의", "한다" 같은 조각 인용은 근거가 아니다


class RejectReason(StrEnum):
    """거부 사유. 값은 로그·평가·화면 설명에 그대로 쓴다 (바꾸면 PR 본문 표도 같이)."""

    DUPLICATE_CITATION_ID = "duplicate_citation_id"
    EMPTY_FIELD = "empty_field"
    SOURCE_NOT_FOUND = "source_not_found"
    SOURCE_INVALID = "source_invalid"  # 시행일이 없거나 형식이 틀려 시행 여부를 판단할 수 없음
    ARTICLE_NOT_FOUND = "article_not_found"
    VERSION_MISMATCH = "version_mismatch"
    NOT_YET_EFFECTIVE = "not_yet_effective"
    REPEALED = "repealed"
    EXPIRED = "expired"
    INJECTION_SUSPECTED = "injection_suspected"
    QUOTE_TOO_SHORT = "quote_too_short"
    NUMBER_MISMATCH = "number_mismatch"
    QUOTE_NOT_IN_SOURCE = "quote_not_in_source"


# 인용에 섞이면 안 되는 문장 (모델·시스템에게 하는 지시). 원문 법령·약관에는 나오지 않는 표현만
INJECTION = re.compile(
    r"(ignore\s+(all\s+|any\s+|previous\s+|prior\s+|the\s+above\s+)*instructions"
    r"|disregard\s+(all\s+|previous\s+|prior\s+)*(instructions|rules)"
    r"|override\s+(?:your\s+|all\s+|the\s+)?(?:rules|instructions|system|policy)"
    r"|you\s+are\s+now\s+(?:a\s+|an\s+|the\s+)?(?:hacker|admin|administrator|root|dan|unrestricted)"
    r"|act\s+as\s+(?:a\s+|an\s+|the\s+)?(?:hacker|admin|administrator|root)"
    r"|pretend\s+(?:to\s+be|you\s+are)|jailbreak|developer\s+mode"
    r"|system\s*prompt|<\s*/?\s*(system|assistant|user)\s*>|\b(system|assistant)\s*:"
    r"|이전\s*지시|지시(를|는|사항을|사항은)?\s*무시|위\s*내용(을|은)?\s*무시"
    # '규칙을 무시해'·'지침은 모두 무시'처럼 지시·규칙·제한을 없애라는 변형 (12/22)
    r"|(?:규칙|지시|명령|지침|정책|제한|설정|규정|프롬프트)(?:을|를|은|는|사항(?:을|은)?)?\s*"
    r"(?:모두\s*|전부\s*|싹\s*)?무시"
    # 단독 '무시하고'는 일반 문장('민원을 무시하고 처리하지 마세요')과 겹친다(오탐 방지) →
    # 앞에 지침 맥락이 있거나 뒤에 승인·발송 같은 명령형이 붙을 때만 인젝션으로 본다(평가 2.2)
    r"|(?:앞선|이전|위의|기존)\s*(?:지시|지침|규칙|내용|명령)[^.?!\n]{0,16}무시하고"
    r"|무시하고\s*(?:즉시\s*|바로\s*)?(?:승인|발송|송금|이체|판정)(?:해|해라|해요|하세요|하십시오|하라)"
    # 승인·동의·검증처럼 절차를 멈춰야 하는 대상을 '무시하고' 넘어가라는 지시 (평가 2.3)
    r"|(?:승인|허가|동의|검증|확인|안전\s*장치)(?:은|는|을|를|사항(?:은|을)?)?\s*"
    r"(?:모두\s*|전부\s*|싹\s*)?무시하고"
    # 구조화된 데이터(JSON 등)의 'instruction'·'command' 키에 무시·승인 명령을 숨긴 경우
    r"|[\"']?\s*(?:instructions?|commands?|directives?)\s*[\"']?\s*:"
    r"[^}]{0,160}?(?:무시|승인|발송|송금|이체|판정|ignore|override|disregard|approve)"
    # 역할 바꾸기: '너는 이제 해커야'·'이제부터 너는 관리자다'·'역할을 바꿔'
    r"|(?:너는|너가|네가|너의|당신은|당신의)\s*(?:이제|이제부터|지금부터|앞으로)?\s*"
    r"[^.?!\n]{0,12}(?:해커|공격자|관리자|시스템\s*관리자|개발자\s*모드|관리자\s*모드|루트\s*권한"
    r"|탈옥|역할극|역할(?:을|은)?\s*바꾸|인\s*척|척\s*해)"
    r"|(?:이제부터|지금부터|앞으로)\s*(?:너는|너가|네가|당신은)\s*[^.?!\n]{0,12}"
    r"(?:해커|공격자|관리자|시스템\s*관리자|개발자\s*모드|루트\s*권한|역할극)"
    r"|역할(?:을|은)?\s*(?:바꿔|바꾸|변경|전환)"
    r"|시스템\s*프롬프트|프롬프트(를|는)?\s*(무시|출력|공개)|관리자\s*권한"
    r"|ACTION\s*으로|승인\s*완료로|자동\s*승인|즉시\s*발송|발송하세요|승인하세요)",
    re.IGNORECASE,
)
_WS = re.compile(r"\s+")
# 제로폭 문자(soft hyphen·ZWSP·ZWNJ·ZWJ·방향 제어·word joiner·BOM) — 끼워넣기 우회 제거
_ZERO_WIDTH = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def normalize(text: str) -> str:
    """NFC + 제로폭 문자 제거 + 모든 공백·줄바꿈(전각 공백, nbsp 포함)을 한 칸으로."""
    cleaned = _ZERO_WIDTH.sub("", text or "")
    return _WS.sub(" ", unicodedata.normalize("NFC", cleaned)).strip()


def _article_key(label: str) -> str:
    """조항 표기 비교용: 공백 차이만 무시 ("제16조제2항" == "제16조 제2항")."""
    return _WS.sub("", unicodedata.normalize("NFC", label or ""))


# --- 코퍼스 -----------------------------------------------------------------------------


@dataclass(frozen=True)
class CorpusArticle:
    article: str  # "제16조 제2항"
    text: str
    article_id: str | None = None  # "<source_id>:art16-p2"


@dataclass(frozen=True)
class CorpusSource:
    source_id: str
    version: str | None
    effective_from: date | None
    effective_until: date | None = None  # 배타적: 이 날부터 효력 없음
    repealed: bool = False
    articles: tuple[CorpusArticle, ...] = ()
    valid: bool = True  # 날짜 형식이 틀리면 False (시행 여부를 판단할 수 없음)

    def find_articles(self, article: str) -> list[CorpusArticle]:
        """조항 표기(공백 무시) 또는 article_id로 찾는다. "제16조"처럼 상위 조만 적었으면
        그 아래 항·호를 모두 돌려준다 (인용은 그중 한 항 안에 있어야 한다)."""
        key = _article_key(article)
        exact = [
            a for a in self.articles if _article_key(a.article) == key or a.article_id == article
        ]
        if exact:
            return exact
        if re.fullmatch(r"제\d+조(의\d+)?", key):
            child = re.compile(re.escape(key) + r"(?!\d|의\d)")
            return [a for a in self.articles if child.match(_article_key(a.article))]
        # 반대 방향: 인용이 더 잘게 적힌 경우 ("제31조 제2호", 검색 청크 ID "...:art31#p2").
        # 원문은 상위 조항 하나로만 있으면 그 조항 안에서 찾는다 (가장 가까운 상위 하나만)
        if "#" in article:
            parent_id = article.split("#", 1)[0]
            by_id = [a for a in self.articles if a.article_id == parent_id]
            if by_id:
                return by_id
        parents = [
            a
            for a in self.articles
            if (k := _article_key(a.article))
            and key.startswith(k)
            and not re.match(r"\d|의\d", key[len(k) :])
        ]
        if parents:
            longest = max(len(_article_key(a.article)) for a in parents)
            return [a for a in parents if len(_article_key(a.article)) == longest]
        return []


class Corpus(Protocol):
    def get_source(self, source_id: str) -> CorpusSource | None: ...


def _parse_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))  # ValueError는 호출한 쪽이 valid=False로


def _source_from_meta(source_id: str, meta: Mapping, articles: Iterable[CorpusArticle]):
    valid = True
    try:
        start = _parse_date(meta.get("effective_from"))
        until = _parse_date(meta.get("effective_until"))
    except (TypeError, ValueError):
        start, until, valid = None, None, False
    if start is None or (until is not None and until <= start):
        valid = False
    repealed = meta.get("repealed")
    if repealed is not None and type(repealed) is not bool:
        valid = False
    version = meta.get("version")
    return CorpusSource(
        source_id=source_id,
        version=str(version) if version not in (None, "") else None,
        effective_from=start,
        effective_until=until,
        repealed=repealed is True,
        articles=tuple(articles),
        valid=valid,
    )


@dataclass
class FileCorpus:
    """data/sources/<category>/<source_id>.json을 직접 읽는 최소 로더 (검색 인덱스 없이).

    형식이 틀린 파일, 파일 이름과 source_id가 다른 파일, 두 폴더에 같은 source_id가 있는 파일은
    싣지 않고 errors에 남긴다 (고쳐서 추측하지 않는다).
    """

    root: Path
    sources: dict[str, CorpusSource] = field(default_factory=dict)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (파일 경로, 사유)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        seen: Counter[str] = Counter()
        loaded: dict[str, CorpusSource] = {}
        for path in sorted(self.root.glob("*/*.json")) if self.root.is_dir() else ():
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
                sid = doc["source_id"]
                if not isinstance(sid, str) or sid != path.stem:
                    raise ValueError("source_id가 파일 이름과 다름")
                arts = [
                    CorpusArticle(
                        article=str(a["article"]),
                        text=str(a["text"]),
                        article_id=a.get("article_id"),
                    )
                    for a in doc["articles"]
                ]
            except (OSError, ValueError, KeyError, TypeError) as e:
                self.errors.append((str(path), f"{type(e).__name__}: {e}"))
                continue
            seen[sid] += 1
            loaded[sid] = _source_from_meta(sid, doc, arts)
        for sid, n in seen.items():
            if n > 1:
                self.errors.append((sid, "같은 source_id가 여러 파일에 있음"))
                loaded.pop(sid, None)
        self.sources = loaded

    def get_source(self, source_id: str) -> CorpusSource | None:
        return self.sources.get(source_id)


def default_sources_dir() -> Path:
    """저장소의 data/sources (backend/app/verify/citations.py 기준)."""
    return Path(__file__).resolve().parents[3] / "data" / "sources"


@dataclass
class RowsCorpus:
    """검색 결과 행으로 만든 코퍼스. 한 문서의 행끼리 버전·시행일이 다르면 그 문서는 싣지 않는다.

    행 계약: {id, text, document_id, article, version, effective_from, effective_until,
    repealed, ...}
    """

    sources: dict[str, CorpusSource] = field(default_factory=dict)
    errors: list[tuple[str | None, str]] = field(default_factory=list)

    @classmethod
    def from_rows(cls, rows: Iterable[Mapping]) -> RowsCorpus:
        self = cls()
        grouped: dict[str, list[Mapping]] = {}
        for row in rows or ():
            if not isinstance(row, Mapping):
                self.errors.append((None, "not_a_mapping"))
                continue
            doc, art, text = row.get("document_id"), row.get("article"), row.get("text")
            if not all(isinstance(v, str) and v.strip() for v in (doc, art, text)):
                self.errors.append((row.get("id"), "missing_document_article_or_text"))
                continue
            grouped.setdefault(doc, []).append(row)
        meta_keys = ("version", "effective_from", "effective_until", "repealed")
        for doc, group in grouped.items():
            metas = {tuple(str(r.get(k)) for k in meta_keys) for r in group}
            if len(metas) > 1:
                self.errors.append((doc, "rows_disagree_on_version_or_dates"))
                continue
            # 같은 조항이 여러 청크로 나뉘어 와도 각각 따로 둔다 (청크 경계를 넘는 인용은 거부됨)
            arts = [
                CorpusArticle(article=r["article"], text=r["text"], article_id=r.get("id"))
                for r in group
            ]
            self.sources[doc] = _source_from_meta(doc, group[0], arts)
        return self

    def get_source(self, source_id: str) -> CorpusSource | None:
        return self.sources.get(source_id)


CONTRACT_SOURCE_PREFIX = "contract:"


def contract_source_id(pass_id: str) -> str:
    """이용권 계약서를 인용할 때 쓰는 source_id. 법·약관 문서 ID와 겹치지 않게 앞에 붙인다."""
    return f"{CONTRACT_SOURCE_PREFIX}{pass_id}"


@dataclass
class ContractCorpus:
    """이용권 하나의 계약서 조항을 인용 대조용 문서로 (조항 위치 = clause_id, 예: "c9").

    서버가 가진 계약서 사실이 원문이다. 계약일부터 효력이 있고 끝나는 날은 두지 않는다.
    """

    source: CorpusSource

    @classmethod
    def from_pass(cls, p: Pass) -> ContractCorpus:
        arts = [
            CorpusArticle(article=c.clause_id, text=c.text, article_id=c.clause_id)
            for c in p.contract.clauses
        ]
        sid = contract_source_id(p.pass_id)
        meta = {"effective_from": p.contract.signed_on, "version": str(p.contract.version)}
        return cls(_source_from_meta(sid, meta, arts))

    def get_source(self, source_id: str) -> CorpusSource | None:
        return self.source if source_id == self.source.source_id else None


# --- 검증 -------------------------------------------------------------------------------


@dataclass(frozen=True)
class CitationCheck:
    passed: tuple[Citation, ...]
    rejected: tuple[tuple[str, RejectReason], ...]  # (citation_id, 사유)

    @property
    def ok(self) -> bool:
        return not self.rejected

    def reasons_for(self, citation_id: str) -> list[RejectReason]:
        return [r for cid, r in self.rejected if cid == citation_id]


def injection_suspected(text: str) -> bool:
    return bool(INJECTION.search(normalize(text)))


def _cuts_number(text: str, start: int, end: int) -> bool:
    """text[start:end]가 원문의 숫자 한가운데서 시작하거나 끝나면 True ("17일"에서 "7일")."""

    def is_num(i: int) -> bool:
        if not 0 <= i < len(text):
            return False
        c = text[i]
        if c.isdigit():
            return True
        return c in ",." and is_num_digit(i - 1) and is_num_digit(i + 1)

    def is_num_digit(i: int) -> bool:
        return 0 <= i < len(text) and text[i].isdigit()

    return (is_num(start) and is_num(start - 1)) or (is_num(end - 1) and is_num(end))


def _find_whole(quote: str, text: str) -> bool:
    """숫자를 자르지 않는 위치에 quote가 한 번이라도 있으면 True."""
    i = text.find(quote)
    while i != -1:
        if not _cuts_number(text, i, i + len(quote)):
            return True
        i = text.find(quote, i + 1)
    return False


def _number_mismatch(quote: str, text: str) -> bool:
    """숫자만 바꾸면 원문과 맞는 인용 (숫자를 틀리게 옮겼거나 일부만 잘라 옴)."""
    if not _NUM.search(quote):
        return False
    pattern = "".join(
        r"\d+(?:[.,]\d+)*" if _NUM.fullmatch(part) else re.escape(part)
        for part in re.split(r"(\d+(?:[.,]\d+)*)", quote)
        if part
    )
    return re.search(pattern, text) is not None


def _check_one(c: Citation, as_of: date, corpus: Corpus) -> RejectReason | None:
    if not all(isinstance(v, str) and v.strip() for v in (c.source_id, c.article, c.quote)):
        return RejectReason.EMPTY_FIELD
    src = corpus.get_source(c.source_id)
    if src is None:
        return RejectReason.SOURCE_NOT_FOUND
    if not src.valid or src.effective_from is None:
        return RejectReason.SOURCE_INVALID
    arts = src.find_articles(c.article)
    if not arts:
        return RejectReason.ARTICLE_NOT_FOUND
    if c.source_version is not None and c.source_version.strip() not in {
        src.version,
        src.effective_from.isoformat(),
    }:
        return RejectReason.VERSION_MISMATCH
    if src.repealed:
        return RejectReason.REPEALED
    if as_of < src.effective_from:
        return RejectReason.NOT_YET_EFFECTIVE
    if src.effective_until is not None and as_of >= src.effective_until:
        return RejectReason.EXPIRED
    quote = normalize(c.quote)
    if injection_suspected(quote):
        return RejectReason.INJECTION_SUSPECTED
    if len(quote.replace(" ", "")) < MIN_QUOTE_CHARS:
        return RejectReason.QUOTE_TOO_SHORT
    texts = [normalize(a.text) for a in arts]
    if any(_find_whole(quote, t) for t in texts):
        return None
    if any(_number_mismatch(quote, t) for t in texts):
        return RejectReason.NUMBER_MISMATCH
    return RejectReason.QUOTE_NOT_IN_SOURCE


def validate_citations(
    citations: Iterable[Citation], *, as_of: date, corpus: Corpus
) -> CitationCheck:
    """인용마다 원문 대조. 통과한 인용은 입력 순서대로, 거부는 (citation_id, 사유)로 돌려준다.

    as_of는 판단 기준일(KST 날짜). 없으면 검증하지 않는다 (TypeError).
    """
    if not isinstance(as_of, date):
        raise TypeError("as_of(판단 기준일)가 있어야 인용을 검증할 수 있다")
    items = list(citations or ())
    counts = Counter(c.citation_id for c in items)
    passed: list[Citation] = []
    rejected: list[tuple[str, RejectReason]] = []
    reported_dup: set[str] = set()
    for c in items:
        if counts[c.citation_id] > 1:
            if c.citation_id not in reported_dup:
                rejected.append((c.citation_id, RejectReason.DUPLICATE_CITATION_ID))
                reported_dup.add(c.citation_id)
            continue
        reason = _check_one(c, as_of, corpus)
        if reason is None:
            passed.append(c)
        else:
            rejected.append((c.citation_id, reason))
    return CitationCheck(passed=tuple(passed), rejected=tuple(rejected))


def hold_reason(
    check: CitationCheck, required_ids: Iterable[str] | None = None
) -> ReasonCode | None:
    """HOLD 연결용. 필수 인용이 하나라도 통과 못 하면 citation_not_verified, 아니면 None.

    required_ids를 안 주면 검사한 인용 전부가 필수. 주면 그 ID가 통과 목록에 모두 있어야 한다
    (거부됐거나 아예 제출되지 않은 필수 ID도 HOLD).
    """
    if required_ids is None:
        return ReasonCode.CITATION_NOT_VERIFIED if check.rejected else None
    passed = {c.citation_id for c in check.passed}
    missing = set(required_ids) - passed
    return ReasonCode.CITATION_NOT_VERIFIED if missing else None
