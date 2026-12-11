// 在 node:vm 執行真正的 static/app.js，驗證會影響使用者的前端行為，而不是比對原始碼字串。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const APP_JS = new URL("../../static/app.js", import.meta.url);

// 通用 DOM 替身：任何屬性與呼叫都回傳替身；同一參數的呼叫回傳同一個替身，
// 讓 querySelector("#x") 每次拿到同一個元素，測試才能讀回 innerHTML。
function stub() {
  const values = {};
  const calls = new Map();
  return new Proxy(function () {}, {
    get(_target, key) {
      if (key === Symbol.toPrimitive) return () => "";
      if (key === "then") return undefined;
      if (!(key in values)) values[key] = stub();
      return values[key];
    },
    set(_target, key, value) {
      values[key] = value;
      return true;
    },
    has(_target, key) {
      return key in values;
    },
    apply(_target, _this, args) {
      const cacheKey = typeof args[0] === "string" ? args[0] : "";
      if (!calls.has(cacheKey)) calls.set(cacheKey, stub());
      return calls.get(cacheKey);
    },
    construct() {
      return stub();
    },
  });
}

function loadApp() {
  const document = stub();
  document.body.dataset = {};
  const context = {
    document,
    navigator: {},
    location: { origin: "http://localhost", search: "", href: "http://localhost/" },
    localStorage: stub(),
    sessionStorage: stub(),
    Option: function Option() {},
    URL,
    URLSearchParams,
    console,
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(readFileSync(APP_JS, "utf-8"), context);
  return context;
}

function lot(lotId, fee, overrides = {}) {
  return {
    lot_id: lotId,
    lot_name: `場站${lotId}`,
    decision_status: "recommended",
    decision_label: "可以前往",
    fee_confidence: "exact",
    hourly_fee_value: fee,
    available_spaces: 30,
    total_spaces: 100,
    reasons: [],
    ...overrides,
  };
}

// 回傳帶有「每小時最便宜」標籤的場站名稱。
function cheapestNames(app, data) {
  app.renderCards(data);
  const html = app.document.querySelector("#recommendations").innerHTML
    + app.document.querySelector("#other-lots").innerHTML;
  return html.split("<article").slice(1)
    .filter(card => card.includes("cheapest-badge"))
    .map(card => card.match(/場站\w+/)[0]);
}

test("escapeHtml 轉義 & < > \" ' 五種字元", () => {
  const app = loadApp();
  assert.equal(
    app.escapeHtml(`<img src=x onerror="alert('&')">`),
    "&lt;img src=x onerror=&quot;alert(&#39;&amp;&#39;)&quot;&gt;",
  );
  assert.equal(app.escapeHtml(null), "");
  assert.equal(app.escapeHtml("臺北市政府"), "臺北市政府");
});

test("最便宜標籤只標在可以前往且費率精確的最低時費", () => {
  const app = loadApp();
  const names = cheapestNames(app, {
    recommendations: [lot("A", 60), lot("B", 30)],
    other_recommended: [lot("C", 40), lot("D", 30, { fee_confidence: "estimated" })],
    warning: [lot("E", 10, { decision_status: "warning", decision_label: "備選" })],
  });
  assert.deepEqual(names, ["場站B"]);
});

test("費率全部相同時不顯示最便宜標籤", () => {
  const app = loadApp();
  assert.deepEqual(cheapestNames(app, {
    recommendations: [lot("A", 30), lot("B", 30)],
  }), []);
});
