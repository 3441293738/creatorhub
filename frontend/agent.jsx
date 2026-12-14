import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon, Tabs, SelectBox } from "./ui/primitives";
import { reducedMotion, selectionMarker } from "./ui/motion";
import { ModelDirectory, ModelPicker } from "./agent-models";
import { ChannelList, channelName } from "./agent-channels";
import { ChatMessages, ConversationUsage } from "./agent-chat";
import { MediaLibraryPicker } from "./agent-media-picker";
import { PublishMedia, fileName } from "./matrix/publish-media";
import { PlatformCopy, PublishDelivery, PublishFields } from "./matrix/publish-editor";
import { PublishPreflight, usePublishPreflight, visibilityText } from "./matrix/publish-preflight";
import { watchRun } from "./agent-stream";

const statusText = { queued: "等待分析", running: "分析中", completed: "分析完成", failed: "未完成", canceled: "已停止", interrupted: "服务中断", draft: "待确认", applying: "创建中", applied: "已创建", partial: "部分完成", needs_review: "待人工核对" };
const platformText = { douyin: "抖音", xhs: "小红书", rednote: "海外小红书", kuaishou: "快手", tiktok: "TikTok", shipinhao: "视频号", bilibili: "哔哩哔哩", instagram: "Instagram", twitter: "Twitter", facebook: "Facebook", youtube: "YouTube" };
const taskText = { collections: "采集", publishes: "发布", comments: "评论", actions: "账号操作", monitors: "主页监控", comment_watches: "评论监控", danmaku_watches: "弹幕监控", feed_tasks: "推荐流", growth_watches: "增长监控" };
const stepKindText = {
  create_publish: "单号内容发布",
  create_matrix_publish: "矩阵多号错峰群发",
  create_collection: "关键词采集",
  create_monitor: "主页作品监控",
  create_comment_watch: "评论监控",
  create_danmaku_watch: "弹幕监控",
  create_feed_task: "首页推荐流采集",
  create_growth_watch: "作品增长与异常监控",
  create_share_download: "分享链接无水印下载",
  create_transcript: "文案提取与 AI 拆解",
};
const sortText = { general: "综合排序", latest: "最新发布", most_liked: "最多点赞" };
const publishTimeText = { all: "不限时间", day: "近 1 天", week: "近 7 天", half_year: "近半年" };
const contentTypeText = { all: "全部类型", video: "仅视频", images: "仅图文" };
const watchKindText = { auto: "自动识别", video: "单条作品", user: "创作者主页" };
const scopeKindText = { account: "自有账号", creator: "创作者主页", work: "单条作品" };

const STEP_JUMP_TARGET = {
  create_publish: { tab: "publish", label: "发布记录" },
  create_matrix_publish: { tab: "publish", label: "发布记录" },
  create_collection: { tab: "collections", label: "关键词采集" },
  create_monitor: { tab: "monitors", label: "主页监控" },
  create_comment_watch: { tab: "comments", label: "评论监控" },
  create_danmaku_watch: { tab: "danmaku", label: "弹幕监控" },
  create_feed_task: { tab: "feed-collections", label: "首页推荐流" },
  create_growth_watch: { tab: "growth-monitor", label: "增长监控" },
  create_share_download: { tab: "share-download", label: "链接下载" },
  create_transcript: { tab: "media-hub", label: "汇总预览库" },
};
const SINGLE_PF_TABS = new Set(["monitors", "collections", "comments", "danmaku"]);
const RELAY_PRESETS = [
  { id: "relay-openai", name: "OpenAI 兼容中转", badge: "OneAPI / NewAPI 通用", isRelay: true, base_url: "", provider: "openai_compatible", model: "", urlPlaceholder: "https://你的中转站域名/v1" },
  { id: "relay-responses", name: "Responses 中转", badge: "GPT-5 / Codex 转发", isRelay: true, base_url: "", provider: "openai_responses", model: "", urlPlaceholder: "https://你的中转站域名" },
  { id: "relay-claude", name: "Claude 协议中转", badge: "Anthropic 转发站", isRelay: true, base_url: "", provider: "anthropic", model: "", urlPlaceholder: "https://你的Claude中转域名" },
  { id: "openrouter", name: "OpenRouter", badge: "全球模型官方聚合", base_url: "https://openrouter.ai/api/v1", provider: "openai_compatible", model: "openai/gpt-4o-mini" },
];
const OFFICIAL_PRESETS = [
  { id: "openai", name: "OpenAI 官方", badge: "gpt-4o · 看图工具", base_url: "https://api.openai.com/v1", provider: "openai_compatible", model: "gpt-4o" },
  { id: "deepseek", name: "DeepSeek", badge: "deepseek-chat · 高性价比", base_url: "https://api.deepseek.com/v1", provider: "openai_compatible", model: "deepseek-chat" },
  { id: "dashscope", name: "阿里百炼", badge: "qwen-vl-max · 通义看图", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", provider: "openai_compatible", model: "qwen-vl-max" },
  { id: "zhipu", name: "智谱 GLM", badge: "glm-4v-plus · 国产视觉", base_url: "https://open.bigmodel.cn/api/paas/v4", provider: "openai_compatible", model: "glm-4v-plus" },
  { id: "siliconflow", name: "硅基流动", badge: "国产开源模型聚合", base_url: "https://api.siliconflow.cn/v1", provider: "openai_compatible", model: "Qwen/Qwen2.5-VL-72B-Instruct" },
  { id: "ollama", name: "本地 Ollama", badge: "本机免密钥运行", base_url: "http://127.0.0.1:11434/v1", provider: "openai_compatible", model: "qwen2.5vl:7b", noKey: true },
];
const KNOWN_FIXED_URLS = new Set([...RELAY_PRESETS, ...OFFICIAL_PRESETS].map(p => p.base_url.toLowerCase()).filter(Boolean));
const LOCAL_IMAGE_PATH_RE = /(?:[A-Za-z]:[\\/][^\r\n"'`<>|*?:]{1,360}?|(?:file:\/\/\/?|~\/|\/(?:Users|home|tmp|var|mnt|Volumes|opt|srv)\/)[^\r\n"'`<>|*?\s]{1,360}?)\.(?:jpg|jpeg|png|webp|gif|bmp|mp4|mov|mkv|webm|m4v|avi)(?![A-Za-z0-9_])/gi;
const findUnattachedPaths = (text, attached) => {
  if (!text) return false;
  const matches = text.match(LOCAL_IMAGE_PATH_RE) || [];
  if (!matches.length) return false;
  const norm = value => String(value || "").replace(/^["'`]+|["'`]+$/g, "").replace(/\//g, "\\").toLowerCase();
  const seen = new Set((attached || []).map(item => norm(item.path)));
  return matches.some(raw => !seen.has(norm(raw)));
};
const MAX_ATTACHMENTS = 9;
const formatHistoryTitle = item => {
  const raw = String(item?.conversation_title || item?.prompt || "").trim();
  if (!raw) return "未命名对话";
  const cleaned = raw.replace(/^["'`]?(?:[A-Za-z]:[\\/]|file:\/\/\/?|~\/|\/(?:Users|home|tmp|var|mnt|Volumes|opt|srv)\/)[^\r\n"'`<>|*?:]{1,360}?\.(?:jpg|jpeg|png|webp|gif|bmp|mp4|mov|mkv|webm|m4v|avi)["'`]?\s*/i, "").trim();
  if (cleaned) return cleaned === raw ? raw : `[素材] ${cleaned}`;
  const base = raw.replace(/^["'`]+|["'`]+$/g, "").split(/[\\/]/).pop();
  return base ? `[素材] ${base}` : raw;
};
const running = run => run && ["queued", "running"].includes(run.status);
const editableSettings = data => {
  const { id, ...values } = data;
  return {
    display_name: "", models: [], api_path_mode: "auto", reasoning_mode: "default", thinking_budget: 1024,
    mcp_write_enabled: false, mcp_visual_enabled: false, local_media_dirs: [],
    ...values, api_key: "", clear_api_key: false,
  };
};
const newChannel = () => ({
  display_name: "", models: [], base_url: "", model: "", provider: "openai_compatible", enabled: true,
  mcp_enabled: false, mcp_write_enabled: false, mcp_visual_enabled: false, local_media_dirs: [],
  api_path_mode: "auto", reasoning_mode: "default", thinking_budget: 1024, tool_calling: true,
  output_token_parameter: "max_tokens", timeout_seconds: 60, max_rounds: 6, max_output_tokens: 4096, api_key_set: false,
});

async function request(path, options = {}) {
  const headers = options.body instanceof FormData ? { ...options.headers } : { "Content-Type": "application/json", ...options.headers };
  const response = await fetch("/api/agent" + path, { credentials: "same-origin", ...options, headers });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (path === "/channels" && response.status === 404) throw new Error("本地后端尚未加载多渠道接口，请重启 CreatorHub 后刷新页面。");
    if (path === "/models" && response.status === 404) {
      throw new Error("本地工作台的模型目录接口不存在（404）。请重启 CreatorHub 后刷新页面；若仍出现，请检查后端地址或反向代理路由。这不是上游密钥校验结果。");
    }
    const detail = result.detail;
    throw new Error(Array.isArray(detail) ? detail.map(item => `${(item.loc || []).join(".")}: ${item.msg}`).join("；")
      : typeof detail === "string" ? detail : `请求失败（${response.status}）`);
  }
  return result;
}
const post = (path, body = {}) => request(path, { method: "POST", body: JSON.stringify(body) });



function publishModeLabel(step) {
  if (step.save_as_draft) return "仅存 CreatorHub 本地草稿";
  if (step.publish_action === "draft") return "暂存至目标平台草稿箱";
  return "直接入队发布";
}

function publishSafetyBadge(step) {
  if (step.save_as_draft) return { cls: "is-safe", text: "安全本地草稿 · 不会公开" };
  if (step.publish_action === "draft") return { cls: "is-draft", text: "暂存平台草稿箱" };
  return { cls: "is-live", text: "将入队发布" };
}

function jumpToResultTab(step, resultItem) {
  const target = STEP_JUMP_TARGET[resultItem?.kind];
  if (!target) return;
  const pf = step?.platform || "";
  if (target.tab === "publish" && window.CreatorHubBridge?.openPublishRecords) {
    window.CreatorHubBridge.openPublishRecords(resultItem.id, step.kind === "create_matrix_publish" ? "all" : pf);
    return;
  }
  if (SINGLE_PF_TABS.has(target.tab) && pf && window.CreatorHubBridge?.getContext?.()?.scope !== pf) {
    window.CreatorHubBridge?.selectPlatform?.(pf);
  }
  window.CreatorHubBridge?.navigate?.(target.tab, true);
}

function workflowSubmitLabel(workflow, rows) {
  if (workflow.status !== "draft") return "确认继续未完成步骤";
  const count = workflow.plan.steps.length;
  if (count === 1 && workflow.plan.steps[0].kind === "create_collection") return "确认创建采集任务";
  if (count === 1 && workflow.plan.steps[0].kind === "create_monitor") return "确认开始监控";
  if (!rows?.length) return `确认执行 ${count} 个步骤`;
  if (new Set(rows.map(r => r.step)).size === count && rows.every(r => r.mode === rows[0].mode)) {
    if (rows[0].mode === "local") return `确认保存 ${rows.length} 条本地草稿`;
    if (rows[0].mode === "draft") return `确认推送 ${rows.length} 条平台草稿`;
    return `确认入队发布 ${rows.length} 条`;
  }
  return `确认执行 ${count} 步（含 ${rows.length} 条发布任务）`;
}

function WorkflowMedia({ step, workflowId, index, run, targets, editable, disabled, onUploading, onEdit }) {
  const carousel = step.kind === "create_publish" ? step.platform === "instagram"
    : !!step.account_ids?.length && step.account_ids.every(id => targets?.[id]?.platform === "instagram");
  const base = "/api/agent/workflows/" + encodeURIComponent(workflowId) + "/media/" + index + "/";
  const originals = (step.media_paths || []).map((path, i) => ({
    path, ref: i, name: fileName(path), url: base + i,
    media_type: carousel ? (/\.(mp4|mov|m4v|webm)$/i.test(path) ? "video" : "images") : step.media_type,
  }));
  const originalCover = step.cover_path ? { path: step.cover_path, name: fileName(step.cover_path), url: base + "0?cover=true" } : null;
  const [picked, setPicked] = useState(null);
  const [cover, setCover] = useState(undefined);
  const files = picked ?? originals;
  const reset = () => {
    setPicked(null); setCover(undefined);
    onEdit({ media_refs: undefined, cover_ref: undefined });
  };
  return <PublishMedia files={files} mediaType={files[0]?.media_type || step.media_type} allowCarousel={carousel}
    cover={cover === undefined ? originalCover : cover} ai platform={run.platform} accountId={run.account_id}
    videoOnly={["youtube", "tiktok"].includes(step.kind === "create_publish" ? step.platform : run.platform)}
    disabled={disabled} onUploading={onUploading}
    onReset={editable && (picked || cover !== undefined) ? reset : null}
    onFiles={editable ? next => { setPicked(next); onEdit({ media_refs: next.map(f => f.ref) }); } : null}
    onCover={next => { setCover(next); onEdit({ cover_ref: next?.ref ?? null }); }} />;
}

const taskKinds = new Set(["create_collection", "create_monitor"]);

function TaskReview({ step, original, accounts, run, editable, disabled, onEdit, prefix }) {
  const { parseCollectionKeywords, taskSummary, monitorIntervalText, homeIntervals } = window.CreatorHubBridge;
  const collecting = step.kind === "create_collection";
  const current = accounts.find(a => a.id === step.account_id);
  const accountName = a => (a.alias || a.nickname || "账号") + " #" + a.id;
  const selected = current ? accountName(current) : step.account_id ? "账号 #" + step.account_id : "本机通道 / 默认";
  const options = accounts.filter(a => a.platform === step.platform && a.account_role !== "publish"
    && a.status === "active" && (collecting ? a.can_collect : a.can_monitor) && a.id !== step.account_id)
    .map(a => ({ value: String(a.id), label: accountName(a) }));
  if (!original.account_id && step.account_id) options.push({ value: "", label: "本机通道 / 默认" });
  const filters = [
    collecting && step.search_sort !== "general" && sortText[step.search_sort],
    collecting && step.publish_time !== "all" && publishTimeText[step.publish_time],
    collecting && step.content_type !== "all" && contentTypeText[step.content_type],
    step.min_likes > 0 && "至少 " + step.min_likes + " 赞",
    !collecting && step.alias && "备注：" + step.alias,
  ].filter(Boolean);
  const number = (key, label, min, max) => <div className="agent-plan-field">
    <label htmlFor={prefix + key}>{label}</label>
    <input id={prefix + key} type="number" min={min} max={max} inputMode="numeric" disabled={disabled}
      value={step[key] ?? ""} onChange={e => onEdit({ [key]: e.target.value === "" ? null : Number(e.target.value) })} />
  </div>;
  return <>
    <dl>
      <dt>平台账号</dt><dd>{platformText[step.platform] || step.platform} · {selected}</dd>
      <dt>{collecting ? "关键词" : "创作者"}</dt><dd>{collecting ? step.keywords.join("、") : step.target}</dd>
      {filters.length > 0 && <><dt>筛选与备注</dt><dd>{filters.join(" · ")}</dd></>}
      <dt>执行范围</dt><dd>{taskSummary({ ...step, keywordLimit: 10 }) || "请检查参数"}</dd>
    </dl>
    {editable && <details className="agent-task-edit">
      <summary>调整参数</summary>
      <div className="agent-task-fields">
        {!!options.length && !run.account_id && step.platform !== "shipinhao" && <div className="agent-plan-field">
          <label htmlFor={prefix + "account"}>使用账号</label>
          <SelectBox id={prefix + "account"} full disabled={disabled} value={String(step.account_id || "")}
            options={[{ value: String(step.account_id || ""), label: selected }, ...options]}
            onChange={v => onEdit({ account_id: v ? Number(v) : null })} />
        </div>}
        <div className="agent-plan-field">
          <label htmlFor={prefix + "source"}>{collecting ? "关键词（换行或逗号分隔，最多 10 个）" : "创作者主页链接或 ID"}</label>
          {collecting ? <textarea id={prefix + "source"} rows={2} disabled={disabled}
            defaultValue={step.keywords.join("、")} onChange={e => onEdit({ keywords: parseCollectionKeywords(e.target.value) })} />
            : <input id={prefix + "source"} value={step.target} disabled={disabled} maxLength={2000}
              onChange={e => onEdit({ target: e.target.value })} />}
        </div>
        <div className="agent-task-limits">
          {number("max_contents", collecting ? "每词作品上限" : "每轮作品上限", 1, 100)}
          {collecting ? number("max_comments_per_content", "每个作品评论数（0–50）", 0, 50)
            : <div className="agent-plan-field">
              <label htmlFor={prefix + "interval"}>检查频率</label>
              <SelectBox id={prefix + "interval"} full disabled={disabled} value={String(step.interval_seconds)}
                options={[...new Set([original.interval_seconds, ...homeIntervals])].sort((a, b) => a - b)
                  .map(n => ({ value: String(n), label: "每 " + monitorIntervalText(n) }))}
                onChange={v => onEdit({ interval_seconds: Number(v) })} />
            </div>}
        </div>
        <label className="agent-check"><input type="checkbox" checked={step.download_media} disabled={disabled}
          onChange={e => onEdit({ download_media: e.target.checked })} />自动下载媒体</label>
      </div>
    </details>}
  </>;
}

function WorkflowCard({ workflow, run, accounts = [], busy, onApply }) {
  const [mediaBusy, setMediaBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [edits, setEdits] = useState({});
  useEffect(() => { setConfirmed(false); setEdits({}); }, [workflow.id, workflow.status, workflow.plan_hash]);

  const canEdit = ["draft", "partial", "interrupted"].includes(workflow.status);
  const pending = canEdit ? workflow.plan.steps.slice(workflow.results?.length || 0) : [];
  const pendingPublish = pending.some(step => ["create_publish", "create_matrix_publish"].includes(step.kind));
  const pendingReview = pendingPublish || pending.some(step => taskKinds.has(step.kind));
  const check = usePublishPreflight("/api/agent/workflows/" + workflow.id + "/preflight",
    pendingReview ? { plan_hash: workflow.plan_hash, step_overrides: edits } : null);
  const reviewBlocked = mediaBusy || (pendingReview && !check.ready);
  useEffect(() => { setConfirmed(false); }, [check.data]);
  const publishableAccounts = accounts.filter(item => item.account_role !== "crawler"
    && (!run.platform || item.platform === run.platform) && (!run.account_id || item.id === run.account_id));
  const getStep = (step, index) => ({ ...step, ...(edits[String(index)] || {}) });
  const patchStep = (index, patch) => {
    setConfirmed(false);
    setEdits(prev => ({ ...prev, [index]: { ...prev[index], ...patch } }));
  };
  const handleApply = () => {
    if (!confirmed || busy || reviewBlocked) return;
    const stepOverrides = Object.keys(edits).length ? edits : null;
    onApply(workflow, stepOverrides);
  };

  return <section className="agent-plan" data-status={workflow.status} aria-label="工作流确认">
    <div className="agent-section-head"><h3>{workflow.plan.title}</h3><span className="agent-status-pill">{statusText[workflow.status] || workflow.status}</span></div>
    {canEdit && <p>{workflow.effect}</p>}
    {workflow.status === "applied" && <p>以下是已提交的参数。请在下方查看创建结果，实际执行状态以业务页面为准。</p>}
    <ol className="agent-plan-steps">{workflow.plan.steps.map((rawStep, index) => {
      const step = getStep(rawStep, index);
      const completed = workflow.results?.some(item => item.step === index + 1);
      const editable = canEdit && !completed;
      const isPublish = step.kind === "create_publish" || step.kind === "create_matrix_publish";

      const safety = isPublish ? publishSafetyBadge(step) : null;
      const matchedAcc = step.kind === "create_publish" ? (accounts || []).find(a => Number(a.id) === Number(step.account_id)) : null;
      const singleAccountOptions = step.kind === "create_publish" ? (() => {
        const list = [...publishableAccounts];
        if (step.account_id && !list.some(a => Number(a.id) === Number(step.account_id))) {
          list.unshift(matchedAcc || { id: step.account_id, platform: step.platform, alias: `账号 #${step.account_id}` });
        }
        return list.map(a => ({
          value: String(a.id),
          label: `${platformText[a.platform] || a.platform} · ${a.alias || a.nickname || "未命名"} (#${a.id})`,
        }));
      })() : [];
      return <li key={index}>
        <div className="agent-plan-step-head">
          <b>{stepKindText[step.kind] || step.kind}</b>
          {completed && <small>已创建 · 已锁定</small>}
          {safety && <span className={`agent-safety-pill ${safety.cls}`}>{safety.text}</span>}
        </div>
        {isPublish ? <div className="agent-plan-publish">
          <dl>
            <dt>{step.kind === "create_publish" ? "发布账号" : "目标账号"}</dt>
            <dd>{step.kind === "create_publish"
              ? `${platformText[step.platform] || step.platform} · ${matchedAcc?.alias || matchedAcc?.nickname || `账号 #${step.account_id}`}${matchedAcc ? ` (#${step.account_id})` : ""}`
              : `${(step.account_ids || []).map(id => `#${id}`).join("、")}（共 ${(step.account_ids || []).length} 个）`}</dd>
          </dl>
          <WorkflowMedia key={workflow.id + workflow.plan_hash + workflow.status + index}
            step={step} workflowId={workflow.id} index={index} run={run} targets={workflow.targets} editable={editable}
            disabled={busy || mediaBusy} onUploading={setMediaBusy} onEdit={patch => patchStep(index, patch)} />
          {editable ? <div className="agent-plan-editor">
            {step.kind === "create_publish" && singleAccountOptions.length > 0 && <div className="agent-plan-field">
              <label htmlFor={`wf-${workflow.id}-${index}-acc`}>发布账号</label>
              <SelectBox id={`wf-${workflow.id}-${index}-acc`} full value={String(step.account_id || "")} disabled={busy}
                onChange={val => {
                  const picked = publishableAccounts.find(a => String(a.id) === val);
                  patchStep(index, { account_id: Number(val), ...(picked?.platform ? { platform: picked.platform } : {}) });
                }}
                options={singleAccountOptions} />
            </div>}
            <PublishDelivery step={step} idPrefix={`wf-${workflow.id}-${index}`} disabled={busy}
              choices={workflow.visibility_options} onEdit={patch => patchStep(index, patch)} />
            {step.kind === "create_publish" && step.platform === "shipinhao" && <div className="agent-plan-field">
              <label htmlFor={`wf-${workflow.id}-${index}-loc`}>位置 POI</label>
              <input id={`wf-${workflow.id}-${index}-loc`} value={step.location || ""} disabled={busy} maxLength={60}
                onChange={event => patchStep(index, { location: event.target.value })} placeholder="例如：上海市" />
            </div>}
            <PublishFields step={step} platform={step.kind === "create_publish" ? step.platform : ""}
              idPrefix={`wf-${workflow.id}-${index}`} disabled={busy} onEdit={patch => patchStep(index, patch)} />
          </div> : <dl>
            <dt>发送方式</dt><dd>{publishModeLabel(step)}</dd>
            {step.visibility && step.visibility !== "public" && <><dt>可见范围</dt><dd>{visibilityText[step.visibility] || step.visibility}</dd></>}
            {step.location && <><dt>位置</dt><dd>{step.location}</dd></>}
            {step.title && <><dt>标题</dt><dd>{step.title}</dd></>}
            {step.desc && <><dt>正文</dt><dd className="agent-plan-desc-ro">{step.desc}</dd></>}
            {step.topics && <><dt>话题</dt><dd>{step.topics}</dd></>}
            {step.kind === "create_matrix_publish" && <><dt>错峰间隔</dt><dd>{step.stagger_minutes || 0} 分钟</dd></>}
          </dl>}
          {step.kind === "create_matrix_publish" && <PlatformCopy
            step={{ ...step, platform_overrides: rawStep.platform_overrides }} targets={workflow.targets}
            choices={workflow.visibility_options}
            edited={edits[index]?.platform_overrides} disabled={busy}
            onEdit={editable ? overrides => patchStep(index, { platform_overrides: overrides }) : null} />}
        </div> : taskKinds.has(step.kind) ? <TaskReview key={workflow.plan_hash + workflow.status}
          step={step} original={rawStep} accounts={accounts} run={run} prefix={`wf-${workflow.id}-${index}-`} disabled={busy}
          editable={editable && !(workflow.status === "interrupted" && index === (workflow.results?.length || 0))}
          onEdit={patch => patchStep(index, patch)} /> : <dl>
          {step.platform && <><dt>平台账号</dt><dd>{platformText[step.platform] || step.platform}{step.account_id ? ` · 账号 #${step.account_id}` : " · 本机通道 / 默认"}</dd></>}
          {(step.kind === "create_comment_watch" || step.kind === "create_danmaku_watch") && <>
            <dt>监控目标</dt><dd>{step.target} · {watchKindText[step.watch_kind] || step.watch_kind}</dd>
            <dt>扫描周期</dt><dd>每 {step.interval_seconds} 秒{step.recent_works ? ` · 近 ${step.recent_works} 条作品` : ""}{step.recent_days ? ` · 近 ${step.recent_days} 天` : ""}</dd>
            {!!step.include_keywords?.length && <><dt>关键词</dt><dd>{step.include_keywords.join("、")}</dd></>}
          </>}
          {step.kind === "create_feed_task" && <>
            <dt>频道/模式</dt><dd>{step.feed_channel || "平台默认频道"} · {step.schedule_mode === "interval" ? `定时每 ${step.interval_seconds} 秒` : "仅手动触发"}</dd>
            <dt>单次上限</dt><dd>{step.max_contents} 条{step.name ? ` · ${step.name}` : ""}</dd>
          </>}
          {step.kind === "create_growth_watch" && <>
            <dt>监控范围</dt><dd>{scopeKindText[step.scope_kind] || step.scope_kind}{step.target ? ` · ${step.target}` : ""}</dd>
            <dt>周期/健康</dt><dd>每 {step.interval_seconds} 秒 · 近 {step.recent_works} 作品/{step.recent_days} 天{step.health_alert_enabled ? " · 开启 0 播健康预警" : ""}</dd>
            {!!step.rules?.length && <><dt>预警规则</dt><dd>{step.rules.map(r => `${r.metric} ${r.condition_type} ≥ ${r.threshold}`).join("；")}</dd></>}
          </>}
          {step.kind === "create_share_download" && <>
            <dt>分享链接</dt><dd>{step.share_text}</dd>
            <dt>下载选项</dt><dd>画质 {step.quality} · {step.all_links ? "全部链接" : "首条链接"}{step.save_subtitles ? " · 含字幕" : ""}</dd>
          </>}
          {step.kind === "create_transcript" && <>
            <dt>目标素材</dt><dd>{step.source_kind} #{step.source_id}</dd>
            {step.preset_id && <><dt>拆解模板</dt><dd>{step.preset_id}</dd></>}
          </>}
        </dl>}
      </li>;
    })}</ol>
    {!!workflow.plan.notes?.length && <ul>{workflow.plan.notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
    {!!workflow.plan.unsupported?.length && <div className="agent-notice agent-notice-warn"><b>以下需求尚未包含在计划中</b><ul>{workflow.plan.unsupported.map((note, index) => <li key={index}>{note}</li>)}</ul></div>}
    {!!workflow.results?.length && <div className="agent-notice agent-notice-ok"><b>已创建的任务</b><ul className="agent-result-list">{workflow.results.map(item => {
      const target = STEP_JUMP_TARGET[item.kind];
      const stepForResult = workflow.plan.steps[(item.step || 1) - 1];
      return <li key={item.step} className="agent-result-item">
        <span className="agent-result-copy">
          步骤 {item.step} · {stepKindText[item.kind] || item.kind} {item.created_count != null ? `（成功 ${item.created_count} 条${item.skipped_count ? `，跳过 ${item.skipped_count} 条` : ""}）` : `#${item.id}`}{item.replayed ? " · 已复用原提交" : ""}
          {!!item.warnings?.length && <small className="agent-result-warn">{item.warnings.join("；")}</small>}
          {item.skipped?.map(skipped => <small key={skipped.account_id} className="agent-result-warn">
            #{skipped.account_id} 跳过：{skipped.reason}
          </small>)}
        </span>
        {target && <button type="button" className="ghost agent-result-jump-btn" onClick={() => jumpToResultTab(stepForResult, item)}>
          <span>前往{target.label}</span><Icon name="next" />
        </button>}
      </li>;
    })}</ul></div>}
    {workflow.error && <p className="agent-error" role="alert">{workflow.error}</p>}
    {pendingPublish && <PublishPreflight check={check} disabled={busy} />}
    {!pendingPublish && check.error && <p role="alert" className="agent-error">{check.error}{" "}
      <button type="button" className="ghost sm" disabled={busy} onClick={check.refresh}>重新检查</button></p>}
    {canEdit && <>
      <label className="agent-check"><input type="checkbox" checked={confirmed} disabled={busy || reviewBlocked}
        onChange={event => setConfirmed(event.target.checked)} />我已核对全部参数，确认提交并交由现有引擎执行</label>
      <button type="button" className="agent-plan-submit" disabled={!confirmed || busy || reviewBlocked} onClick={handleApply}>
        {busy ? "正在提交…" : reviewBlocked ? "等待预检通过" : workflowSubmitLabel(workflow, check.data?.rows)}
      </button>
    </>}
  </section>;
}

// Single global instance across the whole application. Seamlessly switches between
// the dedicated left-sidebar full-page workspace (#agent) and the quick floating window
// on other pages without ever unmounting drafts, attachments, or live streaming runs.
export function AgentAssistant({ page, pageTarget }) {
  const isPageMode = page?.tab === "agent" && !!pageTarget;
  const readPage = () => window.CreatorHubBridge?.getAgentContext?.() || page;
  const [open, setOpen] = useState(!!window.CreatorHubOpenAssistant), [closing, setClosing] = useState(false), [expanded, setExpanded] = useState(false);
  const [view, setView] = useState("chat"), [scope, setScope] = useState("follow");
  const [pageContext, setPageContext] = useState(readPage);
  const pagePlatform = page?.globalMode || page?.scope === "all" ? "" : (page?.platform || "");
  const platform = scope === "follow" ? pagePlatform : scope;
  const [settings, setSettings] = useState(null), [dirty, setDirty] = useState(false);
  const [channels, setChannels] = useState([]), [activeChannelId, setActiveChannelId] = useState("default"), [editingChannelId, setEditingChannelId] = useState("default");
  const activeSettings = channels.find(item => item.id === activeChannelId) || settings;
  const [catalog, setCatalog] = useState(null), [catalogLoading, setCatalogLoading] = useState(false), [catalogError, setCatalogError] = useState("");
  const [addingModel, setAddingModel] = useState(false), [modelDraft, setModelDraft] = useState({ id: "", name: "" });
  const [modelDraftError, setModelDraftError] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false), [editingModel, setEditingModel] = useState(null);
  const [mediaPickerOpen, setMediaPickerOpen] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState(""), [mcpCopied, setMcpCopied] = useState(false);
  const [context, setContext] = useState(null), [history, setHistory] = useState([]);
  const [prompt, setPrompt] = useState(""), [mode, setMode] = useState("chat");
  const [attachments, setAttachments] = useState([]), [uploadingImages, setUploadingImages] = useState(false), [dragOver, setDragOver] = useState(false);
  const [account, setAccount] = useState(""), [task, setTask] = useState(""), [externalTask, setExternalTask] = useState(null);
  const [run, setRun] = useState(null), [busy, setBusy] = useState(false);
  const [turns, setTurns] = useState([]), [hasOlderTurns, setHasOlderTurns] = useState(false), [forceNew, setForceNew] = useState(false);
  const [chatModel, setChatModel] = useState(""), [historyQuery, setHistoryQuery] = useState("");
  const [newMessages, setNewMessages] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [streamIssue, setStreamIssue] = useState("");
  const [reload, setReload] = useState(0);
  const epoch = useRef(0), lock = useRef(false), submission = useRef(null), alert = useRef(null);
  const mounted = useRef(true), openRef = useRef(open), prevOpen = useRef(open), closeTimer = useRef(null), launcher = useRef(null), dialog = useRef(null), title = useRef(null);
  const isPageRef = useRef(isPageMode);
  const scroll = useRef(null), composing = useRef(false), stickToBottom = useRef(true), composer = useRef(null), chatOptions = useRef(null), fileInput = useRef(null);
  const pendingContextTask = useRef(null);
  const savedSettings = useRef(null), addModelButton = useRef(null), modelIdInput = useRef(null);
  const fetchModelsButton = useRef(null), tabsList = useRef(null), editingBanner = useRef(null);
  const railSegRef = useRef(null), modeSegRef = useRef(null);
  openRef.current = open;
  isPageRef.current = isPageMode;
  const activeVisible = isPageMode || open;

  const updateTurn = next => {
    setRun(next); setTurns(previous => previous.some(item => item.id === next.id)
      ? previous.map(item => item.id === next.id ? next : item) : [...previous, next]);
  };
  const focusComposer = () => requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }));
  const newConversation = () => {
    setShowHistory(false);
    setRun(null); setTurns([]); setHasOlderTurns(false); setForceNew(false); setError(""); setNotice("");
    submission.current = null; stickToBottom.current = true; setNewMessages(false); setView("chat"); focusComposer();
  };
  const editChannel = (item, focus = true) => {
    savedSettings.current = item; setEditingChannelId(item.id || ""); setSettings(editableSettings(item)); setDirty(false);
    setCatalog(null); setCatalogError(""); setPickerOpen(false); setAddingModel(false); setEditingModel(null); setModelDraft({ id: "", name: "" }); setModelDraftError("");
    setError(""); setNotice("");
    if (focus) requestAnimationFrame(() => {
      editingBanner.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      document.getElementById("agent-display-name")?.focus({ preventScroll: true });
    });
  };
  const acceptChannels = data => {
    setChannels(data.channels); setActiveChannelId(data.active_channel_id);
    window.dispatchEvent(new CustomEvent("creatorhub:ai-channels:updated", { detail: data }));
  };
  const updateSetting = (key, value) => {
    const connectionChanged = ["provider", "base_url", "api_key", "clear_api_key"].includes(key);
    setDirty(true);
    setSettings(previous => ({
      ...previous,
      ...(connectionChanged ? { models: [] } : {}),
      ...(key === "provider" ? { reasoning_mode: "default" } : {}),
      ...(key === "mcp_enabled" && !value ? { mcp_write_enabled: false, mcp_visual_enabled: false } : {}),
      [key]: value,
    }));
    setNotice("");
    if (connectionChanged) { setCatalog(null); setCatalogError(""); setModelDraftError(""); setPickerOpen(false); setAddingModel(false); setEditingModel(null); }
  };
  const closeModelEditor = () => {
    setAddingModel(false); setEditingModel(null); setModelDraft({ id: "", name: "" }); setModelDraftError("");
    requestAnimationFrame(() => addModelButton.current?.focus({ preventScroll: true }));
  };
  const addModel = () => {
    const id = modelDraft.id.trim(), name = modelDraft.name.trim() || id;
    if (!id || /[\u0000-\u001f\u007f]/.test(id + name)) { setModelDraftError("请填写有效的模型 ID，字段不含控制字符。"); modelIdInput.current?.focus(); return; }
    if (settings.models.some(item => item.id === id && item.id !== editingModel)) { setModelDraftError("该模型已在目录中，请直接选择。"); modelIdInput.current?.focus(); return; }
    if (!editingModel && settings.models.length >= 1000) { setModelDraftError("目录已达 1000 个模型，请先移除不需要的模型。"); return; }
    setSettings(previous => ({ ...previous, model: !editingModel || previous.model === editingModel ? id : previous.model,
      models: editingModel ? previous.models.map(item => item.id === editingModel ? { id, name } : item) : [...previous.models, { id, name }] }));
    setDirty(true); setNotice(""); closeModelEditor();
  };
  const cancelSettings = () => {
    if (!savedSettings.current) return;
    const restored = editingChannelId ? savedSettings.current : activeSettings;
    setEditingChannelId(restored.id || activeChannelId); savedSettings.current = restored;
    setSettings(editableSettings(restored)); setDirty(false); setError(""); setNotice("");
    setCatalog(null); setCatalogError(""); setAddingModel(false); setModelDraft({ id: "", name: "" }); setModelDraftError("");
    setPickerOpen(false); setEditingModel(null);
    setView("chat");
    requestAnimationFrame(() => {
      if (isPageRef.current) focusComposer();
      else dialog.current?.querySelector('[role="tab"][data-state="active"]')?.focus({ preventScroll: true });
    });
  };
  const minimize = () => { setOpen(false); requestAnimationFrame(() => launcher.current?.focus({ preventScroll: true })); };
  const show = () => {
    setPageContext(readPage());
    if (isPageRef.current) { setView("chat"); focusComposer(); }
    else setOpen(true);
  };
  const openFullPage = () => {
    setOpen(false);
    setClosing(false);
    if (view === "history") setView("chat");
    window.CreatorHubBridge?.navigate?.("agent", true);
  };

  const mergeAttachments = incoming => {
    if (!incoming?.length) return;
    setAttachments(previous => {
      const next = [...previous];
      const seen = new Set(previous.map(item => item.path.toLowerCase()));
      for (const item of incoming) {
        if (next.length >= MAX_ATTACHMENTS) break;
        const key = String(item.path || "").toLowerCase();
        if (key && !seen.has(key)) { seen.add(key); next.push(item); }
      }
      return next;
    });
  };
  const noticeTimer = useRef(null), deleteConfirmTimer = useRef(null), mcpCopyTimer = useRef(null);
  const flashNotice = (text, ms = 3600) => {
    clearTimeout(noticeTimer.current);
    setNotice(text);
    if (ms > 0) noticeTimer.current = setTimeout(() => { if (mounted.current) setNotice(cur => cur === text ? "" : cur); }, ms);
  };
  const applyPreset = preset => {
    setDirty(true);
    const prevUrlNorm = String(settings?.base_url || "").trim().replace(/\/+$/, "").toLowerCase();
    const keepCustomUrl = preset.isRelay && prevUrlNorm && !KNOWN_FIXED_URLS.has(prevUrlNorm);
    const nextBaseUrl = preset.isRelay ? (keepCustomUrl ? settings.base_url : "") : preset.base_url;
    setSettings(previous => ({
      ...previous,
      display_name: preset.isRelay ? (keepCustomUrl && previous?.display_name ? previous.display_name : preset.name) : preset.name,
      base_url: nextBaseUrl,
      provider: preset.provider,
      model: preset.isRelay ? (keepCustomUrl ? previous?.model || "" : "") : preset.model,
      enabled: true,
      tool_calling: true,
      api_path_mode: "auto",
      reasoning_mode: "default",
      models: [],
      ...(preset.noKey ? { api_key: "", clear_api_key: !!previous?.api_key_set } : {}),
    }));
    setCatalog(null); setCatalogError(""); setModelDraftError(""); setPickerOpen(false); setAddingModel(false); setEditingModel(null);
    flashNotice(
      preset.isRelay
        ? `已切为「${preset.name}」：填好你的中转站域名、令牌（Key）和模型 ID 后即可点「测试当前配置」。`
        : `已套用「${preset.name}」推荐配置${preset.noKey ? "（本机免密钥，可直接测试或修改模型名）" : "，粘贴 API 密钥后即可测试并保存"}。`,
      4800,
    );
    requestAnimationFrame(() => {
      const targetId = preset.isRelay ? (nextBaseUrl ? "agent-key" : "agent-base") : (preset.noKey ? "agent-model" : "agent-key");
      document.getElementById(targetId)?.focus({ preventScroll: true });
    });
  };
  const attachPathsList = async paths => {
    if (!paths?.length || attachments.length >= MAX_ATTACHMENTS) return;
    setUploadingImages(true); setError("");
    try {
      const data = await post("/attachments/resolve-paths", { paths });
      if (mounted.current && data.files?.length) {
        mergeAttachments(data.files);
        flashNotice(`已从汇总预览库附带 ${data.files.length} 个本地素材。`);
      } else if (mounted.current) {
        setError(data.skipped?.[0]?.error || "未能读取所选本地素材，请检查文件是否仍在磁盘中。");
      }
    } catch (exception) {
      if (mounted.current) setError(exception.message);
    } finally {
      if (mounted.current) setUploadingImages(false);
    }
  };
  const uploadImageFiles = async fileList => {
    if (busy || uploadingImages) return;
    const picked = [...(fileList || [])].filter(f => f && (!f.type || f.type.startsWith("image/") || f.type.startsWith("video/")));
    if (!picked.length) return;
    const room = MAX_ATTACHMENTS - attachments.length;
    if (picked.length > room) { setError(`最多还可添加 ${room} 个素材，请重新选择。`); return; }
    setUploadingImages(true); setError("");
    try {
      const form = new FormData();
      picked.forEach(file => form.append("files", file));
      const data = await request("/attachments/upload", { method: "POST", body: form });
      if (mounted.current && data.files?.length) {
        mergeAttachments(data.files);
        flashNotice(`已附带 ${data.files.length} 个本地素材（图片直读 / 视频自动抽帧）。`);
      }
    } catch (exception) {
      if (mounted.current) setError(exception.message);
    } finally {
      if (mounted.current) setUploadingImages(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };
  const resolveTextPaths = async (text, { silent = false } = {}) => {
    if (busy || uploadingImages || !text?.trim() || attachments.length >= MAX_ATTACHMENTS) return;
    setUploadingImages(true);
    if (!silent) setError("");
    try {
      const data = await post("/attachments/resolve-paths", { text });
      if (mounted.current && data.files?.length) {
        mergeAttachments(data.files);
        flashNotice("已识别本地路径。仅附件栏中的素材会随消息发送。");
      } else if (mounted.current && !silent) {
        setError(data.skipped?.[0]?.error || "未在文本中找到可读的本地图片或视频路径，请确认完整路径和文件是否存在。");
      }
    } catch (exception) {
      if (mounted.current && !silent) setError(exception.message);
    } finally {
      if (mounted.current) setUploadingImages(false);
    }
  };
  const enableToolCallingNow = () => perform(async current => {
    if (!activeSettings || !activeChannelId) return;
    const { id, api_key_set, ...rest } = activeSettings;
    const payload = { ...editableSettings(rest), tool_calling: true };
    const data = await request(`/channels/${activeChannelId}`, { method: "PUT", body: JSON.stringify(payload) });
    if (current()) {
      acceptChannels(data);
      if (editingChannelId === activeChannelId) editChannel(data.channel, false);
      flashNotice("已为当前渠道开启「原生工具调用」，现在可以直接生成发布 / 采集 / 监控确认卡片。", 4500);
    }
  });

  useEffect(() => {
    mounted.current = true;
    window.CreatorHubOpenAssistant = false;
    const refreshPage = () => setPageContext(readPage());
    const showSettings = () => {
      setPageContext(readPage());
      setView("settings");
      if (!isPageRef.current) setOpen(true);
    };
    const refreshAssistant = () => { setError(""); setReload(v => v + 1); };
    const reuseMedia = event => setMediaPickerOpen(event.detail || {});
    const handleDiagnoseTask = event => {
      const detail = event?.detail || window.__creatorHubPendingDiagnose;
      if (!detail?.task_type || !detail?.id) return;
      window.__creatorHubPendingDiagnose = null;
      const taskKey = `${detail.task_type}:${Number(detail.id)}`;
      setExternalTask({ task_type: detail.task_type, id: Number(detail.id), platform: detail.platform || "", status: "待诊断", error: detail.title || "" });
      pendingContextTask.current = taskKey;
      setScope(detail.platform || "");
      setAccount("");
      setMode("diagnose");
      setView("chat");
      setTask(taskKey);
      setPrompt(`请深度诊断${taskText[detail.task_type] || detail.task_type}任务 #${detail.id}${detail.title ? `（${detail.title.slice(0, 32)}）` : ""}失败或阻塞的原因，列出证据并给出可执行修复步骤。`);
      if (chatOptions.current) chatOptions.current.open = true;
      focusComposer();
    };
    window.addEventListener("creatorhub:assistant:open", show);
    window.addEventListener("creatorhub:assistant:open-settings", showSettings);
    window.addEventListener("creatorhub:assistant:refresh", refreshAssistant);
    window.addEventListener("creatorhub:media-library", reuseMedia);
    window.addEventListener("creatorhub:assistant:diagnose", handleDiagnoseTask);
    window.addEventListener("creatorhub:agent-context", refreshPage);
    if (window.__creatorHubPendingDiagnose) handleDiagnoseTask({ detail: window.__creatorHubPendingDiagnose });
    return () => {
      mounted.current = false;
      clearTimeout(noticeTimer.current);
      clearTimeout(deleteConfirmTimer.current);
      clearTimeout(mcpCopyTimer.current);
      window.removeEventListener("creatorhub:assistant:open", show);
      window.removeEventListener("creatorhub:assistant:open-settings", showSettings);
      window.removeEventListener("creatorhub:assistant:refresh", refreshAssistant);
      window.removeEventListener("creatorhub:media-library", reuseMedia);
      window.removeEventListener("creatorhub:assistant:diagnose", handleDiagnoseTask);
      window.removeEventListener("creatorhub:agent-context", refreshPage);
    };
  }, []);
  useEffect(() => {
    if (isPageMode) {
      setOpen(false);
      setClosing(false);
      if (view === "history") setView("chat");
    }
  }, [isPageMode]);
  useEffect(() => setPageContext(readPage()), [page.platform, page.globalMode, page.tab]);
  useEffect(() => setChatModel(activeSettings?.model || ""), [activeChannelId, activeSettings?.model]);
  useEffect(() => {
    clearTimeout(closeTimer.current);
    if (isPageMode) {
      setClosing(false);
    } else if (open) {
      setClosing(false);
    } else if (prevOpen.current && !reducedMotion()) {
      setClosing(true);
      closeTimer.current = setTimeout(() => setClosing(false), 195);
    } else {
      setClosing(false);
    }
    prevOpen.current = open;
    return () => clearTimeout(closeTimer.current);
  }, [open, isPageMode]);
  useEffect(() => {
    if (!open || isPageMode) return;
    const cleanMarker = selectionMarker(tabsList.current, '[role="tab"][data-state="active"]');
    title.current?.focus({ preventScroll: true });
    const revealFocus = event => {
      const target = event.target;
      if (!dialog.current || dialog.current.contains(target) || launcher.current?.contains(target) || target.closest?.("[data-agent-model-picker],[data-agent-channel-dialog]") || !target.getBoundingClientRect) return;
      const a = target.getBoundingClientRect(), b = dialog.current.getBoundingClientRect();
      if (a.width && a.height && a.left >= b.left && a.right <= b.right && a.top >= b.top && a.bottom <= b.bottom) setOpen(false);
    };
    document.addEventListener("focusin", revealFocus);
    return () => { cleanMarker(); document.removeEventListener("focusin", revealFocus); };
  }, [open, isPageMode]);
  useEffect(() => {
    if (!isPageMode) return;
    const cleanRail = selectionMarker(railSegRef.current, '[data-state="active"]');
    const cleanMode = view !== "settings" ? selectionMarker(modeSegRef.current, '[data-state="active"]') : () => {};
    return () => { cleanRail(); cleanMode(); };
  }, [isPageMode, view]);
  useEffect(() => { if (scroll.current) scroll.current.scrollTop = view === "chat" && turns.length ? scroll.current.scrollHeight : 0; }, [view, isPageMode]);
  useEffect(() => { if (addingModel) modelIdInput.current?.focus(); }, [addingModel]);
  useEffect(() => {
    if ((openRef.current || isPageRef.current) && scroll.current && view === "chat" && turns.length) {
      if (stickToBottom.current) { scroll.current.scrollTop = scroll.current.scrollHeight; setNewMessages(false); }
      else setNewMessages(true);
    }
  }, [turns, open, isPageMode, view]);
  useEffect(() => {
    epoch.current++; setAccount(""); setTask(pendingContextTask.current || ""); setContext(null);
    pendingContextTask.current = null;
  }, [platform]);
  useEffect(() => {
    if (!activeVisible) return;
    const controller = new AbortController(), generation = epoch.current;
    Promise.all([
      request(`/context?platform=${encodeURIComponent(platform)}`, { signal: controller.signal }),
      request("/runs?limit=50", { signal: controller.signal }),
      settings ? Promise.resolve(null) : request("/channels", { signal: controller.signal }),
    ]).then(([data, records, config]) => {
      if (controller.signal.aborted || generation !== epoch.current) return;
      setContext(data); setHistory(records);
      if (config) { acceptChannels(config); editChannel(config.channels.find(item => item.id === config.active_channel_id), false); }
    }).catch(exception => { if (exception.name !== "AbortError" && generation === epoch.current) setError(exception.message); });
    return () => controller.abort();
  }, [platform, activeVisible, reload]);

  useEffect(() => {
    if (!activeVisible) return;
    const syncAccounts = () => setReload(value => value + 1);
    window.addEventListener("creatorhub:accounts-changed", syncAccounts);
    return () => window.removeEventListener("creatorhub:accounts-changed", syncAccounts);
  }, [activeVisible]);

  useEffect(() => {
    if (!running(run)) { setStreamIssue(""); return; }
    const controller = new AbortController();
    let timer, retry = 1200;
    const subscribe = async () => {
      try {
        await watchRun(run.id, next => {
          if (controller.signal.aborted) return;
          updateTurn(next); setStreamIssue(""); retry = 1200;
          if (!running(next)) setReload(value => value + 1);
        }, controller.signal);
      } catch (exception) {
        if (exception.name !== "AbortError" && !controller.signal.aborted) {
          setStreamIssue(exception.message);
          if (exception.retryable !== false) { timer = setTimeout(subscribe, retry); retry = Math.min(10000, retry * 2); }
        }
      }
    };
    subscribe();
    return () => { clearTimeout(timer); controller.abort(); };
  }, [run?.id, !!running(run), reload]);

  async function perform(operation) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(""); setNotice("");
    const current = () => mounted.current;
    try { return await operation(current); }
    catch (exception) { if (current()) { setError(exception.message); if (openRef.current || isPageRef.current) requestAnimationFrame(() => alert.current?.focus()); } }
    finally { lock.current = false; if (current()) setBusy(false); }
  }
  const save = event => { event.preventDefault(); perform(async current => {
    const { api_key_set, ...values } = settings;
    values.local_media_dirs = values.local_media_dirs.map(dir => dir.trim()).filter(Boolean);
    if (values.local_media_dirs.length > 10) throw new Error("额外授权目录最多 10 个。");
    const isCreating = !editingChannelId;
    const payload = { ...values, ...(isCreating && values.enabled ? { activate_on_save: true } : {}) };
    const data = await request(editingChannelId ? `/channels/${editingChannelId}` : "/channels", { method: editingChannelId ? "PUT" : "POST", body: JSON.stringify(payload) });
    if (current()) { acceptChannels(data); editChannel(data.channel, false); if (data.channel.id === data.active_channel_id) setForceNew(true); setNotice(data.channel.id === data.active_channel_id
      ? (isCreating ? "新渠道已保存并设为当前默认渠道，可以直接返回对话使用。" : "配置已保存，后续分析将使用新配置。")
      : "配置已保存；点击该渠道的「使用」即可切换。"); }
  }); };
  const testCurrentConfig = () => perform(async current => {
    const payload = {
      provider: settings.provider,
      base_url: settings.base_url,
      api_key: settings.api_key,
      clear_api_key: settings.clear_api_key,
      channel_id: editingChannelId,
      api_path_mode: settings.api_path_mode,
      model: settings.model,
      output_token_parameter: settings.output_token_parameter,
      timeout_seconds: settings.timeout_seconds,
    };
    const resp = await fetch("/api/agent/test-draft", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 404) {
      if (!dirty && editingChannelId) {
        const legacy = await post(`/channels/${editingChannelId}/test`);
        if (current()) (legacy.ok ? setNotice : setError)(legacy.detail);
        return;
      }
      throw new Error("未保存草稿测连接口需重启 CreatorHub 后端后生效；当前请先点击「保存配置」再测试。");
    }
    if (!resp.ok) {
      const detail = data.detail;
      throw new Error(Array.isArray(detail) ? detail.map(item => `${(item.loc || []).join(".")}: ${item.msg}`).join("；")
        : typeof detail === "string" ? detail : `测试失败（${resp.status}）`);
    }
    if (current()) (data.ok ? setNotice : setError)(data.detail);
  });
  const deleteConversation = convId => perform(async current => {
    const resp = await fetch(`/api/agent/conversations/${encodeURIComponent(convId)}`, {
      method: "DELETE",
      credentials: "same-origin",
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      if (resp.status === 404 && data.detail !== "对话记录不存在") {
        throw new Error("删除历史对话接口需重启 CreatorHub 后端后生效。");
      }
      throw new Error(typeof data.detail === "string" ? data.detail : `删除失败（${resp.status}）`);
    }
    if (current()) {
      setConfirmDeleteId("");
      setHistory(prev => prev.filter(item => (item.conversation_id || item.id) !== convId));
      if ((run?.conversation_id || run?.id) === convId) newConversation();
      flashNotice("已删除该历史对话。");
    }
  });
  const activateChannel = id => perform(async current => {
    const data = await post(`/channels/${id}/activate`);
    if (current()) { acceptChannels(data); editChannel(data.channel, false); setForceNew(true); flashNotice("已切换当前渠道；下条消息将开启新对话。", 4000); }
  });
  const removeChannel = id => perform(async current => {
    const data = await request(`/channels/${id}`, { method: "DELETE" });
    if (current()) { acceptChannels(data); if (editingChannelId === id) editChannel(data.channels.find(item => item.id === data.active_channel_id), false); flashNotice("渠道已删除，分析历史已保留。", 4000); }
    return true;
  });
  const loadModels = () => perform(async current => {
    setCatalogLoading(true); setCatalogError("");
    try {
      const { provider, base_url, api_key, clear_api_key } = settings;
      const data = await post("/models", { provider, base_url, api_key, clear_api_key, channel_id: editingChannelId });
      if (current()) {
        setCatalog(data);
        if (data.models.length) setPickerOpen(true);
      }
    } catch (exception) {
      if (current()) setCatalogError(exception.message);
    } finally {
      if (current()) setCatalogLoading(false);
    }
  });
  const submit = event => { event.preventDefault(); perform(async current => {
    if (!canSend) return;
    const [task_type, id] = task.split(":");
    const body = {
      prompt,
      ...(attachments.length ? { attachments: attachments.map(item => item.path) } : {}),
      platform,
      account_id: account ? Number(account) : null,
      mode,
      channel_id: activeChannelId,
      model: chatModel,
      ...(canContinue ? { parent_run_id: run.id } : {}),
      ...(mode === "diagnose" ? { task_type, task_id: Number(id) } : {}),
    };
    const signature = JSON.stringify(body);
    if (submission.current?.signature !== signature) submission.current = { signature, id: crypto.randomUUID() };
    const data = await post("/runs", { ...body, request_id: submission.current.id });
    submission.current = null;
    if (current()) {
      stickToBottom.current = true;
      if (!body.parent_run_id) { setTurns([data]); setHasOlderTurns(false); } else setTurns(previous => [...previous, data].slice(-30));
      if (body.parent_run_id && turns.length >= 30) setHasOlderTurns(true);
      setRun(data); setPrompt(""); setAttachments([]); setForceNew(false); setReload(value => value + 1); focusComposer();
    }
  }); };
  const apply = (workflow, runId, stepOverrides) => perform(async current => {
    const body = { confirmed: true, plan_hash: workflow.plan_hash, ...(stepOverrides ? { step_overrides: stepOverrides } : {}) };
    const updated = await post(`/workflows/${workflow.id}/apply`, body);
    if (current()) {
      const patch = item => item.id === runId ? { ...item, workflows: item.workflows.map(plan => plan.id === updated.id ? updated : plan) } : item;
      setTurns(previous => previous.map(patch)); setRun(previous => previous ? patch(previous) : previous);
    }
  });
  const loadRun = id => perform(async current => {
    const data = await request(`/runs/${id}/conversation`);
    if (current()) { setShowHistory(false); setTurns(data.runs); setRun(data.runs.at(-1)); setHasOlderTurns(data.has_more); setForceNew(false); stickToBottom.current = true; setView("chat"); focusComposer(); }
  });
  const stop = () => perform(async current => { const data = await post(`/runs/${run.id}/cancel`); if (current()) updateTurn(data); });

  const accounts = context?.accounts?.accounts || [];
  const tasks = (context?.tasks?.tasks || []).filter(item => !account || String(item.account_id) === account);
  const currentTask = pageContext?.task;
  const useCurrentTask = () => {
    if (platform !== pagePlatform) pendingContextTask.current = `${currentTask.task_type}:${currentTask.id}`;
    setScope("follow"); setAccount(""); setMode("diagnose"); setView("chat");
    if (chatOptions.current) chatOptions.current.open = true;
    setTask(`${currentTask.task_type}:${currentTask.id}`);
    if (!prompt.trim()) setPrompt(`分析${taskText[currentTask.task_type] || currentTask.task_type}任务 #${currentTask.id} 的状态、可能原因和处理步骤。`);
  };
  const availableTasks = [...tasks];
  if (externalTask && !availableTasks.some(item => item.task_type === externalTask.task_type && item.id === externalTask.id)) availableTasks.unshift(externalTask);
  if (currentTask && (!platform || platform === pagePlatform) && !account &&
      !availableTasks.some(item => item.task_type === currentTask.task_type && item.id === currentTask.id)) availableTasks.unshift(currentTask);
  const metrics = context?.metrics;
  const counts = Object.values(metrics?.task_status_counts || {});
  const total = counts.reduce((sum, group) => sum + Object.values(group).reduce((a, b) => a + b, 0), 0);
  const failures = counts.reduce((sum, group) => sum + (group.failed || 0) + (group.partial || 0) + (group.uncertain || 0), 0);
  const canContinue = !!run?.can_continue && !forceNew && !running(run) && run.platform === platform
    && (run.account_id || null) === (account ? Number(account) : null) && run.mode === mode && run.channel_id === activeChannelId
    && (mode !== "diagnose" || `${run.task_type}:${run.task_id}` === task);
  const canSend = !busy && !uploadingImages && !dirty && !addingModel && !running(run) && activeSettings?.enabled && !!chatModel.trim() && !!prompt.trim() && (mode !== "diagnose" || !!task);
  const hasDetectedLocalPath = findUnattachedPaths(prompt, attachments);
  const modelChoices = [...(activeSettings?.models || [])];
  if (activeSettings?.model && !modelChoices.some(item => item.id === activeSettings.model)) modelChoices.unshift({ id: activeSettings.model, name: activeSettings.model });
  const conversationMap = new Map();
  history.forEach(item => { const id = item.conversation_id || item.id; if (!conversationMap.has(id)) conversationMap.set(id, item); });
  const conversationList = [...conversationMap.values()].filter(item => `${item.conversation_title || ""} ${item.prompt}`.toLocaleLowerCase().includes(historyQuery.trim().toLocaleLowerCase()));

  const channelOptions = channels.map(item => ({ value: item.id, label: `${channelName(item)}${!item.enabled ? "（未启用）" : ""}`, disabled: !item.base_url || !item.model }));
  const modelOptions = modelChoices.length ? modelChoices.map(item => ({ value: item.id, label: item.name || item.id })) : [{ value: "", label: "请先配置模型" }];
  const scopeOptions = [
    { value: "follow", label: isPageMode ? `跟随 · ${platformText[pagePlatform] || "全平台"}` : `跟随顶部平台 · ${platformText[pagePlatform] || "全平台"}` },
    { value: "", label: "全平台" },
    ...Object.entries(platformText).map(([key, name]) => ({ value: key, label: name })),
  ];
  const modeOptions = [
    { value: "chat", label: "智能助手（自由对话 + 自动生成任务卡）", shortLabel: "智能助手" },
    { value: "workflow", label: "生成卡片（专注规划发布 / 采集 / 监控）", shortLabel: "生成卡片" },
    { value: "diagnose", label: "故障诊断（针对单条任务深度排查）", shortLabel: "故障诊断" },
  ];
  const accountOptions = [
    { value: "", label: isPageMode ? "全部账号" : (platform ? "当前范围全部账号" : "全平台全部账号") },
    ...accounts.map(item => ({ value: String(item.id), label: `#${item.id} · ${item.alias || item.nickname || "未命名"}${!platform ? ` · ${platformText[item.platform]}` : ""}${item.account_role === "publish" ? " [主号]" : item.account_role === "crawler" ? " [采号]" : ""}` })),
  ];
  const taskOptions = [
    { value: "", label: "选择最近的任务" },
    ...availableTasks.map(item => ({
      value: `${item.task_type}:${item.id}`,
      label: `${taskText[item.task_type] || item.task_type} #${item.id} · ${item.status || (item.enabled ? "启用" : "暂停")}${!platform && item.platform ? ` · ${platformText[item.platform]}` : ""}${item.error || item.last_error ? " · 有错误记录" : ""}`,
    })),
  ];

  const banners = <>
    {error && <div className="agent-error agent-banner" role="alert" tabIndex={-1} ref={alert}><span>{error}</span><button type="button" className="agent-banner-close" aria-label="关闭提示" onClick={() => setError("")}><Icon name="x" /></button></div>}
    {streamIssue && <div className="agent-notice agent-banner agent-stream-issue" role="status"><span>{streamIssue}</span></div>}
    {notice && <div className="agent-notice agent-banner" role="status"><span>{notice}</span><button type="button" className="agent-banner-close" aria-label="关闭提示" onClick={() => setNotice("")}><Icon name="x" /></button></div>}
  </>;

  const armDeleteConfirm = convId => {
    clearTimeout(deleteConfirmTimer.current);
    setConfirmDeleteId(convId);
    deleteConfirmTimer.current = setTimeout(() => { if (mounted.current) setConfirmDeleteId(cur => cur === convId ? "" : cur); }, 4200);
  };

  const renderHistoryItems = (compact = false) => !conversationList.length
    ? <div className="agent-empty"><Icon name="clock" /><p>{historyQuery ? "没有匹配的对话" : "还没有对话记录"}</p></div>
    : <ul className={`agent-history${compact ? " agent-history-rail" : ""}`}>{conversationList.map(item => {
        const rawTs = item.created_at ? String(item.created_at) : "";
        const parsedTs = rawTs ? new Date(rawTs.endsWith("Z") || /[+-]\d\d:\d\d$/.test(rawTs) ? rawTs : `${rawTs}Z`) : null;
        const timeLabel = parsedTs && !Number.isNaN(parsedTs.getTime()) ? parsedTs.toLocaleString(undefined, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
        const rawTitle = item.conversation_title || item.prompt || "未命名对话";
        const displayTitle = compact ? formatHistoryTitle(item) : rawTitle;
        const convId = item.conversation_id || item.id;
        const isActive = (run?.conversation_id || run?.id) === convId;
        const confirming = confirmDeleteId === convId;
        const itemRunning = ["queued", "running"].includes(item.status);
        return <li key={item.id}>
          <div className="agent-hist-row" data-active={isActive || undefined} data-confirming={confirming || undefined}>
            <button type="button" className="ghost agent-hist-main" disabled={busy || running(run)} title={rawTitle}
              aria-pressed={isActive} onClick={() => { setConfirmDeleteId(""); loadRun(item.id); }}>
              <span className="agent-hist-title">{displayTitle}</span>
              <small className="agent-hist-meta">
                <i className="agent-hist-dot" data-status={item.status} aria-hidden="true" />
                {compact
                  ? `${platformText[item.platform] || "全平台"}${timeLabel ? ` · ${timeLabel}` : ""}`
                  : `${platformText[item.platform] || "全平台"} · ${item.model_name} · ${statusText[item.status] || item.status}${timeLabel ? ` · ${timeLabel}` : ""}`}
              </small>
            </button>
            {!itemRunning && <button type="button" className={`ghost agent-hist-del${confirming ? " is-confirm" : ""}`}
              disabled={busy || running(run)} aria-label={confirming ? `确认删除对话 ${displayTitle}` : `删除对话 ${displayTitle}`}
              title={confirming ? "再次点击确认删除（不影响已创建的业务任务）" : "删除该条历史对话"}
              onClick={event => {
                event.stopPropagation();
                if (confirming) deleteConversation(convId);
                else armDeleteConfirm(convId);
              }}>
              {confirming ? <span>确认删</span> : <Icon name="trash" />}
            </button>}
          </div>
        </li>;
      })}</ul>;

  const starterItems = [
    {
      icon: "image",
      label: platform ? `看素材写${platformText[platform]}并发布` : "看素材写多平台文案",
      desc: platform ? `拖图/视频、贴路径或从素材库选图，写${platformText[platform]}文案并存草稿` : "拖图/视频、贴路径或从素材库挑选，写 11 平台文案并生成草稿卡",
      nextMode: "chat",
      value: platform
        ? `帮我看看这些素材，按${platformText[platform]}平台风格写一份标题、正文和话题，并生成${platformText[platform]}发布确认卡片（先存本地草稿）。`
        : "帮我看看这些素材，结合我已登录的可发布账号，按对应平台风格写标题、正文和话题（支持单平台或跨平台矩阵群发），并生成发布确认卡片（先存本地草稿）。",
    },
    {
      icon: "download",
      label: "链接下载与爆款拆解",
      desc: "贴抖音 / 小红书 / B 站 / TikTok 分享链接，无水印下载并拆解脚本",
      nextMode: "workflow",
      value: "帮我解析并无水印下载这条分享链接（请将链接粘贴在下方），顺便看看如何拆解成同款爆款脚本：",
    },
    {
      icon: "target",
      label: "规划采集与增长监控",
      desc: "一键创建关键词采集、主页/评论监控、推荐流或 0 播增长预警",
      nextMode: "workflow",
      value: "帮我规划关键词采集、主页监控、评论监控、推荐流采集或作品增长预警任务；缺少的参数先问我。",
    },
    {
      icon: "alert",
      label: "运营复盘与异常排查",
      desc: "汇总近 7 日矩阵表现、失效/风控账号与近期失败任务，给出修复步骤",
      nextMode: "chat",
      value: "帮我做一次运营体检：总结近七天任务与账号指标，排查失效或风控账号以及近期失败任务，列出证据和处理步骤。",
    },
  ];

  const quickChips = [
    { label: "查失效 / 风控账号", prompt: "检查我所有已添加的账号状态，列出已失效、受限或触发风控的账号及处理建议。" },
    { label: "查最近失败任务", prompt: "列出最近失败或部分完成的采集、发布、监控任务，分析原因并给出可执行修复步骤。" },
    { label: "近 7 日高赞作品", prompt: "从汇总预览库和推荐流中找出近期点赞最高的作品，总结它们的标题套路与可复用选题。" },
    { label: "从素材库挑素材", action: () => setMediaPickerOpen(true) },
  ];

  const chatBody = <>
    {currentTask && <button type="button" className="ghost agent-context-action" onClick={useCurrentTask} disabled={busy}>带入当前任务进行诊断 <Icon name="next" /></button>}
    {activeSettings && !activeSettings.enabled && <div className="agent-setup-notice"><span>先配置并启用模型，即可开始对话（支持一键套用常用服务商）。</span><button type="button" className="ghost" onClick={() => setView("settings")}>配置模型 <Icon name="next" /></button></div>}
    {activeSettings?.enabled && !activeSettings.tool_calling && <div className="agent-setup-notice agent-tool-notice"><span>当前渠道未开启「原生工具调用」，仅纯文本回复，无法生成发布 / 采集 / 监控确认卡片。</span><button type="button" className="ghost" disabled={busy || dirty} onClick={enableToolCallingNow}>一键开启 <Icon name="bolt" /></button></div>}
    {!turns.length && (isPageMode ? <div className="agent-welcome agent-welcome-page">
      <span className="agent-welcome-mark"><Icon name="sparkles" /></span>
      <h3>今天想先处理哪件事？</h3>
      <p>支持拖入图片/视频、粘贴本地路径或直接选用汇总预览库素材，所有发布与采集先出确认卡再执行。</p>
      <div className="agent-starter-grid">{starterItems.map(item => <button key={item.label} type="button" className="ghost agent-starter-card" disabled={busy}
        onClick={() => { setMode(item.nextMode); setPrompt(item.value); focusComposer(); }}>
        <span className="agent-starter-ic"><Icon name={item.icon} /></span>
        <span className="agent-starter-copy"><b>{item.label}</b><small>{item.desc}</small></span>
      </button>)}</div>
      <div className="agent-quick-chips" aria-label="快捷指令">{quickChips.map(chip => <button key={chip.label} type="button" className="ghost agent-quick-chip" disabled={busy}
        onClick={() => {
          if (chip.action) { chip.action(); return; }
          setMode("chat"); setPrompt(chip.prompt); focusComposer();
        }}>{chip.label}</button>)}</div>
    </div> : <div className="agent-welcome"><span className="agent-welcome-mark"><Icon name="sparkles" /></span><h3>有什么可以帮你？</h3><p>拖图/选素材库写多平台文案、链接下载拆解、采集监控与故障排查。</p>
      <div className="agent-suggestions">{starterItems.map(item => <button key={item.label} type="button" className="ghost" disabled={busy}
        onClick={() => { setMode(item.nextMode); setPrompt(item.value); focusComposer(); }}>{item.label}<Icon name="next" /></button>)}</div>
    </div>)}
    {hasOlderTurns && <p className="field-help">当前显示最近 30 轮消息；更早记录仍保留在本地。</p>}
    <ChatMessages turns={turns} busy={busy || running(run)} statusText={statusText} platformText={platformText}
      onRetry={value => { setPrompt(value); focusComposer(); }} renderWorkflow={(workflow, turn) => <WorkflowCard workflow={workflow} run={turn} accounts={accounts} busy={busy} onApply={(item, stepOverrides) => apply(item, turn.id, stepOverrides)} />} />
    <ConversationUsage turns={turns} />
  </>;

  const composerHint = dirty || addingModel ? "模型配置有未保存更改，请先保存"
    : !activeSettings?.enabled ? "请先配置并启用模型"
    : running(run) ? "正在生成 · 可随时停止"
    : attachments.length ? `已附带 ${attachments.length} 个素材 · 仅发送附件栏中的文件`
    : turns.length ? (canContinue ? "连续对话 · 写操作先确认" : "范围或渠道已变 · 将开启新对话")
    : "Enter 发送 · 拖入图片/视频或贴路径 · 写操作先确认";

  const composerDock = <div className="agent-composer-dock" hidden={!isPageMode && view !== "chat"} data-drag={dragOver || undefined}
    onDragOver={event => { event.preventDefault(); if (!dragOver) setDragOver(true); }}
    onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setDragOver(false); }}
    onDrop={event => { event.preventDefault(); setDragOver(false); if (event.dataTransfer?.files?.length) uploadImageFiles(event.dataTransfer.files); }}>
    <div className={isPageMode ? "agent-page-composer-inner" : undefined}>
      <input ref={fileInput} type="file" accept="image/*,video/*" multiple hidden onChange={event => uploadImageFiles(event.target.files)} />
      <form id="agent-composer-form" className="agent-composer-card" onSubmit={submit}>
        {!!attachments.length && <div className="agent-attachments-tray" aria-label="已附带的本地素材">
          {attachments.map((item, idx) => <div key={item.path} className={`agent-attachment-chip${item.kind === "video" ? " agent-attachment-video" : ""}`} title={`${item.path}${item.width && item.height ? ` · ${item.width}×${item.height}` : ""}`}>
            {item.kind === "video" || !item.preview_url
              ? <span className="agent-attachment-thumb-icon"><Icon name="film" /></span>
              : <img src={item.preview_url} alt={item.name} />}
            <span className="agent-attachment-meta">
              <b>{item.name}</b>
              <small>{item.kind === "video" ? "本地视频" : item.width && item.height ? `${item.width}×${item.height}` : "本地图片"}</small>
            </span>
            <button type="button" className="agent-attachment-remove" aria-label={`移除素材 ${item.name}`} disabled={busy}
              onClick={() => setAttachments(prev => prev.filter((_, i) => i !== idx))}><Icon name="x" /></button>
          </div>)}
          <span className="agent-attachment-count">{attachments.length}/{MAX_ATTACHMENTS}</span>
        </div>}
        <label className="agent-compose-label" htmlFor="agent-prompt"><span className="sr-only">问题或需求</span><textarea id="agent-prompt" ref={composer} rows={isPageMode ? 2 : 2} maxLength={4000} required value={prompt}
          placeholder={attachments.length ? `已附带素材 · 描述需求，如：写${platformText[platform] || "抖音 / 小红书 / 多平台"}文案并生成发布卡…` : mode === "workflow" ? "描述想创建的发布、采集或监控任务，先预览卡片再确认…" : turns.length ? "继续追问，或粘贴本地图片/视频路径…" : "给 AI 助手发消息，支持拖入图片/视频或粘贴本地路径…"}
          onChange={event => setPrompt(event.target.value)} disabled={busy}
          onPaste={event => {
            const files = [...(event.clipboardData?.files || [])].filter(f => f.type?.startsWith("image/") || f.type?.startsWith("video/"));
            if (files.length) { event.preventDefault(); uploadImageFiles(files); return; }
            const pastedText = event.clipboardData?.getData("text") || "";
            if (findUnattachedPaths(pastedText, attachments)) resolveTextPaths(pastedText, { silent: true });
          }}
          onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
          onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && !composing.current && event.nativeEvent.keyCode !== 229) {
            event.preventDefault(); if (canSend) event.currentTarget.form.requestSubmit();
          } }} /></label>
        <div className="agent-compose-controls">
          <div className="agent-compose-left">
            <button type="button" className="ghost agent-attach-button" disabled={busy || uploadingImages || attachments.length >= MAX_ATTACHMENTS}
              title="添加本地图片或视频（支持多选、拖拽或粘贴本地路径）" onClick={() => fileInput.current?.click()}>
              <Icon name="image" /><span>{uploadingImages ? "载入中…" : attachments.length ? `本地文件 (${attachments.length})` : "添加素材"}</span>
            </button>
            <button type="button" className="ghost agent-attach-button agent-library-button" disabled={busy || uploadingImages || attachments.length >= MAX_ATTACHMENTS}
              title="从 CreatorHub 汇总预览库挑选已下载的图文或视频" onClick={() => setMediaPickerOpen(true)}>
              <Icon name="library" /><span>素材库</span>
            </button>
            {hasDetectedLocalPath && attachments.length < MAX_ATTACHMENTS && <button type="button" className="ghost agent-path-detect-btn" disabled={busy || uploadingImages}
              onClick={() => resolveTextPaths(prompt)}>识别路径素材</button>}
            <span className="agent-compose-state">{composerHint}</span>
          </div>
          {running(run) ? <button type="button" className="agent-send-button agent-stop-button" disabled={busy} onClick={stop}><Icon name="x" /><span>停止</span></button> : <button type="submit" className="agent-send-button" disabled={!canSend}><Icon name="send" /><span>{busy ? "发送中…" : mode === "workflow" ? "生成卡片" : "发送"}</span></button>}
        </div>
      </form>
    </div>
  </div>;

  const mcpConfigSnippet = JSON.stringify({
    mcpServers: {
      creatorhub: {
        command: "python",
        args: ["-m", "app.agent.mcp_server"],
        env: {
          CREATORHUB_URL: typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:8000",
        },
      },
    },
  }, null, 2);

  const copyMcpSnippet = async () => {
    try {
      await navigator.clipboard.writeText(mcpConfigSnippet);
      setMcpCopied(true);
      clearTimeout(mcpCopyTimer.current);
      mcpCopyTimer.current = setTimeout(() => { if (mounted.current) setMcpCopied(false); }, 2200);
    } catch {
      flashNotice("无法自动写入剪贴板，请手动选中上方 JSON 复制。", 3600);
    }
  };

  const normalizedBaseUrl = String(settings?.base_url || "").trim().replace(/\/+$/, "").toLowerCase();
  const isCustomRelayUrl = Boolean(normalizedBaseUrl && !KNOWN_FIXED_URLS.has(normalizedBaseUrl));
  const baseUrlPlaceholder = settings?.provider === "anthropic"
    ? "https://api.anthropic.com 或你的 Claude 中转站域名"
    : settings?.provider === "openai_responses"
      ? "https://你的中转站域名（如 https://example.com）"
      : "https://你的中转站域名/v1 或 https://api.openai.com/v1";

  const settingsContent = <>
    {!!channels.length && <ChannelList channels={channels} activeId={activeChannelId} editingId={editingChannelId} busy={busy} dirty={dirty || addingModel}
      onEdit={editChannel} onActivate={activateChannel} onDelete={removeChannel} onAdd={() => { editChannel(newChannel()); setDirty(true); }} />}
    {settings && <p className="agent-channel-editing" ref={editingBanner}>{editingChannelId ? `正在编辑：${channelName({ ...settings, id: editingChannelId })}${editingChannelId === activeChannelId ? " · 当前使用中" : " · 备用渠道"}` : "新建模型渠道 · 填完地址、密钥和模型后点右下角「保存并使用」"}</p>}
    {!settings ? <p role="status">{error ? "配置读取失败，请点击顶部刷新重试。" : "正在读取配置…"}</p> : <form id="agent-settings-form" className="agent-form agent-provider-form" onSubmit={save}>
      <section className="agent-settings-card agent-preset-section" aria-label="快捷服务商与第三方中转预设">
        <div className="agent-settings-card-head">
          <h4>选择接入方式：第三方中转站或官方服务商</h4>
          <span className="field-help">支持任意 OneAPI / NewAPI / 自建转发站；点选预设自动匹配接口协议</span>
        </div>
        <div className="agent-preset-group">
          <span className="agent-preset-group-label">第三方中转 / 聚合网关</span>
          <div className="agent-preset-grid">
            {RELAY_PRESETS.map(preset => {
              const matched = preset.isRelay
                ? (isCustomRelayUrl && settings.provider === preset.provider)
                : (normalizedBaseUrl && normalizedBaseUrl === preset.base_url.toLowerCase());
              return <button key={preset.id} type="button" className="ghost agent-preset-chip"
                data-relay={preset.isRelay || undefined} data-active={matched || undefined} disabled={busy}
                onClick={() => applyPreset(preset)}>
                <b>{preset.name}</b>
                <small>{preset.badge}</small>
              </button>;
            })}
          </div>
        </div>
        <div className="agent-preset-group">
          <span className="agent-preset-group-label">主流官方直连 / 本地模型</span>
          <div className="agent-preset-grid agent-preset-grid-3">
            {OFFICIAL_PRESETS.map(preset => {
              const matched = normalizedBaseUrl && normalizedBaseUrl === preset.base_url.toLowerCase();
              return <button key={preset.id} type="button" className="ghost agent-preset-chip"
                data-active={matched || undefined} disabled={busy}
                onClick={() => applyPreset(preset)}>
                <b>{preset.name}</b>
                <small>{preset.badge}</small>
              </button>;
            })}
          </div>
        </div>
      </section>

      <section className="agent-settings-card" aria-label="基础连接与模型">
        <div className="agent-settings-card-head">
          <h4>基础连接与模型</h4>
          <span className="field-help">填好地址、密钥和模型后，可直接点左下角「测试当前配置」免保存验证</span>
        </div>
        <div className="agent-fields">
          <label htmlFor="agent-display-name">渠道名称<input id="agent-display-name" value={settings.display_name} maxLength={80} placeholder="例如：我的中转站 / 阿里百炼"
            onChange={event => updateSetting("display_name", event.target.value)} disabled={busy} /></label>
          <div className="agent-field-stack"><label htmlFor="agent-provider">API 协议</label>
            <SelectBox id="agent-provider" full value={settings.provider} onChange={val => updateSetting("provider", val)} disabled={busy}
              options={[
                { value: "openai_compatible", label: "OpenAI Chat Completions（多数中转通用）" },
                { value: "openai_responses", label: "OpenAI Responses（GPT-5 / Codex 中转）" },
                { value: "anthropic", label: "Anthropic Messages（Claude 协议中转）" },
              ]} /></div>
        </div>
        <label htmlFor="agent-base">API 地址（Base URL）<input id="agent-base" type="url" value={settings.base_url} maxLength={500} placeholder={baseUrlPlaceholder} aria-describedby="agent-base-hint"
          onChange={event => updateSetting("base_url", event.target.value)} disabled={busy} /></label>
        <p id="agent-base-hint" className="field-help agent-input-hint">支持任意第三方中转站 / OneAPI / NewAPI：填站点域名（如 https://xxx.com）或带 /v1 前缀均可，无需填 /chat/completions 或 /models；若中转站使用非 /v1 自定义根路径，可在下方高级参数选「原样拼接」。</p>
        {dirty && settings.api_key_set && !settings.api_key && !settings.clear_api_key && savedSettings.current
          && (settings.base_url !== savedSettings.current.base_url || settings.provider !== savedSettings.current.provider)
          && <p className="agent-notice agent-notice-warn agent-key-reenter-hint" role="status">已更换 API 地址或协议：请重新粘贴新站点对应的 API 密钥/令牌（本机免鉴权服务可勾选清除旧密钥）。</p>}
        <label htmlFor="agent-key">API 密钥 / 中转令牌<input id="agent-key" type="password" autoComplete="off" value={settings.api_key} maxLength={4096}
          placeholder={settings.api_key_set ? "已安全保存在本地，留空则沿用原密钥" : "粘贴 API Key 或中转站令牌（sk-...）；本机 Ollama 可留空"} onChange={event => updateSetting("api_key", event.target.value)} disabled={busy || settings.clear_api_key} /></label>
        {settings.api_key_set && <div className="agent-key-options"><label className="agent-check"><input type="checkbox" checked={settings.clear_api_key}
          onChange={event => updateSetting("clear_api_key", event.target.checked)} disabled={busy} />清除已保存的旧密钥</label></div>}
        <div className="agent-model-catalog" aria-busy={catalogLoading}>
          <div className="agent-section-head">
            <label htmlFor="agent-model">当前使用的模型</label>
            <div className="agent-catalog-head-btns">
              <button type="button" className="ghost" ref={fetchModelsButton} data-spinning={catalogLoading || undefined} disabled={busy || addingModel || !settings.base_url.trim()} onClick={loadModels} aria-label={catalogLoading ? "正在获取…" : "获取可用模型"} title="使用当前填写的地址和密钥拉取可用模型列表，无需先保存">
                <Icon name="refresh" />{catalogLoading ? "拉取中…" : "拉取可用模型"}</button>
              <button type="button" className="ghost" ref={addModelButton} aria-expanded={addingModel} aria-controls="agent-add-model" disabled={busy || addingModel}
                onClick={() => { setModelDraftError(""); setAddingModel(true); }}><Icon name="plus" />手动添加</button>
            </div>
          </div>
          <input id="agent-model" value={settings.model} maxLength={160} placeholder="填站点支持的模型 ID（如 gpt-4o、claude-sonnet-4），或点击上方拉取"
            onChange={event => updateSetting("model", event.target.value)} disabled={busy} />
          {!!settings.models.length && <SelectBox id="agent-model-catalog" full value={settings.models.some(item => item.id === settings.model) ? settings.model : ""}
            disabled={busy || !settings.models.length} onChange={val => { if (val) updateSetting("model", val); }} ariaDescribedBy="agent-catalog-status"
            options={[
              { value: "", label: "从已保存模型目录中快选…" },
              ...settings.models.map(item => ({ value: item.id, label: item.name && item.name !== item.id ? `${item.name} · ${item.id}` : item.id })),
            ]} />}
          <p id="agent-catalog-status" className="field-help" role="status">{catalogLoading ? "正在读取上游模型目录…" : catalog
            ? `已拉取 ${catalog.count} 个模型${catalog.truncated ? "（列表已截断）" : ""}，当前目录共 ${settings.models.length} 个。`
            : settings.models.length ? `已收录 ${settings.models.length} 个常用模型，可在对话顶部随时切换。` : "若第三方中转站未开放 /models 列表，直接手动输入站内模型 ID 即可；想让 AI 看图写文案，推荐选择视觉多模态模型。"}</p>
          {catalogError && <div className="agent-error" role="alert">{catalogError}{catalog?.models.length ? " 上次成功获取的列表已保留。" : ""}</div>}
          {!!catalog?.models.length && <div className="agent-catalog-actions">
            <button type="button" className="ghost" disabled={busy || addingModel} onClick={() => setPickerOpen(true)}>重新勾选上游模型</button>
          </div>}
          {addingModel && <div id="agent-add-model" className="agent-model-editor" role="group" aria-label={editingModel ? "配置模型" : "添加模型"}
            onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeModelEditor(); }
              else if (event.key === "Enter" && event.target.tagName === "INPUT") { event.preventDefault(); if (!busy) addModel(); } }}>
            <label htmlFor="agent-new-model-id">模型 ID<input id="agent-new-model-id" ref={modelIdInput} maxLength={160} value={modelDraft.id} placeholder="输入上游或中转站模型 ID" disabled={busy}
              aria-invalid={!!modelDraftError} aria-describedby={modelDraftError ? "agent-model-draft-error" : undefined}
              onChange={event => { setModelDraft(previous => ({ ...previous, id: event.target.value })); setModelDraftError(""); }} /></label>
            <label htmlFor="agent-new-model-name">显示别名（可选）<input id="agent-new-model-name" maxLength={200} value={modelDraft.name} placeholder="留空使用模型 ID" disabled={busy}
              onChange={event => setModelDraft(previous => ({ ...previous, name: event.target.value }))} /></label>
            {modelDraftError && <p id="agent-model-draft-error" className="agent-error" role="alert">{modelDraftError}</p>}
            <div className="agent-catalog-actions"><button type="button" className="ghost" disabled={busy} onClick={closeModelEditor}>{editingModel ? "取消编辑" : "取消添加"}</button><button type="button" disabled={busy} onClick={addModel}>{editingModel ? "保存模型" : "添加并使用"}</button></div>
          </div>}
          {!!settings.models.length && <details className="agent-details agent-directory-disclosure"><summary>管理已收录的 {settings.models.length} 个模型</summary>
            <ModelDirectory models={settings.models} currentModel={settings.model} busy={busy || addingModel}
              onRename={(id, name) => updateSetting("models", settings.models.map(item => item.id === id ? { ...item, name } : item))}
              onRemove={id => updateSetting("models", settings.models.filter(item => item.id !== id))}
              onEdit={item => { setEditingModel(item.id); setModelDraft({ id: item.id, name: item.name }); setModelDraftError(""); setAddingModel(true); }} />
          </details>}
        </div>
        <div className="agent-toggle-stack">
          <label className="agent-check"><input type="checkbox" checked={settings.enabled} onChange={event => updateSetting("enabled", event.target.checked)} disabled={busy} />
            <span className="agent-check-copy"><b>启用此模型渠道</b><small>开启后即可在 AI 助手中对话与分析</small></span>
          </label>
          <label className="agent-check"><input type="checkbox" checked={settings.tool_calling} onChange={event => updateSetting("tool_calling", event.target.checked)} disabled={busy} />
            <span className="agent-check-copy"><b>允许生成任务确认卡片（推荐开启）</b><small>开启原生工具调用后，AI 可查账号/素材并直接生成发布、采集、监控确认卡；极少数老旧中转若报 tools 参数错可关闭</small></span>
          </label>
        </div>
      </section>

      <section className="agent-settings-card" aria-label="本地素材授权目录">
        <div className="agent-settings-card-head">
          <h4>本地素材授权目录</h4>
          <span className="field-help">可选 · 仅当需要 AI 主动浏览你电脑里的素材文件夹时填写</span>
        </div>
        <label htmlFor="agent-local-dirs">额外授权目录（每行一个本地路径）
          <textarea id="agent-local-dirs" rows={2} value={(settings.local_media_dirs || []).join("\n")} disabled={busy}
            placeholder={"例如：\nD:\\素材库\\小红书配图\nE:\\剪辑成品"}
          onChange={event => updateSetting("local_media_dirs", event.target.value.split(/\r?\n/))} />
        </label>
        <p className="field-help">默认已可读取 CreatorHub 的汇总预览库/下载目录，以及你在聊天框直接拖入、点击「添加素材」或粘贴路径的任意本地图片与视频。</p>
      </section>

      <section className="agent-settings-card" aria-label="外部本地 Agent 接入">
        <div className="agent-settings-card-head">
          <h4>外部本地 Agent 接入（MCP）</h4>
          <span className="field-help">让 Claude Desktop、Cursor、Codex 等本地 Agent 直接联动 CreatorHub</span>
        </div>
        <div className="agent-toggle-stack">
          <label className="agent-check"><input type="checkbox" checked={settings.mcp_enabled} onChange={event => updateSetting("mcp_enabled", event.target.checked)} disabled={busy} />
            <span className="agent-check-copy"><b>开放本机 MCP 只读查询（13 个工具）</b><small>允许外部 Agent 查询账号、汇总素材库、近期任务、评论与增长指标</small></span>
          </label>
          <label className="agent-check"><input type="checkbox" checked={!!settings.mcp_visual_enabled} onChange={event => updateSetting("mcp_visual_enabled", event.target.checked)} disabled={busy || !settings.mcp_enabled} />
            <span className="agent-check-copy"><b>允许 MCP 请求视觉分析</b><small>默认只查图片信息。授权后，外部 Agent 可明确请求将图片发送给配置的视觉模型，可能产生费用。</small></span>
          </label>
          <label className="agent-check"><input type="checkbox" checked={!!settings.mcp_write_enabled} onChange={event => updateSetting("mcp_write_enabled", event.target.checked)} disabled={busy || !settings.mcp_enabled} />
            <span className="agent-check-copy"><b>开放本机 MCP 写操作（发布 / 采集 / 监控 / 下载 / 提文案）</b><small>默认存本地草稿。外部 Agent 可显式请求直接入队发布，不经过本页确认卡；文案提取可能产生费用。</small></span>
          </label>
        </div>
        {settings.mcp_enabled && <div className="agent-mcp-snippet">
          <div className="agent-mcp-snippet-head">
            <span>MCP 客户端配置片段（复制填入 Claude Desktop / Cursor / Codex）</span>
            <button type="button" className="ghost agent-copy" data-copied={mcpCopied || undefined} onClick={copyMcpSnippet}>
              <Icon name={mcpCopied ? "check" : "copy"} /><span>{mcpCopied ? "已复制" : "复制 JSON"}</span>
            </button>
          </div>
          <pre><code>{mcpConfigSnippet}</code></pre>
        </div>}
      </section>

      <details className="agent-details agent-advanced-settings"><summary>高级接口参数（路径拼接、推理模式与 Token 上限，仅特殊中转站需调整）</summary><div className="agent-form">
        <div className="agent-fields">
          <div className="agent-field-stack"><label htmlFor="agent-path-mode">推理接口路径模式</label>
            <SelectBox id="agent-path-mode" full value={settings.api_path_mode} onChange={val => updateSetting("api_path_mode", val)} disabled={busy}
              options={[
                { value: "auto", label: "自动：纯域名补 /v1，已有前缀保留" },
                { value: "exact", label: "原样拼接：保留自定义根路径（非 /v1 网关）" },
              ]} /></div>
          <div className="agent-field-stack"><label htmlFor="agent-token-param">兼容接口输出参数</label>
            <SelectBox id="agent-token-param" full value={settings.output_token_parameter} onChange={val => updateSetting("output_token_parameter", val)} disabled={busy}
              options={[
                { value: "max_tokens", label: "max_tokens（通用默认）" },
                { value: "max_completion_tokens", label: "max_completion_tokens（部分 o1/o3/GPT-5 中转）" },
              ]} /></div>
        </div>
        <div className="agent-field-stack"><label htmlFor="agent-reasoning-mode">推理 / 思考请求</label>
          <SelectBox id="agent-reasoning-mode" full value={settings.reasoning_mode} onChange={val => updateSetting("reasoning_mode", val)} disabled={busy} ariaDescribedBy="agent-reasoning-hint"
            options={[
              { value: "default", label: "跟随上游默认（不附加参数）" },
              ...(settings.provider === "openai_responses"
                ? [{ value: "summary", label: "请求可展示的推理摘要" }]
                : settings.provider === "anthropic"
                  ? [{ value: "adaptive", label: "自适应思考（adaptive）" }, { value: "enabled", label: "预算思考（enabled，旧版模型）" }]
                  : [{ value: "enabled", label: "启用 thinking 参数（如 DeepSeek 兼容接口）" }]),
            ]} /></div>
        <p id="agent-reasoning-hint" className="field-help">推理模式仅在所选模型支持时开启，可能增加耗时与 token 消耗；所有模式均使用流式返回。</p>
        {settings.provider === "anthropic" && settings.reasoning_mode === "enabled" && <label htmlFor="agent-thinking-budget">思考预算（token）<input id="agent-thinking-budget" type="number" min="1024" max={Math.min(12288, settings.max_output_tokens - 1)} value={settings.thinking_budget} disabled={busy} onChange={event => updateSetting("thinking_budget", Number(event.target.value))} /><span className="field-help">预算须小于下方单次输出上限，给最终答复预留空间。</span></label>}
        <div className="agent-fields agent-fields-3">
          <label htmlFor="agent-rounds">最多工具轮数<input id="agent-rounds" type="number" min="1" max="8" value={settings.max_rounds} onChange={event => updateSetting("max_rounds", Number(event.target.value))} disabled={busy} /></label>
          <label htmlFor="agent-timeout">单次超时（秒）<input id="agent-timeout" type="number" min="5" max="180" value={settings.timeout_seconds} onChange={event => updateSetting("timeout_seconds", Number(event.target.value))} disabled={busy} /></label>
          <label htmlFor="agent-tokens">单次输出上限<input id="agent-tokens" type="number" min="256" max="16384" value={settings.max_output_tokens} onChange={event => updateSetting("max_output_tokens", Number(event.target.value))} disabled={busy} /></label>
        </div>
      </div></details>
    </form>}
  </>;

  const settingsFooter = <div className="agent-settings-footer" hidden={view !== "settings" || !settings}>
    <button type="button" className="ghost agent-test-connection" disabled={busy || !settings?.base_url?.trim() || !settings?.model?.trim()}
      title={!settings?.base_url?.trim() || !settings?.model?.trim() ? "请先填写 API 地址与模型 ID" : "直接测试当前表单中的地址、密钥与模型（无需先保存）"}
      onClick={testCurrentConfig}><Icon name="bolt" /><span>测试当前配置</span></button>
    <button type="button" className="ghost" disabled={busy} onClick={cancelSettings}>取消</button>
    <button type="submit" form="agent-settings-form" disabled={busy || addingModel} aria-label={!editingChannelId && settings?.enabled ? "保存并使用" : "保存配置"} title={addingModel ? "请先添加或取消当前模型" : undefined}>
      {busy ? "处理中…" : (!editingChannelId && settings?.enabled ? "保存并使用" : "保存配置")}
    </button>
  </div>;

  const modelPickerModal = settings && <ModelPicker open={pickerOpen && activeVisible && view === "settings"} available={catalog?.models || []} configured={settings.models}
    returnFocus={fetchModelsButton} onOpenChange={setPickerOpen} onApply={models => {
      setSettings(previous => ({ ...previous, models, model: previous.model || models[0]?.id || "" })); setDirty(true); setNotice("");
    }} />;

  const transfer = typeof mediaPickerOpen === "object" && !!mediaPickerOpen;
  const mediaPickerModal = <MediaLibraryPicker
    open={!!mediaPickerOpen && (transfer || activeVisible)}
    onOpenChange={setMediaPickerOpen}
    platform={transfer ? mediaPickerOpen.platform || "" : platform}
    accountId={transfer ? null : account}
    source={transfer ? mediaPickerOpen : null}
    purpose={transfer ? "transfer" : "chat"}
    existingPaths={transfer ? [] : attachments.map(item => item.path)}
    maxMore={transfer ? 20 : Math.max(0, MAX_ATTACHMENTS - attachments.length)}
    chatRoom={busy || uploadingImages ? 0 : Math.max(0, MAX_ATTACHMENTS - attachments.length)}
    onPick={(files, target) => {
      if (target === "transfer") {
        return window.dispatchEvent(new CustomEvent("creatorhub:use-media", { detail: files, cancelable: true }));
      }
      if (busy || uploadingImages) return false;
      if (transfer) { setView("chat"); show(); }
      attachPathsList(files.map(f => f.path));
    }}
  />;

  if (isPageMode) {
    return <>
      {createPortal(<section className="agent-global agent-workspace agent-page-shell" aria-label="AI 助手全屏工作台">
        <aside className="agent-page-rail" data-expanded={showHistory || undefined} aria-label="历史对话与导航">
          <div className="agent-page-rail-head">
            <div className="agent-rail-brand">
              <span className="agent-rail-logo"><Icon name="sparkles" /></span>
              <strong>AI 助手</strong>
            </div>
            <div className="agent-rail-head-acts">
              <button type="button" className="ghost agent-mobile-history" aria-expanded={showHistory}
                aria-controls="agent-page-history" onClick={() => setShowHistory(prev => !prev)}>
                {showHistory ? "收起历史" : "历史"}
              </button>
              <button type="button" className="ghost agent-icon-button agent-rail-icon-btn" data-spinning={busy || undefined} disabled={busy}
                aria-label="刷新助手数据与记录" title="刷新数据与历史" onClick={() => { setError(""); setReload(value => value + 1); }}>
                <Icon name="refresh" />
              </button>
              <button type="button" className="ghost agent-page-new-btn" disabled={busy || running(run)} title="开启新对话" onClick={newConversation}>
                <Icon name="plus" /><span>新对话</span>
              </button>
            </div>
          </div>
          <div className="agent-page-rail-search">
            <div className="agent-rail-search-wrap">
              <Icon name="search" />
              <input id="agent-history-search" type="search" maxLength={200} value={historyQuery} placeholder="搜索对话…"
                aria-label="搜索历史对话" onChange={event => setHistoryQuery(event.target.value)} />
            </div>
          </div>
          <div className="agent-page-rail-list" id="agent-page-history">{renderHistoryItems(true)}</div>
          <div className="agent-page-rail-foot">
            <div className="agent-rail-seg" ref={railSegRef} role="tablist" aria-label="AI 工作台视图">
              <button type="button" role="tab" className="ghost agent-rail-nav-btn" aria-selected={view !== "settings"} data-state={view !== "settings" ? "active" : "inactive"} onClick={() => setView("chat")}>
                <Icon name="sparkles" /><span>对话</span>
              </button>
              <button type="button" role="tab" className="ghost agent-rail-nav-btn" aria-selected={view === "settings"} data-state={view === "settings" ? "active" : "inactive"} onClick={() => setView("settings")}>
                <Icon name="settings" /><span>模型与 MCP</span>{dirty && <span className="agent-unsaved" aria-hidden="true" />}
              </button>
            </div>
          </div>
        </aside>
        <div className="agent-page-main">
          {view !== "settings" ? <>
            <header className="agent-page-topbar">
              <div className="agent-page-topbar-row">
                <div className="agent-page-model-cluster">
                  <div className="agent-toolbar-field"><label className="sr-only" htmlFor="agent-chat-model">本次模型</label>
                    <SelectBox id="agent-chat-model" className="agent-ghost-select agent-ghost-select-model" value={chatModel} disabled={busy || dirty || addingModel || !modelChoices.length}
                      onChange={val => setChatModel(val)} options={modelOptions} /></div>
                  <span className="agent-topbar-slash" aria-hidden="true">/</span>
                  <div className="agent-toolbar-field"><label className="sr-only" htmlFor="agent-active-channel">当前渠道</label>
                    <SelectBox id="agent-active-channel" className="agent-ghost-select agent-ghost-select-channel" value={activeChannelId} disabled={busy || dirty || addingModel}
                      onChange={val => activateChannel(val)} options={channelOptions} /></div>
                  {running(run) && <span className="agent-page-live-pill"><i className="agent-working-dot" />生成中</span>}
                </div>
                <div className="agent-page-context-cluster">
                  <div id="agent-mode" className="agent-mode-seg" ref={modeSegRef} role="radiogroup" aria-label="工作模式">
                    {modeOptions.map(opt => <button key={opt.value} type="button" role="radio" className="ghost" aria-checked={mode === opt.value}
                      data-state={mode === opt.value ? "active" : "inactive"} disabled={busy} title={opt.label}
                      onClick={() => setMode(opt.value)}>{opt.shortLabel}</button>)}
                  </div>
                  <div className="agent-toolbar-field"><label className="sr-only" htmlFor="agent-scope">分析范围</label>
                    <SelectBox id="agent-scope" className="agent-pill-select" prefixIcon="globe" value={scope} onChange={val => setScope(val)} disabled={busy} options={scopeOptions} /></div>
                  <div className="agent-toolbar-field"><label className="sr-only" htmlFor="agent-account">限定账号</label>
                    <SelectBox id="agent-account" className="agent-pill-select" prefixIcon="user" value={account} onChange={val => { setAccount(val); setTask(""); }} disabled={busy} options={accountOptions} /></div>
                  {metrics && <span className="agent-page-stat-chip" title={`范围：${platformText[platform] || "全平台"} · 本地账号 ${metrics.accounts} · 近 7 日任务 ${total}（异常 ${failures}）`}>
                    {metrics.accounts} 账号 · {total} 任务{failures ? ` · ${failures} 异常` : ""}
                  </span>}
                </div>
              </div>
              {mode === "diagnose" && <div className="agent-page-diagnose-bar">
                <label htmlFor="agent-task">诊断任务</label>
                <SelectBox id="agent-task" full value={task} onChange={val => setTask(val)} disabled={busy} options={taskOptions} />
              </div>}
            </header>
            {banners}
            <div className="agent-scroll-wrap">
              <div className="agent-scroll agent-page-scroll" ref={scroll} onScroll={() => {
                if (!scroll.current) return;
                stickToBottom.current = scroll.current.scrollHeight - scroll.current.scrollTop - scroll.current.clientHeight < 72;
                if (stickToBottom.current) setNewMessages(false);
              }}>
                <div className={`agent-page-stream agent-chat${!turns.length ? " is-empty" : ""}`}>{chatBody}</div>
              </div>
              <button type="button" className="ghost agent-jump-latest" hidden={!newMessages} onClick={() => { stickToBottom.current = true; scroll.current.scrollTop = scroll.current.scrollHeight; setNewMessages(false); }}><Icon name="chevron" /><span>回到底部</span></button>
            </div>
            {composerDock}
          </> : <>
            <header className="agent-page-topbar agent-page-settings-bar">
              <div className="agent-page-settings-heading">
                <h3>模型渠道、素材目录与 MCP</h3>
                <p className="field-help">管理模型渠道与密钥、工具调用开关、本地素材授权目录及本机 MCP 权限</p>
              </div>
              <button type="button" className="ghost agent-page-back-btn" onClick={() => setView("chat")}>
                <Icon name="prev" /><span>返回对话</span>
              </button>
            </header>
            {banners}
            <div className="agent-scroll agent-page-settings-scroll">
              <div className="agent-page-settings-inner">{settingsContent}</div>
            </div>
            {settingsFooter}
          </>}
        </div>
      </section>, pageTarget)}
      {modelPickerModal}
      {mediaPickerModal}
    </>;
  }

  return <div className="agent-global">
    <section id="agent-dialog" className={`agent-window agent-workspace${view === "settings" ? " is-configuring" : ""}${expanded ? " is-expanded" : ""}`} hidden={!open && !closing}
      data-state={open ? "open" : closing ? "closing" : "closed"} inert={(!open && closing) || undefined}
      role="dialog" aria-modal="false" aria-labelledby="agent-title" aria-describedby="agent-description" ref={dialog}
      onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented) { event.preventDefault(); event.stopPropagation(); minimize(); } }}>
      <header className="agent-window-header">
        <span className="agent-avatar"><Icon name="automation" /></span>
        <div className="agent-window-heading"><h2 id="agent-title" tabIndex={-1} ref={title}>AI 助手</h2><p id="agent-description">运营副驾驶 · 看图创作、采集监控与任务确认</p></div>
        <button type="button" className="ghost agent-icon-button" data-spinning={busy || undefined} disabled={busy} aria-label="刷新助手数据与记录" title="刷新数据与记录"
          onClick={() => { setError(""); setReload(value => value + 1); }}><Icon name="refresh" /></button>
        <button type="button" className="ghost agent-icon-button" aria-label="在全屏 AI 助手页打开" title="进入左侧 AI 助手全屏工作台（保留当前对话与草稿）"
          onClick={openFullPage}><Icon name="external" /></button>
        <button type="button" className="ghost agent-icon-button agent-expand" aria-label={expanded ? "恢复浮窗大小" : "展开助手"} title={expanded ? "恢复浮窗大小" : "放大浮窗"}
          aria-pressed={expanded} onClick={() => setExpanded(value => !value)}><Icon name={expanded ? "overview" : "scan"} /></button>
        <button type="button" className="ghost agent-icon-button" aria-label="收起 AI 助手" title="收起（保留输入与分析）" onClick={minimize}><Icon name="chevron" /></button>
      </header>
      <Tabs.Root value={view} onValueChange={setView} className="agent-tabs-root">
        <Tabs.List className="agent-tabs" ref={tabsList} aria-label="助手功能">
          <Tabs.Trigger value="chat"><Icon name="sparkles" />助手</Tabs.Trigger>
          <Tabs.Trigger value="history"><Icon name="clock" />历史记录</Tabs.Trigger>
          <Tabs.Trigger value="settings" aria-label="模型设置" title={dirty ? "模型设置（有未保存更改）" : "模型设置"}><Icon name="settings" />模型设置{dirty && <span className="agent-unsaved" aria-hidden="true" />}</Tabs.Trigger>
        </Tabs.List>
        {banners}
        <div className="agent-chat-toolbar" hidden={view !== "chat"}>
          <div className="agent-toolbar-field"><label className="sr-only" htmlFor="agent-active-channel">当前渠道</label>
            <SelectBox id="agent-active-channel" full value={activeChannelId} disabled={busy || dirty || addingModel}
              onChange={val => activateChannel(val)} options={channelOptions} /></div>
          <div className="agent-toolbar-field"><label className="sr-only" htmlFor="agent-chat-model">本次模型</label>
            <SelectBox id="agent-chat-model" full value={chatModel} disabled={busy || dirty || addingModel || !modelChoices.length}
              onChange={val => setChatModel(val)} options={modelOptions} /></div>
          <button type="button" className="ghost agent-icon-button" disabled={busy || running(run)} aria-label="新建对话" title="新建对话（保留输入草稿）" onClick={newConversation}><Icon name="plus" /></button>
        </div>
        <div className="agent-scroll-wrap">
          <div className="agent-scroll" ref={scroll} onScroll={() => {
            if (view !== "chat" || !scroll.current) return;
            stickToBottom.current = scroll.current.scrollHeight - scroll.current.scrollTop - scroll.current.clientHeight < 72;
            if (stickToBottom.current) setNewMessages(false);
          }}>
            <Tabs.Content value="chat" forceMount hidden={view !== "chat"} className="agent-chat">
              <details className="agent-chat-options" ref={chatOptions}><summary>对话选项 · {mode === "diagnose" ? "故障诊断" : mode === "workflow" ? "生成卡片" : "智能助手"} · {platformText[platform] || "全平台"}</summary>
                <div className="agent-form">
                  <div className="agent-scope-row"><label htmlFor="agent-scope">分析范围</label>
                    <SelectBox id="agent-scope" full value={scope} onChange={val => setScope(val)} disabled={busy} options={scopeOptions} /></div>
                  <div className="agent-fields">
                    <div className="agent-field-stack"><label htmlFor="agent-mode">工作模式</label>
                      <SelectBox id="agent-mode" full value={mode} onChange={val => setMode(val)} disabled={busy} options={modeOptions} /></div>
                    <div className="agent-field-stack"><label htmlFor="agent-account">限定账号</label>
                      <SelectBox id="agent-account" full value={account} onChange={val => { setAccount(val); setTask(""); }} disabled={busy} options={accountOptions} /></div></div>
                  {mode === "diagnose" && <div className="agent-field-stack"><label htmlFor="agent-task">诊断任务</label>
                    <SelectBox id="agent-task" full value={task} onChange={val => setTask(val)} disabled={busy} options={taskOptions} /></div>}
                  <details className="agent-details agent-local-summary"><summary>本地数据摘要{metrics ? ` · ${metrics.accounts} 个账号 / ${total} 项任务` : ""}</summary>
                    <p className="field-help">近 7 天创建的任务中，失败 / 部分完成 / 结果不确定：{metrics ? failures : "—"} 项。按 UTC 创建时间筛选，统计当前状态，不代表历史成功率。数据未实时向平台刷新；账号选择仅限制本次分析。</p></details>
                </div>
              </details>
              <p className="agent-page-context">当前页面：{pageContext?.title || "工作台"}{scope === "follow" ? " · 跟随页面范围" : " · 使用指定范围"}</p>
              {chatBody}
            </Tabs.Content>
            <Tabs.Content value="history" forceMount hidden={view !== "history"}>
              <div className="agent-section-head"><h3>历史对话</h3><button type="button" className="ghost agent-new-chat-btn" disabled={busy || running(run)} onClick={newConversation}><Icon name="plus" />新建对话</button></div>
              <p className="field-help">打开对话不会重新调用模型。最近记录按对话归组；同范围、同渠道可继续追问。</p>
              <label className="agent-history-search" htmlFor="agent-history-search">搜索对话<input id="agent-history-search" type="search" maxLength={200} value={historyQuery} placeholder="搜索标题或最近的问题" onChange={event => setHistoryQuery(event.target.value)} /></label>
              {renderHistoryItems()}
            </Tabs.Content>
            <Tabs.Content value="settings" forceMount hidden={view !== "settings"}>{settingsContent}</Tabs.Content>
          </div>
          <button type="button" className="ghost agent-jump-latest" hidden={!newMessages || view !== "chat"} onClick={() => { stickToBottom.current = true; scroll.current.scrollTop = scroll.current.scrollHeight; setNewMessages(false); }}><Icon name="chevron" /><span>回到底部</span></button>
        </div>
      </Tabs.Root>
      {composerDock}
      {settingsFooter}
      <footer className="agent-window-footer"><Icon name="shield" /><span>受控本地看图 · 写操作先确认</span><span>{running(run) ? "处理中" : "CreatorHub"}</span></footer>
    </section>
    {modelPickerModal}
    {mediaPickerModal}
    <button id="agent-launcher" type="button" ref={launcher} className="agent-launcher" aria-label={open ? "收起全局 AI 助手" : "打开全局 AI 助手"}
      aria-expanded={open} aria-haspopup="dialog" aria-controls="agent-dialog" onClick={() => open ? minimize() : show()}>
      <Icon name="automation" /><span>{open ? "收起助手" : running(run) ? "正在处理…" : "AI 助手"}</span>
      {running(run) && <span className="agent-running-dot" aria-hidden="true" />}
    </button>
  </div>;
}
