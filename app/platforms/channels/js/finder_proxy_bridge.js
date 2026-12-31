/*
 * Loaded into top-level https://channels.weixin.qq.com windows via CreatorHub's
 * selective loopback proxy (after finder_protocol_browser_bootstrap.js).
 * Opens a same-origin WebSocket back to /__creatorhub_ws and dispatches
 * read-only Finder protocol RPC calls without auto-executing business requests.
 */
(() => {
  'use strict';

  if (globalThis.top !== globalThis.self) {
    return;
  }
  const hostNow = String(globalThis.location?.hostname || '').toLowerCase();
  const pathNow = String(globalThis.location?.pathname || '');
  const isChannelsHost = hostNow === 'channels.weixin.qq.com';
  const isFinderLiteApp = hostNow === 'liteapp.weixin.qq.com' && pathNow.startsWith('/a/finder/');
  if (!isChannelsHost && !isFinderLiteApp) {
    return;
  }
  if (globalThis.__creatorhubProxyBridgeActive) {
    return;
  }
  globalThis.__creatorhubProxyBridgeActive = true;

  const CFG = (/*__CREATORHUB_PROXY_CONFIG__*/ null) || {};
  const WS_PATH = typeof CFG.wsPath === 'string' && CFG.wsPath ? CFG.wsPath : '/__creatorhub_ws';
  const RPC_BASE_PATH =
    typeof CFG.rpcBasePath === 'string' && CFG.rpcBasePath ? CFG.rpcBasePath : '/__creatorhub_rpc';
  const TOKEN = typeof CFG.token === 'string' ? CFG.token : '';
  const ALLOWED_METHODS = new Set([
    'fetchCommentsPage',
    'fetchFeedDetail',
    'fetchUserPage',
    'search',
    'fetchFeedShareUrl',
    'initFinder',
    'fetchRecommendFeed',
  ]);

  const pageId =
    (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : 'page-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8));

  let socket = null;
  let closed = false;
  let reconnectTimer = null;
  let pollTimer = null;
  let wsFallbackTimer = null;
  let wsEverOpened = false;
  let httpActive = false;
  let httpLoopRunning = false;
  let reconnectAttempts = 0;
  let loadState = {
    ready: false,
    origin: '',
    capabilities: {},
    reason: 'initializing',
  };
  let loadingPromise = null;

  function hasNativeJsBridge() {
    return (
      typeof globalThis.WeixinJSBridge !== 'undefined' ||
      typeof globalThis.IlinkJSBridge !== 'undefined' ||
      (isFinderLiteApp && Array.isArray(globalThis.webpackChunk))
    );
  }

  function updateBridgePageUi() {
    if (typeof document?.getElementById !== 'function') {
      return;
    }
    const badgeEl = document.getElementById('creatorhub-bridge-badge');
    const detailEl = document.getElementById('creatorhub-bridge-detail');
    if (!badgeEl && !detailEl) {
      return;
    }
    const wsConnected = Boolean(socket && socket.readyState === WebSocket.OPEN) || httpActive;
    const hasBridge = hasNativeJsBridge();
    let nextBadge = '';
    let nextState = '';
    let nextDetail = '';
    if (!hasBridge) {
      nextBadge = '请在电脑微信内打开此页（当前为外部浏览器）';
      nextState = 'warn';
      nextDetail =
        '当前页面缺少微信 WeixinJSBridge，无法在 Chrome / Safari 等外部浏览器中工作。' +
        '如果您在微信里点链接后自动跳到了浏览器，请在电脑微信「设置 → 通用设置」中取消勾选「使用默认浏览器打开网页」，' +
        '或者直接在电脑微信左侧打开「视频号」页面即可自动连通。';
    } else if (wsConnected && loadState.ready) {
      nextBadge = '✓ 已连接 CreatorHub · 协议就绪';
      nextState = 'ready';
      nextDetail =
        '当前微信内置页面已完成原生通道桥接（' +
        (loadState.origin || 'WeixinJSBridge') +
        '）。请保持此窗口在后台开启（可最小化），现在可回到 CreatorHub 使用搜索、主页采集、二级评论与视频解密。';
    } else {
      nextBadge = wsConnected ? '正在加载视频号协议服务…' : '正在连接本机 CreatorHub 代理…';
      nextState = 'pending';
      if (loadState.reason && loadState.reason !== 'initializing') {
        nextDetail = '状态：' + loadState.reason;
      }
    }
    if (badgeEl && (badgeEl.textContent !== nextBadge || badgeEl.dataset.state !== nextState)) {
      badgeEl.textContent = nextBadge;
      badgeEl.dataset.state = nextState;
    }
    if (detailEl && nextDetail && detailEl.textContent !== nextDetail) {
      detailEl.textContent = nextDetail;
    }
  }

  function normalizeCapabilities(raw) {
    if (Array.isArray(raw)) {
      const mapped = {};
      for (const item of raw) {
        const key = String(item || '').trim();
        if (key) {
          mapped[key] = true;
        }
      }
      return mapped;
    }
    if (raw && typeof raw === 'object') {
      const mapped = {};
      for (const [key, val] of Object.entries(raw)) {
        const clean = String(key || '').trim();
        if (clean) {
          mapped[clean] = Boolean(val);
        }
      }
      return mapped;
    }
    return {};
  }

  async function ensureProtocolLoaded() {
    if (!hasNativeJsBridge()) {
      loadState = {
        ready: false,
        origin: '',
        capabilities: {},
        reason: 'missing_weixin_js_bridge',
      };
      updateBridgePageUi();
      return loadState;
    }
    if (globalThis.__finderProtocol && typeof globalThis.__finderProtocol.fetchCommentsPage === 'function') {
      loadState = {
        ready: true,
        origin: globalThis.__finderProtocol.origin || 'loaded',
        capabilities: normalizeCapabilities(globalThis.__finderProtocol.capabilities),
        reason: '',
      };
      updateBridgePageUi();
      return loadState;
    }
    if (typeof globalThis.__finderProtocolLoad !== 'function') {
      loadState = {
        ready: false,
        origin: '',
        capabilities: {},
        reason: 'bootstrap_missing',
      };
      updateBridgePageUi();
      return loadState;
    }
    if (!loadingPromise) {
      loadingPromise = (async () => {
        try {
          const res = await globalThis.__finderProtocolLoad();
          if (res && res.ready) {
            loadState = {
              ready: true,
              origin: String(res.origin || ''),
              capabilities: normalizeCapabilities(res.capabilities),
              reason: '',
            };
          } else {
            loadState = {
              ready: false,
              origin: '',
              capabilities: {},
              reason: String((res && res.reason) || 'module_not_ready'),
            };
          }
        } catch (err) {
          loadState = {
            ready: false,
            origin: '',
            capabilities: {},
            reason: err && err.message ? String(err.message) : String(err),
          };
        } finally {
          loadingPromise = null;
          updateBridgePageUi();
        }
        return loadState;
      })();
    }
    return loadingPromise;
  }

  function snapshotMeta() {
    return {
      pageId,
      url: String(globalThis.location?.href || ''),
      title: String(document?.title || ''),
      ready: Boolean(loadState.ready),
      origin: String(loadState.origin || ''),
      reason: String(loadState.reason || ''),
      capabilities: loadState.capabilities || {},
      hasWeixinJSBridge: hasNativeJsBridge(),
    };
  }

  function stringifyJson(obj) {
    return JSON.stringify(obj, (_key, val) => (typeof val === 'bigint' ? val.toString() : val));
  }

  function buildRpcUrl(action, extraQuery) {
    const base = 'https://channels.weixin.qq.com' + RPC_BASE_PATH + '/' + action;
    const params = [];
    if (TOKEN) {
      params.push('token=' + encodeURIComponent(TOKEN));
    }
    if (extraQuery) {
      params.push(extraQuery);
    }
    return params.length ? base + '?' + params.join('&') : base;
  }

  function postHttpRpc(action, obj, { keepalive = false } = {}) {
    if (!TOKEN || typeof fetch !== 'function') {
      return Promise.resolve(false);
    }
    const url = buildRpcUrl(action);
    const body = stringifyJson(obj);
    if (keepalive && typeof navigator?.sendBeacon === 'function') {
      try {
        return Promise.resolve(Boolean(navigator.sendBeacon(url, body)));
      } catch {}
    }
    return fetch(url, {
      method: 'POST',
      mode: 'cors',
      credentials: 'omit',
      cache: 'no-store',
      keepalive: Boolean(keepalive),
      headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
      body,
    })
      .then((res) => Boolean(res && res.ok))
      .catch(() => false);
  }

  function sendJson(obj) {
    if (socket && socket.readyState === WebSocket.OPEN) {
      try {
        socket.send(stringifyJson(obj));
        return true;
      } catch {
        return false;
      }
    }
    if (httpActive && TOKEN) {
      const msgType = String(obj?.type || '');
      const action =
        msgType === 'hello' || msgType === 'pong'
          ? 'hello'
          : msgType === 'bye'
          ? 'bye'
          : 'result';
      void postHttpRpc(action, obj, { keepalive: msgType === 'bye' });
      return true;
    }
    return false;
  }

  function buildWsUrl() {
    const query = TOKEN ? '?token=' + encodeURIComponent(TOKEN) : '';
    return 'wss://channels.weixin.qq.com' + WS_PATH + query;
  }

  function startHttpBridge() {
    if (closed || !TOKEN || !hasNativeJsBridge() || httpLoopRunning) {
      return;
    }
    httpActive = true;
    httpLoopRunning = true;
    updateBridgePageUi();

    const runLoop = async () => {
      let failures = 0;
      let registered = false;
      try {
        while (!closed && httpActive) {
          if (socket && socket.readyState === WebSocket.OPEN) {
            httpActive = false;
            return;
          }
          if (!registered) {
            await ensureProtocolLoaded();
            const ok = await postHttpRpc('hello', { type: 'hello', ...snapshotMeta() });
            if (ok) {
              registered = true;
              failures = 0;
              updateBridgePageUi();
            } else {
              failures += 1;
              await new Promise((r) => setTimeout(r, Math.min(3500, 700 * failures)));
              continue;
            }
          }
          try {
            const pollUrl = buildRpcUrl('poll', 'pageId=' + encodeURIComponent(pageId));
            const res = await fetch(pollUrl, {
              method: 'GET',
              mode: 'cors',
              credentials: 'omit',
              cache: 'no-store',
            });
            if (res.status === 404) {
              registered = false;
              continue;
            }
            if (!res.ok) {
              failures += 1;
              await new Promise((r) => setTimeout(r, Math.min(3500, 700 * failures)));
              continue;
            }
            failures = 0;
            const data = await res.json();
            const messages = Array.isArray(data?.messages) ? data.messages : [];
            for (const msg of messages) {
              void handleRpcMessage(msg);
            }
          } catch {
            failures += 1;
            await new Promise((r) => setTimeout(r, Math.min(3500, 800 * failures)));
          }
        }
      } finally {
        httpLoopRunning = false;
      }
    };
    void runLoop();
  }

  function scheduleReconnect() {
    if (closed || reconnectTimer !== null) {
      return;
    }
    const delayMs = Math.min(3500, 900 * Math.max(1, reconnectAttempts));
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connectSocket();
    }, delayMs);
  }

  async function handleRpcMessage(msg) {
    if (!msg || typeof msg !== 'object') {
      return;
    }
    if (msg.type === 'ping') {
      await ensureProtocolLoaded();
      sendJson({ type: 'pong', ...snapshotMeta() });
      return;
    }
    if (msg.type === 'probe') {
      const state = await ensureProtocolLoaded();
      sendJson({
        type: 'result',
        id: msg.id,
        ok: true,
        result: {
          ...snapshotMeta(),
          ready: Boolean(state.ready),
          origin: state.origin,
          capabilities: state.capabilities,
          reason: state.reason,
        },
      });
      return;
    }
    if (msg.type !== 'call') {
      return;
    }
    const reqId = msg.id;
    const method = String(msg.method || '');
    if (!ALLOWED_METHODS.has(method)) {
      sendJson({ type: 'result', id: reqId, ok: false, error: 'Unsupported Finder RPC method: ' + method });
      return;
    }
    try {
      const state = await ensureProtocolLoaded();
      if (!state.ready || !globalThis.__finderProtocol || typeof globalThis.__finderProtocol[method] !== 'function') {
        throw Error(state.reason || 'Finder protocol runtime is not ready on current page');
      }
      const result = await globalThis.__finderProtocol[method](msg.payload || {});
      sendJson({ type: 'result', id: reqId, ok: true, result });
    } catch (err) {
      sendJson({
        type: 'result',
        id: reqId,
        ok: false,
        error: err && err.message ? String(err.message) : String(err),
      });
    }
  }

  function safeParseBridgeResp(rawText) {
    const src = String(rawText || '');
    let out = '';
    let inStr = false;
    let esc = false;
    let i = 0;
    while (i < src.length) {
      const ch = src[i];
      if (inStr) {
        out += ch;
        if (esc) esc = false;
        else if (ch === '\\') esc = true;
        else if (ch === '"') inStr = false;
        i += 1;
        continue;
      }
      if (ch === '"') {
        inStr = true;
        out += ch;
        i += 1;
        continue;
      }
      if (ch === '-' || (ch >= '0' && ch <= '9')) {
        let j = i + (ch === '-' ? 1 : 0);
        while (j < src.length && src[j] >= '0' && src[j] <= '9') j += 1;
        const isFloat = j < src.length && (src[j] === '.' || src[j] === 'e' || src[j] === 'E');
        const digitsOnly = src.slice(ch === '-' ? i + 1 : i, j);
        if (!isFloat && digitsOnly.length >= 16) {
          out += '"' + src.slice(i, j) + '"';
          i = j;
          continue;
        }
      }
      out += ch;
      i += 1;
    }
    return JSON.parse(out);
  }

  function extractPassiveFeedObjects(parsed) {
    if (!parsed || typeof parsed !== 'object') return [];
    const candidates = [
      parsed.object,
      parsed.objectList,
      parsed.object_list,
      parsed.feeds,
      parsed.list,
      parsed.data && parsed.data.object,
      parsed.data && parsed.data.objectList,
      parsed.data && parsed.data.object_list,
    ];
    for (const arr of candidates) {
      if (!Array.isArray(arr) || !arr.length) continue;
      const valid = arr.filter(
        (item) =>
          item &&
          typeof item === 'object' &&
          (item.id || item.objectId || item.object_id || item.exportId || item.export_id) &&
          (item.objectDesc || item.object_desc || item.desc || item.nickname || item.username)
      );
      if (valid.length) return valid.slice(0, 40);
    }
    return [];
  }

  function shouldInspectBridgeUrl(apiUrl) {
    const u = String(apiUrl || '').toLowerCase();
    if (!u) return false;
    if (
      u.includes('comment') ||
      u.includes('search') ||
      u.includes('userpage') ||
      u.includes('finderinit') ||
      u.includes('h5url') ||
      u.includes('like') ||
      u.includes('follow') ||
      u.includes('statsreport') ||
      u.includes('adreport') ||
      u.includes('adfeedback') ||
      u.includes('batchget') ||
      u.includes('checkprefetch') ||
      u.includes('feedback') ||
      u.includes('reddot')
    ) {
      return false;
    }
    return (
      u.includes('pcflow') ||
      u.includes('getpcrecommend') ||
      u.includes('stream') ||
      u.includes('timeline') ||
      u.includes('recommend') ||
      u.includes('feedlist') ||
      u.includes('finderfeed')
    );
  }

  const passiveQueue = [];
  function flushPassiveQueue() {
    while (passiveQueue.length && ((socket && socket.readyState === WebSocket.OPEN) || httpActive)) {
      const payload = passiveQueue.shift();
      sendJson(payload);
    }
  }

  function attachPassiveFeedTap() {
    for (const bridgeName of ['WeixinJSBridge', 'IlinkJSBridge']) {
      const bridgeObj = globalThis[bridgeName];
      if (!bridgeObj || typeof bridgeObj.invoke !== 'function') continue;
      if (bridgeObj.invoke.__creatorhubFeedTap) continue;
      const origInvoke = bridgeObj.invoke.bind(bridgeObj);
      const wrapped = function (method, params, cb) {
        const apiUrl = params && typeof params === 'object' ? String(params.url || '') : '';
        if (method === 'finderH5ExtTransfer' && typeof cb === 'function' && shouldInspectBridgeUrl(apiUrl)) {
          const wrappedCb = function (resp) {
            try {
              const rawJson = resp && resp.jsapi_resp && resp.jsapi_resp.resp_json;
              if (typeof rawJson === 'string' && rawJson.length > 20) {
                const parsed = safeParseBridgeResp(rawJson);
                const items = extractPassiveFeedObjects(parsed);
                if (items.length) {
                  const msg = {
                    type: 'feed_captured',
                    pageId,
                    url: String(globalThis.location?.href || ''),
                    apiUrl,
                    items,
                  };
                  if (!sendJson(msg)) {
                    passiveQueue.push(msg);
                    if (passiveQueue.length > 20) passiveQueue.shift();
                  }
                }
              }
            } catch {}
            return cb.apply(this, arguments);
          };
          return origInvoke(method, params, wrappedCb);
        }
        return origInvoke(method, params, cb);
      };
      wrapped.__creatorhubFeedTap = true;
      try {
        bridgeObj.invoke = wrapped;
      } catch {}
    }
  }

  function connectSocket() {
    if (closed || !TOKEN || !hasNativeJsBridge()) {
      return;
    }
    if (httpActive && !wsEverOpened) {
      return;
    }
    if (socket && (socket.readyState === WebSocket.CONNECTING || socket.readyState === WebSocket.OPEN)) {
      return;
    }
    if (!wsEverOpened && wsFallbackTimer === null) {
      wsFallbackTimer = setTimeout(() => {
        wsFallbackTimer = null;
        if (!closed && !wsEverOpened && (!socket || socket.readyState !== WebSocket.OPEN)) {
          try {
            if (socket && socket.readyState === WebSocket.CONNECTING) {
              socket.close();
            }
          } catch {}
          startHttpBridge();
        }
      }, 2500);
    }
    try {
      socket = new WebSocket(buildWsUrl());
    } catch {
      if (wsFallbackTimer !== null) {
        clearTimeout(wsFallbackTimer);
        wsFallbackTimer = null;
      }
      startHttpBridge();
      return;
    }
    socket.addEventListener('open', async () => {
      wsEverOpened = true;
      httpActive = false;
      if (wsFallbackTimer !== null) {
        clearTimeout(wsFallbackTimer);
        wsFallbackTimer = null;
      }
      reconnectAttempts = 0;
      attachPassiveFeedTap();
      await ensureProtocolLoaded();
      sendJson({ type: 'hello', ...snapshotMeta() });
      flushPassiveQueue();
      updateBridgePageUi();
    });
    socket.addEventListener('message', (event) => {
      try {
        const msg = JSON.parse(String(event.data || '{}'));
        void handleRpcMessage(msg);
      } catch {}
    });
    socket.addEventListener('close', () => {
      socket = null;
      updateBridgePageUi();
      if (!closed) {
        if (!wsEverOpened) {
          if (wsFallbackTimer !== null) {
            clearTimeout(wsFallbackTimer);
            wsFallbackTimer = null;
          }
          startHttpBridge();
        } else {
          reconnectAttempts += 1;
          scheduleReconnect();
        }
      }
    });
    socket.addEventListener('error', () => {
      if (!wsEverOpened && !closed) {
        if (wsFallbackTimer !== null) {
          clearTimeout(wsFallbackTimer);
          wsFallbackTimer = null;
        }
        startHttpBridge();
      }
    });
  }

  function startDiscoveryLoop() {
    let attempts = 0;
    const tick = async () => {
      if (closed) {
        return;
      }
      attempts += 1;
      if (!hasNativeJsBridge()) {
        updateBridgePageUi();
        // Wait briefly in case WeChat injects WeixinJSBridge / LiteApp webpackChunk shortly after load.
        const maxWaitAttempts = isFinderLiteApp ? 40 : 6;
        if (attempts < maxWaitAttempts) {
          pollTimer = setTimeout(tick, 500);
        } else {
          pollTimer = null;
        }
        return;
      }
      connectSocket();
      const beforeReady = loadState.ready;
      const state = await ensureProtocolLoaded();
      if (state.ready && !beforeReady) {
        sendJson({ type: 'hello', ...snapshotMeta() });
      }
      if (!state.ready && attempts < 60) {
        pollTimer = setTimeout(tick, attempts < 10 ? 500 : 1200);
      } else {
        pollTimer = null;
      }
    };
    void tick();
  }

  const onJsBridgeReady = () => {
    attachPassiveFeedTap();
    connectSocket();
    void ensureProtocolLoaded().then(() => {
      sendJson({ type: 'hello', ...snapshotMeta() });
      flushPassiveQueue();
      updateBridgePageUi();
    });
  };
  if (typeof document?.addEventListener === 'function') {
    document.addEventListener('WeixinJSBridgeReady', onJsBridgeReady);
    document.addEventListener('IlinkJSBridgeReady', onJsBridgeReady);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      updateBridgePageUi();
      startDiscoveryLoop();
    }, { once: true });
  } else {
    updateBridgePageUi();
    startDiscoveryLoop();
  }
  globalThis.addEventListener('load', () => {
    void ensureProtocolLoaded().then((state) => {
      if (state.ready) {
        sendJson({ type: 'hello', ...snapshotMeta() });
      }
      updateBridgePageUi();
    });
  }, { once: true });

  const shutdown = () => {
    closed = true;
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (wsFallbackTimer !== null) {
      clearTimeout(wsFallbackTimer);
      wsFallbackTimer = null;
    }
    if (socket && socket.readyState === WebSocket.OPEN) {
      try {
        sendJson({ type: 'bye', pageId });
        socket.close(1000, 'page unload');
      } catch {}
    } else if (httpActive) {
      httpActive = false;
      void postHttpRpc('bye', { type: 'bye', pageId }, { keepalive: true });
    }
  };
  globalThis.addEventListener('beforeunload', shutdown);
  globalThis.addEventListener('pagehide', shutdown);

  attachPassiveFeedTap();
  connectSocket();
})();
