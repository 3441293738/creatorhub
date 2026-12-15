"""小红书创作平台请求头与 COS 上传签名工具。
- x-s / x-t / x-s-common:用 static/xhs_creator_260411.js(execjs + Node + crypto-js)
- x-rap-param:用 static/xhs_rap.js
- 上传文件的 COS 签名(getSignature):纯 Python 实现(HMAC-SHA1),不走 JS
- traceid 等:Python 随机生成

依赖:Node.js(PATH 里)+ 本项目 node_modules 里的 crypto-js(npm install crypto-js)。
平台改版时应一并复核签名、会话状态与请求字段，保留版本记录。
"""
from __future__ import annotations

import atexit
import base64
import hashlib
import hmac
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode
from ...runtime_tools import find_node

_STATIC = Path(__file__).parent / "static"
_NODE_MODULES = Path(__file__).resolve().parents[3] / "node_modules"

# 让 execjs 启动的 node 能 require 到 crypto-js
_existing = os.environ.get("NODE_PATH", "")
if str(_NODE_MODULES) not in _existing:
    os.environ["NODE_PATH"] = (str(_NODE_MODULES) + os.pathsep + _existing).rstrip(os.pathsep)

_JS_CACHE: dict = {}
_AVAILABLE: bool | None = None
_WORKERS: dict[str, "_NodeSigner"] = {}
_WORKERS_LOCK = threading.Lock()


class _NodeSigner:
    """Keep one Node process alive per signing bundle.

    PyExecJS launches a new Node process for every call. A normal XHS
    collection page signs multiple requests, so process startup dominates the
    API latency. This line-delimited JSON bridge loads the existing reviewed JS
    bundle once and serializes calls through one account-independent runtime.
    """

    def __init__(self, filename: str):
        node = find_node()
        if not node:
            raise RuntimeError("node runtime not found")
        module_path = str((_STATIC / filename).resolve())
        bridge = r"""
const readline = require('readline');
const mod = require(process.argv[1]);
const rl = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
rl.on('line', line => {
  let request;
  try {
    request = JSON.parse(line);
    const fn = mod[request.function];
    if (typeof fn !== 'function') throw new Error('unknown function: ' + request.function);
    const result = fn.apply(null, request.args || []);
    process.stdout.write('__CREATORHUB_SIGNER__' + JSON.stringify({
      id: request.id, ok: true, result
    }) + '\n');
  } catch (error) {
    process.stdout.write('__CREATORHUB_SIGNER__' + JSON.stringify({
      id: request && request.id, ok: false,
      error: String(error && (error.stack || error.message) || error)
    }) + '\n');
  }
});
"""
        env = os.environ.copy()
        env["NODE_PATH"] = os.environ.get("NODE_PATH", "")
        self._process = subprocess.Popen(
            [node, "-e", bridge, module_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            bufsize=1, env=env, creationflags=(
                subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        self._lock = threading.Lock()
        self._request_id = 0

    def call(self, function: str, *args):
        with self._lock:
            if self._process.poll() is not None:
                error = self._process.stderr.read() if self._process.stderr else ""
                raise RuntimeError(f"xhs signer exited: {error.strip()}")
            self._request_id += 1
            payload = json.dumps({
                "id": self._request_id, "function": function, "args": args,
            }, ensure_ascii=False, separators=(",", ":"))
            assert self._process.stdin is not None
            assert self._process.stdout is not None
            self._process.stdin.write(payload + "\n")
            self._process.stdin.flush()
            marker = "__CREATORHUB_SIGNER__"
            while True:
                line = self._process.stdout.readline()
                if not line:
                    error = self._process.stderr.read() if self._process.stderr else ""
                    raise RuntimeError(
                        f"xhs signer produced no response: {error.strip()}")
                if line.startswith(marker):
                    response = json.loads(line[len(marker):])
                    break
            if response.get("id") != self._request_id:
                raise RuntimeError("xhs signer response id mismatch")
            if not response.get("ok"):
                raise RuntimeError(str(response.get("error") or "xhs signer failed"))
            return response.get("result")

    def close(self) -> None:
        process = self._process
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()


def _worker(filename: str) -> _NodeSigner:
    with _WORKERS_LOCK:
        current = _WORKERS.get(filename)
        if current is None or current._process.poll() is not None:
            if current is not None:
                current.close()
            current = _NodeSigner(filename)
            _WORKERS[filename] = current
        return current


def close_signers() -> None:
    with _WORKERS_LOCK:
        workers = list(_WORKERS.values())
        _WORKERS.clear()
    for worker in workers:
        worker.close()


atexit.register(close_signers)


def _ctx(filename: str):
    if filename not in _JS_CACHE:
        import execjs
        runtime = execjs
        node = find_node()
        if not node and getattr(sys, "frozen", False):
            raise RuntimeError("随包 Node 运行环境缺失")
        if node:
            from execjs._external_runtime import ExternalRuntime
            from execjs._runner_sources import Node
            from ...processes import child_options

            class BundledNode(ExternalRuntime):
                def _binary(self):
                    # ExecJS's Windows PATH search appends PATHEXT even to an
                    # absolute .exe path. Use the already verified executable.
                    return [node]

                class Context(ExternalRuntime.Context):
                    def _exec_with_pipe(self, source):
                        # PyExecJS ignores its encoding setting for pipes and
                        # uses the Windows ANSI locale. Frozen Python also
                        # ignores PYTHONUTF8 at startup: set pipe encoding here.
                        result = subprocess.run(
                            self._runtime._binary(), input=self._compile(source),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", cwd=self._cwd,
                            timeout=30, **child_options())
                        self._fail_on_non_zero_status(result.returncode, result.stdout, result.stderr)
                        return result.stdout

            runtime = BundledNode("CreatorHub Node", [node], Node, encoding="utf8")
        _JS_CACHE[filename] = runtime.compile((_STATIC / filename).read_text(encoding="utf-8"))
    return _JS_CACHE[filename]


def available() -> bool:
    """检查本地签名运行环境；不代表线上兼容，也不触发发布通道回退。"""
    global _AVAILABLE
    if _AVAILABLE is not None:
        return _AVAILABLE
    try:
        r = _worker("xhs_creator_260411.js").call(
            "get_request_headers_params", "/api/test", "", "a1test")
        _AVAILABLE = bool(r and r.get("xs"))
    except Exception:
        _AVAILABLE = False
    return _AVAILABLE


_STANDARD_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_CUSTOM_B64 = "ZmserbBoHQtNP+wOcza/LpngG8yJq42KWYj0DSfdikx3VT16IlUAFM97hECvuRX5"
_CUSTOM_B64_ENC = str.maketrans(_STANDARD_B64, _CUSTOM_B64)
_CUSTOM_B64_DEC = str.maketrans(_CUSTOM_B64, _STANDARD_B64)


def x2_for_ua(user_agent: str) -> str:
    ua = str(user_agent or "")
    if "Mac OS" in ua or "Macintosh" in ua:
        return "Mac OS"
    if "Linux" in ua and "Android" not in ua:
        return "Linux"
    return "Windows"


def _encode_custom_b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii").translate(_CUSTOM_B64_ENC)


def _decode_custom_b64(encoded: str) -> str:
    std = encoded.translate(_CUSTOM_B64_DEC)
    std += "=" * ((4 - len(std) % 4) % 4)
    return base64.b64decode(std.encode("ascii")).decode("utf-8")


def _crc32_signed(data: str | bytes) -> int:
    crc = 0xFFFFFFFF
    raw = [ord(ch) & 0xFF for ch in data] if isinstance(data, str) else list(data)
    for value in raw:
        t = (crc & 0xFF) ^ value
        for _ in range(8):
            t = ((t >> 1) ^ 0xEDB88320) if (t & 1) else (t >> 1)
        crc = (t ^ (crc >> 8)) & 0xFFFFFFFF
    u = (0xFFFFFFFF ^ crc ^ 0xEDB88320) & 0xFFFFFFFF
    return u - 0x100000000 if (u & 0x80000000) else u


_SYNTH_B1_CACHE: dict[str, str] = {}
_ACCOUNT_SIGN_SEQ: dict[str, int] = {}
_ACCOUNT_LOADTS_MS: dict[str, tuple[float, int]] = {}
_SYNTH_B1_LOCK = threading.Lock()


def deterministic_b1_fields(seed_material: str, a1: str = "") -> tuple[str, str, str]:
    """Derive immutable per-account ``(x36, x43_canvas_hash, x44_init_ms)`` for ``b1``.

    Real browsers persist ``localStorage.b1`` once when the profile first opens
    the site, so hardware canvas hash ``x43`` and initial timestamp ``x44``
    must stay rock-solid across polls and process restarts instead of drifting.
    """
    digest = hashlib.sha256(seed_material.encode("utf-8")).digest()
    x36 = str(2 + (digest[0] % 11))
    x43 = digest[4:8].hex()
    birth_ms = 0
    clean_a1 = str(a1 or "").strip()
    if len(clean_a1) >= 11:
        try:
            cand = int(clean_a1[:11], 16)
            if 1_577_836_800_000 <= cand <= int(time.time() * 1000) + 86_400_000:
                birth_ms = cand
        except ValueError:
            birth_ms = 0
    offset_ms = 1200 + (int.from_bytes(digest[8:12], "little") % 45_000)
    if not birth_ms:
        # Fallback deterministic anchor in recent plausible epoch window
        birth_ms = 1_735_689_600_000 + (int.from_bytes(digest[12:16], "little") % 15_552_000_000)
    return x36, x43, str(birth_ms + offset_ms)


def next_account_sign_count(
    platform: str,
    a1: str,
    initial_sc: int | None = None,
) -> int:
    """Monotonically advance ``x-s-common.x10`` (`sc`) per account across polls."""
    clean_a1 = str(a1 or "").strip()
    if not clean_a1:
        return int(initial_sc) if isinstance(initial_sc, int) and initial_sc >= 0 else 0
    key = f"{platform}:{clean_a1}"
    with _SYNTH_B1_LOCK:
        cur = _ACCOUNT_SIGN_SEQ.get(key)
        if cur is None:
            if isinstance(initial_sc, int) and not isinstance(initial_sc, bool) and initial_sc > 0:
                cur = int(initial_sc)
            else:
                seed = hashlib.sha256(key.encode("utf-8")).digest()
                cur = 12 + (seed[0] % 27)
        elif isinstance(initial_sc, int) and not isinstance(initial_sc, bool) and initial_sc > cur:
            cur = int(initial_sc)
        _ACCOUNT_SIGN_SEQ[key] = cur + 1
        return cur


def account_session_loadts(platform: str, a1: str) -> str:
    """Return a coherent per-account tab ``loadts`` (refreshed only after 2h idle)."""
    clean_a1 = str(a1 or "").strip() or "__anon__"
    key = f"{platform}:{clean_a1}"
    now = time.time()
    now_ms_val = int(now * 1000)
    with _SYNTH_B1_LOCK:
        cached = _ACCOUNT_LOADTS_MS.get(key)
        if cached is not None and (now - cached[0]) < 7200.0 and cached[1] <= now_ms_val:
            _ACCOUNT_LOADTS_MS[key] = (now, cached[1])
            return str(cached[1])
        digest = hashlib.sha256(f"{key}:{int(now // 7200)}".encode("utf-8")).digest()
        load_ms = now_ms_val - (18_000 + (int.from_bytes(digest[:4], "little") % 150_000))
        _ACCOUNT_LOADTS_MS[key] = (now, load_ms)
        return str(load_ms)


def synthesize_xhs_b1(
    a1: str,
    *,
    user_agent: str = "",
    cookies: dict | None = None,
    locale: str = "zh-CN",
    timezone: str = "Asia/Shanghai",
    account_seed: str = "",
) -> str:
    """Synthesize a deterministic, non-drifting per-account ``b1`` when browser localStorage lacks one."""
    clean_a1 = str(a1 or "").strip()
    ua = str(user_agent or "").strip()
    seed_key = str(account_seed or clean_a1 or "xhs-anon").strip()
    cache_key = f"xhs:{seed_key}:{clean_a1}:{locale}:{timezone}:{ua[:64]}"
    with _SYNTH_B1_LOCK:
        cached = _SYNTH_B1_CACHE.get(cache_key)
        if cached:
            return cached
    try:
        from xhshow.config import CryptoConfig
        from xhshow.generators.fingerprint import FingerprintGenerator

        cfg = CryptoConfig()
        eff_ua = ua or cfg.PUBLIC_USERAGENT
        x2 = x2_for_ua(eff_ua)
        cfg = cfg.with_overrides(
            PUBLIC_USERAGENT=eff_ua,
            SIGNATURE_DATA_TEMPLATE={**cfg.SIGNATURE_DATA_TEMPLATE, "x2": x2},
            SIGNATURE_XSCOMMON_TEMPLATE={**cfg.SIGNATURE_XSCOMMON_TEMPLATE, "x2": x2},
        )
        gen = FingerprintGenerator(cfg)
        cookie_map = dict(cookies or {})
        if clean_a1 and "a1" not in cookie_map:
            cookie_map["a1"] = clean_a1
        fp = gen.generate(cookies=cookie_map, user_agent=eff_ua)
        x36, x43, x44 = deterministic_b1_fields(cache_key, clean_a1)
        fp["x1"] = eff_ua
        fp["x3"] = str(locale or "zh-CN")
        fp["x12"] = str(timezone or "Asia/Shanghai")
        fp["x36"] = x36
        fp["x43"] = x43
        fp["x44"] = x44
        fp["x66"] = {
            "referer": "https://www.xiaohongshu.com/",
            "location": "https://www.xiaohongshu.com/explore",
            "frame": 0,
        }
        b1_val = str(gen.generate_b1(fp) or "").strip()
        if b1_val:
            with _SYNTH_B1_LOCK:
                if len(_SYNTH_B1_CACHE) > 512:
                    _SYNTH_B1_CACHE.clear()
                _SYNTH_B1_CACHE[cache_key] = b1_val
            return b1_val
    except Exception:
        pass
    return ""


def _rewrite_xs_and_common(
    xs: str,
    xt: int | str,
    xs_common: str,
    *,
    a1: str = "",
    b1: str = "",
    user_agent: str = "",
    sign_count: int | None = None,
    dsl_pair: str = "",
) -> tuple[str, int | str, str]:
    x2 = x2_for_ua(user_agent)
    clean_b1 = str(b1 or "").strip()
    if not clean_b1 and a1:
        clean_b1 = synthesize_xhs_b1(a1, user_agent=user_agent)
    if x2 != "Windows" and isinstance(xs, str) and xs.startswith("XYS_"):
        try:
            xs_obj = json.loads(_decode_custom_b64(xs[4:]))
            if isinstance(xs_obj, dict):
                xs_obj["x2"] = x2
                xs = "XYS_" + _encode_custom_b64(
                    json.dumps(xs_obj, separators=(",", ":"), ensure_ascii=False)
                )
        except Exception:
            pass
    try:
        common_obj = json.loads(_decode_custom_b64(xs_common))
        if isinstance(common_obj, dict):
            common_obj["x2"] = x2
            if clean_b1:
                common_obj["x8"] = clean_b1
            if common_obj.get("x7"):
                common_obj["x7"] = xs
            if sign_count is not None and not isinstance(sign_count, bool):
                common_obj["x10"] = int(sign_count)
            if dsl_pair:
                common_obj["x12"] = str(dsl_pair)
            eff_b1 = str(common_obj.get("x8") or "")
            if common_obj.get("x6") not in ("", None):
                md5_hex = hashlib.md5(
                    f"{common_obj['x6']}{xs}{eff_b1}".encode("utf-8")
                ).hexdigest()
                common_obj["x9"] = _crc32_signed(bytes.fromhex(md5_hex))
            else:
                common_obj["x9"] = _crc32_signed(eff_b1)
            xs_common = _encode_custom_b64(
                json.dumps(common_obj, separators=(",", ":"), ensure_ascii=False)
            )
    except Exception:
        pass
    return xs, xt, xs_common


def generate_xs_xs_common(
    a1: str,
    api: str,
    data="",
    *,
    b1: str = "",
    user_agent: str = "",
    sign_count: int | None = None,
    dsl_pair: str = "",
    cookie_str: str = "",
) -> tuple:
    env = {
        "cookieStr": str(cookie_str or ""),
        "userAgent": str(user_agent or ""),
        "b1": str(b1 or ""),
        "loadts": account_session_loadts("xhs_creator", a1),
    }
    ret = _worker("xhs_creator_260411.js").call(
        "get_request_headers_params", api, data, a1, "POST", env)
    return _rewrite_xs_and_common(
        ret["xs"], ret["xt"], ret["xs_common"],
        a1=a1, b1=b1, user_agent=user_agent,
        sign_count=sign_count, dsl_pair=dsl_pair,
    )


def generate_xsc_main(
    a1: str,
    api: str,
    data="",
    method: str = "GET",
    *,
    b1: str = "",
    user_agent: str = "",
    sign_count: int | None = None,
    dsl_pair: str = "",
    cookie_str: str = "",
) -> dict:
    """网页主签名(xhs_main_260411.js,带账号独立 cookie/UA/loadts 上下文)。"""
    env = {
        "cookieStr": str(cookie_str or ""),
        "userAgent": str(user_agent or ""),
        "b1": str(b1 or ""),
        "loadts": account_session_loadts("xhs", a1),
    }
    ret = _worker("xhs_main_260411.js").call(
        "get_request_headers_params", api, data, a1, method, env)
    xs, xt, xs_common = _rewrite_xs_and_common(
        ret["xs"], ret["xt"], ret["xs_common"],
        a1=a1, b1=b1, user_agent=user_agent,
        sign_count=sign_count, dsl_pair=dsl_pair,
    )
    return {
        "x-s": xs, "x-t": str(xt), "x-s-common": xs_common,
        "x-b3-traceid": gen_b3_traceid(), "x-xray-traceid": gen_xray_traceid(),
        "x-mns": "unload",
    }


def generate_x_rap_param(api: str, data="") -> str:
    if isinstance(data, (dict, list)):
        data = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    # xhs_rap.js is not a CommonJS export. It is only needed for the final
    # publish submit, not routine high-volume reads, so retain ExecJS here.
    return _ctx("xhs_rap.js").call("generate_x_rap_param", api, data or "", None)


def _rand_hex(n: int) -> str:
    return "".join(random.choice("abcdef0123456789") for _ in range(n))


def gen_b3_traceid() -> str:
    return _rand_hex(16)


def gen_xray_traceid() -> str:
    return _rand_hex(32)


def generate_xsc(
    a1: str,
    api: str,
    data="",
    *,
    b1: str = "",
    user_agent: str = "",
    sign_count: int | None = None,
    dsl_pair: str = "",
) -> dict:
    xs, xt, xs_common = generate_xs_xs_common(
        a1, api, data, b1=b1, user_agent=user_agent,
        sign_count=sign_count, dsl_pair=dsl_pair,
    )
    return {
        "x-s": xs, "x-t": str(xt), "x-s-common": xs_common,
        "x-b3-traceid": gen_b3_traceid(), "x-xray-traceid": gen_xray_traceid(),
        "x-mns": "unload",
    }


def cos_signature(message: str, file_id: str, content_length: int,
                  host: str = "ros-upload.xiaohongshu.com") -> str:
    """计算对象存储上传请求签名（与 static/xhs_creator_signature.js 保持一致的 HMAC-SHA1 规范）。"""
    k1 = hmac.new(b"null", message.encode(), hashlib.sha1).hexdigest()
    new_message = (f"put\n/spectrum/{file_id}\n\n"
                   f"content-length={content_length}&host={host}\n")
    params = hashlib.sha1(new_message.encode()).hexdigest()
    sign_msg = f"sha1\n{message}\n{params}\n"
    return hmac.new(k1.encode(), sign_msg.encode(), hashlib.sha1).hexdigest()


def splice_str(api: str, params: dict) -> str:
    return api + "?" + urlencode(
        {k: ("" if v is None else v) for k, v in params.items()}, doseq=True)


def trans_cookies(cookie_str: str) -> dict:
    sep = "; " if "; " in cookie_str else ";"
    out = {}
    for part in cookie_str.split(sep):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v
    return out


# 13 位时间戳辅助
def now_ms() -> int:
    return int(time.time() * 1000)
