// 10c-douyin-cli.js — 抖音官方开放 CLI (`douyin-open-cli`) 三步向导、自动保存配置、分账号扫码授权与连通实测。
function openDouyinCliSettings() {
  if (typeof switchTab === "function") switchTab("settings", true);
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "douyin-cli");
  globalThis.CreatorHubDouyinCli?.load?.();
}

const CreatorHubDouyinCli = (() => {
  let state = null;
  let authPollTimer = null;
  let authAccountId = 0;
  let authPollingInFlight = false;
  let lastVerificationUrl = "";
  let accFilter = "all";
  let accSearch = "";
  let batchProbeRunning = false;
  const probeResults = new Map();

  function setMsg(text, tone = "") {
    const el = $("dy-cli-msg");
    if (!el) return;
    el.textContent = text || "";
    if (tone) el.dataset.tone = tone;
    else el.removeAttribute("data-tone");
  }

  function setAuthMsg(text, tone = "") {
    const el = $("dy-cli-auth-status");
    const wrap = $("dy-cli-auth-status-wrap");
    if (el) el.textContent = text || "";
    if (wrap) {
      if (tone) wrap.dataset.tone = tone;
      else wrap.removeAttribute("data-tone");
    }
  }

  function clearAuthPoll() {
    if (authPollTimer) {
      clearTimeout(authPollTimer);
      authPollTimer = null;
    }
    authPollingInFlight = false;
  }

  function modeChipText(mode, enabled, flagOn) {
    if (!enabled || !flagOn) return "未启用（浏览器）";
    if (mode === "cli") return "仅官方 CLI";
    if (mode === "hybrid") return "官方 CLI 优先";
    if (mode === "api") return "网页 API";
    return "仅浏览器（需切换）";
  }

  function updateStep(stepIdx, statusClass, numText, descText) {
    const box = $(`dy-cli-step-${stepIdx}`);
    const num = $(`dy-cli-step-${stepIdx}-num`);
    const desc = $(`dy-cli-step-${stepIdx}-desc`);
    if (box) box.className = `dy-cli-step${statusClass ? ` ${statusClass}` : ""}`;
    if (num) num.textContent = numText;
    if (desc) desc.textContent = descText;
  }

  function renderStatus(data) {
    state = data || null;
    const card = $("douyin-cli-card");
    if (!card || !data) return;

    const cfg = data.config || {};
    const installed = Boolean(data.installed);
    const enabled = Boolean(cfg.enabled);
    const authCount = Number(data.authorized_count || 0);
    const pubMode = String(cfg.douyin_publish_mode || "browser");
    const writeMode = String(cfg.douyin_write_mode || "browser");
    const pubActive = enabled && cfg.use_for_publish !== false && (pubMode === "hybrid" || pubMode === "cli");
    const cmtActive = enabled && cfg.use_for_comments_write !== false && (writeMode === "hybrid" || writeMode === "cli");
    const anyReadActive = enabled && (
      cfg.use_for_comments_read !== false
      || cfg.use_for_account_works !== false
      || cfg.use_for_search !== false
      || cfg.use_for_health !== false
      || cfg.use_for_transcript !== false
    );
    const needsPolicyUpgrade = installed && authCount > 0 && (!enabled || (!pubActive && !cmtActive));

    // 1. 三步进度条
    updateStep(
      1,
      installed ? "is-done" : "is-warn",
      installed ? "✓" : "1",
      installed ? `已就绪${data.version ? ` v${data.version}` : ""}` : "点击下方按钮一键安装"
    );
    updateStep(
      2,
      authCount > 0 ? "is-done" : (installed ? "is-warn" : ""),
      authCount > 0 ? "✓" : "2",
      authCount > 0 ? `已有 ${authCount} 个抖音号授权` : "点击账号右侧「扫码授权」"
    );
    updateStep(
      3,
      (enabled && (pubActive || cmtActive || anyReadActive) && !needsPolicyUpgrade)
        ? "is-done"
        : (installed && authCount > 0 ? "is-warn" : ""),
      (enabled && !needsPolicyUpgrade && authCount > 0) ? "✓" : "3",
      !enabled
        ? "总开关未开启"
        : (pubActive || cmtActive)
          ? `${pubActive ? "投稿" : ""}${pubActive && cmtActive ? "与" : ""}${cmtActive ? "评论" : ""}已走官方 CLI`
          : "发布与评论仍为仅浏览器"
    );

    // 2. 顶部环境状态条
    const badge = $("dy-cli-badge");
    const verTag = $("dy-cli-ver-tag");
    const summary = $("dy-cli-summary-text");
    const installBtn = $("dy-cli-install-btn");

    if (badge) {
      if (installed && enabled && authCount > 0 && !needsPolicyUpgrade) {
        badge.className = "pill active";
        badge.textContent = `已生效 · ${authCount} 号已授权`;
      } else if (installed && needsPolicyUpgrade) {
        badge.className = "pill pending";
        badge.textContent = `待开启推荐策略`;
      } else if (installed && enabled) {
        badge.className = "pill downloading";
        badge.textContent = "已启用 · 待扫码授权";
      } else if (installed) {
        badge.className = "pill bare";
        badge.textContent = "已安装 · 未启用";
      } else {
        badge.className = "pill pending";
        badge.textContent = "未安装官方 CLI";
      }
    }
    if (verTag) {
      if (installed && data.version) {
        verTag.textContent = `v${data.version}`;
        verTag.hidden = false;
      } else {
        verTag.hidden = true;
      }
    }
    if (summary) {
      if (installed) {
        const p = data.binary_path || "默认安装路径";
        summary.textContent = p;
        summary.title = p;
      } else {
        summary.textContent = "本机尚未检测到 douyin-open-cli，点击右侧按钮即可自动从官方源下载并完成 SHA-256 校验安装。";
        summary.title = "";
      }
    }
    if (installBtn) {
      if (installed) {
        installBtn.className = "ghost sm";
        installBtn.innerHTML = `<svg aria-hidden="true"><use href="#i-download"/></svg>检查 / 更新`;
      } else {
        installBtn.className = "sm";
        installBtn.innerHTML = `<svg aria-hidden="true"><use href="#i-download"/></svg>一键安装官方 CLI`;
      }
    }

    // 3. 智能推荐横幅
    const recBanner = $("dy-cli-recommend-banner");
    if (recBanner) {
      recBanner.hidden = !needsPolicyUpgrade;
      if (needsPolicyUpgrade) {
        const titleEl = $("dy-cli-recommend-title");
        const descEl = $("dy-cli-recommend-desc");
        if (titleEl) {
          titleEl.textContent = !enabled
            ? "账号已就绪，开启推荐配置即可生效"
            : "就差最后一步：将发布与评论切换为官方 CLI 优先";
        }
        if (descEl) {
          descEl.textContent = `已有 ${authCount} 个抖音号完成授权，但当前发布策略为「${pubMode === "browser" ? "仅浏览器" : pubMode}」、评论策略为「${writeMode === "browser" ? "仅浏览器" : writeMode}」。点击一键切换为「官方 CLI 优先（图文/草稿或失败自动回退浏览器）」。`;
        }
      }
    }

    // 4. 场景开关卡片
    const setChecked = (id, val) => {
      const el = $(id);
      if (el) el.checked = Boolean(val);
    };
    setChecked("dy-cli-enabled", enabled);
    setChecked("dy-cli-cap-publish", pubActive);
    setChecked("dy-cli-cap-cmt-write", cmtActive);
    setChecked("dy-cli-cap-cmt-read", cfg.use_for_comments_read !== false);
    setChecked("dy-cli-cap-works", cfg.use_for_account_works !== false);
    setChecked("dy-cli-cap-search", cfg.use_for_search !== false);
    setChecked("dy-cli-cap-health", cfg.use_for_health !== false);
    setChecked("dy-cli-cap-transcript", cfg.use_for_transcript !== false);

    const setCardState = (cardId, tagId, on, labelText) => {
      const c = $(cardId);
      const t = $(tagId);
      if (c) c.classList.toggle("is-on", Boolean(on));
      if (t) t.textContent = labelText;
    };
    setCardState("dy-cli-card-publish", "dy-cli-tag-publish", pubActive, modeChipText(pubMode, enabled, cfg.use_for_publish !== false));
    setCardState("dy-cli-card-cmt-write", "dy-cli-tag-cmt-write", cmtActive, modeChipText(writeMode, enabled, cfg.use_for_comments_write !== false));
    setCardState("dy-cli-card-cmt-read", "dy-cli-tag-cmt-read", enabled && cfg.use_for_comments_read !== false, enabled && cfg.use_for_comments_read !== false ? "CLI 优先" : "未启用");
    setCardState("dy-cli-card-works", "dy-cli-tag-works", enabled && cfg.use_for_account_works !== false, enabled && cfg.use_for_account_works !== false ? "CLI 优先" : "未启用");
    setCardState("dy-cli-card-search", "dy-cli-tag-search", enabled && cfg.use_for_search !== false, enabled && cfg.use_for_search !== false ? "V3 搜索" : "未启用");
    setCardState("dy-cli-card-health", "dy-cli-tag-health", enabled && cfg.use_for_health !== false, enabled && cfg.use_for_health !== false ? "免浏览器" : "未启用");
    setCardState("dy-cli-card-transcript", "dy-cli-tag-transcript", enabled && cfg.use_for_transcript !== false, enabled && cfg.use_for_transcript !== false ? "免 ASR 加速" : "未启用");

    // 5. 高级表单同步
    if ($("dy-cli-path")) $("dy-cli-path").value = cfg.binary_path || "";
    if ($("dy-cli-timeout")) $("dy-cli-timeout").value = String(cfg.timeout_seconds || 120);
    if ($("dy-cli-pub-mode") && cfg.douyin_publish_mode) $("dy-cli-pub-mode").value = cfg.douyin_publish_mode;
    if ($("dy-cli-write-mode") && cfg.douyin_write_mode) $("dy-cli-write-mode").value = cfg.douyin_write_mode;
    if (typeof csSyncAll === "function") csSyncAll();

    renderAccounts(Array.isArray(data.accounts) ? data.accounts : [], installed);
  }

  function sortAccountsForDisplay(accounts) {
    return accounts
      .map((acc, idx) => ({ acc, idx }))
      .sort((a, b) => {
        const aAuth = a.acc.cli_logged_in ? 1 : 0;
        const bAuth = b.acc.cli_logged_in ? 1 : 0;
        if (aAuth !== bAuth) return bAuth - aAuth;
        return a.idx - b.idx;
      })
      .map(x => x.acc);
  }

  function renderAccounts(accounts, installed, { preserveScroll = true } = {}) {
    const box = $("dy-cli-accounts-list");
    const toolbar = $("dy-cli-acc-toolbar");
    const filtersEl = $("dy-cli-acc-filters");
    const summaryEl = $("dy-cli-acc-toolbar-summary");
    const searchEl = $("dy-cli-acc-search");
    const probeAllBtn = $("dy-cli-probe-all-btn");
    const footEl = $("dy-cli-acc-foot");
    if (!box) return;

    const prevScroll = preserveScroll ? box.scrollTop : 0;

    if (!accounts.length) {
      if (toolbar) toolbar.hidden = true;
      if (footEl) footEl.hidden = true;
      box.classList.remove("is-compact", "is-scrollable");
      box.innerHTML = `<div class="empty"><b>尚未添加抖音账号</b><span>请先在「账号矩阵」添加抖音账号，再回到这里一键扫码授权官方 CLI。</span></div>`;
      return;
    }

    const sorted = sortAccountsForDisplay(accounts);
    const totalCount = sorted.length;
    const authedCount = sorted.filter(a => Boolean(a.cli_logged_in)).length;
    const unauthedCount = totalCount - authedCount;

    const showFilterTools = totalCount > 3;
    const showBatchProbe = authedCount >= 2;

    if (!showFilterTools) {
      accFilter = "all";
      accSearch = "";
    }

    if (toolbar) toolbar.hidden = !(showFilterTools || showBatchProbe);
    if (filtersEl) {
      filtersEl.hidden = !showFilterTools;
      if (showFilterTools) {
        if ($("dy-cli-cnt-all")) $("dy-cli-cnt-all").textContent = String(totalCount);
        if ($("dy-cli-cnt-authed")) $("dy-cli-cnt-authed").textContent = String(authedCount);
        if ($("dy-cli-cnt-unauthed")) $("dy-cli-cnt-unauthed").textContent = String(unauthedCount);
        filtersEl.querySelectorAll(".dy-cli-filter-tab").forEach(btn => {
          btn.classList.toggle("is-active", btn.dataset.filter === accFilter);
        });
      }
    }
    if (summaryEl) {
      const showSummaryOnly = !showFilterTools && showBatchProbe;
      summaryEl.hidden = !showSummaryOnly;
      if (showSummaryOnly) {
        summaryEl.textContent = `共 ${totalCount} 个抖音号 · ${authedCount} 个已授权（已授权账号已置前）`;
      }
    }
    if (searchEl) {
      searchEl.hidden = !showFilterTools;
      if (showFilterTools && searchEl.value !== accSearch) searchEl.value = accSearch;
    }
    if (probeAllBtn) {
      probeAllBtn.hidden = !showBatchProbe;
      probeAllBtn.disabled = !installed || batchProbeRunning;
    }

    const kw = accSearch.trim().toLowerCase();
    const filtered = sorted.filter(acc => {
      if (accFilter === "authed" && !acc.cli_logged_in) return false;
      if (accFilter === "unauthed" && acc.cli_logged_in) return false;
      if (kw) {
        const hay = [
          acc.display_name,
          acc.nickname,
          acc.alias,
          acc.douyin_id,
          `#${acc.id}`,
        ].filter(Boolean).join(" ").toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });

    const expandedProbeCount = filtered.reduce(
      (n, acc) => n + (probeResults.get(Number(acc.id))?.checks?.length ? 1 : 0),
      0
    );
    const isCompact = totalCount > 3;
    const isScrollable = filtered.length > 4 || (filtered.length >= 3 && expandedProbeCount >= 2);
    box.classList.toggle("is-compact", isCompact);
    box.classList.toggle("is-scrollable", isScrollable);

    if (!filtered.length) {
      box.innerHTML = `<div class="dy-cli-acc-empty-filter">
        <span>当前筛选条件下没有匹配的抖音账号（共 ${totalCount} 个账号）。</span>
        <button type="button" class="ghost sm" onclick="CreatorHubDouyinCli.resetAccountFilters()">显示全部账号</button>
      </div>`;
      if (footEl) footEl.hidden = true;
      return;
    }

    box.innerHTML = filtered.map(acc => {
      const ok = Boolean(acc.cli_logged_in);
      const expired = Boolean(acc.cli_token_expired);
      const name = acc.display_name || acc.nickname || `抖音账号 #${acc.id}`;
      const nickHint = (acc.alias && acc.nickname && acc.alias !== acc.nickname) ? `${acc.nickname} · ` : "";
      const avatarHtml = acc.avatar
        ? `<img class="dy-cli-avatar" src="${esc(acc.avatar)}" alt="" referrerpolicy="no-referrer" onerror="this.style.display='none';this.nextElementSibling.style.display='inline-grid'"><span class="dy-cli-avatar-ph" style="display:none">${esc(name.slice(0, 1))}</span>`
        : `<span class="dy-cli-avatar-ph">${esc(name.slice(0, 1))}</span>`;
      const pill = ok
        ? (expired
          ? `<span class="pill pending">已授权 · 待自动续期</span>`
          : `<span class="pill active">CLI 已授权</span>`)
        : `<span class="pill bare">未授权</span>`;
      const oidText = acc.cli_open_id ? ` · OpenID ${acc.cli_open_id.slice(0, 12)}…` : "";
      const caps = acc.cli_capabilities || {};
      const capLabels = [
        ["publish", "视频投稿"],
        ["comment_write", "发评论"],
        ["comment_read", "读评论"],
        ["search", "关键词搜索"],
        ["video_text", "文案直取"],
        ["video_list", "作品列表"],
      ];
      const capHtml = ok
        ? capLabels.map(([k, lb]) =>
          `<span class="dy-cli-cap-chip${caps[k] ? "" : " is-off"}">${caps[k] ? "✓" : "–"} ${esc(lb)}</span>`
        ).join("")
        : `<span class="mut" style="font-size:12px">点击右侧「扫码授权」后自动解锁视频投稿、评论与文案直取</span>`;

      const disableAttr = installed ? "" : "disabled";
      const actionsHtml = ok
        ? `<button type="button" class="sm" ${disableAttr} onclick="CreatorHubDouyinCli.probeAccount(${acc.id})"><svg aria-hidden="true"><use href="#i-bolt"/></svg>检测连通</button>
           <button type="button" class="ghost sm" ${disableAttr} onclick="CreatorHubDouyinCli.openAuthModal(${acc.id}, { force: true })">重新授权</button>
           <button type="button" class="ghost sm danger" onclick="CreatorHubDouyinCli.logoutAccount(${acc.id})">退出</button>`
        : `<button type="button" class="sm" ${disableAttr} onclick="CreatorHubDouyinCli.openAuthModal(${acc.id}, { force: false })"><svg aria-hidden="true"><use href="#i-qr"/></svg>扫码授权</button>`;

      const probe = probeResults.get(Number(acc.id));
      let probeHtml = "";
      if (probe && Array.isArray(probe.checks) && probe.checks.length) {
        probeHtml = `<div class="dy-cli-probe-box">${probe.checks.map(chk => `
          <div class="dy-cli-probe-item">
            <span class="dy-cli-probe-dot ${chk.ok ? "ok" : "err"}">${chk.ok ? "✓" : "!"}</span>
            <div><b>${esc(chk.label)}</b>：<span class="mut">${esc(chk.detail)}</span></div>
          </div>
        `).join("")}</div>`;
      }

      return `<div class="dy-cli-acc-card${ok ? " is-authed" : ""}">
        <div class="dy-cli-acc-main">
          <div class="dy-cli-acc-id">
            ${avatarHtml}
            <div class="dy-cli-acc-names">
              <div class="dy-cli-acc-name-row"><b>${esc(name)}</b>${pill}</div>
              <div class="dy-cli-acc-sub">${esc(nickHint)}${esc(acc.douyin_id || `#${acc.id}`)}${esc(oidText)}</div>
            </div>
          </div>
          <div class="dy-cli-acc-caps">${capHtml}</div>
          <div class="dy-cli-acc-acts">${actionsHtml}</div>
        </div>
        ${probeHtml}
      </div>`;
    }).join("");

    if (preserveScroll) box.scrollTop = prevScroll;

    if (footEl) {
      if (isScrollable) {
        footEl.hidden = false;
        const filterNote = (accFilter !== "all" || kw)
          ? `当前显示 ${filtered.length} / ${totalCount} 个抖音号`
          : `共 ${totalCount} 个抖音号（${authedCount} 已授权，已置前）`;
        footEl.textContent = `${filterNote} · 列表区域可独立上下滚动，不影响下方场景配置`;
      } else {
        footEl.hidden = true;
      }
    }
  }

  function setAccountFilter(filter) {
    accFilter = ["all", "authed", "unauthed"].includes(filter) ? filter : "all";
    if (state) renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: false });
  }

  function setAccountSearch(query) {
    accSearch = String(query || "");
    if (state) renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: false });
  }

  function resetAccountFilters() {
    accFilter = "all";
    accSearch = "";
    const searchEl = $("dy-cli-acc-search");
    if (searchEl) searchEl.value = "";
    if (state) renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: false });
  }

  async function patchConfig(patch, okToast = "配置已保存并生效") {
    try {
      const data = await api("/api/douyin/open-cli/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      renderStatus(data);
      setMsg(okToast + " ✓", "ok");
      toast(okToast, "ok", 2600);
      globalThis.CreatorHubEngineSettings?.load?.();
      globalThis.CreatorHubTransportMatrix?.load?.();
      return data;
    } catch (e) {
      setMsg("保存失败：" + e.message, "err");
      toast("保存失败：" + e.message, "err", 6000);
      await load();
      return null;
    }
  }

  async function onMasterToggle(checked) {
    const cfg = state?.config || {};
    const patch = { enabled: Boolean(checked) };
    if (checked) {
      if ((cfg.douyin_publish_mode || "browser") === "browser") {
        patch.douyin_publish_mode = "hybrid";
        patch.use_for_publish = true;
      }
      if ((cfg.douyin_write_mode || "browser") === "browser") {
        patch.douyin_write_mode = "hybrid";
        patch.use_for_comments_write = true;
      }
    }
    await patchConfig(
      patch,
      checked ? "已开启抖音官方 CLI（默认优先走 CLI，失败自动回退浏览器）" : "已关闭抖音官方 CLI 通道"
    );
  }

  async function onSceneToggle(scene, checked) {
    const on = Boolean(checked);
    const patch = {};
    if (on && !state?.config?.enabled) {
      patch.enabled = true;
    }
    if (scene === "publish") {
      patch.use_for_publish = on;
      patch.douyin_publish_mode = on ? "hybrid" : "browser";
    } else if (scene === "comment_write") {
      patch.use_for_comments_write = on;
      patch.douyin_write_mode = on ? "hybrid" : "browser";
    } else if (scene === "comment_read") {
      patch.use_for_comments_read = on;
    } else if (scene === "works") {
      patch.use_for_account_works = on;
    } else if (scene === "search") {
      patch.use_for_search = on;
    } else if (scene === "health") {
      patch.use_for_health = on;
    } else if (scene === "transcript") {
      patch.use_for_transcript = on;
    }
    const labels = {
      publish: on ? "视频投稿已切换为官方 CLI 优先" : "视频投稿已切回创作中心浏览器",
      comment_write: on ? "评论发表已切换为官方 CLI 优先" : "评论发表已切回浏览器模式",
      comment_read: on ? "已开启作品与全网评论官方 CLI 抓取" : "已关闭作品与全网评论官方 CLI 抓取",
      works: on ? "已开启本账号作品官方 CLI 同步" : "已关闭本账号作品官方 CLI 同步",
      search: on ? "已开启关键词爆款官方 V3 搜索采集" : "已关闭关键词爆款官方 V3 搜索采集",
      health: on ? "已开启账号体检与粉丝快照官方 CLI 通道" : "已关闭账号体检官方 CLI 通道",
      transcript: on ? "已开启抖音视频文案快速通道" : "已关闭抖音视频文案快速通道",
    };
    await patchConfig(patch, labels[scene] || "已更新场景设置");
  }

  async function applyRecommended() {
    const btn = $("dy-cli-recommend-btn");
    await withBusy(btn, "应用中…", async () => {
      await patchConfig({
        enabled: true,
        use_for_publish: true,
        use_for_comments_write: true,
        use_for_comments_read: true,
        use_for_account_works: true,
        use_for_search: true,
        use_for_health: true,
        use_for_transcript: true,
        douyin_publish_mode: "hybrid",
        douyin_write_mode: "hybrid",
      }, "已应用推荐配置：官方 CLI 优先，图文/草稿与异常自动回退浏览器");
    });
  }

  async function load({ refresh = false } = {}) {
    if (!$("douyin-cli-card")) return null;
    try {
      const url = refresh ? "/api/douyin/open-cli/status?refresh=true" : "/api/douyin/open-cli/status";
      const data = await api(url);
      renderStatus(data);
      return data;
    } catch (e) {
      setMsg("读取官方 CLI 状态失败：" + e.message, "err");
      return null;
    }
  }

  async function save() {
    const payload = {
      enabled: Boolean($("dy-cli-enabled")?.checked),
      binary_path: String($("dy-cli-path")?.value || "").trim(),
      timeout_seconds: Math.max(15, Math.min(600, Number($("dy-cli-timeout")?.value || 120) || 120)),
      douyin_publish_mode: String($("dy-cli-pub-mode")?.value || "hybrid"),
      douyin_write_mode: String($("dy-cli-write-mode")?.value || "hybrid"),
    };
    if (payload.douyin_publish_mode === "hybrid" || payload.douyin_publish_mode === "cli") {
      payload.use_for_publish = true;
    }
    if (payload.douyin_write_mode === "hybrid" || payload.douyin_write_mode === "cli") {
      payload.use_for_comments_write = true;
    }
    const btn = $("dy-cli-save-btn");
    await withBusy(btn, "保存中", async () => {
      await patchConfig(payload, "抖音官方 CLI 高级配置已保存");
    });
  }

  async function reset() {
    if (!await uiConfirm({
      title: "恢复默认配置",
      message: "将重置抖音官方 CLI 开关与路径配置（不会删除已扫码授权的账号凭据）。确认继续？",
      okText: "恢复默认",
    })) return;
    try {
      const data = await api("/api/douyin/open-cli/config", { method: "DELETE" });
      renderStatus(data);
      setMsg("已恢复默认配置", "ok");
      toast("已恢复抖音官方 CLI 默认配置", "ok");
      globalThis.CreatorHubTransportMatrix?.load?.();
    } catch (e) {
      toast("重置失败：" + e.message, "err");
    }
  }

  async function install() {
    const btn = $("dy-cli-install-btn");
    setMsg("正在从抖音开放平台官方源下载并校验 SHA-256，请稍候…");
    await withBusy(btn, "安装中…", async () => {
      try {
        const res = await api("/api/douyin/open-cli/install", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enable_after_install: true }),
        });
        if (res.status) renderStatus(res.status);
        else await load();
        const msg = `安装成功：douyin-open-cli v${res.version || ""}（SHA-256 校验通过）`;
        setMsg(msg, "ok");
        toast(msg, "ok", 5000);
        globalThis.CreatorHubEngineSettings?.load?.();
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("安装失败：" + e.message, "err");
        toast("安装失败：" + e.message, "err", 8000);
      }
    });
  }

  function closeAuthModal() {
    clearAuthPoll();
    authAccountId = 0;
    lastVerificationUrl = "";
    const modal = $("douyin-cli-auth-modal");
    if (modal) modal.style.display = "none";
  }

  async function copyVerificationUrl() {
    if (!lastVerificationUrl) return;
    try {
      await navigator.clipboard.writeText(lastVerificationUrl);
      toast("已复制官方授权链接", "ok", 2200);
    } catch (_) {
      toast("复制失败，请直接用抖音 App 扫码", "err");
    }
  }

  function scheduleAuthPoll(delaySec) {
    clearAuthPoll();
    if (!authAccountId) return;
    const ms = Math.max(2000, Math.min(15000, (Number(delaySec) || 3) * 1000));
    authPollTimer = setTimeout(() => checkAuthOnce({ silentPending: true }), ms);
  }

  async function checkAuthOnce({ silentPending = false } = {}) {
    if (!authAccountId || authPollingInFlight) return;
    authPollingInFlight = true;
    try {
      const res = await api(`/api/douyin/open-cli/accounts/${authAccountId}/auth/complete`, { method: "POST" });
      if (res.status === "logged_in") {
        clearAuthPoll();
        setAuthMsg("授权成功 ✓ 已自动保存到该账号独占凭据目录", "ok");
        toast(`抖音官方 CLI 授权成功：${res.account?.nickname || `#${authAccountId}`}`, "ok", 4500);
        await load();
        if (typeof refreshAccounts === "function") refreshAccounts();
        window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
        setTimeout(() => closeAuthModal(), 800);
        return;
      }
      if (res.status === "pending") {
        if (!silentPending) setAuthMsg("尚未检测到手机端确认，请在抖音 App 内点击「确认授权」…");
        scheduleAuthPoll(res.retry_after_seconds || 3);
        return;
      }
      clearAuthPoll();
      setAuthMsg(res.error || "二维码已失效，请点击左下角「换一个码」", "err");
    } catch (e) {
      clearAuthPoll();
      setAuthMsg("核对授权状态失败：" + e.message, "err");
    } finally {
      authPollingInFlight = false;
    }
  }

  async function openAuthModal(accountId, { force = false } = {}) {
    clearAuthPoll();
    authAccountId = Number(accountId || 0);
    lastVerificationUrl = "";
    if (!authAccountId) return;
    const modal = $("douyin-cli-auth-modal");
    if (!modal) {
      openDouyinCliSettings();
      return;
    }
    const title = $("dy-cli-auth-title");
    const img = $("dy-cli-auth-qr");
    const ph = $("dy-cli-auth-qr-loading");
    const copyBtn = $("dy-cli-copy-url-btn");
    if (title) title.textContent = `抖音官方 CLI 扫码授权 · 账号 #${authAccountId}`;
    if (img) { img.hidden = true; img.src = ""; }
    if (ph) { ph.hidden = false; ph.textContent = "正在生成官方二维码…"; }
    if (copyBtn) copyBtn.hidden = true;
    setAuthMsg("正在向抖音开放平台申请授权二维码…");
    modal.style.display = "flex";

    try {
      const res = await api(`/api/douyin/open-cli/accounts/${authAccountId}/auth/begin`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force: Boolean(force) }),
      });
      if (title && res.account?.nickname) {
        title.textContent = `扫码授权 · ${res.account.nickname}`;
      }
      if (res.status === "logged_in") {
        if (ph) ph.textContent = "该账号已授权 ✓";
        setAuthMsg("该账号已有有效官方 CLI 授权，可直接复用 ✓", "ok");
        await load();
        if (typeof refreshAccounts === "function") refreshAccounts();
        window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
        return;
      }
      if (img && res.qr_data_url) {
        img.src = res.qr_data_url;
        img.hidden = false;
        if (ph) ph.hidden = true;
      } else if (ph) {
        ph.textContent = "二维码生成异常，请点击「换一个码」";
      }
      if (res.verification_url) {
        lastVerificationUrl = res.verification_url;
        if (copyBtn) copyBtn.hidden = false;
      }
      setAuthMsg("正在自动检测扫码结果，请在手机端点击确认…");
      scheduleAuthPoll(res.retry_after_seconds || 3);
    } catch (e) {
      if (ph) ph.textContent = "加载失败";
      setAuthMsg("发起授权失败：" + e.message, "err");
      toast("发起官方 CLI 授权失败：" + e.message, "err", 6000);
    }
  }

  async function refreshQr() {
    if (!authAccountId) return;
    await openAuthModal(authAccountId, { force: true });
  }

  async function probeAccount(accountId) {
    const btn = evtBtn();
    await withBusy(btn, "实测中…", async () => {
      try {
        const res = await api(`/api/douyin/open-cli/accounts/${accountId}/probe`, { method: "POST" });
        probeResults.set(Number(accountId), res);
        if (res.ok) {
          const nick = res.profile?.nickname ? `「${res.profile.nickname}」` : "";
          toast(`官方 CLI 实测通过 ✓ ${nick}可正常读取资料、作品与评论`, "ok", 5000);
        } else {
          toast(`官方 CLI 探测未通过：${res.error || res.profile_error || "请查看下方明细"}`, "err", 6500);
        }
        await load();
      } catch (e) {
        toast("探测失败：" + e.message, "err");
      }
    });
  }

  async function probeAllAuthorized() {
    if (batchProbeRunning || !state?.installed) return;
    const targets = sortAccountsForDisplay(Array.isArray(state.accounts) ? state.accounts : [])
      .filter(a => Boolean(a.cli_logged_in));
    if (!targets.length) {
      toast("当前没有已授权的抖音账号可检测", "err");
      return;
    }
    const btn = $("dy-cli-probe-all-btn");
    const origHtml = btn ? btn.innerHTML : "";
    batchProbeRunning = true;
    if (btn) btn.disabled = true;
    let okCount = 0;
    let failCount = 0;
    try {
      for (let i = 0; i < targets.length; i++) {
        const acc = targets[i];
        if (btn) btn.textContent = `实测中 ${i + 1}/${targets.length}…`;
        try {
          const res = await api(`/api/douyin/open-cli/accounts/${acc.id}/probe`, { method: "POST" });
          probeResults.set(Number(acc.id), res);
          if (res.ok) okCount++;
          else failCount++;
        } catch (e) {
          failCount++;
          probeResults.set(Number(acc.id), {
            ok: false,
            checks: [{ key: "error", label: "连通探测", ok: false, detail: e.message || "请求失败" }],
          });
        }
        if (state) {
          renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: true });
        }
      }
      await load();
      if (failCount === 0) {
        toast(`全部实测通过 ✓ 共 ${okCount}/${targets.length} 个已授权账号接口正常`, "ok", 5000);
      } else {
        toast(`批量实测完成：${okCount} 个正常，${failCount} 个异常（请查看各卡片明细）`, "err", 6500);
      }
    } finally {
      batchProbeRunning = false;
      if (btn) {
        btn.innerHTML = origHtml;
        btn.disabled = !state?.installed;
      }
    }
  }

  async function logoutAccount(accountId) {
    if (!await uiConfirm({
      title: "退出官方 CLI 授权",
      message: "将退出并删除该账号本地独占的 douyin-open-cli 凭据目录（不影响主站/创作者浏览器登录态）。确认继续？",
      okText: "退出授权",
      danger: true,
    })) return;
    try {
      await api(`/api/douyin/open-cli/accounts/${accountId}/auth/logout`, { method: "POST" });
      probeResults.delete(Number(accountId));
      toast("已退出该账号的抖音官方 CLI 授权", "ok");
      await load();
      if (typeof refreshAccounts === "function") refreshAccounts();
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (e) {
      toast("退出失败：" + e.message, "err");
    }
  }

  return {
    load,
    save,
    reset,
    install,
    onMasterToggle,
    onSceneToggle,
    applyRecommended,
    openAuthModal,
    closeAuthModal,
    copyVerificationUrl,
    checkAuthOnce,
    refreshQr,
    probeAccount,
    probeAllAuthorized,
    setAccountFilter,
    setAccountSearch,
    resetAccountFilters,
    logoutAccount,
  };
})();

globalThis.openDouyinCliSettings = openDouyinCliSettings;
globalThis.CreatorHubDouyinCli = CreatorHubDouyinCli;
