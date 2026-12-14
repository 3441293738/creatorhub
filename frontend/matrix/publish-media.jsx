import React, { useRef, useState } from "react";
import { Icon } from "../ui/primitives";
import { FileThumb, MediaLibraryPicker, MediaPreview, supportsAI } from "../agent-media-picker";
import { matrixApi } from "./constants";

export function fileName(path) { return String(path || "").split(/[\\/]/).pop(); }

export function PublishMedia({ files, cover, onFiles, onCover, mediaType, platform, accountId, ai,
  videoOnly, disabled, onUploading, onReset, onLocalVideoFile, allowCarousel = false }) {
  const [picker, setPicker] = useState(null);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState(null);
  const abort = useRef(null);
  const editable = !!onFiles;
  const locked = disabled || !!progress;
  const max = allowCarousel ? 10 : platform === "facebook" || !platform ? 20 : 18;
  const purpose = picker?.purpose;
  const images = mediaType === "images";
  const media = files.map(f => ({ ...f, media_type: f.media_type || mediaType }));
  const all = cover ? [...media, { ...cover, media_type: "images" }] : media;
  const choose = (picked, action, index) => {
    setError("");
    if (action === "cover") return onCover(picked[0]);
    const next = action === "add" ? [...files, ...picked] : action === "replace" && index != null
      ? files.map((f, i) => i === index ? picked[0] : f) : picked;
    if (allowCarousel) {
      if (next.length > max) { setError("Instagram 轮播最多 10 项。"); return false; }
      onFiles(next, next.length > 1 ? "images" : next[0]?.media_type || mediaType);
      return;
    }
    const type = next[0]?.media_type || mediaType;
    if (next.length > (type === "video" ? 1 : max) || next.some(f => f.media_type && f.media_type !== type)) {
      setError("请选一个视频或最多 " + max + " 张图片。"); return false;
    }
    onFiles(next, type);
  };
  const upload = async (event, isCover) => {
    const selected = [...event.target.files];
    event.target.value = "";
    if (!selected.length || locked) return;
    setError("");
    const asImage = file => /\.(jpe?g|png|bmp|gif|webp|avif|heic|heif)$/i.test(file.name);
    const type = asImage(selected[0]) ? "images" : "video";
    const append = !isCover && files.length > 0 && (allowCarousel || (images && type === "images"));
    if ((!allowCarousel && (selected.some(f => asImage(f) !== asImage(selected[0])) || (type === "video" && selected.length > 1)))
      || (isCover && !/\.(jpe?g|png|webp)$/i.test(selected[0].name)) || (!isCover && videoOnly && type !== "video")) {
      setError(isCover ? "封面仅支持 JPG、PNG 或 WEBP" : "请选择一个视频或多张图片。"); return;
    }
    if ((append ? files.length : 0) + selected.length > max) { setError("一次最多 " + max + " 个文件，请减少选择。"); return; }
    if (ai && selected.some(f => !supportsAI(f.name))) {
      setError("AI 发布暂不支持该文件格式。"); return;
    }
    if (!isCover && files.length && !append && !window.confirm("用新素材替换当前选择？原文件会保留。")) return;
    const fd = new FormData();
    selected.forEach(file => fd.append("files", file));
    abort.current = new AbortController();
    onUploading(true);
    setProgress({});
    try {
      const res = window.apiUploadWithProgress
        ? await window.apiUploadWithProgress("/api/publish/upload", fd, { signal: abort.current.signal, onProgress: setProgress })
        : await matrixApi("/api/publish/upload", { method: "POST", body: fd, signal: abort.current.signal });
      if (res.files?.length !== selected.length || res.files.some(f => !f.ref)) throw new Error("上传不完整或格式不受支持，请重选文件");
      choose(res.files.map((f, i) => ({ ...f, media_type: asImage(selected[i]) ? "images" : "video" })),
        isCover ? "cover" : append ? "add" : "use");
      if (!isCover && type === "video" && selected[0]) onLocalVideoFile?.(selected[0]);
    } catch (e) {
      setError(abort.current.signal.aborted ? "已取消上传" : e.message);
    } finally {
      abort.current = null;
      setProgress(null);
      onUploading(false);
    }
  };
  const move = (i, delta) => {
    const next = [...files];
    [next[i], next[i + delta]] = [next[i + delta], next[i]];
    onFiles(next, mediaType);
  };
  const remove = i => {
    const next = files.filter((_, idx) => idx !== i);
    setError("");
    onFiles(next, next.length === 1 ? next[0].media_type || mediaType : mediaType);
  };
  const open = (action, index) => { setError(""); setPicker({ purpose: action, index }); };
  return <section className="pub-edit ml-editor" aria-label="发布素材">
    <div className="pub-edit-line">
      <strong>发布素材 · {allowCarousel && files.length > 1 ? files.length + " 项轮播"
        : files.length ? (images ? files.length + " 张图片" : "1 个视频") : "未添加"}</strong>
      {onReset && <button type="button" className="ghost sm" disabled={locked} onClick={() => { setError(""); onReset(); }}>恢复原素材</button>}
    </div>
    {editable && <div className="ml-actions">
      <button type="button" className="ghost sm ml-library" disabled={locked} onClick={() => open(files.length ? "replace" : "use")}>
        <Icon name="library" />{files.length ? "从素材库替换" : "从素材库选择"}
      </button>
      {!!files.length && (images || allowCarousel) && files.length < max && <button type="button" className="ghost sm" disabled={locked} onClick={() => open("add")}>{allowCarousel ? "追加素材" : "追加图片"}</button>}
      <label className="ml-input">
        <input type="file" disabled={locked} multiple={!videoOnly && (ai || images || allowCarousel)}
          accept={videoOnly ? "video/*" : ai || allowCarousel ? "image/*,video/*" : images ? "image/*" : "video/*"}
          onChange={e => upload(e, false)} />
        <Icon name="download" />{allowCarousel ? "上传图片或视频（最多 10 项）" : ai ? "上传本地素材" : images ? "上传图片" : "上传视频"}
      </label>
    </div>}
    {progress && <div className="pub-upload-progress">
      <div className="pub-upload-progress-head">
        <span>正在上传 {progress.percent != null ? Math.round(progress.percent) + "%" : ""}
          {progress.speedBps > 0 && window.CreatorHubProgress ? " · " + window.CreatorHubProgress.fmtSpeed(progress.speedBps) : ""}</span>
        <button type="button" className="ghost sm" onClick={() => abort.current?.abort()}>取消上传</button>
      </div>
      <progress max="100" value={progress.percent ?? undefined} />
    </div>}
    {error && <small role="alert" data-level="blocked">{error}</small>}
    {onReset && <small>素材已调整，文案保持不变，请核对后再提交。</small>}
    {all.length > 0 && <ol className="ml-files">
      {all.map((file, i) => {
        const isCover = i === files.length;
        const name = isCover ? "封面" : "素材 " + (i + 1);
        return <li key={file.url || file.path + i}>
          <button type="button" className="ghost ml-file" onClick={() => setPreview(i)} title={file.name} aria-label={"预览" + name}>
            <FileThumb key={file.url} file={file} /><span><b>{name}</b><small>{file.name}</small></span>
          </button>
          {editable && <div className="ml-actions">
            {!isCover && files.length > 1 && <>
              <button type="button" className="ghost sm" disabled={locked || !i} aria-label={"前移" + name} onClick={() => move(i, -1)}>↑</button>
              <button type="button" className="ghost sm" disabled={locked || i === files.length - 1} aria-label={"后移" + name} onClick={() => move(i, 1)}>↓</button>
            </>}
            <button type="button" className="ghost sm" disabled={locked} aria-label={"替换" + name} onClick={() => open(isCover ? "cover" : "replace", i)}>替换</button>
            <button type="button" className="ghost sm" disabled={locked} aria-label={"移除" + name}
              onClick={() => isCover ? onCover(null) : remove(i)}><Icon name="x" /></button>
          </div>}
        </li>;
      })}
    </ol>}
    {editable && <div className="ml-actions">
      <button type="button" className="ghost sm" disabled={locked} onClick={() => open("cover")}>从图库选封面</button>
      <label className="ml-input"><input type="file" disabled={locked} accept=".jpg,.jpeg,.png,.webp" onChange={e => upload(e, true)} />上传封面</label>
      <small>可选 · JPG / PNG / WEBP</small>
    </div>}
    <MediaPreview files={all} index={preview} setIndex={setPreview} />
    <MediaLibraryPicker open={!!picker} onOpenChange={() => setPicker(null)} purpose={purpose}
      platform={platform} fixedScope={ai} ai={ai} accountId={accountId}
      maxMore={purpose === "cover" || picker?.index != null ? 1 : purpose === "add" ? max - files.length : max}
      allowCarousel={allowCarousel}
      allowedType={purpose === "cover" ? "images" : allowCarousel ? "" : purpose === "add" ? "images" : videoOnly ? "video" : picker?.index != null && files.length > 1 ? mediaType : ""}
      existingPaths={purpose === "add" || (purpose === "replace" && picker?.index != null) ? files.map(f => f.path) : []}
      onPick={picked => choose(picked, purpose, picker?.index)} />
  </section>;
}
