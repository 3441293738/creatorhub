import React, { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../ui/primitives";
import { reveal, selectionMarker } from "../ui/motion";
import { fmtShortTime, matrixApi, matrixToast, PF_MAP } from "./constants";

const HISTORY_KEY = "creatorhub-link-convert-history-v1";
const MAX_HISTORY = 24;

const MODES = [
  { id: "auto", label: "智能互转", hint: "小红书 / xhslink 短链 → 海外小红书；海外小红书 → 国内小红书；其他短链自动展开" },
  { id: "rednote", label: "转为海外小红书", hint: "统一展开并转化为 www.rednote.com/{zh|en}/... 标准链接" },
  { id: "xhs", label: "转为国内小红书", hint: "统一展开并转化为 www.xiaohongshu.com/... 标准链接" },
  { id: "expand", label: "仅展开短链", hint: "清洗整段分享文案、展开平台短链，同时保留双端链接对照" },
];

const MODE_MAP = Object.fromEntries(MODES.map(m => [m.id, m]));

function readHistory() {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.slice(0, MAX_HISTORY) : [];
  } catch (e) {
    return [];
  }
}

function writeHistory(rows) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify((rows || []).slice(0, MAX_HISTORY)));
  } catch (e) {}
}

async function copyText(text, label = "已复制") {
  const val = String(text || "").trim();
  if (!val) return false;
  if (typeof window.copyTextValue === "function") {
    return window.copyTextValue(val, label);
  }
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(val);
      matrixToast(label, "ok", 1800);
      return true;
    }
  } catch (e) {}
  try {
    const ta = document.createElement("textarea");
    ta.value = val;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    matrixToast(ok ? label : "复制失败，请手动复制", ok ? "ok" : "err", 1800);
    return ok;
  } catch (e) {
    matrixToast("复制失败，请手动复制", "err", 2200);
    return false;
  }
}

function handoffToMonitor(targetPlatform, url, kind) {
  const pf = targetPlatform === "rednote" ? "rednote" : "xhs";
  if (typeof window.switchPlatform === "function") {
    window.switchPlatform(pf);
  }
  const tab = kind === "monitor" ? "monitors" : "comments";
  if (typeof window.switchTab === "function") {
    window.switchTab(tab, true);
  }
  setTimeout(() => {
    window.CreatorHubWorkbench?.openComposer?.(tab);
    setTimeout(() => {
      const fieldId = tab === "monitors" ? "t-url" : "w-url";
      const input = document.getElementById(fieldId);
      if (input) {
        input.value = url;
        input.dataset.wbEdited = "true";
        input.focus();
      }
      if (tab === "monitors" && typeof window.normalizeMonitorTarget === "function") {
        window.normalizeMonitorTarget(null, { quiet: true });
      } else if (tab === "comments" && typeof window.normalizeWatchTarget === "function") {
        window.normalizeWatchTarget(null, { quiet: true });
      }
    }, 60);
  }, 80);
}

function handoffToShareDownload(url) {
  if (typeof window.switchTab === "function") {
    window.switchTab("share-download", true);
  }
  setTimeout(() => {
    const ta = document.getElementById("sd-text");
    if (ta) {
      ta.value = url;
      ta.focus();
    }
    if (typeof window.parseShareLinks === "function") {
      window.parseShareLinks(null, { quiet: true, skipAutoConvert: true });
    }
  }, 60);
}

export function LinkConverterStudio({ ctx }) {
  const isActive = ctx?.tab === "link-convert";
  const [mode, setMode] = useState("auto");
  const [rawInput, setRawInput] = useState("");
  const [keepToken, setKeepToken] = useState(true);
  const [autoOnPaste, setAutoOnPaste] = useState(true);
  const [rednoteLocale, setRednoteLocale] = useState("zh");
  const [busy, setBusy] = useState(false);
  const [response, setResponse] = useState(null);
  const [copiedKey, setCopiedKey] = useState("");
  const [history, setHistory] = useState(() => readHistory());

  const segRef = useRef(null);
  const localeSegRef = useRef(null);
  const resultsRef = useRef(null);
  const copyTimerRef = useRef(null);
  const textareaRef = useRef(null);

  useEffect(() => {
    if (!isActive) return undefined;
    const cleanMode = segRef.current ? selectionMarker(segRef.current, "button.active") : null;
    const cleanLoc = localeSegRef.current ? selectionMarker(localeSegRef.current, "button.active") : null;
    return () => {
      cleanMode?.();
      cleanLoc?.();
    };
  }, [isActive]);

  useEffect(() => () => clearTimeout(copyTimerRef.current), []);

  const flashCopied = key => {
    clearTimeout(copyTimerRef.current);
    setCopiedKey(key);
    copyTimerRef.current = setTimeout(() => setCopiedKey(""), 1600);
  };

  const handleCopy = async (key, text, label = "已复制链接") => {
    const ok = await copyText(text, label);
    if (ok) flashCopied(key);
  };

  const runConvert = async (textOverride = null, modeOverride = null, localeOverride = null, keepTokenOverride = null) => {
    const inputText = String(textOverride !== null ? textOverride : rawInput).trim();
    if (!inputText) {
      matrixToast("请先粘贴一条或多条链接、分享文案或 24 位 ID", "err");
      textareaRef.current?.focus();
      return;
    }
    const effMode = modeOverride || mode;
    const effLocale = localeOverride || rednoteLocale;
    const effKeepToken = keepTokenOverride !== null ? keepTokenOverride : keepToken;

    setBusy(true);
    try {
      const res = await matrixApi("/api/links/convert", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          raw_input: inputText,
          target_platform: effMode,
          keep_xsec_token: effKeepToken,
          rednote_locale: effLocale,
          limit: 30,
        }),
      });
      setResponse(res);
      if (resultsRef.current) reveal(resultsRef.current, "y", 1);

      const okItems = (res?.items || []).filter(it => it.ok && it.converted_url);
      if (okItems.length) {
        const stamp = new Date().toISOString();
        const nextEntries = okItems.map(it => ({
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          at: stamp,
          original_url: it.original_url,
          converted_url: it.converted_url,
          xhs_url: it.xhs_url || "",
          rednote_url: it.rednote_url || "",
          source_label: it.source_label || it.source_platform_name || "",
          target_platform: it.target_platform || "",
          target_platform_name: it.target_platform_name || "",
          kind_label: it.kind_label || "",
          target_kind: it.target_kind || "unknown",
          item_id: it.item_id || "",
          has_xsec_token: Boolean(it.has_xsec_token),
        }));
        setHistory(prev => {
          const seen = new Set(nextEntries.map(x => `${x.original_url}=>${x.converted_url}`));
          const merged = [
            ...nextEntries,
            ...prev.filter(x => !seen.has(`${x.original_url}=>${x.converted_url}`)),
          ].slice(0, MAX_HISTORY);
          writeHistory(merged);
          return merged;
        });
        matrixToast(
          res.count === 1
            ? (okItems[0].summary || "链接转化完成")
            : `转化完成：成功 ${res.success_count} 条${res.failed_count ? `，失败 ${res.failed_count} 条` : ""}`,
          res.failed_count ? "info" : "ok",
          2400
        );
      } else {
        matrixToast(res?.error || "未转化出有效链接", "err", 3600);
      }
    } catch (err) {
      matrixToast("转化失败：" + err.message, "err");
    } finally {
      setBusy(false);
    }
  };

  const handlePaste = e => {
    if (!autoOnPaste) return;
    const pasted = e.clipboardData?.getData("text") || "";
    if (!pasted.trim()) return;
    const looksLikeLinkOrId = /https?:\/\/|xhslink\.com|xiaohongshu\.com|rednote\.com|rednote\.link|\b[0-9a-f]{24}\b/i.test(pasted);
    if (!looksLikeLinkOrId) return;
    setTimeout(() => {
      const nextVal = textareaRef.current?.value ?? pasted;
      if (nextVal.trim()) runConvert(nextVal);
    }, 30);
  };

  const handlePasteFromClipboard = async () => {
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.readText !== "function") {
        matrixToast("当前环境不支持读取剪贴板，请直接在输入框按 Ctrl+V 粘贴", "info");
        textareaRef.current?.focus();
        return;
      }
      const clip = (await navigator.clipboard.readText()) || "";
      if (!clip.trim()) {
        matrixToast("剪贴板为空，请先复制链接或分享文案", "info");
        return;
      }
      setRawInput(clip);
      await runConvert(clip);
    } catch (err) {
      matrixToast("无法读取剪贴板，请直接按 Ctrl+V 粘贴", "info");
      textareaRef.current?.focus();
    }
  };

  const handleClear = () => {
    setRawInput("");
    setResponse(null);
    textareaRef.current?.focus();
  };

  const items = Array.isArray(response?.items) ? response.items : [];
  const okItems = useMemo(() => items.filter(it => it.ok && it.converted_url), [items]);
  const allRednoteUrls = useMemo(
    () => okItems.map(it => it.rednote_url).filter(Boolean),
    [okItems]
  );
  const allXhsUrls = useMemo(
    () => okItems.map(it => it.xhs_url).filter(Boolean),
    [okItems]
  );

  return (
    <div className="lc-shell">
      <div className="lc-card lc-composer-card">
        <div className="lc-head">
          <div className="lc-head-copy">
            <span className="lc-head-ic" aria-hidden="true"><Icon name="link" /></span>
            <div>
              <h2>跨端链接转化与短链展开</h2>
              <p>{MODE_MAP[mode]?.hint}</p>
            </div>
          </div>
          <div className="lc-mode-seg mx-view-seg" ref={segRef} role="tablist" aria-label="转化方向">
            {MODES.map(m => (
              <button
                key={m.id}
                type="button"
                role="tab"
                aria-selected={mode === m.id}
                className={mode === m.id ? "active" : ""}
                onClick={() => setMode(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <div className="lc-input-wrap">
          <div className="lc-input-label-row">
            <label htmlFor="lc-raw-input">源链接 / 整段分享文案 / 24 位 ID（支持多条批量粘贴）</label>
            <div className="lc-quick-tools">
              <button type="button" className="ghost sm" onClick={handlePasteFromClipboard} disabled={busy}>
                <Icon name="copy" />粘贴并转化
              </button>
              <button type="button" className="ghost sm" onClick={handleClear} disabled={busy && !rawInput}>
                <Icon name="x" />清空
              </button>
            </div>
          </div>
          <textarea
            ref={textareaRef}
            id="lc-raw-input"
            className="lc-textarea"
            rows={4}
            value={rawInput}
            onChange={e => setRawInput(e.target.value)}
            onPaste={handlePaste}
            onKeyDown={e => {
              if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                e.preventDefault();
                runConvert();
              }
            }}
            placeholder={"粘贴单条或多条链接、完整分享文案或 24 位 ID（Ctrl / ⌘ + Enter 快速转化）\n示例：https://xhslink.com/o/6n80DEudDAj\n示例：https://www.xiaohongshu.com/explore/67f...?xsec_token=..."}
          />
        </div>

        <div className="lc-options-bar">
          <div className="lc-options-left">
            <label className="switch-row lc-switch">
              <input type="checkbox" checked={keepToken} onChange={e => setKeepToken(e.target.checked)} />
              <span className="switch-copy">
                <b>保留 xsec_token</b>
                <span>防止笔记或主页 404</span>
              </span>
            </label>
            <label className="switch-row lc-switch">
              <input type="checkbox" checked={autoOnPaste} onChange={e => setAutoOnPaste(e.target.checked)} />
              <span className="switch-copy">
                <b>粘贴自动转化</b>
                <span>贴入链接立即识别</span>
              </span>
            </label>
            <div className="lc-locale-group" aria-label="海外小红书路径语言">
              <span className="lc-locale-label">Rednote 前缀</span>
              <div className="lc-locale-seg mx-view-seg" ref={localeSegRef}>
                <button
                  type="button"
                  className={rednoteLocale === "zh" ? "active" : ""}
                  onClick={() => setRednoteLocale("zh")}
                  title="生成 www.rednote.com/zh/... 链接（推荐，中文 SSR 稳定返回 200）"
                >
                  /zh
                </button>
                <button
                  type="button"
                  className={rednoteLocale === "en" ? "active" : ""}
                  onClick={() => setRednoteLocale("en")}
                  title="生成 www.rednote.com/en/... 英文路径链接"
                >
                  /en
                </button>
              </div>
            </div>
          </div>

          <div className="lc-options-actions">
            <button type="button" onClick={() => runConvert()} disabled={busy || !rawInput.trim()}>
              {busy ? <span className="spin" /> : <Icon name="bolt" />}
              <span>{busy ? "转化中…" : "开始转化"}</span>
            </button>
          </div>
        </div>
      </div>

      {!response && (
        <div className="lc-card lc-guide-card">
          <div className="lc-results-head">
            <div className="lc-results-title">
              <h3>支持格式与互通说明</h3>
              <span className="lc-count-pill">小红书 ↔ 海外小红书</span>
            </div>
          </div>
          <div className="lc-result-group lc-guide-group">
            <div className="lc-guide-row">
              <span className="lc-guide-ic" aria-hidden="true"><Icon name="bolt" /></span>
              <div className="lc-guide-copy">
                <b>App 分享短链自动展开</b>
                <span>支持 <code>xhslink.com/...</code>、<code>rednote.link/...</code> 及整段含中文/表情的分享文案，逐跳展开并保留 <code>xsec_token</code>。</span>
              </div>
            </div>
            <div className="lc-guide-row">
              <span className="lc-guide-ic" aria-hidden="true"><Icon name="link" /></span>
              <div className="lc-guide-copy">
                <b>笔记与创作者主页双向互转</b>
                <span>兼容 <code>xiaohongshu.com/explore/...</code>、<code>/user/profile/...</code> 与 <code>rednote.com/zh/discovery/item/...</code>，自动补全 <code>/zh/</code> 前缀避免 CDN 跳回国内站。</span>
              </div>
            </div>
            <div className="lc-guide-row">
              <span className="lc-guide-ic" aria-hidden="true"><Icon name="sparkles" /></span>
              <div className="lc-guide-copy">
                <b>全站输入框已同步原地互通</b>
                <span>在「评论监控」「主页作品监控」「增长监控」与「链接下载」中直接粘贴对方平台或短链即可自动转化，无需每次手动来这里中转。</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {response && (
        <div className="lc-card lc-results-card" ref={resultsRef}>
          <div className="lc-results-head">
            <div className="lc-results-title">
              <h3>转化结果</h3>
              <span className="lc-count-pill">
                共 {response.count || 0} 条 · 成功 {response.success_count || 0}
                {response.failed_count ? ` · 失败 ${response.failed_count}` : ""}
              </span>
            </div>
            {okItems.length > 0 && (
              <div className="lc-batch-actions">
                <button
                  type="button"
                  className="ghost sm"
                  onClick={() => handleCopy("batch-all", okItems.map(it => it.converted_url).join("\n"), `已复制 ${okItems.length} 条结果链接`)}
                >
                  <Icon name={copiedKey === "batch-all" ? "check" : "copy"} />
                  {copiedKey === "batch-all" ? "已复制全部" : `复制全部结果 (${okItems.length})`}
                </button>
                {allRednoteUrls.length > 1 && (
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => handleCopy("batch-rn", allRednoteUrls.join("\n"), `已复制 ${allRednoteUrls.length} 条海外小红书链接`)}
                  >
                    <Icon name={copiedKey === "batch-rn" ? "check" : "copy"} />
                    复制全部海外版
                  </button>
                )}
                {allXhsUrls.length > 1 && (
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => handleCopy("batch-xhs", allXhsUrls.join("\n"), `已复制 ${allXhsUrls.length} 条国内小红书链接`)}
                  >
                    <Icon name={copiedKey === "batch-xhs" ? "check" : "copy"} />
                    复制全部国内版
                  </button>
                )}
              </div>
            )}
          </div>

          {items.length === 0 ? (
            <div className="lc-empty-error">
              <Icon name="alert" />
              <span>{response.error || "未识别到可转化的链接"}</span>
            </div>
          ) : (
            <div className="lc-result-group">
              {items.map((item, idx) => {
                const rowKey = `item-${idx}`;
                const targetColor = PF_MAP[item.target_platform]?.color || "var(--acc)";
                return (
                  <div key={rowKey} className={`lc-result-item ${item.ok ? "" : "is-error"}`}>
                    <div className="lc-item-meta">
                      <span className="lc-idx">#{idx + 1}</span>
                      <span className="lc-dir-pill" style={{ "--lc-pf": targetColor }}>
                        {item.source_label || item.source_platform_name}
                        <span aria-hidden="true">→</span>
                        <b>{item.target_platform_name}</b>
                      </span>
                      {item.kind_label && <span className="lc-tag">{item.kind_label}</span>}
                      {item.short_expanded && <span className="lc-tag is-info">短链已展开</span>}
                      {item.convertible_pair && (
                        <span className={`lc-tag ${item.has_xsec_token ? "is-ok" : "is-warn"}`}>
                          {item.has_xsec_token ? "已保留 xsec_token" : "未含 xsec_token"}
                        </span>
                      )}
                      {item.item_id && (
                        <button
                          type="button"
                          className="lc-id-chip"
                          title="点击复制 24 位 ID"
                          onClick={() => handleCopy(`${rowKey}-id`, item.item_id, "已复制 24 位 ID")}
                        >
                          <span>ID: {item.item_id}</span>
                          <Icon name={copiedKey === `${rowKey}-id` ? "check" : "copy"} />
                        </button>
                      )}
                    </div>

                    {!item.ok ? (
                      <div className="lc-item-error">
                        <div className="lc-orig-line">源链接：<code>{item.original_url}</code></div>
                        <p><Icon name="alert" />{item.error || "转化失败"}</p>
                      </div>
                    ) : (
                      <>
                        {item.summary && <p className="lc-item-summary">{item.summary}</p>}
                        <div className="lc-url-bar">
                          <code className="lc-url-code">{item.converted_url}</code>
                          <div className="lc-url-actions">
                            <button
                              type="button"
                              className="sm"
                              onClick={() => handleCopy(`${rowKey}-main`, item.converted_url, "已复制转化后的链接")}
                            >
                              <Icon name={copiedKey === `${rowKey}-main` ? "check" : "copy"} />
                              {copiedKey === `${rowKey}-main` ? "已复制" : "复制"}
                            </button>
                            <a
                              className="ghost sm lc-ext-link"
                              href={item.converted_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              title="在浏览器新标签页打开"
                              aria-label="在新标签页打开"
                            >
                              <Icon name="external" />
                            </a>
                          </div>
                        </div>

                        {item.convertible_pair && item.target_kind !== "ambiguous" && (() => {
                          const altIsXhs = item.target_platform === "rednote";
                          const altUrl = altIsXhs ? item.xhs_url : item.rednote_url;
                          const altLabel = altIsXhs ? "国内小红书对照" : "海外小红书对照";
                          const altKey = `${rowKey}-${altIsXhs ? "xhs" : "rn"}`;
                          if (!altUrl || altUrl === item.converted_url) return null;
                          return (
                            <div className="lc-pair-grid">
                              <div className="lc-pair-row">
                                <span className="lc-pair-lbl">{altLabel}</span>
                                <code>{altUrl}</code>
                                <button
                                  type="button"
                                  className="ghost sm"
                                  onClick={() => handleCopy(altKey, altUrl, `已复制${altIsXhs ? "国内" : "海外"}小红书链接`)}
                                >
                                  <Icon name={copiedKey === altKey ? "check" : "copy"} />
                                  {copiedKey === altKey ? "已复制" : "复制"}
                                </button>
                              </div>
                            </div>
                          );
                        })()}

                        {item.target_kind === "ambiguous" && (
                          <div className="lc-pair-grid">
                            <div className="lc-pair-row">
                              <span className="lc-pair-lbl">海外笔记</span>
                              <code>{item.rednote_url}</code>
                              <button type="button" className="ghost sm" onClick={() => handleCopy(`${rowKey}-rn-n`, item.rednote_url, "已复制海外笔记链接")}>
                                <Icon name={copiedKey === `${rowKey}-rn-n` ? "check" : "copy"} />复制
                              </button>
                            </div>
                            <div className="lc-pair-row">
                              <span className="lc-pair-lbl">海外主页</span>
                              <code>{item.profile_rednote_url}</code>
                              <button type="button" className="ghost sm" onClick={() => handleCopy(`${rowKey}-rn-u`, item.profile_rednote_url, "已复制海外主页链接")}>
                                <Icon name={copiedKey === `${rowKey}-rn-u` ? "check" : "copy"} />复制
                              </button>
                            </div>
                            <div className="lc-pair-row">
                              <span className="lc-pair-lbl">国内笔记</span>
                              <code>{item.xhs_url}</code>
                              <button type="button" className="ghost sm" onClick={() => handleCopy(`${rowKey}-xhs-n`, item.xhs_url, "已复制国内笔记链接")}>
                                <Icon name={copiedKey === `${rowKey}-xhs-n` ? "check" : "copy"} />复制
                              </button>
                            </div>
                            <div className="lc-pair-row">
                              <span className="lc-pair-lbl">国内主页</span>
                              <code>{item.profile_xhs_url}</code>
                              <button type="button" className="ghost sm" onClick={() => handleCopy(`${rowKey}-xhs-u`, item.profile_xhs_url, "已复制国内主页链接")}>
                                <Icon name={copiedKey === `${rowKey}-xhs-u` ? "check" : "copy"} />复制
                              </button>
                            </div>
                          </div>
                        )}

                        <div className="lc-handoff-bar">
                          <span className="lc-handoff-caption">直接带入工作台</span>
                          {item.convertible_pair && item.target_kind !== "ambiguous" && (
                            <>
                              <button
                                type="button"
                                className="ghost sm"
                                onClick={() => handoffToMonitor(item.target_platform, item.converted_url, "comments")}
                              >
                                <Icon name="msg" />去{item.target_platform_name}评论监控
                              </button>
                              {item.target_kind === "user" && (
                                <button
                                  type="button"
                                  className="ghost sm"
                                  onClick={() => handoffToMonitor(item.target_platform, item.converted_url, "monitor")}
                                >
                                  <Icon name="target" />去{item.target_platform_name}主页监控
                                </button>
                              )}
                              {item.target_kind === "video" && (
                                <button
                                  type="button"
                                  className="ghost sm"
                                  onClick={() => handoffToShareDownload(item.converted_url)}
                                >
                                  <Icon name="download" />去链接下载
                                </button>
                              )}
                            </>
                          )}
                          {!item.convertible_pair && (
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => handoffToShareDownload(item.converted_url)}
                            >
                              <Icon name="download" />去链接下载
                            </button>
                          )}
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {history.length > 0 && (
        <div className="lc-card lc-history-card">
          <div className="lc-results-head">
            <div className="lc-results-title">
              <h3>最近转化记录</h3>
              <span className="lc-count-pill">{history.length} 条</span>
            </div>
            <button
              type="button"
              className="ghost sm"
              onClick={() => {
                setHistory([]);
                writeHistory([]);
                matrixToast("已清空本地转化记录", "ok", 1800);
              }}
            >
              <Icon name="trash" />清空记录
            </button>
          </div>
          <div className="lc-result-group lc-history-group">
            {history.map(entry => (
              <div key={entry.id} className="lc-history-row">
                <div className="lc-history-main">
                  <div className="lc-history-top">
                    <span className="lc-tag">{entry.source_label || "链接"} → {entry.target_platform_name || "目标"}</span>
                    {entry.kind_label && <span className="lc-tag">{entry.kind_label}</span>}
                    <span className="lc-history-time">{fmtShortTime(entry.at)}</span>
                  </div>
                  <code className="lc-history-url">{entry.converted_url}</code>
                </div>
                <div className="lc-history-actions">
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => handleCopy(`hist-${entry.id}`, entry.converted_url, "已复制历史转化链接")}
                  >
                    <Icon name={copiedKey === `hist-${entry.id}` ? "check" : "copy"} />
                    {copiedKey === `hist-${entry.id}` ? "已复制" : "复制"}
                  </button>
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => {
                      setRawInput(entry.original_url);
                      textareaRef.current?.focus();
                    }}
                    title="把源链接填回输入框重新转化"
                  >
                    复用
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
