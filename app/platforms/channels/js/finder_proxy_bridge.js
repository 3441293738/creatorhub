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
  if (globalThis.location?.hostname !== 'channels.weixin.qq.com') {
    return;
  }
  if (globalThis.__creatorhubProxyBridgeActive) {
    return;
  }
  globalThis.__creatorhubProxyBridgeActive = true;

  const CFG = (/*__CREATORHUB_PROXY_CONFIG__*/ null) || {};
  const WS_PATH = typeof CFG.wsPath === 'string' && CFG.wsPath ? CFG.wsPath : '/__creatorhub_ws';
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
      typeof globalThis.IlinkJSBridge !== 'undefined'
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
    const wsConnected = Boolean(socket && socket.readyState === WebSocket.OPEN);
    const hasBridge = hasNativeJsBridge();
    if (wsConnected && loadState.ready) {
      if (badgeEl) {
        badgeEl.textContent = '✓ 已连接 CreatorHub · 协议就绪';
        badgeEl.dataset.state = 'ready';
      }
      if (detailEl) {
        detailEl.textContent =
          '当前微信内置页面已完成原生通道桥接（' +
          (loadState.origin || 'WeixinJSBridge') +
          '）。请保持此窗口在后台开启（可最小化），现在可回到 CreatorHub 使用搜索、主页采集、二级评论与视频解密。';
      }
    } else if (!hasBridge) {
      if (badgeEl) {
        badgeEl.textContent = '等待微信 WeixinJSBridge 环境…';
        badgeEl.dataset.state = 'warn';
      }
      if (detailEl) {
        detailEl.textContent =
          '若您是在 Chrome / Edge 等外部浏览器打开了本页，请复制上方链接发送到电脑微信「文件传输助手」，并在微信聊天窗口内点击打开。';
      }
    } else {
      if (badgeEl) {
        badgeEl.textContent = wsConnected ? '正在加载视频号协议服务…' : '正在连接本机 CreatorHub 代理…';
        badgeEl.dataset.state = 'pending';
      }
      if (detailEl && loadState.reason && loadState.reason !== 'initializing') {
        detailEl.textContent = '状态：' + loadState.reason;
      }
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

  function sendJson(obj) {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      return false;
    }
    try {
      socket.send(
        JSON.stringify(obj, (_key, val) => (typeof val === 'bigint' ? val.toString() : val))
      );
      return true;
    } catch {
      return false;
    }
  }

  function buildWsUrl() {
    const query = TOKEN ? '?token=' + encodeURIComponent(TOKEN) : '';
    return 'wss://channels.weixin.qq.com' + WS_PATH + query;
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
    while (passiveQueue.length && socket && socket.readyState === WebSocket.OPEN) {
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
    if (closed || !TOKEN) {
      return;
    }
    if (socket && (socket.readyState === WebSocket.CONNECTING || socket.readyState === WebSocket.OPEN)) {
      return;
    }
    try {
      socket = new WebSocket(buildWsUrl());
    } catch {
      reconnectAttempts += 1;
      scheduleReconnect();
      return;
    }
    socket.addEventListener('open', async () => {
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
        reconnectAttempts += 1;
        scheduleReconnect();
      }
    });
    socket.addEventListener('error', () => {
      // close event handles reconnect scheduling
    });
  }

  function startDiscoveryLoop() {
    let attempts = 0;
    const tick = async () => {
      if (closed) {
        return;
      }
      attempts += 1;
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
    if (socket && socket.readyState === WebSocket.OPEN) {
      try {
        sendJson({ type: 'bye', pageId });
        socket.close(1000, 'page unload');
      } catch {}
    }
  };
  globalThis.addEventListener('beforeunload', shutdown);
  globalThis.addEventListener('pagehide', shutdown);

  attachPassiveFeedTap();
  connectSocket();
})();
