// Интерактивный 2D-радар CS2 на HTML5 Canvas:
// - реальная подложка карты CS2 (1024×1024) + нижний этаж (Nuke / Vertigo / Train);
// - зум колесом/кнопками, панорамирование мышью/тачем и слежение за игроком;
// - heatmap киллов/смертей, траектории гранат и 60 FPS 2D-мини-реплей
//   с трассерами пуль, дымами, молотовыми, вспышками флешек и ослеплением игроков.

const GRENADE_COLORS = {
  smoke: { stroke: "#aebbd0", fill: "rgba(174, 187, 208, 0.30)", label: "Смок" },
  flash: { stroke: "#ffd966", fill: "rgba(255, 217, 102, 0.32)", label: "Флешка" },
  molotov: { stroke: "#ff7847", fill: "rgba(255, 120, 71, 0.32)", label: "Молотов" },
  he: { stroke: "#ff4d6d", fill: "rgba(255, 77, 109, 0.30)", label: "HE" },
};

const TEAM_COLORS = {
  3: { fill: "#5bb3ff", cone: "rgba(91, 179, 255, 0.24)", tracer: "rgba(130, 205, 255, ", label: "CT" },
  2: { fill: "#f6b647", cone: "rgba(246, 182, 71, 0.24)", tracer: "rgba(255, 205, 105, ", label: "T" },
};

const MIN_ZOOM = 1;
const MAX_ZOOM = 5;
const TRACER_TTL = 0.28;

function clamp(val, min, max) {
  return Math.max(min, Math.min(max, val));
}

export function createRadar(canvas, demo, { onTimeChange, onZoomChange, onLayerChange } = {}) {
  const ctx = canvas.getContext("2d");
  const size = 1024;
  canvas.width = size;
  canvas.height = size;

  const radarMeta = demo.radar || {};
  const mapScale = Number(radarMeta.scale) || 5.0;
  const worldSpan = mapScale * 1024;
  const hasLowerLayer = Boolean(radarMeta.lower_image);

  const state = {
    mode: "heatmap", // heatmap | grenades | replay
    playerSteamId: "",
    showKills: true,
    showDeaths: true,
    showLines: true,
    showCallouts: !radarMeta.image,
    showTracers: true,
    showEffects: true,
    followPlayer: false,
    layer: "auto", // auto | upper | lower
    activeLayer: "upper",
    grenadeTypes: new Set(["smoke", "flash", "molotov", "he"]),
    round: null,
    time: 0,
    maxTime: 30,
    playing: false,
    speed: 1,
    zoom: 1,
    camU: 0.5,
    camV: 0.5,
    dragging: false,
    dragPointerId: null,
    dragStartX: 0,
    dragStartY: 0,
    dragCamU: 0.5,
    dragCamV: 0.5,
    rafId: null,
    lastTs: null,
    destroyed: false,
  };

  // Загрузка локальных текстур радара (strict CSP img-src 'self')
  const mapImages = { upper: null, lower: null };
  function loadRadarImage(url, slot) {
    if (!url) return;
    const img = new Image();
    img.decoding = "async";
    img.addEventListener("load", () => {
      if (state.destroyed) return;
      mapImages[slot] = img;
      render();
    });
    img.src = url;
  }
  loadRadarImage(radarMeta.image, "upper");
  if (hasLowerLayer) loadRadarImage(radarMeta.lower_image, "lower");

  function clampCamera() {
    const half = 0.5 / state.zoom;
    state.camU = clamp(state.camU, half, 1 - half);
    state.camV = clamp(state.camV, half, 1 - half);
  }

  function updateCursor() {
    if (state.dragging) canvas.classList.add("is-grabbing");
    else canvas.classList.remove("is-grabbing");
    if (state.zoom > 1.01) canvas.classList.add("is-zoomed");
    else canvas.classList.remove("is-zoomed");
  }

  function notifyZoom() {
    updateCursor();
    onZoomChange?.(state.zoom);
  }

  function canvasPoint(event) {
    const rect = canvas.getBoundingClientRect();
    const mx = ((event.clientX - rect.left) / Math.max(1, rect.width)) * size;
    const my = ((event.clientY - rect.top) / Math.max(1, rect.height)) * size;
    return [mx, my];
  }

  function screenToUv(mx, my) {
    const u = (mx - size / 2) / (size * state.zoom) + state.camU;
    const v = (my - size / 2) / (size * state.zoom) + state.camV;
    return [u, v];
  }

  function setZoomAt(nextZoom, mx = size / 2, my = size / 2) {
    const clamped = clamp(nextZoom, MIN_ZOOM, MAX_ZOOM);
    if (Math.abs(clamped - state.zoom) < 0.001) return;
    const [uBefore, vBefore] = screenToUv(mx, my);
    state.zoom = clamped;
    state.camU = uBefore - (mx - size / 2) / (size * state.zoom);
    state.camV = vBefore - (my - size / 2) / (size * state.zoom);
    clampCamera();
    notifyZoom();
    render();
  }

  function resetView() {
    state.zoom = 1;
    state.camU = 0.5;
    state.camV = 0.5;
    notifyZoom();
    render();
  }

  function toPx(u, v) {
    return [u * size, v * size];
  }

  function worldRadiusToPx(units) {
    return (units / worldSpan) * size;
  }

  function invScale() {
    // Плавная компенсация размеров маркеров при приближении, чтобы иконки и текст оставались чёткими
    return 1 / Math.sqrt(state.zoom);
  }

  function resolveEffectiveLayer(curPlayers) {
    if (!hasLowerLayer) return "upper";
    if (state.layer === "upper" || state.layer === "lower") return state.layer;
    // Автовыбор этажа по фокусному игроку в режиме реплея
    if (state.mode === "replay" && state.playerSteamId && curPlayers && curPlayers.length) {
      const playersMeta = demo.players || [];
      const focused = curPlayers.find((p) => (playersMeta[p.idx]?.steamid || "") === state.playerSteamId);
      if (focused && focused.hp > 0) {
        return focused.lvl === 1 ? "lower" : "upper";
      }
    }
    return "upper";
  }

  function drawBaseMap(effectiveLayer) {
    ctx.fillStyle = "#0b0e14";
    ctx.fillRect(0, 0, size, size);

    const img = effectiveLayer === "lower" && mapImages.lower ? mapImages.lower : mapImages.upper;

    if (img) {
      // Если активен нижний этаж, чуть приглушаем фон и рисуем текстуру нижнего уровня
      ctx.drawImage(img, 0, 0, size, size);
      // Лёгкая виньетка/подтемнение краёв для контраста маркеров
      ctx.fillStyle = "rgba(8, 11, 16, 0.14)";
      ctx.fillRect(0, 0, size, size);
    } else {
      // Запасной векторный радар, если для нестандартной карты нет картинки
      ctx.strokeStyle = "rgba(255, 255, 255, 0.04)";
      ctx.lineWidth = 1.5;
      const step = size / 8;
      for (let i = 1; i < 8; i += 1) {
        ctx.beginPath();
        ctx.moveTo(i * step, 0);
        ctx.lineTo(i * step, size);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(0, i * step);
        ctx.lineTo(size, i * step);
        ctx.stroke();
      }
      for (const z of radarMeta.zones || []) {
        const [x, y] = toPx(z.x, z.y);
        const w = z.w * size;
        const h = z.h * size;
        if (z.kind === "site") {
          ctx.fillStyle = "rgba(255, 85, 0, 0.09)";
          ctx.strokeStyle = "rgba(255, 85, 0, 0.35)";
        } else if (z.kind === "ct") {
          ctx.fillStyle = "rgba(91, 179, 255, 0.08)";
          ctx.strokeStyle = "rgba(91, 179, 255, 0.25)";
        } else if (z.kind === "t") {
          ctx.fillStyle = "rgba(246, 182, 71, 0.08)";
          ctx.strokeStyle = "rgba(246, 182, 71, 0.25)";
        } else {
          ctx.fillStyle = "rgba(255, 255, 255, 0.03)";
          ctx.strokeStyle = "rgba(255, 255, 255, 0.12)";
        }
        ctx.lineWidth = 2;
        ctx.fillRect(x, y, w, h);
        ctx.strokeRect(x, y, w, h);
      }
    }

    // Названия позиций (включаются кнопкой или автоматически на запасном радаре)
    if (state.showCallouts && (radarMeta.callouts || []).length) {
      const k = invScale();
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const c of radarMeta.callouts) {
        const [x, y] = toPx(c.u, c.v);
        const fontPx = Math.round((c.kind === "site" ? 20 : 16) * k);
        ctx.font = `${c.kind === "site" ? 700 : 600} ${fontPx}px Segoe UI, sans-serif`;
        ctx.lineWidth = 4 * k;
        ctx.strokeStyle = "rgba(8, 11, 16, 0.85)";
        ctx.strokeText(c.label, x, y);
        ctx.fillStyle = c.kind === "site" ? "rgba(255, 148, 86, 0.95)" : "rgba(220, 226, 236, 0.82)";
        ctx.fillText(c.label, x, y);
      }
    }
  }

  function drawHeatmap() {
    const sid = state.playerSteamId;
    const events = demo.heatmap || [];
    const k = invScale();

    for (const ev of events) {
      const matchKiller = !sid || ev.killer_steamid === sid;
      const matchVictim = !sid || ev.victim_steamid === sid;
      if (!matchKiller && !matchVictim) continue;

      const hasK = ev.killer_u !== null && ev.killer_u !== undefined && ev.killer_v !== null;
      const hasV = ev.victim_u !== null && ev.victim_u !== undefined && ev.victim_v !== null;

      if (state.showLines && hasK && hasV) {
        const [kx, ky] = toPx(ev.killer_u, ev.killer_v);
        const [vx, vy] = toPx(ev.victim_u, ev.victim_v);
        ctx.strokeStyle = matchKiller ? "rgba(60, 207, 142, 0.32)" : "rgba(255, 93, 108, 0.32)";
        ctx.lineWidth = 1.8 * k;
        ctx.beginPath();
        ctx.moveTo(kx, ky);
        ctx.lineTo(vx, vy);
        ctx.stroke();
      }

      if (state.showKills && matchKiller && hasK) {
        const [kx, ky] = toPx(ev.killer_u, ev.killer_v);
        const glowR = 32 * k;
        const grad = ctx.createRadialGradient(kx, ky, 2 * k, kx, ky, glowR);
        grad.addColorStop(0, "rgba(60, 207, 142, 0.50)");
        grad.addColorStop(1, "rgba(60, 207, 142, 0)");
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(kx, ky, glowR, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = "#3ccf8e";
        ctx.beginPath();
        ctx.arc(kx, ky, 6.5 * k, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#0b0e14";
        ctx.lineWidth = 1.6 * k;
        ctx.stroke();
      }

      if (state.showDeaths && matchVictim && hasV) {
        const [vx, vy] = toPx(ev.victim_u, ev.victim_v);
        const glowR = 32 * k;
        const grad = ctx.createRadialGradient(vx, vy, 2 * k, vx, vy, glowR);
        grad.addColorStop(0, "rgba(255, 93, 108, 0.50)");
        grad.addColorStop(1, "rgba(255, 93, 108, 0)");
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(vx, vy, glowR, 0, Math.PI * 2);
        ctx.fill();

        const r = 6 * k;
        ctx.strokeStyle = "#ff5d6c";
        ctx.lineWidth = 3 * k;
        ctx.beginPath();
        ctx.moveTo(vx - r, vy - r);
        ctx.lineTo(vx + r, vy + r);
        ctx.moveTo(vx + r, vy - r);
        ctx.lineTo(vx - r, vy + r);
        ctx.stroke();
      }
    }
  }

  function drawGrenades() {
    const sid = state.playerSteamId;
    const list = demo.grenades || [];
    const k = invScale();

    for (const g of list) {
      if (!state.grenadeTypes.has(g.type)) continue;
      if (sid && g.player_steamid !== sid) continue;
      const style = GRENADE_COLORS[g.type] || GRENADE_COLORS.smoke;
      const pts = g.path || [
        [g.start_u, g.start_v],
        [g.end_u, g.end_v],
      ];
      if (pts.length < 2) continue;

      ctx.strokeStyle = style.stroke;
      ctx.lineWidth = 2.8 * k;
      ctx.setLineDash([8 * k, 6 * k]);
      ctx.beginPath();
      pts.forEach(([u, v], idx) => {
        const [x, y] = toPx(u, v);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.setLineDash([]);

      const [sx, sy] = toPx(pts[0][0], pts[0][1]);
      ctx.fillStyle = "#eef0f3";
      ctx.beginPath();
      ctx.arc(sx, sy, 5 * k, 0, Math.PI * 2);
      ctx.fill();

      const [ex, ey] = toPx(pts[pts.length - 1][0], pts[pts.length - 1][1]);
      const radius =
        g.type === "smoke"
          ? worldRadiusToPx(144)
          : g.type === "molotov"
            ? worldRadiusToPx(115)
            : 18 * k;
      ctx.fillStyle = style.fill;
      ctx.strokeStyle = style.stroke;
      ctx.lineWidth = 2.2 * k;
      ctx.beginPath();
      ctx.arc(ex, ey, radius, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
  }

  function interpolatePlayers(frames, t) {
    if (!frames || !frames.length) return [];
    let a = frames[0];
    let b = frames[frames.length - 1];
    for (let i = 0; i < frames.length - 1; i += 1) {
      if (frames[i].t <= t && t <= frames[i + 1].t) {
        a = frames[i];
        b = frames[i + 1];
        break;
      }
    }
    if (t <= frames[0].t) {
      a = b = frames[0];
    } else if (t >= frames[frames.length - 1].t) {
      a = b = frames[frames.length - 1];
    }
    const span = Math.max(0.001, b.t - a.t);
    const alpha = a === b ? 0 : clamp((t - a.t) / span, 0, 1);
    const mapB = new Map((b.p || []).map((row) => [row[0], row]));

    return (a.p || []).map((rowA) => {
      const [idx, uA, vA, yawA, hpA, team, lvlA = 0] = rowA;
      const rowB = mapB.get(idx);
      if (!rowB || hpA <= 0) {
        return { idx, u: uA, v: vA, yaw: yawA, hp: hpA, team, lvl: lvlA };
      }
      const [, uB, vB, yawB, hpB, , lvlB = lvlA] = rowB;
      let dyaw = ((yawB - yawA + 540) % 360) - 180;
      if (Math.abs(dyaw) > 150) dyaw = 0;
      return {
        idx,
        u: uA + (uB - uA) * alpha,
        v: vA + (vB - vA) * alpha,
        yaw: yawA + dyaw * alpha,
        hp: alpha < 0.9 ? hpA : hpB,
        team,
        lvl: alpha < 0.5 ? lvlA : lvlB,
      };
    });
  }

  function drawSmokeEffect(x, y, radius, dt, totalDur, otherFloor) {
    const fadeIn = clamp(dt / 0.7, 0, 1);
    const remaining = Math.max(0, totalDur - dt);
    const fadeOut = remaining < 1.8 ? clamp(remaining / 1.8, 0, 1) : 1;
    const alpha = fadeIn * fadeOut * (otherFloor ? 0.35 : 1);
    if (alpha <= 0.01) return;

    const r = radius * (0.3 + 0.7 * fadeIn);
    ctx.save();
    ctx.globalAlpha = alpha;

    // Многослойное объёмное облако дыма
    const grad = ctx.createRadialGradient(x - r * 0.12, y - r * 0.12, r * 0.1, x, y, r);
    grad.addColorStop(0, "rgba(215, 224, 236, 0.86)");
    grad.addColorStop(0.62, "rgba(164, 178, 196, 0.68)");
    grad.addColorStop(0.88, "rgba(128, 142, 160, 0.36)");
    grad.addColorStop(1, "rgba(120, 134, 152, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();

    // Вторичные «клубы» дыма для естественной формы
    for (let i = 0; i < 4; i += 1) {
      const ang = (i * Math.PI) / 2 + 0.4;
      const px = x + Math.cos(ang) * r * 0.34;
      const py = y + Math.sin(ang) * r * 0.34;
      ctx.fillStyle = "rgba(196, 208, 222, 0.22)";
      ctx.beginPath();
      ctx.arc(px, py, r * 0.55, 0, Math.PI * 2);
      ctx.fill();
    }

    // Контур и дуга оставшегося времени дыма
    const k = invScale();
    ctx.strokeStyle = "rgba(220, 230, 242, 0.48)";
    ctx.lineWidth = 2 * k;
    ctx.beginPath();
    ctx.arc(x, y, r * 0.94, 0, Math.PI * 2);
    ctx.stroke();

    const frac = clamp(remaining / Math.max(1, totalDur), 0, 1);
    ctx.strokeStyle = "rgba(255, 255, 255, 0.78)";
    ctx.lineWidth = 2.6 * k;
    ctx.beginPath();
    ctx.arc(x, y, r * 0.94, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * frac);
    ctx.stroke();
    ctx.restore();
  }

  function drawMolotovEffect(x, y, radius, dt, totalDur, seed, otherFloor) {
    const fadeIn = clamp(dt / 0.4, 0, 1);
    const remaining = Math.max(0, totalDur - dt);
    const fadeOut = remaining < 0.9 ? clamp(remaining / 0.9, 0, 1) : 1;
    const alpha = fadeIn * fadeOut * (otherFloor ? 0.35 : 1);
    if (alpha <= 0.01) return;

    const flicker = 0.94 + 0.08 * Math.sin(state.time * 13 + seed * 2.1);
    const r = radius * (0.45 + 0.55 * fadeIn) * flicker;
    ctx.save();
    ctx.globalAlpha = alpha;

    const grad = ctx.createRadialGradient(x, y, r * 0.08, x, y, r);
    grad.addColorStop(0, "rgba(255, 232, 128, 0.72)");
    grad.addColorStop(0.45, "rgba(255, 114, 42, 0.58)");
    grad.addColorStop(0.82, "rgba(218, 45, 24, 0.34)");
    grad.addColorStop(1, "rgba(180, 24, 16, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();

    // Мерцающие языки пламени
    for (let i = 0; i < 5; i += 1) {
      const ang = (i * Math.PI * 2) / 5 + state.time * 0.7 + seed;
      const dist = r * (0.35 + 0.15 * Math.sin(state.time * 11 + i * 1.9));
      const fx = x + Math.cos(ang) * dist;
      const fy = y + Math.sin(ang) * dist;
      ctx.fillStyle = "rgba(255, 198, 76, 0.42)";
      ctx.beginPath();
      ctx.arc(fx, fy, r * 0.24, 0, Math.PI * 2);
      ctx.fill();
    }

    const k = invScale();
    ctx.strokeStyle = "rgba(255, 132, 58, 0.75)";
    ctx.lineWidth = 2 * k;
    ctx.setLineDash([6 * k, 4 * k]);
    ctx.beginPath();
    ctx.arc(x, y, r * 0.9, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();
  }

  function drawFlashBurst(x, y, radius, dt, totalDur, otherFloor) {
    const p = clamp(dt / Math.max(0.1, totalDur), 0, 1);
    const alpha = Math.pow(1 - p, 1.35) * (otherFloor ? 0.35 : 1);
    if (alpha <= 0.01) return;

    const r = radius * (0.4 + 1.15 * p);
    const k = invScale();
    ctx.save();
    ctx.globalAlpha = alpha;

    const grad = ctx.createRadialGradient(x, y, 0, x, y, r);
    grad.addColorStop(0, "rgba(255, 255, 245, 0.95)");
    grad.addColorStop(0.45, "rgba(255, 242, 168, 0.55)");
    grad.addColorStop(1, "rgba(255, 232, 120, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();

    // Лучи вспышки
    ctx.strokeStyle = "rgba(255, 252, 224, 0.9)";
    ctx.lineWidth = 2.4 * k;
    const rays = 8;
    const rayLen = r * 0.72;
    for (let i = 0; i < rays; i += 1) {
      const ang = (i * Math.PI * 2) / rays + 0.2;
      ctx.beginPath();
      ctx.moveTo(x + Math.cos(ang) * r * 0.14, y + Math.sin(ang) * r * 0.14);
      ctx.lineTo(x + Math.cos(ang) * rayLen, y + Math.sin(ang) * rayLen);
      ctx.stroke();
    }

    // Расширяющееся кольцо ударной волны
    ctx.strokeStyle = "rgba(255, 245, 190, 0.85)";
    ctx.lineWidth = 2 * k;
    ctx.beginPath();
    ctx.arc(x, y, r * 0.92, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  function drawHeBurst(x, y, radius, dt, totalDur, otherFloor) {
    const p = clamp(dt / Math.max(0.1, totalDur), 0, 1);
    const alpha = Math.pow(1 - p, 1.3) * (otherFloor ? 0.35 : 1);
    if (alpha <= 0.01) return;

    const r = radius * (0.35 + 1.05 * p);
    const k = invScale();
    ctx.save();
    ctx.globalAlpha = alpha;

    const grad = ctx.createRadialGradient(x, y, 0, x, y, r);
    grad.addColorStop(0, "rgba(255, 220, 140, 0.9)");
    grad.addColorStop(0.5, "rgba(255, 86, 86, 0.55)");
    grad.addColorStop(1, "rgba(255, 55, 75, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();

    ctx.strokeStyle = "rgba(255, 110, 95, 0.9)";
    ctx.lineWidth = 3 * k;
    ctx.beginPath();
    ctx.arc(x, y, r * 0.95, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  function drawTracers(shots) {
    if (!state.showTracers || !shots || !shots.length) return;
    const k = invScale();
    const tNow = state.time;

    for (const s of shots) {
      const [tShot, u1, v1, u2, v2, teamNum] = s;
      const dt = tNow - tShot;
      if (dt < 0 || dt > TRACER_TTL) continue;
      const alpha = Math.pow(1 - dt / TRACER_TTL, 1.4);
      const [x1, y1] = toPx(u1, v1);
      const [x2, y2] = toPx(u2, v2);
      const palette = TEAM_COLORS[teamNum] || TEAM_COLORS[2];

      // Внешнее свечение трассера
      const grad = ctx.createLinearGradient(x1, y1, x2, y2);
      grad.addColorStop(0, `${palette.tracer}${(alpha * 0.15).toFixed(3)})`);
      grad.addColorStop(0.35, `${palette.tracer}${(alpha * 0.72).toFixed(3)})`);
      grad.addColorStop(1, `rgba(255, 250, 215, ${(alpha * 0.95).toFixed(3)})`);

      ctx.strokeStyle = grad;
      ctx.lineWidth = 3.2 * k;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();

      // Яркое тонкое ядро трассера
      ctx.strokeStyle = `rgba(255, 252, 232, ${(alpha * 0.85).toFixed(3)})`;
      ctx.lineWidth = 1.3 * k;
      ctx.beginPath();
      ctx.moveTo(x1 + (x2 - x1) * 0.25, y1 + (y2 - y1) * 0.25);
      ctx.lineTo(x2, y2);
      ctx.stroke();

      // Вспышка дульного выстрела
      if (dt < 0.08) {
        ctx.fillStyle = `rgba(255, 240, 170, ${(1 - dt / 0.08) * 0.9})`;
        ctx.beginPath();
        ctx.arc(x1, y1, 5.5 * k, 0, Math.PI * 2);
        ctx.fill();
      }

      // Искра попадания пули
      if (dt < 0.14) {
        const sparkAlpha = 1 - dt / 0.14;
        ctx.fillStyle = `rgba(255, 246, 200, ${sparkAlpha * 0.9})`;
        ctx.beginPath();
        ctx.arc(x2, y2, 3.6 * k, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  function drawReplay(curPlayers, effectiveLayer) {
    const rnd = state.round;
    if (!rnd || !rnd.frames || !rnd.frames.length) {
      return;
    }

    const tickRate = demo.tick_rate || 64;
    const curTick = rnd.freeze_end_tick + state.time * tickRate;
    const k = invScale();

    // 1. Визуальные эффекты гранат (дымы, молотовы, вспышки флешек, HE)
    if (state.showEffects) {
      const effects = rnd.effects || [];
      if (effects.length) {
        effects.forEach((ef, idx) => {
          const dt = state.time - ef.t;
          const totalDur = Math.max(0.2, (ef.end_t ?? ef.t + 1) - ef.t);
          if (dt < 0 || dt > totalDur) return;
          const [ex, ey] = toPx(ef.u, ef.v);
          const radius = worldRadiusToPx(ef.r_units || (ef.type === "smoke" ? 144 : 110));
          const otherFloor = hasLowerLayer && (ef.lvl || 0) !== (effectiveLayer === "lower" ? 1 : 0);
          if (ef.type === "smoke") drawSmokeEffect(ex, ey, radius, dt, totalDur, otherFloor);
          else if (ef.type === "molotov") drawMolotovEffect(ex, ey, radius, dt, totalDur, idx, otherFloor);
          else if (ef.type === "flash") drawFlashBurst(ex, ey, radius, dt, totalDur, otherFloor);
          else if (ef.type === "he") drawHeBurst(ex, ey, radius, dt, totalDur, otherFloor);
        });
      } else {
        // Фолбэк для старых демок без массива effects
        for (const g of rnd.grenades || []) {
          const dt = (curTick - g.tick) / tickRate;
          const ttl = g.type === "smoke" ? 18 : g.type === "molotov" ? 7 : 1.0;
          if (dt < 0 || dt > ttl) continue;
          const [ex, ey] = toPx(g.end_u, g.end_v);
          if (g.type === "smoke") drawSmokeEffect(ex, ey, worldRadiusToPx(144), dt, ttl, false);
          else if (g.type === "molotov") drawMolotovEffect(ex, ey, worldRadiusToPx(125), dt, ttl, g.tick, false);
          else if (g.type === "flash") drawFlashBurst(ex, ey, worldRadiusToPx(90), dt, ttl, false);
          else if (g.type === "he") drawHeBurst(ex, ey, worldRadiusToPx(110), dt, ttl, false);
        }
      }
    }

    // 2. Трассеры пуль
    drawTracers(rnd.shots || []);

    // 3. Линии убийств (краткая подсветка на 2.2 с)
    for (const ev of rnd.events || []) {
      const dt = state.time - ev.t;
      if (dt < 0 || dt > 2.2) continue;
      if (ev.killer_u !== null && ev.victim_u !== null) {
        const [kx, ky] = toPx(ev.killer_u, ev.killer_v);
        const [vx, vy] = toPx(ev.victim_u, ev.victim_v);
        ctx.strokeStyle = `rgba(255, 85, 0, ${Math.max(0.18, 1 - dt / 2.2)})`;
        ctx.lineWidth = 3.2 * k;
        ctx.beginPath();
        ctx.moveTo(kx, ky);
        ctx.lineTo(vx, vy);
        ctx.stroke();
      }
    }

    // 4. Активные ослепления игроков (player_blind)
    const blindByPlayer = new Map();
    if (state.showEffects) {
      for (const b of rnd.blinds || []) {
        const [pIdx, tStart, dur] = b;
        if (state.time < tStart || state.time > tStart + dur) continue;
        const rem = clamp((tStart + dur - state.time) / Math.max(0.1, dur), 0, 1);
        const prev = blindByPlayer.get(pIdx) || 0;
        if (rem > prev) blindByPlayer.set(pIdx, rem);
      }
    }

    // 5. Игроки
    const playersMeta = demo.players || [];
    const focusSid = state.playerSteamId;
    const targetLvl = effectiveLayer === "lower" ? 1 : 0;

    for (const p of curPlayers) {
      const meta = playersMeta[p.idx] || { name: `#${p.idx}`, steamid: "" };
      const [x, y] = toPx(p.u, p.v);
      const palette = TEAM_COLORS[p.team] || TEAM_COLORS[3];
      const isFocused = Boolean(focusSid && meta.steamid === focusSid);
      const otherFloor = hasLowerLayer && (p.lvl || 0) !== targetLvl;

      ctx.save();
      if (otherFloor) ctx.globalAlpha = 0.42;

      if (p.hp <= 0) {
        const r = 7 * k;
        ctx.strokeStyle = "rgba(255, 93, 108, 0.72)";
        ctx.lineWidth = 3 * k;
        ctx.beginPath();
        ctx.moveTo(x - r, y - r);
        ctx.lineTo(x + r, y + r);
        ctx.moveTo(x + r, y - r);
        ctx.lineTo(x - r, y + r);
        ctx.stroke();
        ctx.restore();
        continue;
      }

      // Конус взгляда (yaw в Source 2: 0° = +X, +90° = +Y, на радаре Y перевёрнут)
      const rad = (-p.yaw * Math.PI) / 180;
      ctx.fillStyle = isFocused ? "rgba(255, 85, 0, 0.34)" : palette.cone;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.arc(x, y, 42 * k, rad - 0.34, rad + 0.34);
      ctx.closePath();
      ctx.fill();

      const dotR = (isFocused ? 13 : 10.5) * k;

      // Эффект ослепления от флешки прямо на игроке
      const blindRem = blindByPlayer.get(p.idx) || 0;
      if (blindRem > 0.02) {
        const haloR = dotR * (2.3 + 0.9 * blindRem);
        const bGrad = ctx.createRadialGradient(x, y, dotR * 0.6, x, y, haloR);
        bGrad.addColorStop(0, `rgba(255, 255, 255, ${(0.45 + 0.5 * blindRem).toFixed(3)})`);
        bGrad.addColorStop(0.55, `rgba(255, 245, 195, ${(0.3 + 0.4 * blindRem).toFixed(3)})`);
        bGrad.addColorStop(1, "rgba(255, 255, 255, 0)");
        ctx.fillStyle = bGrad;
        ctx.beginPath();
        ctx.arc(x, y, haloR, 0, Math.PI * 2);
        ctx.fill();
      }

      // Точка игрока
      ctx.fillStyle = palette.fill;
      ctx.beginPath();
      ctx.arc(x, y, dotR, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = isFocused ? "#ffffff" : "#0b0e14";
      ctx.lineWidth = (isFocused ? 3.5 : 2.2) * k;
      ctx.stroke();

      // Белая вуаль и таймер-кольцо ослепления поверх точки игрока
      if (blindRem > 0.02) {
        ctx.fillStyle = `rgba(255, 255, 255, ${(0.25 + 0.65 * blindRem).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(x, y, dotR * 0.85, 0, Math.PI * 2);
        ctx.fill();

        ctx.strokeStyle = "#fff8d6";
        ctx.lineWidth = 3.2 * k;
        ctx.beginPath();
        ctx.arc(x, y, dotR + 4.5 * k, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * blindRem);
        ctx.stroke();
      }

      // Короткий индикатор направления носа
      ctx.strokeStyle = isFocused ? "#ffffff" : "#0b0e14";
      ctx.lineWidth = 2.4 * k;
      ctx.beginPath();
      ctx.moveTo(x + Math.cos(rad) * (dotR * 0.5), y + Math.sin(rad) * (dotR * 0.5));
      ctx.lineTo(x + Math.cos(rad) * (dotR + 5 * k), y + Math.sin(rad) * (dotR + 5 * k));
      ctx.stroke();

      // Подпись имени (и стрелка этажа, если игрок на другом уровне)
      const floorHint = otherFloor ? ((p.lvl || 0) === 1 ? " ▼" : " ▲") : "";
      const blindHint = blindRem > 0.15 ? " ☀" : "";
      const label = `${meta.name.slice(0, 12)}${floorHint}${blindHint}`;
      const fontPx = Math.round((isFocused ? 16 : 14) * k);
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.font = `${isFocused ? 700 : 600} ${fontPx}px Segoe UI, sans-serif`;
      ctx.lineWidth = 4 * k;
      ctx.strokeStyle = "rgba(8, 11, 16, 0.9)";
      ctx.strokeText(label, x, y - dotR - 5 * k);
      ctx.fillStyle = blindRem > 0.25 ? "#fff7cc" : isFocused ? "#ffffff" : "rgba(238, 240, 243, 0.92)";
      ctx.fillText(label, x, y - dotR - 5 * k);

      ctx.restore();
    }
  }

  function drawHud(effectiveLayer) {
    // Верхний левый бейдж: карта + этаж + масштаб
    ctx.save();
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    const floorTag = hasLowerLayer ? (effectiveLayer === "lower" ? " · НИЗ" : " · ВЕРХ") : "";
    const zoomTag = state.zoom > 1.02 ? ` · ${state.zoom.toFixed(1)}×` : "";
    const leftText = `${(demo.map_name || "unknown").toUpperCase()}${floorTag}${zoomTag}`;
    ctx.font = "700 18px Cascadia Mono, Consolas, monospace";
    const leftW = ctx.measureText(leftText).width + 20;
    ctx.fillStyle = "rgba(11, 14, 20, 0.78)";
    ctx.fillRect(14, 14, leftW, 32);
    ctx.fillStyle = "#eef0f3";
    ctx.fillText(leftText, 24, 21);

    // Верхний правый бейдж: таймер раунда в реплее
    if (state.mode === "replay") {
      const rnd = state.round;
      if (rnd && rnd.frames && rnd.frames.length) {
        const rightText = `R${rnd.round_num} · ${state.time.toFixed(1)} с`;
        ctx.textAlign = "right";
        const rightW = ctx.measureText(rightText).width + 20;
        ctx.fillStyle = "rgba(11, 14, 20, 0.78)";
        ctx.fillRect(size - 14 - rightW, 14, rightW, 32);
        ctx.fillStyle = "#eef0f3";
        ctx.fillText(rightText, size - 24, 21);
      } else {
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.font = "600 22px Segoe UI, sans-serif";
        ctx.fillStyle = "rgba(220, 226, 236, 0.9)";
        ctx.fillText("Выберите раунд с кадрами для 2D-реплея", size / 2, size / 2);
      }
    }
    ctx.restore();
  }

  function applyFollowCamera(curPlayers, smooth = true) {
    if (!state.followPlayer || state.mode !== "replay" || !state.playerSteamId || state.dragging) {
      return;
    }
    const playersMeta = demo.players || [];
    const target = curPlayers.find((p) => (playersMeta[p.idx]?.steamid || "") === state.playerSteamId);
    if (!target || target.hp <= 0) return;
    if (smooth) {
      state.camU += (target.u - state.camU) * 0.18;
      state.camV += (target.v - state.camV) * 0.18;
    } else {
      state.camU = target.u;
      state.camV = target.v;
    }
    clampCamera();
  }

  function render(smoothFollow = false) {
    if (state.destroyed) return;
    const curPlayers =
      state.mode === "replay" && state.round?.frames?.length
        ? interpolatePlayers(state.round.frames, state.time)
        : [];

    applyFollowCamera(curPlayers, smoothFollow);

    const effectiveLayer = resolveEffectiveLayer(curPlayers);
    if (effectiveLayer !== state.activeLayer) {
      state.activeLayer = effectiveLayer;
      onLayerChange?.(effectiveLayer, state.layer);
    }

    ctx.save();
    ctx.fillStyle = "#0b0e14";
    ctx.fillRect(0, 0, size, size);

    // Трансформация камеры (зум и панорамирование)
    ctx.translate(size / 2, size / 2);
    ctx.scale(state.zoom, state.zoom);
    ctx.translate(-state.camU * size, -state.camV * size);

    drawBaseMap(effectiveLayer);
    if (state.mode === "heatmap") drawHeatmap();
    else if (state.mode === "grenades") drawGrenades();
    else drawReplay(curPlayers, effectiveLayer);

    ctx.restore();
    drawHud(effectiveLayer);
  }

  function stopLoop() {
    if (state.rafId !== null) {
      cancelAnimationFrame(state.rafId);
      state.rafId = null;
    }
    state.lastTs = null;
  }

  function loop(ts) {
    state.rafId = null;
    if (state.destroyed || !state.playing) {
      state.lastTs = null;
      return;
    }
    if (state.lastTs !== null) {
      // Ограничиваем шаг кадра (0.1 с), чтобы переключение вкладки не перематывало раунд в конец
      const rawDt = clamp((ts - state.lastTs) / 1000, 0, 0.1);
      state.time += rawDt * state.speed;
      if (state.time >= state.maxTime) {
        state.time = state.maxTime;
        state.playing = false;
      }
      onTimeChange?.(state.time, state.maxTime, state.playing);
    }
    state.lastTs = ts;
    render(true);
    if (state.playing && !state.destroyed) {
      state.rafId = requestAnimationFrame(loop);
    } else {
      state.lastTs = null;
    }
  }

  // Интерактивный зум колесом и панорамирование мышью / тачем
  function onWheel(event) {
    event.preventDefault();
    const [mx, my] = canvasPoint(event);
    const factor = event.deltaY < 0 ? 1.18 : 1 / 1.18;
    setZoomAt(state.zoom * factor, mx, my);
  }

  function onPointerDown(event) {
    if (event.button !== 0 && event.pointerType === "mouse") return;
    if (state.zoom <= 1.01) return;
    state.dragging = true;
    state.dragPointerId = event.pointerId;
    state.dragStartX = event.clientX;
    state.dragStartY = event.clientY;
    state.dragCamU = state.camU;
    state.dragCamV = state.camV;
    try {
      canvas.setPointerCapture(event.pointerId);
    } catch {
      // Игнорируем в браузерах без захвата
    }
    updateCursor();
  }

  function onPointerMove(event) {
    if (!state.dragging || event.pointerId !== state.dragPointerId) return;
    const rect = canvas.getBoundingClientRect();
    const dx = ((event.clientX - state.dragStartX) / Math.max(1, rect.width)) / state.zoom;
    const dy = ((event.clientY - state.dragStartY) / Math.max(1, rect.height)) / state.zoom;
    state.camU = state.dragCamU - dx;
    state.camV = state.dragCamV - dy;
    clampCamera();
    render(false);
  }

  function onPointerUp(event) {
    if (!state.dragging || event.pointerId !== state.dragPointerId) return;
    state.dragging = false;
    state.dragPointerId = null;
    updateCursor();
  }

  function onDblClick(event) {
    const [mx, my] = canvasPoint(event);
    if (state.zoom > 1.2) resetView();
    else setZoomAt(2.4, mx, my);
  }

  canvas.addEventListener("wheel", onWheel, { passive: false });
  canvas.addEventListener("pointerdown", onPointerDown);
  canvas.addEventListener("pointermove", onPointerMove);
  canvas.addEventListener("pointerup", onPointerUp);
  canvas.addEventListener("pointercancel", onPointerUp);
  canvas.addEventListener("dblclick", onDblClick);

  render(false);

  return {
    setMode(mode) {
      state.mode = mode;
      if (mode !== "replay" && state.playing) {
        state.playing = false;
        stopLoop();
        onTimeChange?.(state.time, state.maxTime, false);
      }
      render(false);
    },
    setPlayer(steamid) {
      state.playerSteamId = steamid || "";
      render(false);
    },
    setHeatmapOptions({ showKills, showDeaths, showLines }) {
      if (showKills !== undefined) state.showKills = showKills;
      if (showDeaths !== undefined) state.showDeaths = showDeaths;
      if (showLines !== undefined) state.showLines = showLines;
      render(false);
    },
    setShowCallouts(enabled) {
      state.showCallouts = Boolean(enabled);
      render(false);
    },
    setReplayOptions({ showTracers, showEffects, followPlayer }) {
      if (showTracers !== undefined) state.showTracers = Boolean(showTracers);
      if (showEffects !== undefined) state.showEffects = Boolean(showEffects);
      if (followPlayer !== undefined) {
        state.followPlayer = Boolean(followPlayer);
        if (state.followPlayer && state.zoom < 2.0) {
          state.zoom = 2.2;
          notifyZoom();
        }
      }
      render(false);
    },
    setLayer(layer) {
      if (!["auto", "upper", "lower"].includes(layer)) return;
      state.layer = layer;
      render(false);
    },
    zoomIn() {
      setZoomAt(state.zoom * 1.35);
    },
    zoomOut() {
      setZoomAt(state.zoom / 1.35);
    },
    resetView,
    toggleGrenade(type, enabled) {
      if (enabled) state.grenadeTypes.add(type);
      else state.grenadeTypes.delete(type);
      render(false);
    },
    loadRound(roundData, seekTime = 0) {
      state.playing = false;
      stopLoop();
      state.round = roundData;
      const frames = roundData?.frames || [];
      state.maxTime = frames.length ? frames[frames.length - 1].t : 0;
      state.time = clamp(seekTime, 0, state.maxTime);
      onTimeChange?.(state.time, state.maxTime, false);
      render(false);
    },
    play() {
      if (!state.round || !state.round.frames?.length || state.maxTime <= 0) return;
      if (state.time >= state.maxTime) state.time = 0;
      stopLoop();
      state.playing = true;
      onTimeChange?.(state.time, state.maxTime, true);
      state.rafId = requestAnimationFrame(loop);
    },
    pause() {
      state.playing = false;
      stopLoop();
      onTimeChange?.(state.time, state.maxTime, false);
      render(false);
    },
    setSpeed(speed) {
      state.speed = speed;
    },
    seek(t) {
      state.time = clamp(t, 0, state.maxTime);
      state.lastTs = null;
      onTimeChange?.(state.time, state.maxTime, state.playing);
      render(false);
    },
    destroy() {
      state.destroyed = true;
      state.playing = false;
      stopLoop();
      canvas.removeEventListener("wheel", onWheel);
      canvas.removeEventListener("pointerdown", onPointerDown);
      canvas.removeEventListener("pointermove", onPointerMove);
      canvas.removeEventListener("pointerup", onPointerUp);
      canvas.removeEventListener("pointercancel", onPointerUp);
      canvas.removeEventListener("dblclick", onDblClick);
    },
  };
}
