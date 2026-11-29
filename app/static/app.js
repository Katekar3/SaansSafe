"use strict";

const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_AQI_BAR_SCALE = 300;
const MIN_BAR_PERCENT = 8;
const SOURCE_LABELS = {
  groq: { fresh: "Groq tailored plan", cached: "Groq plan (cached)" },
  gemini: { fresh: "Gemini tailored plan", cached: "Gemini plan (cached)" },
  fallback: { fresh: "Rule-based guidance", cached: "Rule-based guidance" },
};

const state = {
  location: null,
  airQuality: null,
  adviceInFlight: false,
  adviceController: null,
  aqiController: null,
  searchInFlight: false,
};

const els = {
  statusRegion: document.getElementById("status-region"),
  errorRegion: document.getElementById("error-region"),
  cityForm: document.getElementById("city-search-form"),
  cityInput: document.getElementById("city-input"),
  searchBtn: document.getElementById("search-btn"),
  geolocateBtn: document.getElementById("geolocate-btn"),
  cityMatches: document.getElementById("city-matches"),
  aqiSection: document.getElementById("aqi-section"),
  aqiLocationLabel: document.getElementById("aqi-location-label"),
  aqiMetaBadge: document.getElementById("aqi-meta-badge"),
  aqiBadge: document.getElementById("aqi-badge"),
  aqiIconSlot: document.getElementById("aqi-icon-slot"),
  aqiValue: document.getElementById("aqi-value"),
  aqiCategoryText: document.getElementById("aqi-category-text"),
  aqiHealthMessage: document.getElementById("aqi-health-message"),
  valPm25: document.getElementById("val-pm25"),
  valPm10: document.getElementById("val-pm10"),
  valNo2: document.getElementById("val-no2"),
  valO3: document.getElementById("val-o3"),
  forecastSummaryPills: document.getElementById("forecast-summary-pills"),
  forecastBars: document.getElementById("forecast-bars"),
  profileForm: document.getElementById("profile-form"),
  adviceBtn: document.getElementById("advice-btn"),
  profileLocationNote: document.getElementById("profile-location-note"),
  adviceSection: document.getElementById("advice-section"),
  adviceHeading: document.getElementById("advice-heading"),
  adviceSummary: document.getElementById("advice-summary"),
  adviceSourcePill: document.getElementById("advice-source-pill"),
  routineList: document.getElementById("routine-list"),
  indoorList: document.getElementById("indoor-list"),
  sustainableList: document.getElementById("sustainable-list"),
};

function setStatus(message) {
  if (!message) {
    els.statusRegion.hidden = true;
    els.statusRegion.textContent = "";
    return;
  }
  els.statusRegion.textContent = message;
  els.statusRegion.hidden = false;
}

function setError(message) {
  if (!message) {
    els.errorRegion.hidden = true;
    els.errorRegion.textContent = "";
    return;
  }
  els.errorRegion.textContent = message;
  els.errorRegion.hidden = false;
}

function formatPollutant(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "N/A";
  }
  return `${Number(value).toFixed(1)} µg/m³`;
}

function formatTimeShort(isoString) {
  if (!isoString || typeof isoString !== "string") {
    return "--:--";
  }
  const idx = isoString.indexOf("T");
  return idx !== -1 ? isoString.slice(idx + 1, idx + 6) : isoString.slice(0, 5);
}

function categoryCodeFromLabel(label) {
  const mapping = {
    Good: "good",
    Moderate: "moderate",
    "Unhealthy for Sensitive Groups": "usg",
    Unhealthy: "unhealthy",
    "Very Unhealthy": "very_unhealthy",
    Hazardous: "hazardous",
  };
  return mapping[label] || "moderate";
}

function createCategoryIcon(categoryCode) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "24");
  svg.setAttribute("height", "24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");

  const addPath = (d) => {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.appendChild(path);
  };

  if (categoryCode === "good") {
    addPath("M20 6L9 17l-5-5");
  } else if (categoryCode === "moderate") {
    const circle = document.createElementNS(SVG_NS, "circle");
    circle.setAttribute("cx", "12");
    circle.setAttribute("cy", "12");
    circle.setAttribute("r", "9");
    svg.appendChild(circle);
    addPath("M12 10v6");
    addPath("M12 7h.01");
  } else if (categoryCode === "usg" || categoryCode === "unhealthy") {
    addPath("M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z");
    addPath("M12 9v4");
    addPath("M12 17h.01");
  } else {
    addPath("M7.86 2h8.28L22 7.86v8.28L16.14 22H7.86L2 16.14V7.86L7.86 2z");
    addPath("M12 8v5");
    addPath("M12 16h.01");
  }
  return svg;
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const message =
      payload && typeof payload.detail === "string"
        ? payload.detail
        : "Unable to complete the request right now. Please try again.";
    throw new Error(message);
  }
  return payload;
}

function renderCityMatches(results) {
  if (!results || results.length === 0) {
    els.cityMatches.hidden = true;
    els.cityMatches.replaceChildren();
    setError("No matching cities were found. Try a broader city name.");
    return;
  }

  const fragment = document.createDocumentFragment();
  results.forEach((loc, index) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "city-option";
    btn.setAttribute("aria-pressed", index === 0 ? "true" : "false");

    const title = document.createElement("span");
    title.className = "city-option-title";
    title.textContent = loc.name;

    const sub = document.createElement("span");
    sub.className = "city-option-sub";
    const parts = [loc.admin1, loc.country].filter(Boolean);
    sub.textContent = parts.length > 0 ? parts.join(", ") : `${loc.latitude.toFixed(2)}, ${loc.longitude.toFixed(2)}`;

    btn.append(title, sub);
    btn.addEventListener("click", () => {
      els.cityMatches.querySelectorAll(".city-option").forEach((el) => {
        el.setAttribute("aria-pressed", el === btn ? "true" : "false");
      });
      selectLocation({
        latitude: loc.latitude,
        longitude: loc.longitude,
        label: parts.length > 0 ? `${loc.name}, ${parts.join(", ")}` : loc.name,
      });
    });

    fragment.appendChild(btn);
  });

  els.cityMatches.replaceChildren(fragment);
  els.cityMatches.hidden = false;
}

function renderAirQuality(data) {
  state.airQuality = data;
  els.aqiLocationLabel.textContent = `${state.location.label} (${data.timezone})`;
  els.aqiMetaBadge.textContent = data.cached ? "Cached reading" : "Live Open-Meteo reading";
  els.aqiBadge.dataset.category = data.category_code;
  els.aqiIconSlot.replaceChildren(createCategoryIcon(data.category_code));
  els.aqiValue.textContent = String(data.us_aqi);
  els.aqiCategoryText.textContent = data.category;
  els.aqiHealthMessage.textContent = data.health_message;

  els.valPm25.textContent = formatPollutant(data.pollutants.pm2_5);
  els.valPm10.textContent = formatPollutant(data.pollutants.pm10);
  els.valNo2.textContent = formatPollutant(data.pollutants.no2);
  els.valO3.textContent = formatPollutant(data.pollutants.o3);

  const summary = data.forecast_summary || {};
  const pills = [];
  if (summary.best_window) {
    pills.push(`Best window: ${summary.best_window}`);
  }
  if (summary.peak_aqi !== null && summary.peak_aqi !== undefined) {
    pills.push(`Peak AQI: ${summary.peak_aqi} (${formatTimeShort(summary.peak_time)})`);
  }
  if (summary.lowest_aqi !== null && summary.lowest_aqi !== undefined) {
    pills.push(`Lowest AQI: ${summary.lowest_aqi}`);
  }
  if (summary.trend && summary.trend !== "unknown") {
    pills.push(`Trend: ${summary.trend}`);
  }

  const pillNodes = pills.map((text) => {
    const span = document.createElement("span");
    span.className = "meta-pill";
    span.textContent = text;
    return span;
  });
  els.forecastSummaryPills.replaceChildren(...pillNodes);

  const barNodes = (data.forecast_24h || []).map((point) => {
    const item = document.createElement("div");
    item.className = "forecast-bar-item";
    item.setAttribute("role", "listitem");

    const timeLabel = formatTimeShort(point.time);
    const aqiVal = point.us_aqi ?? 0;
    const categoryText = point.category || "Moderate";
    const categoryCode = categoryCodeFromLabel(categoryText);
    item.setAttribute(
      "aria-label",
      `${timeLabel}: US AQI ${point.us_aqi ?? "N/A"}, ${categoryText}`
    );

    const aqiSpan = document.createElement("span");
    aqiSpan.className = "forecast-aqi-num";
    aqiSpan.textContent = point.us_aqi !== null && point.us_aqi !== undefined ? String(point.us_aqi) : "--";

    const track = document.createElement("div");
    track.className = "forecast-bar-track";

    const fill = document.createElement("div");
    fill.className = "forecast-bar-fill";
    fill.dataset.category = categoryCode;
    const pct = Math.max(
      MIN_BAR_PERCENT,
      Math.min(100, Math.round((aqiVal / MAX_AQI_BAR_SCALE) * 100))
    );
    fill.style.height = `${pct}%`;
    track.appendChild(fill);

    const timeSpan = document.createElement("span");
    timeSpan.className = "forecast-time";
    timeSpan.textContent = timeLabel;

    item.append(aqiSpan, track, timeSpan);
    return item;
  });

  els.forecastBars.replaceChildren(...barNodes);
  els.aqiSection.hidden = false;
  els.profileLocationNote.textContent = `Ready to generate plan for ${state.location.label}.`;
}

function createTipCard(tagText, tip) {
  const article = document.createElement("article");
  article.className = "tip-card";

  if (tagText) {
    const tag = document.createElement("span");
    tag.className = "tip-tag";
    tag.textContent = tagText;
    article.appendChild(tag);
  }

  const action = document.createElement("p");
  action.className = "tip-action";
  action.textContent = tip.action;

  const reason = document.createElement("p");
  reason.className = "tip-reason";
  reason.textContent = tip.reason;

  const impact = document.createElement("p");
  impact.className = "tip-impact";
  const impactLabel = document.createElement("strong");
  impactLabel.textContent = "Estimated impact: ";
  const impactText = document.createTextNode(tip.impact);
  impact.append(impactLabel, impactText);

  article.append(action, reason, impact);
  return article;
}

function renderAdvice(data) {
  els.adviceSummary.textContent = data.summary;
  const sourceLabels = SOURCE_LABELS[data.source] || SOURCE_LABELS.fallback;
  els.adviceSourcePill.textContent = data.cached
    ? sourceLabels.cached
    : sourceLabels.fresh;

  const activityLabels = {
    outdoor_activity: "Outdoor Activity",
    commute: "Commute",
    ventilation: "Ventilation",
    indoor_care: "Indoor Care",
  };

  const routineCards = (data.daily_routine || []).map((item) => {
    const label = activityLabels[item.activity_type] || "Routine";
    return createTipCard(`${item.time_window} · ${label}`, item);
  });
  els.routineList.replaceChildren(...routineCards);

  const indoorCards = (data.indoor_hacks || []).map((item) =>
    createTipCard("Indoor Protection", item)
  );
  els.indoorList.replaceChildren(...indoorCards);

  const focusLabels = {
    commute: "Commute Swap",
    cooking: "Cooking Swap",
    habits: "Daily Habit",
  };
  const sustainableCards = (data.sustainable_alternatives || []).map((item) =>
    createTipCard(focusLabels[item.focus_area] || "Lower-Emission Swap", item)
  );
  els.sustainableList.replaceChildren(...sustainableCards);

  els.adviceSection.hidden = false;
}

function readProfile() {
  return {
    has_children: document.getElementById("has-children").checked,
    has_elderly: document.getElementById("has-elderly").checked,
    has_sensitive_members: document.getElementById("has-sensitive").checked,
    work_from_home: document.getElementById("work-from-home").checked,
    has_air_purifier: document.getElementById("has-purifier").checked,
    commute_mode: document.getElementById("commute-mode").value,
    cooking_fuel: document.getElementById("cooking-fuel").value,
  };
}

function isAbortError(err) {
  return Boolean(err && err.name === "AbortError");
}

async function selectLocation(location) {
  state.location = location;
  if (state.aqiController) {
    state.aqiController.abort();
  }
  if (state.adviceController) {
    state.adviceController.abort();
  }

  const controller = new AbortController();
  state.aqiController = controller;
  setError("");
  setStatus(`Loading live air quality for ${location.label}...`);

  let aqiLoaded = false;
  try {
    const params = new URLSearchParams({
      lat: String(location.latitude),
      lon: String(location.longitude),
    });
    const aqiData = await fetchJson(`/api/v1/air-quality?${params.toString()}`, {
      signal: controller.signal,
    });
    if (state.aqiController !== controller) {
      return;
    }
    renderAirQuality(aqiData);
    setStatus(`Updated air quality for ${location.label}. Generating your household plan...`);
    aqiLoaded = true;
  } catch (err) {
    if (isAbortError(err) || state.aqiController !== controller) {
      return;
    }
    setStatus("");
    setError(err.message);
  } finally {
    if (state.aqiController === controller) {
      state.aqiController = null;
    }
  }

  if (aqiLoaded) {
    await requestAdvice();
  }
}

async function requestAdvice({ moveFocus = false } = {}) {
  if (!state.location) {
    setError("Please select a city or use your current location first.");
    return;
  }

  if (state.adviceController) {
    state.adviceController.abort();
  }
  const controller = new AbortController();
  state.adviceController = controller;
  state.adviceInFlight = true;
  els.adviceBtn.disabled = true;
  els.adviceBtn.setAttribute("aria-busy", "true");
  setError("");
  setStatus("Preparing your personalized action plan...");

  try {
    const payload = {
      latitude: state.location.latitude,
      longitude: state.location.longitude,
      location_name: state.location.label.slice(0, 80),
      profile: readProfile(),
    };
    const advice = await fetchJson("/api/v1/advice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    if (state.adviceController !== controller) {
      return;
    }
    renderAdvice(advice);
    setStatus(`Plan ready for ${state.location.label}.`);
    if (moveFocus) {
      els.adviceHeading.focus();
    }
  } catch (err) {
    if (isAbortError(err) || state.adviceController !== controller) {
      return;
    }
    setStatus("");
    setError(err.message);
  } finally {
    if (state.adviceController === controller) {
      state.adviceController = null;
      state.adviceInFlight = false;
      els.adviceBtn.disabled = false;
      els.adviceBtn.removeAttribute("aria-busy");
    }
  }
}

els.cityForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.searchInFlight || els.searchBtn.disabled) {
    return;
  }
  const query = els.cityInput.value.trim();
  if (query.length < 2) {
    setError("Please enter at least 2 characters for the city name.");
    return;
  }
  setError("");
  setStatus(`Searching for "${query}"...`);
  state.searchInFlight = true;
  els.searchBtn.disabled = true;
  try {
    const params = new URLSearchParams({ q: query, limit: "5" });
    const data = await fetchJson(`/api/v1/geocode?${params.toString()}`);
    renderCityMatches(data.results);
    if (data.results && data.results.length > 0) {
      const first = data.results[0];
      const parts = [first.admin1, first.country].filter(Boolean);
      await selectLocation({
        latitude: first.latitude,
        longitude: first.longitude,
        label: parts.length > 0 ? `${first.name}, ${parts.join(", ")}` : first.name,
      });
    } else {
      setStatus("");
    }
  } catch (err) {
    if (!isAbortError(err)) {
      setStatus("");
      setError(err.message);
    }
  } finally {
    state.searchInFlight = false;
    els.searchBtn.disabled = false;
  }
});

els.geolocateBtn.addEventListener("click", () => {
  if (!navigator.geolocation) {
    setError("Browser geolocation is not supported on this device. Please search by city.");
    return;
  }
  setError("");
  setStatus("Requesting your device location...");
  els.geolocateBtn.disabled = true;
  navigator.geolocation.getCurrentPosition(
    async (position) => {
      els.geolocateBtn.disabled = false;
      els.cityMatches.hidden = true;
      els.cityMatches.replaceChildren();
      await selectLocation({
        latitude: Number(position.coords.latitude.toFixed(4)),
        longitude: Number(position.coords.longitude.toFixed(4)),
        label: "Your current location",
      });
    },
    () => {
      els.geolocateBtn.disabled = false;
      setStatus("");
      setError("Could not access device location. Please enter a city name instead.");
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
  );
});

els.profileForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.adviceInFlight || els.adviceBtn.disabled) {
    return;
  }
  await requestAdvice({ moveFocus: true });
});
