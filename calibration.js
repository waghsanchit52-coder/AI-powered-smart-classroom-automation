(() => {
  const canvas = document.getElementById("calibration-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");

  const ZONES_ORDER = ["back_left", "back_right", "front_left", "front_right"];
  const ZONE_STYLE = {
    front_left: { label: "FRONT LEFT (F1)", stroke: "#38bdf8", fill: "rgba(56, 189, 248, 0.22)" },
    front_right: { label: "FRONT RIGHT (F2)", stroke: "#0ea5e9", fill: "rgba(14, 165, 233, 0.20)" },
    back_left: { label: "BACK LEFT (B1)", stroke: "#a855f7", fill: "rgba(168, 85, 247, 0.22)" },
    back_right: { label: "BACK RIGHT (B2)", stroke: "#d946ef", fill: "rgba(217, 70, 239, 0.20)" },
  };

  const cal = {
    activeZone: "front_left",
    zones: { front_left: [], front_right: [], back_left: [], back_right: [] },
    tracks: [],
    dragIndex: -1,
    dragZone: null,
    bgImage: new Image(),
    bgLoaded: false,
    activeTab: false,
    refreshTimer: null,
  };

  function setFeedback(msg) {
    const el = document.getElementById("cal-feedback");
    if (el) el.textContent = msg;
  }

  function updateActiveLabel() {
    const style = ZONE_STYLE[cal.activeZone] || { label: cal.activeZone.toUpperCase() };
    const pts = cal.zones[cal.activeZone] || [];
    const el = document.getElementById("cal-active-label");
    if (el) el.textContent = `Editing: ${style.label} (${pts.length} points)`;
    ZONES_ORDER.forEach((zk) => {
      const btn = document.getElementById(`cal-select-${zk}`);
      if (btn) btn.classList.toggle("active-mode", cal.activeZone === zk);
    });
  }

  function refreshSnapshot() {
    const img = new Image();
    img.onload = () => {
      cal.bgImage = img;
      cal.bgLoaded = true;
      draw();
    };
    img.src = `/api/snapshot.jpg?raw=1&t=${Date.now()}`;
  }

  async function loadZones() {
    try {
      const res = await window.SmartClassroomUI.apiJson("/api/zones");
      const z = res.zones || {};
      cal.zones = {
        front_left: Array.isArray(z.front_left) ? z.front_left : [],
        front_right: Array.isArray(z.front_right) ? z.front_right : [],
        back_left: Array.isArray(z.back_left) ? z.back_left : [],
        back_right: Array.isArray(z.back_right) ? z.back_right : [],
      };
      updateActiveLabel();
      draw();
    } catch (e) {
      setFeedback(e.message);
    }
  }

  function toPixel(pt) {
    return [pt[0] * canvas.width, pt[1] * canvas.height];
  }

  function toNorm(x, y) {
    return [
      Number(Math.min(1, Math.max(0, x / canvas.width)).toFixed(4)),
      Number(Math.min(1, Math.max(0, y / canvas.height)).toFixed(4)),
    ];
  }

  function drawZone(name) {
    const pts = cal.zones[name] || [];
    if (pts.length === 0) return;
    const style = ZONE_STYLE[name];

    ctx.save();
    ctx.beginPath();
    pts.forEach((p, idx) => {
      const [px, py] = toPixel(p);
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    if (pts.length >= 3) {
      ctx.closePath();
      ctx.fillStyle = style.fill;
      ctx.fill();
    }
    ctx.lineWidth = cal.activeZone === name ? 3 : 2;
    ctx.strokeStyle = style.stroke;
    ctx.stroke();

    // Zone title near first vertex
    const [lx, ly] = toPixel(pts[0]);
    ctx.fillStyle = style.stroke;
    ctx.font = "bold 11px sans-serif";
    ctx.fillText(style.label, Math.min(canvas.width - 120, lx + 8), Math.max(18, ly + 16));

    pts.forEach((p, idx) => {
      const [px, py] = toPixel(p);
      ctx.beginPath();
      ctx.arc(px, py, cal.activeZone === name ? 6 : 4, 0, Math.PI * 2);
      ctx.fillStyle = style.stroke;
      ctx.fill();
      ctx.strokeStyle = "#0b1120";
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.fillStyle = "#e2e8f0";
      ctx.font = "11px sans-serif";
      ctx.fillText(String(idx + 1), px + 8, py - 4);
    });
    ctx.restore();
  }

  function drawTracksPreview() {
    (cal.tracks || []).forEach((t) => {
      if (!t.bottom_center_norm) return;
      const [bx, by] = toPixel(t.bottom_center_norm);
      const q = t.quadrant || t.zone || "unassigned";
      const color = (ZONE_STYLE[q] && ZONE_STYLE[q].stroke) || "#94a3b8";
      ctx.save();
      ctx.beginPath();
      ctx.arc(bx, by, 7, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = "#0b1120";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.font = "bold 12px sans-serif";
      ctx.fillText(`ID ${t.track_id} (${String(q).toUpperCase()})`, bx + 10, by + 4);
      ctx.restore();
    });
  }

  function draw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (cal.bgLoaded) {
      ctx.drawImage(cal.bgImage, 0, 0, canvas.width, canvas.height);
    } else {
      ctx.fillStyle = "#0b1120";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    }
    ZONES_ORDER.forEach((zk) => drawZone(zk));
    drawTracksPreview();
  }

  function canvasCoords(evt) {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    return [(evt.clientX - rect.left) * scaleX, (evt.clientY - rect.top) * scaleY];
  }

  function findHitVertex(x, y) {
    const pts = cal.zones[cal.activeZone] || [];
    for (let i = 0; i < pts.length; i++) {
      const [px, py] = toPixel(pts[i]);
      if (Math.hypot(x - px, y - py) <= 11) {
        return i;
      }
    }
    return -1;
  }

  canvas.addEventListener("mousedown", (evt) => {
    const [x, y] = canvasCoords(evt);
    const hit = findHitVertex(x, y);
    if (evt.button === 2 && hit >= 0) {
      cal.zones[cal.activeZone].splice(hit, 1);
      updateActiveLabel();
      draw();
      return;
    }
    if (hit >= 0) {
      cal.dragIndex = hit;
      cal.dragZone = cal.activeZone;
      return;
    }
    cal.zones[cal.activeZone].push(toNorm(x, y));
    updateActiveLabel();
    draw();
    setFeedback(`Added point to ${cal.activeZone} zone.`);
  });

  canvas.addEventListener("contextmenu", (evt) => evt.preventDefault());

  canvas.addEventListener("mousemove", (evt) => {
    if (cal.dragIndex < 0 || !cal.dragZone) return;
    const [x, y] = canvasCoords(evt);
    cal.zones[cal.dragZone][cal.dragIndex] = toNorm(x, y);
    draw();
  });

  window.addEventListener("mouseup", () => {
    cal.dragIndex = -1;
    cal.dragZone = null;
  });

  ZONES_ORDER.forEach((zk) => {
    const btn = document.getElementById(`cal-select-${zk}`);
    if (btn) {
      btn.addEventListener("click", () => {
        cal.activeZone = zk;
        updateActiveLabel();
        draw();
      });
    }
  });

  document.getElementById("cal-clear-active").addEventListener("click", () => {
    cal.zones[cal.activeZone] = [];
    updateActiveLabel();
    draw();
    setFeedback(`Cleared ${cal.activeZone} vertices. Click canvas to place at least 3 points.`);
  });

  const undoBtn = document.getElementById("cal-undo-point");
  if (undoBtn) {
    undoBtn.addEventListener("click", () => {
      if (cal.zones[cal.activeZone].length > 0) {
        cal.zones[cal.activeZone].pop();
        updateActiveLabel();
        draw();
        setFeedback(`Removed last vertex from ${cal.activeZone} zone.`);
      }
    });
  }

  document.getElementById("cal-refresh-frame").addEventListener("click", refreshSnapshot);

  const splitYInput = document.getElementById("cal-split-y");
  const splitXInput = document.getElementById("cal-split-x");
  const splitYVal = document.getElementById("cal-split-y-val");
  const splitXVal = document.getElementById("cal-split-x-val");
  const applySplitBtn = document.getElementById("cal-apply-split");

  function previewSplitZones() {
    if (!splitYInput || !splitXInput) return;
    const ySplit = Number((Number(splitYInput.value) / 100).toFixed(3));
    const xSplit = Number((Number(splitXInput.value) / 100).toFixed(3));
    if (splitYVal) splitYVal.textContent = `${splitYInput.value}%`;
    if (splitXVal) splitXVal.textContent = `${splitXInput.value}%`;
    cal.zones = {
      back_left: [[0.0, 0.0], [xSplit, 0.0], [xSplit, ySplit], [0.0, ySplit]],
      back_right: [[xSplit, 0.0], [1.0, 0.0], [1.0, ySplit], [xSplit, ySplit]],
      front_left: [[0.0, ySplit], [xSplit, ySplit], [xSplit, 1.0], [0.0, 1.0]],
      front_right: [[xSplit, ySplit], [1.0, ySplit], [1.0, 1.0], [xSplit, 1.0]],
    };
    updateActiveLabel();
    draw();
  }

  if (splitYInput) splitYInput.addEventListener("input", previewSplitZones);
  if (splitXInput) splitXInput.addEventListener("input", previewSplitZones);
  if (applySplitBtn) {
    applySplitBtn.addEventListener("click", async () => {
      previewSplitZones();
      document.getElementById("cal-save").click();
    });
  }

  document.getElementById("cal-save").addEventListener("click", async () => {
    try {
      const payload = {
        front_left: cal.zones.front_left,
        front_right: cal.zones.front_right,
        back_left: cal.zones.back_left,
        back_right: cal.zones.back_right,
      };
      const res = await window.SmartClassroomUI.apiJson("/api/zones", "POST", payload);
      const z = res.zones || {};
      cal.zones = {
        front_left: z.front_left || [],
        front_right: z.front_right || [],
        back_left: z.back_left || [],
        back_right: z.back_right || [],
      };
      updateActiveLabel();
      draw();
      setFeedback("4-quadrant calibration saved to config/zones.json.");
      window.SmartClassroomUI.showToast("4-zone calibration saved");
    } catch (e) {
      setFeedback(e.message);
      window.SmartClassroomUI.showToast(e.message);
    }
  });

  document.getElementById("cal-reset").addEventListener("click", async () => {
    try {
      const res = await window.SmartClassroomUI.apiJson("/api/zones/reset", "POST");
      const z = res.zones || {};
      cal.zones = {
        front_left: z.front_left || [],
        front_right: z.front_right || [],
        back_left: z.back_left || [],
        back_right: z.back_right || [],
      };
      updateActiveLabel();
      draw();
      setFeedback("Reset all 4 zones to default 2x2 calibration.");
      window.SmartClassroomUI.showToast("Zones reset to 2x2 defaults");
    } catch (e) {
      setFeedback(e.message);
    }
  });

  window.addEventListener("sc:status-updated", (evt) => {
    cal.tracks = (evt.detail && evt.detail.tracks) || [];
    if (cal.activeTab) draw();
  });

  window.addEventListener("sc:tab-change", (evt) => {
    cal.activeTab = evt.detail === "calibration";
    if (cal.activeTab) {
      loadZones();
      refreshSnapshot();
      clearInterval(cal.refreshTimer);
      cal.refreshTimer = setInterval(refreshSnapshot, 1200);
    } else {
      clearInterval(cal.refreshTimer);
    }
  });

  loadZones();
})();
