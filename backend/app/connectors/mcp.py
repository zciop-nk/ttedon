"""MCP 클라이언트 (Wave 4 / 08).

- 등록한 MCP 서버와 도구를 세션 저장소 docs(kind=`mcp_server`)에 둔다
- 호출 전에 ① 서버에 선언된 도구인지 ② 허용목록(allowlist)에 있는지 ③ 읽기 전용인지
  (이름·설명·위험도) 검사한다. 위험 도구(발송·쓰기·삭제·결제 등)는 절대 호출하지 않는다
- URL은 https 또는 로컬·테스트용 stub:// 만 허용한다 (사설 IP·localhost·http 차단)
  · 숫자 축약 IPv4(127.1, 2130706433 등)·IPv4-mapped IPv6도 공인(global) 주소만
  · 실제 호출 직전에 DNS로 푼 주소도 모두 공인 주소인지 다시 본다 (도메인→내부 IP 우회 차단)
  · 리다이렉트는 따라가지 않는다 (내부 주소로 튕기기·인증 토큰을 다른 호스트로 넘기기 차단)
  · 남는 위험: 검사와 연결 사이 DNS 재바인딩 (운영에서는 송신 방화벽으로 사설 대역 차단 권장)
- 서버 인증 토큰은 암호화 저장하고 응답에는 마스킹 값만 보여 준다
- 실제 호출은 HTTP JSON-RPC 2.0 `tools/call`. stub:// 서버는 네트워크 없이 같은 모양의 응답
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

from app.approval.store import new_id
from app.connectors import tokens

MCP_SERVER = "mcp_server"
AUDIT_KIND = "mcp_audit"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[-1]
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MAX_SCHEMA_BYTES = 8 * 1024
MAX_AUDIT = 200

READ_PREFIXES = {
    "get",
    "list",
    "search",
    "read",
    "fetch",
    "describe",
    "query",
    "lookup",
    "check",
    "resolve",
    "find",
    "view",
    "show",
    "count",
    "status",
}
DANGER_TOKENS = {
    "send",
    "post",
    "publish",
    "write",
    "create",
    "update",
    "patch",
    "delete",
    "remove",
    "drop",
    "destroy",
    "transfer",
    "pay",
    "payment",
    "purchase",
    "order",
    "cancel",
    "revoke",
    "submit",
    "execute",
    "exec",
    "shell",
    "command",
    "run",
    "install",
    "uninstall",
    "admin",
    "invite",
    "share",
    "grant",
    "upload",
    "modify",
    "set",
    "put",
    "move",
    "rename",
    "approve",
    "confirm",
    "signin",
    "login",
    "wire",
    "refund",
}
_TOKEN_SPLIT = re.compile(r"[^a-zA-Z0-9]+|(?<=[a-z0-9])(?=[A-Z])")
MAX_ARGUMENT_BYTES = 16 * 1024


class MCPError(Exception):
    """의도한 거절 (HTTP 코드 + code + detail)."""

    def __init__(self, status: int, code: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra


def name_tokens(name: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT.split(name or "") if t]


def is_dangerous_name(name: str) -> bool:
    tokens = {t.lower() for t in name_tokens(name)}
    return bool(tokens & DANGER_TOKENS)


def is_read_only(name: str, risk: str | None = None) -> bool:
    """읽기 전용 판단: 위험한 이름은 무조건 제외, 그리고 명시 선언(risk='read' 또는 MCP
    annotations.readOnlyHint=true → 등록 시 risk='read'로 저장)이 있어야 한다.

    도구 이름(get_·list_ 등)만으로는 읽기 전용이라고 보지 않는다 (1222 MCP 개선 3).
    """
    if is_dangerous_name(name):
        return False
    return risk == "read"


def blocked_reason(name: str, risk: str | None = None) -> str | None:
    if is_dangerous_name(name):
        return "dangerous_tool_blocked"
    if risk is not None and risk != "read":
        return "write_tool_blocked"
    if not is_read_only(name, risk):
        return "not_read_only"
    return None


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip.is_multicast


def _literal_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """IP 주소 모양이면 그 주소. inet_aton은 127.1·0x7f.1·2130706433 같은 축약형도 푼다."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError):
        return None


def check_resolved_host(host: str, port: int, resolver: Any = None) -> None:
    """DNS로 푼 주소가 하나라도 공인 주소가 아니면 거절한다 (호출 직전)."""
    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise MCPError(502, "mcp_call_failed", "MCP 서버 주소를 찾지 못했어요") from e
    addrs = {info[4][0] for info in infos}
    if not addrs:
        raise MCPError(502, "mcp_call_failed", "MCP 서버 주소를 찾지 못했어요")
    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr.split("%", 1)[0])
        except ValueError:
            ip = None
        if ip is None or _blocked_ip(ip):
            raise MCPError(422, "invalid_server_url", "내부 주소로는 연결할 수 없어요")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """3xx를 따라가지 않는다 → HTTPError(URLError)로 끝난다."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)


def _guarded_open(req: urllib.request.Request, timeout: float):
    """기본 전송: 호출 직전 DNS 검사 + 리다이렉트 없음 + 연결된 상대 주소 재확인."""
    parts = urllib.parse.urlsplit(req.full_url)
    check_resolved_host(parts.hostname or "", parts.port or 443)
    resp = _NO_REDIRECT_OPENER.open(req, timeout=timeout)
    _verify_peer(resp)
    return resp


def _verify_peer(resp: Any) -> None:
    """연결된 소켓의 상대 IP가 공인 주소인지 다시 본다 (DNS 재바인딩으로 사설 IP에 붙은 경우 차단).

    응답 객체에 소켓이 없으면(테스트 대역 등) 그냥 통과한다.
    """
    peer = None
    try:
        peer = resp.fp.raw._sock.getpeername()[0]
    except Exception:  # noqa: BLE001 - 소켓을 꺼낼 수 없는 대역 응답
        peer = None
    if not peer:
        return
    try:
        ip = ipaddress.ip_address(str(peer).split("%", 1)[0])
    except ValueError:
        return
    if _blocked_ip(ip):
        try:
            resp.close()
        finally:
            raise MCPError(422, "invalid_server_url", "내부 주소로는 연결할 수 없어요")


def validate_server_url(url: str) -> tuple[str, str]:
    """(transport, url). https 또는 stub:// 만 허용, 사설 IP·localhost·자격증명 차단."""
    raw = (url or "").strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme == "stub":
        if not parsed.netloc:
            raise MCPError(422, "invalid_server_url", "stub:// 뒤에 서버 이름이 필요해요")
        return "stub", raw
    if parsed.scheme != "https":
        raise MCPError(
            422, "invalid_server_url", "MCP 서버 주소는 https:// 여야 해요 (로컬은 stub://)"
        )
    if not parsed.hostname or parsed.username or parsed.password:
        raise MCPError(422, "invalid_server_url", "MCP 서버 주소에 호스트만 넣어 주세요")
    host = parsed.hostname.lower().rstrip(".")
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(
        (".local", ".localhost", ".internal")
    ):
        raise MCPError(422, "invalid_server_url", "내부 주소로는 연결할 수 없어요")
    ip = _literal_ip(host)
    if ip is not None and _blocked_ip(ip):
        raise MCPError(422, "invalid_server_url", "내부 주소로는 연결할 수 없어요")
    try:
        parsed.port  # noqa: B018 — 잘못된 포트면 ValueError
    except ValueError as e:
        raise MCPError(422, "invalid_server_url", "MCP 서버 포트가 올바르지 않아요") from e
    return "http", raw


def _clean_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """도구 목록 검증·정리. 이름·스키마가 잘못되면 등록 자체를 422로 거절한다."""
    clean_tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for tool in tools[:100]:
        tool_name = str(tool.get("name") or "").strip()
        if not tool_name:
            continue
        if not TOOL_NAME_RE.match(tool_name):
            raise MCPError(
                422,
                "invalid_tool_schema",
                f"도구 이름이 올바르지 않아요: {tool_name[:40]}",
            )
        if tool_name in seen_names:
            continue
        seen_names.add(tool_name)
        risk = tool.get("risk")
        annotations = tool.get("annotations") or {}
        if risk is None and annotations.get("readOnlyHint") is True:
            risk = "read"
        if annotations.get("destructiveHint") is True:
            risk = "write"
        raw_schema = tool.get("input_schema") or tool.get("inputSchema")
        input_schema = None
        if raw_schema is not None:
            if not isinstance(raw_schema, dict):
                raise MCPError(422, "invalid_tool_schema", "도구 input_schema는 객체여야 해요")
            try:
                encoded = json.dumps(raw_schema, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError) as e:
                raise MCPError(
                    422, "invalid_tool_schema", "도구 input_schema가 JSON이 아니에요"
                ) from e
            if len(encoded) > MAX_SCHEMA_BYTES:
                raise MCPError(422, "invalid_tool_schema", "도구 input_schema가 너무 커요")
            if raw_schema.get("type") not in (None, "object"):
                raise MCPError(
                    422, "invalid_tool_schema", "도구 input_schema 최상위는 object여야 해요"
                )
            input_schema = raw_schema
        clean_tools.append(
            {
                "name": tool_name,
                "description": str(tool.get("description") or "")[:500],
                "risk": risk,
                "input_schema": input_schema,
            }
        )
    return clean_tools


def _clean_allowlist(allowlist: list[str] | None, tool_names: set[str]) -> list[str]:
    """허용목록 검증. None·[]은 '아무것도 허용하지 않음'(기본 차단)."""
    if allowlist is None:
        return []
    unknown = [item for item in allowlist if item not in tool_names]
    if unknown:
        raise MCPError(
            422,
            "invalid_allowlist",
            f"허용목록에 서버에 없는 도구가 있어요: {', '.join(unknown[:5])}",
        )
    return list(dict.fromkeys(str(x) for x in allowlist))


def _clean_protocol_version(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in SUPPORTED_PROTOCOL_VERSIONS:
        raise MCPError(
            422,
            "unsupported_protocol_version",
            "지원하지 않는 MCP 프로토콜 버전이에요",
            supported=list(SUPPORTED_PROTOCOL_VERSIONS),
        )
    return value


def _public_tool(tool: dict[str, Any], allowlist: list[str]) -> dict[str, Any]:
    name = str(tool.get("name") or "")
    risk = tool.get("risk")
    reason = blocked_reason(name, risk)
    in_allow = name in allowlist  # 빈 허용목록 = 아무것도 허용하지 않음 (기본 차단)
    allowed = reason is None and in_allow
    if reason is None and not in_allow:
        reason = "not_in_allowlist"
    schema = tool.get("input_schema") if isinstance(tool.get("input_schema"), dict) else None
    required = schema.get("required") if schema else None
    return {
        "name": name,
        "description": str(tool.get("description") or ""),
        "risk": risk,
        "read_only": is_read_only(name, risk),
        "allowed": allowed,
        "reason": reason,
        "input_schema": schema,
        "required_fields": [str(r) for r in required] if isinstance(required, list) else [],
    }


def _view(body: dict[str, Any]) -> dict[str, Any]:
    allowlist = [str(x) for x in body.get("allowlist") or []]
    tools = [_public_tool(t, allowlist) for t in body.get("tools") or []]
    return {
        "server_id": body["server_id"],
        "name": body["name"],
        "url": body["url"],
        "transport": body["transport"],
        "tools": tools,
        "allowlist": allowlist,
        "auth_masked": body.get("auth_masked"),
        "protocol_version": body.get("protocol_version"),
        "created_at": body["created_at"],
        "updated_at": body.get("updated_at"),
    }


def list_servers(store) -> list[dict[str, Any]]:
    return [_view(body) for _, _, body in store.list_docs(MCP_SERVER)]


def get_server(store, server_id: str) -> dict[str, Any]:
    hit = store.get_doc(MCP_SERVER, server_id)
    if hit is None:
        raise MCPError(404, "not_found", f"MCP 서버 없음: {server_id}")
    return hit[1]


def create_server(
    store,
    *,
    name: str,
    url: str,
    transport: str,
    tools: list[dict[str, Any]],
    allowlist: list[str] | None,
    auth_token: str | None,
    key_material: str,
    max_servers: int = 10,
    protocol_version: str | None = None,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise MCPError(422, "invalid_server", "서버 이름을 적어 주세요")
    detected_transport, clean_url = validate_server_url(url)
    if transport == "stub" and detected_transport != "stub":
        raise MCPError(422, "invalid_server", "stub 전송은 stub:// 주소에만 쓸 수 있어요")
    if detected_transport == "stub":
        transport = "stub"
    existing = store.list_docs(MCP_SERVER)
    if len(existing) >= max_servers:
        raise MCPError(409, "too_many_servers", f"MCP 서버는 {max_servers}개까지 등록할 수 있어요")
    clean_tools = _clean_tools(tools)
    clean_allow = _clean_allowlist(allowlist, {t["name"] for t in clean_tools})
    version = _clean_protocol_version(protocol_version)
    at = datetime.now(UTC).isoformat()
    body: dict[str, Any] = {
        "server_id": new_id("mcp"),
        "name": clean_name,
        "url": clean_url,
        "transport": transport,
        "tools": clean_tools,
        "allowlist": clean_allow,
        "auth_masked": tokens.mask_token(auth_token) if auth_token else None,
        "auth_encrypted": tokens.encrypt(auth_token, key_material) if auth_token else None,
        "protocol_version": version,
        "created_at": at,
        "updated_at": None,
    }
    with store.lock:
        store.put_doc(MCP_SERVER, body["server_id"], body)
    return _view(body)


def update_server(
    store,
    server_id: str,
    *,
    changes: dict[str, Any],
    key_material: str,
    max_servers: int = 10,
) -> dict[str, Any]:
    """MCP 서버 수정. 보낸 필드(이름·주소·도구·허용목록·토큰·프로토콜)만 바꿔 다시 검증한다."""
    existing = get_server(store, server_id)
    body = dict(existing)
    body["tools"] = [dict(t) for t in existing.get("tools") or []]
    if changes.get("name") is not None:
        clean_name = str(changes["name"]).strip()
        if not clean_name:
            raise MCPError(422, "invalid_server", "서버 이름을 적어 주세요")
        body["name"] = clean_name
    if changes.get("url") is not None:
        detected, clean_url = validate_server_url(str(changes["url"]))
        body["transport"] = "stub" if detected == "stub" else (changes.get("transport") or "http")
        body["url"] = clean_url
    elif changes.get("transport") is not None:
        if changes["transport"] == "stub" and body.get("transport") != "stub":
            raise MCPError(422, "invalid_server", "stub 전송은 stub:// 주소에만 쓸 수 있어요")
        if body.get("transport") != "stub":
            body["transport"] = changes["transport"]
    if changes.get("tools") is not None:
        body["tools"] = _clean_tools(list(changes["tools"]))
    tool_names = {t["name"] for t in body["tools"]}
    if "allowlist" in changes:
        body["allowlist"] = _clean_allowlist(changes.get("allowlist"), tool_names)
    else:
        # 도구 목록이 바뀌면 기존 허용목록도 다시 검증한다 (없어진 도구가 남지 않게)
        body["allowlist"] = _clean_allowlist(body.get("allowlist") or [], tool_names)
    if changes.get("clear_auth"):
        body.pop("auth_encrypted", None)
        body["auth_masked"] = None
    elif changes.get("auth_token") is not None:
        token = str(changes["auth_token"])
        body["auth_encrypted"] = tokens.encrypt(token, key_material) if token else None
        body["auth_masked"] = tokens.mask_token(token) if token else None
    if "protocol_version" in changes and changes.get("protocol_version") is not None:
        body["protocol_version"] = _clean_protocol_version(str(changes["protocol_version"]))
    body["updated_at"] = datetime.now(UTC).isoformat()
    with store.lock:
        store.put_doc(MCP_SERVER, server_id, body, expected_version=None)
    return _view(body)


def delete_server(store, server_id: str) -> bool:
    with store.lock:
        if store.delete_doc(MCP_SERVER, server_id):
            return True
    raise MCPError(404, "not_found", f"MCP 서버 없음: {server_id}")


def validate_rpc_response(data: Any, rpc_id: str) -> dict[str, Any]:
    """JSON-RPC 2.0 응답 엄격 검사: 버전·같은 id·result/error 중 정확히 하나·result는 객체."""
    if not isinstance(data, dict) or data.get("jsonrpc") != "2.0":
        raise MCPError(
            502, "mcp_bad_response", "MCP 응답 형식이 올바르지 않아요 (jsonrpc 2.0 아님)"
        )
    if data.get("id") != rpc_id:
        raise MCPError(502, "mcp_bad_response", "MCP 응답 id가 요청과 달라요")
    has_result, has_error = "result" in data, "error" in data
    if has_result == has_error:
        raise MCPError(502, "mcp_bad_response", "MCP 응답에 result와 error 중 하나만 있어야 해요")
    if has_error:
        raise MCPError(502, "mcp_call_failed", "MCP 서버가 오류를 돌려줬어요")
    if not isinstance(data["result"], dict):
        raise MCPError(502, "mcp_bad_response", "MCP result가 객체가 아니에요")
    return data["result"]


def validate_arguments(schema: Any, arguments: Any) -> None:
    """inputSchema(JSON Schema 일부)로 호출 인자를 검증한다. 스키마가 없으면 통과."""
    if not isinstance(schema, dict) or not schema:
        return
    _validate_value(schema, arguments, "$ ", depth=0)


def _validate_value(schema: dict[str, Any], value: Any, path: str, *, depth: int) -> None:
    if depth > 6:
        raise ValueError("스키마가 너무 깊어요")
    expected = schema.get("type")
    types = (
        [expected]
        if isinstance(expected, str)
        else (expected if isinstance(expected, list) else [])
    )
    if types:
        ok = False
        for t in types:
            if t == "object" and isinstance(value, dict):
                ok = True
            elif t == "array" and isinstance(value, list):
                ok = True
            elif t == "string" and isinstance(value, str):
                ok = True
            elif t == "integer" and isinstance(value, int) and not isinstance(value, bool):
                ok = True
            elif t == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
                ok = True
            elif t == "boolean" and isinstance(value, bool):
                ok = True
            elif t == "null" and value is None:
                ok = True
        if not ok:
            raise ValueError(f"{path}의 형식이 스키마와 달라요")
    if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
        raise ValueError(f"{path}이 허용된 값이 아니에요")
    if isinstance(value, str):
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            raise ValueError(f"{path}이 너무 길어요")
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            raise ValueError(f"{path}이 너무 짧아요")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(schema.get("minimum"), (int, float)) and value < schema["minimum"]:
            raise ValueError(f"{path}이 최솟값보다 작아요")
        if isinstance(schema.get("maximum"), (int, float)) and value > schema["maximum"]:
            raise ValueError(f"{path}이 최댓값보다 커요")
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        missing = [str(r) for r in required if r not in value]
        if missing:
            raise ValueError(f"필수 인자가 빠졌어요: {', '.join(missing[:5])}")
        if schema.get("additionalProperties") is False:
            extra = [str(k) for k in value if k not in props]
            if extra:
                raise ValueError(f"허용되지 않은 인자예요: {', '.join(extra[:5])}")
        for key, sub in props.items():
            if key in value and isinstance(sub, dict):
                _validate_value(sub, value[key], f"{path}.{key}", depth=depth + 1)
    if isinstance(value, list):
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            raise ValueError(f"{path}의 항목이 너무 많아요")
        items = schema.get("items")
        if isinstance(items, dict):
            for idx, item in enumerate(value[:50]):
                _validate_value(items, item, f"{path}[{idx}]", depth=depth + 1)


def _args_meta(arguments: Any) -> dict[str, Any]:
    try:
        raw = json.dumps(arguments, ensure_ascii=False, sort_keys=True).encode("utf-8")
    except (TypeError, ValueError):
        return {"args_bytes": 0, "args_sha256": None}
    return {"args_bytes": len(raw), "args_sha256": hashlib.sha256(raw).hexdigest()}


def _record_audit(
    store,
    audit_id: str,
    *,
    server: dict[str, Any] | None,
    tool_name: str,
    arguments: Any,
    ok: bool,
    error_code: str | None = None,
    is_error: bool = False,
    elapsed_ms: int = 0,
    provider: str | None = None,
) -> None:
    """호출·차단 감사 기록. 인자 원문은 남기지 않고 크기·해시만 둔다."""
    body = {
        "audit_id": audit_id,
        "server_id": (server or {}).get("server_id"),
        "server_name": (server or {}).get("name"),
        "server_url": (server or {}).get("url"),
        "tool": tool_name,
        "ok": bool(ok),
        "is_error": bool(is_error),
        "error_code": error_code,
        "provider": provider or (server or {}).get("transport"),
        "elapsed_ms": int(elapsed_ms),
        "at": datetime.now(UTC).isoformat(),
        **_args_meta(arguments),
    }
    with store.lock:
        store.put_doc(AUDIT_KIND, audit_id, body)
        # 세션 저장소가 무한히 커지지 않게 최신 MAX_AUDIT 건만 남긴다
        rows = store.list_docs(AUDIT_KIND)
        if len(rows) > MAX_AUDIT:
            ordered = sorted(rows, key=lambda r: str(r[2].get("at", "")))
            for doc_id, _v, _b in ordered[: len(rows) - MAX_AUDIT]:
                store.delete_doc(AUDIT_KIND, doc_id)


def list_audit(store, limit: int = 50) -> list[dict[str, Any]]:
    with store.lock:
        rows = store.list_docs(AUDIT_KIND)
    items = [dict(body) for _d, _v, body in rows]
    return sorted(items, key=lambda b: str(b.get("at", "")), reverse=True)[:limit]


def _check_tool(server: dict[str, Any], tool_name: str) -> dict[str, Any]:
    tools = {str(t.get("name")): t for t in server.get("tools") or []}
    if tool_name not in tools:
        raise MCPError(403, "unknown_tool", f"서버에 없는 도구예요: {tool_name}", tool=tool_name)
    tool = tools[tool_name]
    reason = blocked_reason(tool_name, tool.get("risk"))
    if reason is not None:
        raise MCPError(
            403,
            reason,
            "읽기 전용 도구만 호출할 수 있어요. 위험한 도구는 차단했어요",
            tool=tool_name,
        )
    allowlist = [str(x) for x in server.get("allowlist") or []]
    if tool_name not in allowlist:  # 빈 허용목록이면 모두 차단
        raise MCPError(
            403,
            "not_in_allowlist",
            f"허용목록에 없는 도구예요: {tool_name}",
            tool=tool_name,
        )
    return tool


def _authorize_tool(
    store, *, principal: str | None, server_id: str, tool_name: str, arguments: dict[str, Any]
) -> None:
    """독립 AI 권한 계층(AuthorityGate) — 부작용 행동에 매핑되는 MCP 도구는 동의(grant) 없이 거부.

    이미 읽기 전용 검사를 통과한 도구는 tool_capability→None이라 그대로 통과한다.
    """
    from app.security.authority import AuthorityError, enforce_tool_call

    try:
        enforce_tool_call(
            store,
            tool_name=tool_name,
            principal=principal,
            origin="mcp",
            args=arguments,
            origin_ref=f"mcp:{server_id}",
        )
    except AuthorityError as e:
        raise MCPError(e.status, e.code, e.detail, **e.extra) from e


def call_tool(
    store,
    server_id: str,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    key_material: str,
    principal: str | None = None,
    timeout_s: float = 10.0,
    max_response_bytes: int = 256 * 1024,
    opener: Any = None,
) -> dict[str, Any]:
    """허용목록·읽기 전용·권한·스키마·크기 검증을 통과한 도구만 호출하고 감사 기록을 남긴다."""
    audit_id = new_id("mcpaudit")
    started = time.monotonic()
    server: dict[str, Any] | None = None
    try:
        server = get_server(store, server_id)
        tool = _check_tool(server, tool_name)
        _authorize_tool(
            store,
            principal=principal,
            server_id=server_id,
            tool_name=tool_name,
            arguments=arguments if isinstance(arguments, dict) else {},
        )
        if not isinstance(arguments, dict):
            raise MCPError(422, "invalid_arguments", "도구 인자는 객체여야 해요")
        try:
            arg_bytes = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as e:
            raise MCPError(422, "invalid_arguments", "도구 인자가 JSON이 아니에요") from e
        if len(arg_bytes) > MAX_ARGUMENT_BYTES:
            raise MCPError(413, "arguments_too_large", "도구 인자가 너무 커요")
        try:
            validate_arguments(tool.get("input_schema"), arguments)
        except ValueError as e:
            raise MCPError(422, "invalid_arguments", str(e)) from e
        result = _call_tool_inner(
            server,
            tool_name,
            arguments,
            key_material=key_material,
            timeout_s=timeout_s,
            max_response_bytes=max_response_bytes,
            opener=opener,
            started=started,
        )
    except MCPError as e:
        _record_audit(
            store,
            audit_id,
            server=server,
            tool_name=tool_name,
            arguments=arguments,
            ok=False,
            error_code=e.code,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        raise
    _record_audit(
        store,
        audit_id,
        server=server,
        tool_name=tool_name,
        arguments=arguments,
        ok=True,
        is_error=bool(result.get("is_error")),
        elapsed_ms=int((time.monotonic() - started) * 1000),
        provider=result.get("provider"),
    )
    return {**result, "audit_id": audit_id}


def _open_with_retry(open_fn: Any, req: urllib.request.Request, timeout_s: float):
    """읽기 전용 호출의 일시적 네트워크 오류는 한 번만 다시 시도한다."""
    last: Exception | None = None
    for attempt in range(2):
        try:
            return open_fn(req, timeout=timeout_s)
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            if attempt == 0:
                time.sleep(0.15)
    assert last is not None
    raise last


def _call_tool_inner(
    server: dict[str, Any],
    tool_name: str,
    arguments: dict[str, Any],
    *,
    key_material: str,
    timeout_s: float,
    max_response_bytes: int,
    opener: Any,
    started: float,
) -> dict[str, Any]:
    if server.get("transport") == "stub" or str(server.get("url", "")).startswith("stub://"):
        return {
            "server_id": server["server_id"],
            "server_name": server["name"],
            "tool": tool_name,
            "allowed": True,
            "is_error": False,
            "content": [
                {
                    "type": "text",
                    "text": f"[stub:{server['name']}] {tool_name} 결과예요.",
                    "arguments": arguments,
                }
            ],
            "provider": "stub",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }

    validate_server_url(str(server.get("url", "")))  # 규칙이 바뀌기 전에 저장된 주소도 다시 본다
    auth_token = None
    if server.get("auth_encrypted"):
        try:
            auth_token = tokens.decrypt(server["auth_encrypted"], key_material)
        except ValueError as e:
            raise MCPError(409, "reauth_required", "서버 인증 정보를 읽지 못했어요") from e
    rpc_id = new_id("rpc")
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "MCP-Protocol-Version": str(server.get("protocol_version") or DEFAULT_PROTOCOL_VERSION),
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    req = urllib.request.Request(server["url"], data=payload, headers=headers, method="POST")
    open_fn = opener or _guarded_open
    try:
        with _open_with_retry(open_fn, req, timeout_s) as resp:
            raw = resp.read(max_response_bytes + 1)
    except (urllib.error.URLError, TimeoutError) as e:
        raise MCPError(502, "mcp_call_failed", "MCP 서버에 연결하지 못했어요") from e
    if len(raw) > max_response_bytes:
        raise MCPError(502, "mcp_response_too_large", "MCP 서버 응답이 너무 커요")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise MCPError(502, "mcp_call_failed", "MCP 서버 응답을 읽지 못했어요") from e
    result = validate_rpc_response(data, rpc_id)
    content = result.get("content")
    if not isinstance(content, list):
        content = [{"type": "text", "text": json.dumps(result, ensure_ascii=False)[:4000]}]
    return {
        "server_id": server["server_id"],
        "server_name": server["name"],
        "tool": tool_name,
        "allowed": True,
        "is_error": bool(result.get("isError")),
        "content": content,
        "provider": server.get("transport", "http"),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def _rpc(
    url: str,
    method: str,
    params: dict,
    *,
    auth_token: str | None,
    opener,
    timeout_s: float,
    max_response_bytes: int,
    session_id: str | None = None,
    protocol_version: str | None = None,
) -> tuple[dict, str | None]:
    rpc_id = new_id("rpc")
    body = json.dumps({"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    if protocol_version:
        headers["MCP-Protocol-Version"] = protocol_version
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with (opener or _guarded_open)(req, timeout=timeout_s) as resp:
            raw = resp.read(max_response_bytes + 1)
            sid = resp.headers.get("Mcp-Session-Id") if getattr(resp, "headers", None) else None
    except (urllib.error.URLError, TimeoutError) as e:
        raise MCPError(502, "mcp_call_failed", "MCP 서버에 연결하지 못했어요") from e
    if len(raw) > max_response_bytes:
        raise MCPError(502, "mcp_response_too_large", "MCP 서버 응답이 너무 커요")
    text = raw.decode("utf-8", "replace")
    if text.lstrip().startswith(("event:", "data:")):  # Streamable HTTP의 SSE 한 덩어리
        datas = [ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")]
        text = datas[-1] if datas else ""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise MCPError(502, "mcp_bad_response", "MCP 응답을 읽지 못했어요") from e
    return validate_rpc_response(data, rpc_id), sid


def discover_tools(
    url: str,
    *,
    auth_token: str | None = None,
    opener: Any = None,
    timeout_s: float = 10.0,
    max_response_bytes: int = 256_000,
) -> dict[str, Any]:
    """initialize → tools/list (HTTP JSON 또는 Streamable HTTP 단일 응답). 등록하지 않고 미리보기만.

    도구별 risk는 annotations에서만 정한다(readOnlyHint=true → read, destructiveHint=true → write).
    설명·이름은 신뢰할 수 없는 서버 입력이라 표시용으로만 쓰고 실행 판단에 쓰지 않는다.
    """
    transport, clean = validate_server_url(url)
    if transport == "stub":
        raise MCPError(422, "invalid_server_url", "stub 주소는 탐색할 수 없어요")
    common = dict(
        auth_token=auth_token,
        opener=opener,
        timeout_s=timeout_s,
        max_response_bytes=max_response_bytes,
    )
    init, sid = _rpc(
        clean,
        "initialize",
        {
            "protocolVersion": DEFAULT_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "teddon", "version": "1.5"},
        },
        **common,
    )
    negotiated = init.get("protocolVersion")
    if negotiated not in SUPPORTED_PROTOCOL_VERSIONS:
        raise MCPError(
            502,
            "unsupported_protocol_version",
            "MCP 서버가 지원하지 않는 프로토콜 버전을 골랐어요",
            supported=list(SUPPORTED_PROTOCOL_VERSIONS),
        )
    listed, _ = _rpc(
        clean, "tools/list", {}, session_id=sid, protocol_version=str(negotiated), **common
    )
    tools = []
    for t in (listed.get("tools") or [])[:100]:
        if not isinstance(t, dict) or not isinstance(t.get("name"), str):
            continue
        name = t["name"][:128]
        if not TOOL_NAME_RE.match(name):
            continue
        ann = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
        risk = (
            "write"
            if ann.get("destructiveHint") is True
            else ("read" if ann.get("readOnlyHint") is True else None)
        )
        schema = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else None
        if schema is not None:
            try:
                if len(json.dumps(schema, ensure_ascii=False).encode("utf-8")) > MAX_SCHEMA_BYTES:
                    schema = None
            except (TypeError, ValueError):
                schema = None
        tools.append(
            {
                "name": name,
                "description": str(t.get("description") or "")[:500],
                "risk": risk,
                "read_only": is_read_only(name, risk),
                "input_schema": schema,
            }
        )
    return {
        "protocol_version": negotiated,
        "capabilities": init.get("capabilities")
        if isinstance(init.get("capabilities"), dict)
        else {},
        "server_info": init.get("serverInfo") if isinstance(init.get("serverInfo"), dict) else None,
        "tools": tools,
    }
