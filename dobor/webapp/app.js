/* Добор — мини-приложение Telegram. Без сборки и фреймворков. */
(function () {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData ? window.Telegram.WebApp : null;
  const params = new URLSearchParams(location.search);
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const state = {
    me: null,
    day: null,
    date: null, // null = сегодня
    tab: "today",
    ob: { step: 0, goal_mode: "lose", activity: "low", restrictions: [] },
    checkin: {},
    pendingPayment: false,
  };

  const GOALS = [
    ["lose", "Снижаю вес, аппетит снижен", "Главное — не недоедать белок и воду, пока вес уходит"],
    ["maintain", "Удерживаю вес", "Плавно возвращаюсь к обычному питанию без отката"],
    ["protein", "Просто добирать белок", "Хочу видеть, хватает ли белка, воды и клетчатки"],
  ];
  const ACTIVITY = [["low", "Низкая"], ["moderate", "Средняя"], ["high", "Высокая"]];
  const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
  const MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];

  // ---------- Утилиты ----------

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  const r0 = (x) => Math.round(Number(x) || 0);
  const r1 = (x) => Math.round((Number(x) || 0) * 10) / 10;
  const fmt = (x) => String(r1(x)).replace(".", ",");

  function haptic(kind) {
    try {
      if (!tg) return;
      if (kind === "ok") tg.HapticFeedback.notificationOccurred("success");
      else if (kind === "err") tg.HapticFeedback.notificationOccurred("error");
      else tg.HapticFeedback.impactOccurred("light");
    } catch (e) { /* старые клиенты */ }
  }

  let toastTimer;
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  function humanDate(iso) {
    const d = new Date(iso + "T12:00:00");
    return d.getDate() + " " + MONTHS[d.getMonth()];
  }
  function shiftDate(iso, days) {
    const d = new Date(iso + "T12:00:00");
    d.setDate(d.getDate() + days);
    return d.toISOString().slice(0, 10);
  }

  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }

  async function api(path, opts) {
    opts = opts || {};
    const headers = opts.headers || {};
    if (tg) headers["X-Telegram-Init-Data"] = tg.initData;
    else headers["X-Dev-User-Id"] = params.get("dev_user") || localStorage.getItem("dobor_dev_user") || "1";
    let body = opts.body;
    if (body && !(body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    const res = await fetch(path, { method: opts.method || "GET", headers, body });
    const isJson = (res.headers.get("content-type") || "").includes("json");
    const data = isJson ? await res.json() : await res.text();
    if (!res.ok) {
      let msg = "Что-то пошло не так. Попробуйте ещё раз.";
      if (data && data.detail) msg = typeof data.detail === "string" ? data.detail : "Проверьте введённые данные";
      if (res.status === 402) openPaywall(msg);
      throw new ApiError(res.status, msg);
    }
    return data;
  }

  async function guarded(fn) {
    try {
      return await fn();
    } catch (e) {
      if (e instanceof ApiError) {
        if (e.status !== 402) toast(e.message);
      } else {
        console.error(e);
        toast("Нет связи с сервером. Проверьте интернет.");
      }
      haptic("err");
      return null;
    }
  }

  // ---------- Шторка ----------

  let sheetOnClose = null;
  function openSheet(html, onMount, onClose) {
    $("#sheet-body").innerHTML = html;
    $("#sheet").classList.remove("hidden");
    $("#sheet-backdrop").classList.remove("hidden");
    sheetOnClose = onClose || null;
    if (tg) { tg.BackButton.show(); }
    if (onMount) onMount($("#sheet-body"));
  }
  function closeSheet() {
    $("#sheet").classList.add("hidden");
    $("#sheet-backdrop").classList.add("hidden");
    $("#sheet-body").innerHTML = "";
    if (tg) tg.BackButton.hide();
    const cb = sheetOnClose;
    sheetOnClose = null;
    if (cb) cb();
  }
  $("#sheet-backdrop").addEventListener("click", closeSheet);
  if (tg) tg.BackButton.onClick(closeSheet);

  function confirmDialog(text) {
    return new Promise((resolve) => {
      if (tg && tg.showConfirm) tg.showConfirm(text, (ok) => resolve(!!ok));
      else resolve(window.confirm(text));
    });
  }

  // ---------- Старт ----------

  async function init() {
    if (tg) {
      tg.ready();
      tg.expand();
      try { tg.setHeaderColor("secondary_bg_color"); } catch (e) { /* ignore */ }
    }
    if (params.get("dev_user")) localStorage.setItem("dobor_dev_user", params.get("dev_user"));
    const me = await guarded(() => api("/api/me"));
    $("#loader").classList.add("hidden");
    if (!me) {
      document.body.insertAdjacentHTML("beforeend", '<div class="screen center"><h2>Не удалось загрузить</h2><p class="muted">Откройте приложение из Telegram-бота «Добор».</p></div>');
      return;
    }
    state.me = me;
    if (!me.onboarded) {
      renderOnboarding();
    } else {
      await showMain();
      handleDeepLink();
    }
    document.addEventListener("visibilitychange", async () => {
      if (document.visibilityState === "visible" && state.pendingPayment) {
        state.pendingPayment = false;
        await reloadMe();
        toast(state.me.access.subscription ? "Подписка активна 🎉" : "Если оплатили — доступ откроется в течение минуты");
      }
    });
  }

  async function reloadMe() {
    const me = await guarded(() => api("/api/me"));
    if (me) state.me = me;
    if (state.me.onboarded) renderCurrentTab();
  }

  function handleDeepLink() {
    const edit = params.get("edit");
    const screen = params.get("screen");
    if (edit) {
      const entry = (state.day.foods || []).find((f) => String(f.id) === edit);
      if (entry) openEditEntry(entry);
    } else if (screen === "paywall") openPaywall();
    else if (screen === "sos") openSos();
    else if (screen === "add") openItemsSheet({ title: "Добавить еду", items: [], source: "manual" });
  }

  // ---------- Онбординг ----------

  function steps(n) {
    return '<div class="steps">' + [0, 1, 2, 3, 4].map((i) => `<i class="${i <= n ? "on" : ""}"></i>`).join("") + "</div>";
  }

  function renderOnboarding() {
    $("#main").classList.add("hidden");
    const root = $("#onboarding");
    root.classList.remove("hidden");
    const ob = state.ob;
    const step = ob.step;
    let html = steps(step);

    if (step === 0) {
      html += `
        <h1>Добор 🥚</h1>
        <p>Помогаю <b>добирать белок, воду и клетчатку</b>, когда аппетит снижен и «еда не лезет».</p>
        <div class="card tight small">
          <div>✅ Главная цель — не «есть меньше», а не недоедать</div>
          <div class="mt">✅ Пишите еду как удобно: «2 яйца и творог»</div>
          <div class="mt">✅ Кнопка «не лезет еда» — маленькие белковые порции</div>
          <div class="mt">✅ 3 дня бесплатно, без привязки карты</div>
        </div>
        <div class="notice small">«Добор» — дневник питания и привычек. Это не медицинская услуга: мы не ставим диагнозов,
        не советуем по лекарствам и дозировкам. Решения о лечении принимает ваш врач.</div>
        <label class="check"><input type="checkbox" id="c-offer" ${ob.consent_offer ? "checked" : ""}>
          <span>Принимаю <a href="/legal/offer" target="_blank">условия оферты</a> и подтверждаю, что мне есть 18 лет</span></label>
        <label class="check"><input type="checkbox" id="c-pd" ${ob.consent_personal_data ? "checked" : ""}>
          <span>Даю <a href="/legal/consent" target="_blank">согласие на обработку персональных данных</a>
          (вес, рост, питание) по <a href="/legal/privacy" target="_blank">политике</a></span></label>
        <button class="btn mt" id="next">Продолжить</button>`;
    } else if (step === 1) {
      html += `<h1>Ваша цель</h1><p class="muted">От неё зависят ориентиры. Поменять можно в любой момент.</p>` +
        GOALS.map(([code, title, sub]) => `<button class="option ${ob.goal_mode === code ? "on" : ""}" data-goal="${code}"><b>${title}</b><span class="muted small">${sub}</span></button>`).join("") +
        `<button class="btn mt" id="next">Дальше</button><button class="btn ghost" id="back">Назад</button>`;
    } else if (step === 2) {
      html += `<h1>О вас</h1><p class="muted">Нужно, чтобы рассчитать ориентиры по белку и воде.</p>
        <div class="field"><label>Пол</label><div class="seg" id="sex">
          <button data-v="f" class="${ob.sex === "f" ? "on" : ""}">Женский</button><button data-v="m" class="${ob.sex === "m" ? "on" : ""}">Мужской</button></div></div>
        <div class="row">
          <div class="field grow"><label>Возраст</label><input class="input" id="age" type="number" inputmode="numeric" placeholder="лет" value="${esc(ob.age || "")}"></div>
          <div class="field grow"><label>Рост</label><input class="input" id="height" type="number" inputmode="decimal" placeholder="см" value="${esc(ob.height_cm || "")}"></div>
        </div>
        <div class="row">
          <div class="field grow"><label>Вес сейчас</label><input class="input" id="weight" type="number" inputmode="decimal" placeholder="кг" value="${esc(ob.weight_kg || "")}"></div>
          <div class="field grow"><label>Желаемый вес</label><input class="input" id="target" type="number" inputmode="decimal" placeholder="кг" value="${esc(ob.target_weight_kg || "")}"></div>
        </div>
        <div class="field"><label>Активность в течение дня</label><div class="seg" id="act">` +
        ACTIVITY.map(([c, t]) => `<button data-v="${c}" class="${ob.activity === c ? "on" : ""}">${t}</button>`).join("") +
        `</div></div><button class="btn mt" id="next">Дальше</button><button class="btn ghost" id="back">Назад</button>`;
    } else if (step === 3) {
      const labels = state.me.restriction_labels;
      html += `<h1>Что вы не едите?</h1><p class="muted">Учтём в подсказках «чем добрать белок». Можно пропустить.</p><div class="row wrap">` +
        Object.keys(labels).map((k) => `<button class="chip ${ob.restrictions.includes(k) ? "on" : ""}" data-r="${k}">${labels[k]}</button>`).join("") +
        `</div><button class="btn mt2" id="next">Рассчитать</button><button class="btn ghost" id="back">Назад</button>`;
    } else if (step === 4) {
      const p = ob.preview;
      html += `<h1>Ваши ориентиры на день</h1>
        <div class="card center">
          <div class="muted small">Главное — белок</div>
          <div style="font-size:44px;font-weight:700;color:var(--accent)">${p.protein_g} г</div>
          <div class="small muted">минимум ${p.protein_min_g} г — помогает сохранить мышцы, пока вес снижается</div>
        </div>
        <div class="stats">
          <div class="stat"><b>${fmt(p.water_ml / 1000)} л</b><span>вода</span></div>
          <div class="stat"><b>${p.fiber_g} г</b><span>клетчатка</span></div>
          <div class="stat"><b>${p.kcal_min}–${p.kcal_max}</b><span>ккал, коридор</span></div>
        </div>
        <p class="small muted mt">Это бытовые ориентиры для взрослых, а не назначение. Если врач дал другие цифры — ориентируйтесь на них.
        Ниже ${p.kcal_min} ккал мы будем мягко напоминать, что еды слишком мало.</p>
        ${(p.notes || []).map((n) => `<div class="notice">${esc(n)}</div>`).join("")}
        <button class="btn mt" id="finish">Начать — 3 дня бесплатно</button><button class="btn ghost" id="back">Изменить данные</button>`;
    } else if (step === 5) {
      html = `<h1>Последний шаг 🎉</h1><p>Что вы ели последним? Напишите как удобно — я посчитаю белок.</p>
        <textarea class="input" id="first" rows="3" placeholder="Например: йогурт и кофе с молоком"></textarea>
        <button class="btn mt" id="go">Записать</button><button class="btn ghost" id="skip">Пропустить</button>`;
    }
    root.innerHTML = html;
    bindOnboarding(root);
    window.scrollTo(0, 0);
  }

  function bindOnboarding(root) {
    const ob = state.ob;
    const go = (n) => { ob.step = n; renderOnboarding(); };
    const back = $("#back", root);
    if (back) back.onclick = () => go(ob.step - 1);

    if (ob.step === 0) {
      $("#next", root).onclick = () => {
        ob.consent_offer = $("#c-offer", root).checked;
        ob.consent_personal_data = $("#c-pd", root).checked;
        if (!ob.consent_offer || !ob.consent_personal_data) return toast("Отметьте обе галочки, чтобы продолжить");
        go(1);
      };
    } else if (ob.step === 1) {
      $$("[data-goal]", root).forEach((b) => (b.onclick = () => { ob.goal_mode = b.dataset.goal; renderOnboarding(); }));
      $("#next", root).onclick = () => go(2);
    } else if (ob.step === 2) {
      $$("#sex button", root).forEach((b) => (b.onclick = () => { readStep2(root); ob.sex = b.dataset.v; renderOnboarding(); }));
      $$("#act button", root).forEach((b) => (b.onclick = () => { readStep2(root); ob.activity = b.dataset.v; renderOnboarding(); }));
      $("#next", root).onclick = () => {
        readStep2(root);
        if (!ob.sex) return toast("Укажите пол");
        if (!ob.age || !ob.height_cm || !ob.weight_kg || !ob.target_weight_kg) return toast("Заполните все поля");
        if (ob.age < 18) return toast("Сервис предназначен только для взрослых (18+)");
        go(3);
      };
    } else if (ob.step === 3) {
      $$("[data-r]", root).forEach((b) => (b.onclick = () => {
        const r = b.dataset.r;
        ob.restrictions = ob.restrictions.includes(r) ? ob.restrictions.filter((x) => x !== r) : ob.restrictions.concat(r);
        b.classList.toggle("on");
      }));
      $("#next", root).onclick = async () => {
        const p = await guarded(() => api("/api/targets/preview", { method: "POST", body: profileBody(ob) }));
        if (p) { ob.preview = p; go(4); }
      };
    } else if (ob.step === 4) {
      $("#finish", root).onclick = async (ev) => {
        ev.target.disabled = true;
        const body = Object.assign(profileBody(ob), {
          consent_offer: ob.consent_offer,
          consent_personal_data: ob.consent_personal_data,
          tz_offset_min: -new Date().getTimezoneOffset(),
        });
        const me = await guarded(() => api("/api/onboarding", { method: "POST", body }));
        ev.target.disabled = false;
        if (me) { state.me = me; haptic("ok"); go(5); }
      };
    } else if (ob.step === 5) {
      $("#skip", root).onclick = () => { root.classList.add("hidden"); showMain(); };
      $("#go", root).onclick = async () => {
        const text = $("#first", root).value.trim();
        root.classList.add("hidden");
        await showMain();
        if (text) await parseAndOpen(text, "text");
      };
    }
  }

  function readStep2(root) {
    const ob = state.ob;
    const num = (id) => { const v = parseFloat(($(id, root).value || "").replace(",", ".")); return isNaN(v) ? null : v; };
    ob.age = num("#age");
    ob.height_cm = num("#height");
    ob.weight_kg = num("#weight");
    ob.target_weight_kg = num("#target");
  }

  function profileBody(p) {
    return {
      goal_mode: p.goal_mode, sex: p.sex, age: Math.round(p.age), height_cm: p.height_cm,
      weight_kg: p.weight_kg, target_weight_kg: p.target_weight_kg, activity: p.activity, restrictions: p.restrictions,
    };
  }

  // ---------- Основной экран ----------

  async function showMain() {
    $("#onboarding").classList.add("hidden");
    $("#main").classList.remove("hidden");
    $$(".tabbar button").forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));
    await loadDay();
  }

  function switchTab(tab) {
    state.tab = tab;
    $$(".tabbar button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    ["today", "progress", "profile"].forEach((t) => $("#tab-" + t).classList.toggle("hidden", t !== tab));
    renderCurrentTab();
    window.scrollTo(0, 0);
  }

  function renderCurrentTab() {
    if (state.tab === "today") renderToday();
    else if (state.tab === "progress") loadProgress();
    else renderProfile();
  }

  async function loadDay() {
    const q = state.date ? "?date=" + state.date : "";
    const day = await guarded(() => api("/api/day" + q));
    if (day) { state.day = day; state.checkin = {}; }
    if (state.tab === "today") renderToday();
  }

  function ring(value, target) {
    const r = 54, c = 2 * Math.PI * r;
    const pct = target ? Math.min(value / target, 1) : 0;
    return `<div class="ring"><svg width="128" height="128" viewBox="0 0 128 128">
      <circle cx="64" cy="64" r="${r}" fill="none" stroke="var(--accent-soft)" stroke-width="12"/>
      <circle cx="64" cy="64" r="${r}" fill="none" stroke="var(--accent)" stroke-width="12" stroke-linecap="round"
        stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - pct)}"/></svg>
      <div class="val"><b>${r0(value)}</b><span>из ${target} г белка</span></div></div>`;
  }

  function meter(label, value, target, unit, color, soft) {
    const pct = target ? Math.min(100, (value / target) * 100) : 0;
    return `<div class="meter"><div class="top"><span>${label}</span><span><b>${value}</b> / ${target} ${unit}</span></div>
      <div class="bar" style="background:${soft}"><i style="width:${pct}%;background:${color}"></i></div></div>`;
  }

  function kcalMeter(kcal, min, max) {
    const scale = Math.max(max * 1.25, kcal, 1);
    const left = (min / scale) * 100, width = ((max - min) / scale) * 100;
    const pct = Math.min(100, (kcal / scale) * 100);
    return `<div class="meter"><div class="top"><span>🔥 Ккал</span><span><b>${kcal}</b> / ${min}–${max}</span></div>
      <div class="bar"><span class="zone" style="left:${left}%;width:${width}%"></span><i style="width:${pct}%;background:var(--kcal);opacity:.8"></i></div></div>`;
  }

  function accessBadge() {
    const a = state.me.access;
    if (a.subscription) return "";
    if (a.trial_active) {
      const d = new Date(a.trial_ends_at);
      return `<div class="row space" style="margin-bottom:10px"><span class="badge">Пробный период до ${d.getDate()} ${MONTHS[d.getMonth()]}</span>
        <button class="btn ghost small" id="see-plans">Тарифы</button></div>`;
    }
    return `<div class="notice">Пробный период закончился. Записи сохранены — <a href="#" id="see-plans">оформите подписку</a>, чтобы продолжить.</div>`;
  }

  function renderToday() {
    const root = $("#tab-today");
    const d = state.day;
    if (!d) { root.innerHTML = '<div class="center muted mt2">Загрузка…</div>'; return; }
    const t = d.targets, tot = d.totals;
    const title = d.is_today ? "Сегодня" : humanDate(d.date);
    const features = state.me.features;
    const body = d.body || {};
    const ci = Object.assign({ energy: body.energy, comfort: body.comfort }, state.checkin);

    root.innerHTML = `
      <div class="daynav"><button id="prev" aria-label="Предыдущий день">‹</button>
        <div class="center"><b>${title}</b><div class="muted small">${d.is_today ? humanDate(d.date) : ""}</div></div>
        <button id="nextd" aria-label="Следующий день" ${d.is_today ? "disabled" : ""}>›</button></div>
      ${accessBadge()}
      <div class="card"><div class="hero">${ring(tot.protein, t.protein_g)}
        <div class="grow">
          ${meter("💧 Вода", fmt(tot.water_ml / 1000), fmt(t.water_ml / 1000), "л", "var(--water)", "var(--water-soft)")}
          ${meter("🌾 Клетчатка", r0(tot.fiber), t.fiber_g, "г", "var(--fiber)", "var(--fiber-soft)")}
          ${kcalMeter(tot.kcal, t.kcal_min, t.kcal_max)}
        </div></div>
        ${d.is_today ? `<div class="water-btns"><button data-ml="150">+150 мл</button><button data-ml="250">+250 мл</button><button data-ml="500">+500 мл</button><button id="water-undo" style="flex:.5">↩︎</button></div>` : ""}
        <div class="small center mt">${d.protein_left > 0 ? `До цели по белку: <b>${fmt(d.protein_left)} г</b>` : "Цель по белку выполнена 🎉"}</div>
      </div>
      ${d.warnings.map((w) => `<div class="notice">${esc(w)}</div>`).join("")}
      ${d.is_today ? `<button class="btn sos" id="sos">🆘 Не лезет еда — чем добрать белок?</button>` : ""}
      <div class="card mt">
        <h3>${d.is_today ? "Что съели?" : "Добавить запись"}</h3>
        <div class="addbox">
          <textarea class="input" id="food-text" rows="1" placeholder="Например: 2 яйца и творог 150 г"></textarea>
          ${features.photo ? `<button class="iconbtn" id="photo-btn" aria-label="Фото еды">📷</button>` : ""}
          <button class="iconbtn primary" id="parse-btn" aria-label="Записать">➜</button>
        </div>
        <input type="file" id="photo-input" accept="image/*" class="hidden">
        <div class="row space mt"><span class="muted small">Пишите как удобно — граммы можно поправить</span>
          <button class="btn ghost small" id="search-btn">Найти в базе</button></div>
      </div>
      <div class="card"><h3>Записи</h3>${d.foods.length ? d.foods.map(mealRow).join("") : '<div class="muted small">Пока пусто. Даже маленький перекус считается!</div>'}</div>
      <div class="card"><h3>Самочувствие</h3>
        <div class="muted small">Энергия</div><div class="scale" id="energy">${[1, 2, 3, 4, 5].map((v) => `<button data-v="${v}" class="${ci.energy === v ? "on" : ""}">${v}</button>`).join("")}</div>
        <div class="muted small mt">Комфорт после еды (1 — тяжело, 5 — отлично)</div><div class="scale" id="comfort">${[1, 2, 3, 4, 5].map((v) => `<button data-v="${v}" class="${ci.comfort === v ? "on" : ""}">${v}</button>`).join("")}</div>
        <div class="row mt"><input class="input grow" id="weight-in" type="number" inputmode="decimal" placeholder="Вес, кг" value="${body.weight_kg || ""}">
          <button class="btn small" id="checkin-save">Сохранить</button></div>
        <div class="muted small mt">Вес лучше взвешивать утром. Скачки на 0,5–1 кг за день — это вода, смотрите на средний тренд во вкладке «Прогресс».</div>
      </div>`;

    $("#prev", root).onclick = () => { state.date = shiftDate(d.date, -1); loadDay(); };
    $("#nextd", root).onclick = () => { const n = shiftDate(d.date, 1); state.date = n >= todayIso() ? null : n; loadDay(); };
    const plans = $("#see-plans", root);
    if (plans) plans.onclick = (e) => { e.preventDefault(); openPaywall(); };
    $$("[data-ml]", root).forEach((b) => (b.onclick = async () => {
      const day = await guarded(() => api("/api/water", { method: "POST", body: { ml: +b.dataset.ml } }));
      if (day) { haptic(); state.day = day; renderToday(); }
    }));
    const undo = $("#water-undo", root);
    if (undo) undo.onclick = async () => {
      const day = await guarded(() => api("/api/water/last", { method: "DELETE" }));
      if (day) { state.day = day; renderToday(); }
    };
    const sos = $("#sos", root);
    if (sos) sos.onclick = () => openSos();
    const ta = $("#food-text", root);
    ta.addEventListener("input", () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 140) + "px"; });
    $("#parse-btn", root).onclick = () => { const text = ta.value.trim(); if (text) parseAndOpen(text, "text"); };
    $("#search-btn", root).onclick = () => openItemsSheet({ title: "Добавить еду", items: [], source: "manual", focusSearch: true });
    const photoBtn = $("#photo-btn", root);
    if (photoBtn) {
      photoBtn.onclick = () => $("#photo-input", root).click();
      $("#photo-input", root).onchange = (e) => { const f = e.target.files[0]; if (f) uploadPhoto(f); };
    }
    $$(".meal", root).forEach((el) => (el.onclick = () => {
      const entry = d.foods.find((f) => String(f.id) === el.dataset.id);
      if (entry) openEditEntry(entry);
    }));
    ["energy", "comfort"].forEach((k) => $$("#" + k + " button", root).forEach((b) => (b.onclick = () => {
      state.checkin[k] = +b.dataset.v;
      $$("#" + k + " button", root).forEach((x) => x.classList.toggle("on", x === b));
    })));
    $("#checkin-save", root).onclick = async () => {
      const w = parseFloat(($("#weight-in", root).value || "").replace(",", "."));
      const payload = { date: d.date, energy: state.checkin.energy, comfort: state.checkin.comfort };
      if (!isNaN(w)) payload.weight_kg = w;
      if (payload.weight_kg == null && payload.energy == null && payload.comfort == null) return toast("Отметьте самочувствие или вес");
      const res = await guarded(() => api("/api/body", { method: "POST", body: payload }));
      if (res) { haptic("ok"); toast("Сохранено"); state.day.body = res; state.checkin = {}; }
    };
  }

  function todayIso() {
    return state.day && state.day.is_today ? state.day.date : new Date(Date.now() + (state.me.profile.tz_offset_min || 180) * 60000).toISOString().slice(0, 10);
  }

  function mealRow(f) {
    const names = f.items.map((i) => `${esc(i.name)} ${r0(i.grams)} г`).join(", ");
    const icon = { photo: "📷 ", voice: "🎙 " }[f.source] || "";
    return `<div class="meal" data-id="${f.id}"><div class="time">${esc(f.time)}</div><div class="what">${icon}${names}</div>
      <div class="nums"><b>${fmt(f.protein)} г</b><div class="muted">${f.kcal} ккал</div></div></div>`;
  }

  // ---------- Добавление и правка еды ----------

  async function parseAndOpen(text, source) {
    const res = await guarded(() => api("/api/food/parse", { method: "POST", body: { text } }));
    if (!res) return;
    openItemsSheet({ title: "Проверьте и сохраните", items: res.items, unknown: res.unknown, text, source, usedAi: res.used_ai });
  }

  async function uploadPhoto(file) {
    toast("Смотрю на фото…");
    const fd = new FormData();
    fd.append("photo", file);
    const res = await guarded(() => api("/api/food/photo", { method: "POST", body: fd }));
    if (!res) return;
    if (!res.items.length) return toast("Не увидел еды на фото — попробуйте при хорошем свете");
    openItemsSheet({ title: "Что на фото", items: res.items, source: "photo", photo: true });
  }

  function openEditEntry(entry) {
    openItemsSheet({ title: `Запись в ${entry.time}`, items: entry.items, entryId: entry.id, text: entry.text, source: entry.source });
  }

  function itemTotals(it) {
    const k = (Number(it.grams) || 0) / 100, p = it.per100 || {};
    return { kcal: (p.kcal || 0) * k, protein: (p.protein || 0) * k, fiber: (p.fiber || 0) * k };
  }

  function openItemsSheet(opts) {
    const items = (opts.items || []).map((i) => Object.assign({}, i));
    function totalsHtml() {
      const s = items.reduce((a, it) => { const t = itemTotals(it); a.k += t.kcal; a.p += t.protein; a.f += t.fiber; return a; }, { k: 0, p: 0, f: 0 });
      return `<span>Белок <b style="color:var(--accent)">${fmt(s.p)} г</b></span><span>Клетч. ${fmt(s.f)} г</span><span>${r0(s.k)} ккал</span>`;
    }
    function listHtml() {
      if (!items.length) return '<div class="muted small" style="padding:10px 0">Добавьте продукты через поиск ниже.</div>';
      return items.map((it, idx) => {
        const t = itemTotals(it);
        const warn = it.assumed ? '<small class="warn">граммы по умолчанию — проверьте</small>' : it.source === "ai" ? "<small>оценка ИИ — проверьте граммы</small>" : "";
        return `<div class="item"><div class="name">${esc(it.name)}<small>${fmt(t.protein)} г белка · ${r0(t.kcal)} ккал</small>${warn}</div>
          <input class="input" type="number" inputmode="numeric" data-idx="${idx}" value="${r0(it.grams)}"><span class="muted small">г</span>
          <button class="x" data-del="${idx}" aria-label="Убрать">✕</button></div>`;
      }).join("");
    }
    const html = `<h2>${esc(opts.title)}</h2>
      ${opts.photo ? '<div class="notice small">По фото вес оценивается примерно. Поправьте граммы, если знаете точнее.</div>' : ""}
      ${opts.unknown && opts.unknown.length ? `<div class="notice small">Не распознал: <b>${esc(opts.unknown.join(", "))}</b>. Найдите в поиске ниже.</div>` : ""}
      <div id="items">${listHtml()}</div>
      <div class="totals" id="totals">${totalsHtml()}</div>
      <input class="input" id="search" placeholder="🔍 Найти продукт: творог, гречка…" autocomplete="off">
      <div class="results" id="results"></div>
      <button class="btn mt" id="save">${opts.entryId ? "Сохранить изменения" : "Записать"}</button>
      ${opts.entryId ? '<button class="btn danger mt" id="delete">Удалить запись</button>' : ""}`;

    openSheet(html, (root) => {
      const rerender = () => { $("#items", root).innerHTML = listHtml(); $("#totals", root).innerHTML = totalsHtml(); bindItems(); };
      function bindItems() {
        $$("#items input", root).forEach((inp) => (inp.oninput = () => {
          const it = items[+inp.dataset.idx];
          it.grams = Math.max(0, parseFloat(inp.value) || 0);
          it.assumed = false;
          const t = itemTotals(it);
          inp.parentElement.querySelector(".name small").textContent = `${fmt(t.protein)} г белка · ${r0(t.kcal)} ккал`;
          const w = inp.parentElement.querySelector(".warn"); if (w) w.remove();
          $("#totals", root).innerHTML = totalsHtml();
        }));
        $$("#items [data-del]", root).forEach((b) => (b.onclick = () => { items.splice(+b.dataset.del, 1); rerender(); }));
      }
      bindItems();
      let searchTimer;
      const search = $("#search", root);
      search.oninput = () => {
        clearTimeout(searchTimer);
        const q = search.value.trim();
        if (!q) { $("#results", root).innerHTML = ""; return; }
        searchTimer = setTimeout(async () => {
          const found = await guarded(() => api("/api/foods/search?q=" + encodeURIComponent(q)));
          if (!found) return;
          $("#results", root).innerHTML = found.length ? found.map((f, i) =>
            `<div class="result" data-i="${i}"><span>${esc(f.name)}</span><span class="muted">${fmt(f.per100.protein)} г белка / 100 г</span></div>`).join("") :
            '<div class="muted small" style="padding:8px 0">Не нашли. Попробуйте другое слово.</div>';
          $$("#results .result", root).forEach((el) => (el.onclick = () => {
            const f = found[+el.dataset.i];
            items.push({ food_id: f.food_id, name: f.name, grams: f.portion_g, per100: f.per100, assumed: true, source: "db" });
            search.value = ""; $("#results", root).innerHTML = "";
            rerender(); haptic();
          }));
        }, 250);
      };
      if (opts.focusSearch) setTimeout(() => search.focus(), 250);
      $("#save", root).onclick = async (ev) => {
        const clean = items.filter((i) => Number(i.grams) > 0);
        if (!clean.length && !opts.entryId) return toast("Добавьте хотя бы один продукт");
        ev.target.disabled = true;
        let ok;
        if (opts.entryId) {
          ok = await guarded(() => api("/api/food/" + opts.entryId, { method: "PUT", body: { items: clean } }));
          if (ok) state.day = ok;
        } else {
          ok = await guarded(() => api("/api/food", { method: "POST", body: { items: clean, text: opts.text || "", source: opts.source || "manual" } }));
          if (ok) { state.day = ok.day; state.date = null; }
        }
        ev.target.disabled = false;
        if (ok) { haptic("ok"); closeSheet(); const ta = $("#food-text"); if (ta) ta.value = ""; renderToday(); toast(opts.entryId ? "Сохранено" : "Записано 👍"); }
      };
      const del = $("#delete", root);
      if (del) del.onclick = async () => {
        if (!(await confirmDialog("Удалить эту запись?"))) return;
        const day = await guarded(() => api("/api/food/" + opts.entryId, { method: "DELETE" }));
        if (day) { state.day = day; closeSheet(); renderToday(); }
      };
    });
  }

  // ---------- SOS ----------

  async function openSos(gentle) {
    const res = await guarded(() => api("/api/sos" + (gentle ? "?gentle=true" : "")));
    if (!res) return;
    const head = res.protein_left > 0
      ? `Осталось добрать <b>${fmt(res.protein_left)} г</b> белка. Маленькие порции, которые легче съесть:`
      : "Цель по белку выполнена 🎉 Если хочется перекусить — лёгкие варианты:";
    const html = `<h2>🆘 Не лезет еда</h2><p class="small">${head}</p>
      <label class="check"><input type="checkbox" id="gentle" ${gentle ? "checked" : ""}><span>Хочется чего-то лёгкого и мягкого</span></label>
      ${res.options.map((o, i) => `<div class="snack"><div class="txt">${esc(o.title)}<small>${fmt(o.protein)} г белка · ${o.kcal} ккал</small></div>
        <button class="btn small" data-i="${i}">Съел(а)</button></div>`).join("") || '<div class="muted">С вашими ограничениями вариантов не нашлось — добавьте еду вручную.</div>'}
      <div class="card tight mt small muted">Советы: ешьте медленно и понемногу каждые 3–4 часа; жидкое и мягкое (йогурт, коктейль, суп-пюре) часто даётся легче;
      пейте между приёмами пищи, а не во время. Если тошнота или тяжесть сильные или не проходят — расскажите врачу.</div>`;
    openSheet(html, (root) => {
      $("#gentle", root).onchange = (e) => openSos(e.target.checked);
      $$("[data-i]", root).forEach((b) => (b.onclick = async () => {
        const o = res.options[+b.dataset.i];
        const ok = await guarded(() => api("/api/food", { method: "POST", body: { items: [{ food_id: o.food_id, grams: o.grams }], text: o.title, source: "manual" } }));
        if (ok) { state.day = ok.day; state.date = null; haptic("ok"); closeSheet(); renderToday(); toast(`+${fmt(o.protein)} г белка 💪`); }
      }));
    });
  }

  // ---------- Тарифы ----------

  function openPaywall(reason) {
    const me = state.me;
    const pay = me.payments;
    const sub = me.access.subscription;
    let plan = "quarter", provider = pay.yookassa ? "yookassa" : pay.stars ? "stars" : null;
    const perMonth = (p) => Math.round(p.price_rub / Math.max(1, Math.round(p.days / 30)));
    function render() {
      const plansHtml = me.plans.map((p) => {
        const disabled = provider === "stars" && p.code !== "month";
        const tag = p.code === "quarter" ? ' <span class="badge">под курс</span>' : p.code === "year" ? ' <span class="badge">выгоднее</span>' : "";
        const price = provider === "stars" ? (p.code === "month" ? `${pay.stars_price} ⭐️` : "—") : `${p.price_rub} ₽`;
        return `<button class="plan ${plan === p.code ? "on" : ""}" data-plan="${p.code}" ${disabled ? "disabled style='opacity:.4'" : ""}>
          <div><b>${p.title}</b>${tag}<small>${provider === "stars" ? "" : perMonth(p) + " ₽ в месяц"}</small></div><div class="price">${price}</div></button>`;
      }).join("");
      const providers = [pay.yookassa ? ["yookassa", "💳 Карта или СБП"] : null, pay.stars ? ["stars", "⭐️ Звёзды Telegram"] : null].filter(Boolean);
      return `<h2>Подписка «Добор»</h2>
        ${reason ? `<div class="notice small">${esc(reason)}</div>` : ""}
        ${sub ? `<div class="notice ok small">Подписка активна до ${new Date(sub.expires_at).toLocaleDateString("ru-RU")}${sub.auto_renew ? ", автопродление включено" : ", без автопродления"}.</div>` : ""}
        <div class="small muted" style="margin-bottom:10px">Дневник белка и воды, разбор еды, «не лезет еда», напоминания, отчёт для врача. Отмена в один клик.</div>
        ${providers.length ? `<div class="seg" id="prov" style="margin-bottom:10px">${providers.map(([c, t]) => `<button data-p="${c}" class="${provider === c ? "on" : ""}">${t}</button>`).join("")}</div>` : ""}
        ${plansHtml}
        ${provider === "yookassa" ? `
          ${pay.receipt_email_required ? '<div class="field mt"><label>Email для чека</label><input class="input" id="email" type="email" placeholder="name@mail.ru"></div>' : ""}
          <label class="check"><input type="checkbox" id="autopay"><span>Продлевать подписку автоматически. Предупредим за сутки до списания,
            отменить можно в любой момент в профиле. <a href="/legal/autopay" target="_blank">Условия</a></span></label>` : ""}
        ${provider === "stars" ? '<div class="small muted">Звёзды списываются раз в 30 дней, отменить можно в профиле или в настройках Telegram.</div>' : ""}
        ${provider ? '<button class="btn mt" id="pay">Перейти к оплате</button>' : `<div class="notice">Оплата скоро появится. Напишите нам: ${esc(me.support)}</div>`}`;
    }
    openSheet(render(), function bind(root) {
      $$("[data-plan]", root).forEach((b) => (b.onclick = () => { plan = b.dataset.plan; root.innerHTML = render(); bind(root); }));
      $$("#prov button", root).forEach((b) => (b.onclick = () => { provider = b.dataset.p; if (provider === "stars") plan = "month"; root.innerHTML = render(); bind(root); }));
      const payBtn = $("#pay", root);
      if (payBtn) payBtn.onclick = async () => {
        const body = { plan, provider, autopay_consent: !!($("#autopay", root) && $("#autopay", root).checked) };
        const email = $("#email", root);
        if (email) { if (!/^\S+@\S+\.\S+$/.test(email.value)) return toast("Укажите email для чека"); body.email = email.value.trim(); }
        payBtn.disabled = true;
        const res = await guarded(() => api("/api/subscription/checkout", { method: "POST", body }));
        payBtn.disabled = false;
        if (!res) return;
        if (res.type === "invoice" && tg) {
          tg.openInvoice(res.url, async (status) => {
            if (status === "paid") { haptic("ok"); closeSheet(); toast("Спасибо! Подписка оформлена"); setTimeout(reloadMe, 1500); }
          });
        } else {
          state.pendingPayment = true;
          if (tg) tg.openLink(res.url); else window.open(res.url, "_blank");
        }
      };
    });
  }

  // ---------- Прогресс ----------

  async function loadProgress() {
    const root = $("#tab-progress");
    root.innerHTML = '<div class="center muted mt2">Загрузка…</div>';
    const p = await guarded(() => api("/api/progress?days=60"));
    if (!p) return;
    const w = p.weights;
    const current = w.length ? w[w.length - 1].avg7 : p.start_weight_kg;
    const change = current != null && p.start_weight_kg ? r1(current - p.start_weight_kg) : 0;
    root.innerHTML = `<h1>Прогресс</h1>
      <div class="stats">
        <div class="stat"><b>${fmt(p.start_weight_kg)}</b><span>старт, кг</span></div>
        <div class="stat"><b>${current != null ? fmt(current) : "—"}</b><span>сейчас (ср. 7 дн.)</span></div>
        <div class="stat"><b>${fmt(p.target_weight_kg)}</b><span>цель, кг</span></div>
      </div>
      <div class="card mt"><div class="row space"><h3>Вес</h3><span class="badge ${change > 0 ? "warn" : ""}">${change > 0 ? "+" : ""}${fmt(change)} кг</span></div>
        ${w.length >= 2 ? weightChart(w, p.target_weight_kg) : '<div class="muted small">Отмечайте вес на вкладке «Сегодня» — здесь появится график. Смотрите на линию среднего: она сглаживает скачки воды.</div>'}
        ${w.length >= 2 ? '<div class="legend"><span><i style="background:var(--accent)"></i>среднее за 7 дней</span><span><i style="background:var(--hint)"></i>взвешивания</span></div>' : ""}
      </div>
      <div class="card"><div class="row space"><h3>Белок по дням</h3><span class="muted small">цель выполнена: ${p.protein_days_hit} из ${p.days_logged} дн.</span></div>
        ${p.daily.length ? proteinChart(p.daily.slice(-14), state.me.targets.protein_g, state.me.targets.protein_min_g) : '<div class="muted small">Пока нет записей.</div>'}
      </div>
      <div class="card"><h3>Талия</h3>
        <div class="row"><input class="input grow" id="waist" type="number" inputmode="decimal" placeholder="Обхват талии, см"><button class="btn small" id="waist-save">Сохранить</button></div>
        <div class="muted small mt">${waistLine(p.body)}</div>
      </div>`;
    $("#waist-save", root).onclick = async () => {
      const v = parseFloat(($("#waist", root).value || "").replace(",", "."));
      if (isNaN(v)) return toast("Введите обхват в сантиметрах");
      const res = await guarded(() => api("/api/body", { method: "POST", body: { waist_cm: v } }));
      if (res) { haptic("ok"); toast("Сохранено"); loadProgress(); }
    };
  }

  function waistLine(body) {
    const ws = body.filter((b) => b.waist_cm);
    if (!ws.length) return "Измеряйте раз в неделю на уровне пупка — талия часто уходит, даже когда вес стоит.";
    const first = ws[0], last = ws[ws.length - 1];
    return ws.length > 1 ? `${fmt(first.waist_cm)} → ${fmt(last.waist_cm)} см (${fmt(last.waist_cm - first.waist_cm)} см)` : `Последний замер: ${fmt(last.waist_cm)} см`;
  }

  function weightChart(points, target) {
    const W = 320, H = 150, P = 24;
    const vals = points.flatMap((p) => [p.weight, p.avg7]).concat(target ? [target] : []);
    let min = Math.min(...vals), max = Math.max(...vals);
    if (max - min < 2) { min -= 1; max += 1; }
    const t0 = new Date(points[0].date).getTime(), t1 = new Date(points[points.length - 1].date).getTime() || t0 + 1;
    const x = (d) => P + ((new Date(d).getTime() - t0) / Math.max(t1 - t0, 1)) * (W - 2 * P);
    const y = (v) => H - P + 6 - ((v - min) / (max - min)) * (H - 2 * P);
    const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.avg7).toFixed(1)}`).join(" ");
    const dots = points.map((p) => `<circle cx="${x(p.date).toFixed(1)}" cy="${y(p.weight).toFixed(1)}" r="2.5" fill="var(--hint)" opacity=".6"/>`).join("");
    const tgt = target && target >= min && target <= max ? `<line x1="${P}" x2="${W - P}" y1="${y(target)}" y2="${y(target)}" stroke="var(--accent)" stroke-dasharray="4 4" opacity=".5"/>
      <text x="${W - P}" y="${y(target) - 4}" font-size="10" text-anchor="end" fill="var(--accent)">цель ${fmt(target)}</text>` : "";
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="График веса">
      <text x="2" y="${y(max) + 4}" font-size="10" fill="var(--hint)">${fmt(max)}</text><text x="2" y="${y(min) + 4}" font-size="10" fill="var(--hint)">${fmt(min)}</text>
      ${tgt}${dots}<path d="${line}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  }

  function proteinChart(days, target, minTarget) {
    const W = 320, H = 130, P = 18, n = days.length;
    const max = Math.max(target || 0, ...days.map((d) => d.protein)) * 1.1 || 1;
    const bw = (W - 2 * P) / n;
    const y = (v) => H - P - (v / max) * (H - 2 * P);
    const bars = days.map((d, i) => {
      const ok = d.protein >= (minTarget || target);
      const h = Math.max(2, H - P - y(d.protein));
      return `<rect x="${(P + i * bw + bw * 0.15).toFixed(1)}" y="${y(d.protein).toFixed(1)}" width="${(bw * 0.7).toFixed(1)}" height="${h.toFixed(1)}" rx="3"
        fill="${ok ? "var(--accent)" : "var(--accent-soft)"}"/>` +
        (n <= 14 ? `<text x="${(P + i * bw + bw / 2).toFixed(1)}" y="${H - 4}" font-size="9" text-anchor="middle" fill="var(--hint)">${+d.date.slice(8)}</text>` : "");
    }).join("");
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Белок по дням">
      <line x1="${P}" x2="${W - P}" y1="${y(target)}" y2="${y(target)}" stroke="var(--accent)" stroke-dasharray="4 4" opacity=".6"/>${bars}</svg>
      <div class="legend"><span><i style="background:var(--accent)"></i>не меньше минимума (${minTarget} г)</span><span><i style="background:var(--accent-soft)"></i>меньше</span></div>`;
  }

  // ---------- Профиль ----------

  function renderProfile() {
    const root = $("#tab-profile");
    const me = state.me, t = me.targets, rem = me.reminders, a = me.access, pr = me.profile;
    const goal = (GOALS.find((g) => g[0] === pr.goal_mode) || GOALS[0])[1];
    const hours = (from, to, sel) => Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => `<option value="${h}" ${h === sel ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("");
    let subHtml;
    if (a.subscription) {
      const s = a.subscription;
      subHtml = `<div>Подписка до <b>${new Date(s.expires_at).toLocaleDateString("ru-RU")}</b> (${s.provider === "stars" ? "звёзды" : "карта/СБП"})</div>
        <div class="muted small">${s.auto_renew ? "Автопродление включено" : "Автопродление выключено — списаний не будет"}</div>
        ${s.auto_renew ? '<button class="btn secondary mt" id="cancel-sub">Отменить автопродление</button>' : '<button class="btn mt" id="plans">Продлить</button>'}`;
    } else if (a.trial_active) {
      subHtml = `<div>Пробный период до <b>${new Date(a.trial_ends_at).toLocaleDateString("ru-RU")}</b></div><button class="btn mt" id="plans">Посмотреть тарифы</button>`;
    } else {
      subHtml = `<div>Подписки нет</div><button class="btn mt" id="plans">Оформить подписку</button>`;
    }
    root.innerHTML = `<h1>Профиль</h1>
      <div class="card"><div class="row space"><h3>Ориентиры на день</h3><button class="btn ghost small" id="edit-profile">Изменить</button></div>
        <div class="small muted" style="margin-bottom:8px">${esc(goal)}</div>
        <div class="stats">
          <div class="stat"><b>${t.protein_g} г</b><span>белок</span></div>
          <div class="stat"><b>${fmt(t.water_ml / 1000)} л</b><span>вода</span></div>
          <div class="stat"><b>${t.fiber_g} г</b><span>клетчатка</span></div>
        </div>
        <div class="small muted mt">Калории: коридор ${t.kcal_min}–${t.kcal_max} ккал. Минимум белка — ${t.protein_min_g} г.</div></div>
      <div class="card"><h3>Подписка</h3>${subHtml}</div>
      <div class="card"><h3>Напоминания в боте</h3>
        <label class="check"><input type="checkbox" id="rem-on" ${rem.enabled ? "checked" : ""}><span>Присылать напоминания</span></label>
        <div class="row"><div class="field grow"><label>Проверка белка</label><select class="input" id="rem-protein">${hours(8, 22, rem.protein_check_hour)}</select></div>
          <div class="field grow"><label>Итог дня</label><select class="input" id="rem-evening">${hours(12, 23, rem.evening_summary_hour)}</select></div></div>
        <div class="field"><label>Своё напоминание раз в неделю (текст любой)</label><input class="input" id="rem-text" maxlength="120" placeholder="Например: взвеситься и замерить талию" value="${esc(rem.custom_text || "")}"></div>
        <div class="row"><select class="input grow" id="rem-day">${WEEKDAYS.map((d, i) => `<option value="${i}" ${rem.custom_weekday === i ? "selected" : ""}>${d}</option>`).join("")}</select>
          <select class="input grow" id="rem-hour">${hours(6, 23, rem.custom_hour == null ? 10 : rem.custom_hour)}</select></div>
        <button class="btn secondary mt" id="rem-save">Сохранить напоминания</button></div>
      <div class="card"><h3>Отчёт для врача</h3><div class="small muted">Дневник питания, веса и самочувствия за 30 дней одним файлом — его можно распечатать или показать врачу.</div>
        <button class="btn secondary mt" id="report">${tg ? "Прислать файл в Telegram" : "Открыть отчёт"}</button></div>
      <div class="card small"><h3>Документы и помощь</h3>
        <div><a href="/legal/offer" target="_blank">Оферта</a> · <a href="/legal/privacy" target="_blank">Политика обработки данных</a> · <a href="/legal/consent" target="_blank">Согласие</a></div>
        <div class="mt muted">Поддержка: ${esc(me.support)}</div>
        <div class="mt muted">«Добор» не является медицинской услугой и не заменяет консультацию врача.</div>
        <button class="btn danger mt" id="delete-me">Удалить все мои данные</button></div>`;

    $("#edit-profile", root).onclick = openProfileEditor;
    const plans = $("#plans", root); if (plans) plans.onclick = () => openPaywall();
    const cancel = $("#cancel-sub", root);
    if (cancel) cancel.onclick = async () => {
      if (!(await confirmDialog("Отключить автопродление? Доступ сохранится до конца оплаченного срока."))) return;
      const res = await guarded(() => api("/api/subscription/cancel", { method: "POST" }));
      if (res) { state.me = res.me; toast("Автопродление отключено"); renderProfile(); }
    };
    $("#rem-save", root).onclick = async () => {
      const body = {
        enabled: $("#rem-on", root).checked,
        protein_check_hour: +$("#rem-protein", root).value,
        evening_summary_hour: +$("#rem-evening", root).value,
        custom_text: $("#rem-text", root).value.trim() || null,
        custom_weekday: +$("#rem-day", root).value,
        custom_hour: +$("#rem-hour", root).value,
        tz_offset_min: -new Date().getTimezoneOffset(),
      };
      const me2 = await guarded(() => api("/api/reminders", { method: "PUT", body }));
      if (me2) { state.me = me2; haptic("ok"); toast("Напоминания сохранены"); }
    };
    $("#report", root).onclick = async () => {
      if (tg) {
        const ok = await guarded(() => api("/api/report/send?days=30", { method: "POST" }));
        if (ok) toast("Файл отправлен в чат с ботом");
      } else {
        const html = await guarded(() => api("/api/report?days=30"));
        if (html) { const w = window.open(); if (w) { w.document.write(html); w.document.close(); } }
      }
    };
    $("#delete-me", root).onclick = async () => {
      if (!(await confirmDialog("Удалить все ваши данные без возможности восстановления? Автопродление будет отменено."))) return;
      const ok = await guarded(() => api("/api/me", { method: "DELETE" }));
      if (ok) {
        if (tg) tg.close();
        else { document.body.innerHTML = '<div class="screen center"><h2>Данные удалены</h2><p class="muted">Спасибо, что были с нами.</p></div>'; }
      }
    };
  }

  function openProfileEditor() {
    const pr = state.me.profile;
    const ed = { goal_mode: pr.goal_mode, sex: pr.sex, age: pr.age, height_cm: pr.height_cm, weight_kg: lastWeight() || pr.start_weight_kg, target_weight_kg: pr.target_weight_kg, activity: pr.activity, restrictions: pr.restrictions.slice() };
    function render() {
      const labels = state.me.restriction_labels;
      return `<h2>Параметры</h2>
        <div class="field"><label>Цель</label><select class="input" id="e-goal">${GOALS.map(([c, t]) => `<option value="${c}" ${ed.goal_mode === c ? "selected" : ""}>${t}</option>`).join("")}</select></div>
        <div class="field"><label>Пол</label><div class="seg" id="e-sex"><button data-v="f" class="${ed.sex === "f" ? "on" : ""}">Женский</button><button data-v="m" class="${ed.sex === "m" ? "on" : ""}">Мужской</button></div></div>
        <div class="row"><div class="field grow"><label>Возраст</label><input class="input" id="e-age" type="number" value="${esc(ed.age)}"></div>
          <div class="field grow"><label>Рост, см</label><input class="input" id="e-height" type="number" value="${esc(ed.height_cm)}"></div></div>
        <div class="row"><div class="field grow"><label>Вес сейчас, кг</label><input class="input" id="e-weight" type="number" value="${esc(ed.weight_kg)}"></div>
          <div class="field grow"><label>Желаемый вес, кг</label><input class="input" id="e-target" type="number" value="${esc(ed.target_weight_kg)}"></div></div>
        <div class="field"><label>Активность</label><div class="seg" id="e-act">${ACTIVITY.map(([c, t]) => `<button data-v="${c}" class="${ed.activity === c ? "on" : ""}">${t}</button>`).join("")}</div></div>
        <div class="field"><label>Не ем</label><div class="row wrap">${Object.keys(labels).map((k) => `<button class="chip ${ed.restrictions.includes(k) ? "on" : ""}" data-r="${k}">${labels[k]}</button>`).join("")}</div></div>
        <button class="btn mt" id="e-save">Пересчитать и сохранить</button>`;
    }
    openSheet(render(), function bind(root) {
      const read = () => {
        const n = (id) => parseFloat(($(id, root).value || "").replace(",", "."));
        ed.goal_mode = $("#e-goal", root).value; ed.age = n("#e-age"); ed.height_cm = n("#e-height"); ed.weight_kg = n("#e-weight"); ed.target_weight_kg = n("#e-target");
      };
      $$("#e-sex button", root).forEach((b) => (b.onclick = () => { read(); ed.sex = b.dataset.v; root.innerHTML = render(); bind(root); }));
      $$("#e-act button", root).forEach((b) => (b.onclick = () => { read(); ed.activity = b.dataset.v; root.innerHTML = render(); bind(root); }));
      $$("[data-r]", root).forEach((b) => (b.onclick = () => {
        const r = b.dataset.r;
        ed.restrictions = ed.restrictions.includes(r) ? ed.restrictions.filter((x) => x !== r) : ed.restrictions.concat(r);
        b.classList.toggle("on");
      }));
      $("#e-save", root).onclick = async () => {
        read();
        const me = await guarded(() => api("/api/profile", { method: "PUT", body: profileBody(ed) }));
        if (me) {
          state.me = me; haptic("ok"); closeSheet();
          (me.notes || []).forEach((n) => toast(n));
          if (!(me.notes || []).length) toast("Ориентиры пересчитаны");
          await loadDay(); renderProfile();
        }
      };
    });
  }

  function lastWeight() {
    return state.day && state.day.body && state.day.body.weight_kg;
  }

  init();
})();
