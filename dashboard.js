(() => {
  const state = {
    latestStatus: null,
    settingsLoaded: false,
  };

  function showToast(msg) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  async function apiJson(url, method = "GET", body = null) {
    const opts = { method, headers: { "Content-Type": "application/json" } };
    if (body !== null) opts.body = JSON.stringify(body);
    const res = await fetch(url, opts);
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function setupTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        const target = document.getElementById(`tab-${btn.dataset.tab}`);
        if (target) target.classList.add("active");
        window.dispatchEvent(new CustomEvent("sc:tab-change", { detail: btn.dataset.tab }));
      });
    });
  }

  function renderStatus(data) {
    state.latestStatus = data;

    const cam = data.camera || {};
    const det = data.detector || {};
    const occ = data.occupancy || {};
    const auto = data.automation || {};
    const relays = data.relays || {};
    const driver = relays.driver || {};

    const camPill = document.getElementById("pill-camera");
    camPill.textContent = `Camera: ${cam.status || "unknown"}`;
    camPill.className = "pill " + (cam.status === "connected" || cam.status === "scenario" ? "ok" : cam.status === "demo" ? "warn" : "bad");

    const testBtn = document.getElementById("btn-testing-mode");
    const testActive = Boolean(data.system && data.system.testing_scenario_active);
    if (testBtn) {
      testBtn.textContent = `Hardware-Free Test Scenario: ${testActive ? "ON" : "OFF"}`;
      testBtn.classList.toggle("active-mode", testActive);
    }

    const detPill = document.getElementById("pill-detector");
    const detStatus = (data.system && data.system.detector_status) || "ready";
    detPill.textContent = `AI: ${detStatus}`;
    detPill.className = "pill " + (detStatus === "running" || detStatus === "ready" ? "ok" : "bad");

    document.getElementById("pill-fps").textContent = `FPS: ${(det.fps || 0).toFixed(1)}`;
    const devPill = document.getElementById("pill-device");
    if (devPill) {
      devPill.textContent = `Compute: ${String(det.device || "cpu").toUpperCase()}`;
      devPill.className = "pill " + (det.device === "cuda" ? "ok" : "");
    }
    const ovBtn = document.getElementById("btn-toggle-overlays");
    const ovOn = !(data.system && data.system.show_overlays === false);
    if (ovBtn) {
      ovBtn.textContent = `Overlays: ${ovOn ? "ON" : "OFF"}`;
      ovBtn.classList.toggle("active-mode", ovOn);
    }
    const alPill = document.getElementById("pill-alerts");
    if (alPill && data.alerts) {
      const openCnt = data.alerts.open_count || 0;
      const critCnt = data.alerts.critical_count || 0;
      alPill.textContent = `Alerts: ${openCnt}`;
      alPill.className = "pill " + (critCnt > 0 ? "bad" : openCnt > 0 ? "warn" : "ok");
    }
    document.getElementById("pill-relay").textContent = `Relay: ${driver.port || "VIRTUAL_RELAY_SIM"}`;
    document.getElementById("pill-mode").textContent = `Mode: ${auto.mode || "AUTO"}`;

    const states = relays.states || {};
    document.getElementById("kpi-fl").textContent = occ.front_left ?? 0;
    document.getElementById("kpi-fr").textContent = occ.front_right ?? 0;
    document.getElementById("kpi-bl").textContent = occ.back_left ?? 0;
    document.getElementById("kpi-br").textContent = occ.back_right ?? 0;
    document.getElementById("kpi-fl-light").textContent = `Light: ${states.front_1 ? "ON" : "OFF"}`;
    document.getElementById("kpi-fr-light").textContent = `Light: ${states.front_2 ? "ON" : "OFF"}`;
    document.getElementById("kpi-bl-light").textContent = `Light: ${states.back_1 ? "ON" : "OFF"}`;
    document.getElementById("kpi-br-light").textContent = `Light: ${states.back_2 ? "ON" : "OFF"}`;
    document.getElementById("kpi-total").textContent = occ.total ?? 0;
    document.getElementById("kpi-unassigned").textContent = `Unassigned: ${occ.unassigned ?? 0}`;
    document.getElementById("kpi-fps").textContent = `${(det.fps || 0).toFixed(1)} FPS`;
    document.getElementById("kpi-latency").textContent = `Inference: ${(det.inference_ms || 0).toFixed(1)} ms`;

    const cp = data.camera_performance || {};
    const capFpsEl = document.getElementById("perf-cap-fps");
    if (capFpsEl) {
      capFpsEl.textContent = `Cap FPS: ${(cp.capture_fps || 0).toFixed(1)}`;
      document.getElementById("perf-proc-fps").textContent = `Proc FPS: ${(cp.processing_fps || 0).toFixed(1)}`;
      document.getElementById("perf-frame-age").textContent = `Age: ${(cp.frame_age_ms || 0).toFixed(1)} ms`;
      document.getElementById("perf-dropped").textContent = `Dropped: ${cp.dropped_frames || 0}`;
      document.getElementById("perf-read-ms").textContent = `Read: ${(cp.capture_read_ms || 0).toFixed(1)} ms`;
      document.getElementById("perf-det-ms").textContent = `Detect: ${(cp.detection_ms || 0).toFixed(1)} ms`;
      document.getElementById("perf-e2e-ms").textContent = `SW Latency: ${(cp.pipeline_latency_ms || 0).toFixed(1)} ms`;
    }

    const activeUrl = String(cam.active_url || "demo");
    let camBadgeText = activeUrl;
    if (cam.source_mode === "ip_webcam") {
      camBadgeText = activeUrl.startsWith("local:")
        ? `Phone unreachable → Laptop fallback (${activeUrl})`
        : `Phone: ${activeUrl}`;
    } else if (cam.source_mode === "local") {
      camBadgeText = `Laptop: ${activeUrl}`;
    }
    document.getElementById("camera-url-badge").textContent = camBadgeText;

    const btnPhone = document.getElementById("cam-btn-phone");
    const btnLaptop = document.getElementById("cam-btn-laptop");
    if (btnPhone) btnPhone.classList.toggle("active-case", cam.source_mode === "ip_webcam");
    if (btnLaptop) btnLaptop.classList.toggle("active-case", cam.source_mode === "local");
    const quickIp = document.getElementById("cam-quick-ip");
    const quickPort = document.getElementById("cam-quick-port");
    if (quickIp && document.activeElement !== quickIp && !quickIp.dataset.dirty && cam.ip_host) {
      quickIp.value = cam.ip_host;
    }
    if (quickPort && document.activeElement !== quickPort && !quickPort.dataset.dirty && cam.ip_port) {
      quickPort.value = cam.ip_port;
    }

    // Mode buttons
    document.getElementById("btn-mode-auto").classList.toggle("active-mode", auto.mode === "AUTO");
    document.getElementById("btn-mode-manual").classList.toggle("active-mode", auto.mode === "MANUAL");

    const delayOnIn = document.getElementById("delay-on-input");
    const delayOffIn = document.getElementById("delay-off-input");
    if (delayOnIn && document.activeElement !== delayOnIn && !delayOnIn.dataset.dirty && auto.on_delay_sec !== undefined) {
      delayOnIn.value = auto.on_delay_sec;
    }
    if (delayOffIn && document.activeElement !== delayOffIn && !delayOffIn.dataset.dirty && auto.off_delay_sec !== undefined) {
      delayOffIn.value = auto.off_delay_sec;
    }
    document.querySelectorAll(".delay-preset-btn").forEach((btn) => {
      const matchOn = Math.abs(Number(btn.dataset.on) - Number(auto.on_delay_sec ?? 0)) < 0.05;
      const matchOff = Math.abs(Number(btn.dataset.off) - Number(auto.off_delay_sec ?? 0)) < 0.05;
      btn.classList.toggle("active-case", matchOn && matchOff);
    });

    // 4 Lights
    document.querySelectorAll(".light-tile").forEach((tile) => {
      const lid = tile.dataset.light;
      const isOn = Boolean(states[lid]);
      tile.classList.toggle("is-on", isOn);
      tile.querySelector(".light-state").textContent = isOn ? "ON" : "OFF";
    });

    // Virtual Classroom Visualizer (4 calibrated quadrants + 4 bulbs + detected occupants)
    const tracks = data.tracks || [];
    const quadOccupants = { front_1: [], front_2: [], back_1: [], back_2: [] };
    const quadToLight = {
      front_left: "front_1",
      front_right: "front_2",
      back_left: "back_1",
      back_right: "back_2",
    };
    tracks.forEach((t) => {
      const lid = quadToLight[t.quadrant];
      if (lid) {
        quadOccupants[lid].push(t);
      } else if (t.zone === "front" || t.zone === "back") {
        const nx = Array.isArray(t.bottom_center_norm) ? Number(t.bottom_center_norm[0]) : 0.25;
        const prefix = t.zone === "front" ? "front" : "back";
        quadOccupants[`${prefix}_${nx < 0.5 ? "1" : "2"}`].push(t);
      }
    });

    ["front_1", "front_2", "back_1", "back_2"].forEach((lid) => {
      const isOn = Boolean(states[lid]);
      const quad = document.getElementById(`vc-quad-${lid}`);
      if (quad) quad.classList.toggle("is-lit", isOn);
      const bulb = quad ? quad.querySelector(".vc-bulb") : document.querySelector(`.vc-bulb[data-light="${lid}"]`);
      if (bulb) {
        bulb.classList.toggle("is-on", isOn);
        const tag = bulb.querySelector(".vc-bulb-tag");
        if (tag) tag.textContent = isOn ? "ON" : "OFF";
      }
      const sceneBulb = document.getElementById(`vc-scene-bulb-${lid}`);
      if (sceneBulb) sceneBulb.classList.toggle("is-on", isOn);
      const quadGlow = document.getElementById(`vc-glow-quad-${lid}`);
      if (quadGlow) quadGlow.classList.toggle("is-on", isOn);
      const quadDim = document.getElementById(`vc-dim-quad-${lid}`);
      if (quadDim) quadDim.classList.toggle("is-on", isOn);
      const occList = quadOccupants[lid];
      const scenePerson = document.getElementById(`vc-scene-person-${lid}`);
      if (scenePerson) scenePerson.classList.toggle("is-visible", occList.length > 0);
      const occBox = document.getElementById(`vc-occ-${lid}`);
      if (occBox) {
        occBox.innerHTML =
          occList.length > 0
            ? occList.map((t) => `<span class="vc-person">Person #${t.track_id}</span>`).join("")
            : `<span class="vc-empty">Empty</span>`;
      }
    });

    const onCount = ["front_1", "front_2", "back_1", "back_2"].filter((k) => Boolean(states[k])).length;
    const vcSummary = document.getElementById("vc-summary");
    if (vcSummary) vcSummary.textContent = `${onCount}/4 Bulbs ON • ${occ.total ?? 0} People`;

    const activeCase = (data.presentation && data.presentation.active_case) || "walkthrough";
    const testingActive = Boolean(data.system && data.system.testing_scenario_active);
    document.querySelectorAll(".hw-case-btn").forEach((btn) => {
      btn.classList.toggle("active-case", testingActive && btn.dataset.case === activeCase);
    });

    document.getElementById("relay-driver-info").textContent =
      `Driver: ${driver.mode || "simulation"} (${driver.port || "VIRTUAL_RELAY_SIM"})` +
      (driver.last_error ? ` — ${driver.last_error}` : "");

    // Tracks
    const tracksEl = document.getElementById("tracks-list");
    if (tracks.length === 0) {
      tracksEl.innerHTML = `<span class="muted">No confirmed occupants in frame.</span>`;
    } else {
      tracksEl.innerHTML = tracks
        .map(
          (t) =>
            `<span class="track-chip">ID #${t.track_id} • ${String(t.quadrant || t.zone || "unassigned").toUpperCase()} • ${(t.confidence * 100).toFixed(0)}%</span>`
        )
        .join("");
    }

    // Events
    const events = data.events || [];
    document.getElementById("event-count").textContent = `${events.length} recent events`;
    document.getElementById("events-list").innerHTML = events
      .slice(0, 25)
      .map(
        (ev) =>
          `<div class="event-row"><span class="event-time">${ev.timestamp}</span><span class="event-cat">${ev.category}</span><span>${ev.message}</span></div>`
      )
      .join("");

    // Energy (Phase 8 + Weekly)
    if (data.energy) {
      renderEnergy(data.energy);
    }

    // Smart Insights
    if (data.insights) {
      renderInsights(data.insights, data.energy);
    }

    // Security & Alerts
    if (data.alerts) {
      renderAlerts(data.alerts);
    }

    // Computer Vision & Detection Analytics
    if (data.vision_analytics) {
      renderVisionAnalytics(data.vision_analytics);
    }

    // Hardware Diagnostics
    if (data.relays) {
      renderHardwareDiagnostics(data.relays);
    }

    // Presentation Mode
    if (data.presentation) {
      renderPresentation(data);
    }

    // Populate settings form once
    if (!state.settingsLoaded && data.settings) {
      populateSettings(data.settings);
      state.settingsLoaded = true;
    }

    window.dispatchEvent(new CustomEvent("sc:status-updated", { detail: data }));
  }

  function renderVisionAnalytics(va) {
    const occEl = document.getElementById("cv-occ-summary");
    if (!occEl) return;

    occEl.textContent = `${va.current_occupancy || 0} / ${va.max_observed_occupancy || 0} / ${(va.average_occupancy || 0).toFixed(1)}`;
    document.getElementById("cv-frames-count").textContent = `${va.frames_processed || 0} frames processed`;

    const fvb = va.front_vs_back || {};
    document.getElementById("cv-zone-split").textContent = `${(fvb.front_share_pct || 0).toFixed(1)}% / ${(fvb.back_share_pct || 0).toFixed(1)}%`;

    const tr = va.zone_transitions || {};
    document.getElementById("cv-transitions").textContent =
      `Transitions: ${tr.total || 0} (F→B: ${tr.front_to_back || 0}, B→F: ${tr.back_to_front || 0})`;

    const cs = va.confidence_stats || {};
    document.getElementById("cv-conf-stats").textContent =
      `${(cs.overall_mean || 0).toFixed(2)} / ${(cs.overall_min || 0).toFixed(2)} / ${(cs.overall_max || 0).toFixed(2)}`;

    const st = va.tracking_stability || {};
    document.getElementById("cv-stability").textContent = `${(st.direct_match_ratio_pct ?? 100).toFixed(1)}%`;
    document.getElementById("cv-stability-detail").textContent =
      `Unique IDs: ${st.unique_track_ids_seen || 0} • Coasting: ${st.coasting_tracks || 0} • Re-IDs: ${st.reassociated_occlusions || 0}`;

    document.getElementById("cv-device-badge").textContent = `Device: ${va.device_label || va.device || "CPU"}`;
  }

  function renderPresentation(data) {
    const titleEl = document.getElementById("pres-stage-title");
    if (!titleEl) return;

    const p = data.presentation || {};
    const occ = data.occupancy || {};
    const auto = data.automation || {};
    const relays = data.relays || {};
    const states = relays.states || {};
    const en = data.energy || {};
    const ins = data.insights || {};
    const al = data.alerts || {};

    titleEl.textContent = p.stage_title || "Stage 1/5: Empty Classroom";
    document.getElementById("pres-stage-explanation").textContent = p.stage_explanation || "";
    document.getElementById("pres-progress-bar").style.width = `${p.progress_pct || 0}%`;

    const stPill = document.getElementById("pres-status-pill");
    if (p.active) {
      stPill.textContent = p.paused ? "Paused" : "Running Walkthrough";
      stPill.className = "pill " + (p.paused ? "warn" : "ok");
    } else {
      stPill.textContent = "Idle";
      stPill.className = "pill";
    }

    document.getElementById("pres-occ-badge").textContent =
      `Front: ${occ.front ?? 0} • Back: ${occ.back ?? 0} • Total: ${occ.total ?? 0}`;
    document.getElementById("pres-mode-badge").textContent =
      `${auto.mode || "AUTO"} • ${(relays.driver && relays.driver.port) || "VIRTUAL_RELAY_SIM"}`;

    document.querySelectorAll("[data-pres-light]").forEach((tile) => {
      const lid = tile.dataset.presLight;
      const on = Boolean(states[lid]);
      tile.classList.toggle("is-on", on);
      tile.querySelector(".light-state").textContent = on ? "ON" : "OFF";
    });

    document.querySelectorAll(".pres-stage-btn").forEach((b) => {
      b.classList.toggle("active-mode", Number(b.dataset.stage) === Number(p.stage_index));
    });

    const sym = en.currency_symbol || "₹";
    document.getElementById("pres-energy").textContent =
      `${(en.daily_kwh || 0).toFixed(4)} kWh (${sym}${(en.daily_cost || 0).toFixed(2)})`;
    const obs = ins.historical_observations || {};
    const preds = ins.predictions || {};
    document.getElementById("pres-insights").textContent =
      `${obs.dominant_zone || "—"} • ${preds.busiest_hour_label || "Collecting"}`;
    const health = al.system_health || {};
    document.getElementById("pres-alerts").textContent =
      `${al.open_count ?? 0} Open • ${health.overall || "Healthy"}`;
  }

  function renderHardwareDiagnostics(relaysData) {
    const modeEl = document.getElementById("hw-driver-mode");
    if (!modeEl) return;

    const drv = relaysData.driver || {};
    const isSim = Boolean(drv.is_simulation ?? (drv.mode === "simulation"));
    const isWifi = drv.mode === "esp32_wifi";

    modeEl.textContent = isSim ? "SIMULATION" : (isWifi ? "ESP32 WI-FI" : "ESP32 SERIAL");
    document.getElementById("hw-mode-badge").textContent = isSim
      ? "SIMULATION MODE — NO PHYSICAL HARDWARE"
      : (isWifi ? "HARDWARE MODE — ESP32 WI-FI (SC2P/1.0)" : "HARDWARE MODE — ESP32 SERIAL (SC2P/1.0)");
    document.getElementById("hw-conn-status").textContent =
      (drv.connected ? "Connected" : "Disconnected") + (drv.last_error ? ` — ${drv.last_error}` : "");
    document.getElementById("hw-port-baud").textContent =
      drv.baud_rate ? `${drv.port} @ ${drv.baud_rate}` : (drv.port || "VIRTUAL_RELAY_SIM");
    document.getElementById("hw-firmware").textContent =
      `FW: ${drv.firmware_version || "—"} • ${drv.protocol_version || "SC2P/1.0"} • ${drv.polarity || "ACTIVE_LOW"}`;

    const syncEl = document.getElementById("hw-sync-ok");
    syncEl.textContent = drv.last_sync_ok ? "Sync OK" : "Sync Fault";
    document.getElementById("hw-last-comm").textContent = `Last comm: ${drv.last_comm_time || "—"}`;
    document.getElementById("hw-counters").textContent = `${drv.ack_count || 0} Ack / ${drv.timeout_count || 0} TO`;
    document.getElementById("hw-err-reconn").textContent =
      `Errors: ${drv.error_count || 0} • Reconnects: ${drv.reconnect_attempts || 0}`;
    document.getElementById("hw-last-cmd").textContent = `Last CMD: ${drv.last_command || "INIT"}`;

    const tbody = document.getElementById("hw-channels-tbody");
    const lights = relaysData.lights || {};
    const rep = drv.reported_states || {};
    const swc = drv.switch_counts || {};
    if (tbody) {
      tbody.innerHTML = Object.entries(lights)
        .map(
          ([lid, info]) => `
          <tr>
            <td>CH ${info.channel} (${lid})</td>
            <td>${info.label}</td>
            <td>${info.on ? "ON" : "OFF"}</td>
            <td>${rep[lid] ? "ON" : "OFF"}</td>
            <td>${swc[lid] ?? 0}</td>
          </tr>`
        )
        .join("");
    }

    const faultBar = document.getElementById("hw-fault-bar");
    if (faultBar) {
      faultBar.classList.toggle("hidden", !isSim);
    }

    const logsEl = document.getElementById("hw-logs-list");
    if (logsEl) {
      const logs = drv.diagnostic_logs || [];
      logsEl.innerHTML = logs.length
        ? logs
            .map(
              (l) =>
                `<div class="event-row"><span class="event-time">${l.timestamp}</span><span class="event-cat">${l.level}</span><span>${l.message}</span></div>`
            )
            .join("")
        : `<span class="muted">No diagnostic logs yet.</span>`;
    }
  }

  async function refreshSerialPorts() {
    const sel = document.getElementById("wiz-port-select");
    if (!sel) return;
    try {
      const res = await apiJson("/api/hardware/ports");
      const ports = res.ports || [];
      const opts = [`<option value="VIRTUAL_RELAY_SIM">VIRTUAL_RELAY_SIM (Software Simulator)</option>`];
      ports.forEach((p) => {
        opts.push(`<option value="${p.device}">${p.device} — ${p.description}</option>`);
      });
      sel.innerHTML = opts.join("");
    } catch (_) {}
  }

  function renderAlerts(alertsData) {
    const activeEl = document.getElementById("al-active-count");
    if (!activeEl) return;

    activeEl.textContent = alertsData.active_count ?? 0;
    document.getElementById("al-open-count").textContent = `${alertsData.open_count ?? 0} total open (active + ack)`;
    document.getElementById("al-sev-counts").textContent =
      `${alertsData.critical_count ?? 0} Crit / ${alertsData.warning_count ?? 0} Warn`;
    document.getElementById("al-overcrowd-flag").textContent =
      alertsData.overcrowded ? "Overcrowding advisory active" : "Capacity: Normal";

    const health = alertsData.system_health || {};
    const hOverall = document.getElementById("al-health-overall");
    hOverall.textContent = health.overall || "Healthy";
    hOverall.className =
      "kpi-value " + (health.overall === "Critical" ? "" : health.overall === "Degraded" ? "" : "accent-emerald");
    document.getElementById("al-health-detail").textContent =
      `Cam: ${health.camera_status || "unknown"} • AI: ${health.detector_status || "ready"}`;
    document.getElementById("al-relay-health").textContent =
      health.relay_mode === "simulation" ? "Simulation OK" : (health.relay_healthy ? "ESP32 Connected" : "ESP32 Disconnected");
    document.getElementById("al-relay-note").textContent = health.simulation_note || "";

    const listEl = document.getElementById("alerts-timeline");
    const items = alertsData.alerts || [];
    if (items.length === 0) {
      listEl.innerHTML = `<p class="muted">No advisory alerts recorded.</p>`;
      return;
    }
    listEl.innerHTML = items
      .map(
        (a) => `
        <div class="alert-item sev-${a.severity} st-${a.status}">
          <div class="alert-head">
            <strong>${a.id} • [${a.severity}] ${String(a.category || "").toUpperCase()}</strong>
            <span class="badge">${a.status} • ${a.timestamp}${a.occurrences > 1 ? ` (×${a.occurrences})` : ""}</span>
          </div>
          <div>${a.description}</div>
          ${
            a.status !== "Resolved"
              ? `<div class="alert-actions">
                  ${a.status === "Active" ? `<button class="btn btn-sm btn-outline" data-ack="${a.id}">Acknowledge</button>` : ""}
                  <button class="btn btn-sm btn-success" data-resolve="${a.id}">Resolve</button>
                </div>`
              : `<div class="muted" style="margin-top:4px;font-size:0.75rem;">Resolved at ${a.resolved_at || ""}</div>`
          }
        </div>`
      )
      .join("");

    listEl.querySelectorAll("[data-ack]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await apiJson(`/api/alerts/${btn.dataset.ack}/acknowledge`, "POST");
          renderStatus(res.status);
          showToast(`Acknowledged ${btn.dataset.ack}`);
        } catch (e) { showToast(e.message); }
      });
    });

    listEl.querySelectorAll("[data-resolve]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await apiJson(`/api/alerts/${btn.dataset.resolve}/resolve`, "POST");
          renderStatus(res.status);
          showToast(`Resolved ${btn.dataset.resolve}`);
        } catch (e) { showToast(e.message); }
      });
    });
  }

  function renderInsights(insights, energy) {
    const obs = insights.historical_observations || {};
    const preds = insights.predictions || {};
    const sym = (energy && energy.currency_symbol) || "₹";

    const domEl = document.getElementById("ins-dominant-zone");
    if (!domEl) return;

    domEl.textContent = obs.dominant_zone || "No occupancy recorded yet";
    document.getElementById("ins-zone-split").textContent =
      `Front: ${obs.front_occupied_seconds || 0}s • Back: ${obs.back_occupied_seconds || 0}s`;
    document.getElementById("ins-avg-duration").textContent = obs.average_occupancy_duration_human || "0s";
    document.getElementById("ins-sessions").textContent = `${obs.sessions_count || 0} sessions observed`;
    document.getElementById("ins-busy-period").textContent = preds.busiest_hour_label || "Insufficient data";
    document.getElementById("ins-unnecessary-time").textContent = obs.unnecessary_light_duration_human || "0s";
    document.getElementById("ins-potential-savings").textContent =
      `Est. Saveable: ${(preds.estimated_potential_savings_kwh || 0).toFixed(4)} kWh (${sym}${(preds.estimated_potential_savings_cost || 0).toFixed(2)})`;

    const badge = document.getElementById("insights-mode-badge");
    if (badge) {
      badge.textContent = insights.predictive_enabled
        ? "ESTIMATED — SOFTWARE HISTORY ONLY"
        : "PREDICTIVE INSIGHTS DISABLED";
    }

    // Hourly occupancy chart (24 bars)
    const hrEl = document.getElementById("chart-hourly-occupancy");
    const hrSeries = obs.hourly_trends || [];
    if (hrEl && hrSeries.length > 0) {
      const maxPct = Math.max(10, ...hrSeries.map((h) => h.occupancy_rate_pct || 0));
      hrEl.innerHTML = hrSeries
        .map((h) => {
          const pct = Math.max(2, Math.round(((h.occupancy_rate_pct || 0) / maxPct) * 100));
          const lbl = h.hour % 3 === 0 ? String(h.hour).padStart(2, "0") : "";
          return `<div class="bar-col" title="${h.label}: ${h.occupancy_rate_pct}% occupied (${h.occupied_seconds}s)">
            <div class="bar-fill" style="height:${pct}%"></div>
            <span class="bar-lbl">${lbl}</span>
          </div>`;
        })
        .join("");
    }

    // Weekly energy chart (7 bars)
    const wkEl = document.getElementById("chart-weekly-energy");
    if (wkEl && energy && Array.isArray(energy.weekly_series)) {
      document.getElementById("ins-weekly-total").textContent =
        `7-day Est: ${(energy.weekly_kwh || 0).toFixed(4)} kWh (${sym}${(energy.weekly_cost || 0).toFixed(2)})`;
      const maxKwh = Math.max(0.0001, ...energy.weekly_series.map((d) => d.kwh || 0));
      wkEl.innerHTML = energy.weekly_series
        .map((d) => {
          const pct = Math.max(3, Math.round(((d.kwh || 0) / maxKwh) * 100));
          const shortDate = String(d.date).slice(5);
          return `<div class="bar-col" title="${d.date}: ${d.kwh.toFixed(5)} kWh (${sym}${d.cost.toFixed(2)})">
            <div class="bar-fill energy-bar" style="height:${pct}%"></div>
            <span class="bar-lbl">${shortDate}</span>
          </div>`;
        })
        .join("");
    }

    // Mode comparison
    if (energy && energy.mode_comparison) {
      const mc = energy.mode_comparison;
      document.getElementById("cmp-auto-kwh").textContent = `${mc.auto_kwh.toFixed(4)} kWh (${sym}${mc.auto_cost.toFixed(2)})`;
      document.getElementById("cmp-manual-kwh").textContent = `${mc.manual_kwh.toFixed(4)} kWh (${sym}${mc.manual_cost.toFixed(2)})`;
      document.getElementById("cmp-baseline-kwh").textContent =
        `${(energy.estimated_saved_kwh || 0).toFixed(4)} kWh (${(energy.estimated_savings_pct || 0).toFixed(1)}%)`;
    }

    // Recommendations
    const recEl = document.getElementById("insights-recommendations");
    if (recEl) {
      const recs = preds.recommendations || [];
      recEl.innerHTML = recs
        .map(
          (r) => `<div class="rec-item ${r.type || ""}">
            <strong>${r.title}</strong>
            <span class="muted">${r.detail}</span>
          </div>`
        )
        .join("");
    }
  }

  function renderEnergy(energy) {
    const sym = energy.currency_symbol || "₹";
    document.getElementById("energy-active-watts").textContent = `${energy.active_watts} W`;
    document.getElementById("energy-daily-kwh").textContent = `${energy.daily_kwh.toFixed(4)} kWh`;
    document.getElementById("energy-daily-cost").textContent = `Est. Cost: ${sym}${energy.daily_cost.toFixed(2)}`;
    const wkKwhEl = document.getElementById("energy-weekly-kwh");
    if (wkKwhEl) wkKwhEl.textContent = `${(energy.weekly_kwh || 0).toFixed(4)} kWh`;
    const wkCostEl = document.getElementById("energy-weekly-cost");
    if (wkCostEl) wkCostEl.textContent = `Est. Cost: ${sym}${(energy.weekly_cost || 0).toFixed(2)}`;
    document.getElementById("energy-total-kwh").textContent = `${energy.total_kwh.toFixed(4)} kWh`;
    document.getElementById("energy-total-cost").textContent = `Est. Cost: ${sym}${energy.total_cost.toFixed(2)}`;
    document.getElementById("energy-savings-pct").textContent = `${energy.estimated_savings_pct.toFixed(1)}%`;
    document.getElementById("energy-savings-kwh").textContent = `Est. Saved: ${energy.estimated_saved_kwh.toFixed(4)} kWh`;

    const tbody = document.getElementById("energy-table-body");
    if (!tbody) return;
    const perLight = energy.per_light || {};
    tbody.innerHTML = Object.entries(perLight)
      .map(
        ([lid, info]) => `
        <tr>
          <td>${info.label}</td>
          <td>${info.currently_on ? "ON" : "OFF"}</td>
          <td>${info.daily_duration_human}</td>
          <td>${info.total_duration_human}</td>
          <td>${info.total_kwh.toFixed(5)} kWh</td>
          <td>${sym}${info.total_cost.toFixed(4)}</td>
        </tr>`
      )
      .join("");
  }

  function populateSettings(cfg) {
    document.getElementById("cfg-source-mode").value = cfg.camera.source_mode;
    document.getElementById("cfg-ip-host").value = cfg.camera.ip_host;
    document.getElementById("cfg-ip-port").value = cfg.camera.ip_port;
    document.getElementById("cfg-custom-url").value = cfg.camera.custom_url || "";
    document.getElementById("cfg-video-path").value = cfg.camera.video_path || "";
    document.getElementById("cfg-frame-width").value = cfg.camera.frame_width ?? 640;
    document.getElementById("cfg-frame-height").value = cfg.camera.frame_height ?? 480;
    document.getElementById("cfg-target-fps").value = cfg.camera.target_fps ?? 30;
    document.getElementById("cfg-max-age-ms").value = cfg.camera.max_frame_age_ms ?? 500;
    document.getElementById("cfg-flip").checked = Boolean(cfg.camera.flip_horizontal);

    document.getElementById("cfg-conf").value = cfg.detection.conf_threshold;
    document.getElementById("cfg-iou").value = cfg.detection.iou_threshold;
    document.getElementById("cfg-confirm").value = cfg.detection.confirm_frames;
    document.getElementById("cfg-missed").value = cfg.detection.max_missed_frames;
    document.getElementById("cfg-dup-iou").value = cfg.detection.duplicate_iou_threshold ?? 0.65;
    document.getElementById("cfg-box-smooth").value = cfg.detection.box_smoothing ?? 0.55;
    document.getElementById("cfg-max-det").value = cfg.detection.max_det ?? 100;
    document.getElementById("cfg-zone-tol").value = cfg.detection.zone_boundary_tolerance ?? 0.03;
    document.getElementById("cfg-zone-confirm").value = cfg.detection.zone_confirm_frames ?? 1;
    if (document.getElementById("cfg-imgsz")) {
      document.getElementById("cfg-imgsz").value = String(cfg.detection.imgsz ?? 384);
    }
    document.getElementById("cfg-show-overlays").checked = cfg.detection.show_overlays !== false;
    if (document.getElementById("cfg-low-light")) {
      document.getElementById("cfg-low-light").checked = cfg.detection.low_light_enhancement !== false;
    }
    document.getElementById("cfg-midas").checked = Boolean(cfg.detection.enable_midas_depth);

    document.getElementById("cfg-on-delay").value = cfg.automation.on_delay_sec;
    document.getElementById("cfg-off-delay").value = cfg.automation.off_delay_sec;
    document.getElementById("cfg-confirm-samples").value = cfg.automation.occupancy_confirm_samples ?? 2;
    document.getElementById("cfg-predictive").checked = cfg.automation.predictive_enabled !== false;
    document.getElementById("cfg-watts").value = cfg.energy.bulb_watts;
    document.getElementById("cfg-tariff").value = cfg.energy.rate_per_kwh;
    document.getElementById("cfg-baseline-bulbs").value = cfg.energy.baseline_lights_count ?? 4;

    document.getElementById("cfg-hw-mode").value = cfg.hardware.mode;
    document.getElementById("cfg-serial-port").value = cfg.hardware.serial_port;
    if (document.getElementById("cfg-wifi-host")) {
      document.getElementById("cfg-wifi-host").value = cfg.hardware.wifi_host || "smartclassroom.local";
    }
    if (document.getElementById("cfg-wifi-port")) {
      document.getElementById("cfg-wifi-port").value = cfg.hardware.wifi_port ?? 80;
    }
    if (document.getElementById("wiz-wifi-host") && cfg.hardware.wifi_host) {
      document.getElementById("wiz-wifi-host").value = cfg.hardware.wifi_host;
    }
    if (document.getElementById("wiz-wifi-port") && cfg.hardware.wifi_port) {
      document.getElementById("wiz-wifi-port").value = cfg.hardware.wifi_port;
    }

    if (cfg.security && document.getElementById("sec-max-occ")) {
      document.getElementById("sec-alerts-enabled").checked = cfg.security.alerts_enabled !== false;
      document.getElementById("sec-max-occ").value = cfg.security.max_occupancy ?? 30;
      document.getElementById("sec-overcrowd-sec").value = cfg.security.overcrowding_duration_sec ?? 5;
      document.getElementById("sec-op-hours-enabled").checked = cfg.security.operating_hours_enabled !== false;
      document.getElementById("sec-op-start").value = cfg.security.operating_start_hour ?? 8;
      document.getElementById("sec-op-end").value = cfg.security.operating_end_hour ?? 18;
      document.getElementById("sec-expect-empty").checked = Boolean(cfg.security.expect_empty_mode);
      document.getElementById("sec-empty-lights-sec").value = cfg.security.empty_lights_alert_sec ?? 15;
    }
  }

  function wireControls() {
    document.getElementById("btn-mode-auto").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/mode", "POST", { mode: "AUTO" });
        renderStatus(res.status);
        showToast("Switched to AUTO mode");
      } catch (e) { showToast(e.message); }
    });

    document.getElementById("btn-mode-manual").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/mode", "POST", { mode: "MANUAL" });
        renderStatus(res.status);
        showToast("Switched to MANUAL mode");
      } catch (e) { showToast(e.message); }
    });

    const delayOnInput = document.getElementById("delay-on-input");
    const delayOffInput = document.getElementById("delay-off-input");
    if (delayOnInput) delayOnInput.addEventListener("input", () => { delayOnInput.dataset.dirty = "1"; });
    if (delayOffInput) delayOffInput.addEventListener("input", () => { delayOffInput.dataset.dirty = "1"; });

    async function applyDelaySettings(onSec, offSec, samples, confirmFrames) {
      try {
        const res = await apiJson("/api/settings", "POST", {
          automation: {
            on_delay_sec: Number(onSec),
            off_delay_sec: Number(offSec),
            occupancy_confirm_samples: Number(samples),
          },
          detection: {
            confirm_frames: Number(confirmFrames),
          },
        });
        if (delayOnInput) delete delayOnInput.dataset.dirty;
        if (delayOffInput) delete delayOffInput.dataset.dirty;
        state.settingsLoaded = false;
        renderStatus(res.status);
        showToast(`Delay updated: ON ${onSec}s / OFF ${offSec}s`);
      } catch (e) { showToast(e.message); }
    }

    document.querySelectorAll(".delay-preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyDelaySettings(btn.dataset.on, btn.dataset.off, btn.dataset.samples || 1, btn.dataset.confirm || 1);
      });
    });

    const btnApplyDelay = document.getElementById("btn-apply-delay");
    if (btnApplyDelay) {
      btnApplyDelay.addEventListener("click", () => {
        const onSec = Number((delayOnInput && delayOnInput.value) || 0);
        const offSec = Number((delayOffInput && delayOffInput.value) || 0);
        const samples = onSec === 0 && offSec === 0 ? 1 : 2;
        applyDelaySettings(onSec, offSec, samples, samples);
      });
    }

    document.getElementById("btn-master-on").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/lights/master", "POST", { state: true });
        renderStatus(res.status);
        showToast("All lights turned ON (MANUAL)");
      } catch (e) { showToast(e.message); }
    });

    document.getElementById("btn-master-off").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/lights/master", "POST", { state: false });
        renderStatus(res.status);
        showToast("All lights turned OFF (MANUAL)");
      } catch (e) { showToast(e.message); }
    });

    document.querySelectorAll("[data-group]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const zone = btn.dataset.group;
        const val = btn.dataset.state === "true";
        try {
          const res = await apiJson(`/api/lights/group/${zone}`, "POST", { state: val });
          renderStatus(res.status);
          showToast(`${zone} group turned ${val ? "ON" : "OFF"}`);
        } catch (e) { showToast(e.message); }
      });
    });

    document.querySelectorAll(".toggle-btn, .vc-bulb, .vc-scene-bulb").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const lid = btn.dataset.light;
        try {
          const res = await apiJson(`/api/lights/${lid}`, "POST", { state: "toggle" });
          renderStatus(res.status);
        } catch (e) { showToast(e.message); }
      });
    });

    const ovBtn = document.getElementById("btn-toggle-overlays");
    if (ovBtn) {
      ovBtn.addEventListener("click", async () => {
        const cur = !(state.latestStatus && state.latestStatus.system && state.latestStatus.system.show_overlays === false);
        try {
          const res = await apiJson("/api/settings", "POST", { detection: { show_overlays: !cur } });
          renderStatus(res.status);
          showToast(`Tracking & zone overlays ${!cur ? "shown" : "hidden"}`);
        } catch (e) { showToast(e.message); }
      });
    }

    const testBtn = document.getElementById("btn-testing-mode");
    if (testBtn) {
      testBtn.addEventListener("click", async () => {
        const cur = Boolean(state.latestStatus && state.latestStatus.system && state.latestStatus.system.testing_scenario_active);
        try {
          const res = await apiJson("/api/testing/mode", "POST", { enabled: !cur });
          renderStatus(res.status);
          showToast(`Hardware-Free Testing Scenario ${!cur ? "enabled" : "disabled"}`);
        } catch (e) { showToast(e.message); }
      });
    }

    document.querySelectorAll(".hw-case-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const caseName = btn.dataset.case;
        try {
          const res = await apiJson("/api/testing/case", "POST", { case: caseName });
          renderStatus(res.status);
          showToast(`Hardware-Free Test: ${caseName.replace("_", " ").toUpperCase()}`);
        } catch (e) { showToast(e.message); }
      });
    });

    // Presentation Mode controls
    const sendPres = async (payload) => {
      try {
        const res = await apiJson("/api/presentation/control", "POST", payload);
        renderStatus(res.status);
      } catch (e) { showToast(e.message); }
    };
    const pStart = document.getElementById("pres-start");
    if (pStart) {
      pStart.addEventListener("click", () => sendPres({ action: "start" }));
      document.getElementById("pres-pause").addEventListener("click", () => sendPres({ action: "pause" }));
      document.getElementById("pres-resume").addEventListener("click", () => sendPres({ action: "resume" }));
      document.getElementById("pres-reset").addEventListener("click", () => sendPres({ action: "reset" }));
      document.getElementById("pres-stop").addEventListener("click", () => sendPres({ action: "stop" }));
      document.querySelectorAll(".pres-stage-btn").forEach((btn) => {
        btn.addEventListener("click", () => sendPres({ action: "stage", stage: Number(btn.dataset.stage) }));
      });
    }

    const clrResolvedBtn = document.getElementById("btn-clear-resolved-alerts");
    if (clrResolvedBtn) {
      clrResolvedBtn.addEventListener("click", async () => {
        try {
          const res = await apiJson("/api/alerts/clear_resolved", "POST");
          renderStatus(res.status);
          showToast(`Cleared ${res.removed || 0} resolved alert(s)`);
        } catch (e) { showToast(e.message); }
      });
    }

    // Camera quick switcher (Phone IP Webcam vs Laptop Camera)
    const camBtnPhone = document.getElementById("cam-btn-phone");
    const camBtnLaptop = document.getElementById("cam-btn-laptop");
    const camBtnApplyPhone = document.getElementById("cam-btn-apply-phone");
    const camQuickIp = document.getElementById("cam-quick-ip");
    const camQuickPort = document.getElementById("cam-quick-port");

    if (camQuickIp) camQuickIp.addEventListener("input", () => { camQuickIp.dataset.dirty = "1"; });
    if (camQuickPort) camQuickPort.addEventListener("input", () => { camQuickPort.dataset.dirty = "1"; });

    async function switchToPhoneCamera() {
      const ip_host = (camQuickIp && camQuickIp.value.trim()) || "10.127.221.128";
      const ip_port = Number((camQuickPort && camQuickPort.value) || 8080);
      try {
        const res = await apiJson("/api/camera/source", "POST", {
          source_mode: "ip_webcam",
          ip_host,
          ip_port,
        });
        if (camQuickIp) delete camQuickIp.dataset.dirty;
        if (camQuickPort) delete camQuickPort.dataset.dirty;
        state.settingsLoaded = false;
        renderStatus(res.status);
        showToast(`Phone camera selected (${ip_host}:${ip_port})`);
      } catch (e) { showToast(e.message); }
    }

    if (camBtnPhone) camBtnPhone.addEventListener("click", switchToPhoneCamera);
    if (camBtnApplyPhone) camBtnApplyPhone.addEventListener("click", switchToPhoneCamera);
    if (camBtnLaptop) {
      camBtnLaptop.addEventListener("click", async () => {
        try {
          const res = await apiJson("/api/camera/source", "POST", {
            source_mode: "local",
            local_index: 0,
          });
          state.settingsLoaded = false;
          renderStatus(res.status);
          showToast("Switched to Laptop Camera (local:0)");
        } catch (e) { showToast(e.message); }
      });
    }

    // Hardware fault simulation & Safe Connection Wizard
    document.querySelectorAll("#hw-fault-bar [data-fault]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await apiJson("/api/hardware/simulation/fault", "POST", { fault_mode: btn.dataset.fault });
          renderStatus(res.status);
          showToast(`Simulated protocol mode: ${btn.dataset.fault}`);
        } catch (e) { showToast(e.message); }
      });
    });

    const scanBtn = document.getElementById("wiz-scan-ports");
    if (scanBtn) {
      scanBtn.addEventListener("click", () => {
        refreshSerialPorts();
        showToast("Scanned serial ports");
      });
      refreshSerialPorts();
    }

    const wizConnMode = document.getElementById("wiz-conn-mode");
    const wizWifiRow = document.getElementById("wiz-wifi-row");
    const wizSerialRow = document.getElementById("wiz-serial-row");
    const wizBaudWrap = document.getElementById("wiz-baud-wrap");
    const wizProbe = document.getElementById("wiz-probe-btn");
    const wizAct = document.getElementById("wiz-activate-btn");
    const wizSim = document.getElementById("wiz-sim-btn");
    const wizBox = document.getElementById("wiz-result-box");
    const wiringChk = document.getElementById("wiz-confirm-wiring");
    let lastVerifiedKey = null;

    const getWizardMode = () => (wizConnMode ? wizConnMode.value : "esp32_serial");

    const getWizardPort = () => {
      const custom = (document.getElementById("wiz-port-custom").value || "").trim();
      const sel = document.getElementById("wiz-port-select").value;
      return custom || sel || "VIRTUAL_RELAY_SIM";
    };

    const getWizardTargetKey = () => {
      const m = getWizardMode();
      if (m === "esp32_wifi") {
        const h = (document.getElementById("wiz-wifi-host").value || "").trim();
        const p = Number(document.getElementById("wiz-wifi-port").value || 80);
        return `esp32_wifi:${h}:${p}`;
      }
      if (m === "simulation") return "simulation";
      return `esp32_serial:${getWizardPort()}`;
    };

    const syncWizardModeFields = () => {
      const m = getWizardMode();
      if (wizWifiRow) wizWifiRow.style.display = m === "esp32_wifi" ? "flex" : "none";
      if (wizSerialRow) wizSerialRow.style.display = m === "esp32_serial" ? "flex" : "none";
      if (wizBaudWrap) wizBaudWrap.style.display = m === "esp32_serial" ? "block" : "none";
      syncActivateButton();
    };

    const syncActivateButton = () => {
      if (!wizAct || !wiringChk) return;
      const m = getWizardMode();
      const key = getWizardTargetKey();
      const canActivate = Boolean(
        wiringChk.checked &&
        m !== "simulation" &&
        key !== "esp32_serial:VIRTUAL_RELAY_SIM" &&
        lastVerifiedKey === key
      );
      wizAct.disabled = !canActivate;
    };

    if (wizConnMode) {
      wizConnMode.addEventListener("change", () => {
        lastVerifiedKey = null;
        syncWizardModeFields();
      });
      syncWizardModeFields();
    }

    if (wizProbe) {
      wizProbe.addEventListener("click", async () => {
        const mode = getWizardMode();
        const port = getWizardPort();
        const baud_rate = Number(document.getElementById("wiz-baud").value || 115200);
        const wifi_host = (document.getElementById("wiz-wifi-host").value || "").trim();
        const wifi_port = Number(document.getElementById("wiz-wifi-port").value || 80);
        const polarity = document.getElementById("wiz-polarity").value;
        lastVerifiedKey = null;
        wizAct.disabled = true;
        const targetLabel = mode === "esp32_wifi" ? `${wifi_host}:${wifi_port}` : `${port} @ ${baud_rate}`;
        wizBox.textContent = `Running read-only HELLO + STATUS handshake on ${targetLabel}...`;
        try {
          const resp = await fetch("/api/hardware/wizard/probe", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode, port, baud_rate, wifi_host, wifi_port, polarity }),
          });
          const data = await resp.json();
          if (resp.ok && data.verified) {
            wizBox.textContent =
              `Handshake Verified (${data.is_simulation ? "SIMULATION" : (data.mode === "esp32_wifi" ? "ESP32 WI-FI" : "ESP32 SERIAL")}): ` +
              `Device=${data.device_name}, FW=${data.firmware_version}, Protocol=${data.protocol_version}, ` +
              `Polarity=${data.reported_polarity} (Match=${data.polarity_match}), Safe All-OFF=${data.safe_all_off}.`;
            if (!data.is_simulation) {
              lastVerifiedKey = getWizardTargetKey();
            }
            syncActivateButton();
          } else {
            wizBox.textContent = `Probe failed: ${data.error || "Unknown error"}`;
          }
        } catch (e) {
          wizBox.textContent = `Probe error: ${e.message}`;
        }
      });
    }

    if (wiringChk && wizAct) {
      wiringChk.addEventListener("change", syncActivateButton);
    }

    if (wizAct) {
      wizAct.addEventListener("click", async () => {
        const mode = getWizardMode();
        const port = getWizardPort();
        const baud_rate = Number(document.getElementById("wiz-baud").value || 115200);
        const wifi_host = (document.getElementById("wiz-wifi-host").value || "").trim();
        const wifi_port = Number(document.getElementById("wiz-wifi-port").value || 80);
        const polarity = document.getElementById("wiz-polarity").value;
        try {
          const res = await apiJson("/api/hardware/wizard/activate", "POST", {
            mode,
            port,
            baud_rate,
            wifi_host,
            wifi_port,
            polarity,
          });
          renderStatus(res.status);
          showToast(mode === "esp32_wifi" ? `Activated ESP32 Wi-Fi (${wifi_host}:${wifi_port})` : `Activated ESP32 serial mode on ${port}`);
        } catch (e) {
          wizBox.textContent = e.message;
          showToast(e.message);
        }
      });
    }

    if (wizSim) {
      wizSim.addEventListener("click", async () => {
        try {
          const res = await apiJson("/api/hardware/wizard/activate", "POST", { mode: "simulation" });
          renderStatus(res.status);
          wizAct.disabled = true;
          wizBox.textContent = "Switched back to VIRTUAL_RELAY_SIM software simulation mode.";
          showToast("Active mode: VIRTUAL_RELAY_SIM");
        } catch (e) { showToast(e.message); }
      });
    }

    const secForm = document.getElementById("security-form");
    if (secForm) {
      secForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const patch = {
          security: {
            alerts_enabled: document.getElementById("sec-alerts-enabled").checked,
            max_occupancy: Number(document.getElementById("sec-max-occ").value),
            overcrowding_duration_sec: Number(document.getElementById("sec-overcrowd-sec").value),
            operating_hours_enabled: document.getElementById("sec-op-hours-enabled").checked,
            operating_start_hour: Number(document.getElementById("sec-op-start").value),
            operating_end_hour: Number(document.getElementById("sec-op-end").value),
            expect_empty_mode: document.getElementById("sec-expect-empty").checked,
            empty_lights_alert_sec: Number(document.getElementById("sec-empty-lights-sec").value),
          },
        };
        try {
          const res = await apiJson("/api/settings", "POST", patch);
          renderStatus(res.status);
          document.getElementById("sec-feedback").textContent = "Security & operating-hour rules saved.";
          showToast("Security rules updated");
        } catch (err) {
          document.getElementById("sec-feedback").textContent = err.message;
          showToast(err.message);
        }
      });
    }

    document.getElementById("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const patch = {
        camera: {
          source_mode: document.getElementById("cfg-source-mode").value,
          ip_host: document.getElementById("cfg-ip-host").value.trim(),
          ip_port: Number(document.getElementById("cfg-ip-port").value),
          custom_url: document.getElementById("cfg-custom-url").value.trim(),
          video_path: document.getElementById("cfg-video-path").value.trim(),
          frame_width: Number(document.getElementById("cfg-frame-width").value || 640),
          frame_height: Number(document.getElementById("cfg-frame-height").value || 480),
          target_fps: Number(document.getElementById("cfg-target-fps").value ?? 30),
          max_frame_age_ms: Number(document.getElementById("cfg-max-age-ms").value || 500),
          flip_horizontal: document.getElementById("cfg-flip").checked,
        },
        detection: {
          conf_threshold: Number(document.getElementById("cfg-conf").value),
          iou_threshold: Number(document.getElementById("cfg-iou").value),
          confirm_frames: Number(document.getElementById("cfg-confirm").value),
          max_missed_frames: Number(document.getElementById("cfg-missed").value),
          duplicate_iou_threshold: Number(document.getElementById("cfg-dup-iou").value),
          box_smoothing: Number(document.getElementById("cfg-box-smooth").value),
          max_det: Number(document.getElementById("cfg-max-det").value),
          zone_boundary_tolerance: Number(document.getElementById("cfg-zone-tol").value),
          zone_confirm_frames: Number(document.getElementById("cfg-zone-confirm").value),
          imgsz: Number((document.getElementById("cfg-imgsz") && document.getElementById("cfg-imgsz").value) || 384),
          show_overlays: document.getElementById("cfg-show-overlays").checked,
          low_light_enhancement: document.getElementById("cfg-low-light") ? document.getElementById("cfg-low-light").checked : true,
          enable_midas_depth: document.getElementById("cfg-midas").checked,
        },
        automation: {
          on_delay_sec: Number(document.getElementById("cfg-on-delay").value),
          off_delay_sec: Number(document.getElementById("cfg-off-delay").value),
          occupancy_confirm_samples: Number(document.getElementById("cfg-confirm-samples").value),
          predictive_enabled: document.getElementById("cfg-predictive").checked,
        },
        energy: {
          bulb_watts: Number(document.getElementById("cfg-watts").value),
          rate_per_kwh: Number(document.getElementById("cfg-tariff").value),
          baseline_lights_count: Number(document.getElementById("cfg-baseline-bulbs").value),
        },
        hardware: {
          mode: document.getElementById("cfg-hw-mode").value,
          serial_port: document.getElementById("cfg-serial-port").value.trim() || "COM5",
          wifi_host: (document.getElementById("cfg-wifi-host") && document.getElementById("cfg-wifi-host").value.trim()) || "smartclassroom.local",
          wifi_port: Number((document.getElementById("cfg-wifi-port") && document.getElementById("cfg-wifi-port").value) || 80),
        },
      };
      try {
        const res = await apiJson("/api/settings", "POST", patch);
        renderStatus(res.status);
        document.getElementById("settings-feedback").textContent = "Settings saved and applied.";
        showToast("Settings saved");
      } catch (err) {
        document.getElementById("settings-feedback").textContent = err.message;
        showToast(err.message);
      }
    });
  }

  async function pollStatus() {
    try {
      const data = await apiJson("/api/status");
      renderStatus(data);
    } catch (_) {
      // Ignore transient network errors while polling
    }
  }

  window.SmartClassroomUI = { apiJson, renderStatus, showToast, getState: () => state.latestStatus };

  setupTabs();
  wireControls();
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      const feedImg = document.getElementById("live-feed");
      if (feedImg) feedImg.src = `/video_feed?t=${Date.now()}`;
    }
  });
  async function pollLoop() {
    await pollStatus();
    setTimeout(pollLoop, 300);
  }
  pollLoop();
})();
