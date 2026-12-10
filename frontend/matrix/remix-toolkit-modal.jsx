import React, { useState, useEffect, useLayoutEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox } from "../ui/primitives";
import { selectionMarker } from "../ui/motion";
import { matrixApi, matrixToast } from "./constants";

function fmtSecClock(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function RemixToolkitModal({
  open,
  onClose,
  project,
  spec,
  initialTab = "highlights",
  onProjectUpdated,
  onProjectsCreated,
  onOpenProject,
  onSeekVideo,
}) {
  const [tab, setTab] = useState(initialTab || "highlights");
  const tkTabsRef = useRef(null);
  useLayoutEffect(() => {
    if (!open) return undefined;
    return selectionMarker(tkTabsRef.current, "button.active");
  }, [open]);

  // 1. 长片拆高光状态
  const [hlMaxClips, setHlMaxClips] = useState("5");
  const [hlDurPreset, setHlDurPreset] = useState("15-60");
  const [hlSmartCrop, setHlSmartCrop] = useState(true);
  const [hlFocus, setHlFocus] = useState("");
  const [hlLoading, setHlLoading] = useState(false);
  const [hlCreating, setHlCreating] = useState(false);
  const [hlClips, setHlClips] = useState([]);
  const [hlSelectedIds, setHlSelectedIds] = useState([]);
  const [hlSourceDur, setHlSourceDur] = useState(0);

  // 2. 视觉看片写解说状态
  const [vnTone, setVnTone] = useState("story_commentary");
  const [vnLang, setVnLang] = useState("zh");
  const [vnFrames, setVnFrames] = useState("9");
  const [vnInstruction, setVnInstruction] = useState("");
  const [vnBusy, setVnBusy] = useState(false);

  // 3. 本地素材语义配画状态
  const [bmOnlyEmpty, setBmOnlyEmpty] = useState(false);
  const [bmPreferVideo, setBmPreferVideo] = useState(true);
  const [bmBusy, setBmBusy] = useState(false);

  // 4. 多开头钩子裂变状态
  const [fhCount, setFhCount] = useState("3");
  const [fhHint, setFhHint] = useState("");
  const [fhBusy, setFhBusy] = useState(false);
  const [fhResults, setFhResults] = useState([]);
  const [fhCreatedProjects, setFhCreatedProjects] = useState([]);

  useEffect(() => {
    if (!open) return;
    if (initialTab) setTab(initialTab);
  }, [open, initialTab]);

  // 切换工程时清理上个工程残留的高光切片与钩子裂变结果
  useEffect(() => {
    setHlClips([]);
    setHlSelectedIds([]);
    setHlSourceDur(0);
    setFhResults([]);
    setFhCreatedProjects([]);
  }, [project?.id]);

  const anyBusy = hlLoading || hlCreating || vnBusy || bmBusy || fhBusy;

  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape" && !anyBusy) {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, anyBusy, onClose]);

  if (!open) return null;

  const projectId = project?.id;

  const handleAnalyzeHighlights = async () => {
    if (!projectId) {
      matrixToast("请先选择或创建一个二创工程", "info");
      return;
    }
    setHlLoading(true);
    try {
      const [minS, maxS] = hlDurPreset.split("-").map(Number);
      const res = await matrixApi(`/api/remix/projects/${projectId}/highlights/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          max_clips: Number(hlMaxClips || 5),
          min_clip_sec: minS || 15,
          max_clip_sec: maxS || 60,
          focus_instruction: hlFocus.trim(),
        }),
      });
      const list = Array.isArray(res.clips) ? res.clips : [];
      setHlClips(list);
      setHlSelectedIds(list.map(c => c.id));
      setHlSourceDur(Number(res.source_duration_sec || 0));
      if (!list.length) {
        matrixToast("当前素材时长较短，无需拆分为多条切片", "info");
      } else {
        matrixToast(`已识别出 ${list.length} 段高光章节切片`, "ok");
      }
    } catch (err) {
      matrixToast("分析高光章节失败：" + err.message, "err", 5000);
    } finally {
      setHlLoading(false);
    }
  };

  const toggleHlSelect = id => {
    setHlSelectedIds(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]));
  };

  const updateHlClipTitle = (id, newTitle) => {
    setHlClips(prev => prev.map(c => (c.id === id ? { ...c, title: newTitle } : c)));
  };

  const handleCreateHighlightProjects = async () => {
    const picked = hlClips.filter(c => hlSelectedIds.includes(c.id));
    if (!picked.length) {
      matrixToast("请至少勾选 1 条要导出的高光切片", "info");
      return;
    }
    setHlCreating(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/highlights/create-projects`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          clips: picked,
          smart_center_crop: hlSmartCrop,
        }),
      });
      const created = Array.isArray(res.projects) ? res.projects : [];
      matrixToast(`已批量生成 ${created.length} 个独立高光短视频工程！`, "ok", 4200);
      await onProjectsCreated?.(created);
      onClose?.();
    } catch (err) {
      matrixToast("批量生成切片工程失败：" + err.message, "err", 5000);
    } finally {
      setHlCreating(false);
    }
  };

  const handleVisualNarrate = async () => {
    if (!projectId) {
      matrixToast("请先选择或创建一个包含视频/图片素材的工程", "info");
      return;
    }
    setVnBusy(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/visual-narrate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          style_tone: vnTone,
          target_language: vnLang,
          frame_count: Number(vnFrames || 9),
          instruction: vnInstruction.trim(),
          spec,
        }),
      });
      if (res.project) {
        onProjectUpdated?.(res.project, { switchToL2: true });
      }
      const modeHint = res.meta?.used_vision
        ? `已抽帧 ${res.meta.sampled_frames} 格画面完成视觉识片与同步解说创作`
        : "当前渠道为纯文本模型，已按视频时长节奏生成解说分镜";
      matrixToast(modeHint, "ok", 4200);
      onClose?.();
    } catch (err) {
      matrixToast("看片写解说未完成：" + err.message, "err", 5500);
    } finally {
      setVnBusy(false);
    }
  };

  const handleAutoMatchBroll = async () => {
    if (!projectId) {
      matrixToast("请先选择或创建一个二创工程", "info");
      return;
    }
    setBmBusy(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/auto-match-broll`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          only_empty: bmOnlyEmpty,
          prefer_video: bmPreferVideo,
          spec,
        }),
      });
      if (res.project) {
        onProjectUpdated?.(res.project, { switchToL2: true });
      }
      const st = res.stats || {};
      matrixToast(
        `已从本地 ${st.candidate_pool_size || 0} 条素材中为 ${st.matched_scenes || 0} 段分镜自动匹配画面！`,
        "ok",
        4200
      );
      onClose?.();
    } catch (err) {
      matrixToast("智能匹配素材失败：" + err.message, "err", 5000);
    } finally {
      setBmBusy(false);
    }
  };

  const handleFissionHooks = async () => {
    if (!projectId) {
      matrixToast("请先选择或创建一个二创工程", "info");
      return;
    }
    setFhBusy(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/fission-hooks`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          variant_count: Number(fhCount || 3),
          angle_hint: fhHint.trim(),
          create_projects: true,
          spec,
        }),
      });
      const created = Array.isArray(res.created_projects) ? res.created_projects : [];
      setFhResults(res.variants || []);
      setFhCreatedProjects(created);
      matrixToast(`已裂变创建 ${created.length} 个不同黄金钩子工程，可直接点击下方卡片打开！`, "ok", 4500);
      await onProjectsCreated?.(created, { stayOnCurrent: true });
    } catch (err) {
      matrixToast("多钩子裂变失败：" + err.message, "err", 5000);
    } finally {
      setFhBusy(false);
    }
  };

  return createPortal(
    <div
      className="mx-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="视频创作工具箱"
      onClick={e => { if (e.target === e.currentTarget && !anyBusy) onClose?.(); }}
    >
      <div className="mx-modal-card rx-toolkit-modal">
        <div className="mx-modal-head">
          <h3><Icon name="grid" /> 创作工具箱 · 批量拆条 / 视觉解说 / 智能配画 / 钩子裂变</h3>
          <button type="button" className="ghost sm" disabled={anyBusy} onClick={onClose} aria-label="关闭"><Icon name="x" /></button>
        </div>

        <div className="rx-tk-tabs" ref={tkTabsRef} role="tablist" aria-label="工具箱功能页签">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "highlights"}
            className={tab === "highlights" ? "active" : ""}
            onClick={() => setTab("highlights")}
          >
            <Icon name="bolt" />
            <span>长片拆高光</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "visual_narrate"}
            className={tab === "visual_narrate" ? "active" : ""}
            onClick={() => setTab("visual_narrate")}
          >
            <Icon name="eye" />
            <span>看片写解说</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "broll_match"}
            className={tab === "broll_match" ? "active" : ""}
            onClick={() => setTab("broll_match")}
          >
            <Icon name="library" />
            <span>智能配素材</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "hook_fission"}
            className={tab === "hook_fission" ? "active" : ""}
            onClick={() => setTab("hook_fission")}
          >
            <Icon name="layers" />
            <span>多钩子裂变</span>
          </button>
        </div>

        <div className="rx-tk-body stack" style={{ gap: "12px", maxHeight: "68vh", overflowY: "auto", paddingRight: "4px" }}>
          {tab === "highlights" && (
            <>
              <div className="rx-tk-desc">
                自动扫描播客、访谈、课程、直播回放等长视频，按信息密度与完播潜力（0–100 分）切分高光章节，一键拆成多条独立短视频工程。
              </div>
              <div className="form-grid">
                <div className="form-field" style={{ margin: 0 }}>
                  <label>最多提取高光条数</label>
                  <SelectBox
                    full
                    value={hlMaxClips}
                    onChange={setHlMaxClips}
                    options={[
                      { value: "3", label: "精选 Top 3 条" },
                      { value: "5", label: "精选 Top 5 条（推荐）" },
                      { value: "8", label: "批量拆出 8 条" },
                      { value: "10", label: "批量拆出 10 条" },
                    ]}
                  />
                </div>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>单条目标时长窗口</label>
                  <SelectBox
                    full
                    value={hlDurPreset}
                    onChange={setHlDurPreset}
                    options={[
                      { value: "12-35", label: "12 ~ 35 秒（快节奏短视频）" },
                      { value: "15-60", label: "15 ~ 60 秒（黄金完播区间）" },
                      { value: "35-90", label: "35 ~ 90 秒（深度观点切片）" },
                      { value: "60-150", label: "60 ~ 150 秒（中长叙事章节）" },
                    ]}
                  />
                </div>
              </div>

              <div className="form-field" style={{ margin: 0 }}>
                <label>高光筛选侧重点（选填）</label>
                <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                  <input
                    value={hlFocus}
                    onChange={e => setHlFocus(e.target.value)}
                    placeholder="例如：优先提取实操步骤、真实案例数据或反常识金句…"
                  />
                  <button type="button" disabled={hlLoading || !projectId} onClick={handleAnalyzeHighlights} style={{ flexShrink: 0 }}>
                    <Icon name="scan" />
                    <span>{hlLoading ? "正在扫描…" : "扫描高光章节"}</span>
                  </button>
                </div>
              </div>

              <label className="rx-inline-switch">
                <input type="checkbox" checked={hlSmartCrop} onChange={e => setHlSmartCrop(e.target.checked)} />
                <span>横屏转竖屏时自动识别每段人物/主体横向位置并居中校准</span>
              </label>

              {hlClips.length > 0 && (
                <div className="rx-tk-clip-list">
                  <div className="rx-tk-list-head">
                    <span>共识别 {hlClips.length} 段高光（源片总长 {fmtSecClock(hlSourceDur)}）· 已选 {hlSelectedIds.length} 段</span>
                    <button
                      type="button"
                      className="ghost sm rx-compact-btn"
                      onClick={() => setHlSelectedIds(hlSelectedIds.length === hlClips.length ? [] : hlClips.map(c => c.id))}
                    >
                      {hlSelectedIds.length === hlClips.length ? "取消全选" : "全选"}
                    </button>
                  </div>
                  {hlClips.map(clip => {
                    const checked = hlSelectedIds.includes(clip.id);
                    const durS = Math.max(1, Math.round((clip.end_sec || 0) - (clip.start_sec || 0)));
                    return (
                      <div key={clip.id} className={`rx-tk-clip-card ${checked ? "is-selected" : ""}`}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleHlSelect(clip.id)}
                          style={{ width: "auto", minHeight: 0, marginTop: "4px" }}
                        />
                        <div className="rx-tk-clip-main">
                          <div className="rx-tk-clip-top">
                            <span className="rx-tk-score">{clip.score} 分</span>
                            <span className="rx-tk-time">
                              {fmtSecClock(clip.start_sec)} – {fmtSecClock(clip.end_sec)}（{durS}s）
                            </span>
                            {onSeekVideo && (
                              <button
                                type="button"
                                className="ghost sm rx-compact-btn"
                                onClick={() => {
                                  onSeekVideo(clip.start_sec);
                                  matrixToast(`已将预览舞台定位至 ${fmtSecClock(clip.start_sec)} 试看播放`, "info", 2200);
                                }}
                                title="在左侧预览窗定位到此时间点"
                              >
                                <Icon name="play" />
                                <span>试看起点</span>
                              </button>
                            )}
                          </div>
                          <input
                            value={clip.title}
                            onChange={e => updateHlClipTitle(clip.id, e.target.value)}
                            placeholder="切片标题"
                          />
                          {clip.hook_line && <p className="rx-tk-hook">「{clip.hook_line}」</p>}
                          {clip.reason && <span className="mut" style={{ fontSize: "11.5px" }}>{clip.reason}</span>}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          )}

          {tab === "visual_narrate" && (
            <>
              <div className="rx-tk-desc">
                专为<b>无口播纯画面素材、产品实拍、风景空镜、剧集/纪录片段</b>设计：自动抽取关键帧生成时间码九宫格拼图，识别每格画面动作并创作卡准秒数的分镜与解说词。
              </div>
              <div className="form-grid">
                <div className="form-field" style={{ margin: 0 }}>
                  <label>解说文风与叙事口吻</label>
                  <SelectBox
                    full
                    value={vnTone}
                    onChange={setVnTone}
                    options={[
                      { value: "story_commentary", label: "沉浸故事解说（悬念开篇 + 细节推进）" },
                      { value: "product_review", label: "真实好物种草（聚焦画面细节与使用体验）" },
                      { value: "knowledge_explain", label: "干货步骤拆解（按演示画面分步讲解）" },
                      { value: "cinematic_vlog", label: "电影感第一人称旁白（克制留白叙事）" },
                    ]}
                  />
                </div>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>配音语种与抽帧密度</label>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
                    <SelectBox
                      full
                      value={vnLang}
                      onChange={setVnLang}
                      options={[
                        { value: "zh", label: "中文口播" },
                        { value: "en", label: "English (双语)" },
                        { value: "ja", label: "日本語 (双语)" },
                        { value: "es", label: "Español (双语)" },
                        { value: "ko", label: "한국어 (双语)" },
                      ]}
                    />
                    <SelectBox
                      full
                      value={vnFrames}
                      onChange={setVnFrames}
                      options={[
                        { value: "6", label: "6 帧快速拼图" },
                        { value: "9", label: "9 帧精细九宫格" },
                      ]}
                    />
                  </div>
                </div>
              </div>
              <div className="form-field" style={{ margin: 0 }}>
                <label>补充背景信息或专有名词说明（选填）</label>
                <textarea
                  rows={3}
                  value={vnInstruction}
                  onChange={e => setVnInstruction(e.target.value)}
                  placeholder="例如：这是新款便携咖啡机的户外实拍素材，重点突出 3 秒出液、丰富油脂和易清洗，结尾引导看主页橱窗…"
                />
              </div>
            </>
          )}

          {tab === "broll_match" && (
            <>
              <div className="rx-tk-desc">
                根据当前分镜台本中每段的<b>口播台词、小标题与跟拍提示</b>，自动检索本地素材中心（监控入库、关键词采集、链接下载及 B-Roll 目录）中的视频与高清图，智能去重铺满画面轨道。
              </div>
              <div className="stack" style={{ gap: "8px" }}>
                <label className="rx-inline-switch">
                  <input type="checkbox" checked={bmOnlyEmpty} onChange={e => setBmOnlyEmpty(e.target.checked)} />
                  <span>仅填充空白待拍槽位 / 字卡镜头（保留我已手动放好的实拍片段不变）</span>
                </label>
                <label className="rx-inline-switch">
                  <input type="checkbox" checked={bmPreferVideo} onChange={e => setBmPreferVideo(e.target.checked)} />
                  <span>优先选用动态视频片段（无匹配视频时再使用静态图片 + 推拉动效）</span>
                </label>
              </div>
            </>
          )}

          {tab === "hook_fission" && (
            <>
              <div className="rx-tk-desc">
                固定中后段核心干货画面与台词不变，自动派生多组不同切入角度的<b>黄金前 3 秒开篇钩子 + 顶部标题框 + 左上角标</b>，快速生成多版本赛马测试成片。
              </div>
              <div className="form-grid">
                <div className="form-field" style={{ margin: 0 }}>
                  <label>裂变生成工程数量</label>
                  <SelectBox
                    full
                    value={fhCount}
                    onChange={setFhCount}
                    options={[
                      { value: "2", label: "生成 2 个差异化钩子版本 (A/B)" },
                      { value: "3", label: "生成 3 个差异化钩子版本（推荐）" },
                      { value: "4", label: "生成 4 个差异化钩子版本" },
                      { value: "5", label: "生成 5 个差异化钩子版本" },
                    ]}
                  />
                </div>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>目标受众或切入方向（选填）</label>
                  <input
                    value={fhHint}
                    onChange={e => setFhHint(e.target.value)}
                    placeholder="例如：面向跨境电商卖家，突出降本与防坑…"
                  />
                </div>
              </div>

              {fhResults.length > 0 && (
                <div className="rx-tk-clip-list">
                  <div className="rx-tk-list-head">
                    <span>✓ 已成功创建以下 {fhResults.length} 个独立钩子工程（点右侧直接切过去编辑或渲染）</span>
                  </div>
                  {fhResults.map((v, idx) => {
                    const matchedProj = fhCreatedProjects[idx];
                    return (
                      <div key={v.index ?? idx} className="rx-tk-clip-card is-selected">
                        <div className="rx-tk-clip-main">
                          <div className="rx-tk-clip-top">
                            <span className="rx-tk-score">{v.style_tag}</span>
                            <b>{v.header_title}</b>
                            {matchedProj?.id && onOpenProject && (
                              <button
                                type="button"
                                className="ghost sm rx-compact-btn"
                                style={{ marginLeft: "auto" }}
                                onClick={() => onOpenProject(matchedProj.id)}
                              >
                                <Icon name="external" />
                                <span>打开工程</span>
                              </button>
                            )}
                          </div>
                          <p className="rx-tk-hook">前 3 秒钩子：「{v.opening_narration}」</p>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          )}
        </div>

        <div className="mx-modal-foot">
          <button type="button" className="ghost" disabled={anyBusy} onClick={onClose}>关闭</button>
          <div style={{ display: "flex", gap: "8px", marginLeft: "auto" }}>
            {tab === "highlights" && (
              <button
                type="button"
                disabled={hlCreating || !hlSelectedIds.length}
                onClick={handleCreateHighlightProjects}
              >
                <Icon name="check" />
                <span>
                  {hlCreating
                    ? "正在创建工程…"
                    : `批量生成 ${hlSelectedIds.length || 0} 个独立短视频工程`}
                </span>
              </button>
            )}
            {tab === "visual_narrate" && (
              <button type="button" disabled={vnBusy || !projectId} onClick={handleVisualNarrate}>
                <Icon name="sparkles" />
                <span>{vnBusy ? "正在抽帧识片撰稿…" : "抽帧看片并生成解说分镜"}</span>
              </button>
            )}
            {tab === "broll_match" && (
              <button type="button" disabled={bmBusy || !projectId} onClick={handleAutoMatchBroll}>
                <Icon name="check" />
                <span>{bmBusy ? "正在检索配画…" : "一键语义匹配本地素材"}</span>
              </button>
            )}
            {tab === "hook_fission" && (
              <button type="button" disabled={fhBusy || !projectId} onClick={handleFissionHooks}>
                <Icon name="bolt" />
                <span>{fhBusy ? "正在裂变生成…" : `一键裂变 ${fhCount} 个钩子工程`}</span>
              </button>
            )}
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
