// Страница игрока: обзор и история (S02–S06), сравнение (S07), карты (S08), сводка (S09–S10), обучение (study)

import { api } from "../api.js";
import { h, nextId, replace } from "../dom.js";
import {
  dateInputToIso,
  describeChange,
  fmtAdr,
  fmtDate,
  fmtDateTime,
  fmtKd,
  fmtNum,
  fmtPct,
  fmtPeriod,
  fmtStudyDiff,
  fmtStudyValue,
  matchesDative,
  matchesGenitive,
  matchesWord,
  METRIC_LABELS,
  timeZone,
} from "../format.js";
import { navigate, updateQuery } from "../router.js";
import {
  badge,
  busy,
  confirmButton,
  emptyState,
  errorState,
  field,
  loadInto,
  loading,
  matchesTable,
  metricCard,
  notice,
  toast,
} from "../ui.js";
import { goalForm } from "./goal-form.js";

const PAGE = 20;
const TABS = [
  { id: "overview", label: "Обзор и история" },
  { id: "compare", label: "Сравнение" },
  { id: "maps", label: "Карты" },
  { id: "insights", label: "Сводка и рекомендации" },
  { id: "study", label: "Учиться / vs Я" },
];

export async function playerView(main, { args, params, signal }) {
  const id = Number(args[0]);
  replace(main, loading("Загружаем профиль…"));
  let player;
  try {
    player = await api.players.get(id, signal);
  } catch (error) {
    if (signal.aborted || error.status === 401) return;
    replace(
      main,
      h("h1", { text: "Игрок" }),
      errorState(error, {
        onRetry: () => playerView(main, { args, params, signal }),
        action: h("a", { class: "btn btn--ghost", href: "#/players", text: "К списку игроков" }),
      }),
    );
    return;
  }
  if (signal.aborted) return;

  const state = {
    player,
    maps: [],
    signal,
    tab: TABS.some((t) => t.id === params.get("tab")) ? params.get("tab") : "overview",
    filters: {
      map: params.get("map") || "",
      from: params.get("from") || "",
      to: params.get("to") || "",
      page: Math.max(0, Number(params.get("page")) || 0),
    },
  };
  // Список карт нужен фильтрам и форме цели; страница не ждёт его загрузки
  let mapsReady = fetchMaps(state);

  const header = h("div");
  const goalSlot = h("div");
  const panel = h("div", { class: "tabpanel", role: "tabpanel", id: "player-tabpanel", tabindex: "0" });
  const tabs = tabList(state, panel, () => mapsReady);

  state.refreshMaps = () => {
    mapsReady = fetchMaps(state);
    return mapsReady;
  };
  state.openGoalForm = async (preset = {}) => {
    await mapsReady;
    replace(goalSlot, goalForm({ player: state.player, maps: state.maps, preset, onClose: () => replace(goalSlot) }));
    goalSlot.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  state.renderHeader = () => replace(header, playerHeader(state));
  state.reloadTab = () => showTab(state, panel, () => mapsReady);

  state.renderHeader();
  replace(main, header, goalSlot, tabs, panel);
  await showTab(state, panel, () => mapsReady);
}

function fetchMaps(state) {
  return api.players
    .maps(state.player.id, {}, state.signal)
    .then((result) => {
      state.maps = result.items.map((item) => item.map);
    })
    .catch(() => {});
}

function playerHeader(state) {
  const { player } = state;
  const syncStatus = h("div", { class: "player-head__status", "aria-live": "polite" });
  const syncButton = h("button", { class: "btn btn--secondary", type: "button", text: "Обновить из FACEIT" });
  syncButton.addEventListener("click", async () => {
    syncStatus.replaceChildren();
    try {
      state.player = await busy(syncButton, () => api.players.sync(player.id), "Обновляем…");
      await state.refreshMaps();
      toast("Данные обновлены");
      state.renderHeader();
      state.reloadTab();
    } catch (error) {
      if (error.status === 401) return;
      // Сбой источника не превращается в нулевую статистику: показаны сохранённые данные (NFR06)
      syncStatus.append(
        errorState(error, {
          onRetry: () => syncButton.click(),
        }),
        notice(`Показаны сохранённые данные от ${fmtDateTime(player.synced_at)}`, "warn"),
      );
    }
  });

  const meButton = h("button", {
    class: ["btn", player.is_me ? "btn--secondary" : "btn--ghost"],
    type: "button",
    text: player.is_me ? "★ Это мой профиль" : "Это мой профиль",
    on: {
      click: async (event) => {
        try {
          state.player = await busy(
            event.currentTarget,
            () => api.players.update(player.id, { is_me: !player.is_me }),
            "Сохраняем…",
          );
          toast(state.player.is_me ? "Профиль отмечен как «Мой профиль»" : "Отметка «Мой профиль» снята");
          state.renderHeader();
          if (state.tab === "study") state.reloadTab();
        } catch (error) {
          if (error.status === 401) return;
          syncStatus.append(errorState(error));
        }
      },
    },
  });

  const lifetime = player.extended_stats?.lifetime;
  const formDots =
    lifetime?.recent_results && lifetime.recent_results.length
      ? h(
          "span",
          { class: "form-dots", "aria-label": "Последние 5 матчей" },
          lifetime.recent_results.map((res) =>
            h("span", {
              class: ["form-dot", res === "1" ? "form-dot--win" : "form-dot--loss"],
              text: res === "1" ? "W" : "L",
            }),
          ),
        )
      : null;

  return h(
    "section",
    { class: "player-head card", "aria-labelledby": "player-name" },
    h(
      "div",
      { class: "player-head__top" },
      h(
        "div",
        {},
        h("p", { class: "eyebrow" }, h("a", { href: "#/players", text: "← Игроки" })),
        h("h1", { id: "player-name", class: "player-head__name", text: player.nickname }),
        h(
          "p",
          { class: "player-head__meta" },
          player.is_me ? badge("Мой профиль", "me") : null,
          player.elo !== null ? badge(`ELO ${player.elo}`, "accent") : badge("ELO: нет данных"),
          player.skill_level !== null ? badge(`Уровень ${player.skill_level}`) : null,
          player.country ? badge(player.country.toUpperCase()) : null,
          lifetime?.current_win_streak > 1 ? badge(`Серия побед: ${lifetime.current_win_streak}`, "ok") : null,
          formDots,
          player.faceit_url
            ? h("a", {
                href: player.faceit_url,
                target: "_blank",
                rel: "noopener noreferrer",
                text: "Профиль на FACEIT ↗",
              })
            : null,
        ),
      ),
      h(
        "div",
        { class: "player-head__actions" },
        meButton,
        syncButton,
        h("button", {
          class: "btn btn--primary",
          type: "button",
          text: "Поставить цель",
          on: { click: () => state.openGoalForm() },
        }),
      ),
    ),
    h(
      "p",
      { class: "player-head__fresh", "data-testid": "synced-at" },
      player.synced_at ? `Данные обновлены: ${fmtDateTime(player.synced_at)}` : "Данные ещё не загружались",
    ),
    player.history_complete
      ? null
      : notice(
          player.coverage_from
            ? `Загружены последние матчи начиная с ${fmtDate(player.coverage_from)}; более ранняя история находится за пределами загруженного окна`
            : "История загружена не полностью",
          "info",
        ),
    syncStatus,
    noteEditor(state),
    h(
      "div",
      { class: "player-head__danger" },
      confirmButton({
        label: "Удалить игрока",
        question: "Удалить игрока, его матчи и цели?",
        confirmLabel: "Удалить",
        onConfirm: async () => {
          await api.players.remove(player.id);
          toast(`Игрок ${player.nickname} удалён`);
          navigate("/players");
        },
      }),
    ),
  );
}

function noteEditor(state) {
  const box = h("div", { class: "note" });
  const show = () => {
    replace(
      box,
      h("p", { class: "note__text" }, h("span", { class: "muted", text: "Заметка: " }), state.player.note || "нет"),
      h("button", { class: "btn btn--ghost btn--small", type: "button", text: "Изменить", on: { click: edit } }),
    );
  };
  const edit = () => {
    const input = h("input", { id: nextId("note"), type: "text", maxlength: "500", value: state.player.note || "" });
    const status = h("div");
    const save = async (value) => {
      try {
        state.player = await api.players.update(state.player.id, { note: value });
        toast("Заметка сохранена");
        show();
      } catch (error) {
        replace(status, errorState(error));
      }
    };
    const form = h(
      "form",
      {
        class: "note__form",
        on: {
          submit: (e) => {
            e.preventDefault();
            save(input.value.trim() || null);
          },
        },
      },
      field({ label: "Заметка", control: input }),
      h(
        "div",
        { class: "form__actions" },
        h("button", { class: "btn btn--secondary btn--small", type: "submit", text: "Сохранить" }),
        h("button", {
          class: "btn btn--ghost btn--small",
          type: "button",
          text: "Очистить",
          on: { click: () => save(null) },
        }),
        h("button", { class: "btn btn--ghost btn--small", type: "button", text: "Отмена", on: { click: show } }),
      ),
      status,
    );
    replace(box, form);
    input.focus();
  };
  show();
  return box;
}

function tabList(state, panel, getMapsReady) {
  const buttons = TABS.map((tab) =>
    h("button", {
      class: "tab",
      type: "button",
      role: "tab",
      id: `tab-${tab.id}`,
      "aria-controls": panel.id,
      "aria-selected": String(tab.id === state.tab),
      tabindex: tab.id === state.tab ? "0" : "-1",
      text: tab.label,
    }),
  );
  const select = (index) => {
    state.tab = TABS[index].id;
    buttons.forEach((b, i) => {
      b.setAttribute("aria-selected", String(i === index));
      b.tabIndex = i === index ? 0 : -1;
    });
    updateQuery({ tab: state.tab === "overview" ? null : state.tab });
    showTab(state, panel, getMapsReady);
  };
  buttons.forEach((button, index) => {
    button.addEventListener("click", () => select(index));
    // Стрелки переключают вкладки, как предписывает шаблон WAI-ARIA Tabs
    button.addEventListener("keydown", (event) => {
      const delta = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!delta) return;
      event.preventDefault();
      const next = (index + delta + buttons.length) % buttons.length;
      buttons[next].focus();
      select(next);
    });
  });
  return h("div", { class: "tabs", role: "tablist", "aria-label": "Разделы игрока" }, buttons);
}

async function showTab(state, panel, getMapsReady) {
  panel.setAttribute("aria-labelledby", `tab-${state.tab}`);
  replace(panel, loading());
  if (state.tab !== "insights") await getMapsReady();
  if (state.signal.aborted) return;
  const views = {
    overview: overviewTab,
    compare: compareTab,
    maps: mapsTab,
    insights: insightsTab,
    study: studyTab,
  };
  replace(panel, views[state.tab](state));
}

function mapOptions(state, selected) {
  return [
    h("option", { value: "", text: "Все карты" }),
    state.maps.map((m) => h("option", { value: m, text: m, selected: m === selected })),
  ];
}

// --- Стиль игры (расширенная статистика FACEIT CS2) ------------------------------

function styleCard(player, mapName) {
  const ext = player.extended_stats;
  if (!ext) return null;
  const block = mapName ? ext.maps?.[mapName] : ext.lifetime;
  if (!block) return null;

  const hasData = [
    block.entry_success,
    block.clutch_1v1_rate,
    block.utility_damage_per_round,
    block.enemies_flashed_per_round,
    block.sniper_kill_rate,
  ].some((v) => v !== null && v !== undefined);
  if (!hasData) return null;

  const title = mapName ? `Стиль игры на ${mapName} (вся статистика CS2)` : "Стиль игры (вся статистика CS2)";
  const items = [
    {
      label: "Энтри-дуэли",
      value: fmtPct(block.entry_success),
      detail:
        block.entry_count !== null && block.entry_count !== undefined
          ? `${block.entry_wins} / ${block.entry_count} · частота ${fmtPct(block.entry_rate)}`
          : `частота ${fmtPct(block.entry_rate)}`,
    },
    {
      label: "Клатчи 1v1",
      value: fmtPct(block.clutch_1v1_rate),
      detail:
        block.clutch_1v1_count !== null && block.clutch_1v1_count !== undefined
          ? `${block.clutch_1v1_wins} из ${block.clutch_1v1_count}`
          : "",
    },
    {
      label: "Клатчи 1v2",
      value: fmtPct(block.clutch_1v2_rate),
      detail:
        block.clutch_1v2_count !== null && block.clutch_1v2_count !== undefined
          ? `${block.clutch_1v2_wins} из ${block.clutch_1v2_count}`
          : "",
    },
    {
      label: "Урон гранатами / раунд",
      value: fmtNum(block.utility_damage_per_round, 2),
      detail: `бросков/р ${fmtNum(block.utility_per_round, 2)} · успех ${fmtPct(block.utility_success)}`,
    },
    {
      label: "Ослеплено / раунд",
      value: fmtNum(block.enemies_flashed_per_round, 2),
      detail: `флешек/р ${fmtNum(block.flashes_per_round, 2)} · успех ${fmtPct(block.flash_success)}`,
    },
    {
      label: "Доля AWP",
      value: fmtPct(block.sniper_kill_rate),
      detail: block.matches ? `всего матчей CS2: ${block.matches}` : "",
    },
  ];

  return h(
    "section",
    { class: "card stack" },
    h("h2", { class: "card__title", text: title }),
    h(
      "div",
      { class: "style-grid" },
      items.map((item) =>
        h(
          "div",
          { class: "style-item" },
          h("p", { class: "metric__label", text: item.label }),
          h("p", { class: "style-item__value", text: item.value }),
          item.detail ? h("p", { class: "metric__detail", text: item.detail }) : null,
        ),
      ),
    ),
  );
}

// --- Обзор и история (S02, S03, S04, S06) ---------------------------------------

function overviewTab(state) {
  const { player, filters, signal } = state;
  const mapSelect = h("select", { id: "filter-map", name: "map" }, mapOptions(state, filters.map));
  const from = h("input", { id: "filter-from", name: "from", type: "date", value: filters.from });
  const to = h("input", { id: "filter-to", name: "to", type: "date", value: filters.to });
  const formStatus = h("div", { class: "form__status" });
  const statsBox = h("div", { class: "overview" });
  const demoStatsBox = h("div", { class: "demo-stats-box" });
  const historyBox = h("div", { class: "history" });

  const query = () => ({
    map: filters.map || null,
    date_from: dateInputToIso(filters.from),
    date_to: dateInputToIso(filters.to, true),
  });
  const persist = () =>
    updateQuery({ map: filters.map, from: filters.from, to: filters.to, page: filters.page || null });

  const reset = () => {
    Object.assign(filters, { map: "", from: "", to: "", page: 0 });
    mapSelect.value = "";
    from.value = "";
    to.value = "";
    formStatus.replaceChildren();
    persist();
    load();
  };

  const loadHistory = () =>
    loadInto(
      historyBox,
      () => api.players.matches(player.id, { ...query(), limit: PAGE, offset: filters.page * PAGE }, signal),
      (page) => renderHistory(page),
      { signal, loadingText: "Загружаем матчи…" },
    );

  // Обзор и список строятся по одному и тому же набору фильтров (S04, критерий 1)
  const load = () => {
    loadInto(
      statsBox,
      () => api.players.stats(player.id, query(), signal),
      (stats) => renderStats(state, stats, reset),
      {
        signal,
        loadingText: "Считаем показатели…",
      },
    );
    loadInto(
      demoStatsBox,
      () => api.players.demoStats(player.id, { map: filters.map || null }, signal),
      (ds) => renderDemoProfileSection(state, ds),
      {
        signal,
        loadingText: "Подтягиваем механику и позиции из демок…",
      },
    );
    loadHistory();
  };

  const renderHistory = (page) => {
    if (page.total === 0) return emptyState("Матчей не найдено", "Под выбранные фильтры не подошёл ни один матч.");
    const first = page.offset + 1;
    const last = page.offset + page.items.length;
    const pager = h(
      "nav",
      { class: "pager", "aria-label": "Страницы истории матчей" },
      h("span", { class: "pager__info", text: `Матчи ${first}–${last} из ${page.total}` }),
      page.offset > 0
        ? h("button", {
            class: "btn btn--ghost",
            type: "button",
            text: "← Новее",
            on: {
              click: () => {
                filters.page -= 1;
                persist();
                loadHistory();
              },
            },
          })
        : null,
      last < page.total
        ? h("button", {
            class: "btn btn--ghost",
            type: "button",
            text: "Старее →",
            on: {
              click: () => {
                filters.page += 1;
                persist();
                loadHistory();
              },
            },
          })
        : null,
    );
    return h(
      "div",
      {},
      page.partial_coverage
        ? notice("Период выходит за пределы загруженной истории: список может быть неполным", "warn")
        : null,
      matchesTable(page.items, { caption: "История матчей" }),
      pager,
    );
  };

  const form = h(
    "form",
    {
      class: "filters card",
      "aria-label": "Фильтры матчей",
      on: {
        submit: (event) => {
          event.preventDefault();
          formStatus.replaceChildren();
          if (from.value && to.value && from.value > to.value) {
            formStatus.append(notice("Дата «с» не может быть позже даты «по»", "warn"));
            from.focus();
            return;
          }
          Object.assign(filters, { map: mapSelect.value, from: from.value, to: to.value, page: 0 });
          persist();
          load();
        },
      },
    },
    h(
      "div",
      { class: "filters__row" },
      field({ label: "Карта", control: mapSelect }),
      field({ label: "С даты", control: from }),
      field({ label: "По дату", control: to }),
      h(
        "div",
        { class: "filters__actions" },
        h("button", { class: "btn btn--primary", type: "submit", text: "Применить" }),
        h("button", { class: "btn btn--ghost", type: "button", text: "Сбросить", on: { click: reset } }),
      ),
    ),
    h("p", { class: "field__hint", text: `Границы периода включены. Даты в часовом поясе браузера: ${timeZone}` }),
    formStatus,
  );

  load();
  return h(
    "div",
    { class: "stack" },
    form,
    statsBox,
    demoStatsBox,
    h("h2", { class: "section-title", text: "История матчей" }),
    historyBox,
  );
}

function renderPositionsCards(positionsByMap, title = "Позиции на картах (CT / T)") {
  if (!positionsByMap || !positionsByMap.length) return null;
  const renderSide = (label, cls, rounds, zones, places) => {
    if (!rounds) {
      return h(
        "div",
        { class: ["pos-side", cls] },
        h("h4", { class: "pos-side__title", text: label }),
        h("p", { class: "muted", text: "Недостаточно раундов" }),
      );
    }
    return h(
      "div",
      { class: ["pos-side", cls] },
      h("h4", { class: "pos-side__title", text: `${label} (${rounds} раундов)` }),
      h(
        "ul",
        { class: "pos-bars", role: "list" },
        zones.map((z) =>
          h(
            "li",
            { class: "pos-row" },
            h(
              "div",
              { class: "pos-row__head" },
              h("span", { class: "pos-row__zone", text: z.zone }),
              h("span", { class: "pos-row__pct", text: `${fmtPct(z.pct)} (${z.rounds})` }),
            ),
            h("progress", { class: "pos-bar", max: "100", value: String(z.pct) }),
          ),
        ),
      ),
      places.length
        ? h(
            "p",
            { class: "pos-places" },
            h("span", { class: "muted", text: "Топ-точки: " }),
            places.map((pl) => badge(`${pl.place} ${fmtPct(pl.pct)}`)),
          )
        : null,
    );
  };

  return h(
    "section",
    { class: "card stack", "data-testid": "player-positions" },
    h("h3", { class: "card__title", text: title }),
    h(
      "div",
      { class: "pos-grid" },
      positionsByMap.map((mp) =>
        h(
          "article",
          { class: "pos-card" },
          h(
            "div",
            { class: "pos-card__head" },
            badge(mp.map_name, "accent"),
            h("span", { class: "muted", text: `по ${matchesDative(mp.demos_count)}` }),
          ),
          h(
            "div",
            { class: "pos-card__sides" },
            renderSide("За CT — где играет", "pos-side--ct", mp.ct_rounds, mp.ct_zones, mp.ct_top_places),
            renderSide("За T — куда ходит", "pos-side--t", mp.t_rounds, mp.t_zones, mp.t_top_places),
          ),
        ),
      ),
    ),
  );
}

function renderDemoProfileSection(state, ds) {
  if (!ds.steam_id_64) {
    return notice(
      "SteamID64 ещё не привязан к этому профилю — нажмите «Обновить из FACEIT», чтобы автоматически подтягивать Counter-Strafe и позиции из разобранных демок.",
      "info",
    );
  }
  if (ds.demos_count === 0) {
    return h(
      "section",
      { class: "card stack", "data-testid": "demo-stats-empty" },
      h("h2", { class: "card__title", text: "Механика и позиции из демок CS2" }),
      h("p", {
        class: "muted",
        text: ds.map
          ? `Для ${state.player.nickname} пока нет разобранных демок на карте ${ds.map}. Загрузите демку любого матча с этим игроком — 1 демка обновляет сразу всех 10 участников.`
          : `Для ${state.player.nickname} пока нет данных в общем пуле демок. Загрузите любой .dem/.dem.zst с его участием — данные Counter-Strafe, гранат и CT/T-позиций появятся здесь автоматически.`,
      }),
      h(
        "div",
        { class: "form__actions" },
        h("a", { class: "btn btn--secondary btn--small", href: "#/demos", text: "Перейти к разбору демок" }),
      ),
    );
  }

  const items = [
    [
      "Counter-Strafe",
      fmtPct(ds.counter_strafe_pct),
      ds.shots_checked ? `${ds.shots_counter_strafed} / ${ds.shots_checked} выстр.` : "нет данных",
    ],
    [
      "Смерти без размена",
      fmtPct(ds.untraded_death_pct),
      `трейд-киллов: ${ds.trade_kills} · без разм.: ${ds.untraded_deaths}`,
    ],
    [
      "Смерти с гранатой",
      ds.deaths_with_grenade_per_match !== null ? `${fmtNum(ds.deaths_with_grenade_per_match, 2)} / матч` : "—",
      `всего: ${ds.deaths_with_grenade}`,
    ],
    [
      "Урон гранатами",
      ds.utility_damage_per_match !== null ? `${fmtAdr(ds.utility_damage_per_match)} / матч` : "—",
      ds.utility_damage_per_round !== null ? `${fmtNum(ds.utility_damage_per_round, 2)} за раунд` : "",
    ],
    [
      "Флешки (враг / тим)",
      ds.enemies_flashed_per_match !== null
        ? `${fmtNum(ds.enemies_flashed_per_match, 1)} / ${fmtNum(ds.teammates_flashed_per_match, 1)}`
        : "—",
      "в среднем за матч",
    ],
    [
      "Энтри из демок",
      fmtPct(ds.entry_success_pct),
      `${ds.entry_kills} выиграно / ${ds.entry_deaths} проиграно`,
    ],
  ];

  const ownDemosBlock = ds.own_demos.length
    ? h(
        "section",
        { class: "card stack" },
        h("h3", { class: "card__title", text: "Ваши разобранные демки с этим игроком" }),
        h(
          "ul",
          { class: "own-demo-list", role: "list" },
          ds.own_demos.map((d) =>
            h(
              "li",
              { class: "own-demo-item" },
              h(
                "div",
                { class: "own-demo-item__info" },
                badge(d.map_name, "accent"),
                h("strong", { text: d.filename }),
                h("span", {
                  class: "muted",
                  text: `K/D ${d.kills}/${d.deaths} · ADR ${fmtAdr(d.adr)} · CS ${fmtPct(d.counter_strafe_pct)}`,
                }),
              ),
              h("a", {
                class: "btn btn--secondary btn--small",
                href: `#/demos/${d.demo_id}?player=${encodeURIComponent(ds.steam_id_64)}`,
                text: "Открыть в 2D",
              }),
            ),
          ),
        ),
      )
    : null;

  return h(
    "div",
    { class: "stack", "data-testid": "demo-stats" },
    h(
      "section",
      { class: "card stack" },
      h(
        "div",
        { class: "pos-card__head" },
        h("h2", { class: "card__title", text: "Механика из демок CS2" }),
        badge(`общий пул: ${matchesWord(ds.demos_count)} · ${ds.rounds_total} раундов`, "ok"),
      ),
      h(
        "div",
        { class: "style-grid" },
        items.map(([label, val, sub]) =>
          h(
            "div",
            { class: "style-item" },
            h("div", { class: "metric__label", text: label }),
            h("div", { class: "style-item__value", text: val }),
            sub ? h("div", { class: "metric__detail", text: sub }) : null,
          ),
        ),
      ),
    ),
    renderPositionsCards(ds.positions_by_map),
    ownDemosBlock,
  );
}

function renderStats(state, stats, reset) {
  const resetButton = h("button", {
    class: "btn btn--secondary",
    type: "button",
    text: "Сбросить фильтры",
    on: { click: reset },
  });
  const filtered = Boolean(stats.filters.map || stats.filters.date_from || stats.filters.date_to);
  if (stats.matches_available === 0) {
    // Пустая выборка: показатели предыдущего отбора не остаются на экране (S04, крит. 3)
    return emptyState(
      stats.message || "Матчей нет",
      filtered ? "Измените или сбросьте фильтры." : "",
      filtered ? resetButton : null,
    );
  }
  const wr = stats.win_rate;
  const kd = stats.kd;
  const adr = stats.adr;
  const hs = stats.hs_pct;
  const kr = stats.kr_ratio;
  return h(
    "div",
    { class: "stack" },
    h(
      "div",
      { class: "metrics" },
      metricCard({
        label: "Матчей в обзоре",
        value: String(stats.matches_count),
        detail: `последние из ${matchesGenitive(stats.matches_available)} под фильтром`,
        testId: "metric-matches",
      }),
      metricCard({
        label: "Доля побед",
        value: fmtPct(wr.value),
        detail: `${wr.numerator} из ${matchesGenitive(wr.denominator)} с известным результатом`,
        note: wr.note,
        testId: "metric-win-rate",
      }),
      metricCard({
        label: "K/D",
        value: fmtKd(kd.value),
        detail: `${kd.numerator} убийств / ${kd.denominator} смертей · по ${matchesDative(kd.sample_size)}`,
        note: kd.note,
        testId: "metric-kd",
      }),
      metricCard({
        label: "ADR (урон/раунд)",
        value: fmtAdr(adr.value),
        detail:
          adr.sample_size > 0
            ? `${adr.numerator} урона / ${adr.denominator} раундов · по ${matchesDative(adr.sample_size)}`
            : "нет данных об уроне",
        note: adr.note,
        testId: "metric-adr",
      }),
      metricCard({
        label: "Хедшоты %",
        value: fmtPct(hs.value),
        detail:
          hs.sample_size > 0
            ? `${hs.numerator} HS / ${hs.denominator} убийств · по ${matchesDative(hs.sample_size)}`
            : "нет данных о хедшотах",
        note: hs.note,
        testId: "metric-hs",
      }),
      metricCard({
        label: "K/R (убийств/раунд)",
        value: fmtKd(kr.value),
        detail:
          kr.sample_size > 0
            ? `${kr.numerator} убийств / ${kr.denominator} раундов · по ${matchesDative(kr.sample_size)}`
            : "нет данных о раундах",
        note: kr.note,
        testId: "metric-kr",
      }),
      metricCard({
        label: "Текущий ELO",
        value: state.player.elo !== null ? String(state.player.elo) : "нет данных",
        detail: "исторический график не входит в учебную версию",
      }),
    ),
    h(
      "p",
      { class: "muted" },
      `Период обзора: ${fmtPeriod(stats.period_from, stats.period_to)} · формулы версии ${stats.formula_version}`,
    ),
    stats.message ? notice(stats.message, "info") : null,
    stats.partial_coverage
      ? notice("Выбранный период начинается раньше загруженной истории: показатели посчитаны не по всем матчам", "warn")
      : null,
    styleCard(state.player, stats.filters.map),
    h(
      "details",
      { class: "hint" },
      h("summary", { text: "Как считаются показатели" }),
      h(
        "ul",
        {},
        h("li", { text: "Доля побед = победы / матчи с известным результатом × 100%." }),
        h("li", { text: "K/D = сумма убийств / сумма смертей по матчам, где известны оба значения." }),
        h("li", { text: "ADR = сумма урона / сумма раундов; K/R = сумма убийств / сумма раундов." }),
        h("li", { text: "Хедшоты % = сумма хедшотов / сумма убийств × 100%." }),
        h("li", { text: "Отсутствующее значение не считается нулём: матч просто не входит в выборку показателя." }),
        h("li", { text: "При нуле смертей K/D не определён — показаны исходные числа." }),
      ),
    ),
  );
}

// --- Сравнение выборок (S07: 20/20 или 10/10) -----------------------------------

function compareTab(state) {
  const { player, signal } = state;
  const mapSelect = h("select", { id: "compare-map", name: "map" }, mapOptions(state, state.filters.map));
  const windowSelect = h(
    "select",
    { id: "compare-window", name: "window" },
    h("option", { value: "", text: "Авто (20/20 все карты, 10/10 карта)" }),
    h("option", { value: "10", text: "10 / 10 (нужно 20 матчей)" }),
    h("option", { value: "20", text: "20 / 20 (нужно 40 матчей)" }),
  );
  const box = h("div");
  const load = () =>
    loadInto(
      box,
      () =>
        api.players.compare(
          player.id,
          { map: mapSelect.value || null, window: windowSelect.value || null },
          signal,
        ),
      (data) => renderCompare(state, data),
      {
        signal,
        loadingText: "Сравниваем выборки…",
      },
    );
  mapSelect.addEventListener("change", load);
  windowSelect.addEventListener("change", load);
  load();
  return h(
    "div",
    { class: "stack" },
    h(
      "div",
      { class: "card filters" },
      h(
        "div",
        { class: "filters__row" },
        field({ label: "Карта (применяется до разбиения на группы)", control: mapSelect }),
        field({ label: "Размер групп", control: windowSelect }),
      ),
    ),
    box,
  );
}

function groupCard(title, group) {
  const kdDetail =
    group.kd.value === null && group.kd.sample_size > 0
      ? `${group.kd.numerator}/${group.kd.denominator} (${group.kd.note || "не определён"})`
      : `${fmtKd(group.kd.value)} (по ${matchesDative(group.kd.sample_size)})`;
  return h(
    "div",
    { class: "card compare__group" },
    h("h3", { class: "card__title", text: title }),
    h("p", {
      class: "muted",
      text: `${fmtPeriod(group.period_from, group.period_to)} · ${matchesWord(group.matches_count)}`,
    }),
    h(
      "dl",
      { class: "facts" },
      h("dt", { text: "Доля побед" }),
      h("dd", {
        text: `${fmtPct(group.win_rate.value)} (${group.win_rate.numerator} из ${group.win_rate.denominator})`,
      }),
      h("dt", { text: "K/D" }),
      h("dd", { text: kdDetail }),
      h("dt", { text: "ADR" }),
      h("dd", { text: `${fmtAdr(group.adr.value)} (по ${matchesDative(group.adr.sample_size)})` }),
      h("dt", { text: "Хедшоты %" }),
      h("dd", { text: `${fmtPct(group.hs_pct.value)} (по ${matchesDative(group.hs_pct.sample_size)})` }),
      h("dt", { text: "K/R" }),
      h("dd", { text: `${fmtKd(group.kr_ratio.value)} (по ${matchesDative(group.kr_ratio.sample_size)})` }),
    ),
  );
}

function changeLine(label, change, groupSize) {
  if (!change) return null;
  if (!change.complete) {
    return h(
      "li",
      { class: "change change--none" },
      h("strong", { text: `${label}: ` }),
      `данные есть не во всех ${groupSize} матчах каждой группы — значения показаны с фактическим покрытием, вывод о динамике не делается`,
    );
  }
  const described = describeChange(change.change, change.unit);
  return h(
    "li",
    { class: ["change", `change--${described.direction}`] },
    h("span", {
      class: "change__arrow",
      "aria-hidden": "true",
      text: { up: "▲", down: "▼", flat: "■", none: "•" }[described.direction],
    }),
    h("strong", { text: `${label}: ` }),
    described.text,
  );
}

function renderCompare(state, data) {
  if (data.status === "insufficient_data") {
    return emptyState(
      "Недостаточно матчей для сравнения",
      data.message,
      h("button", {
        class: "btn btn--secondary",
        type: "button",
        text: "Перейти к обзору",
        on: { click: () => document.getElementById("tab-overview")?.click() },
      }),
    );
  }
  const n = data.group_size;
  return h(
    "div",
    { class: "stack" },
    h(
      "div",
      { class: "compare" },
      groupCard(`Последние ${n} матчей`, data.recent),
      groupCard(`Предыдущие ${n} матчей`, data.previous),
    ),
    h(
      "div",
      { class: "card" },
      h("h3", { class: "card__title", text: "Изменение" }),
      h(
        "ul",
        { class: "changes", "data-testid": "compare-changes" },
        changeLine("Доля побед", data.win_rate, n),
        changeLine("K/D", data.kd, n),
        changeLine("ADR", data.adr, n),
        changeLine("Хедшоты %", data.hs_pct, n),
        changeLine("K/R", data.kr_ratio, n),
      ),
      h("p", {
        class: "muted",
        text: "Доля побед и HS% сравниваются в процентных пунктах, K/D, K/R и ADR — абсолютной разницей. Группы не пересекаются.",
      }),
    ),
  );
}

// --- Карты (S08) ----------------------------------------------------------------

function mapsTab(state) {
  const box = h("div");
  loadInto(box, () => api.players.maps(state.player.id, {}, state.signal), renderMaps, { signal: state.signal });
  return box;
}

function renderMaps(data) {
  if (data.items.length === 0)
    return emptyState("Нет матчей с известной картой", "Обновите данные игрока или дождитесь новых матчей.");
  const rows = data.items.map((item) =>
    h(
      "tr",
      {},
      h("th", { scope: "row", "data-label": "Карта", text: item.map }),
      h("td", { "data-label": "Матчей", text: String(item.matches) }),
      h(
        "td",
        { "data-label": "Доля побед" },
        `${fmtPct(item.win_rate.value)} (${item.win_rate.numerator} из ${item.win_rate.denominator})`,
      ),
      h("td", { "data-label": "K/D" }, `${fmtKd(item.kd.value)} (по ${item.kd.sample_size})`),
      h("td", { "data-label": "ADR" }, fmtAdr(item.adr.value)),
      h("td", { "data-label": "HS%" }, fmtPct(item.hs_pct.value)),
      h("td", { "data-label": "K/R" }, fmtKd(item.kr_ratio.value)),
      h(
        "td",
        { "data-label": "Выборка" },
        item.enough_data ? badge("достаточно", "ok") : badge(`меньше ${data.min_matches} матчей`, "warn"),
      ),
    ),
  );
  return h(
    "div",
    { class: "stack" },
    h(
      "p",
      { class: "muted" },
      `По ${matchesDative(data.matches_total)} загруженной истории. Выводы по карте делаются только при ${data.min_matches}+ матчах с известным результатом.`,
    ),
    data.unknown_map_matches ? notice(`Матчей без данных о карте: ${data.unknown_map_matches}`, "info") : null,
    h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        { class: "table table--maps" },
        h("caption", { class: "visually-hidden", text: "Результаты по картам" }),
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            ["Карта", "Матчей", "Доля побед", "K/D", "ADR", "HS%", "K/R", "Выборка"].map((t) =>
              h("th", { scope: "col", text: t }),
            ),
          ),
        ),
        h("tbody", {}, rows),
      ),
    ),
  );
}

// --- Сводка и рекомендации (S09, S10) --------------------------------------------

function insightsTab(state) {
  const box = h("div");
  loadInto(
    box,
    () => api.players.insights(state.player.id, state.signal),
    (data) => renderInsights(state, data),
    {
      signal: state.signal,
      loadingText: "Применяем правила…",
    },
  );
  return box;
}

function renderInsights(state, data) {
  const footer = h(
    "p",
    { class: "muted" },
    `Правила версии ${data.rules_version}: A01 — снижение доли побед на 15+ п.п., A02 — снижение K/D на 0,15+, A03 — карта с долей побед до 40% при 10+ матчах. Сервис описывает наблюдения и не утверждает причину поражений.`,
  );
  if (data.status !== "ready") {
    const title =
      data.status === "insufficient_data" ? "Недостаточно данных для сводки" : "Выраженных сигналов не найдено";
    const text =
      data.status === "insufficient_data"
        ? "Нужно 40 матчей для сравнения или 10+ матчей на одной карте. Обычный обзор остаётся доступен."
        : data.message;
    return h("div", { class: "stack" }, emptyState(title, text), footer);
  }
  return h(
    "div",
    { class: "stack" },
    h(
      "ol",
      { class: "insights", role: "list" },
      data.items.map((i) => insightCard(state, i)),
    ),
    footer,
  );
}

function insightCard(state, insight) {
  const evidenceId = nextId("evidence");
  const evidence = h("div", { id: evidenceId, hidden: true });
  const toggle = h("button", {
    class: "btn btn--ghost",
    type: "button",
    "aria-expanded": "false",
    "aria-controls": evidenceId,
    text: `Показать матчи основания (${insight.evidence.length})`,
  });
  toggle.addEventListener("click", () => {
    const open = evidence.hidden;
    evidence.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "Скрыть матчи основания" : `Показать матчи основания (${insight.evidence.length})`;
    if (open && !evidence.childElementCount) {
      evidence.append(
        matchesTable(insight.evidence, {
          highlight: insight.review_match_ids,
          caption: `Матчи основания ${insight.rule_id}`,
        }),
      );
    }
  });
  const values =
    insight.before !== null
      ? `${METRIC_LABELS[insight.metric]}: ${formatValue(insight.metric, insight.before)} → ${formatValue(insight.metric, insight.after)} · ${describeChange(insight.change, insight.unit).text}`
      : `${METRIC_LABELS[insight.metric]}: ${formatValue(insight.metric, insight.after)}`;
  return h(
    "li",
    { class: "insight card", "data-testid": "insight", "data-rule": insight.rule_id },
    h("p", { class: "insight__rule" }, badge(insight.rule_id, "accent"), insight.map ? badge(insight.map) : null),
    h("h3", { class: "insight__title", text: insight.title }),
    h("p", {
      class: "muted",
      text: `${values} · ${fmtPeriod(insight.period_from, insight.period_to)} · выборка ${matchesWord(insight.sample_size)}`,
    }),
    h("p", { class: "insight__limit" }, h("strong", { text: "Ограничение: " }), insight.limitation),
    h("p", { class: "insight__action" }, h("strong", { text: "Что сделать: " }), insight.action),
    h(
      "div",
      { class: "insight__actions" },
      h("button", {
        class: "btn btn--primary",
        type: "button",
        text: "Сделать целью",
        on: {
          click: () =>
            state.openGoalForm({
              metric: insight.metric,
              map: insight.map,
              action: insight.action,
              source: insight.rule_id,
            }),
        },
      }),
      toggle,
    ),
    evidence,
  );
}

// --- Учиться у игрока / Сравнить со мной ----------------------------------------

function studyTab(state) {
  const { player, signal } = state;
  const mapSelect = h("select", { id: "study-map", name: "map" }, mapOptions(state, state.filters.map));
  const box = h("div");
  const load = () =>
    loadInto(
      box,
      () => api.players.study(player.id, { map: mapSelect.value || null }, signal),
      (data) => renderStudy(state, data),
      { signal, loadingText: "Собираем сравнение и лучшие матчи…" },
    );
  mapSelect.addEventListener("change", load);
  load();
  return h(
    "div",
    { class: "stack" },
    h(
      "div",
      { class: "card filters" },
      h(
        "div",
        { class: "filters__row" },
        field({ label: "Контекст карты", control: mapSelect }),
      ),
    ),
    box,
  );
}

function renderStudy(state, data) {
  const parts = [];

  if (data.status === "no_my_profile" || data.status === "same_player") {
    parts.push(
      h(
        "div",
        { class: "card stack" },
        notice(data.message, "info"),
        h(
          "div",
          { class: "form__actions" },
          h("a", { class: "btn btn--secondary", href: "#/players", text: "К списку игроков" }),
        ),
      ),
    );
  } else {
    const meLabel = `${data.me.nickname}${data.me.elo !== null ? ` (ELO ${data.me.elo})` : ""}`;
    const targetLabel = `${data.target.nickname}${data.target.elo !== null ? ` (ELO ${data.target.elo})` : ""}`;

    if (data.gaps.length) {
      parts.push(
        h(
          "section",
          { class: "card stack", "data-testid": "study-gaps" },
          h("h2", { class: "card__title", text: `На что обратить внимание в игре ${data.target.nickname}` }),
          h(
            "ul",
            { class: "study-gaps", role: "list" },
            data.gaps.map((g) => h("li", { class: "study-gap" }, badge(g.label, "accent"), h("span", { text: g.summary }))),
          ),
        ),
      );
    } else {
      parts.push(
        notice(
          `По доступным метрикам ${data.target.nickname} не опережает ${data.me.nickname} с заметным отрывом — но ниже можно открыть его лучшие матчи.`,
          "info",
        ),
      );
    }

    const rows = data.comparison.map((row) => {
      const diffCls =
        row.diff === null || row.diff === 0 ? "diff--flat" : row.diff > 0 ? "diff--target" : "diff--me";
      return h(
        "tr",
        {},
        h(
          "th",
          { scope: "row", "data-label": "Показатель" },
          h("span", { text: row.label }),
          row.hint ? h("span", { class: "study-hint", text: row.hint }) : null,
        ),
        h("td", { "data-label": meLabel }, fmtStudyValue(row.my_value, row.unit, row.key)),
        h("td", { "data-label": targetLabel }, fmtStudyValue(row.target_value, row.unit, row.key)),
        h(
          "td",
          { "data-label": "Разница (игрок − вы)" },
          h("span", { class: ["diff", diffCls], text: fmtStudyDiff(row.diff, row.unit, row.key) }),
        ),
      );
    });

    parts.push(
      h(
        "section",
        { class: "card stack", "data-testid": "study-table" },
        h("h2", { class: "card__title", text: `Сравнение: ${meLabel} vs ${targetLabel}` }),
        h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            { class: "table table--study" },
            h("caption", { class: "visually-hidden", text: "Сравнение с вашим профилем" }),
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                ["Показатель", `Вы: ${meLabel}`, targetLabel, "Разница"].map((t) =>
                  h("th", { scope: "col", text: t }),
                ),
              ),
            ),
            h("tbody", {}, rows),
          ),
        ),
      ),
    );
  }

  if (data.target_positions && data.target_positions.length) {
    parts.push(
      renderPositionsCards(
        data.target_positions,
        `Где играет ${data.target.nickname} (CT / T по разобранным демкам)`,
      ),
    );
  }

  if (data.top_matches.length) {
    parts.push(
      h(
        "section",
        { class: "stack", "data-testid": "study-top-matches" },
        h("h2", {
          class: "section-title",
          text: `Лучшие матчи ${data.target.nickname} для разбора${data.map ? ` на ${data.map}` : ""}`,
        }),
        h("p", {
          class: "muted",
          text: "Отобраны победы с наивысшим ADR и импактом. Нажмите «Матч ↗», чтобы открыть комнату FACEIT и скачать демку.",
        }),
        matchesTable(data.top_matches, { caption: "Лучшие матчи для разбора" }),
      ),
    );
  } else {
    parts.push(emptyState("Нет матчей в выбранном контексте", "Выберите другую карту или обновите историю игрока."));
  }

  return h("div", { class: "stack" }, parts);
}

function formatValue(metric, value) {
  return metric === "win_rate" ? fmtPct(value) : fmtKd(value);
}
