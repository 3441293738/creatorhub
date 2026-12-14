import React, { useState, useEffect, useRef, useCallback } from "react";
import { Icon } from "../ui/primitives";
import { matrixApi, matrixToast } from "./constants";

const STRIP_COUNT = 8;

export function formatCoverTimecode(sec) {
  const safe = Number.isFinite(sec) && sec > 0 ? sec : 0;
  const hrs = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = Math.floor(safe % 60);
  const tenths = Math.floor(Math.round((safe - Math.floor(safe)) * 10)) % 10;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${tenths}`;
}

function buildCoverFrameName(videoName, sec) {
  const raw = String(videoName || "video").replace(/\.[^.]+$/, "").trim() || "video";
  const stem = raw.slice(0, 48);
  const totalTenths = Math.max(0, Math.round((Number(sec) || 0) * 10));
  const mins = Math.floor(totalTenths / 600);
  const rem = totalTenths % 600;
  const secs = Math.floor(rem / 10);
  const tenths = rem % 10;
  return `${stem}-cover-${String(mins).padStart(2, "0")}m${String(secs).padStart(2, "0")}.${tenths}s.jpg`;
}

function waitVideoSeeked(video, targetSec, timeoutMs = 1800) {
  return new Promise(resolve => {
    if (!video) { resolve(); return; }
    const clamped = Math.max(0, Math.min(Number.isFinite(video.duration) ? Math.max(0, video.duration - 0.02) : targetSec, targetSec));
    if (!video.seeking && Math.abs((video.currentTime || 0) - clamped) < 0.02 && video.readyState >= 2) {
      resolve();
      return;
    }
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      video.removeEventListener("seeked", finish);
      video.removeEventListener("error", finish);
      resolve();
    };
    const timer = setTimeout(finish, timeoutMs);
    video.addEventListener("seeked", finish, { once: true });
    video.addEventListener("error", finish, { once: true });
    try {
      video.currentTime = clamped;
    } catch (_) {
      finish();
    }
  });
}

function captureVideoElementToJpegBlob(video, maxSide = 2560, quality = 0.92) {
  return new Promise((resolve, reject) => {
    const vw = Number(video?.videoWidth || 0);
    const vh = Number(video?.videoHeight || 0);
    if (!vw || !vh) {
      reject(new Error("视频画面尚未就绪"));
      return;
    }
    const scale = Math.min(1, maxSide / Math.max(vw, vh));
    const cw = Math.max(2, Math.round(vw * scale));
    const ch = Math.max(2, Math.round(vh * scale));
    const canvas = document.createElement("canvas");
    canvas.width = cw;
    canvas.height = ch;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      reject(new Error("无法初始化画布截取视频帧"));
      return;
    }
    ctx.drawImage(video, 0, 0, cw, ch);
    canvas.toBlob(
      blob => (blob ? resolve(blob) : reject(new Error("导出封面图片失败"))),
      "image/jpeg",
      quality
    );
  });
}

export function VideoCoverFramePicker({
  videoFile = null,
  videoPath = "",
  videoName = "",
  coverState = null,
  onApplyFrameFile,
  onApplyServerFrame,
  onClearCover,
}) {
  const [videoSrc, setVideoSrc] = useState("");
  const [useFfmpeg, setUseFfmpeg] = useState(false);
  const [duration, setDuration] = useState(0);
  const [currentSec, setCurrentSec] = useState(0);
  const [ffmpegPreviewSec, setFfmpegPreviewSec] = useState(0);
  const [stripThumbs, setStripThumbs] = useState([]);
  const [capturing, setCapturing] = useState(false);
  const [scrubbing, setScrubbing] = useState(false);

  const stageVideoRef = useRef(null);
  const queuedSeekRef = useRef(null);
  const settleTimerRef = useRef(null);
  const ffmpegTimerRef = useRef(null);
  const captureSeqRef = useRef(0);

  useEffect(() => {
    clearTimeout(settleTimerRef.current);
    clearTimeout(ffmpegTimerRef.current);
    captureSeqRef.current += 1;
    setCapturing(false);
    setScrubbing(false);
    setDuration(0);
    setCurrentSec(0);
    setFfmpegPreviewSec(0);
    setStripThumbs([]);
    setUseFfmpeg(false);

    if (videoFile instanceof Blob) {
      const blobUrl = URL.createObjectURL(videoFile);
      setVideoSrc(blobUrl);
      return () => {
        try { URL.revokeObjectURL(blobUrl); } catch (_) {}
      };
    }
    if (videoPath) {
      setVideoSrc(`/api/publish/video-stream?path=${encodeURIComponent(videoPath)}`);
      return undefined;
    }
    setVideoSrc("");
    return undefined;
  }, [videoFile, videoPath]);

  const activateFfmpegFallback = useCallback(async () => {
    if (!videoPath) return;
    try {
      const info = await matrixApi(`/api/publish/video-info?path=${encodeURIComponent(videoPath)}`);
      const dur = Math.max(0, Number(info?.duration || 0));
      setUseFfmpeg(true);
      setDuration(dur);
      if (dur > 0) {
        const tiles = Array.from({ length: STRIP_COUNT }, (_, idx) => {
          const t = Number((((idx + 0.5) / STRIP_COUNT) * dur).toFixed(2));
          return `/api/publish/video-frame?path=${encodeURIComponent(videoPath)}&sec=${t}&max_side=220`;
        });
        setStripThumbs(tiles);
      }
    } catch (_) {}
  }, [videoPath]);

  useEffect(() => {
    if (!videoSrc || useFfmpeg || !(duration > 0)) return undefined;
    let cancelled = false;
    const helper = document.createElement("video");
    helper.muted = true;
    helper.playsInline = true;
    helper.preload = "auto";
    helper.crossOrigin = "anonymous";
    helper.src = videoSrc;

    (async () => {
      await new Promise(res => {
        if (helper.readyState >= 1) { res(); return; }
        helper.addEventListener("loadedmetadata", res, { once: true });
        helper.addEventListener("error", res, { once: true });
        setTimeout(res, 2000);
      });
      if (cancelled || !helper.videoWidth || !helper.videoHeight) return;
      const th = 72;
      const tw = Math.max(40, Math.round((helper.videoWidth / helper.videoHeight) * th));
      const canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const out = Array(STRIP_COUNT).fill("");
      for (let i = 0; i < STRIP_COUNT; i += 1) {
        if (cancelled) break;
        const sampleSec = Math.min(Math.max(0, duration - 0.04), ((i + 0.5) / STRIP_COUNT) * duration);
        await waitVideoSeeked(helper, sampleSec, 1400);
        if (cancelled) break;
        try {
          ctx.drawImage(helper, 0, 0, tw, th);
          out[i] = canvas.toDataURL("image/jpeg", 0.74);
          setStripThumbs([...out]);
        } catch (_) { break; }
      }
      helper.removeAttribute("src");
      try { helper.load(); } catch (_) {}
    })();

    return () => {
      cancelled = true;
      helper.removeAttribute("src");
      try { helper.load(); } catch (_) {}
    };
  }, [videoSrc, useFfmpeg, duration]);

  const seekStageVideo = useCallback((nextSec) => {
    const clamped = Math.max(0, Math.min(duration > 0 ? duration : nextSec, Number(nextSec) || 0));
    setCurrentSec(clamped);
    if (useFfmpeg) {
      clearTimeout(ffmpegTimerRef.current);
      ffmpegTimerRef.current = setTimeout(() => {
        setFfmpegPreviewSec(Number(clamped.toFixed(2)));
      }, 110);
      return;
    }
    const video = stageVideoRef.current;
    if (!video) return;
    const safeTarget = duration > 0 ? Math.min(Math.max(0, duration - 0.02), clamped) : clamped;
    if (video.seeking) {
      queuedSeekRef.current = safeTarget;
    } else {
      queuedSeekRef.current = null;
      try { video.currentTime = safeTarget; } catch (_) {}
    }
  }, [duration, useFfmpeg]);

  const handleStageSeeked = useCallback(() => {
    const video = stageVideoRef.current;
    if (!video || queuedSeekRef.current == null) return;
    const nextTarget = queuedSeekRef.current;
    queuedSeekRef.current = null;
    try { video.currentTime = nextTarget; } catch (_) {}
  }, []);

  const commitFrameAt = useCallback(async (rawSec) => {
    const targetSec = Math.max(0, Math.min(duration > 0 ? duration : rawSec, Number(rawSec) || 0));
    const seq = ++captureSeqRef.current;
    setCapturing(true);
    try {
      const displayName = videoName || videoFile?.name || (videoPath ? String(videoPath).split(/[\\/]/).pop() : "video.mp4");
      const frameName = buildCoverFrameName(displayName, targetSec);

      if (!useFfmpeg && stageVideoRef.current && stageVideoRef.current.videoWidth > 0) {
        await waitVideoSeeked(stageVideoRef.current, targetSec, 1800);
        if (seq !== captureSeqRef.current) return;
        const blob = await captureVideoElementToJpegBlob(stageVideoRef.current, 2560, 0.92);
        if (seq !== captureSeqRef.current) return;
        const file = new File([blob], frameName, { type: "image/jpeg" });
        const previewUrl = URL.createObjectURL(blob);
        await onApplyFrameFile?.(file, { sec: targetSec, previewUrl, name: frameName });
        return;
      }

      if (videoPath) {
        if (onApplyServerFrame) {
          const saved = await matrixApi("/api/publish/extract-cover", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ video_path: videoPath, sec: Number(targetSec.toFixed(2)) }),
          });
          if (seq !== captureSeqRef.current) return;
          const previewUrl = `/api/publish/video-frame?path=${encodeURIComponent(videoPath)}&sec=${Number(targetSec.toFixed(2))}&max_side=720`;
          await onApplyServerFrame({ ...saved, sec: targetSec, previewUrl });
          return;
        }
        const resp = await fetch(`/api/publish/video-frame?path=${encodeURIComponent(videoPath)}&sec=${Number(targetSec.toFixed(2))}&max_side=1920`);
        if (!resp.ok) throw new Error("抽取视频封面帧失败");
        const blob = await resp.blob();
        if (seq !== captureSeqRef.current) return;
        const file = new File([blob], frameName, { type: "image/jpeg" });
        const previewUrl = URL.createObjectURL(blob);
        await onApplyFrameFile?.(file, { sec: targetSec, previewUrl, name: frameName });
      }
    } catch (err) {
      if (seq === captureSeqRef.current) {
        matrixToast("截取视频封面帧失败：" + (err?.message || "未知错误"), "err");
      }
    } finally {
      if (seq === captureSeqRef.current) {
        setCapturing(false);
        setScrubbing(false);
      }
    }
  }, [duration, useFfmpeg, videoName, videoFile, videoPath, onApplyFrameFile, onApplyServerFrame]);

  const scheduleCommit = useCallback((nextSec, delayMs = 240) => {
    clearTimeout(settleTimerRef.current);
    settleTimerRef.current = setTimeout(() => {
      commitFrameAt(nextSec);
    }, delayMs);
  }, [commitFrameAt]);

  const handleSliderChange = e => {
    const val = Number(e.target.value || 0);
    setScrubbing(true);
    seekStageVideo(val);
    scheduleCommit(val, 250);
  };

  const nudgeFrame = delta => {
    if (!(duration > 0)) return;
    const nextVal = Math.max(0, Math.min(duration, Number((currentSec + delta).toFixed(2))));
    setScrubbing(true);
    seekStageVideo(nextVal);
    scheduleCommit(nextVal, 180);
  };

  if (!videoFile && !videoPath) return null;

  const isExternalCover = Boolean(coverState && coverState.source === "upload" && !scrubbing);
  const isFrameCover = Boolean(coverState && coverState.source === "video-frame");
  const playheadPct = duration > 0 ? Math.max(0, Math.min(100, (currentSec / duration) * 100)) : 0;
  const ffmpegFrameSrc = useFfmpeg && videoPath
    ? `/api/publish/video-frame?path=${encodeURIComponent(videoPath)}&sec=${ffmpegPreviewSec}&max_side=720`
    : "";

  return (
    <div className={`vc-picker ${isFrameCover ? "is-selected" : ""}`} data-testid="video-cover-frame-picker">
      <div className="vc-stage">
        {!useFfmpeg && videoSrc && (
          <video
            ref={stageVideoRef}
            src={videoSrc}
            muted
            playsInline
            preload="auto"
            crossOrigin="anonymous"
            style={{ display: isExternalCover && coverState?.previewUrl ? "none" : "block" }}
            onLoadedMetadata={e => {
              const v = e.currentTarget;
              const dur = Number(v.duration || 0);
              if (!v.videoWidth || !(dur > 0) || !Number.isFinite(dur)) {
                activateFfmpegFallback();
                return;
              }
              setDuration(dur);
            }}
            onSeeked={handleStageSeeked}
            onError={() => activateFfmpegFallback()}
          />
        )}
        {useFfmpeg && ffmpegFrameSrc && !isExternalCover && (
          <img src={ffmpegFrameSrc} alt="视频帧预览" />
        )}
        {isExternalCover && coverState?.previewUrl && (
          <img src={coverState.previewUrl} alt={coverState.name || "本地自定义封面"} />
        )}
        <span className={`vc-stage-badge ${isFrameCover ? "is-active" : ""}`}>
          {capturing
            ? "截取中…"
            : isExternalCover
              ? "本地封面"
              : isFrameCover
                ? `封面 ${formatCoverTimecode(coverState.sec ?? currentSec)}`
                : "首帧预览"}
        </span>
      </div>

      <div className="vc-main">
        <div className="vc-head">
          <span className={`vc-status ${isFrameCover ? "is-active" : ""}`}>
            {isFrameCover && !capturing && !scrubbing && <Icon name="check" />}
            <span>
              {capturing
                ? "正在生成高清封面帧…"
                : scrubbing
                  ? `预览 ${formatCoverTimecode(currentSec)} · 松手自动设为封面`
                  : isFrameCover
                    ? `已选用 ${formatCoverTimecode(coverState.sec ?? currentSec)} 画面作为封面`
                    : isExternalCover
                      ? "当前为本地上传封面（拖拽时间线可改用视频帧）"
                      : "拖拽时间线选帧作为封面（未选择则用默认首帧）"}
            </span>
          </span>
          <div className="vc-tools">
            <div className="vc-stepper" role="group" aria-label="微调封面时间点">
              <button type="button" onClick={() => nudgeFrame(-0.1)} disabled={!(duration > 0)} title="后退 0.1 秒" aria-label="后退 0.1 秒">‹</button>
              <span className="vc-timecode">
                {formatCoverTimecode(currentSec)} / {duration > 0 ? formatCoverTimecode(duration) : "--:--.-"}
              </span>
              <button type="button" onClick={() => nudgeFrame(0.1)} disabled={!(duration > 0)} title="前进 0.1 秒" aria-label="前进 0.1 秒">›</button>
            </div>
            {coverState ? (
              <button type="button" className="ghost sm vc-action-btn" onClick={onClearCover}>
                恢复默认
              </button>
            ) : (
              <button
                type="button"
                className="ghost sm vc-action-btn"
                disabled={capturing || !(duration > 0)}
                onClick={() => commitFrameAt(currentSec)}
              >
                设为封面
              </button>
            )}
          </div>
        </div>

        <div className="vc-track-wrap">
          <div className="vc-filmstrip" aria-hidden="true">
            {Array.from({ length: STRIP_COUNT }, (_, idx) => (
              <div key={idx} className="vc-tile">
                {stripThumbs[idx] ? <img src={stripThumbs[idx]} alt="" loading="lazy" /> : null}
              </div>
            ))}
          </div>
          <div className="vc-playhead" style={{ left: `${playheadPct}%` }} aria-hidden="true" />
          <input
            type="range"
            className="vc-range"
            min={0}
            max={duration > 0 ? duration : 1}
            step={0.05}
            value={Math.min(currentSec, duration > 0 ? duration : 1)}
            disabled={!(duration > 0)}
            onChange={handleSliderChange}
            aria-label="拖拽时间线选择视频封面帧"
            aria-valuetext={formatCoverTimecode(currentSec)}
          />
        </div>
      </div>
    </div>
  );
}
