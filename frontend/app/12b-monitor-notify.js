// 12b-monitor-notify.js — 全平台监控任务统一通知渠道与通知内容数据配置组件（主页作品 / 评论 / 弹幕）。
const _MN_FALLBACK_SCHEMAS = {
  monitor: {
    kind: "monitor",
    label: "主页作品监控",
    event_key: "new_work",
    event_label: "主页新作品",
    default_max_items: 6,
    default_text_limit: 60,
    default_fields: ["platform", "media_type", "work_desc", "metrics", "publish_time", "work_url"],
    fields: [
      { key: "platform", label: "平台标签", desc: "标题显示平台名（如 [小红书]）", default: true },
      { key: "media_type", label: "作品类型", desc: "标注 [视频] 或 [图集]", default: true },
      { key: "work_desc", label: "作品标题/文案", desc: "作品描述正文摘要", default: true },
      { key: "work_id", label: "作品 ID", desc: "平台作品/笔记唯一编号", default: false },
      { key: "metrics", label: "互动数据", desc: "作品点赞数、评论数", default: true },
      { key: "publish_time", label: "发布时间", desc: "作品发布时间戳（北京时间）", default: true },
      { key: "duration", label: "视频时长", desc: "视频长度（秒/分秒）", default: false },
      { key: "work_url", label: "作品直达链接", desc: "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", default: true },
      { key: "monitor_meta", label: "监控分组/标签", desc: "附带管理别名、分组与标签信息", default: false },
    ],
  },
  comment: {
    kind: "comment",
    label: "评论监控",
    event_key: "new_comment",
    event_label: "新评论提醒",
    default_max_items: 6,
    default_text_limit: 60,
    default_fields: ["platform", "work_desc", "work_id", "user_nickname", "comment_text", "ip_label", "comment_time", "work_url"],
    fields: [
      { key: "platform", label: "平台标签", desc: "标题显示平台名（如 [小红书]）", default: true },
      { key: "work_desc", label: "所属作品标题", desc: "展示产生新评论的作品/笔记标题", default: true },
      { key: "work_id", label: "所属作品 ID", desc: "展示作品/笔记编号", default: true },
      { key: "user_nickname", label: "评论人昵称", desc: "发表评论的用户名称", default: true },
      { key: "user_url", label: "评论人主页链接", desc: "附带评论发表者的主页直达链接（平台支持时显示）", default: false },
      { key: "comment_text", label: "评论正文", desc: "新评论具体内容", default: true },
      { key: "ip_label", label: "IP 属地", desc: "平台返回的评论用户地区标签", default: true },
      { key: "like_count", label: "评论点赞数", desc: "该条评论当前获赞数", default: false },
      { key: "comment_time", label: "评论时间", desc: "评论发表时间", default: true },
      { key: "reply_tag", label: "回复标识", desc: "标注主评论或二级回复", default: false },
      { key: "work_url", label: "作品直达链接", desc: "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", default: true },
      { key: "monitor_meta", label: "监控分组/标签", desc: "附带管理别名、分组与标签信息", default: false },
    ],
  },
  danmaku: {
    kind: "danmaku",
    label: "弹幕监控",
    event_key: "new_danmaku",
    event_label: "新弹幕提醒",
    default_max_items: 6,
    default_text_limit: 60,
    default_fields: ["platform", "work_desc", "video_time", "user_nickname", "danmaku_text", "work_url"],
    fields: [
      { key: "platform", label: "平台标签", desc: "标题显示平台名（抖音 / 哔哩哔哩）", default: true },
      { key: "work_desc", label: "所属视频标题", desc: "产生新弹幕的视频标题", default: true },
      { key: "work_id", label: "所属视频 ID", desc: "视频 BV 号或作品 ID", default: false },
      { key: "video_time", label: "视频时间点", desc: "弹幕在播放进度条中的位置（如 01:25）", default: true },
      { key: "user_nickname", label: "发送人昵称", desc: "发送弹幕的用户名称", default: true },
      { key: "danmaku_text", label: "弹幕正文", desc: "弹幕内容", default: true },
      { key: "like_count", label: "弹幕点赞数", desc: "该条弹幕点赞数", default: false },
      { key: "send_time", label: "发送时间", desc: "弹幕发送时间戳", default: false },
      { key: "work_url", label: "视频直达链接", desc: "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", default: true },
      { key: "monitor_meta", label: "监控分组/标签", desc: "附带管理别名、分组与标签信息", default: false },
    ],
  },
};

let _MN_SCHEMAS = _MN_FALLBACK_SCHEMAS;
let _MN_CHANNELS_LOADED = false;
let _MN_LOADING_PROMISE = null;
const _MN_STATES = new Map();

function _mnSchema(kind) {
  return (_MN_SCHEMAS && _MN_SCHEMAS[kind]) || _MN_FALLBACK_SCHEMAS[kind] || _MN_FALLBACK_SCHEMAS.monitor;
}

function _mnNormalizeState(kind, initial = {}) {
  const schema = _mnSchema(kind);
  const rawPayload = (initial && typeof initial.notify_payload === "object" && initial.notify_payload) || {};
  const validKeys = new Set((schema.fields || []).map(f => f.key));
  const rawFields = Array.isArray(rawPayload.fields) ? rawPayload.fields.filter(k => validKeys.has(k)) : null;
  const fields = (rawFields && rawFields.length) ? rawFields : [...(schema.default_fields || [])];
  const rawIds = Array.isArray(initial.notify_channel_ids) ? initial.notify_channel_ids : [];
  const channelIds = [...new Set(rawIds.map(x => Number(x)).filter(n => Number.isInteger(n) && n > 0))];
  const maxItems = Math.max(1, Math.min(20, Number(rawPayload.max_items || schema.default_max_items || 6) || 6));
  const textLimit = Math.max(20, Math.min(300, Number(rawPayload.text_limit || schema.default_text_limit || 60) || 60));
  return {
    kind,
    platform: initial.platform || (typeof PLATFORM !== "undefined" ? PLATFORM : "douyin"),
    notify_enabled: initial.notify_enabled !== false,
    notify_channel_ids: channelIds,
    notify_payload: {
      title_prefix: String(rawPayload.title_prefix || "").trim().slice(0, 40),
      max_items: maxItems,
      text_limit: textLimit,
      fields,
    },
  };
}

async function ensureMonitorNotifyData(force = false) {
  if (!force && _MN_CHANNELS_LOADED) return;
  if (_MN_LOADING_PROMISE) return _MN_LOADING_PROMISE;
  _MN_LOADING_PROMISE = (async () => {
    try {
      const [cs, meta] = await Promise.all([
        api("/api/notifications", { quiet: true }).catch(() => null),
        api("/api/notifications/meta", { quiet: true }).catch(() => null),
      ]);
      if (Array.isArray(cs)) {
        CHANNELS = cs;
        _MN_CHANNELS_LOADED = true;
      }
      if (meta && meta.monitor_notify_schemas && typeof meta.monitor_notify_schemas === "object") {
        _MN_SCHEMAS = { ..._MN_FALLBACK_SCHEMAS, ...meta.monitor_notify_schemas };
      }
      syncMonitorNotifyEditors();
    } finally {
      _MN_LOADING_PROMISE = null;
    }
  })();
  return _MN_LOADING_PROMISE;
}

function _mnPreviewText(state) {
  const pf = state.platform || (typeof PLATFORM !== "undefined" ? PLATFORM : "douyin");
  const pfLabel = (typeof PF_NAME !== "undefined" && PF_NAME[pf]) || pf || "平台";
  const p = state.notify_payload;
  const fset = new Set(p.fields || []);
  const maxItems = Math.max(1, Math.min(20, Number(p.max_items || 6) || 6));
  const trim = (s, lim) => {
    const t = String(s || "").trim();
    return t.length <= lim ? t : t.slice(0, Math.max(1, lim - 1)).trimEnd() + "…";
  };
  const prefix = p.title_prefix ? `【${p.title_prefix}】` : "";
  const pfTag = fset.has("platform") ? `[${pfLabel}] ` : "";
  const sampleUrl = ({
    xhs: "https://www.xiaohongshu.com/explore/67a1b2c3d4e5f6a7b8c9d0e1",
    rednote: "https://www.rednote.com/zh/discovery/item/67a1b2c3d4e5f6a7b8c9d0e1",
    douyin: "https://www.douyin.com/video/7481234567890123456",
    kuaishou: "https://www.kuaishou.com/short-video/3xabc123def456",
    bilibili: "https://www.bilibili.com/video/BV1xx411c7mD",
    tiktok: "https://www.tiktok.com/@creator/video/7481234567890123456",
    instagram: "https://www.instagram.com/p/C8Example01/",
    twitter: "https://x.com/creator/status/1890123456789012345",
    facebook: "https://www.facebook.com/permalink.php?story_fbid=1234567890",
    youtube: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    shipinhao: "https://channels.weixin.qq.com/web/pages/feed?oid=123456&nid=abc",
  })[pf] || "https://example.com/work/123";

  const hasUrl = fset.has("work_url");
  const metaLine = fset.has("monitor_meta") ? "归类：别名 重点竞品 · 分组 核心盯盘 · 标签 高意向" : "";

  if (state.kind === "monitor") {
    const samples = [
      { mtype: "[视频]", desc: "春季新品实测分享，附避坑清单与选购建议", wid: "67a1b2c3", likes: "1.2万", comments: "328", dur: "1:42", pt: "12-17 10:30" },
      { mtype: "[图集]", desc: "2026 春季通勤穿搭 6 套实拍对比", wid: "67a1b2c4", likes: "3,420", comments: "89", dur: "", pt: "12-17 09:15" },
    ];
    const title = `${prefix}${pfTag}新作品 +${samples.length} · 示例博主`;
    const sections = [];
    if (metaLine) sections.push(metaLine);
    const shown = samples.slice(0, maxItems);
    for (const s of shown) {
      const headParts = [];
      if (fset.has("media_type")) headParts.push(s.mtype);
      if (fset.has("work_desc")) headParts.push(trim(s.desc, p.text_limit));
      const bits = [];
      if (fset.has("metrics")) { bits.push(`赞 ${s.likes}`); bits.push(`评 ${s.comments}`); }
      if (fset.has("duration") && s.dur) bits.push(`时长 ${s.dur}`);
      if (fset.has("publish_time")) bits.push(s.pt);
      if (fset.has("work_id")) bits.push(`ID ${s.wid}`);
      const headline = headParts.join(" ").trim();
      if (headline && bits.length) sections.push(`▸ ${headline}\n${bits.join(" · ")}`);
      else if (headline) sections.push(`▸ ${headline}`);
      else if (bits.length) sections.push(`▸ ${bits.join(" · ")}`);
      else sections.push(`▸ ${s.wid}`);
    }
    if (samples.length > shown.length) {
      sections.push(`… 另有 ${samples.length - shown.length} 个未展开（共 ${samples.length} 个）`);
    }
    return { title, body: sections.join("\n\n") || title, hasUrl, url: hasUrl ? sampleUrl : "" };
  }

  if (state.kind === "comment") {
    const sampleUserUrl = ({
      xhs: "https://www.xiaohongshu.com/user/profile/5f1a2b3c4d5e6f7a8b9c0d1e",
      rednote: "https://www.rednote.com/user/profile/5f1a2b3c4d5e6f7a8b9c0d1e",
      douyin: "https://www.douyin.com/user/MS4wLjABAAAAExampleUser",
      kuaishou: "https://www.kuaishou.com/profile/3xuser123456",
      bilibili: "https://space.bilibili.com/12345678",
      tiktok: "https://www.tiktok.com/@sample_user",
      instagram: "https://www.instagram.com/sample_user/",
      twitter: "https://x.com/sample_user",
      facebook: "https://www.facebook.com/sample.user",
      youtube: "https://www.youtube.com/@sample_user",
      shipinhao: "",
    })[pf] ?? "https://example.com/user/sample";
    const samples = [
      { reply: "[主评]", nick: "林小姐", ip: "上海", likes: "18", ct: "12-17 10:35", text: "请问这个在哪里买呀？有团购链接或者价格表吗，想入手！" },
      { reply: "[回复]", nick: "陈先生", ip: "广东", likes: "", ct: "12-17 10:32", text: "实测版型和面料都很舒服，已经回购第二件了" },
    ];
    const totalCount = 3;
    const title = `${prefix}${pfTag}新评论 +${totalCount} · 示例博主`;
    const headerLines = [];
    if (fset.has("work_desc")) headerLines.push(`作品：${trim("春季新品实测分享，附避坑清单与选购建议", Math.max(24, Math.min(48, p.text_limit)))}`);
    if (fset.has("work_id")) headerLines.push("ID：67a1b2c3d4e5f6a7b8c9d0e1");
    if (metaLine) headerLines.push(metaLine);
    const sections = [];
    if (headerLines.length) sections.push(headerLines.join("\n"));
    const shown = samples.slice(0, maxItems);
    for (const s of shown) {
      const lead = [];
      if (fset.has("reply_tag")) lead.push(s.reply);
      if (fset.has("user_nickname")) lead.push(s.nick);
      const bits = [];
      if (lead.length) bits.push(lead.join(" "));
      if (fset.has("ip_label") && s.ip) bits.push(s.ip);
      if (fset.has("like_count") && s.likes) bits.push(`赞 ${s.likes}`);
      if (fset.has("comment_time") && s.ct) bits.push(s.ct);
      const metaHead = bits.join(" · ");
      const txt = fset.has("comment_text") ? trim(s.text, p.text_limit) : "";
      let block = "▸ 新评论";
      if (metaHead && txt) block = `▸ ${metaHead}\n${txt}`;
      else if (txt) block = `▸ ${txt}`;
      else if (metaHead) block = `▸ ${metaHead}`;
      if (fset.has("user_url") && sampleUserUrl) block += `\n主页：${sampleUserUrl}`;
      sections.push(block);
    }
    const remaining = Math.max(0, totalCount - shown.length);
    if (remaining > 0 && maxItems < totalCount) {
      sections.push(`… 另有 ${remaining} 条未展开（共 ${totalCount} 条）`);
    }
    return { title, body: sections.join("\n\n") || title, hasUrl, url: hasUrl ? sampleUrl : "" };
  }

  const samples = [
    { stamp: "01:25", nick: "观众A", likes: "12", st: "12-17 10:36", text: "这段对比太真实了，求同款型号！" },
    { stamp: "03:40", nick: "观众B", likes: "", st: "12-17 10:38", text: "这个价位确实性价比拉满" },
  ];
  const title = `${prefix}${pfTag}新弹幕 +${samples.length} · 新品开箱实测`;
  const headerLines = [];
  if (fset.has("work_desc")) headerLines.push(`视频：${trim("新品开箱完整实测", Math.max(24, Math.min(48, p.text_limit)))}`);
  if (fset.has("work_id")) headerLines.push("ID：BV1xx411c7mD");
  if (metaLine) headerLines.push(metaLine);
  const sections = [];
  if (headerLines.length) sections.push(headerLines.join("\n"));
  const shown = samples.slice(0, maxItems);
  for (const s of shown) {
    const bits = [];
    if (fset.has("video_time")) bits.push(s.stamp);
    if (fset.has("user_nickname")) bits.push(s.nick);
    if (fset.has("like_count") && s.likes) bits.push(`赞 ${s.likes}`);
    if (fset.has("send_time") && s.st) bits.push(s.st);
    const metaHead = bits.join(" · ");
    const txt = fset.has("danmaku_text") ? trim(s.text, p.text_limit) : "";
    if (metaHead && txt) sections.push(`▸ ${metaHead}\n${txt}`);
    else if (txt) sections.push(`▸ ${txt}`);
    else if (metaHead) sections.push(`▸ ${metaHead}`);
    else sections.push("▸ 新弹幕");
  }
  if (samples.length > shown.length) {
    sections.push(`… 另有 ${samples.length - shown.length} 条未展开（共 ${samples.length} 条）`);
  }
  return { title, body: sections.join("\n\n") || title, hasUrl, url: hasUrl ? sampleUrl : "" };
}

function _mnJumpToNotifications() {
  if ($("uimodal") && getComputedStyle($("uimodal")).display !== "none" && typeof uiModalCancel === "function") {
    try { uiModalCancel(); } catch {}
  }
  if (typeof switchTab === "function") switchTab("notifications", true);
}

function _renderMonitorNotifyEditor(containerId) {
  const host = $(containerId);
  const state = _MN_STATES.get(containerId);
  if (!host || !state) return;
  const schema = _mnSchema(state.kind);
  const channels = Array.isArray(CHANNELS) ? CHANNELS : [];
  const enabledOn = state.notify_enabled !== false;
  const selectedCh = new Set(state.notify_channel_ids || []);
  const selectedFields = new Set(state.notify_payload.fields || []);
  const preview = _mnPreviewText(state);
  const typeTag = { feishu: "飞书", dingtalk: "钉钉", wecom: "企微", bark: "Bark", telegram: "TG" };

  const channelHtml = channels.length === 0
    ? `<div class="mn-empty-hint">尚未配置外部通知渠道（飞书 / 钉钉 / 企业微信 / Bark / Telegram），请先前往「通知渠道」添加；未指定渠道时默认广播给所有订阅「${esc(schema.event_label)}」的渠道。</div>`
    : `<div class="gm-channel-chips">
        ${channels.map(ch => {
          const active = selectedCh.has(ch.id);
          const tName = typeTag[ch.type] || ch.type || "";
          return `<button type="button" class="gm-pill sm${active ? " is-active" : ""}" data-mn-ch="${ch.id}"${!ch.enabled ? " disabled" : ""} title="${esc((ch.name || tName) + (ch.enabled ? "" : "（渠道已停用）"))}">
            ${ic(active ? "i-check" : "i-bell")}<span>${esc(ch.name || tName)}${!ch.enabled ? "（已停用）" : ""}</span>
          </button>`;
        }).join("")}
      </div>`;

  const fieldsHtml = `<div class="mn-field-chips">
    ${(schema.fields || []).map(f => {
      const active = selectedFields.has(f.key);
      return `<button type="button" class="gm-pill sm${active ? " is-active" : ""}" data-mn-field="${esc(f.key)}" title="${esc(f.desc || f.label)}">
        ${ic(active ? "i-check" : "i-plus")}<span>${esc(f.label)}</span>
      </button>`;
    }).join("")}
  </div>`;

  host.innerHTML = `<div class="mn-panel">
    <label class="switch-row mn-switch">
      <input type="checkbox" data-mn-enabled${enabledOn ? " checked" : ""}>
      <span class="switch-copy">
        <b>有新数据入库时推送消息通知</b>
        <span>${enabledOn ? "关闭后仅静默入库记录，不触发外部渠道与 Webhook 推送" : "当前已关闭推送，仅在软件内静默记录数据"}</span>
      </span>
    </label>
    ${enabledOn ? `
    <div class="mn-section">
      <div class="mn-sec-head">
        <span class="mn-sec-title">指定通知渠道 <small>${selectedCh.size ? `已定向选择 ${selectedCh.size} 个渠道` : `不选则推送给所有订阅「${esc(schema.event_label)}」的已启用渠道`}</small></span>
        <div class="mn-sec-actions">
          ${selectedCh.size ? `<button type="button" class="ghost sm" data-mn-clear-ch>改为全部订阅</button>` : ""}
          <button type="button" class="ghost sm" data-mn-manage-ch>管理渠道</button>
        </div>
      </div>
      ${channelHtml}
    </div>
    <div class="mn-section">
      <div class="mn-sec-head">
        <span class="mn-sec-title">通知内容数据信息 <small>自由勾选推送消息里携带的数据项（已选 ${selectedFields.size} 项）</small></span>
        <button type="button" class="ghost sm" data-mn-reset-payload>恢复默认</button>
      </div>
      ${fieldsHtml}
      <div class="form-grid cols-3 mn-payload-inputs">
        <div class="form-field">
          <label for="${esc(containerId)}-prefix">自定义标题前缀（可选）</label>
          <input id="${esc(containerId)}-prefix" data-mn-prefix maxlength="40" value="${esc(state.notify_payload.title_prefix || "")}" placeholder="如：高意向线索 / 竞品监测">
        </div>
        <div class="form-field">
          <label for="${esc(containerId)}-max">单次最多展示条数</label>
          <input id="${esc(containerId)}-max" data-mn-max type="number" min="1" max="20" step="1" inputmode="numeric" value="${state.notify_payload.max_items}">
          <div class="field-help">1 ~ 20 条，超出自动汇总</div>
        </div>
        <div class="form-field">
          <label for="${esc(containerId)}-limit">单条文案字数上限</label>
          <input id="${esc(containerId)}-limit" data-mn-limit type="number" min="20" max="300" step="10" inputmode="numeric" value="${state.notify_payload.text_limit}">
          <div class="field-help">20 ~ 300 字，避免刷屏</div>
        </div>
      </div>
    </div>
    <div class="mn-preview" aria-live="polite">
      <div class="mn-preview-head">
        <span>${ic("i-eye")} 推送样式实时预览（与 Bark / 飞书 / 钉钉 / 企微 / TG 实收一致）</span>
        ${preview.hasUrl ? `<span class="mn-preview-tag">${ic("i-link")} 底部附带直达跳转</span>` : `<span class="mn-preview-tag is-mut">不附带外链</span>`}
      </div>
      <div class="mn-preview-card">
        <div class="mn-preview-title" data-mn-prev-title>${esc(preview.title)}</div>
        <pre class="mn-preview-body" data-mn-prev-body>${esc(preview.body)}</pre>
        ${preview.hasUrl ? `<div class="mn-preview-link" data-mn-prev-link>${ic("i-link")}<span class="mn-preview-link-label">查看详情</span><span class="mn-preview-link-url">${esc(preview.url)}</span></div>` : ""}
      </div>
    </div>` : ""}
  </div>`;

  const enabledInput = host.querySelector("[data-mn-enabled]");
  if (enabledInput) {
    enabledInput.addEventListener("change", () => {
      state.notify_enabled = Boolean(enabledInput.checked);
      _renderMonitorNotifyEditor(containerId);
    });
  }
  host.querySelectorAll("[data-mn-ch]").forEach(btn => {
    btn.addEventListener("click", () => {
      const cid = Number(btn.dataset.mnCh);
      if (!cid) return;
      const list = state.notify_channel_ids || [];
      state.notify_channel_ids = list.includes(cid) ? list.filter(x => x !== cid) : [...list, cid];
      _renderMonitorNotifyEditor(containerId);
    });
  });
  const clearChBtn = host.querySelector("[data-mn-clear-ch]");
  if (clearChBtn) {
    clearChBtn.addEventListener("click", () => {
      state.notify_channel_ids = [];
      _renderMonitorNotifyEditor(containerId);
    });
  }
  const manageChBtn = host.querySelector("[data-mn-manage-ch]");
  if (manageChBtn) {
    manageChBtn.addEventListener("click", _mnJumpToNotifications);
  }
  host.querySelectorAll("[data-mn-field]").forEach(btn => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.mnField;
      if (!key) return;
      const cur = state.notify_payload.fields || [];
      if (cur.includes(key)) {
        if (cur.length <= 1) {
          toast("请至少保留一项通知内容数据字段", "err");
          return;
        }
        state.notify_payload.fields = cur.filter(k => k !== key);
      } else {
        const order = (schema.fields || []).map(f => f.key);
        const set = new Set([...cur, key]);
        state.notify_payload.fields = order.filter(k => set.has(k));
      }
      _renderMonitorNotifyEditor(containerId);
    });
  });
  const resetPayloadBtn = host.querySelector("[data-mn-reset-payload]");
  if (resetPayloadBtn) {
    resetPayloadBtn.addEventListener("click", () => {
      state.notify_payload = {
        title_prefix: "",
        max_items: schema.default_max_items || 6,
        text_limit: schema.default_text_limit || 60,
        fields: [...(schema.default_fields || [])],
      };
      _renderMonitorNotifyEditor(containerId);
    });
  }
  const syncLivePreview = () => {
    const pv = _mnPreviewText(state);
    const tEl = host.querySelector("[data-mn-prev-title]");
    const bEl = host.querySelector("[data-mn-prev-body]");
    if (tEl) tEl.textContent = pv.title;
    if (bEl) bEl.textContent = pv.body;
  };
  const prefixEl = host.querySelector("[data-mn-prefix]");
  if (prefixEl) {
    prefixEl.addEventListener("input", () => {
      state.notify_payload.title_prefix = prefixEl.value.trim().slice(0, 40);
      syncLivePreview();
    });
  }
  const maxEl = host.querySelector("[data-mn-max]");
  if (maxEl) {
    maxEl.addEventListener("input", () => {
      const n = Number(maxEl.value);
      if (Number.isFinite(n) && n >= 1 && n <= 20) {
        state.notify_payload.max_items = Math.round(n);
        syncLivePreview();
      }
    });
    maxEl.addEventListener("change", () => {
      const n = Math.max(1, Math.min(20, Math.round(Number(maxEl.value) || schema.default_max_items || 6)));
      state.notify_payload.max_items = n;
      maxEl.value = String(n);
      syncLivePreview();
    });
  }
  const limitEl = host.querySelector("[data-mn-limit]");
  if (limitEl) {
    limitEl.addEventListener("input", () => {
      const n = Number(limitEl.value);
      if (Number.isFinite(n) && n >= 20 && n <= 300) {
        state.notify_payload.text_limit = Math.round(n);
        syncLivePreview();
      }
    });
    limitEl.addEventListener("change", () => {
      const n = Math.max(20, Math.min(300, Math.round(Number(limitEl.value) || schema.default_text_limit || 60)));
      state.notify_payload.text_limit = n;
      limitEl.value = String(n);
      syncLivePreview();
    });
  }
}

function mountMonitorNotifyEditor(containerId, kind, initial = {}) {
  const state = _mnNormalizeState(kind, initial);
  _MN_STATES.set(containerId, state);
  _renderMonitorNotifyEditor(containerId);
  if (!_MN_CHANNELS_LOADED) ensureMonitorNotifyData(false);
}

function readMonitorNotifyEditor(containerId) {
  const state = _MN_STATES.get(containerId);
  if (!state) {
    return { notify_enabled: true, notify_channel_ids: [], notify_payload: null };
  }
  const schema = _mnSchema(state.kind);
  return {
    notify_enabled: Boolean(state.notify_enabled),
    notify_channel_ids: [...(state.notify_channel_ids || [])],
    notify_payload: {
      title_prefix: String(state.notify_payload.title_prefix || "").trim().slice(0, 40),
      max_items: Math.max(1, Math.min(20, Math.round(Number(state.notify_payload.max_items) || schema.default_max_items || 6))),
      text_limit: Math.max(20, Math.min(300, Math.round(Number(state.notify_payload.text_limit) || schema.default_text_limit || 60))),
      fields: (state.notify_payload.fields && state.notify_payload.fields.length)
        ? [...state.notify_payload.fields]
        : [...(schema.default_fields || [])],
    },
  };
}

function resetMonitorNotifyEditor(containerId, kind) {
  mountMonitorNotifyEditor(containerId, kind, {
    platform: typeof PLATFORM !== "undefined" ? PLATFORM : "douyin",
    notify_enabled: true,
    notify_channel_ids: [],
    notify_payload: null,
  });
}

function syncMonitorNotifyEditors(markChannelsLoaded = false) {
  if (markChannelsLoaded) _MN_CHANNELS_LOADED = true;
  for (const [containerId, state] of _MN_STATES.entries()) {
    if (!$(containerId)) {
      _MN_STATES.delete(containerId);
      continue;
    }
    if (["t-notify-cfg", "w-notify-cfg", "d-w-notify-cfg"].includes(containerId) && typeof PLATFORM !== "undefined") {
      state.platform = PLATFORM;
    }
    _renderMonitorNotifyEditor(containerId);
  }
}

function initInlineMonitorNotifyEditors() {
  const pairs = [
    ["t-notify-cfg", "monitor"],
    ["w-notify-cfg", "comment"],
    ["d-w-notify-cfg", "danmaku"],
  ];
  for (const [id, kind] of pairs) {
    if ($(id) && !_MN_STATES.has(id)) {
      mountMonitorNotifyEditor(id, kind, {
        platform: typeof PLATFORM !== "undefined" ? PLATFORM : "douyin",
      });
    } else if ($(id) && _MN_STATES.has(id)) {
      const st = _MN_STATES.get(id);
      if (typeof PLATFORM !== "undefined" && st.platform !== PLATFORM) {
        st.platform = PLATFORM;
        _renderMonitorNotifyEditor(id);
      }
    }
  }
  ensureMonitorNotifyData(false);
}

function monitorNotifyRowBadge(item) {
  if (!item) return "";
  if (item.notify_enabled === false) {
    return `<div class="mn-row-badge is-muted" title="已关闭此监控的消息通知，仅静默记录">${ic("i-bell")}<span>通知已关闭</span></div>`;
  }
  const bound = Array.isArray(item.bound_channels) ? item.bound_channels : [];
  const ids = Array.isArray(item.notify_channel_ids) ? item.notify_channel_ids : [];
  const prefix = String(item.notify_payload?.title_prefix || "").trim();
  if (bound.length > 0) {
    const names = bound.slice(0, 2).map(c => c.name || c.type).join("、");
    const extra = bound.length > 2 ? ` 等 ${bound.length} 个` : "";
    const tip = bound.map(c => (c.name || c.type) + (c.enabled === false ? "(停用)" : "")).join("、");
    return `<div class="mn-row-badge is-targeted" title="定向推送渠道：${esc(tip)}">${ic("i-bell")}<span>推送：${esc(names)}${extra}${prefix ? ` · ${esc(prefix)}` : ""}</span></div>`;
  }
  if (ids.length > 0) {
    return `<div class="mn-row-badge is-warn" title="指定的通知渠道可能已被删除，请点击「编辑」重新选择">${ic("i-bell")}<span>指定渠道已失效</span></div>`;
  }
  if (prefix) {
    return `<div class="mn-row-badge" title="全部订阅渠道 · 标题前缀：${esc(prefix)}">${ic("i-bell")}<span>前缀：${esc(prefix)}</span></div>`;
  }
  return "";
}
