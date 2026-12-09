const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadApi() {
  const source = fs.readFileSync(path.join(__dirname, "../../frontend/app/01-core-modals.js"), "utf8");
  const context = vm.createContext({
    console,
    URL,
    Headers,
    AbortController,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    navigator: { onLine: true },
    location: { href: "http://127.0.0.1:54321/", origin: "http://127.0.0.1:54321" },
    sessionStorage: { getItem: () => "" },
    document: {
      getElementById: () => null,
      documentElement: { dataset: {} },
    },
  });
  context.window = context;
  vm.runInContext(source, context, { filename: "01-core-modals.js" });
  return {
    context,
    api: vm.runInContext("api", context),
    safeMediaUrl: vm.runInContext("safeMediaUrl", context),
  };
}

test("GET retries a transient network failure once and blocks template media URLs", async () => {
  const { context, api, safeMediaUrl } = loadApi();
  let calls = 0;
  context.fetch = async () => {
    calls += 1;
    if (calls === 1) throw new TypeError("Failed to fetch");
    return { ok: true, json: async () => ({ ok: true }) };
  };

  const result = await api("/api/public-fixture");

  assert.deepEqual(result, { ok: true });
  assert.equal(calls, 2);
  assert.equal(safeMediaUrl("{o.wxopen.headimg_url}"), "");
  assert.equal(safeMediaUrl("/ {o.wxopen.headimg_url}"), "");
  assert.equal(safeMediaUrl("data:image/png;base64,fixture"), "data:image/png;base64,fixture");
});

test("persistent network errors use Chinese copy; POST is never retried", async () => {
  const { context, api } = loadApi();
  let getCalls = 0;
  context.fetch = async () => {
    getCalls += 1;
    throw new TypeError("Load failed");
  };

  await assert.rejects(api("/api/public-fixture"), /本地服务连接中断/);
  assert.equal(getCalls, 2);

  let postCalls = 0;
  context.fetch = async () => {
    postCalls += 1;
    throw new TypeError("NetworkError when attempting to fetch resource");
  };
  await assert.rejects(api("/api/public-fixture", { method: "POST" }), /本地服务连接中断/);
  assert.equal(postCalls, 1);
});

test("HTTP failures and aborted GETs are not retried", async () => {
  const { context, api } = loadApi();
  let httpCalls = 0;
  context.fetch = async () => {
    httpCalls += 1;
    return { ok: false, status: 503, json: async () => ({ detail: "fixture-unavailable" }) };
  };
  await assert.rejects(api("/api/public-fixture"), /fixture-unavailable/);
  assert.equal(httpCalls, 1);

  let abortCalls = 0;
  context.fetch = async () => {
    abortCalls += 1;
    throw new TypeError("Failed to fetch");
  };
  await assert.rejects(api("/api/public-fixture", { signal: { aborted: true } }));
  assert.equal(abortCalls, 1);
});
