"""第 2 层：OpenAI 兼容 `/audio/transcriptions` 语音转写与多模态视觉/音频直出客户端。

安全边界：
- 默认 trust_env=False（按配置支持 direct / system / custom 代理），不跟随重定向；
- 支持 API Key 留空连接本地离线语音转写兼容服务；
- 自动协商 verbose_json -> json -> text 响应格式，并自动累加分片时间戳偏移；
- 所有异常信息经过脱敏处理，绝不回显 API Key 或敏感上游报文。
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit
import wave

import httpx

from app.agent.config import inference_url
from app.agent.privacy import redact
from app.agent.streaming import NativeStream, SSEDecoder, StreamError
from app.ai_copywriting import PLATFORM_LABELS

from .config import (
    detect_system_proxy_url,
    is_fake_ip_target,
    make_llm_connection,
    resolve_httpx_proxy_kwargs,
)
from .media_prep import AudioChunk, expand_coarse_segments, split_text_into_timed_segments


class TranscriptAsrError(RuntimeError):
    """脱敏后的语音转写或视觉提取异常。"""


def build_asr_transcription_url(base_url: str, api_path_mode: str = "auto") -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise TranscriptAsrError("请先在「设置 → 文案提取」中配置语音转写接口地址")
    if base.endswith("/audio/transcriptions"):
        return base
    if api_path_mode == "auto" and not urlsplit(base).path:
        base += "/v1"
    return base + "/audio/transcriptions"


def _http_client_kwargs(
    *,
    timeout: float,
    proxy_mode: str = "direct",
    proxy_url: str = "",
    target_url: str = "",
    connect_timeout: float = 15.0,
) -> dict[str, Any]:
    read_t = max(10.0, min(600.0, float(timeout or 120.0)))
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(timeout=read_t, connect=min(read_t, connect_timeout)),
        "follow_redirects": False,
        **resolve_httpx_proxy_kwargs(proxy_mode=proxy_mode, proxy_url=proxy_url, target_url=target_url),
    }
    return kwargs


def _format_timeout_hint(proxy_mode: str, target_url: str, label: str = "语音转写接口") -> str:
    if (proxy_mode or "direct") == "direct":
        sys_p = detect_system_proxy_url()
        if sys_p or is_fake_ip_target(target_url):
            p_txt = f"（检测到系统代理 {sys_p}）" if sys_p else ""
            return f"连接{label}直连超时{p_txt}：本机开启了代理/Fake-IP 网络接管，请将「网络访问方式」切换为「跟随本机系统代理」后保存重试"
    return f"连接{label}超时，请检查接口地址与网络代理设置"


def _asr_http_error(status: int, secrets: tuple[str, ...], detail_hint: str = "") -> TranscriptAsrError:
    clean_hint = redact(detail_hint[:160], secrets).strip() if detail_hint else ""
    suffix = f"（{clean_hint}）" if clean_hint else ""
    if status == 401:
        return TranscriptAsrError(f"语音转写鉴权失败（HTTP 401），请检查 ASR API Key 是否有效{suffix}")
    if status == 402:
        return TranscriptAsrError(f"语音转写账户额度不足（HTTP 402）{suffix}")
    if status == 403:
        return TranscriptAsrError(f"语音转写请求被拒绝（HTTP 403），请检查模型权限或服务商策略{suffix}")
    if status in {404, 405}:
        return TranscriptAsrError(
            f"语音转写端点不存在（HTTP {status}），请检查接口地址是否支持 /v1/audio/transcriptions{suffix}"
        )
    if status == 413:
        return TranscriptAsrError("单分片音频体积超出上游限制（HTTP 413）")
    if status == 429:
        return TranscriptAsrError(f"语音转写触发限流或额度受限（HTTP 429），请稍后重试{suffix}")
    return TranscriptAsrError(f"语音转写服务返回 HTTP {status}{suffix}")


def _parse_asr_payload(
    raw_bytes: bytes,
    content_type: str,
    *,
    offset: float,
    fallback_duration: float,
) -> tuple[str, list[dict[str, Any]], str]:
    """解析 verbose_json / json / 纯文本响应，并叠加分片时间偏移量。"""
    ctype = (content_type or "").lower()
    if "text/html" in ctype:
        raise TranscriptAsrError("语音转写接口返回了 HTML 网页，请检查接口基础地址与 /v1 路径")

    text_body = raw_bytes.decode("utf-8", errors="replace").strip()
    data: Any = None
    if text_body.startswith("{"):
        try:
            data = json.loads(text_body)
        except ValueError:
            data = None

    if isinstance(data, dict):
        if data.get("error"):
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise TranscriptAsrError(f"语音转写上游返回错误：{str(msg or '')[:160]}")
        full_text = str(data.get("text") or "").strip()
        lang = str(data.get("language") or "").strip()
        raw_segs = data.get("segments")
        segments: list[dict[str, Any]] = []
        if isinstance(raw_segs, list):
            for seg in raw_segs:
                if not isinstance(seg, dict):
                    continue
                s_txt = str(seg.get("text") or "").strip()
                if not s_txt:
                    continue
                try:
                    st = max(0.0, float(seg.get("start") or 0.0)) + offset
                    ed = max(st, float(seg.get("end") or st + 1.5)) + offset
                except (TypeError, ValueError):
                    st = offset
                    ed = offset + max(1.0, fallback_duration)
                segments.append({"start": round(st, 2), "end": round(ed, 2), "text": s_txt})
        if not full_text and segments:
            full_text = "\n".join(s["text"] for s in segments)
        if full_text and not segments:
            segments = split_text_into_timed_segments(
                full_text,
                offset=offset,
                duration=max(1.0, fallback_duration),
            )
        elif segments:
            segments = expand_coarse_segments(segments, total_duration=offset + max(1.0, fallback_duration))
        return full_text, segments, lang

    # 纯文本响应
    if text_body:
        segments = split_text_into_timed_segments(
            text_body,
            offset=offset,
            duration=max(1.0, fallback_duration),
        )
        return text_body, segments, ""
    return "", [], ""


async def _transcribe_single_chunk(
    client: httpx.AsyncClient,
    url: str,
    chunk: AudioChunk,
    asr_cfg: dict[str, Any],
    *,
    preferred_formats: list[str],
    cancel_event: threading.Event | None = None,
) -> tuple[str, list[dict[str, Any]], str, str]:
    if cancel_event and cancel_event.is_set():
        raise TranscriptAsrError("任务已取消")

    api_key = str(asr_cfg.get("api_key") or "").strip()
    secrets = (api_key,) if api_key else ()
    model = str(asr_cfg.get("model") or "").strip()
    if not model:
        raise TranscriptAsrError("请填写语音转写模型名称（如 FunAudioLLM/SenseVoiceSmall 或 whisper-1）")

    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    audio_bytes = await asyncio.to_thread(chunk.path.read_bytes)
    mime = "audio/wav" if chunk.path.suffix.lower() == ".wav" else "audio/mpeg"
    language = str(asr_cfg.get("language") or "").strip()
    prompt = str(asr_cfg.get("prompt") or "").strip()

    last_err: TranscriptAsrError | None = None
    for fmt in preferred_formats:
        form_data: dict[str, str] = {"model": model, "response_format": fmt}
        if language and language != "auto":
            form_data["language"] = language
        if prompt:
            form_data["prompt"] = prompt[:400]

        try:
            resp = await client.post(
                url,
                headers=headers,
                data=form_data,
                files={"file": (chunk.path.name, audio_bytes, mime)},
            )
        except httpx.TimeoutException as exc:
            raise TranscriptAsrError(_format_timeout_hint(str(asr_cfg.get("proxy_mode") or "direct"), url, "语音转写接口")) from exc
        except httpx.HTTPError as exc:
            if str(asr_cfg.get("proxy_mode") or "direct") == "direct" and (detect_system_proxy_url() or is_fake_ip_target(url)):
                raise TranscriptAsrError(_format_timeout_hint("direct", url, "语音转写接口")) from exc
            raise TranscriptAsrError(f"无法连接语音转写服务：{exc.__class__.__name__}") from exc

        if resp.status_code == 200:
            text, segs, lang = _parse_asr_payload(
                resp.content,
                resp.headers.get("content-type", ""),
                offset=chunk.offset,
                fallback_duration=chunk.duration,
            )
            return text, segs, lang, fmt

        # 部分服务（如 SenseVoice / gpt-4o-mini-transcribe）不支持 verbose_json，自动降级为 json / text
        err_msg = ""
        try:
            err_json = resp.json()
            if isinstance(err_json, dict) and err_json.get("error"):
                e_obj = err_json["error"]
                err_msg = str(e_obj.get("message") if isinstance(e_obj, dict) else e_obj)
            elif isinstance(err_json, dict) and err_json.get("detail"):
                err_msg = str(err_json["detail"])
        except Exception:
            err_msg = ""

        if resp.status_code in {400, 422} and fmt != preferred_formats[-1]:
            last_err = _asr_http_error(resp.status_code, secrets, err_msg)
            continue

        raise _asr_http_error(resp.status_code, secrets, err_msg)

    raise last_err or TranscriptAsrError("语音转写调用失败")


async def transcribe_audio_chunks(
    chunks: list[AudioChunk],
    asr_cfg: dict[str, Any],
    *,
    on_chunk_progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """并发调用标准 `/audio/transcriptions` 转写全部分片并按时间偏移合并。"""
    if not chunks:
        return {"text": "", "segments": [], "language": "", "usage": {}}

    url = build_asr_transcription_url(
        str(asr_cfg.get("base_url") or ""),
        str(asr_cfg.get("api_path_mode") or "auto"),
    )
    concurrency = max(1, min(4, int(asr_cfg.get("concurrency") or 2)))
    sem = asyncio.Semaphore(concurrency)
    total = len(chunks)
    done_count = 0
    results: list[tuple[int, str, list[dict[str, Any]], str]] = []
    # 记录已探测成功的格式，避免多切片重复触发 400 降级
    negotiated_fmt: list[str] = ["verbose_json", "json", "text"]

    client_kwargs = _http_client_kwargs(
        timeout=float(asr_cfg.get("timeout") or 120.0),
        proxy_mode=str(asr_cfg.get("proxy_mode") or "direct"),
        proxy_url=str(asr_cfg.get("proxy_url") or ""),
        target_url=url,
    )

    async with httpx.AsyncClient(**client_kwargs) as client:
        async def _worker(idx: int, ch: AudioChunk) -> None:
            nonlocal done_count
            async with sem:
                if cancel_event and cancel_event.is_set():
                    raise TranscriptAsrError("任务已取消")
                fmts = list(negotiated_fmt)
                txt, segs, lang, used_fmt = await _transcribe_single_chunk(
                    client,
                    url,
                    ch,
                    asr_cfg,
                    preferred_formats=fmts,
                    cancel_event=cancel_event,
                )
                if used_fmt != negotiated_fmt[0] and used_fmt in negotiated_fmt:
                    negotiated_fmt[:] = negotiated_fmt[negotiated_fmt.index(used_fmt) :]
                results.append((idx, txt, segs, lang))
                done_count += 1
                if on_chunk_progress:
                    try:
                        on_chunk_progress(done_count, total)
                    except Exception:
                        pass

        await asyncio.gather(*(_worker(i, c) for i, c in enumerate(chunks)))

    results.sort(key=lambda item: item[0])
    merged_segments: list[dict[str, Any]] = []
    text_parts: list[str] = []
    detected_lang = ""
    for _, txt, segs, lang in results:
        if lang and not detected_lang:
            detected_lang = lang
        if txt.strip():
            text_parts.append(txt.strip())
        merged_segments.extend(segs)

    raw_text = "\n".join(text_parts).strip()
    return {
        "text": raw_text,
        "segments": merged_segments,
        "language": detected_lang,
        "chunks": total,
    }


# ─────────────────── 多模态视觉 (OCR/图文) 与原生音频提取 ───────────────────

def _extract_multimodal_response_text(provider: str, payload: Any) -> tuple[str, dict[str, int]]:
    if not isinstance(payload, dict):
        raise TranscriptAsrError("多模态模型返回结构无效（非 JSON 对象）")
    if payload.get("error") or payload.get("type") == "error":
        err = payload.get("error")
        msg = err.get("message") if isinstance(err, dict) else str(err or "")
        raise TranscriptAsrError(f"多模态模型返回错误：{str(msg)[:160]}")

    usage_raw = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    in_tok = int(usage_raw.get("prompt_tokens") or usage_raw.get("input_tokens") or 0)
    out_tok = int(usage_raw.get("completion_tokens") or usage_raw.get("output_tokens") or 0)
    usage = {"input_tokens": in_tok, "output_tokens": out_tok}

    if provider == "anthropic":
        blocks = payload.get("content")
        if not isinstance(blocks, list):
            raise TranscriptAsrError("Anthropic 视觉响应缺少 content 数组")
        text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        return text.strip(), usage

    if provider == "openai_responses":
        output = payload.get("output")
        if not isinstance(output, list):
            raise TranscriptAsrError("Responses 视觉响应缺少 output 数组")
        parts: list[str] = []
        for item in output:
            if isinstance(item, dict) and item.get("type") == "message":
                for p in item.get("content") or []:
                    if isinstance(p, dict) and p.get("type") in {"output_text", "text"}:
                        parts.append(str(p.get("text") or ""))
        return "\n".join(parts).strip(), usage

    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise TranscriptAsrError("多模态响应缺少 choices 数组")
    msg = choices[0].get("message") if isinstance(choices[0], dict) else {}
    content = msg.get("content") if isinstance(msg, dict) else ""
    if isinstance(content, list):
        content = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return str(content or "").strip(), usage


_QWEN_AUDIO_MODEL_RE = re.compile(r"qwen[\d.]*[-_.]?(?:omni|audio|asr)", re.IGNORECASE)
_QWEN_OMNI_STREAM_RE = re.compile(r"qwen[\d.]*[-_.]?omni", re.IGNORECASE)
_AUDIO_CAPABLE_MODEL_RE = re.compile(
    r"(?:omni|audio|asr|gemini|voxtral|ultravox|minicpm-o|phi-4-multimodal)",
    re.IGNORECASE,
)
_KNOWN_NON_AUDIO_MODEL_RE = re.compile(
    r"(?:^|/)(?:deepseek-|claude-|glm-|kimi-|moonshot-|doubao-|"
    r"qwen(?:[\d.]+)?-(?:plus|max|turbo|long|coder|vl|instruct)|qvq|"
    r"gpt-4\.1|gpt-4o(?!.*audio)|gpt-3\.5|o1|o3|o4)",
    re.IGNORECASE,
)


def _is_likely_non_audio_model(model: str) -> bool:
    mid = (model or "").strip()
    if not mid:
        return False
    return bool(_KNOWN_NON_AUDIO_MODEL_RE.search(mid) and not _AUDIO_CAPABLE_MODEL_RE.search(mid))


def _uses_dashscope_audio_protocol(url: str, model: str) -> bool:
    host = (urlsplit(url or "").hostname or "").lower()
    return "dashscope" in host or "aliyuncs.com" in host or bool(_QWEN_AUDIO_MODEL_RE.search(model or ""))


def _requires_stream_for_audio(model: str) -> bool:
    return bool(_QWEN_OMNI_STREAM_RE.search(model or ""))


def _extract_upstream_error_detail(resp: httpx.Response, secrets: tuple[str, ...]) -> str:
    detail = ""
    try:
        ej = resp.json()
        if isinstance(ej, dict):
            err_obj = ej.get("error") or ej.get("detail") or ej.get("message") or ""
            detail = str(err_obj.get("message") if isinstance(err_obj, dict) else err_obj)
    except Exception:
        try:
            detail = resp.text[:180]
        except Exception:
            detail = ""
    detail = re.sub(r"\s+", " ", detail).strip()
    return redact(detail[:180], secrets) if detail else ""


async def _post_multimodal_llm(
    route: dict[str, Any],
    *,
    system_prompt: str,
    user_content_blocks: list[dict[str, Any]],
    extra_body: dict[str, Any] | None = None,
    force_stream: bool = False,
) -> tuple[str, dict[str, int]]:
    provider = str(route.get("provider") or "openai_compatible")
    api_key = str(route.get("api_key") or "").strip()
    secrets = (api_key,) if api_key else ()
    model = str(route.get("model") or "").strip()
    max_tokens = int(route.get("max_output_tokens") or 2048)
    output_param = str(route.get("output_token_parameter") or "max_tokens")

    conn = make_llm_connection(route)
    url = inference_url(conn)

    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if api_key:
        if provider == "anthropic":
            headers["x-api-key"] = api_key
        else:
            headers["Authorization"] = f"Bearer {api_key}"

    body: dict[str, Any] = {"model": model, "stream": bool(force_stream)}
    if provider == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        body["system"] = system_prompt
        body["messages"] = [{"role": "user", "content": user_content_blocks}]
        body["max_tokens"] = max_tokens
    elif provider == "openai_responses":
        body["instructions"] = system_prompt
        body["input"] = [{"role": "user", "content": user_content_blocks}]
        body["max_output_tokens"] = max_tokens
        body["store"] = False
    else:
        body["messages"] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content_blocks},
        ]
        body[output_param] = max_tokens
        if extra_body:
            body.update(extra_body)

    p_mode = str(route.get("proxy_mode") or "direct")
    client_kwargs = _http_client_kwargs(
        timeout=max(150.0, float(route.get("timeout") or 150.0)),
        proxy_mode=p_mode,
        proxy_url=str(route.get("proxy_url") or ""),
        target_url=url,
    )
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(url, headers=headers, json=body)
            if resp.status_code == 400:
                retry_body = dict(body)
                changed = False
                err_txt = resp.text[:400].lower()
                if provider == "openai_compatible" and "max_tokens" in retry_body and (
                    "max_completion_tokens" in err_txt or "max_tokens" in err_txt
                ):
                    retry_body["max_completion_tokens"] = retry_body.pop("max_tokens")
                    changed = True
                if provider == "openai_compatible" and "modalities" in retry_body and "modalities" in err_txt:
                    retry_body.pop("modalities", None)
                    changed = True
                if (
                    provider in {"openai_responses", "openai_compatible"}
                    and retry_body.get("stream") is False
                    and ("stream" in err_txt or provider == "openai_responses")
                ):
                    retry_body["stream"] = True
                    changed = True
                if changed:
                    resp = await client.post(url, headers=headers, json=retry_body)
    except httpx.TimeoutException as exc:
        raise TranscriptAsrError(_format_timeout_hint(p_mode, url, "多模态模型")) from exc
    except httpx.HTTPError as exc:
        if p_mode == "direct" and (detect_system_proxy_url() or is_fake_ip_target(url)):
            raise TranscriptAsrError(_format_timeout_hint("direct", url, "多模态模型")) from exc
        raise TranscriptAsrError(f"连接多模态模型失败：{exc.__class__.__name__}") from exc

    if resp.status_code != 200:
        err_detail = _extract_upstream_error_detail(resp, secrets)
        suffix = f"：{err_detail}" if err_detail else ""
        raise TranscriptAsrError(
            redact(f"多模态模型返回 HTTP {resp.status_code}（模型 {model} 可能不支持图片/音频输入{suffix}）", secrets)
        )

    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype or (resp.content and resp.content.lstrip().startswith(b"data:")):
        try:
            decoder, stream = SSEDecoder(), NativeStream(provider)
            for name, data in decoder.feed(resp.content):
                stream.feed(name, data)
                if stream.done:
                    break
            payload = stream.payload()
        except StreamError as exc:
            raise TranscriptAsrError(redact(f"解析多模态流响应失败：{exc}", secrets)) from exc
    else:
        try:
            payload = resp.json()
        except ValueError as exc:
            raise TranscriptAsrError("多模态模型返回了非 JSON 响应，请检查接口地址与协议") from exc

    text, usage = _extract_multimodal_response_text(provider, payload)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    return redact(text, secrets) if api_key else text, usage


async def extract_visual_text_vlm(
    data_uris: list[str],
    *,
    platform: str,
    title: str,
    media_type: str,
    route: dict[str, Any],
) -> tuple[str, dict[str, int]]:
    """调用视觉多模态模型提取图集图片或无声/花字视频关键帧中的文字与核心画面信息。"""
    if not data_uris:
        return "", {"input_tokens": 0, "output_tokens": 0}

    provider = str(route.get("provider") or "openai_compatible")
    pf_label = PLATFORM_LABELS.get(platform, platform or "社媒")
    kind_desc = "多图图文笔记" if media_type == "images" else "视频抽取的关键帧画面"

    system_prompt = (
        "你是专业的社交媒体图文与视频画面文字提取助手。"
        "请准确识别并提取每张画面中的所有可见文字（大字标题、花字字幕、PPT/终端文字、列表要点、关键数据），"
        "并用简洁的一句话补充画面内容。输出要求：使用干净整洁的纯文本分段（如「【画面 1】…」），"
        "不要使用 ### 或 ** 等 Markdown 符号，不要编造画面中不存在的文字。"
    )
    intro_text = (
        f"来源平台：{pf_label}\n"
        f"载体类型：{kind_desc}（共 {len(data_uris)} 张图）\n"
        f"原作品描述参考（仅供辅助纠错，请以画面实际内容为准）：\n<caption_ref>\n{(title or '')[:600]}\n</caption_ref>\n\n"
        "请按顺序输出每张图/关键帧中的完整画面文字与要点："
    )

    blocks: list[dict[str, Any]] = []
    if provider == "anthropic":
        blocks.append({"type": "text", "text": intro_text})
        for uri in data_uris:
            header, _, b64_data = uri.partition(",")
            media_mime = "image/jpeg"
            if "image/png" in header:
                media_mime = "image/png"
            elif "image/webp" in header:
                media_mime = "image/webp"
            blocks.append({
                "type": "image",
                "source": {"type": "base64", "media_type": media_mime, "data": b64_data},
            })
    elif provider == "openai_responses":
        blocks.append({"type": "input_text", "text": intro_text})
        for uri in data_uris:
            blocks.append({"type": "input_image", "image_url": uri})
    else:
        blocks.append({"type": "text", "text": intro_text})
        for uri in data_uris:
            blocks.append({"type": "image_url", "image_url": {"url": uri}})

    return await _post_multimodal_llm(route, system_prompt=system_prompt, user_content_blocks=blocks)


async def transcribe_audio_multimodal(
    chunks: list[AudioChunk],
    *,
    title: str,
    route: dict[str, Any],
    on_chunk_progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """针对支持原生音频输入的多模态兼容模型（如 Gemini / Qwen-Omni / GPT-4o-audio），直接传音频出逐字稿。"""
    if not chunks:
        return {"text": "", "segments": [], "language": "", "usage": {}}
    if str(route.get("provider") or "openai_compatible") != "openai_compatible":
        raise TranscriptAsrError("多模态音频直出模式需使用 OpenAI Chat Completions 兼容协议渠道（如 Gemini / Qwen-Omni）")

    model = str(route.get("model") or "").strip()
    if _is_likely_non_audio_model(model):
        raise TranscriptAsrError(
            f"当前模型「{model}」不支持原生音频输入（多模态音频直出需选用 qwen-omni-turbo / qwen3-omni-flash / gemini-2.5-flash / gpt-4o-audio 等音频多模态模型；或改用硅基流动 SenseVoice / 本地 Whisper / Groq 专业语音转写）"
        )

    conn = make_llm_connection(route)
    url = inference_url(conn)
    use_dashscope = _uses_dashscope_audio_protocol(url, model)
    need_stream = _requires_stream_for_audio(model)
    extra_body = {"modalities": ["text"]} if need_stream else None

    system_prompt = (
        "你是高精度语音逐字转写助手。请严格根据输入音频逐字转写说话人原话，添加正常标点，不要总结、不要删减、不要根据标题臆测内容。"
    )
    merged_texts: list[str] = []
    segments: list[dict[str, Any]] = []
    total_in = 0
    total_out = 0
    total = len(chunks)

    for idx, ch in enumerate(chunks):
        if cancel_event and cancel_event.is_set():
            raise TranscriptAsrError("任务已取消")
        audio_bytes = await asyncio.to_thread(ch.path.read_bytes)
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
        audio_fmt = "wav" if ch.path.suffix.lower() == ".wav" else "mp3"
        audio_payload = (
            f"data:;base64,{b64_audio}" if use_dashscope else b64_audio
        )
        user_blocks = [
            {
                "type": "input_audio",
                "input_audio": {"data": audio_payload, "format": audio_fmt},
            },
            {
                "type": "text",
                "text": (
                    "请逐字转写上面这段音频中的实际人声原话，严禁编造音频里没有的内容。"
                    "若音频中无任何人声，请仅回复「[无人声]」。"
                ),
            },
        ]
        try:
            txt, usage = await _post_multimodal_llm(
                route,
                system_prompt=system_prompt,
                user_content_blocks=user_blocks,
                extra_body=extra_body,
                force_stream=need_stream,
            )
        except TranscriptAsrError as first_exc:
            # 兼容部分第三方代理网关对 data:;base64 前缀与裸 base64 要求不一致的情况
            if "HTTP 400" in str(first_exc) or "HTTP 422" in str(first_exc):
                alt_payload = b64_audio if use_dashscope else f"data:;base64,{b64_audio}"
                alt_blocks = [
                    {
                        "type": "input_audio",
                        "input_audio": {"data": alt_payload, "format": audio_fmt},
                    },
                    user_blocks[1],
                ]
                txt, usage = await _post_multimodal_llm(
                    route,
                    system_prompt=system_prompt,
                    user_content_blocks=alt_blocks,
                    extra_body=extra_body,
                    force_stream=need_stream,
                )
            else:
                raise
        total_in += usage.get("input_tokens", 0)
        total_out += usage.get("output_tokens", 0)
        clean_txt = "" if txt.strip() in {"[无人声]", "无人声"} else txt.strip()
        if clean_txt:
            merged_texts.append(clean_txt)
            segments.extend(
                split_text_into_timed_segments(
                    clean_txt,
                    offset=ch.offset,
                    duration=max(1.0, ch.duration),
                )
            )
        if on_chunk_progress:
            try:
                on_chunk_progress(idx + 1, total)
            except Exception:
                pass

    return {
        "text": "\n".join(merged_texts).strip(),
        "segments": segments,
        "language": "",
        "usage": {"input_tokens": total_in, "output_tokens": total_out},
    }


async def test_multimodal_audio_connection(route: dict[str, Any] | None) -> dict[str, Any]:
    """用 0.5 秒静音 WAV 真实探测所选多模态模型是否支持原生音频输入（兼容百炼 Qwen-Omni / Gemini / GPT-4o-audio）。"""
    if not route:
        raise TranscriptAsrError("多模态音频直出需先配置可用的 AI 模型渠道")
    if str(route.get("provider") or "openai_compatible") != "openai_compatible":
        raise TranscriptAsrError("多模态音频直出模式仅支持 OpenAI Chat Completions 兼容协议渠道（如阿里云百炼 Qwen-Omni / Gemini）")

    model = str(route.get("model") or "").strip()
    if not model:
        raise TranscriptAsrError("请先选择或填写支持音频输入的多模态模型名称（如 qwen-omni-turbo / gemini-2.5-flash）")
    if _is_likely_non_audio_model(model):
        raise TranscriptAsrError(
            f"当前模型「{model}」不支持原生音频输入：阿里云百炼请换用 qwen-omni-turbo / qwen3-omni-flash，"
            "或改用硅基流动 SenseVoice / 本地 Whisper / Groq 专业语音转写"
        )

    conn = make_llm_connection(route)
    url = inference_url(conn)
    use_dashscope = _uses_dashscope_audio_protocol(url, model)
    need_stream = _requires_stream_for_audio(model)
    extra_body = {"modalities": ["text"]} if need_stream else None

    wav_bytes = _make_silent_wav_bytes(0.5)
    b64_audio = base64.b64encode(wav_bytes).decode("ascii")
    audio_payload = f"data:;base64,{b64_audio}" if use_dashscope else b64_audio
    user_blocks = [
        {
            "type": "input_audio",
            "input_audio": {"data": audio_payload, "format": "wav"},
        },
        {
            "type": "text",
            "text": "这是一段用于连通性测试的静音音频，如已收到音频请仅回复「[无人声]」。",
        },
    ]

    t0 = time.monotonic()
    probe_route = {**route, "timeout": min(35.0, float(route.get("timeout") or 35.0)), "max_output_tokens": 64}
    try:
        await _post_multimodal_llm(
            probe_route,
            system_prompt="你是语音转写连通性探针，收到静音音频后仅简短回复「[无人声]」。",
            user_content_blocks=user_blocks,
            extra_body=extra_body,
            force_stream=need_stream,
        )
    except TranscriptAsrError as first_exc:
        if "HTTP 400" in str(first_exc) or "HTTP 422" in str(first_exc):
            alt_payload = b64_audio if use_dashscope else f"data:;base64,{b64_audio}"
            alt_blocks = [
                {"type": "input_audio", "input_audio": {"data": alt_payload, "format": "wav"}},
                user_blocks[1],
            ]
            await _post_multimodal_llm(
                probe_route,
                system_prompt="你是语音转写连通性探针，收到静音音频后仅简短回复「[无人声]」。",
                user_content_blocks=alt_blocks,
                extra_body=extra_body,
                force_stream=need_stream,
            )
        else:
            raise

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    host = urlsplit(url).hostname or ""
    stream_tag = " · 流式" if need_stream else ""
    return {
        "ok": True,
        "elapsed_ms": elapsed_ms,
        "model": model,
        "host": host,
        "detail": f"多模态音频直出实测通过（{host} · {model}{stream_tag} · {elapsed_ms}ms）",
    }


# ─────────────────── ASR 接口连通性极速探测 ───────────────────

def _make_silent_wav_bytes(duration_sec: float = 0.6, sample_rate: int = 16000) -> bytes:
    frames = int(duration_sec * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


async def test_asr_connection(asr_cfg: dict[str, Any]) -> dict[str, Any]:
    """用内存合成的 0.6 秒轻量静音 WAV 实测 `/audio/transcriptions` 连通性、鉴权与模型名。"""
    mode = str(asr_cfg.get("mode") or "openai_whisper")
    if mode == "subtitle_only":
        return {"ok": True, "elapsed_ms": 0, "detail": "当前为「仅原生字幕/画面文字」模式，无需连接外部 ASR 服务"}
    if mode == "multimodal_audio":
        return {"ok": True, "elapsed_ms": 0, "detail": "当前为「多模态音频直出」模式，将复用下方 AI 解析渠道处理小体积音频"}

    url = build_asr_transcription_url(
        str(asr_cfg.get("base_url") or ""),
        str(asr_cfg.get("api_path_mode") or "auto"),
    )
    model = str(asr_cfg.get("model") or "").strip()
    if not model:
        raise TranscriptAsrError("请先填写 ASR 语音模型名称")

    api_key = str(asr_cfg.get("api_key") or "").strip()
    secrets = (api_key,) if api_key else ()
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    wav_bytes = _make_silent_wav_bytes()
    p_mode = str(asr_cfg.get("proxy_mode") or "direct")
    client_kwargs = _http_client_kwargs(
        timeout=min(30.0, float(asr_cfg.get("timeout") or 30.0)),
        proxy_mode=p_mode,
        proxy_url=str(asr_cfg.get("proxy_url") or ""),
        target_url=url,
        connect_timeout=8.0,
    )

    t0 = time.monotonic()
    last_err: Exception | None = None
    async with httpx.AsyncClient(**client_kwargs) as client:
        for fmt in ("verbose_json", "json", "text"):
            try:
                resp = await client.post(
                    url,
                    headers=headers,
                    data={"model": model, "response_format": fmt},
                    files={"file": ("probe.wav", wav_bytes, "audio/wav")},
                )
            except httpx.TimeoutException as exc:
                raise TranscriptAsrError(_format_timeout_hint(p_mode, url, "语音转写接口")) from exc
            except httpx.HTTPError as exc:
                if p_mode == "direct" and (detect_system_proxy_url() or is_fake_ip_target(url)):
                    raise TranscriptAsrError(_format_timeout_hint(p_mode, url, "语音转写接口")) from exc
                raise TranscriptAsrError(f"无法连接语音转写服务：{exc.__class__.__name__}") from exc

            if resp.status_code == 200:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                host = urlsplit(url).hostname or ""
                return {
                    "ok": True,
                    "elapsed_ms": elapsed_ms,
                    "model": model,
                    "host": host,
                    "response_format": fmt,
                    "detail": f"ASR 接口连通正常（{host} · {model} · 格式 {fmt} · {elapsed_ms}ms）",
                }
            if resp.status_code in {400, 422} and fmt != "text":
                last_err = _asr_http_error(resp.status_code, secrets)
                continue
            err_hint = ""
            try:
                ej = resp.json()
                if isinstance(ej, dict):
                    e_obj = ej.get("error") or ej.get("detail") or ""
                    err_hint = str(e_obj.get("message") if isinstance(e_obj, dict) else e_obj)
            except Exception:
                err_hint = ""
            raise _asr_http_error(resp.status_code, secrets, err_hint)

    raise last_err or TranscriptAsrError("语音转写接口测试未通过")
