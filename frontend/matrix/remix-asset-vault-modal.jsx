import React, { useState, useEffect, useMemo, useRef, useCallback } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox, RichPager, paginateSlice } from "../ui/primitives";
import { matrixApi, matrixToast } from "./constants";

const KIND_TABS = [
  { id: "", label: "全部资产" },
  { id: "character", label: "角色定妆" },
  { id: "product", label: "产品主体" },
  { id: "scene", label: "固定场景" },
  { id: "style", label: "画风基准" },
];

const KIND_PLACEHOLDER = {
  character: "如：25岁亚洲女性，齐肩黑直发，米色风衣，清透淡妆，温暖自然光",
  product: "如：银色半自动意式咖啡机，拉丝不锈钢机身，木质手柄，商拍级质感",
  scene: "如：东京极简原木精品咖啡馆吧台，晨间落地窗斜射暖阳，景深柔和",
  style: "如：35mm 胶片电影感，低饱和暖调，浅景深自然光，4K 干净无水印",
};

const ACTIVE_GEN = new Set(["queued", "submitting", "running", "downloading"]);

/**
 * 跨工程复用的「角色定妆 / 产品主体 / 固定场景 / 画风」资产库弹窗：
 * - 统一管理「参考图 + 特征锁定词 (Prompt DNA) + 可选绑定音色」三位一体资产；
 * - 支持上传本地定妆图，或直接调用已配生图模型（即梦 / Seedream / MiniMax / 可灵）一键 AI 生成定妆照入库；
 * - 在 API 画布中可一键「挂入画布」或「应用到全部分镜」，解决跨镜头人物/商品/场景变样痛点。
 */
export function RemixAssetVaultModal({
  open,
  onClose,
  settings = null,
  onOpenSettings = null,
  onAttachToCanvas = null,    // asset => void（挂成单个画布资产节点）
  onApplyAllScenes = null,    // asset => void（挂成节点并一键连入全部分镜）
  onPickAsset = null,         // asset => void（用于单镜/批量弹窗快速选用）
  seedFromNode = null,        // { name, kind, path, preview_url, prompt_dna }（从画布临时节点一键转存）
}) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [kindFilter, setKindFilter] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);

  // 新建 / 编辑表单状态
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingId, setEditingId] = useState(0);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("character");
  const [promptDna, setPromptDna] = useState("");
  const [voiceUri, setVoiceUri] = useState("");
  const [notes, setNotes] = useState("");
  const [localFile, setLocalFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [sourcePath, setSourcePath] = useState("");
  const [genTaskId, setGenTaskId] = useState(0);
  const [genTask, setGenTask] = useState(null);
  const [genBusy, setGenBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState(0);

  const fileInputRef = useRef(null);
  const blobUrlRef = useRef("");

  const readyChannels = useMemo(
    () => (Array.isArray(settings?.mediagen_channels) ? settings.mediagen_channels : []).filter(c => c.ready),
    [settings?.mediagen_channels]
  );

  const voiceOptions = useMemo(() => {
    const custom = Array.isArray(settings?.custom_voices) ? settings.custom_voices : [];
    return [
      { value: "", label: "不绑定专属音色（跟随工程默认配音）" },
      ...custom.map(v => ({ value: v.voice_uri, label: `★ 复刻音色：${v.name}` })),
    ];
  }, [settings?.custom_voices]);

  const clearLocalBlob = () => {
    if (blobUrlRef.current) {
      URL.revokeObjectURL(blobUrlRef.current);
      blobUrlRef.current = "";
    }
  };

  const resetEditor = useCallback(() => {
    clearLocalBlob();
    setEditingId(0);
    setName("");
    setKind("character");
    setPromptDna("");
    setVoiceUri("");
    setNotes("");
    setLocalFile(null);
    setPreviewUrl("");
    setSourcePath("");
    setGenTaskId(0);
    setGenTask(null);
    setGenBusy(false);
  }, []);

  const loadAssets = useCallback(async () => {
    setLoading(true);
    try {
      const res = await matrixApi("/api/remix/assets");
      setItems(Array.isArray(res.items) ? res.items : []);
    } catch (e) {
      matrixToast("加载资产库失败：" + e.message, "err");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) {
      clearLocalBlob();
      return;
    }
    loadAssets();
    if (seedFromNode) {
      resetEditor();
      setEditorOpen(true);
      setName(seedFromNode.name || "新建参考资产");
      setKind(seedFromNode.kind || "character");
      setPromptDna(seedFromNode.prompt_dna || "");
      setVoiceUri(seedFromNode.voice_uri || "");
      setSourcePath(seedFromNode.path || "");
      setPreviewUrl(seedFromNode.preview_url || "");
    } else {
      setEditorOpen(false);
    }
  }, [open, seedFromNode, loadAssets, resetEditor]);

  // 监听 SSE + 轻量轮询，实时接收「AI 一键生成定妆图」结果
  useEffect(() => {
    if (!open || !genTaskId) return undefined;
    const onGenEvt = e => {
      const t = e.detail;
      if (!t || Number(t.id) !== Number(genTaskId)) return;
      setGenTask(t);
      if (t.status === "completed") {
        setGenBusy(false);
        if (t.media_url) {
          clearLocalBlob();
          setLocalFile(null);
          setPreviewUrl(t.media_url);
        }
        matrixToast("定妆参考图已生成！满意即可点「保存到资产库」", "ok", 2800);
      } else if (t.status === "failed" || t.status === "canceled") {
        setGenBusy(false);
        if (t.error) matrixToast("生成定妆图失败：" + t.error, "err", 4800);
      }
    };
    window.addEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
    const poll = setInterval(async () => {
      try {
        const hit = await matrixApi(`/api/remix/mediagen/tasks/${genTaskId}`);
        if (hit && hit.id) {
          setGenTask(hit);
          if (!ACTIVE_GEN.has(hit.status)) {
            setGenBusy(false);
            if (hit.status === "completed" && hit.media_url) {
              clearLocalBlob();
              setLocalFile(null);
              setPreviewUrl(hit.media_url);
            } else if (hit.status === "failed" && hit.error) {
              matrixToast("生成定妆图失败：" + hit.error, "err", 4800);
            }
          }
        }
      } catch (_) {}
    }, 3000);
    return () => {
      window.removeEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
      clearInterval(poll);
    };
  }, [open, genTaskId]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const filteredItems = useMemo(() => {
    const kw = query.trim().toLowerCase();
    return items.filter(it => {
      if (kindFilter && it.kind !== kindFilter) return false;
      if (!kw) return true;
      return (
        String(it.name || "").toLowerCase().includes(kw) ||
        String(it.prompt_dna || "").toLowerCase().includes(kw) ||
        String(it.notes || "").toLowerCase().includes(kw)
      );
    });
  }, [items, kindFilter, query]);

  if (!open) return null;

  const startCreate = () => {
    resetEditor();
    if (kindFilter) setKind(kindFilter);
    setEditorOpen(true);
  };

  const startEdit = asset => {
    resetEditor();
    setEditingId(Number(asset.id || 0));
    setName(asset.name || "");
    setKind(asset.kind || "character");
    setPromptDna(asset.prompt_dna || "");
    setVoiceUri(asset.voice_uri || "");
    setNotes(asset.notes || "");
    setPreviewUrl(asset.preview_url || "");
    setSourcePath(asset.image_path || "");
    setEditorOpen(true);
  };

  const handlePickLocalFile = file => {
    if (!file) return;
    clearLocalBlob();
    const u = URL.createObjectURL(file);
    blobUrlRef.current = u;
    setLocalFile(file);
    setPreviewUrl(u);
    setGenTaskId(0);
    setGenTask(null);
    if (!name.trim()) {
      setName(file.name.replace(/\.[^.]+$/, "").slice(0, 32));
    }
  };

  const handleGeneratePortrait = async () => {
    if (!readyChannels.length) {
      matrixToast("请先在「引擎设置 → AI 视频 / 生图」配置至少一个生图/生视频渠道", "info", 3800);
      onOpenSettings?.();
      return;
    }
    if (!promptDna.trim() && !name.trim()) {
      matrixToast("请先填写资产名称或外貌/场景锁定特征词", "info");
      return;
    }
    setGenBusy(true);
    setGenTask(null);
    try {
      const defImgCh = readyChannels.find(c => c.id === settings?.resolved?.mediagen?.default_image_channel_id) || readyChannels[0];
      const res = await matrixApi("/api/remix/assets/generate-image", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.trim(),
          kind,
          prompt_dna: promptDna.trim(),
          channel_id: defImgCh?.id || "",
          model: defImgCh?.default_image_model || "",
          aspect_ratio: kind === "scene" ? "16:9" : "3:4",
        }),
      });
      if (res.task) {
        setGenTask(res.task);
        setGenTaskId(Number(res.task.id || 0));
        if (res.task.status === "completed") {
          setGenBusy(false);
          if (res.task.media_url) {
            clearLocalBlob();
            setLocalFile(null);
            setPreviewUrl(res.task.media_url);
          }
          matrixToast("命中本地缓存，已瞬间载入定妆参考图！", "ok", 2500);
        } else {
          matrixToast(`已调用 ${defImgCh?.name || "AI 生图"} 生成定妆参考图…`, "ok", 2600);
        }
      }
    } catch (e) {
      setGenBusy(false);
      matrixToast("生成定妆图失败：" + e.message, "err", 4800);
    }
  };

  const handleSaveAsset = async e => {
    e?.preventDefault?.();
    if (!name.trim()) {
      matrixToast("请先填写资产名称", "info");
      return;
    }
    if (genBusy) {
      matrixToast("定妆图还在生成中，请稍候片刻", "info");
      return;
    }
    setSaving(true);
    try {
      const fd = new FormData();
      fd.append("name", name.trim());
      fd.append("kind", kind);
      fd.append("prompt_dna", promptDna.trim());
      fd.append("voice_uri", voiceUri.trim());
      fd.append("notes", notes.trim());
      if (localFile) {
        fd.append("file", localFile);
      } else if (genTask?.status === "completed" && genTask?.id) {
        fd.append("task_id", String(genTask.id));
      } else if (!editingId && sourcePath) {
        fd.append("source_path", sourcePath);
      }

      const url = editingId ? `/api/remix/assets/${editingId}` : "/api/remix/assets";
      const res = await matrixApi(url, {
        method: editingId ? "PUT" : "POST",
        body: fd,
      });
      if (res.asset) {
        matrixToast(editingId ? `已更新资产「${res.asset.name}」` : `已入库资产「${res.asset.name}」，可跨工程复用！`, "ok", 2800);
        setEditorOpen(false);
        resetEditor();
        await loadAssets();
      }
    } catch (err) {
      matrixToast("保存资产失败：" + err.message, "err", 4800);
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteAsset = async asset => {
    setDeletingId(asset.id);
    try {
      await matrixApi(`/api/remix/assets/${asset.id}`, { method: "DELETE" });
      setItems(prev => prev.filter(x => x.id !== asset.id));
      matrixToast(`已移除资产「${asset.name}」`, "ok", 2200);
    } catch (e) {
      matrixToast("删除失败：" + e.message, "err");
    } finally {
      setDeletingId(0);
    }
  };

  return createPortal(
    <div
      className="mx-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="角色与场景持久化资产库"
      onClick={e => { if (e.target === e.currentTarget) onClose?.(); }}
    >
      <div className="mx-modal-card rx-vault-modal">
        <div className="mx-modal-head">
          <h3>
            <Icon name="layers" />
            <span>角色 / 产品 / 场景资产库</span>
            <span className="rx-meta-chip is-accent">跨工程复用 · 锁一致性</span>
          </h3>
          <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            <button
              type="button"
              className={editorOpen ? "ghost sm rx-compact-btn" : "sm rx-compact-btn"}
              onClick={() => (editorOpen ? setEditorOpen(false) : startCreate())}
            >
              <Icon name={editorOpen ? "back" : "plus"} />
              <span>{editorOpen ? "返回资产列表" : "新建资产"}</span>
            </button>
            <button type="button" className="ghost sm" onClick={onClose} aria-label="关闭">
              <Icon name="x" />
            </button>
          </div>
        </div>

        {editorOpen ? (
          <form className="rx-vault-editor" onSubmit={handleSaveAsset}>
            <div className="rx-vault-ed-grid">
              {/* Left: Portrait / Reference Image */}
              <div className="rx-vault-img-col">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/*"
                  style={{ display: "none" }}
                  onChange={e => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (f) handlePickLocalFile(f);
                  }}
                />
                <div className="rx-vault-preview-box">
                  {genBusy ? (
                    <div className="rx-vault-gen-loading">
                      <Icon name="sparkles" />
                      <b>{genTask?.stage_label || "正在 AI 生成定妆参考图…"}</b>
                      <div className="progress-track is-compact" style={{ width: "80%" }}>
                        <div className="progress-fill" style={{ width: `${Math.max(12, genTask?.progress_pct || 18)}%` }} />
                      </div>
                    </div>
                  ) : previewUrl ? (
                    <img src={previewUrl} alt="" />
                  ) : (
                    <div className="rx-vault-empty-img">
                      <Icon name="image" />
                      <span>上传定妆照 / 产品图，或右侧填特征词后点 AI 生成</span>
                    </div>
                  )}
                </div>
                <div style={{ display: "flex", gap: "6px" }}>
                  <button
                    type="button"
                    className="ghost sm rx-compact-btn"
                    style={{ flex: 1 }}
                    disabled={genBusy}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Icon name="upload" />
                    <span>{previewUrl ? "换本地图" : "上传参考图"}</span>
                  </button>
                  {!editingId && (
                    <button
                      type="button"
                      className="ghost sm rx-compact-btn rx-sb-ai-gen-btn"
                      style={{ flex: 1 }}
                      disabled={genBusy}
                      onClick={handleGeneratePortrait}
                      title="调用已配置的即梦 / Seedream / MiniMax / 可灵生图模型直接生成标准定妆参考图"
                    >
                      <Icon name="sparkles" />
                      <span>{genBusy ? "生图中…" : "AI 生成定妆图"}</span>
                    </button>
                  )}
                </div>
              </div>

              {/* Right: Minimal 3-Field Form */}
              <div className="stack" style={{ gap: "10px", alignContent: "start" }}>
                <div className="rx-gen-core-row" style={{ gridTemplateColumns: "1.4fr 1fr" }}>
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>资产名称</label>
                    <input
                      value={name}
                      onChange={e => setName(e.target.value)}
                      placeholder="例如：女主小夏 / 意式咖啡机 / 暖木吧台"
                      required
                    />
                  </div>
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>资产类型</label>
                    <SelectBox
                      full
                      value={kind}
                      onChange={setKind}
                      options={[
                        { value: "character", label: "角色定妆" },
                        { value: "product", label: "产品主体" },
                        { value: "scene", label: "固定场景" },
                        { value: "style", label: "画风基准" },
                      ]}
                    />
                  </div>
                </div>

                <div className="form-field" style={{ margin: 0 }}>
                  <label>
                    特征锁定词（Prompt DNA）
                    <span className="mut" style={{ fontWeight: 400, marginLeft: "6px" }}>
                      挂到镜头后自动注入提示词，跨镜不串脸
                    </span>
                  </label>
                  <textarea
                    rows={4}
                    value={promptDna}
                    onChange={e => setPromptDna(e.target.value)}
                    placeholder={KIND_PLACEHOLDER[kind] || KIND_PLACEHOLDER.character}
                  />
                </div>

                <details className="rx-mg-adv-details">
                  <summary>更多绑定（角色专属音色 / 使用备注）</summary>
                  <div className="stack" style={{ gap: "8px", paddingTop: "8px" }}>
                    {kind === "character" && (
                      <div className="form-field" style={{ margin: 0 }}>
                        <label>绑定角色专属音色（同步分镜时自动套用）</label>
                        <SelectBox
                          full
                          value={voiceUri}
                          onChange={setVoiceUri}
                          options={voiceOptions}
                        />
                      </div>
                    )}
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>备注（选填）</label>
                      <input
                        value={notes}
                        onChange={e => setNotes(e.target.value)}
                        placeholder="如：第 1 季主形象 / 2026 春季新品"
                      />
                    </div>
                  </div>
                </details>
              </div>
            </div>

            <div className="mx-modal-foot">
              <span className="mut" style={{ fontSize: "12px", flex: "1 1 200px" }}>
                入库后可在任意工程画布一键挂为资产节点并批量复用到全部镜头
              </span>
              <div style={{ display: "flex", gap: "8px", flexShrink: 0 }}>
                <button type="button" className="ghost" disabled={saving} onClick={() => setEditorOpen(false)}>取消</button>
                <button type="submit" disabled={saving || genBusy}>
                  <Icon name="check" />
                  <span>{saving ? "保存中…" : (editingId ? "保存修改" : "保存到资产库")}</span>
                </button>
              </div>
            </div>
          </form>
        ) : (
          <div className="stack" style={{ gap: "10px", minHeight: 0, flex: 1 }}>
            <div className="rx-vault-bar">
              <div className="rx-pill-group" role="tablist">
                {KIND_TABS.map(t => (
                  <button
                    key={t.id || "all"}
                    type="button"
                    className={kindFilter === t.id ? "active" : ""}
                    onClick={() => { setKindFilter(t.id); setPage(1); }}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
              <input
                className="rx-vault-search"
                value={query}
                onChange={e => { setQuery(e.target.value); setPage(1); }}
                placeholder="搜名称或外貌/场景词…"
              />
            </div>

            {(() => {
              const pagedAssets = paginateSlice(filteredItems, page, pageSize);
              return (
                <>
                  <div className="rx-vault-grid">
                    {loading ? (
                      <div className="rx-vault-empty-state">正在加载资产库…</div>
                    ) : filteredItems.length === 0 ? (
                      <div className="rx-vault-empty-state">
                        <Icon name="sparkles" />
                        <b>还没有保存的角色 / 产品 / 场景资产</b>
                        <p>
                          先建好固定主角定妆图、商品主体图或场景环境图（支持本地上传或 AI 直接生图），
                          再挂成画布节点复用到全片每一个镜头，跨镜切景别也不变样。
                        </p>
                        <button type="button" className="sm" onClick={startCreate}>
                          <Icon name="plus" />
                          <span>创建第一个资产</span>
                        </button>
                      </div>
                    ) : (
                      pagedAssets.items.map(asset => (
                  <div key={asset.id} className="rx-vault-card">
                    <div className="rx-vault-card-thumb">
                      {asset.preview_url ? (
                        <img src={asset.preview_url} alt={asset.name} />
                      ) : (
                        <div className="rx-vault-no-img"><Icon name="image" /></div>
                      )}
                      <span className="rx-vault-kind-tag">{asset.kind_label}</span>
                      {asset.voice_uri && <span className="rx-vault-voice-tag" title="已绑定角色专属音色">🎙️ 音色</span>}
                    </div>
                    <div className="rx-vault-card-body">
                      <div className="rx-vault-card-head">
                        <b title={asset.name}>{asset.name}</b>
                        <div className="rx-vault-mini-acts">
                          <button type="button" onClick={() => startEdit(asset)} title="编辑资产">
                            <Icon name="edit" />
                          </button>
                          <button
                            type="button"
                            className="is-danger"
                            disabled={deletingId === asset.id}
                            onClick={() => handleDeleteAsset(asset)}
                            title="删除资产"
                          >
                            <Icon name="trash" />
                          </button>
                        </div>
                      </div>
                      <p className="rx-vault-dna">{asset.prompt_dna || "未填写特征锁定词（仅复用参考图）"}</p>
                      <div className="rx-vault-card-acts">
                        {onApplyAllScenes && (
                          <button
                            type="button"
                            className="sm rx-compact-btn"
                            style={{ flex: 1 }}
                            onClick={() => {
                              onApplyAllScenes(asset);
                              onClose?.();
                            }}
                            title="挂成画布资产节点，并一键连线复用到当前画布全部视频/生图镜头"
                          >
                            <Icon name="link" />
                            <span>应用全镜</span>
                          </button>
                        )}
                        {onAttachToCanvas && (
                          <button
                            type="button"
                            className="ghost sm rx-compact-btn"
                            onClick={() => {
                              onAttachToCanvas(asset);
                              onClose?.();
                            }}
                            title="仅挂入画布为资产节点，自由连线给指定镜头"
                          >
                            <Icon name="plus" />
                            <span>挂入画布</span>
                          </button>
                        )}
                        {onPickAsset && !onAttachToCanvas && (
                          <button
                            type="button"
                            className="sm rx-compact-btn"
                            style={{ flex: 1 }}
                            onClick={() => {
                              onPickAsset(asset);
                              onClose?.();
                            }}
                          >
                            <Icon name="check" />
                            <span>选用此资产</span>
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))
              )}
                  </div>
                  {!loading && filteredItems.length > 0 && (
                    <RichPager
                      compact
                      page={pagedAssets.page}
                      pages={pagedAssets.pages}
                      total={pagedAssets.total}
                      pageSize={pagedAssets.pageSize}
                      pageSizes={[8, 12, 24, 48]}
                      unitLabel="个资产"
                      ariaLabel="资产库分页"
                      onPage={setPage}
                      onPageSize={nextSize => {
                        setPageSize(nextSize);
                        setPage(1);
                      }}
                    />
                  )}
                </>
              );
            })()}
          </div>
        )}
      </div>
    </div>,
    document.body
  );
}
