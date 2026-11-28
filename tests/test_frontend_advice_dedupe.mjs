import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";

const APP_JS_PATH = path.resolve("app/static/app.js");

class FakeElement {
  constructor(tagName, id = "") {
    this.tagName = tagName;
    this.id = id;
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = "";
    this.className = "";
    this.textContent = "";
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  removeAttribute(name) {
    delete this.attributes[name];
  }

  addEventListener(type, fn) {
    this.listeners[type] = this.listeners[type] || [];
    this.listeners[type].push(fn);
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  appendChild(node) {
    this.children.push(node);
    return node;
  }

  replaceChildren(...nodes) {
    this.children = [...nodes];
  }

  querySelectorAll(selector) {
    if (selector === ".city-option") {
      return this.children.filter((child) => child.className === "city-option");
    }
    return [];
  }

  async dispatch(type, event = {}) {
    const evt = { preventDefault() {}, ...event };
    for (const handler of this.listeners[type] || []) {
      await handler(evt);
    }
  }
}

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeAqiResponse(usAqi = 155) {
  return {
    latitude: 31.55,
    longitude: 74.35,
    timezone: "Asia/Karachi",
    us_aqi: usAqi,
    category: "Unhealthy",
    category_code: "unhealthy",
    health_message: "Elevated pollution.",
    pollutants: { pm2_5: 80, pm10: 120, no2: 40, o3: 30 },
    forecast_summary: { best_window: "13:00–15:00", peak_aqi: 180, peak_time: "2026-11-27T20:00", lowest_aqi: 110, trend: "steady" },
    forecast_24h: [],
    cached: false,
  };
}

function makeAdviceResponse(summary) {
  return {
    summary,
    source: "gemini",
    cached: false,
    daily_routine: [
      {
        time_window: "13:00–15:00",
        activity_type: "outdoor_activity",
        action: "Keep trips brief.",
        reason: "Lower midday PM2.5.",
        impact: "Estimated 25% lower exposure.",
      },
    ],
    indoor_hacks: [
      {
        action: "Run HEPA filter.",
        reason: "Traps fine particles.",
        impact: "Estimated 50% less indoor PM2.5.",
      },
    ],
    sustainable_alternatives: [
      {
        focus_area: "commute",
        action: "Use transit.",
        reason: "Fewer emissions.",
        impact: "Estimated 50% lower commute emissions.",
      },
    ],
  };
}

function loadAppHarness(fetchImpl) {
  const ids = [
    "status-region",
    "error-region",
    "city-search-form",
    "city-input",
    "search-btn",
    "geolocate-btn",
    "city-matches",
    "aqi-section",
    "aqi-location-label",
    "aqi-meta-badge",
    "aqi-badge",
    "aqi-icon-slot",
    "aqi-value",
    "aqi-category-text",
    "aqi-health-message",
    "val-pm25",
    "val-pm10",
    "val-no2",
    "val-o3",
    "forecast-summary-pills",
    "forecast-bars",
    "profile-form",
    "advice-btn",
    "profile-location-note",
    "advice-section",
    "advice-summary",
    "advice-source-pill",
    "routine-list",
    "indoor-list",
    "sustainable-list",
    "has-children",
    "has-elderly",
    "has-sensitive",
    "work-from-home",
    "has-purifier",
    "commute-mode",
    "cooking-fuel",
  ];

  const elements = new Map(ids.map((id) => [id, new FakeElement("div", id)]));
  elements.get("commute-mode").value = "public_transit";
  elements.get("cooking-fuel").value = "natural_gas_lpg";

  const fakeDocument = {
    getElementById(id) {
      return elements.get(id) ?? null;
    },
    createElement(tag) {
      return new FakeElement(tag);
    },
    createElementNS(_ns, tag) {
      return new FakeElement(tag);
    },
    createDocumentFragment() {
      return new FakeElement("#fragment");
    },
    createTextNode(text) {
      return { textContent: text };
    },
  };

  const context = {
    document: fakeDocument,
    navigator: {},
    fetch: fetchImpl,
    AbortController,
    URLSearchParams,
    console,
  };

  const source = fs.readFileSync(APP_JS_PATH, "utf8");
  vm.runInNewContext(
    `${source}\nthis.__testExports = { state, selectLocation, requestAdvice };`,
    context,
    { filename: APP_JS_PATH }
  );

  return {
    elements,
    ...context.__testExports,
  };
}

test("ignores repeat profile submits and disables submit button while advice request is in flight", async () => {
  const adviceDeferred = createDeferred();
  const adviceCalls = [];

  const harness = loadAppHarness(async (url, options = {}) => {
    if (url.startsWith("/api/v1/advice")) {
      adviceCalls.push({ url, options });
      return adviceDeferred.promise;
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  harness.state.location = { latitude: 31.55, longitude: 74.35, label: "Lahore, Pakistan" };
  const profileForm = harness.elements.get("profile-form");
  const adviceBtn = harness.elements.get("advice-btn");

  const firstSubmit = profileForm.dispatch("submit");
  assert.equal(adviceCalls.length, 1);
  assert.equal(adviceBtn.disabled, true);
  assert.equal(adviceBtn.getAttribute("aria-busy"), "true");

  // Repeat submits while first request is in flight must be ignored
  await profileForm.dispatch("submit");
  await profileForm.dispatch("submit");
  assert.equal(adviceCalls.length, 1);

  adviceDeferred.resolve({
    ok: true,
    async json() {
      return makeAdviceResponse("Plan 1 ready");
    },
  });
  await firstSubmit;

  assert.equal(adviceBtn.disabled, false);
  assert.equal(adviceBtn.getAttribute("aria-busy"), null);
  assert.equal(harness.elements.get("advice-summary").textContent, "Plan 1 ready");
});

test("cancels previous in-flight advice request with AbortController when a new advice request starts", async () => {
  const firstAdviceDeferred = createDeferred();
  const secondAdviceDeferred = createDeferred();
  const adviceSignals = [];
  let adviceCallCount = 0;

  const harness = loadAppHarness(async (url, options = {}) => {
    if (url.startsWith("/api/v1/advice")) {
      adviceCallCount += 1;
      adviceSignals.push(options.signal);
      if (adviceCallCount === 1) {
        return new Promise((resolve, reject) => {
          options.signal?.addEventListener("abort", () => {
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
          firstAdviceDeferred.promise.then(resolve, reject);
        });
      }
      return secondAdviceDeferred.promise;
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  harness.state.location = { latitude: 31.55, longitude: 74.35, label: "Lahore" };
  const adviceBtn = harness.elements.get("advice-btn");
  const errorRegion = harness.elements.get("error-region");

  const firstReq = harness.requestAdvice();
  assert.equal(adviceCallCount, 1);
  assert.equal(adviceSignals[0].aborted, false);
  assert.equal(adviceBtn.disabled, true);

  // Starting a newer request (e.g. from selecting a new city) aborts the prior one
  harness.state.location = { latitude: 28.61, longitude: 77.2, label: "Delhi" };
  const secondReq = harness.requestAdvice();

  assert.equal(adviceCallCount, 2);
  assert.equal(adviceSignals[0].aborted, true);
  assert.equal(adviceSignals[1].aborted, false);

  await firstReq;
  // Button must stay disabled until the newer request finishes, and AbortError must not show an error
  assert.equal(adviceBtn.disabled, true);
  assert.equal(errorRegion.hidden, true);

  secondAdviceDeferred.resolve({
    ok: true,
    async json() {
      return makeAdviceResponse("Delhi plan ready");
    },
  });
  await secondReq;

  assert.equal(adviceBtn.disabled, false);
  assert.equal(harness.elements.get("advice-summary").textContent, "Delhi plan ready");
});

test("ignores repeat city search submits while geocode and initial advice are in flight", async () => {
  const geocodeDeferred = createDeferred();
  let geocodeCalls = 0;
  let adviceCalls = 0;

  const harness = loadAppHarness(async (url) => {
    if (url.startsWith("/api/v1/geocode")) {
      geocodeCalls += 1;
      return geocodeDeferred.promise;
    }
    if (url.startsWith("/api/v1/air-quality")) {
      return { ok: true, async json() { return makeAqiResponse(165); } };
    }
    if (url.startsWith("/api/v1/advice")) {
      adviceCalls += 1;
      return { ok: true, async json() { return makeAdviceResponse("Lahore plan ready"); } };
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  harness.elements.get("city-input").value = "Lahore";
  const cityForm = harness.elements.get("city-search-form");

  const firstSearch = cityForm.dispatch("submit");
  await cityForm.dispatch("submit");

  assert.equal(geocodeCalls, 1);

  geocodeDeferred.resolve({
    ok: true,
    async json() {
      return {
        results: [
          { name: "Lahore", admin1: "Punjab", country: "Pakistan", latitude: 31.55, longitude: 74.35 },
        ],
      };
    },
  });
  await firstSearch;

  assert.equal(adviceCalls, 1);
  assert.equal(harness.elements.get("advice-summary").textContent, "Lahore plan ready");
});
