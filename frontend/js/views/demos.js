// Демки CS2 (R4): загрузка .dem/.dem.zst/.dem.gz, ошибки/хайлайты, 2D-радар, гранаты и 2D-мини-реплей

import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { fmtAdr, fmtDateTime, fmtPct } from "../format.js";
import { createRadar } from "../radar.js";
import { navigate } from "../router.js";
import { badge, busy, confirmButton, emptyState, errorState, field, loadInto, loading, notice, toast } from "../ui.js";

const CATEGORY_LABELS = {
  multi_kill: "Мультикилл",
  clutch: "Клатч",
  entry: "Энтри",
  flash_play: "Флешка",
  grenade_death: "Смерть с гранатой",
  untraded_death: "Без размена",
  team_flash: "Ослепил команду",
  bad_strafe: "Стрельба на ходу",
};

function fmtSize(bytes) {
  if (!bytes) return "—";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
  return `${Math.round(bytes / 1024)} КБ`;
}

export function demosView(main, { signal }) {
  const list = h("div");
  const refreshList = () => loadInto(list, () => api.demos.list({ limit: 50 }, signal), renderDemoList, { signal });
  main.append(
    h("div", { class: "page-head" }, h("h1", { text: "Разбор демок CS2 (2D)" })),
    h("p", {
      class: "muted",
      text: "Загрузите демку с FACEIT (.dem, .dem.zst или .dem.gz) — парсер вытащит counter-strafing, трейды, смерти с гранатой, траектории гранат, heatmap и 2D-мини-реплей раундов без запуска CS2.",
    }),
    uploadCard(refreshList),
    h("h2", { class: "section-title", text: "Разобранные демки" }),
    list,
  );
  return refreshList();
}

function uploadCard(refreshList) {
  const fileInput = h("input", {
    id: "demo-file",
    name: "file",
    type: "file",
    accept: ".dem,.zst,.gz",
  });
  const submit = h("button", { class: "btn btn--primary", type: "submit", text: "Разобрать демку" });
  const sampleBtn = h("button", {
    class: "btn btn--secondary",
    type: "button",
    text: "Открыть тестовый разбор Mirage",
  });
  const status = h("div", { class: "form__status", "aria-live": "polite" });

  sampleBtn.addEventListener("click", async () => {
    status.replaceChildren();
    try {
      const demo = await busy(sampleBtn, () => api.demos.createSample(), "Готовим Mirage…");
      toast("Тестовый разбор Mirage готов");
      navigate(`/demos/${demo.id}`);
    } catch (error) {
      status.append(errorState(error));
    }
  });

  const form = h(
    "form",
    { class: "card form", novalidate: true },
    h("h2", { class: "card__title", text: "Загрузить демку" }),
    field({
      label: "Файл демки CS2 (.dem, .dem.zst, .dem.gz — до 450 МБ)",
      control: fileInput,
      hint: "На странице любого игрока нажмите «Матч ↗» → скачайте демку с FACEIT и выберите файл здесь.",
    }),
    h("div", { class: "form__actions" }, submit, sampleBtn),
    status,
  );

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    status.replaceChildren();
    const file = fileInput.files?.[0];
    if (!file) {
      status.append(notice("Выберите файл .dem, .dem.zst или .dem.gz", "warn"));
      fileInput.focus();
      return;
    }
    try {
      status.append(notice("Загрузка и разбор большой записи могут занять несколько минут."));
      const demo = await busy(submit, () => api.demos.upload(file), "Парсим демку…");
      toast(`Демка ${demo.map_name || ""} разобрана`);
      navigate(`/demos/${demo.id}`);
    } catch (error) {
      if (error?.code === "timeout" || error?.code === "network") {
        replace(
          status,
          notice("Сервер ещё может обрабатывать запись. Проверьте список демок перед повторной загрузкой.", "warn"),
          h("button", { class: "btn btn--secondary", type: "button", on: { click: refreshList } }, "Обновить список"),
        );
        await refreshList();
        return;
      }
      replace(status, errorState(error));
    }
  });

  return form;
}

function renderDemoList(page) {
  if (page.total === 0) {
    return emptyState(
      "Демок пока нет",
      "Нажмите «Открыть тестовый разбор Mirage» выше, чтобы сразу посмотреть 2D-радар, гранаты и реплей, либо загрузите свой .dem / .dem.zst.",
    );
  }
  return h(
    "ul",
    { class: "player-list", role: "list" },
    page.items.map((demo) => {
      const card = h(
        "li",
        { class: "player-card card", "data-testid": "demo-card" },
        h(
          "div",
          { class: "player-card__main" },
          h(
            "div",
            { class: "player-card__head" },
            h("a", { class: "player-card__name", href: `#/demos/${demo.id}`, text: demo.filename }),
            demo.map_name ? badge(demo.map_name, "accent") : null,
            demo.score_ct !== null ? badge(`CT ${demo.score_ct} : ${demo.score_t} T`, "ok") : null,
          ),
          h("p", {
            class: "player-card__meta muted",
            text: `Раундов: ${demo.total_rounds} · ${fmtSize(demo.file_size_bytes)} · загружена ${fmtDateTime(demo.created_at)}`,
          }),
        ),
        h(
          "div",
          { class: "player-card__actions" },
          h("a", { class: "btn btn--secondary", href: `#/demos/${demo.id}`, text: "Открыть 2D" }),
          confirmButton({
            label: "Удалить",
            question: `Удалить разбор «${demo.filename}»?`,
            confirmLabel: "Удалить",
            onConfirm: async () => {
              await api.demos.remove(demo.id);
              toast("Демка удалена");
              card.remove();
            },
          }),
        ),
      );
      return card;
    }),
  );
}

export async function demoView(main, { args, params, signal }) {
  const id = Number(args[0]);
  replace(main, loading("Загружаем разбор демки…"));
  let demo;
  try {
    demo = await api.demos.get(id, signal);
  } catch (error) {
    if (signal.aborted || error.status === 401) return;
    replace(
      main,
      h("h1", { text: "Демка" }),
      errorState(error, {
        onRetry: () => demoView(main, { args, signal }),
        action: h("a", { class: "btn btn--ghost", href: "#/demos", text: "Ко всем демкам" }),
      }),
    );
    return;
  }
  if (signal.aborted) return;

  const roundCache = new Map();
  const canvas = h("canvas", { class: "radar-canvas", "aria-label": `2D-радар ${demo.map_name || ""}` });
  const timeLabel = h("span", { class: "replay-time", text: "0,0 с" });
  const scrubber = h("input", {
    type: "range",
    min: "0",
    max: "30",
    step: "0.1",
    value: "0",
    class: "replay-scrubber",
    "aria-label": "Таймлайн раунда",
  });
  const playBtn = h("button", { class: "btn btn--primary btn--small", type: "button", text: "▶ Играть" });
  const speedSelect = h(
    "select",
    { id: "replay-speed", "aria-label": "Скорость воспроизведения" },
    [0.5, 1, 2].map((s) => h("option", { value: String(s), text: `${s}×`, selected: s === 1 })),
  );
  const roundSelect = h(
    "select",
    { id: "replay-round", "aria-label": "Выбор раунда" },
    demo.rounds.map((r) =>
      h("option", { value: String(r.round_num), text: `Раунд ${r.round_num} (${r.winner}, киллов: ${r.kills_count})` }),
    ),
  );
  const roundEventsBox = h("div", { class: "replay-events" });

  let isPlaying = false;
  const zoomLabel = h("span", { class: "radar-zoom__val", text: "1,0×" });
  const zoomOutBtn = h("button", {
    class: "btn btn--ghost btn--small",
    type: "button",
    text: "−",
    "aria-label": "Уменьшить масштаб радара",
  });
  const zoomInBtn = h("button", {
    class: "btn btn--ghost btn--small",
    type: "button",
    text: "+",
    "aria-label": "Приблизить радар",
  });
  const zoomResetBtn = h("button", {
    class: "btn btn--ghost btn--small",
    type: "button",
    text: "Сброс",
    disabled: true,
  });

  const hasLowerLayer = Boolean(demo.radar?.lower_image);
  const layerSelect = hasLowerLayer
    ? h(
        "select",
        { id: "radar-layer", "aria-label": "Этаж карты" },
        h("option", { value: "auto", text: "Этаж: Авто", selected: true }),
        h("option", { value: "upper", text: "Верхний этаж" }),
        h("option", { value: "lower", text: "Нижний этаж" }),
      )
    : null;

  const radar = createRadar(canvas, demo, {
    onTimeChange: (t, maxT, playing) => {
      isPlaying = playing;
      scrubber.max = String(maxT || 1);
      scrubber.value = String(t);
      timeLabel.textContent = `${t.toFixed(1).replace(".", ",")} / ${(maxT || 0).toFixed(1).replace(".", ",")} с`;
      playBtn.textContent = playing ? "⏸ Пауза" : "▶ Играть";
    },
    onZoomChange: (z) => {
      zoomLabel.textContent = `${z.toFixed(1).replace(".", ",")}×`;
      zoomResetBtn.disabled = z <= 1.02;
    },
  });
  signal.addEventListener("abort", () => radar.destroy(), { once: true });

  zoomOutBtn.addEventListener("click", () => radar.zoomOut());
  zoomInBtn.addEventListener("click", () => radar.zoomIn());
  zoomResetBtn.addEventListener("click", () => radar.resetView());
  if (layerSelect) {
    layerSelect.addEventListener("change", () => radar.setLayer(layerSelect.value));
  }

  const playerSelect = h(
    "select",
    { id: "demo-player-focus" },
    h("option", { value: "", text: "Все игроки" }),
    demo.players.map((p) => h("option", { value: p.steamid, text: `[${p.team}] ${p.name} (${p.kills}/${p.deaths})` })),
  );

  // Панели настроек для каждого режима радара
  const heatmapControls = h(
    "div",
    { class: "radar-subbar" },
    toggleChip("Киллы", true, (v) => radar.setHeatmapOptions({ showKills: v })),
    toggleChip("Смерти", true, (v) => radar.setHeatmapOptions({ showDeaths: v })),
    toggleChip("Линии дуэлей", true, (v) => radar.setHeatmapOptions({ showLines: v })),
  );
  const grenadeControls = h(
    "div",
    { class: "radar-subbar", hidden: true },
    toggleChip("Смоки", true, (v) => radar.toggleGrenade("smoke", v)),
    toggleChip("Флешки", true, (v) => radar.toggleGrenade("flash", v)),
    toggleChip("Молотовы", true, (v) => radar.toggleGrenade("molotov", v)),
    toggleChip("HE", true, (v) => radar.toggleGrenade("he", v)),
  );
  const followChipInput = h("input", { type: "checkbox" });
  followChipInput.addEventListener("change", () => {
    if (followChipInput.checked && !playerSelect.value && demo.players.length) {
      playerSelect.value = demo.players[0].steamid;
      radar.setPlayer(playerSelect.value);
      renderEpisodes();
    }
    radar.setReplayOptions({ followPlayer: followChipInput.checked });
  });
  const followChip = h(
    "label",
    { class: "checkbox checkbox--compact" },
    followChipInput,
    h("span", { text: "Следить за игроком" }),
  );
  const replayControls = h(
    "div",
    { class: "replay-bar", hidden: true },
    h("div", { class: "replay-bar__row" }, roundSelect, playBtn, speedSelect, timeLabel),
    h(
      "div",
      { class: "radar-subbar" },
      toggleChip("Трассеры пуль", true, (v) => radar.setReplayOptions({ showTracers: v })),
      toggleChip("Дымы, огонь и флешки", true, (v) => radar.setReplayOptions({ showEffects: v })),
      followChip,
    ),
    scrubber,
    roundEventsBox,
  );

  const viewBar = h(
    "div",
    { class: "radar-viewbar" },
    h("div", { class: "radar-zoom" }, zoomOutBtn, zoomLabel, zoomInBtn, zoomResetBtn),
    layerSelect,
    toggleChip("Подписи позиций", !demo.radar?.image, (v) => radar.setShowCallouts(v)),
    h("span", {
      class: "muted radar-hint",
      text: "Колесо — зум · перетаскивание — панорама · двойной клик — зум/сброс",
    }),
  );

  let roundReqSeq = 0;
  async function openRound(roundNum, seekSec = 0, autoPlay = false) {
    if (!demo.rounds.length) return;
    const reqId = ++roundReqSeq;
    roundSelect.value = String(roundNum);
    radar.pause();
    let data = roundCache.get(roundNum);
    if (!data) {
      replace(roundEventsBox, loading("Загружаем кадры раунда…"));
      try {
        data = await api.demos.round(demo.id, roundNum, signal);
        roundCache.set(roundNum, data);
      } catch (error) {
        if (reqId !== roundReqSeq || signal.aborted) return;
        replace(roundEventsBox, errorState(error));
        return;
      }
    }
    if (reqId !== roundReqSeq || signal.aborted) return;
    radar.loadRound(data, seekSec);
    replace(
      roundEventsBox,
      data.events.length
        ? h(
            "ul",
            { class: "killfeed", role: "list" },
            data.events.map((ev) =>
              h(
                "li",
                { class: "killfeed__item" },
                h("button", {
                  class: "btn btn--ghost btn--small",
                  type: "button",
                  text: `${ev.t} с: ${ev.killer_name} → ${ev.victim_name} (${ev.weapon}${ev.headshot ? " HS" : ""})`,
                  on: { click: () => radar.seek(Math.max(0, ev.t - 2)) },
                }),
              ),
            ),
          )
        : h("p", { class: "muted", text: "В этом раунде нет зафиксированных дуэлей." }),
    );
    if (autoPlay) radar.play();
  }

  const modeButtons = [
    { id: "heatmap", label: "Heatmap киллов/смертей" },
    { id: "grenades", label: `Гранаты (${demo.grenades.length})` },
    { id: "replay", label: "2D Мини-реплей" },
  ];
  const modeBtnEls = modeButtons.map((m) =>
    h("button", {
      class: ["btn", m.id === "heatmap" ? "btn--primary" : "btn--ghost", "btn--small"],
      type: "button",
      "data-mode": m.id,
      text: m.label,
    }),
  );

  function setMode(mode) {
    modeBtnEls.forEach((b) => {
      b.className = ["btn", b.dataset.mode === mode ? "btn--primary" : "btn--ghost", "btn--small"].join(" ");
    });
    heatmapControls.hidden = mode !== "heatmap";
    grenadeControls.hidden = mode !== "grenades";
    replayControls.hidden = mode !== "replay";
    radar.setMode(mode);
    if (mode === "replay" && demo.rounds.length && !roundCache.has(Number(roundSelect.value))) {
      openRound(Number(roundSelect.value), 0, false);
    }
  }
  modeBtnEls.forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));

  playBtn.addEventListener("click", () => (isPlaying ? radar.pause() : radar.play()));
  speedSelect.addEventListener("change", () => radar.setSpeed(Number(speedSelect.value)));
  scrubber.addEventListener("input", () => radar.seek(Number(scrubber.value)));
  roundSelect.addEventListener("change", () => openRound(Number(roundSelect.value), 0, false));

  // Эпизоды (хайлайты + ошибки)
  const episodesBox = h("div");
  const episodeFilter = h(
    "select",
    { id: "episode-kind" },
    h("option", { value: "", text: "Все эпизоды" }),
    h("option", { value: "highlight", text: "Только хайлайты" }),
    h("option", { value: "mistake", text: "Только ошибки" }),
  );

  function renderEpisodes() {
    const sid = playerSelect.value;
    const kind = episodeFilter.value;
    const filtered = demo.episodes.filter((e) => (!sid || e.player_steamid === sid) && (!kind || e.kind === kind));
    if (!filtered.length) {
      replace(episodesBox, emptyState("Эпизодов не найдено", "Снимите фильтр по игроку или типу эпизода."));
      return;
    }
    replace(
      episodesBox,
      h(
        "ul",
        { class: "episode-list", role: "list" },
        filtered.map((ep) =>
          h(
            "li",
            { class: ["card", "episode-card", `episode-card--${ep.kind}`] },
            h(
              "p",
              { class: "insight__rule" },
              badge(ep.kind === "highlight" ? "Хайлайт" : "Ошибка", ep.kind === "highlight" ? "ok" : "warn"),
              badge(CATEGORY_LABELS[ep.category] || ep.category),
              badge(`Раунд ${ep.round_num} · ${ep.time_in_round_s} с`),
            ),
            h("h3", { class: "insight__title", text: ep.title }),
            h("p", { class: "muted", text: ep.explanation }),
            h("p", { class: "insight__action" }, h("strong", { text: "Разбор: " }), ep.action),
            h(
              "div",
              { class: "form__actions" },
              demo.rounds.some((r) => r.round_num === ep.round_num && r.has_frames)
                ? h("button", {
                    class: "btn btn--primary btn--small",
                    type: "button",
                    text: "Смотреть в 2D",
                    on: {
                      click: async () => {
                        setMode("replay");
                        await openRound(ep.round_num, Math.max(0, ep.time_in_round_s - 3), true);
                        canvas.scrollIntoView({ behavior: "smooth", block: "center" });
                      },
                    },
                  })
                : null,
              h("button", {
                class: "btn btn--ghost btn--small",
                type: "button",
                text: `Копировать: ${ep.console_cmd}`,
                on: {
                  click: async () => {
                    try {
                      await navigator.clipboard.writeText(ep.console_cmd);
                      toast(`Скопировано: ${ep.console_cmd}`);
                    } catch {
                      toast(ep.console_cmd);
                    }
                  },
                },
              }),
            ),
          ),
        ),
      ),
    );
  }

  playerSelect.addEventListener("change", () => {
    radar.setPlayer(playerSelect.value);
    renderEpisodes();
  });
  episodeFilter.addEventListener("change", renderEpisodes);

  // Автофокус на игроке, если перешли из профиля по ?player=<steamid>
  const preselectSid = params?.get("player") || "";
  if (preselectSid && demo.players.some((p) => p.steamid === preselectSid)) {
    playerSelect.value = preselectSid;
    radar.setPlayer(preselectSid);
  }
  renderEpisodes();

  const header = h(
    "section",
    { class: "card player-head" },
    h(
      "div",
      { class: "player-head__top" },
      h(
        "div",
        {},
        h("p", { class: "eyebrow" }, h("a", { href: "#/demos", text: "← Демки" })),
        h("h1", { text: demo.filename }),
        h(
          "p",
          { class: "player-head__meta" },
          demo.map_name ? badge(demo.map_name, "accent") : null,
          demo.score_ct !== null ? badge(`CT ${demo.score_ct} : ${demo.score_t} T`, "ok") : null,
          badge(`Раундов: ${demo.total_rounds}`),
          badge(`Эпизодов: ${demo.episodes.length}`),
          badge(`Гранат: ${demo.grenades.length}`),
        ),
      ),
      h(
        "div",
        { class: "player-head__actions" },
        confirmButton({
          label: "Удалить демку",
          question: "Удалить этот разбор демки?",
          confirmLabel: "Удалить",
          onConfirm: async () => {
            await api.demos.remove(demo.id);
            toast("Демка удалена");
            navigate("/demos");
          },
        }),
      ),
    ),
  );

  const radarSection = h(
    "section",
    { class: "card stack" },
    h(
      "div",
      { class: "radar-toolbar" },
      h("div", { class: "form__actions" }, modeBtnEls),
      field({ label: "Фокус на игроке", control: playerSelect }),
    ),
    heatmapControls,
    grenadeControls,
    replayControls,
    viewBar,
    h("div", { class: "radar-stage" }, canvas),
  );

  replace(
    main,
    h(
      "div",
      { class: "stack" },
      header,
      radarSection,
      h("h2", { class: "section-title", text: "Хайлайты и ошибки из демки" }),
      h("div", { class: "card filters" }, field({ label: "Тип эпизодов", control: episodeFilter })),
      episodesBox,
      h("h2", { class: "section-title", text: "Расширенная статистика игроков (сверх FACEIT API)" }),
      playersDemoTable(demo.players, (sid) => {
        playerSelect.value = sid;
        radar.setPlayer(sid);
        renderEpisodes();
        canvas.scrollIntoView({ behavior: "smooth", block: "center" });
      }),
    ),
  );
}

function toggleChip(label, initial, onChange) {
  const input = h("input", { type: "checkbox", checked: initial });
  input.addEventListener("change", () => onChange(input.checked));
  return h("label", { class: "checkbox checkbox--compact" }, input, h("span", { text: label }));
}

function topZoneLabel(zones) {
  if (!zones || typeof zones !== "object") return "";
  const entries = Object.entries(zones).filter(([, v]) => Number(v) > 0);
  if (!entries.length) return "";
  entries.sort((a, b) => Number(b[1]) - Number(a[1]));
  return entries[0][0];
}

function summarizePlayerPos(pos) {
  if (!pos) return "—";
  const ct = topZoneLabel(pos.ct_zones);
  const t = topZoneLabel(pos.t_zones);
  const parts = [];
  if (ct) parts.push(`CT: ${ct}`);
  if (t) parts.push(`T: ${t}`);
  return parts.length ? parts.join(" · ") : "—";
}

function profileActionCell(p) {
  if (p.tracked_player_id) {
    return h("a", {
      class: "btn btn--secondary btn--small",
      href: `#/players/${p.tracked_player_id}`,
      text: "Профиль →",
    });
  }
  if (!p.steamid || !/^7656119\d{10}$/.test(p.steamid)) {
    return h("span", { class: "muted", text: "—" });
  }
  const slot = h("span");
  const btn = h("button", {
    class: "btn btn--ghost btn--small",
    type: "button",
    text: "+ FACEIT",
    on: {
      click: async () => {
        try {
          const created = await busy(btn, () => api.players.create({ query: p.steamid }), "Ищем…");
          toast(`Добавлен профиль ${created.nickname}`);
          replace(
            slot,
            h("a", {
              class: "btn btn--secondary btn--small",
              href: `#/players/${created.id}`,
              text: "Профиль →",
            }),
          );
        } catch (error) {
          toast(error.detail || error.message || "Профиль на FACEIT не найден", "error");
        }
      },
    },
  });
  slot.append(btn);
  return slot;
}

function playersDemoTable(players, onPick) {
  const rows = players.map((p) => {
    const mk = p.multi_kills || {};
    const multi = [
      mk["5k"] ? `${mk["5k"]}×5K` : "",
      mk["4k"] ? `${mk["4k"]}×4K` : "",
      mk["3k"] ? `${mk["3k"]}×3K` : "",
      mk["2k"] ? `${mk["2k"]}×2K` : "",
    ]
      .filter(Boolean)
      .join(" ");
    return h(
      "tr",
      {},
      h(
        "th",
        { scope: "row", "data-label": "Игрок" },
        h("button", {
          class: "btn btn--ghost btn--small",
          type: "button",
          text: `[${p.team}] ${p.name}`,
          on: { click: () => onPick(p.steamid) },
        }),
      ),
      h("td", { "data-label": "K/D/A" }, `${p.kills}/${p.deaths}/${p.assists}`),
      h("td", { "data-label": "ADR" }, fmtAdr(p.adr)),
      h("td", { "data-label": "HS%" }, fmtPct(p.hs_pct)),
      h("td", { "data-label": "Counter-Strafe" }, fmtPct(p.counter_strafe_pct)),
      h("td", { "data-label": "Трейды / Без разм." }, `${p.trade_kills} / ${p.untraded_deaths}`),
      h("td", { "data-label": "С гранатой" }, String(p.deaths_with_grenade)),
      h("td", { "data-label": "Урон гран." }, String(p.utility_damage)),
      h("td", { "data-label": "Флеш враг/тим" }, `${p.enemies_flashed} / ${p.teammates_flashed}`),
      h("td", { "data-label": "Позиции" }, summarizePlayerPos(p.positions)),
      h("td", { "data-label": "Мульти" }, multi || "—"),
      h("td", { "data-label": "Профиль" }, profileActionCell(p)),
    );
  });

  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: "table table--demo-players" },
      h("caption", { class: "visually-hidden", text: "Игроки демки" }),
      h(
        "thead",
        {},
        h(
          "tr",
          {},
          [
            "Игрок",
            "K/D/A",
            "ADR",
            "HS%",
            "Counter-Strafe",
            "Трейды / Без разм.",
            "С гранатой",
            "Урон гран.",
            "Флеш враг/тим",
            "Позиции",
            "Мульти",
            "Профиль",
          ].map((t) => h("th", { scope: "col", text: t })),
        ),
      ),
      h("tbody", {}, rows),
    ),
  );
}
