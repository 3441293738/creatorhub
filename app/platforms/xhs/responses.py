"""Shared response validation for web and creator API compatibility clients."""
from __future__ import annotations


class XhsApiError(Exception):
    def __init__(self, message: str, *, category: str = "business",
                 status_code: int | None = None, signal: str = "", payload=None,
                 code: int | None = None):
        super().__init__(message)
        self.category = category
        self.status_code = status_code
        self.signal = signal or category
        # Retained for internal diagnostics/classification, never logged here.
        self.payload = payload
        self.code = code


_XHS_AUTH_CODES = frozenset({-100, -101, -104, 401})
_XHS_RISK_CODES = frozenset({
    403, 406, 429, 461, 471,
    300011, 300012, 300013, 300015, 300031, -510001,
})
_XHS_RISK_TEXT_MARKERS = (
    "风控", "频控", "频繁", "验证码", "验证", "限流", "risk", "captcha",
    "安全限制", "账号异常", "异常访问", "设备异常", "环境异常", "滑块",
    "人机验证", "网络连接异常", "请重启试试", "redcaptcha",
)


def validate_payload(payload, *, status_code: int = 200) -> dict:
    """Validate an envelope without replacing a failure with its partial data."""
    def ambiguous(message):
        return XhsApiError(
            message, category="risk", status_code=status_code,
            signal="ambiguous_response", payload=payload)

    if not isinstance(payload, dict):
        raise ambiguous("接口响应应为 JSON 对象")
    raw_code = payload.get("code", payload.get("result"))
    code = None
    if raw_code is not None:
        if isinstance(raw_code, bool) or not isinstance(raw_code, (int, str)):
            raise ambiguous("接口返回了异常的业务状态码")
        try:
            code = int(raw_code)
        except ValueError as exc:
            raise ambiguous("接口返回了异常的业务状态码") from exc
    success = payload.get("success")
    if success is False or (code is not None and code != 0):
        message = str(payload.get("msg") or payload.get("message") or "")
        text = message.lower()
        if code in _XHS_AUTH_CODES:
            category, signal = "auth", "auth_expired"
        elif code == 407:
            category, signal = "network", "proxy_auth"
        elif code in _XHS_RISK_CODES:
            category, signal = "risk", f"api_code_{code}"
        elif code is not None and 500 <= code < 600:
            category, signal = "network", "network_failure"
        elif any(marker in text for marker in _XHS_RISK_TEXT_MARKERS):
            category, signal = "risk", f"api_code_{code}"
        elif any(marker in text for marker in (
                "登录", "login expired", "session expired", "cookie expired", "logged_out")):
            category, signal = "auth", "auth_expired"
        elif any(marker in text for marker in (
                "timeout", "network", "connection", "proxy", "dns", "tls")):
            category, signal = "network", "network_failure"
        else:
            category, signal = "business", f"api_code_{code}"
        raise XhsApiError(
            f"接口失败 code={code} msg={message}", category=category,
            status_code=status_code, signal=signal, payload=payload, code=code)
    if (("success" in payload and not isinstance(success, bool))
            or (success is not True and code != 0)):
        raise ambiguous("接口响应缺少明确的成功状态")
    data = payload.get("data")
    if data is not None and not isinstance(data, dict):
        raise ambiguous("接口 data 应为 JSON 对象")
    return payload


def check_http_status(status: int) -> None:
    """Shared status validation, including non-JSON media upload responses."""
    if status in (403, 406, 429, 461, 471):
        raise XhsApiError(
            f"触发验证码/风控(HTTP {status}),请稍后再试",
            category="risk", status_code=status, signal=f"http_{status}")
    if status == 401:
        raise XhsApiError(
            "登录状态已失效", category="auth", status_code=401, signal="http_401")
    if status == 407:
        raise XhsApiError(
            "代理认证失败", category="network", status_code=407, signal="proxy_auth")
    if status >= 500:
        raise XhsApiError(
            f"平台服务异常(HTTP {status})", category="network",
            status_code=status, signal=f"http_{status}")
    if not 200 <= status < 300:
        raise XhsApiError(
            f"接口 HTTP 状态异常({status})", category="business",
            status_code=status, signal=f"http_{status}")


def extract_risk_headers(response) -> dict[str, str]:
    """Extract non-secret gateway/verification diagnostic headers from an HTTP response."""
    raw = getattr(response, "headers", None)
    if not raw or not hasattr(raw, "items"):
        return {}
    out: dict[str, str] = {}
    try:
        items = raw.items()
    except Exception:
        return {}
    for k, v in items:
        kl = str(k or "").strip().lower()
        val = str(v or "").strip()
        if not val:
            continue
        if kl in ("verifytype", "verifybiz", "x-kong-sign"):
            out[kl] = val[:48]
        elif kl == "verifyuuid":
            # Retain presence only; avoid echoing full verification trace tokens.
            out["verifyuuid"] = "present"
    return out


def parse_response(response) -> dict:
    """Return the validated envelope; HTTP failure always takes precedence."""
    status = response.status_code
    risk_hdrs = extract_risk_headers(response) if status in (406, 461, 471) else {}
    if status in (461, 471) and (risk_hdrs.get("verifytype") or risk_hdrs.get("verifyuuid")):
        vtype = risk_hdrs.get("verifytype") or "captcha"
        raise XhsApiError(
            f"触发平台安全验证/验证码(HTTP {status}, verifytype={vtype})，请在账号浏览器完成验证后再继续",
            category="risk",
            status_code=status,
            signal="verification_required",
        )
    check_http_status(status)
    try:
        payload = response.json()
    except Exception as exc:
        raise XhsApiError(
            f"非 JSON 响应(HTTP {status})", category="risk", status_code=status,
            signal="ambiguous_response") from exc
    return validate_payload(payload, status_code=status)
