"""可插拔多渠道语音合成适配器（TTSAdapter）与单句内容寻址 SHA-256 缓存引擎。

支持渠道：
1. `siliconflow`：硅基流动语音合成（兼容 `/v1/audio/speech`）
2. `openai_compatible`：OpenAI `tts-1` / `gpt-4o-mini-tts` 及各类标准聚合网关
3. `minimax`：海螺 MiniMax `speech-01-turbo` / `speech-02-hd`（原生 `/t2a_v2` hex/base64 解码）
4. `volcengine`：火山引擎豆包语音合成（原生 OpenSpeech `/api/v1/tts` 及兼容网关）
5. `elevenlabs`：ElevenLabs 多语种出海配音（`/v1/text-to-speech/{voice_id}`）
6. `local_sidecar`：本机离线 `127.0.0.1` 语音合成服务（兼容 `/v1/audio/speech` 与本地 `/tts` 接口）
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Any
from urllib.parse import urlencode, urlsplit
import uuid
import wave

import httpx

from app.agent.privacy import redact
from app.progress_hub import run_in_io_pool, run_in_media_pool
from app.transcript.config import (
    detect_system_proxy_url,
    is_fake_ip_target,
    is_loopback_target,
    resolve_httpx_proxy_kwargs,
)

from .compilers.base import SynthesizedVoiceClip
from .config import get_remix_settings, resolve_runtime_tts
from .probe import ffmpeg_creation_kwargs, probe_video_info, require_ffmpeg

_COSYVOICE_BUILTIN_SPEAKERS = frozenset({
    "alex", "anna", "bella", "benjamin", "charles", "claire", "david", "diana",
})


class TtsSynthesisError(RuntimeError):
    """脱敏后的语音合成错误。"""


def _normalize_text_for_tts(text: str) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", (text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _build_siliconflow_v1_root(base_url: str) -> str:
    raw = (base_url or "https://api.siliconflow.cn/v1").strip().rstrip("/")
    raw = re.sub(
        r"/(?:audio/(?:speech|transcriptions|voice(?:/(?:list|deletions))?)|uploads/audio/voices?)$",
        "",
        raw,
        flags=re.IGNORECASE,
    ).rstrip("/")
    path_part = urlsplit(raw).path.rstrip("/")
    if re.search(r"/v\d+$", path_part, re.IGNORECASE):
        return raw
    return f"{raw}/v1"


def _build_openai_speech_url(base_url: str, api_path_mode: str = "auto") -> str:
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        raise TtsSynthesisError("TTS 接口地址为空，请先在「配音/引擎配置」中填写有效地址")
    low = raw.lower()
    if low.endswith("/audio/speech"):
        return raw
    mode = (api_path_mode or "auto").strip().lower()
    if mode == "none":
        return f"{raw}/audio/speech"
    if mode == "v1":
        if low.endswith("/v1"):
            return f"{raw}/audio/speech"
        return f"{raw}/v1/audio/speech"
    # auto 模式：若末尾已带版本号段（如 /v1、/v2、/v3、/api/v1），直接追加 /audio/speech
    path_part = urlsplit(raw).path.rstrip("/")
    if re.search(r"/v\d+$", path_part, re.IGNORECASE):
        return f"{raw}/audio/speech"
    return f"{raw}/v1/audio/speech"


def _normalize_voice_id(provider: str, model: str, voice: str, default_voice: str) -> str:
    eff = (voice or default_voice or "").strip()
    prov = (provider or "openai_compatible").strip().lower()
    mdl = (model or "").strip()

    if prov == "siliconflow":
        if not eff:
            return f"{mdl}:alex" if "cosyvoice" in mdl.lower() else "FunAudioLLM/CosyVoice2-0.5B:alex"
        if ":" not in eff and "cosyvoice" in mdl.lower() and eff.lower() in _COSYVOICE_BUILTIN_SPEAKERS:
            return f"{mdl}:{eff.lower()}"
        return eff

    if prov == "minimax":
        if not eff or ":" in eff or eff in {"nova", "alloy"}:
            return "male-qn-qingse"
        return eff

    if prov == "volcengine":
        if not eff or ":" in eff or eff in {"nova", "alloy"}:
            return "BV700_V2_streaming"
        return eff

    if prov == "elevenlabs":
        if not eff or ":" in eff:
            return "21m00Tcm4TlvDq8ikWAM"  # Rachel
        return eff

    if prov == "local_sidecar":
        return eff or "default"

    return eff or "nova"


def _compute_tts_cache_key(
    *,
    provider: str,
    base_url: str,
    model: str,
    voice: str,
    speed: float,
    language: str,
    text: str,
) -> str:
    payload = json.dumps(
        {
            "v": 1,
            "provider": provider.strip().lower(),
            "base": base_url.strip().rstrip("/").lower(),
            "model": model.strip(),
            "voice": voice.strip(),
            "speed": round(float(speed), 2),
            "lang": (language or "zh").strip().lower(),
            "text": text,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _read_wav_duration_fast(wav_path: Path) -> float:
    """使用标准库 wave 毫秒级精确读取本地 PCM WAV 时长，无需派生子进程。"""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0 and frames > 0:
                return max(0.2, frames / float(rate))
    except Exception:
        pass
    info = probe_video_info(wav_path)
    return max(0.2, float(info.get("duration") or 0.5))


def _transcode_bytes_to_cached_wav(raw_audio: bytes, dest_wav: Path, *, suffix_hint: str = ".mp3") -> float:
    """将上游返回的任意压缩音频字节流原子转码为标准 48kHz 16-bit PCM WAV 并测量精确时长。"""
    if not raw_audio or len(raw_audio) < 64:
        raise TtsSynthesisError("语音合成服务返回的音频数据为空或损坏")

    exe = require_ffmpeg()
    dest_wav.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="ch-tts-norm-") as tmp_str:
        tmp_dir = Path(tmp_str)
        in_file = tmp_dir / f"raw_in{suffix_hint}"
        in_file.write_bytes(raw_audio)
        tmp_out = dest_wav.parent / f".tmp_{uuid.uuid4().hex[:10]}.wav"
        try:
            cmd = [
                exe,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(in_file),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "48000",
                "-c:a",
                "pcm_s16le",
                str(tmp_out),
            ]
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=35.0,
                **ffmpeg_creation_kwargs(),
            )
            if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size < 256:
                err_msg = (proc.stderr or b"").decode("utf-8", errors="ignore").strip()[:200]
                raise TtsSynthesisError(f"解码上游语音音频流失败：{err_msg or '未知音频格式'}")
            os.replace(str(tmp_out), str(dest_wav))
        finally:
            tmp_out.unlink(missing_ok=True)

    return _read_wav_duration_fast(dest_wav)


def _decode_json_audio_field(raw_val: Any) -> bytes:
    """兼容上游 JSON 响应中的 hex 编码（MiniMax）或 Base64 编码（火山/自定义网关）音频字段。"""
    if not isinstance(raw_val, str) or not raw_val.strip():
        return b""
    s = raw_val.strip()
    if s.startswith("data:audio/") and "," in s:
        s = s.split(",", 1)[1].strip()
    # MiniMax t2a_v2 默认返回纯十六进制编码音频流
    if len(s) >= 128 and len(s) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", s[:128]):
        try:
            return bytes.fromhex(s)
        except ValueError:
            pass
    try:
        return base64.b64decode(s)
    except Exception:
        return b""


def _raise_http_network_error(exc: Exception, *, target_url: str, proxy_mode: str, secrets: tuple[str, ...]) -> None:
    if isinstance(exc, httpx.TimeoutException):
        if proxy_mode == "direct" and not is_loopback_target(target_url) and (
            detect_system_proxy_url() or is_fake_ip_target(target_url)
        ):
            sys_p = detect_system_proxy_url()
            p_hint = f"（检测到系统代理 {sys_p}）" if sys_p else ""
            raise TtsSynthesisError(
                f"TTS 配音请求直连超时{p_hint}：若使用境外服务或开启了全局代理/Fake-IP，请在配置中将网络切换为「跟随系统代理」"
            ) from exc
        raise TtsSynthesisError("TTS 配音合成请求超时，请检查网络连接或服务商负载") from exc

    if is_loopback_target(target_url):
        raise TtsSynthesisError(
            f"无法连接本机离线语音服务（{target_url}），请确认本地语音合成服务已启动并监听对应端口"
        ) from exc

    if proxy_mode == "direct" and (detect_system_proxy_url() or is_fake_ip_target(target_url)):
        raise TtsSynthesisError(
            "连接 TTS 服务失败：检测到本机开启了系统代理，请尝试切换为「跟随系统代理」后重试"
        ) from exc
    raise TtsSynthesisError(redact(f"连接 TTS 语音服务失败：{exc.__class__.__name__}", secrets)) from exc


def _raise_upstream_status_error(
    resp: httpx.Response,
    *,
    secrets: tuple[str, ...],
    operation: str = "tts",
) -> None:
    code = resp.status_code
    snippet = ""
    try:
        j = resp.json()
        if isinstance(j, dict):
            err = j.get("error") or j.get("message") or j.get("msg") or j.get("base_resp")
            if isinstance(err, dict):
                snippet = str(err.get("message") or err.get("status_msg") or "")[:160]
            elif err:
                snippet = str(err)[:160]
    except Exception:
        snippet = (resp.text or "").strip()[:140]
    snippet = redact(snippet, secrets)
    detail_suffix = f"（{snippet}）" if snippet and "<html" not in snippet.lower() else ""

    if operation == "voice_enroll":
        if code == 400:
            raise TtsSynthesisError(
                f"音色样本参数校验未通过（HTTP 400）：请检查样本音频（建议 3~15 秒清晰人声）及朗读文字{detail_suffix}"
            )
        if code == 401:
            raise TtsSynthesisError(f"音色复刻鉴权失败（HTTP 401），请核对 API Key 是否正确{detail_suffix}")
        if code == 403:
            raise TtsSynthesisError(
                f"音色复刻请求被拒绝（HTTP 403）：请确认硅基流动账号已完成实名认证，并检查模型权限或账户余额{detail_suffix}"
            )
        if code == 404:
            raise TtsSynthesisError(
                f"音色复刻上传接口不存在（HTTP 404）：请确认所选服务商支持 /v1/uploads/audio/voice 自定义音色上传（如硅基流动 api.siliconflow.cn/v1）{detail_suffix}"
            )
        if code == 429:
            raise TtsSynthesisError(f"音色复刻触发并发限流或额度不足（HTTP 429）{detail_suffix}")
        raise TtsSynthesisError(f"云端音色复刻服务返回异常 HTTP {code}{detail_suffix}")

    if code == 401:
        raise TtsSynthesisError(f"TTS 鉴权失败（HTTP 401），请核对 API Key / Token 是否正确{detail_suffix}")
    if code == 403:
        raise TtsSynthesisError(f"TTS 请求被拒绝（HTTP 403），请检查模型权限或账户余额{detail_suffix}")
    if code == 404:
        raise TtsSynthesisError(
            f"TTS 接口路径不存在（HTTP 404）：所选渠道可能仅支持文字对话而不支持语音合成，建议切换为硅基流动 CosyVoice2 或「免配音原声重制」{detail_suffix}"
        )
    if code == 429:
        raise TtsSynthesisError(f"TTS 触发并发限流或额度不足（HTTP 429）{detail_suffix}")
    raise TtsSynthesisError(f"TTS 语音服务返回异常 HTTP {code}{detail_suffix}")


async def _request_openai_or_siliconflow(
    client: httpx.AsyncClient,
    *,
    rt: dict[str, Any],
    text: str,
    voice: str,
    speed: float,
    secrets: tuple[str, ...],
) -> tuple[bytes, str]:
    url = _build_openai_speech_url(str(rt.get("base_url") or ""), str(rt.get("api_path_mode") or "auto"))
    api_key = str(rt.get("api_key") or "").strip()
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    model = str(rt.get("model") or "tts-1").strip()
    clamped_speed = round(max(0.5, min(2.0, float(speed))), 2)
    payload: dict[str, Any] = {
        "model": model,
        "input": text,
        "voice": voice,
        "speed": clamped_speed,
        "response_format": "mp3",
    }

    resp = await client.post(url, headers=headers, json=payload)
    # 本机 Sidecar 兼容回退：若本地语音服务未开启 /v1/audio/speech，自动切换原生 /tts 接口并附带声纹样本参数
    if (resp.status_code == 404 or voice.startswith("local_ref:")) and str(rt.get("provider") or "") == "local_sidecar":
        parsed = urlsplit(str(rt.get("base_url") or "http://127.0.0.1:9880"))
        origin = f"{parsed.scheme}://{parsed.netloc}"
        query_params: dict[str, Any] = {
            "text": text,
            "text_lang": "zh",
            "media_type": "wav",
            "speed_factor": clamped_speed,
        }
        if voice.startswith("local_ref:"):
            ref_id = voice.split(":", 1)[1].strip()
            cfg_local = get_remix_settings()
            matched_v = next((v for v in cfg_local.custom_voices if v.id == ref_id), None)
            if matched_v and matched_v.ref_audio_path and Path(matched_v.ref_audio_path).is_file():
                query_params["ref_audio_path"] = str(Path(matched_v.ref_audio_path).resolve())
                query_params["refer_wav_path"] = str(Path(matched_v.ref_audio_path).resolve())
                if matched_v.prompt_text:
                    query_params["prompt_text"] = matched_v.prompt_text
                    query_params["prompt_lang"] = "zh"
        resp = await client.get(f"{origin}/tts?{urlencode(query_params)}")
        if resp.status_code == 404:
            resp = await client.get(f"{origin}/?{urlencode({'text': text, 'text_language': 'zh'})}")

    if resp.status_code != 200:
        _raise_upstream_status_error(resp, secrets=secrets)

    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/html" in ctype:
        raise TtsSynthesisError("TTS 接口返回了 HTML 网页，请检查接口地址是否正确")
    if "application/json" in ctype:
        data = resp.json()
        if isinstance(data, dict):
            raw_b = _decode_json_audio_field(
                data.get("audio") or data.get("data") or (data.get("data") or {}).get("audio")
                if isinstance(data.get("data"), dict)
                else data.get("audio") or data.get("data")
            )
            if raw_b:
                return raw_b, ".mp3"
            err_m = str(data.get("error") or data.get("message") or "未包含音频流")[:140]
            raise TtsSynthesisError(redact(f"TTS 服务未返回有效音频：{err_m}", secrets))
    ext = ".wav" if "wav" in ctype else ".mp3"
    return resp.content, ext


async def _request_minimax(
    client: httpx.AsyncClient,
    *,
    rt: dict[str, Any],
    text: str,
    voice: str,
    speed: float,
    secrets: tuple[str, ...],
) -> tuple[bytes, str]:
    base = str(rt.get("base_url") or "https://api.minimax.chat/v1").strip().rstrip("/")
    if base.lower().endswith("/audio/speech"):
        return await _request_openai_or_siliconflow(
            client, rt=rt, text=text, voice=voice, speed=speed, secrets=secrets
        )

    url = base if base.lower().endswith("/t2a_v2") else (
        f"{base}/t2a_v2" if re.search(r"/v\d+$", base, re.IGNORECASE) else f"{base}/v1/t2a_v2"
    )
    group_id = str(rt.get("app_id") or "").strip()
    if group_id and "GroupId=" not in url:
        url = f"{url}?{urlencode({'GroupId': group_id})}"

    api_key = str(rt.get("api_key") or "").strip()
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "model": str(rt.get("model") or "speech-01-turbo").strip(),
        "text": text,
        "stream": False,
        "voice_setting": {
            "voice_id": voice or "male-qn-qingse",
            "speed": round(max(0.5, min(2.0, float(speed))), 2),
            "vol": 1.0,
            "pitch": 0,
        },
        "audio_setting": {
            "sample_rate": 32000,
            "bitrate": 128000,
            "format": "mp3",
            "channel": 1,
        },
    }
    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code != 200:
        _raise_upstream_status_error(resp, secrets=secrets)

    ctype = (resp.headers.get("content-type") or "").lower()
    if "audio/" in ctype:
        return resp.content, ".mp3"

    body = resp.json()
    base_resp = body.get("base_resp") if isinstance(body, dict) else None
    if isinstance(base_resp, dict) and int(base_resp.get("status_code") or 0) != 0:
        msg = redact(str(base_resp.get("status_msg") or "MiniMax 返回错误")[:160], secrets)
        raise TtsSynthesisError(f"MiniMax 语音合成失败：{msg}")

    data_obj = body.get("data") if isinstance(body, dict) else None
    audio_str = data_obj.get("audio") if isinstance(data_obj, dict) else None
    audio_bytes = _decode_json_audio_field(audio_str)
    if not audio_bytes:
        raise TtsSynthesisError("MiniMax 响应未包含有效音频数据，请核对 GroupID、模型与音色 ID")
    return audio_bytes, ".mp3"


async def _request_volcengine(
    client: httpx.AsyncClient,
    *,
    rt: dict[str, Any],
    text: str,
    voice: str,
    speed: float,
    secrets: tuple[str, ...],
) -> tuple[bytes, str]:
    base = str(rt.get("base_url") or "https://openspeech.bytedance.com/api/v1/tts").strip().rstrip("/")
    # 若用户填入的是火山方舟 / OpenAI 兼容网关而非 openspeech，自动走标准 /audio/speech
    if "openspeech" not in base.lower() and not base.lower().endswith("/tts"):
        return await _request_openai_or_siliconflow(
            client, rt=rt, text=text, voice=voice, speed=speed, secrets=secrets
        )

    url = base if base.lower().endswith("/tts") else f"{base}/api/v1/tts"
    app_id = str(rt.get("app_id") or "").strip()
    token = str(rt.get("api_key") or "").strip()
    if not app_id:
        raise TtsSynthesisError("火山引擎豆包语音需要填写「火山 AppID」与「Access Token」")
    cluster = str(rt.get("model") or "volcano_tts").strip() or "volcano_tts"

    # 火山引擎 OpenSpeech V1 HTTP 鉴权固定格式为 Bearer;{token}（分号分隔）
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer;{token}",
    }
    payload = {
        "app": {
            "appid": app_id,
            "token": token,
            "cluster": cluster,
        },
        "user": {"uid": "creatorhub_remix"},
        "audio": {
            "voice_type": voice or "BV700_V2_streaming",
            "encoding": "mp3",
            "speed_ratio": round(max(0.5, min(2.0, float(speed))), 2),
        },
        "request": {
            "reqid": str(uuid.uuid4()),
            "text": text,
            "text_type": "plain",
            "operation": "query",
        },
    }
    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code != 200:
        _raise_upstream_status_error(resp, secrets=secrets)

    body = resp.json()
    code = int(body.get("code") or 0) if isinstance(body, dict) else 0
    if code != 3000:
        msg = redact(str(body.get("message") or f"code={code}")[:160], secrets)
        raise TtsSynthesisError(f"火山豆包语音合成未通过：{msg}")

    audio_bytes = _decode_json_audio_field(body.get("data"))
    if not audio_bytes:
        raise TtsSynthesisError("火山豆包语音响应缺少音频数据")
    return audio_bytes, ".mp3"


async def _request_elevenlabs(
    client: httpx.AsyncClient,
    *,
    rt: dict[str, Any],
    text: str,
    voice: str,
    speed: float,
    secrets: tuple[str, ...],
) -> tuple[bytes, str]:
    base = str(rt.get("base_url") or "https://api.elevenlabs.io/v1").strip().rstrip("/")
    voice_id = voice or "21m00Tcm4TlvDq8ikWAM"
    if "/text-to-speech/" in base:
        url = base
    elif base.lower().endswith("/v1"):
        url = f"{base}/text-to-speech/{voice_id}"
    else:
        url = f"{base}/v1/text-to-speech/{voice_id}"

    api_key = str(rt.get("api_key") or "").strip()
    headers = {
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
        "xi-api-key": api_key,
    }
    payload = {
        "text": text,
        "model_id": str(rt.get("model") or "eleven_multilingual_v2").strip() or "eleven_multilingual_v2",
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
            "speed": round(max(0.7, min(1.2, float(speed))), 2),
        },
    }
    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code != 200:
        _raise_upstream_status_error(resp, secrets=secrets)
    return resp.content, ".mp3"


async def synthesize_scene_narration(
    *,
    text: str,
    voice: str = "",
    speed: float = 1.0,
    language: str = "zh",
    scene_id: str = "",
    runtime_override: dict[str, Any] | None = None,
    use_cache: bool = True,
) -> SynthesizedVoiceClip:
    """合成单段分镜口播语音，命中本地 SHA-256 缓存时 0 毫秒零成本直接复用。"""
    norm_txt = _normalize_text_for_tts(text)
    if not norm_txt:
        raise TtsSynthesisError("配音台词不能为空")

    rt = runtime_override if runtime_override is not None else resolve_runtime_tts()
    provider = str(rt.get("provider") or "siliconflow").strip().lower()
    base_url = str(rt.get("base_url") or "").strip()
    api_key = str(rt.get("api_key") or "").strip()
    model = str(rt.get("model") or "tts-1").strip()
    eff_speed = max(0.6, min(1.8, float(speed if speed else (rt.get("speed") or 1.0))))
    eff_voice = _normalize_voice_id(provider, model, voice, str(rt.get("default_voice") or ""))

    if not base_url:
        raise TtsSynthesisError("尚未填写 TTS 接口地址，请点击顶部「配音/引擎配置」完成设置")
    if provider != "local_sidecar" and not is_loopback_target(base_url) and not api_key:
        raise TtsSynthesisError("尚未配置 TTS API Key，请先在「配音/引擎配置」中填入密钥，或切换为「保留原声」")

    cfg = get_remix_settings()
    tts_cache_dir = Path(cfg.cache_dir).expanduser().resolve() / "tts"
    cache_key = _compute_tts_cache_key(
        provider=provider,
        base_url=base_url,
        model=model,
        voice=eff_voice,
        speed=eff_speed,
        language=language,
        text=norm_txt,
    )
    cached_wav = tts_cache_dir / f"{cache_key}.wav"

    if use_cache and cached_wav.is_file() and cached_wav.stat().st_size > 256:
        dur = await run_in_io_pool(_read_wav_duration_fast, cached_wav)
        return SynthesizedVoiceClip(
            scene_id=scene_id,
            audio_path=cached_wav,
            duration_sec=round(dur, 3),
            cached=True,
            chars=len(norm_txt),
        )

    secrets = tuple(s for s in (api_key,) if s)
    proxy_mode = str(rt.get("proxy_mode") or "direct").strip().lower()
    proxy_url = str(rt.get("proxy_url") or "").strip()
    timeout_sec = max(12.0, min(120.0, float(rt.get("timeout") or 45.0)))

    client_kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(timeout=timeout_sec, connect=12.0),
        "follow_redirects": False,
        **resolve_httpx_proxy_kwargs(proxy_mode=proxy_mode, proxy_url=proxy_url, target_url=base_url),
    }

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            if provider == "minimax":
                audio_bytes, ext_hint = await _request_minimax(
                    client, rt=rt, text=norm_txt, voice=eff_voice, speed=eff_speed, secrets=secrets
                )
            elif provider == "volcengine":
                audio_bytes, ext_hint = await _request_volcengine(
                    client, rt=rt, text=norm_txt, voice=eff_voice, speed=eff_speed, secrets=secrets
                )
            elif provider == "elevenlabs":
                audio_bytes, ext_hint = await _request_elevenlabs(
                    client, rt=rt, text=norm_txt, voice=eff_voice, speed=eff_speed, secrets=secrets
                )
            else:
                audio_bytes, ext_hint = await _request_openai_or_siliconflow(
                    client, rt=rt, text=norm_txt, voice=eff_voice, speed=eff_speed, secrets=secrets
                )
    except TtsSynthesisError:
        raise
    except Exception as exc:
        _raise_http_network_error(exc, target_url=base_url, proxy_mode=proxy_mode, secrets=secrets)
        raise  # unreachable

    dur = await run_in_media_pool(
        _transcode_bytes_to_cached_wav,
        audio_bytes,
        cached_wav,
        suffix_hint=ext_hint,
    )
    return SynthesizedVoiceClip(
        scene_id=scene_id,
        audio_path=cached_wav,
        duration_sec=round(dur, 3),
        cached=False,
        chars=len(norm_txt),
    )


def audio_file_to_data_uri(path: Path) -> str:
    """将本地合成好的短音频编码为浏览器可直接播放的 Data URI。"""
    raw = path.read_bytes()
    mime = "audio/wav" if path.suffix.lower() == ".wav" else "audio/mpeg"
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


async def test_tts_connection(
    tts_rt: dict[str, Any],
    *,
    sample_text: str = "",
    voice_override: str = "",
    speed_override: float | None = None,
) -> dict[str, Any]:
    """验证 TTS 渠道连通性并返回可直接在弹窗内试听的音频 Data URI。"""
    if not tts_rt.get("enabled", True):
        return {
            "ok": True,
            "detail": "当前处于免配音原声重制模式，无需调用 TTS 接口即可渲染成片",
        }
    text = (sample_text or "你好，CreatorHub 视频二创配音通道已就绪，现在可以一键生成多平台高清成片。").strip()
    t0 = time.monotonic()
    try:
        probe_rt = dict(tts_rt)
        probe_rt["timeout"] = min(25.0, float(tts_rt.get("timeout") or 25.0))
        clip = await synthesize_scene_narration(
            text=text,
            voice=voice_override or str(tts_rt.get("default_voice") or ""),
            speed=float(speed_override if speed_override is not None else (tts_rt.get("speed") or 1.0)),
            runtime_override=probe_rt,
            use_cache=False,
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        uri = await run_in_io_pool(audio_file_to_data_uri, clip.audio_path)
        return {
            "ok": True,
            "provider": tts_rt.get("provider") or "",
            "model": tts_rt.get("model") or "",
            "voice": voice_override or tts_rt.get("default_voice") or "",
            "duration_sec": round(clip.duration_sec, 2),
            "elapsed_ms": elapsed_ms,
            "audio_data_uri": uri,
            "detail": (
                f"配音合成成功（{tts_rt.get('provider_label') or tts_rt.get('provider')} · "
                f"音频时长 {clip.duration_sec:.1f}s · 耗时 {elapsed_ms}ms）"
            ),
        }
    except TtsSynthesisError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        secrets = (str(tts_rt.get("api_key") or ""),) if tts_rt.get("api_key") else ()
        return {"ok": False, "error": redact(str(exc) or exc.__class__.__name__, secrets)}


def _prepare_reference_voice_wav(raw_audio: bytes, dest_wav: Path, *, suffix_hint: str = ".wav") -> float:
    """将用户上传的人声干声样本清洗转码为 24kHz 单声道标准 WAV 并校验时长（1.5s ~ 30s）。"""
    if not raw_audio or len(raw_audio) < 256:
        raise TtsSynthesisError("人声样本文件为空或损坏")
    exe = require_ffmpeg()
    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ch-voice-ref-") as tmp_str:
        in_file = Path(tmp_str) / f"sample{suffix_hint}"
        in_file.write_bytes(raw_audio)
        tmp_out = dest_wav.parent / f".tmp_ref_{uuid.uuid4().hex[:8]}.wav"
        try:
            cmd = [
                exe,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(in_file),
                "-vn",
                "-t",
                "28",
                "-ac",
                "1",
                "-ar",
                "24000",
                "-c:a",
                "pcm_s16le",
                str(tmp_out),
            ]
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30.0,
                **ffmpeg_creation_kwargs(),
            )
            if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size < 1024:
                raise TtsSynthesisError("无法解析上传的音频样本，请上传清晰的 MP3 / WAV / M4A 干声小样")
            os.replace(str(tmp_out), str(dest_wav))
        finally:
            tmp_out.unlink(missing_ok=True)

    dur = _read_wav_duration_fast(dest_wav)
    if dur < 1.5:
        dest_wav.unlink(missing_ok=True)
        raise TtsSynthesisError(f"人声样本过短（仅 {dur:.1f}s），请提供 3 ~ 15 秒清晰单人干声小样")
    return dur


async def enroll_custom_voice_sample(
    *,
    raw_audio: bytes,
    filename: str,
    custom_name: str,
    prompt_text: str = "",
    tts_rt: dict[str, Any] | None = None,
    output_dir: str | None = None,
) -> dict[str, Any]:
    """注册自定义人声样本音色（支持云端自定义音色上传接口与本地离线声纹样本绑定）。"""
    clean_label = re.sub(r"[^\w\u4e00-\u9fff -]", "", (custom_name or "").strip())[:48] or "自定义复刻音色"
    voice_id = f"vc_{uuid.uuid4().hex[:8]}"
    base_slug = re.sub(r"[^a-zA-Z0-9_-]", "", clean_label)[:18] or f"voice{int(time.time()) % 100000}"
    if not re.match(r"^[a-zA-Z]", base_slug):
        base_slug = f"cv_{base_slug}"
    slug = f"{base_slug[:19]}_{voice_id[-4:]}"

    cfg = get_remix_settings()
    rt = tts_rt if tts_rt is not None else resolve_runtime_tts(cfg=cfg)
    provider = str(rt.get("provider") or "siliconflow").strip().lower()
    base_url = str(rt.get("base_url") or "").strip().rstrip("/")
    api_key = str(rt.get("api_key") or "").strip()
    model = str(rt.get("model") or "FunAudioLLM/CosyVoice2-0.5B").strip()
    sample_transcript = (prompt_text or "").strip()[:360] or "这是一段用于声纹特征提取与语音合成校准的人声干声样本。"

    is_siliconflow = (provider == "siliconflow") or ("siliconflow" in base_url.lower())
    is_local = (provider == "local_sidecar") or is_loopback_target(base_url)

    # 先校验渠道能力与密钥，避免无效请求先行转码并残留本地孤儿音频文件
    if not is_siliconflow and not is_local:
        prov_name = str(rt.get("provider_label") or provider or "当前渠道")
        raise TtsSynthesisError(
            f"「{prov_name}」暂不支持零样本人声复刻上传，请先切换为「硅基流动 CosyVoice2」「复用『文案提取』硅基流动密钥」或「本机离线语音服务」"
        )
    if is_siliconflow and not api_key:
        raise TtsSynthesisError("上传云端复刻音色前，请先配置有效的语音 API Key（或开启「复用文案提取密钥」）")

    eff_output_dir = (output_dir or cfg.output_dir or "media/remix").strip() or "media/remix"
    voices_dir = Path(eff_output_dir).expanduser().resolve() / ".voices"
    ext = Path(filename or "sample.wav").suffix.lower() or ".wav"
    if ext not in {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".mp4"}:
        ext = ".wav"
    local_wav = voices_dir / f"{voice_id}.wav"

    dur = await run_in_media_pool(_prepare_reference_voice_wav, raw_audio, local_wav, suffix_hint=ext)

    # 若当前使用的是支持 /uploads/audio/voice 的云端服务（如硅基流动 CosyVoice2），直接上传注册云端 URI
    if is_siliconflow:
        root_v1 = _build_siliconflow_v1_root(base_url)
        upload_url = f"{root_v1}/uploads/audio/voice"
        proxy_mode = str(rt.get("proxy_mode") or "direct").strip().lower()
        proxy_url = str(rt.get("proxy_url") or "").strip()
        secrets = (api_key,)
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout=45.0, connect=12.0),
            "follow_redirects": False,
            **resolve_httpx_proxy_kwargs(proxy_mode=proxy_mode, proxy_url=proxy_url, target_url=upload_url),
        }
        wav_bytes = await run_in_io_pool(local_wav.read_bytes)
        mdl_low = model.lower()
        eff_model = (
            model
            if any(k in mdl_low for k in ("cosyvoice", "fish", "indextts"))
            else "FunAudioLLM/CosyVoice2-0.5B"
        )
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.post(
                    upload_url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={
                        "model": eff_model,
                        "customName": slug,
                        "text": sample_transcript,
                    },
                    files={"file": (f"{slug}.wav", wav_bytes, "audio/wav")},
                )
            if resp.status_code not in {200, 201}:
                _raise_upstream_status_error(resp, secrets=secrets, operation="voice_enroll")
            body = resp.json()
            cloud_uri = str((body or {}).get("uri") or "").strip()
            if not cloud_uri:
                raise TtsSynthesisError("云端服务未返回音色标识 URI，请检查样本音频与文本是否匹配")
            return {
                "id": voice_id,
                "name": clean_label,
                "voice_uri": cloud_uri,
                "provider": "siliconflow",
                "ref_audio_path": str(local_wav),
                "prompt_text": sample_transcript,
                "duration_sec": round(dur, 1),
            }
        except TtsSynthesisError:
            local_wav.unlink(missing_ok=True)
            raise
        except Exception as exc:
            local_wav.unlink(missing_ok=True)
            _raise_http_network_error(exc, target_url=upload_url, proxy_mode=proxy_mode, secrets=secrets)

    # 本地离线语音服务模式：保存本地标准化样本音频路径与样本文本，合成时自动透传
    return {
        "id": voice_id,
        "name": clean_label,
        "voice_uri": f"local_ref:{voice_id}",
        "provider": "local_sidecar",
        "ref_audio_path": str(local_wav),
        "prompt_text": sample_transcript,
        "duration_sec": round(dur, 1),
    }


async def delete_cloud_custom_voice(
    voice_uri: str,
    *,
    tts_rt: dict[str, Any] | None = None,
) -> bool:
    """尽力同步删除硅基流动云端自定义音色（POST /v1/audio/voice/deletions），失败不阻塞本地清理。"""
    uri = (voice_uri or "").strip()
    if not uri or not uri.startswith("speech:"):
        return False
    try:
        rt = tts_rt if tts_rt is not None else resolve_runtime_tts()
    except Exception:
        return False
    base_url = str(rt.get("base_url") or "").strip()
    api_key = str(rt.get("api_key") or "").strip()
    provider = str(rt.get("provider") or "").strip().lower()
    if not api_key or (provider != "siliconflow" and "siliconflow" not in base_url.lower()):
        return False
    root_v1 = _build_siliconflow_v1_root(base_url)
    delete_url = f"{root_v1}/audio/voice/deletions"
    proxy_mode = str(rt.get("proxy_mode") or "direct").strip().lower()
    proxy_url = str(rt.get("proxy_url") or "").strip()
    client_kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(timeout=15.0, connect=8.0),
        "follow_redirects": False,
        **resolve_httpx_proxy_kwargs(proxy_mode=proxy_mode, proxy_url=proxy_url, target_url=delete_url),
    }
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(
                delete_url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={"uri": uri},
            )
        return resp.status_code in {200, 201, 204}
    except Exception:
        return False
