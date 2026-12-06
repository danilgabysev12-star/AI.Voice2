/* AI.Voice — vanilla PWA client (no external deps, no browser speech synthesis) */
(() => {
  'use strict';

  const API = (window.DVOICE_API || '').replace(/\/$/, '');

  /* ---------------- AUTH SWITCH ----------------
     One flag for the whole product, mirroring backend/app/config.py.

       false (current, free tier) — the page opens the working cabinet as the
             built-in guest administrator: no login modal, no redirects to a
             login screen, no session drops when a free hosting instance
             sleeps, restarts or answers 502/503.

       true  — the original mandatory authorization comes back. Every login /
             registration / verification / password function below is intact
             and simply starts being used again.

     Switching to a dedicated server is therefore one edit here plus one env
     variable (AUTH_ENABLED=true) on the backend. */
  const AUTH_ENABLED = false;

  /* The guest administrator the page shows while auth is off. The backend
     replaces it with the real SUPER_ADMIN row as soon as /api/auth/me answers;
     this local copy only guarantees an instant, non-empty cabinet while a free
     instance is still waking up. */
  const DEMO_USER = {
    id: 0,
    phone: '79241628305',
    role: 'SUPER_ADMIN',
    display_name: 'Демо-кабинет',
    created_at: '',
    is_superadmin: true,
    is_banned: false
  };
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---------------- durable browser storage ----------------
     Everything the user typed or chose lives in localStorage forever. It is
     never cleared on tab close, reload, Render 502/503 wake-ups or network
     errors — only the explicit «Выйти» button removes the auth keys.
     Canonical keys are aivoice_token / aivoice_user / aivoice_draft_settings;
     the legacy dv_* keys are mirrored for backwards compatibility. */
  const AUTH_KEYS = [
    'dv_token', 'dv_user', 'dv_entitlements', 'dv_logged_in',
    'aivoice_token', 'aivoice_user', 'aivoice_entitlements', 'aivoice_logged_in'
  ];
  /* «Выйти» removes only the session, never the profile cache. The cabinet
     itself (draft + users.settings_json) stays attached to the account. */
  const SESSION_KEYS = ['dv_token', 'aivoice_token', 'dv_logged_in', 'aivoice_logged_in'];
  const DRAFT_KEY = 'aivoice_draft_settings';
  const STORAGE_MIRROR = {
    dv_token: 'aivoice_token',
    dv_user: 'aivoice_user',
    dv_entitlements: 'aivoice_entitlements',
    dv_logged_in: 'aivoice_logged_in'
  };

  function lsGet(key, fallback = '') {
    try {
      const value = localStorage.getItem(key);
      if (value != null) return value;
      const alias = STORAGE_MIRROR[key];
      if (alias) {
        const mirrored = localStorage.getItem(alias);
        if (mirrored != null) return mirrored;
      }
      return fallback;
    } catch (_) { return fallback; }
  }
  function lsSet(key, value) {
    try { localStorage.setItem(key, String(value)); } catch (_) { /* private mode */ }
    const alias = STORAGE_MIRROR[key];
    if (alias) {
      try { localStorage.setItem(alias, String(value)); } catch (_) { /* private mode */ }
    }
  }
  function lsRemove(key) {
    try { localStorage.removeItem(key); } catch (_) { /* private mode */ }
    const alias = STORAGE_MIRROR[key];
    if (alias) {
      try { localStorage.removeItem(alias); } catch (_) { /* private mode */ }
    }
  }
  function lsGetJSON(key, fallback) {
    try {
      let raw = localStorage.getItem(key);
      if (!raw) {
        const alias = STORAGE_MIRROR[key];
        if (alias) raw = localStorage.getItem(alias);
      }
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      return parsed == null ? fallback : parsed;
    } catch (_) { return fallback; }
  }
  function lsSetJSON(key, value) {
    const raw = JSON.stringify(value);
    try { localStorage.setItem(key, raw); } catch (_) { /* private mode */ }
    const alias = STORAGE_MIRROR[key];
    if (alias) {
      try { localStorage.setItem(alias, raw); } catch (_) { /* private mode */ }
    }
  }
  function lsNumber(key, fallback) {
    const value = Number(lsGet(key, ''));
    return Number.isFinite(value) ? value : fallback;
  }
  // Natural pace for the studio voice is 1.0x. The old 1.1x-1.12x default made
  // the delivery sound rushed and jerky, so stored/cloud values from that era
  // are migrated once to 1.0 instead of being replayed forever.
  const NATURAL_SPEED = 1.0;
  function naturalSpeed(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return NATURAL_SPEED;
    if (num > NATURAL_SPEED && num <= 1.12) return NATURAL_SPEED;
    return Math.min(1.45, Math.max(NATURAL_SPEED, num));
  }
  function readCachedUser() {
    const user = lsGetJSON('aivoice_user', null) || lsGetJSON('dv_user', null);
    return user && typeof user === 'object' && user.phone ? user : null;
  }

  /* Copy legacy dv_* auth keys to the canonical aivoice_* names once, without
     ever deleting the originals. Runs before any autosave handler is attached. */
  function migrateLegacyStorage() {
    try {
      Object.keys(STORAGE_MIRROR).forEach((legacy) => {
        const canonical = STORAGE_MIRROR[legacy];
        const oldValue = localStorage.getItem(legacy);
        const newValue = localStorage.getItem(canonical);
        if (oldValue != null && newValue == null) localStorage.setItem(canonical, oldValue);
        else if (newValue != null && oldValue == null) localStorage.setItem(legacy, newValue);
      });
    } catch (_) { /* private mode: nothing to migrate */ }
  }
  function readCachedShare() {
    const saved = lsGetJSON('dv_share_demos', null);
    const out = { mockup: null, vip: null };
    if (saved && typeof saved === 'object') {
      ['mockup', 'vip'].forEach((kind) => {
        const item = saved[kind];
        if (item && item.url) out[kind] = item;
      });
    }
    return out;
  }

  const FALLBACK_SERVICES = [
    { id: 'trial', title: 'Тест-драйв AI.Voice', subtitle: '1 тестовый звонок · 1 линия · строго 1 раз на номер', price: 0, unit: 'раз', kind: 'trial', badge: 'Бесплатно · 1 раз', features: ['1 тестовый звонок', 'Строго 1 раз на номер', '1 активная линия', 'Живой нейроголос и отчёт'] },
    { id: 'freelancer', title: 'Тариф «Фрилансер»', subtitle: 'До 10 звонков в день · 1 активная линия', price: 2990, unit: 'мес', kind: 'tariff', calls_per_day: 10, lines: 1, badge: 'Старт', features: ['До 10 звонков в день', '1 активная линия', 'Живой нейроголос', 'Отчёты и расшифровки'] },
    { id: 'business', title: 'Тариф «Бизнес Pro»', subtitle: 'До 50 звонков в день · до 2 одновременных звонков', price: 7900, unit: 'мес', kind: 'tariff', calls_per_day: 50, lines: 2, badge: 'Хит', features: ['До 50 звонков в день', 'До 2 одновременных звонков', 'Живой поиск в сети', 'ИИ-резюме'] },
    { id: 'enterprise', title: 'Тариф «Enterprise Premium»', subtitle: 'До 250 звонков в день · до 5 одновременных звонков', price: 19900, unit: 'мес', kind: 'tariff', calls_per_day: 250, lines: 5, badge: 'Premium', features: ['До 250 звонков в день', 'До 5 одновременных звонков', 'Приоритет и аналитика'] },
    { id: 'mockups', title: 'Шаблонные демо-макеты', subtitle: 'Визуальный шаблон без рабочего функционала', price: 45, unit: 'шт.', kind: 'template', badge: '1–25 шт.', quantity: { min: 1, max: 25, label: 'шт.' }, features: ['45 ₽ за 1 шт.', '1–25 шт. в заказе', 'Без рабочего функционала'] },
    { id: 'texts', title: 'Шаблонные личные тексты', subtitle: 'Тексты под ваш бизнес', price: 25, unit: 'шт.', kind: 'template', badge: '1–25 шт.', quantity: { min: 1, max: 25, label: 'шт.' }, features: ['25 ₽ за 1 шт.', '1–25 шт. в заказе', 'Под нишу и город'] },
    { id: 'combo_template', title: 'Комбо: Демо-макет + Личный текст', subtitle: 'Комплект из макета и текста', price: 60, compare_at: 70, unit: 'комплект', kind: 'combo', badge: 'Выгода 10 ₽', quantity: { min: 1, max: 25, label: 'комплект' }, features: ['60 ₽ за комплект', '1–25 комплектов', 'Макет + личный текст'] },
    { id: 'leads100', title: 'База тёплых лидов 2ГИС', subtitle: '100 компаний', price: 990, unit: 'раз', kind: 'service', badge: '100 компаний', features: ['100 компаний 2ГИС', 'Ниша и город на выбор', 'Выгрузка в таблицу'] },
    { id: 'geo_audit', title: 'Гео-аудит и упаковка карточки 2ГИС / Яндекс', subtitle: 'Аудит + упаковка', price: 2490, unit: 'раз', kind: 'service', features: ['Аудит карточки', 'Категории и описания', 'Проверка модерации'] },
    { id: 'scripts10', title: 'Готовые скрипты для ИИ-звонков', subtitle: '10 ниш', price: 790, unit: 'раз', kind: 'service', badge: '10 ниш', features: ['10 готовых сценариев', 'Возражения и офферы', 'Адаптация под ИИ'] },
    { id: 'combo_quick', title: 'Комбо: Быстрый старт', subtitle: '50 лидов 2ГИС + 25 демо-макетов + 25 текстов', price: 1890, compare_at: 2245, unit: 'раз', kind: 'combo', badge: 'Выгода 355 ₽', features: ['50 лидов 2ГИС', '25 демо-макетов', '25 личных текстов'] },
    { id: 'combo_scale', title: 'Комбо: Масштабирование', subtitle: '«Фрилансер» + упаковка 2ГИС + 25 макетов + 25 текстов', price: 7490, compare_at: 9140, unit: 'раз', kind: 'combo', badge: 'Выгода 1 650 ₽', features: ['«Фрилансер» на месяц', 'Упаковка 2ГИС', '25 макетов и текстов'] }
  ];

  const FALLBACK_BANKS = ['Сбербанк', 'Т-Банк', 'Альфа-Банк', 'ВТБ', 'Райффайзен', 'Другой банк'];

  const FALLBACK_OPENINGS = [
    {
      id: 'manager_male',
      label: 'Менеджер Алексей · демо-сайт',
      text: 'Алло, здравствуйте! Меня Алексей зовут — я из веб-студии. Посмотрел вашу компанию на картах... у вас отличные отзывы, но пока нет сайта! Мы уже собрали бесплатный пример под вашу сферу — давайте скину ссылку в Вотсап, посмотрите без обязательств?',
      text_en: "Hello! My name is Alex, I'm a manager at a web studio. We looked up your company on the maps — great reviews, but no modern website yet. We've already built a free demo site for your niche — can I send you the link on WhatsApp so you can take a look, no strings attached?"
    },
    {
      id: 'manager_female',
      label: 'Менеджер Анна · демо-сайт',
      text: 'Алло, здравствуйте! Меня Анна зовут, я менеджер веб-студии. Мы вашу компанию на картах посмотрели — у вас отличные отзывы, но пока нет современного сайта. Мы уже собрали бесплатный макет под вашу нишу — давайте скину ссылку в WhatsApp, посмотрите без обязательств?',
      text_en: "Hello! My name is Anna, I'm a manager at a web studio. We looked up your company on the maps — great reviews, but no modern website yet. We've already built a free demo site for your niche — can I send you the link on WhatsApp so you can take a look, no strings attached?"
    },
    {
      id: 'sales_web',
      label: 'Продажа сайтов и ИИ',
      text: 'Добрый день! Это Евгений, студия веб-разработки и AI Voice. Увидел вашу компанию на картах — подскажите, вам сейчас актуальны новые заявки из интернета или новый современный сайт?',
      text_en: 'Hi there! This is Chris from AI Voice Studio. I came across your business online — quick question, are you currently looking to bring in more leads with a modern website or AI voice assistant?'
    },
    {
      id: 'sales_ai',
      label: 'ИИ-услуги для бизнеса',
      text: 'Добрый день! Это Евгений, студия веб-разработки и AI Voice. Увидел вашу компанию на картах — скажите, вам интересно, чтобы сайт и ИИ-ассистент сами принимали заявки и отвечали клиентам круглосуточно?',
      text_en: 'Hi there! This is Chris from AI Voice Studio. I saw your company online — would you be interested in a website and an AI assistant that take requests and answer customers around the clock?'
    },
    {
      id: 'cold',
      label: 'Холодный обзвон',
      text: 'Здравствуйте! Меня зовут Алексей, компания AI.Voice. Удобно две минуты? Я звоню по поводу автоматизации звонков вашим клиентам.',
      text_en: "Hello! My name is Chris from AI Voice. Do you have two minutes? I'm calling about automating calls to your customers."
    },
    {
      id: 'warm',
      label: 'Тёплый лид',
      text: 'Здравствуйте! Это AI.Voice. Вы интересовались тарифами на ИИ-звонки — коротко расскажу, что подойдёт под вашу задачу.',
      text_en: 'Hello! This is AI Voice. You asked about our AI calling plans — let me briefly walk you through what fits your goals.'
    },
    {
      id: 'callback',
      label: 'Возврат клиента',
      text: 'Добрый день! Алексей, AI.Voice. Вы оставляли заявку — удобно сейчас обсудить детали?',
      text_en: 'Hi there! This is Chris from AI Voice. You left a request last week — is now a good time to go over the details?'
    },
    {
      id: 'inbound',
      label: 'Входящий / сервис',
      text: 'Здравствуйте! AI.Voice на связи. Слушаю вас — чем могу помочь?',
      text_en: "Hello! AI Voice here. I'm listening — how can I help?"
    },
    {
      id: 'followup',
      label: 'После презентации',
      text: 'Здравствуйте! Это AI.Voice. Мы показывали вам демо на прошлой встрече — подскажите, какие вопросы остались?',
      text_en: 'Hello! This is AI Voice. We showed you a demo at our last meeting — what questions are still open?'
    }
  ];

  /* Sentence-level RU <-> EN dictionary for a *custom* opening phrase. Preset
     scripts are translated by their own text_en field; this keeps a hand-typed
     script in sync with the RU/EN switch without a translation round-trip. */
  const SCRIPT_I18N = {
    'Здравствуйте!': 'Hello!',
    'Добрый день!': 'Good afternoon!',
    'Добрый вечер!': 'Good evening!',
    'Доброе утро!': 'Good morning!',
    'Это Евгений, студия веб-разработки и AI Voice.': 'This is Chris from AI Voice Studio.',
    'Это Евгений из студии веб-разработки.': 'This is Chris from the web studio.',
    'Увидел вашу компанию на картах — подскажите, вам сейчас актуальны новые заявки из интернета или новый современный сайт?': 'I came across your business online — quick question, are you currently looking to bring in more leads with a modern website?',
    'Удобно говорить?': 'Is now a good time to talk?',
    'Удобно две минуты?': 'Do you have two minutes?',
    'Спасибо за ваше время.': 'Thanks for your time.',
    'Хорошего дня!': 'Have a good day!'
  };
  const I18N_SCRIPT_EN = Object.assign({}, SCRIPT_I18N);
  const I18N_SCRIPT_RU = Object.fromEntries(Object.entries(SCRIPT_I18N).map(([ru, en]) => [en, ru]));


  const state = {
    // Demo cabinet: never resume a stored JWT. The guest session lives in
    // memory only, so switching AUTH_ENABLED back to true always starts at the
    // login form instead of inheriting an administrator session.
    token: AUTH_ENABLED ? lsGet('aivoice_token', lsGet('dv_token', '')) : '',
    lang: lsGet('dv_lang', 'ru') === 'en' ? 'en' : 'ru',
    // A cached profile is only trusted together with a token: after «Выйти» the
    // window shows the login form while the profile copy stays on disk.
    user: AUTH_ENABLED
      ? (lsGet('aivoice_token', lsGet('dv_token', '')) ? readCachedUser() : null)
      : Object.assign({}, DEMO_USER),
    entitlements: AUTH_ENABLED ? lsGetJSON('dv_entitlements', null) : null,
    authExpired: false,
    meta: null,
    catalog: { services: FALLBACK_SERVICES, banks: FALLBACK_BANKS, sbp_phone: '+7 924 162-83-05', max_quantity: 25 },
    openings: FALLBACK_OPENINGS,
    opening: lsGet('dv_opening', 'manager_male'),
    voices: [],
    voiceLibrary: [],
    deviceId: '',
    tab: 'home',
    authMode: 'login',
    verification: { id: '', provider: '', poll: 0, codeSent: false },
    pendingOrder: null,
    supportSession: lsGet('dv_support_session', ''),
    supportBusy: false,
    order: { service: null, bank: null, order: null, quantity: 1 },
    voice: {
      key: lsGet('dv_voice_key', 'eugene'),
      rate: lsNumber('dv_voice_rate', -3),
      pitch: lsNumber('dv_voice_pitch', -2),
      speed: naturalSpeed(lsNumber('dv_voice_speed', NATURAL_SPEED))
    },
    speaker: {
      style: lsGet('dv_speaker_style', 'live'),
      autoBreath: lsGet('dv_auto_breath', '1') !== '0',
      profile: null,
      catalog: [],
      slots: [],
      selectedVoice: 'ru_male'
    },
    dial: {
      lines: [],
      active: 1,
      plan: null,
      limit: 1,
      numbers: [],
      queue: [],
      running: false,
      timer: 0,
      mode: lsGet('dv_call_mode', 'phone') === 'sim' ? 'sim' : 'phone',
      phonePoll: 0,
      phonePollBusy: false
    },
    share: readCachedShare(),
    demoHistory: lsGetJSON('dv_demo_history', []),
    transcriptHistory: lsGetJSON('dv_transcript_history', []),
    audio: { el: null, url: '', line: 0, token: 0, text: '', cache: new Map(), provider: '', engine: '', noise: null, lastError: '', fresh: false },
    reports: { outcome: 'all', tag: 'all', loaded: false, calls: [] },
    currentCall: null,
    vip: { loaded: false },
    typing: { token: 0 },
    mic: { recognition: null, line: 0 },
    adminLoaded: false,
    heroTimerId: 0,
    toastTimer: 0
  };

  /* Fields saved on every input/change and restored on DOMContentLoaded. */
  if (!Array.isArray(state.demoHistory)) state.demoHistory = [];
  if (!Array.isArray(state.transcriptHistory)) state.transcriptHistory = [];

  const PERSIST_FIELDS = new Set([
    'numbersInput', 'callOpening', 'voiceSelect', 'voiceSpeed',
    'regionSelect', 'ttsToggle', 'knowledgeInput', 'abScriptA', 'abScriptB', 'abEnabled',
    'supportPrompt', 'callPrompt', 'mockupName', 'mockupNiche', 'mockupAccent',
    'mockupClientPhone', 'vipKind', 'vipName', 'vipNiche', 'vipAccent', 'vipBrief',
    'vipClientPhone'
  ]);

  function fieldStorageKey(id) { return `dv_field_${id}`; }
  function openingStorageKey(lang) { return `dv_opening_text_${lang === 'en' ? 'en' : 'ru'}`; }

  function persistField(el) {
    if (!el || !el.id || !PERSIST_FIELDS.has(el.id)) return;
    // Hard rule: a password value never reaches localStorage. Only a signed
    // JWT (aivoice_token) is stored, and it carries no credentials.
    if (el.type === 'password') return;
    if (el.type === 'checkbox') lsSet(fieldStorageKey(el.id), el.checked ? '1' : '0');
    else lsSet(fieldStorageKey(el.id), el.value);
  }

  function saveOpeningForLang(lang) {
    const el = document.getElementById('callOpening');
    if (!el) return;
    const value = String(el.value || '');
    if (value.trim()) lsSet(openingStorageKey(lang || state.lang), value);
  }

  function restoreOpeningForLang(lang) {
    const el = document.getElementById('callOpening');
    if (!el) return false;
    const value = lsGet(openingStorageKey(lang || state.lang), '');
    if (!value) return false;
    el.value = value;
    return true;
  }

  function restorePersistedFields() {
    // 1) Full draft snapshot first (aivoice_draft_settings): templates, prompt,
    //    voice, language and the phone list as one human-readable document.
    restoreDraftSettings();
    // 2) Per-field copies override the snapshot — they are written on every
    //    keystroke, so they are always the freshest values on this device.
    PERSIST_FIELDS.forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      const raw = lsGet(fieldStorageKey(id), null);
      if (raw == null) return;
      if (el.type === 'checkbox') el.checked = raw === '1';
      else if (el.tagName === 'SELECT') {
        if (Array.from(el.options).some((option) => option.value === raw)) el.value = raw;
      } else el.value = raw;
    });
    // The opening phrase is stored separately per interface language, so a
    // custom RU script is not translated away and vice versa.
    if (!restoreOpeningForLang(state.lang)) {
      const preset = (state.openings || []).find((item) => item.id === state.opening);
      const field = document.getElementById('callOpening');
      if (field && preset && !field.value) field.value = openingText(preset, state.lang);
    }
    const select = document.getElementById('voiceSelect');
    if (select && state.voice.key && Array.from(select.options).some((option) => option.value === state.voice.key)) {
      select.value = state.voice.key;
    }
  }

  /* ---------------- full draft snapshot (aivoice_draft_settings) ---------------- */
  function readDraftSettings() {
    const draft = lsGetJSON(DRAFT_KEY, null);
    return draft && typeof draft === 'object' ? draft : null;
  }

  function restoreDraftSettings() {
    const draft = readDraftSettings();
    if (!draft) return false;
    const fields = draft.fields && typeof draft.fields === 'object' ? draft.fields : {};
    Object.keys(fields).forEach((id) => {
      const el = document.getElementById(id);
      if (!el || !PERSIST_FIELDS.has(id)) return;
      if (el.type === 'checkbox') el.checked = fields[id] === true || fields[id] === '1' || fields[id] === 'true';
      else if (el.tagName === 'SELECT') {
        const value = String(fields[id]);
        if (Array.from(el.options).some((option) => option.value === value)) el.value = value;
      } else el.value = String(fields[id] == null ? '' : fields[id]);
    });
    const voice = draft.voice && typeof draft.voice === 'object' ? draft.voice : null;
    if (voice) {
      if (voice.key) state.voice.key = String(voice.key);
      if (Number.isFinite(Number(voice.rate))) state.voice.rate = Number(voice.rate);
      if (Number.isFinite(Number(voice.pitch))) state.voice.pitch = Number(voice.pitch);
      if (Number.isFinite(Number(voice.speed))) state.voice.speed = naturalSpeed(voice.speed);
    }
    if (draft.lang === 'en' || draft.lang === 'ru') state.lang = draft.lang;
    if (draft.opening) state.opening = String(draft.opening);
    return true;
  }

  function collectDraftSettings() {
    const fields = {};
    PERSIST_FIELDS.forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      if (el.type === 'password') return; // never store credentials, even by accident
      fields[id] = el.type === 'checkbox' ? Boolean(el.checked) : String(el.value == null ? '' : el.value);
    });
    return {
      version: 1,
      updated_at: new Date().toISOString(),
      lang: state.lang,
      opening: state.opening,
      voice: {
        key: state.voice.key,
        rate: state.voice.rate,
        pitch: state.voice.pitch,
        speed: state.voice.speed
      },
      fields
    };
  }

  function saveDraftSettings() {
    // Never touch auth keys here: a partial draft must not look like a logout.
    lsSetJSON(DRAFT_KEY, collectDraftSettings());
  }

  function bindFieldPersistence() {
    const handler = (event) => {
      const el = event.target;
      if (!el || !el.id || !PERSIST_FIELDS.has(el.id)) return;
      persistField(el);
      if (el.id === 'callOpening') saveOpeningForLang(state.lang);
      if (el.id === 'voiceSelect') readVoiceControls();
      saveDraftSettings();
      scheduleStateSync();
    };
    document.addEventListener('input', handler, true);
    document.addEventListener('change', handler, true);
    window.addEventListener('beforeunload', () => {
      PERSIST_FIELDS.forEach((id) => persistField(document.getElementById(id)));
      saveOpeningForLang(state.lang);
      saveDraftSettings();
    });
  }

  function persistSession() {
    // Demo cabinet: nothing about the guest session is written to disk. The
    // in-memory JWT (if the backend issued one) disappears on reload, so the
    // browser never stays signed in as the administrator after AUTH_ENABLED
    // goes back to true.
    if (!AUTH_ENABLED) return;
    if (state.token) lsSet('dv_token', state.token);
    lsSetJSON('dv_user', state.user || null);
    lsSetJSON('dv_entitlements', state.entitlements || null);
    lsSet('dv_logged_in', state.token ? '1' : '0');
  }

  function forgetSessionStorage() {
    AUTH_KEYS.forEach(lsRemove);
  }

  /* Explicit sign-out: drop the JWT only. The cached profile, the draft and
     every per-field value survive, so the next login restores the same setup. */
  function forgetTokenOnly() {
    SESSION_KEYS.forEach(lsRemove);
  }

  /* ---------------- cloud backup of the cabinet state ----------------
     POST/GET /api/user/state keeps templates, prompt, voice, language and the
     phone list in users.settings_json (PostgreSQL/Neon). Failures are silent:
     localStorage is the primary copy and a Render 502/503 must never log the
     user out or erase the draft. */
  let stateSyncTimer = 0;
  let stateSyncBusy = false;
  let stateSyncPending = false;

  function scheduleStateSync() {
    if (!hasAuth()) return;
    if (stateSyncTimer) clearTimeout(stateSyncTimer);
    stateSyncTimer = setTimeout(() => { stateSyncTimer = 0; pushStateToCloud(); }, 1200);
  }

  async function pushStateToCloud() {
    if (!hasAuth()) return;
    if (stateSyncBusy) { stateSyncPending = true; return; }
    stateSyncBusy = true;
    try {
      await api('/api/user/state', {
        method: 'POST',
        keepSession: true,
        body: { state: collectDraftSettings(), client_updated_at: new Date().toISOString() }
      });
    } catch (_) {
      // Offline, timeout or a Render wake-up 502/503: keep the token and draft.
    } finally {
      stateSyncBusy = false;
      if (stateSyncPending) {
        stateSyncPending = false;
        scheduleStateSync();
      }
    }
  }

  function applyCloudState(cloud) {
    if (!cloud || typeof cloud !== 'object') return false;
    const local = readDraftSettings();
    const localAt = Date.parse(local && local.updated_at ? local.updated_at : '') || 0;
    const cloudAt = Date.parse(cloud.updated_at ? cloud.updated_at : '') || 0;
    if (local && localAt >= cloudAt) return false;
    const fields = cloud.fields && typeof cloud.fields === 'object' ? cloud.fields : {};
    Object.keys(fields).forEach((id) => {
      const el = document.getElementById(id);
      if (!el || !PERSIST_FIELDS.has(id)) return;
      if (el.type === 'checkbox') el.checked = fields[id] === true || fields[id] === '1' || fields[id] === 'true';
      else if (el.tagName === 'SELECT') {
        const value = String(fields[id]);
        if (Array.from(el.options).some((option) => option.value === value)) el.value = value;
      } else el.value = String(fields[id] == null ? '' : fields[id]);
      persistField(el);
    });
    const voice = cloud.voice && typeof cloud.voice === 'object' ? cloud.voice : null;
    if (voice) {
      if (voice.key) state.voice.key = String(voice.key);
      if (Number.isFinite(Number(voice.rate))) state.voice.rate = Number(voice.rate);
      if (Number.isFinite(Number(voice.pitch))) state.voice.pitch = Number(voice.pitch);
      if (Number.isFinite(Number(voice.speed))) state.voice.speed = naturalSpeed(voice.speed);
      lsSet('dv_voice_key', state.voice.key);
      lsSet('dv_voice_rate', state.voice.rate);
      lsSet('dv_voice_pitch', state.voice.pitch);
      lsSet('dv_voice_speed', state.voice.speed);
    }
    const langChanged = (cloud.lang === 'en' || cloud.lang === 'ru') && cloud.lang !== state.lang;
    if (cloud.lang === 'en' || cloud.lang === 'ru') state.lang = cloud.lang;
    if (cloud.opening) {
      state.opening = String(cloud.opening);
      lsSet('dv_opening', state.opening);
    }
    saveDraftSettings();
    if (langChanged) applyLang();
    else {
      renderOpeningPresets();
      renderVoiceOptions();
      readVoiceControls();
    }
    return true;
  }

  async function loadCloudState() {
    if (!hasAuth()) return false;
    try {
      const data = await api('/api/user/state', { keepSession: true });
      const applied = applyCloudState(data && data.state);
      if (applied) toast('Настройки восстановлены из облака');
      return applied;
    } catch (_) {
      // 401 is handled by api(); 5xx/timeouts keep the local session intact.
      return false;
    }
  }

  function persistDemoHistory() {
    lsSetJSON('dv_demo_history', state.demoHistory.slice(0, 12));
    lsSetJSON('dv_share_demos', state.share);
  }

  function persistTranscriptHistory() {
    lsSetJSON('dv_transcript_history', state.transcriptHistory.slice(-60));
  }

  /* ---------------- utils ---------------- */
  function getDeviceId() {
    const key = 'dv_device';
    let id = localStorage.getItem(key);
    if (id && /^[A-Za-z0-9_-]{16,128}$/.test(id)) return id;
    if (window.crypto && crypto.randomUUID) id = crypto.randomUUID().replace(/-/g, '');
    else {
      id = '';
      const chars = 'abcdef0123456789';
      for (let i = 0; i < 32; i += 1) id += chars[Math.floor(Math.random() * chars.length)];
    }
    localStorage.setItem(key, id);
    return id;
  }
  state.deviceId = getDeviceId();

  function digits(raw) {
    let d = String(raw || '').replace(/\D/g, '');
    if (d.length === 10) d = `7${d}`;
    if (d.length === 11 && d[0] === '8') d = `7${d.slice(1)}`;
    return d;
  }

  function formatPhone(raw) {
    const d = digits(raw);
    if (d.length === 11) return `+7 ${d.slice(1, 4)} ${d.slice(4, 7)}-${d.slice(7, 9)}-${d.slice(9, 11)}`;
    return raw || '';
  }

  function money(value) {
    return `${new Intl.NumberFormat('ru-RU').format(Number(value) || 0)} ₽`;
  }

  function formatTime(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }

  function initials(name) {
    const value = String(name || '').trim();
    return value ? value.slice(0, 1).toUpperCase() : 'A';
  }

  /* ---------------- i18n RU / EN ---------------- */
  const I18N = {
    'Тарифы и услуги': 'Plans & services',
    'Личный кабинет': 'Account',
    'Отчёты и ИИ-тренер': 'Reports & AI trainer',
    'Активные звонки': 'Live calls',
    'Свободные линии': 'Free lines',
    'VIP-Студия': 'VIP Studio',
    'Тарифы': 'Plans',
    'Кабинет': 'Account',
    'Отчёты': 'Reports',
    'Линии': 'Lines',
    'Поддержка': 'Support',
    'Войти': 'Sign in',
    'Выйти': 'Sign out',
    'Гость': 'Guest',
    'Мои заказы': 'My orders',
    'Сменить пароль': 'Change password',
    'Админ-панель': 'Admin panel',
    'Запустить обзвон': 'Start calling',
    'Прослушать голос': 'Preview voice',
    'Пульт звонков': 'Call console',
    'Номера, стартовая фраза и живые линии': 'Numbers, opening line and live lines',
    'Защита по часовым поясам РФ': 'Russian time-zone guard',
    'Номера для обзвона — один номер или список столбиком': 'Numbers to call — one per line',
    'Загрузить список (.txt / .csv)': 'Upload list (.txt / .csv)',
    'Стартовая фраза / шаблон начала звонка': 'Opening line / call script',
    'Голос': 'Voice',
    'Темп': 'Pace',
    'Скорость': 'Speed',
    '▶ Послушать голос': '▶ Listen to voice',
    '▶ Послушать выбранный голос': '▶ Listen to the selected voice',
    'Тон': 'Pitch',
    '🔊 Прослушать голос': '🔊 Preview voice',
    'Начать обзвон': 'Start calling',
    '🚀 Демо-стресс-тест: запустить 5 линий сразу': '🚀 Demo stress test: start 5 lines at once',
    'Сбросить все линии': 'Reset all lines',
    'Озвучивать эфир': 'Speak on air',
    'Готов к запуску.': 'Ready to start.',
    'Войдите, чтобы запустить обзвон': 'Sign in to start calling',
    'Активные линии': 'Active lines',
    'Линии свободны': 'Lines are free',
    'Микрофон — Chrome/Edge. Перебейте агента голосом или сообщением: озвучка выбранной линии остановится мгновенно. Звук идёт только с линии, где нажато «Слушать эфир».': 'Microphone works in Chrome/Edge. Interrupt the agent by voice or text: playback stops instantly. Sound plays only on the line where “Listen live” is pressed.',
    'Аккаунт AI.Voice': 'AI.Voice account',
    'Личный кабинет и': 'Account and',
    'доступ': 'access',
    'Аккаунт': 'Account',
    'Телефон': 'Phone',
    'Роль': 'Role',
    'Тариф': 'Plan',
    'Остаток звонков на сегодня': 'Calls left today',
    'Активных линий': 'Active lines',
    'Безопасность': 'Security',
    'Показать текущий пароль': 'Show current password',
    'Текущий пароль дня': 'Current daily password',
    'Скопировать': 'Copy',
    'Лучшие голоса AI.Voice': 'Best AI.Voice voices',
    'Сохранить ключ': 'Save key',
    'База знаний о компании': 'Company knowledge base',
    'Сохранить базу знаний': 'Save knowledge base',
    'обновить': 'refresh',
    'Live-монитор': 'Live monitor',
    'Активные звонки и': 'Live calls and',
    'перехват': 'takeover',
    'Перейти к линиям': 'Go to lines',
    'Авто-дожим в мессенджер': 'Auto follow-up in messenger',
    'Подготовить КП': 'Prepare offer',
    'Скопировать текст': 'Copy text',
    'Текст КП появится здесь.': 'The offer text will appear here.',
    'Отчёты AI.Voice': 'AI.Voice reports',
    'Звонки, метрики и': 'Calls, metrics and',
    'ИИ-тренер': 'AI trainer',
    'Всего звонков': 'Total calls',
    'Средняя длительность': 'Average duration',
    'Конверсия в лид': 'Lead conversion',
    '🔥 Горячих лидов': '🔥 Hot leads',
    'Динамика звонков и конверсия в горячие лиды': 'Call dynamics and hot-lead conversion',
    'последние 14 дней · SVG': 'last 14 days · SVG',
    'Звонки': 'Calls',
    'Горячие лиды': 'Hot leads',
    'Конверсия, %': 'Conversion, %',
    '🔔 Требуют человека / перезвон': '🔔 Need a human / callback',
    'Все': 'All',
    'Успешно — Лид': 'Won — Lead',
    'Перезвонить': 'Callback',
    'Отказ': 'Refusal',
    'Недозвон': 'No answer',
    'Все теги': 'All tags',
    '🔥 Горячий': '🔥 Hot',
    '⏳ Перезвонить': '⏳ Callback',
    '❌ Отказ': '❌ Refusal',
    'Обновить': 'Refresh',
    'Скачать CSV': 'Download CSV',
    'Скачать PDF-отчёт': 'Download PDF report',
    'Дата': 'Date',
    'Номер': 'Number',
    'Длительность': 'Duration',
    'Результат': 'Result',
    'Теги': 'Tags',
    'ИИ-резюме': 'AI summary',
    'A/B-тест стартового скрипта': 'Opening script A/B test',
    'распределение 50/50': '50/50 split',
    'Скрипт А': 'Script A',
    'Скрипт Б': 'Script B',
    'Включить A/B': 'Enable A/B',
    'Сохранить скрипты': 'Save scripts',
    'ИИ-тренер по продажам': 'AI sales trainer',
    'Проанализировать отказы': 'Analyze objections',
    'SUPER_ADMIN': 'SUPER_ADMIN',
    'Админ-панель': 'Admin panel',
    'Основная модель · DeepSeek V4.1 Flash': 'Main model · DeepSeek V4.1 Flash',
    'Заявки на оплату': 'Payment requests',
    'Промпты ИИ': 'AI prompts',
    'Поддержка 24/7': 'Support 24/7',
    'Голосовой менеджер': 'Voice manager',
    'Сохранить промпты': 'Save prompts',
    'Клонирование голоса по аудиофайлу': 'Voice cloning from an audio file',
    'Загрузить voice_reference.mp3 / .wav': 'Upload voice_reference.mp3 / .wav',
    'Сохранить голос': 'Save voice',
    'Пароль VIP-аккаунта': 'VIP account password',
    'Сменить пароль вручную': 'Rotate password manually',
    'Аудит и безопасность': 'Audit and security',
    'Отчёт по звонку': 'Call report',
    'Закрыть': 'Close',
    'Ответ клиента…': 'Client reply…',
    'Ответить': 'Reply',
    'Сбросить': 'Reset',
    'Свободна': 'Free',
    'Соединение': 'Connecting',
    'ИИ говорит': 'AI speaking',
    'Слушает': 'Listening',
    'Перехвачен': 'Taken over',
    'Ошибка': 'Error',
    'Завершён': 'Ended',
    'Номер не задан': 'No number',
    'Живые субтитры появятся после соединения.': 'Live subtitles appear after connection.',
    '🔊 Слушать эфир': '🔊 Listen live',
    'Голосовой ввод': 'Voice input',
    'Войдите, чтобы увидеть журнал звонков.': 'Sign in to see the call journal.',
    'Звонков пока нет. Запустите первый обзвон в «Пульте звонков».': 'No calls yet. Start your first campaign in the call console.',
    'Нажмите, чтобы открыть расшифровку': 'Click to open the transcript',
    'Расшифровка пуста.': 'Transcript is empty.',
    'Резюме появится после обработки звонка.': 'Summary appears after the call is processed.',
    'Без номера': 'No number',
    'Скопировать': 'Copy',
    'Сохраняем…': 'Saving…',
    'Подождите…': 'Please wait…',
    'Личный кабинет и доступ': 'Account and access',
    'Начать': 'Start',
    /* security / anti-fraud */
    'Безопасность и антифрод': 'Security & anti-fraud',
    'Запрещено использование платформы для спама, телефонного мошенничества, фишинга и звонков от имени банков/госорганов. При нарушении — мгновенная блокировка аккаунта.': 'Using the platform for spam, phone fraud, phishing, or calls impersonating banks or government agencies is prohibited. Violations lead to an immediate account ban.',
    'Аккаунт заблокирован за нарушение правил безопасности': 'This account is blocked for violating the security policy',
    'Причина: использование платформы для мошенничества запрещено.': 'Reason: using the platform for fraud is prohibited.',
    'Использование платформы для спама, телефонного мошенничества, фишинга и звонков от имени банков/госорганов запрещено. Доступ ко всем защищённым разделам закрыт.': 'Using the platform for spam, phone fraud, phishing, or calls impersonating banks or government agencies is prohibited. Access to every protected section is closed.',
    'Апелляция: поддержка AI.Voice · +7 924 162-83-05': 'Appeal: AI.Voice support · +7 924 162-83-05',
    /* direct downloads from our own domain */
    'Скачать для Windows (.exe)': 'Download for Windows (.exe)',
    'Скачать для Android (.apk)': 'Download for Android (.apk)',
    'Официальная сборка · HTTPS ·': 'Official build · HTTPS ·',
    'Проверка SHA-256': 'SHA-256 verification',
    'Журнал инцидентов · антифрод': 'Incident journal · anti-fraud',
    'Пока нет инцидентов.': 'No incidents yet.'
  };
  /* Full RU->EN dictionary for every remaining screen string (loaded before app.js). */
  if (window.I18N_RU_EN) Object.assign(I18N, window.I18N_RU_EN);

  I18N.__en2ru = Object.fromEntries(
    Object.entries(I18N).filter(([key]) => key !== '__en2ru').map(([ru, en]) => [en, ru])
  );

  const I18N_TEMPLATES = Object.keys(I18N)
    .filter((key) => key.includes('${'))
    .map((key) => {
      const parts = key.split(/\$\{[^}]*\}/);
      const literal = parts.join('');
      const source = parts.map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('(.+?)');
      return { key, literalLen: literal.trim().length, regex: new RegExp(`^${source}$`, 's') };
    })
    /* Specific templates first: long literal text beats generic "(.+?) (.+?)" patterns. */
    .filter((item) => item.literalLen >= 4)
    .sort((a, b) => b.literalLen - a.literalLen);

  /* Dictionary lookup that also understands interpolated strings like "Звонок ${n}". */
  function ruLookup(text, map) {
    if (!text) return '';
    if (map[text]) return map[text];
    const trimmed = text.trim();
    if (map[trimmed]) return map[trimmed];
    if (map === I18N) {
      for (const item of I18N_TEMPLATES) {
        const match = trimmed.match(item.regex);
        if (!match) continue;
        let out = map[item.key] || '';
        for (let i = 1; i < match.length; i += 1) out = out.replace(/\$\{[^}]*\}/, match[i]);
        if (out && !/[А-Яа-яЁё]/.test(out)) return out;
      }
    }
    return '';
  }

  const EN_SERVICES = {
    trial: { title: 'AI.Voice test drive', subtitle: '1 test call · 1 line · once per number', badge: 'Free · 1 time', features: ['1 test call', 'Strictly once per number', '1 active line', 'Live neural voice and report'] },
    freelancer: { title: 'Freelancer plan', subtitle: 'Up to 10 calls a day · 1 active line', badge: 'Starter', features: ['Up to 10 calls a day', '1 active line', 'Live neural voice', 'Reports and transcripts'] },
    business: { title: 'Business Pro plan', subtitle: 'Up to 50 calls a day · up to 2 at once', badge: 'Popular', features: ['Up to 50 calls a day', 'Up to 2 simultaneous calls', 'Live web search', 'AI summaries'] },
    enterprise: { title: 'Enterprise Premium plan', subtitle: 'Up to 250 calls a day · up to 5 at once', badge: 'Premium', features: ['Up to 250 calls a day', 'Up to 5 simultaneous calls', 'Priority and analytics'] },
    mockups: { title: 'Template demo mockups', subtitle: 'Visual template with no working features', badge: '1–25 pcs', features: ['45 RUB per item', '1–25 items per order', 'No working functionality'] },
    texts: { title: 'Template personal texts', subtitle: 'Texts tailored to your business', badge: '1–25 pcs', features: ['25 RUB per item', '1–25 items per order', 'Adapted to niche and city'] },
    combo_template: { title: 'Combo: mockup + personal text', subtitle: 'A mockup and a text, bundled', badge: 'Save 10 RUB', features: ['60 RUB per bundle', '1–25 bundles', 'Mockup + personal text'] },
    leads100: { title: '2GIS warm lead base', subtitle: '100 companies', badge: '100 companies', features: ['100 2GIS companies', 'Choose niche and city', 'Export to a spreadsheet'] },
    geo_audit: { title: '2GIS / Yandex card audit', subtitle: 'Audit + card packaging', features: ['Card audit', 'Categories and descriptions', 'Moderation check'] },
    scripts10: { title: 'Ready AI call scripts', subtitle: '10 niches', badge: '10 niches', features: ['10 ready scenarios', 'Objections and offers', 'Adapted to AI calls'] },
    combo_quick: { title: 'Combo: Quick start', subtitle: '50 2GIS leads + 25 mockups + 25 texts', badge: 'Save 355 RUB', features: ['50 2GIS leads', '25 demo mockups', '25 personal texts'] },
    combo_scale: { title: 'Combo: Scale up', subtitle: 'Freelancer + 2GIS packaging + 25 mockups + 25 texts', badge: 'Save 1,650 RUB', features: ['Freelancer for a month', '2GIS card packaging', '25 mockups and texts'] }
  };

  function t(text) {
    if (state.lang !== 'en') return text;
    return I18N[text] || text;
  }

  function voiceMatchesLang(voice) {
    const lang = String(voice && voice.lang || 'ru').toLowerCase();
    return lang === 'multi' || lang === state.lang;
  }

  function applyI18n(root) {
    const host = root || document.body;
    if (!host) return;
    const map = state.lang === 'en' ? I18N : I18N.__en2ru;
    const walker = document.createTreeWalker(host, NodeFilter.SHOW_TEXT, null);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach((node) => {
      const raw = node.nodeValue || '';
      const trimmed = raw.trim();
      if (!trimmed) return;
      const parentTag = node.parentElement ? node.parentElement.tagName : '';
      if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA'].includes(parentTag)) return;
      if (state.lang === 'en' && !/[А-Яа-яЁё]/.test(trimmed)) return;
      if (state.lang !== 'en' && /[А-Яа-яЁё]/.test(trimmed)) return;
      const translated = ruLookup(trimmed, map);
      if (!translated) return;
      const leading = raw.match(/^\s*/)[0];
      const trailing = raw.match(/\s*$/)[0];
      node.nodeValue = `${leading}${translated}${trailing}`;
    });
    host.querySelectorAll('[placeholder],[title],[aria-label],[alt]').forEach((el) => {
      ['placeholder', 'title', 'aria-label', 'alt'].forEach((attr) => {
        const value = el.getAttribute(attr);
        if (!value) return;
        const trimmed = value.trim();
        if (state.lang === 'en' && !/[А-Яа-яЁё]/.test(trimmed)) return;
        if (state.lang !== 'en' && /[А-Яа-яЁё]/.test(trimmed)) return;
        const translated = ruLookup(trimmed, map);
        if (translated) el.setAttribute(attr, translated);
      });
    });
  }

  /* Keep runtime-rendered Russian strings translated while EN is selected. */
  function watchI18n() {
    if (!('MutationObserver' in window)) return;
    let scheduled = false;
    const observer = new MutationObserver(() => {
      if (scheduled || state.lang !== 'en') return;
      scheduled = true;
      requestAnimationFrame(() => {
        scheduled = false;
        if (state.lang === 'en') applyI18n(document.body);
      });
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['placeholder', 'title', 'aria-label'] });
  }

  /* ---- opening script: full RU <-> EN synchronisation ---- */
  function openingPreset(id) {
    const list = state.openings || [];
    return list.find((item) => item.id === id) || list[0] || null;
  }

  function openingText(preset, lang) {
    if (!preset) return '';
    if (lang === 'en') return preset.text_en || preset.text || '';
    return preset.text || preset.text_en || '';
  }

  /* Translate a hand-typed script sentence by sentence (presets use text_en). */
  function translateScript(text, lang) {
    const source = String(text || '').trim();
    if (!source) return source;
    const map = lang === 'en' ? I18N_SCRIPT_EN : I18N_SCRIPT_RU;
    const parts = source.match(/[^.!?]+[.!?]*\s*/g) || [source];
    const out = parts.map((part) => {
      const trimmed = part.trim();
      if (!trimmed) return part;
      const mapped = map[trimmed] || (lang === 'en' ? t(trimmed) : I18N.__en2ru[trimmed]);
      return mapped && mapped !== trimmed ? mapped : part;
    });
    return out.join('').replace(/\s+/g, ' ').trim();
  }

  function syncOpeningLanguage() {
    const field = $('#callOpening');
    if (!field) return;
    const current = field.value.trim();
    const presetList = state.openings || [];
    const matched = presetList.find(
      (item) => current === (item.text || '') || current === (item.text_en || '')
    );
    if (matched) {
      state.opening = matched.id;
      lsSet('dv_opening', matched.id);
    }
    const active = openingPreset(state.opening) || presetList[0];
    if (!current || matched) {
      field.value = openingText(active, state.lang);
      saveOpeningForLang(state.lang);
      return;
    }
    const translated = translateScript(current, state.lang);
    if (translated && translated !== current) {
      field.value = translated;
      saveOpeningForLang(state.lang);
    }
  }

  function applyLang() {
    document.documentElement.lang = state.lang;
    document.title = state.lang === 'en'
      ? 'AI.Voice — multi-thread AI sales platform'
      : 'AI.Voice — интеллектуальная платформа многопоточных ИИ-продаж';
    $$('.lang-btn').forEach((btn) => btn.classList.toggle('active', btn.dataset.lang === state.lang));
    lsSet('dv_lang', state.lang);
    // The opening phrase and every quick preset follow the interface language.
    syncOpeningLanguage();
    applyI18n(document.body);
    renderVoiceOptions();
    renderOpeningPresets();
    if (state.tab === 'home') renderServices();
    if (state.tab === 'lines') renderLineCards();
    if (state.tab === 'reports' && state.user) loadReports();
    if (state.tab === 'live') renderLiveMonitor();
  }

  function toast(message, isError = false) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = message;
    el.classList.toggle('error', Boolean(isError));
    el.classList.add('show');
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.remove('show'), 4200);
  }

  function setBusy(button, busy, label) {
    if (!button) return;
    if (busy) {
      button.dataset.label = button.textContent;
      button.disabled = true;
      button.textContent = label || 'Подождите…';
    } else {
      button.disabled = false;
      if (button.dataset.label) button.textContent = button.dataset.label;
    }
  }

  function stopTyping() {
    state.typing.token += 1;
  }
  const typingTokens = new WeakMap();

  async function typeInto(el, text, speed = 22) {
    if (!el) return;
    if (reducedMotion) { el.textContent = text; return; }
    el.textContent = '';
    const token = (typingTokens.get(el) || 0) + 1;
    typingTokens.set(el, token);
    for (let i = 0; i < text.length; i += 1) {
      if (typingTokens.get(el) !== token || !el.isConnected) return;
      el.textContent += text[i];
      if (i % 2 === 0) await sleep(speed);
    }
  }

  function pluralUnit(service, quantity) {
    const label = (service.quantity && service.quantity.label) || service.unit || 'шт.';
    if (label === 'комплект') return quantity === 1 ? 'комплект' : 'комплектов';
    return label;
  }

  /* ---------------- API ---------------- */
  async function api(path, options = {}) {
    const headers = { 'Content-Type': 'application/json', 'X-Device-Id': state.deviceId };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    let response;
    try {
      response = await fetch(`${API}${path}`, {
        method: options.method || 'GET',
        headers,
        body: options.body ? JSON.stringify(options.body) : undefined,
        credentials: 'omit',
        cache: 'no-store'
      });
    } catch (error) {
      const err = new Error('Нет связи с сервером. Проверьте интернет и попробуйте ещё раз.');
      err.status = 0;
      throw err;
    }
    let data = {};
    try { data = await response.json(); } catch (_) { /* empty */ }
    if (!response.ok) {
      let detail = data.detail;
      const code = (detail && typeof detail === 'object' && (detail.code || detail.legacy_code)) || '';
      // The ONLY server verdicts that end a session: an administrator/agent
      // revoked `token_version` (SESSION_REVOKED) or the account was banned.
      // A Render cold start (502/503), a timeout, a 500 or any other 401 keeps
      // the stored JWT and every saved field: the user is never thrown out.
      if (!AUTH_ENABLED) {
        // Guest cabinet: there is no session to end and no login screen to
        // fall back to. A fraud-blocked text still surfaces as a normal error
        // toast for the caller, but it can never close the cabinet.
      } else if (code === 'ACCOUNT_BANNED' || code === 'account_banned') {
        showBanScreen(detail);
        clearSession();
      } else if (code === 'SESSION_REVOKED' || code === 'ACCOUNT_DISABLED') {
        clearSession();
        toast('Сессия завершена администратором. Войдите снова.', true);
      } else if (response.status === 401 && state.token && !options.keepSession && code === 'TOKEN_INVALID') {
        handleAuthExpired();
      }
      if (Array.isArray(detail)) detail = detail.map((d) => d.msg || 'Некорректные данные').join('; ');
      if (detail && typeof detail === 'object') {
        detail = detail.message || detail.ban_reason || `Ошибка ${response.status}`;
      }
      const err = new Error(detail || `Ошибка ${response.status}`);
      err.status = response.status;
      err.code = code;
      throw err;
    }
    return data;
  }

  /* ---------------- tabs ---------------- */
  function isAdmin() {
    return Boolean(state.user && state.user.role === 'SUPER_ADMIN' && !state.authExpired);
  }

  /* Any protected call works while AUTH_ENABLED=false: the backend answers the
     guest administrator even without a bearer token, so a cold start that could
     not mint one must not disable the voice tools or the cloud backup. */
  function hasAuth() {
    return Boolean(state.token) || !AUTH_ENABLED;
  }

  function switchTab(name, options = {}) {
    const allowed = ['home', 'account', 'reports', 'live', 'lines', 'vip'];
    if (!allowed.includes(name)) name = 'home';
    if (name === 'vip' && !isAdmin()) name = 'account';
    state.tab = name;
    $$('.tab-btn').forEach((btn) => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    $$('.mobile-nav [data-tab]').forEach((btn) => btn.classList.toggle('active', btn.dataset.tab === name));
    $$('.app-tab').forEach((section) => section.classList.toggle('active', section.id === `tab-${name}`));
    if (options.hash !== false) {
      const hash = `#${name}`;
      if (location.hash !== hash) history.replaceState(null, '', hash);
    }
    if (name === 'home') renderServices();
    if (name === 'account') loadAccount();
    if (name === 'reports') loadReports();
    if (name === 'live') renderLiveMonitor();
    if (name === 'vip') loadVip();
    if (name === 'lines') refreshDialPlan();
    if (!options.keepScroll) window.scrollTo({ top: 0, behavior: reducedMotion ? 'auto' : 'smooth' });
  }

  /* ---------------- guest cabinet (AUTH_ENABLED = false) ---------------- */
  function demoProfile() {
    return Object.assign({}, DEMO_USER);
  }

  function ensureGuestSession() {
    // Keeps the cabinet non-empty in demo mode: every code path that used to
    // demand a login instead gets the guest administrator and stays useful.
    if (AUTH_ENABLED) return false;
    if (!state.user || state.user.role !== 'SUPER_ADMIN') state.user = demoProfile();
    state.authExpired = false;
    closeAuth();
    updateAuthUI();
    return true;
  }

  async function openGuestWorkspace() {
    /* Opens the working cabinet on load while AUTH_ENABLED=false:
       1. paint instantly with the local guest profile — no spinner, no modal;
       2. ask the backend for the real SUPER_ADMIN row + entitlements;
       3. keep the issued JWT in memory only (persistSession() is a no-op), so
          the token-based helpers keep working without ever leaving the
          browser signed in after AUTH_ENABLED goes back to true. */
    if (AUTH_ENABLED) return;
    state.token = '';
    forgetTokenOnly();
    ensureGuestSession();
    let me = null;
    try {
      me = await api('/api/auth/me', { keepSession: true });
    } catch (_) {
      // Free-tier cold start / offline: the cabinet is already open and every
      // action retries silently. No login form, no forced reload.
      return;
    }
    if (me && me.user) state.user = me.user;
    if (me && me.entitlements) state.entitlements = me.entitlements;
    state.authExpired = false;
    updateAuthUI();
    try {
      const fresh = await api('/api/auth/refresh', { method: 'POST', keepSession: true });
      if (fresh && fresh.token) state.token = fresh.token;
    } catch (_) { /* the guest cabinet works without a token too */ }
    loadOrders();
    refreshDialPlan();
    loadCloudState().then((applied) => { if (!applied) scheduleStateSync(); });
  }

  /* ---------------- session ---------------- */
  function handleAuthExpired() {
    if (!AUTH_ENABLED) { ensureGuestSession(); return; }
    // Token signature/expiry only: keep token + cached profile in localStorage
    // and show the login form in this tab. A network blip never reaches here.
    state.authExpired = true;
    updateAuthUI();
    toast('Нужно войти повторно. Поля и настройки сохранены.', true);
  }

  function clearSession(keepProfile) {
    state.token = '';
    state.user = null;
    state.entitlements = null;
    state.authExpired = false;
    if (keepProfile) forgetTokenOnly();
    else forgetSessionStorage();
    resetAllLines();
    state.dial.limit = 1;
    state.reports.loaded = false;
    state.vip.loaded = false;
    updateAuthUI();
    renderLineCards();
    $('#ordersList').innerHTML = '<p class="muted small">Пока нет заказов.</p>';
    $('#admin').classList.add('hidden');
    state.adminLoaded = false;
  }

  /* ---------------- anti-fraud ban screen ---------------- */
  function hideBanScreen() {
    const el = $('#banScreen');
    if (el) el.classList.add('hidden');
    document.body.classList.remove('ban-active');
  }

  function showBanScreen(detail) {
    const el = $('#banScreen');
    if (!el) return;
    const en = state.lang === 'en';
    const reason = (detail && (en ? detail.message_en : detail.message)) || '';
    const banReason = detail && detail.ban_reason ? String(detail.ban_reason) : '';
    const title = $('#banTitle');
    const reasonEl = $('#banReason');
    const note = el.querySelector('.ban-note');
    const contact = el.querySelector('.ban-contact');
    const logout = $('#banLogout');
    if (title) title.textContent = en
      ? 'This account is blocked for violating the security policy'
      : 'Аккаунт заблокирован за нарушение правил безопасности';
    if (reasonEl) reasonEl.textContent = en
      ? `Reason: ${banReason || reason || 'prohibited fraud activity'}`
      : `Причина: ${banReason || reason || 'использование платформы для мошенничества'}`;
    if (note) note.textContent = en
      ? 'Using the platform for spam, phone fraud, phishing, or calls impersonating banks or government agencies is prohibited. Access to every protected section is closed.'
      : 'Использование платформы для спама, телефонного мошенничества, фишинга и звонков от имени банков/госорганов запрещено. Доступ ко всем защищённым разделам закрыт.';
    if (contact) contact.textContent = en
      ? 'Appeal: AI.Voice support · +7 924 162-83-05'
      : 'Апелляция: поддержка AI.Voice · +7 924 162-83-05';
    if (logout) logout.textContent = en ? 'Sign out' : 'Выйти';
    el.classList.remove('hidden');
    document.body.classList.add('ban-active');
    // A ban is an explicit server verdict (403 ACCOUNT_BANNED): the caller
    // (api()) also wipes the persisted session because this account can never
    // be used again. Nothing else may log the user out.
    state.token = '';
    state.user = null;
    state.authExpired = false;
  }

  function storeSession(data) {
    state.token = data.token;
    state.user = data.user;
    state.entitlements = data.entitlements;
    state.authExpired = false;
    persistSession();
    updateAuthUI();
    if (isAdmin()) loadAdmin();
    loadOrders();
    refreshDialPlan();
    if (state.tab === 'reports') loadReports();
    loadCloudState().then((applied) => { if (!applied) scheduleStateSync(); });
  }

  async function restoreSession() {
    if (!AUTH_ENABLED) { await openGuestWorkspace(); return; }
    if (!state.token) return;
    if (state.user) updateAuthUI();
    try {
      const data = await api('/api/auth/me', { keepSession: true });
      state.user = data.user || state.user;
      state.entitlements = data.entitlements || state.entitlements;
      state.authExpired = false;
      persistSession();
      updateAuthUI();
      if (isAdmin()) loadAdmin();
      loadOrders();
      refreshDialPlan();
      // Background renewal: an actively used cabinet always holds a fresh
      // 90-day JWT. Failures are silent (offline / Render wake-up 502/503).
      try {
        const fresh = await api('/api/auth/refresh', { method: 'POST', keepSession: true });
        if (fresh && fresh.token) {
          state.token = fresh.token;
          state.user = fresh.user || state.user;
          state.entitlements = fresh.entitlements || state.entitlements;
          persistSession();
        }
      } catch (_) { /* keep the existing token */ }
      await loadCloudState();
    } catch (error) {
      // 502/503 while Render wakes up, offline, timeouts, 5xx — keep the cached
      // session and every saved field. api() has already ended the session only
      // for an explicit SESSION_REVOKED / ACCOUNT_BANNED verdict.
      if (error.code === 'SESSION_REVOKED' || error.code === 'ACCOUNT_BANNED' || error.code === 'account_banned') {
        clearSession();
      }
    }
  }

  function updateAuthUI() {
    if (!AUTH_ENABLED && (!state.user || state.user.role !== 'SUPER_ADMIN')) {
      // The guest cabinet is always an administrator cabinet: nothing here
      // can leave the page in a half-signed-out "guest" state.
      state.user = demoProfile();
      state.authExpired = false;
    }
    const loggedIn = Boolean(state.user) && !state.authExpired;
    $('#loginBtn').classList.toggle('hidden', loggedIn);
    $('#userChip').classList.toggle('hidden', !loggedIn);
    $('#callLock').classList.toggle('hidden', loggedIn);
    $('#menuAdmin').classList.toggle('hidden', !isAdmin());
    $('#menuVip').classList.toggle('hidden', !isAdmin());
    $('#vipTabBtn').classList.toggle('hidden', !isAdmin());
    $('#mobileVipBtn').classList.toggle('hidden', !isAdmin());
    $('#admin').classList.toggle('hidden', !isAdmin());
    $('#currentPasswordCard').classList.toggle('hidden', !loggedIn || !isAdmin());
    if (!isAdmin() && state.tab === 'vip') switchTab('account');

    if (loggedIn) {
      const name = state.user.display_name || formatPhone(state.user.phone);
      $('#userName').textContent = name;
      $('#userAvatar').textContent = initials(name);
      $('#menuPhone').textContent = formatPhone(state.user.phone);
      $('#menuRole').textContent = state.user.role;
      renderAccount();
    } else {
      renderAccount();
    }
    renderPlanNote();
    if (state.tab === 'reports' && loggedIn) loadReports();

    if (!AUTH_ENABLED) {
      // Demo cabinet: no credentials exist behind this visitor, so the password
      // controls stay hidden — otherwise anyone opening the link could reveal
      // or rotate the owner's real administrator password.
      ['[data-menu="password"]', '[data-menu="logout"]', '#accountChangePassword',
        '#adminChangePassword', '#currentPasswordCard'].forEach((sel) => {
        const el = $(sel);
        if (el) el.classList.add('hidden');
      });
    }
  }

  function renderAccount() {
    if (!state.user) {
      $('#accountPhone').textContent = '—';
      $('#accountRole').textContent = 'Гость';
      $('#accountPlan').textContent = 'Войдите в аккаунт';
      $('#accountCallsLeft').textContent = '—';
      $('#accountLines').textContent = '—';
      return;
    }
    const e = state.entitlements || {};
    $('#accountPhone').textContent = formatPhone(state.user.phone);
    $('#accountRole').textContent = state.user.role;
    $('#accountPlan').textContent = e.plan_title || '—';
    $('#accountCallsLeft').textContent = e.unlimited ? '∞' : `${e.calls_left ?? 0} из ${e.calls_per_day ?? 0}`;
    $('#accountLines').textContent = `${activeLineCount()} из ${e.lines ?? 1}`;
  }

  async function loadAccount() {
    renderAccount();
    if (!state.user) return;
    loadKnowledge();
    loadOrders();
    if (!isAdmin()) return;
    try {
      const status = await api('/api/admin/password/status', { keepSession: true });
      $('#accountPasswordUpdated').textContent = status.rotated_at
        ? new Date(status.rotated_at).toLocaleString('ru-RU')
        : '—';
      $('#accountPasswordStatus').textContent = status.telegram_configured
        ? 'Telegram-доставка включена.'
        : 'Telegram не настроен — пароль доступен в файлах проекта.';
    } catch (_) { /* silent */ }
  }

  async function showCurrentPassword() {
    if (!isAdmin()) return;
    try {
      const data = await api('/api/admin/password/current', { keepSession: true });
      $('#currentPasswordValue').textContent = data.password;
      $('#currentPasswordMeta').textContent = `Обновлён: ${data.updated_at || '—'} · ${data.next_rotation}`;
      $('#currentPasswordCard').classList.remove('hidden');
    } catch (error) {
      toast(error.message, true);
    }
  }

  function renderPlanNote() {
    const note = $('#lineLimitNote');
    const e = state.entitlements;
    if (!note) return;
    if (!state.user || !e) {
      note.textContent = 'Войдите, чтобы увидеть лимит линий';
      return;
    }
    const lines = e.lines == null ? 1 : e.lines;
    note.textContent = `${e.plan_title || 'Тариф'} · ${lines} ${lines === 1 ? 'линия' : 'линий'} · осталось ${e.calls_left} звонков сегодня`;
    const hero = $('#heroLines');
    if (hero) hero.textContent = String(lines);
  }

  /* ---------------- meta / catalog ---------------- */
  async function loadMeta() {
    try {
      const [meta, catalog, voices] = await Promise.all([
        api('/api/meta'),
        api('/api/catalog'),
        api('/api/voice/voices')
      ]);
      state.meta = meta;
      state.catalog = catalog;
      state.voices = voices.voices || [];
      state.voiceLibrary = voices.library || [];
      if (state.voiceLibrary.length && !state.voiceLibrary.some((voice) => voice.key === state.voice.key)) {
        state.voice.key = voices.default || state.voiceLibrary[0].key;
      }
      if (Array.isArray(meta.openings) && meta.openings.length) state.openings = meta.openings;
      if (catalog.brand && catalog.brand.name) document.title = `${catalog.brand.name} — ${catalog.brand.tagline}`;
      $('#sbpInline').textContent = catalog.sbp_phone || '+7 924 162-83-05';
      renderOpeningPresets();
      renderVoiceOptions();
    } catch (_) {
      toast('Сервер недоступен — показан демонстрационный каталог', true);
      renderVoiceOptions();
    }
    renderServices();
  }

  function renderOpeningPresets() {
    const box = $('#openingPresets');
    if (!box) return;
    const labelsEn = { manager_male: 'Manager Alex · demo site', manager_female: 'Manager Anna · demo site', sales_web: 'Website & AI sales', sales_ai: 'AI services', cold: 'Cold outreach', warm: 'Warm lead', callback: 'Client callback', inbound: 'Inbound / support', followup: 'After presentation' };
    box.innerHTML = '';
    state.openings.forEach((preset) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.opening = preset.id;
      button.textContent = state.lang === 'en' ? (labelsEn[preset.id] || preset.label) : preset.label;
      if (preset.id === state.opening) button.classList.add('active');
      button.addEventListener('click', () => {
        state.opening = preset.id;
        lsSet('dv_opening', preset.id);
        $$('#openingPresets button').forEach((b) => b.classList.toggle('active', b === button));
        $('#callOpening').value = openingText(preset, state.lang);
        saveOpeningForLang(state.lang);
      });
      box.appendChild(button);
    });
    if (!$('#callOpening').value) {
      const active = openingPreset(state.opening) || state.openings[0];
      $('#callOpening').value = openingText(active, state.lang);
    }
  }

    function renderVoiceOptions() {
    renderVoiceCards();
  }

  function renderVoiceLibrary() {
    const boxes = [$('#voiceLibrary'), $('#voiceLibraryAccount')].filter(Boolean);
    if (!boxes.length) return;
    boxes.forEach((box) => {
      box.innerHTML = '';
      const list = (state.voiceLibrary || []).filter((voice) => voiceMatchesLang(voice));
      const voices = list.length ? list : (state.voiceLibrary || []);
      voices.forEach((voice) => {
        const card = document.createElement('div');
        card.className = 'voice-card';
        card.dataset.voice = voice.key;
        card.classList.toggle('active', state.voice.key === voice.key);
        card.classList.toggle('is-default', Boolean(voice.default));

        const head = document.createElement('div');
        head.className = 'voice-card-head';
        const title = document.createElement('strong');
        title.textContent = voice.title;
        const lang = document.createElement('span');
        lang.className = 'voice-lang';
        lang.textContent = (voice.lang === 'multi' ? state.lang.toUpperCase() : String(voice.lang || 'ru').toUpperCase());
        head.append(title, lang);
        if (voice.default) {
          const star = document.createElement('span');
          star.className = 'voice-default-badge';
          star.textContent = state.lang === 'en' ? 'default' : 'по умолчанию';
          head.appendChild(star);
        }

        const desc = document.createElement('p');
        desc.className = 'voice-card-desc';
        desc.textContent = voice.description || '';

        const foot = document.createElement('div');
        foot.className = 'voice-card-foot';
        const preview = document.createElement('button');
        preview.type = 'button';
        preview.className = 'btn ghost sm voice-preview-btn';
        preview.dataset.previewVoice = voice.key;
        preview.textContent = '▶ ' + (state.lang === 'en' ? 'Listen' : 'Послушать');
        preview.addEventListener('click', (event) => {
          event.stopPropagation();
          playVoicePreview(voice.key, preview);
        });
        foot.appendChild(preview);
        if (voice.task_count) {
          const meta = document.createElement('span');
          meta.className = 'voice-meta';
          meta.textContent = `${Math.round(voice.task_count / 1000)}k ${state.lang === 'en' ? 'uses' : 'использований'}`;
          foot.appendChild(meta);
        }

        card.append(head, desc, foot);
        card.addEventListener('click', () => selectVoice(voice.key));
        box.appendChild(card);
      });
    });
  }

  function selectVoice(key) {
    state.voice.key = key;
    if ($('#voiceSelect')) $('#voiceSelect').value = key;
    lsSet('dv_voice_key', key);
    renderVoiceCards();
    const note = $('#voiceTestNote');
    const voice = (state.voiceLibrary || []).find((item) => item.key === key);
    if (note && voice) note.textContent = `${voice.title} — ${voice.description}`;
    const accountStatus = $('#accountVoiceStatus');
    if (accountStatus && voice) accountStatus.textContent = `${voice.title}`;
  }

  /* ---------------- live speaker direction ---------------- */
  const SPEAKER_STYLES = ['live', 'manager', 'clone'];
  /* Default TTS voice per speaker slot: the card's "▶ Послушать" must speak the
     operator's own text in the slot's language and gender, not a canned WAV. */
  const SPEAKER_SLOT_VOICES = {
    ru_male: 'eugene',
    ru_female: 'xenia',
    en_male: 'am_michael',
    en_female: 'af_heart'
  };

  /* "custom" is only the label of the operator's own speaker card: it is not a
     TTS voice the engine knows. Every request must send the real slot voice
     (eugene/xenia/am_michael/af_heart) or the backend answers 422
     "Выберите голос из библиотеки AI.Voice". */
  function speakerSlotVoice(slot) {
    if (!slot || !slot.lang || !slot.gender) return '';
    return SPEAKER_SLOT_VOICES[`${slot.lang}_${slot.gender}`] || '';
  }

  function activeSpeakerSlot() {
    const slots = state.speaker.slots || [];
    const withRef = slots.filter((s) => s.profile && s.profile.has_reference);
    const sameLang = (s) => s.lang === state.lang;
    return (
      withRef.find(sameLang) ||
      withRef[0] ||
      slots.find(sameLang) ||
      slots[0] ||
      null
    );
  }

  function defaultVoiceKey() {
    return state.lang === 'en' ? 'am_michael' : 'eugene';
  }

  function resolveVoiceKey(key) {
    const raw = String(key || '').trim();
    if (raw && raw !== 'custom') return raw;
    const slotVoice = speakerSlotVoice(activeSpeakerSlot());
    if (slotVoice) return slotVoice;
    const current = String(state.voice.key || '').trim();
    return current && current !== 'custom' ? current : defaultVoiceKey();
  }
  const SPEAKER_SLOTS = [
    { lang: 'ru', gender: 'male', flag: '🇷🇺', label: 'Русский — Мужской диктор', preset_available: true },
    { lang: 'ru', gender: 'female', flag: '🇷🇺', label: 'Русский — Женский диктор', preset_available: true },
    { lang: 'en', gender: 'male', flag: '🇺🇸', label: 'Английский — Мужской диктор', preset_available: true },
    { lang: 'en', gender: 'female', flag: '🇺🇸', label: 'Английский — Женский диктор', preset_available: true }
  ];

  function speakerStyleKey() {
    return SPEAKER_STYLES.includes(state.speaker.style) ? state.speaker.style : 'live';
  }

  function autoBreathEnabled() {
    const box = $('#autoBreathToggle');
    return box ? Boolean(box.checked) : Boolean(state.speaker.autoBreath);
  }

  function slotProfile(lang, gender) {
    const slot = (state.speaker.slots || []).find((s) => s.lang === lang && s.gender === gender);
    return (slot && slot.profile) || null;
  }

  function buildSlotNode(slot) {
    const profile = slotProfile(slot.lang, slot.gender);
    const loaded = Boolean(profile && profile.has_reference);
    const presetAvail = Boolean(slot.preset_available);
    const hasAudio = loaded || presetAvail;
    const isSelected = state.speaker.selectedVoice === `${slot.lang}_${slot.gender}`;
    const root = document.createElement('div');
    root.className = 'clone-slot' + (hasAudio ? ' is-loaded' : '') + (isSelected ? ' is-selected' : '');
    root.dataset.lang = slot.lang;
    root.dataset.gender = slot.gender;

    const head = document.createElement('div');
    head.className = 'clone-slot-head';
    const title = document.createElement('strong');
    title.textContent = `${slot.flag} ${slot.label}`;
    const status = document.createElement('span');
    status.className = 'clone-slot-status' + (hasAudio ? ' is-loaded' : '');
    if (loaded) {
      status.textContent = 'Загружен свой';
    } else if (presetAvail) {
      status.textContent = 'Встроенный образец';
    } else {
      status.textContent = 'Нет образца';
    }
    head.appendChild(title);
    head.appendChild(status);

    // Clicking the card plays the audio AND selects it as main voiceover
    root.addEventListener('click', (e) => {
      // Don't trigger if clicking a button inside
      if (e.target.closest('button, label, input')) return;
      if (!hasAudio) return;
      // Select this voice
      state.speaker.selectedVoice = `${slot.lang}_${slot.gender}`;
      // Unselect all, select this one
      $$('#cloneUpload .clone-slot').forEach((el) => el.classList.remove('is-selected'));
      root.classList.add('is-selected');
      // Play the audio
      playVoiceReference(slot.lang, slot.gender);
      // Set as main voiceover (if not already a custom upload)
      if (!loaded) selectPresetVoice(slot.lang, slot.gender);
    });

    const actions = document.createElement('div');
    actions.className = 'clone-slot-actions';

    const playBtn = document.createElement('button');
    playBtn.type = 'button';
    playBtn.className = 'btn ghost sm';
    playBtn.textContent = '▶ Послушать';
    playBtn.disabled = !hasAudio;
    playBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!hasAudio) return;
      // Select this voice
      state.speaker.selectedVoice = `${slot.lang}_${slot.gender}`;
      $$('#cloneUpload .clone-slot').forEach((el) => el.classList.remove('is-selected'));
      root.classList.add('is-selected');
      playVoiceReference(slot.lang, slot.gender);
    });

    actions.appendChild(playBtn);

    // Reset/delete button (only when user uploaded own sample)
    if (loaded) {
      const resetBtn = document.createElement('button');
      resetBtn.type = 'button';
      resetBtn.className = 'btn ghost sm';
      resetBtn.textContent = 'Сбросить';
      resetBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        deleteVoiceReference(slot.lang, slot.gender);
      });
      actions.appendChild(resetBtn);
    }

    const note = document.createElement('p');
    note.className = 'field-hint';
    const analysis = (profile && profile.analysis) || {};
    if (loaded && analysis.tempo_wpm) {
      note.textContent = `Образец «${profile.reference_name || 'диктор'}»: темп ≈${analysis.tempo_wpm} слов/мин, тон ≈${analysis.pitch_hz} Гц.`;
    } else if (presetAvail) {
      note.textContent = `Диктор из открытого датасета Common Voice. Загрузите свой образец, чтобы заменить.`;
    } else {
      note.textContent = 'Загрузите образец голоса (.mp3 / .wav / .ogg) для этого диктора.';
    }

    root.appendChild(head);
    root.appendChild(actions);
    root.appendChild(note);
    return root;
  }

    var replaceActive = false;
  var replaceTarget = null;

  function renderVoiceCards() {
    var container = $('#voiceCards');
    if (!container) return;
    container.innerHTML = '';

    // Build default cards from catalog library + hardcoded defaults
    var currentLang = state.lang || 'ru';
    var allLibrary = state.voiceLibrary || [];
    var catalogVoices = allLibrary.filter(function(v) { return v.lang === currentLang; });
    if (catalogVoices.length === 0) catalogVoices = allLibrary;

    var defaults = [];
    var addedDefaultKeys = {};

    // 1) Cloned speakers from catalog first (alexey, dmitry, anna, elena, oliver)
    catalogVoices.forEach(function(v) {
      var k = v.key || '';
      if (!k || addedDefaultKeys[k]) return;
      addedDefaultKeys[k] = true;
      defaults.push({
        key: k,
        label: v.title || v.label || k,
        gender: v.gender || 'male',
        lang: v.lang || currentLang,
        desc: v.description || '',
        isClone: true
      });
    });

    // 2) Four fresh studio voices go to the top (RU/EN, male/female).
    // Old standard voices (Евгений, Ксения, Michael, Heart…) move to the
    // "Дополнительные голоса (на замену)" block below.
    var newVoices = currentLang === 'en'
      ? [
          { key: 'en_male', label: 'EN Мужской', gender: 'male', lang: 'en', desc: 'Студийный мужской диктор' },
          { key: 'en_female', label: 'EN Женский', gender: 'female', lang: 'en', desc: 'Студийный женский диктор' }
        ]
      : [
          { key: 'ru_male', label: 'RU Мужской', gender: 'male', lang: 'ru', desc: 'Студийный мужской диктор' },
          { key: 'ru_female', label: 'RU Женский', gender: 'female', lang: 'ru', desc: 'Студийный женский диктор' }
        ];
    newVoices.forEach(function(v) {
      if (addedDefaultKeys[v.key]) return;
      addedDefaultKeys[v.key] = true;
      defaults.unshift(v);
    });
    var stdVoices = [];
    stdVoices.forEach(function(v) {
      if (addedDefaultKeys[v.key]) return;
      addedDefaultKeys[v.key] = true;
      defaults.push(v);
    });

    var allCards = defaults.slice();
    var hasCustom = false;
    var customName = '';
    var customSlot = null;
    (state.speaker.slots || []).forEach(function(slot) {
      if (slot.profile && slot.profile.has_reference) {
        hasCustom = true;
        customName = slot.profile.reference_name || (state.lang === 'en' ? 'My voice' : 'Мой голос');
        if (!customSlot) customSlot = slot;
      }
    });
    if (hasCustom) {
      allCards.unshift({
        key: 'custom',
        label: customName,
        gender: (customSlot && customSlot.gender) || '',
        lang: (customSlot && customSlot.lang) || state.lang,
        slotVoice: speakerSlotVoice(customSlot),
        isCustom: true
      });
    }

    // Check if the current voice key is in the defaults
    var isReplaced = !allCards.some(function(c) { return c.key === state.voice.key; });

    allCards.forEach(function(voice, idx) {
      var wrapper = document.createElement('div');
      wrapper.className = 'voice-card-wrapper';
      wrapper.style.cssText = 'display:flex;flex-direction:column;gap:4px;';

      // "Replace" button above each main card
      var replaceBar = document.createElement('div');
      replaceBar.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:4px;';
      
      var replaceBtn = document.createElement('button');
      replaceBtn.type = 'button';
      replaceBtn.className = 'btn ghost xs voice-replace-btn';
      replaceBtn.textContent = state.lang === 'en' ? '↺ Replace' : '↺ Заменить';
      replaceBtn.style.cssText = 'font-size:10.5px;color:#22D3EE;padding:2px 6px;border:1px solid rgba(34,211,238,.3);border-radius:6px;background:transparent;';
      var _idx = idx;
      replaceBtn.addEventListener('click', function(e) {
        e.stopPropagation();
        if (replaceActive && replaceTarget === _idx) {
          cancelReplace();
          return;
        }
        replaceActive = true;
        replaceTarget = _idx;
        renderAdditionalVoices(_idx);
        var add = $('#voiceAdditional');
        if (add) add.style.display = 'block';
        $$('.voice-card-wrapper .voice-replace-btn').forEach(function(b) {
          b.textContent = state.lang === 'en' ? '↺ Replace' : '↺ Заменить';
          b.style.borderColor = 'rgba(34,211,238,.3)';
          b.style.color = '#22D3EE';
        });
        replaceBtn.textContent = state.lang === 'en' ? '✕ Cancel' : '✕ Отмена';
        replaceBtn.style.borderColor = 'rgba(255,80,80,.5)';
        replaceBtn.style.color = '#ff5050';
      });
      replaceBar.appendChild(replaceBtn);

      // "Reset" button if voice was replaced
      if (isReplaced && voice.isCustom) {
        var resetBtn = document.createElement('button');
        resetBtn.type = 'button';
        resetBtn.className = 'btn ghost xs';
        resetBtn.textContent = state.lang === 'en' ? '↺ Reset' : '↺ Сбросить';
        resetBtn.style.cssText = 'font-size:10.5px;color:#ff3b3b;padding:2px 6px;border:1px solid rgba(255,59,59,.4);border-radius:6px;background:transparent;';
        resetBtn.addEventListener('click', function(e) {
          e.stopPropagation();
          resetDefaultVoice();
          cancelReplace();
        });
        replaceBar.appendChild(resetBtn);
      }

      wrapper.appendChild(replaceBar);

      var card = document.createElement('div');
      card.className = 'voice-card';
      card.dataset.voice = voice.key;
      var isCustom = Boolean(voice.isCustom);
      if (isCustom) card.classList.add('is-custom');
      if (state.voice.key === voice.key || (isCustom && hasCustom)) card.classList.add('active');

      var head = document.createElement('div');
      head.className = 'voice-card-head';
      var title = document.createElement('strong');
      title.textContent = voice.label;
      var langTag = document.createElement('span');
      langTag.className = 'voice-lang';
      langTag.textContent = (voice.lang || 'ru').toUpperCase();
      head.append(title, langTag);

      if (isCustom) {
        var badge = document.createElement('span');
        badge.className = 'voice-default-badge';
        badge.textContent = state.lang === 'en' ? 'Active' : 'Активный диктор';
        head.appendChild(badge);
      }

      // Description for cloned voices
      var descEl = null;
      if (voice.isClone && voice.desc) {
        descEl = document.createElement('p');
        descEl.className = 'voice-card-desc';
        descEl.textContent = voice.desc;
        descEl.style.cssText = 'font-size:11.5px;line-height:1.45;color:var(--muted);margin:2px 0 0;padding:0 12px;';
      }

      var foot = document.createElement('div');
      foot.className = 'voice-card-foot';
      var preview = document.createElement('button');
      preview.type = 'button';
      preview.className = 'btn ghost sm voice-preview-btn';
      preview.textContent = '▶ ' + (state.lang === 'en' ? 'Listen' : 'Послушать');
      preview.addEventListener('click', function(event) {
        event.stopPropagation();
        playVoicePreview(voice.slotVoice || voice.key, preview, voice.lang);
      });
      foot.appendChild(preview);
      card.append(head);
      if (descEl) card.append(descEl);
      card.append(foot);

      card.addEventListener('click', function() {
        selectVoice(voice.slotVoice || voice.key);
        state.speaker.selectedVoice = voice.slotVoice
          ? voice.lang + '_' + voice.gender
          : voice.key;
        cancelReplace();
        renderVoiceCards();
      });
      wrapper.appendChild(card);
      container.appendChild(wrapper);
    });

    // End of wrapper loop

    // Cancel replace if active
    if (!replaceActive) {
      var add = $('#voiceAdditional');
      if (add) add.style.display = 'none';
    }
  }

  function cancelReplace() {
    replaceActive = false;
    replaceTarget = null;
    var add = $('#voiceAdditional');
    if (add) add.style.display = 'none';
    $$('.voice-card-wrapper .voice-replace-btn').forEach(function(b) {
      b.textContent = state.lang === 'en' ? '↺ Replace' : '↺ Заменить';
      b.style.borderColor = 'rgba(34,211,238,.3)';
      b.style.color = '#22D3EE';
    });
  }

  function renderAdditionalVoices(targetIdx) {
    var grid = $('#additionalVoiceGrid');
    if (!grid) return;
    grid.innerHTML = '';
    grid.style.cssText = 'display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0;padding:12px;border:2px solid #22c55e;border-radius:13px;background:rgba(34,197,94,.06);box-shadow:0 0 20px rgba(34,197,94,.12);';

    // Build the full voice list from catalog library + standard voices
    var allLibrary = state.voiceLibrary || [];
    var currentLang = state.lang || 'ru';
    var catalogVoices = allLibrary.filter(function(v) {
      return v.lang === currentLang;
    });
    if (catalogVoices.length === 0) {
      // fallback: use all voices if none match current lang
      catalogVoices = allLibrary;
    }

    // Build additional list: catalog voices + standard defaults
    var additional = [];
    var addedKeys = {};

    // 1) All catalog/library voices for this language
    catalogVoices.forEach(function(v) {
      var k = v.key || '';
      if (!k || addedKeys[k]) return;
      addedKeys[k] = true;
      additional.push({
        key: k,
        label: v.title || v.label || k,
        gender: v.gender || 'male',
        lang: v.lang || currentLang,
        desc: v.description || '',
        tags: v.tags || [],
      });
    });

    // 2) Standard voices not already in the library catalog
    var standardVoices = currentLang === 'en'
      ? [
          { key: 'am_michael', label: 'Michael', gender: 'male', lang: 'en', desc: 'Старый голос — на замену' },
          { key: 'af_heart', label: 'Heart', gender: 'female', lang: 'en', desc: 'Старый голос — на замену' },
          { key: 'liam', label: 'Liam', gender: 'male', lang: 'en', desc: 'Старый голос — на замену' },
          { key: 'chloe', label: 'Chloe', gender: 'female', lang: 'en', desc: 'Старый голос — на замену' }
        ]
      : [
          { key: 'eugene', label: 'Евгений', gender: 'male', lang: 'ru', desc: 'Старый голос — на замену' },
          { key: 'xenia', label: 'Ксения', gender: 'female', lang: 'ru', desc: 'Старый голос — на замену' },
          { key: 'artem', label: 'Артём', gender: 'male', lang: 'ru', desc: 'Старый голос — на замену' },
          { key: 'alina', label: 'Алина', gender: 'female', lang: 'ru', desc: 'Старый голос — на замену' }
        ];
    standardVoices.forEach(function(v) {
      var k = v.key;
      if (addedKeys[k]) return;
      addedKeys[k] = true;
      additional.push(v);
    });

    // Remove the current main card from additional list
    if (targetIdx !== null && targetIdx !== undefined) {
      var currentKey = currentLang === 'en'
        ? (targetIdx === 0 ? 'en_male' : targetIdx === 1 ? 'en_female' : null)
        : (targetIdx === 0 ? 'ru_male' : targetIdx === 1 ? 'ru_female' : null);
      if (currentKey && addedKeys[currentKey]) {
        additional = additional.filter(function(v) { return v.key !== currentKey; });
        delete addedKeys[currentKey];
      } else {
        // Fallback: try to filter by the default voice key
        var defKey = currentLang === 'en' ? 'am_michael' : 'eugene';
        additional = additional.filter(function(v) { return v.key !== defKey; });
      }
    }

    // Add user's custom samples
    (state.speaker.slots || []).forEach(function(slot) {
      if (slot.profile && slot.profile.has_reference) {
        var exists = additional.some(function(v) { return v.key === slot.lang + '_' + slot.gender; });
        if (!exists) {
          additional.push({
            key: 'custom',
            label: slot.profile.reference_name || (state.lang === 'en' ? 'My voice' : 'Мой голос'),
            gender: slot.gender,
            lang: slot.lang,
            desc: 'Загруженный образец',
            slotVoice: speakerSlotVoice(slot)
          });
        }
      }
    });

    additional.forEach(function(voice) {
      var card = document.createElement('div');
      card.className = 'voice-card additional-voice-card';
      card.dataset.voice = voice.key;
      card.style.cssText = 'border:2px solid rgba(34,197,94,.5);border-radius:13px;padding:11px 12px;background:rgba(34,197,94,.08);cursor:pointer;transition:border-color .15s,background .15s;display:flex;flex-direction:column;gap:6px;';

      var head = document.createElement('div');
      head.className = 'voice-card-head';
      
      var title = document.createElement('strong');
      title.textContent = voice.label;
      var langTag = document.createElement('span');
      langTag.className = 'voice-lang';
      langTag.textContent = (voice.lang || 'ru').toUpperCase();
      head.append(title, langTag);

      var desc = document.createElement('p');
      desc.className = 'voice-card-desc';
      desc.textContent = voice.desc || '';
      desc.style.cssText = 'font-size:11.5px;line-height:1.45;color:var(--muted);margin:0;';

      var foot = document.createElement('div');
      foot.className = 'voice-card-foot';
      foot.style.cssText = 'display:flex;gap:6px;align-items:center;flex-wrap:wrap;';

      var replaceBtn2 = document.createElement('button');
      replaceBtn2.type = 'button';
      replaceBtn2.className = 'btn primary xs';
      replaceBtn2.textContent = state.lang === 'en' ? '✅ Replace' : '✅ Заменить';
      replaceBtn2.style.cssText = 'font-size:11px;background:#22c55e;color:#fff;border:none;border-radius:8px;padding:4px 10px;font-weight:600;';
      var _voice = voice;
      replaceBtn2.addEventListener('click', function(e) {
        e.stopPropagation();
        // Replace the main card's voice
        selectVoice(_voice.slotVoice || _voice.key);
        state.speaker.selectedVoice = _voice.slotVoice
          ? _voice.lang + '_' + _voice.gender
          : _voice.key;
        cancelReplace();
        renderVoiceCards();
        toast(state.lang === 'en' ? 'Voice replaced: ' + _voice.label : 'Голос заменён: ' + _voice.label);
      });
      foot.appendChild(replaceBtn2);

      var previewBtn = document.createElement('button');
      previewBtn.type = 'button';
      previewBtn.className = 'btn ghost sm voice-preview-btn';
      previewBtn.textContent = '▶ ' + (state.lang === 'en' ? 'Listen' : 'Послушать');
      previewBtn.style.cssText = 'font-size:11px;color:#22c55e;padding:2px 6px;border:1px solid rgba(34,197,94,.3);border-radius:6px;background:transparent;';
      previewBtn.addEventListener('click', function(e) {
        e.stopPropagation();
        playVoicePreview(_voice.slotVoice || _voice.key, previewBtn, _voice.lang);
      });
      foot.appendChild(previewBtn);

      card.append(head, desc, foot);
      card.addEventListener('click', function() {
        selectVoice(_voice.slotVoice || _voice.key);
        state.speaker.selectedVoice = _voice.slotVoice
          ? _voice.lang + '_' + _voice.gender
          : _voice.key;
        cancelReplace();
        renderVoiceCards();
      });
      grid.appendChild(card);
    });

    // Upload your own sample button
    var upCard = document.createElement('div');
    upCard.style.cssText = 'border:2px dashed rgba(34,197,94,.4);border-radius:13px;padding:14px 12px;background:rgba(34,197,94,.04);cursor:pointer;transition:border-color .15s,background .15s;display:flex;flex-direction:column;gap:6px;align-items:center;justify-content:center;grid-column:1/-1;';
    upCard.innerHTML = '<strong style="font-size:13px;color:#22c55e;">+ ' + (state.lang === 'en' ? 'Upload your voice sample (.mp3 / .wav)' : 'Загрузить свой образец (.mp3 / .wav)') + '</strong><span style="font-size:11px;color:var(--muted);">' + (state.lang === 'en' ? 'Clone any voice from a recording' : 'Клонируйте любой голос из записи') + '</span>';
    upCard.addEventListener('click', function(e) {
      e.stopPropagation();
      cancelReplace();
      var upBtn = document.querySelector('#cloneUpload input[type="file"], #voiceUploadBtn, .voice-upload-btn');
      if (upBtn) upBtn.click();
    });
    grid.appendChild(upCard);
  }

  function resetDefaultVoice() {
    state.speaker.selectedVoice = state.lang === 'en' ? 'en_male' : 'ru_male';
    state.voice.key = state.lang === 'en' ? 'am_michael' : 'eugene';
    if (Array.isArray(state.speaker.slots)) {
      state.speaker.slots.forEach(function(s) { s.profile = null; });
    }
    if (hasAuth()) {
      const headers = { 'Content-Type': 'application/json', 'X-Device-Id': state.deviceId };
      if (state.token) headers.Authorization = 'Bearer ' + state.token;
      fetch(API + '/api/voice/reset-voiceover', { method: 'POST', headers }).catch(function() {});
    }
    lsSet('dv_voice_key', state.voice.key);
    renderVoiceCards();
    toast(state.lang === 'en' ? 'Default voice restored' : 'Голос по умолчанию восстановлен');
  }

  function renderSpeakerStyles() {
    const active = speakerStyleKey();
    $$('#stylePresets .style-btn').forEach((button) => {
      const on = button.dataset.style === active;
      button.classList.toggle('is-active', on);
      button.setAttribute('aria-pressed', String(on));
    });
    // Voice cards are always visible (no longer hidden under clone-only)
    renderVoiceCards();
  }

  async function loadSpeakerStyles() {
    try {
      const data = await api('/api/voice/speaker-styles');
      if (Array.isArray(data.styles) && data.styles.length) state.speaker.catalog = data.styles;
      if (Array.isArray(data.slots)) {
        state.speaker.slots = data.slots;
        // Default selected voice: first available preset
        const firstWithPreset = data.slots.find((s) => s.preset_available || (s.profile && s.profile.has_reference));
        if (firstWithPreset) {
          state.speaker.selectedVoice = `${firstWithPreset.lang}_${firstWithPreset.gender}`;
        } else {
          state.speaker.selectedVoice = state.speaker.selectedVoice || 'ru_male';
        }
      }
      if (data.style && SPEAKER_STYLES.includes(data.style)) {
        state.speaker.style = data.style;
        lsSet('dv_speaker_style', state.speaker.style);
      }
    } catch (_) {
      // Offline / cold start: fallback with preset info
      state.speaker.selectedVoice = state.speaker.selectedVoice || 'ru_male';
      // If no slot data loaded, create fallback slots with presets assumed available
      if (!state.speaker.slots || state.speaker.slots.length === 0) {
        state.speaker.slots = SPEAKER_SLOTS.map((s) => ({
          lang: s.lang,
          gender: s.gender,
          label: s.label,
          preset_available: true,
          preset_name: 'Базовый образец',
          profile: null,
        }));
      }
    }
    renderSpeakerStyles();
  }

  async function setSpeakerStyle(key) {
    if (!SPEAKER_STYLES.includes(key)) return;
    state.speaker.style = key;
    lsSet('dv_speaker_style', key);
    renderSpeakerStyles();
    if (!hasAuth()) return;
    try {
      await api('/api/voice/speaker-style', { method: 'POST', body: { style: key, lang: state.lang }, keepSession: true });
    } catch (_) { /* the choice is already saved locally */ }
  }

  /* Eco mode (default ON for weak devices): no heavy blur/shadow/animations,
     compact audio bitrate and max_tokens=180. Persisted in localStorage. */
  function isEcoMode() {
    return document.documentElement.classList.contains('eco-mode');
  }
  function applyEcoMode(on) {
    document.documentElement.classList.toggle('eco-mode', on);
    const btn = $('#ecoModeBtn');
    if (btn) {
      btn.textContent = on ? '🌱 Эко-режим' : '⚡ Обычный режим';
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }
  function initEcoMode() {
    let stored = null;
    try { stored = localStorage.getItem('dvoice_eco_mode'); } catch (_) {}
    applyEcoMode(stored === null ? true : stored === '1');
    const btn = $('#ecoModeBtn');
    if (btn) btn.addEventListener('click', () => {
      const next = !isEcoMode();
      applyEcoMode(next);
      try { localStorage.setItem('dvoice_eco_mode', next ? '1' : '0'); } catch (_) {}
    });
  }

  async function humanizeOpening() {
    const field = $('#callOpening');
    const button = $('#humanizeBtn');
    const note = $('#humanizeNote');
    if (!field) return;
    const text = String(field.value || '').trim();
    if (!text) {
      toast(state.lang === 'en' ? 'Type the script first' : 'Сначала впишите текст стартовой фразы', true);
      field.focus();
      return;
    }
    if (button) { button.disabled = true; button.classList.add('is-busy'); }
    if (note) {
      note.className = 'field-hint';
      note.textContent = state.lang === 'en' ? 'Directing pauses and tone…' : 'Расставляю живые паузы и интонацию…';
    }
    try {
      const data = await api('/api/voice/humanize-text', {
        method: 'POST',
        body: {
          text: text.slice(0, 400),
          style: speakerStyleKey(),
          lang: state.lang,
          auto_breath: autoBreathEnabled(),
          use_llm: true,
          eco: isEcoMode(),
          max_tokens: isEcoMode() ? 180 : 500
        }
      });
      field.value = String(data.text || text).slice(0, 400);
      saveOpeningForLang(state.lang);
      persistField(field);
      if (note) {
        note.className = 'field-hint is-ok';
        const bits = [];
        if (data.breaths) bits.push(`${data.breaths} ${state.lang === 'en' ? 'beats' : 'пауз'}`);
        if (Array.isArray(data.wording) && data.wording.length) bits.push(`${data.wording.length} ${state.lang === 'en' ? 'live phrases' : 'живых связок'}`);
        note.textContent = `${data.engine === 'llm' ? (state.lang === 'en' ? 'LLM' : 'LLM-режиссёр') : (state.lang === 'en' ? 'Rules' : 'Правила')}: ${bits.join(' · ') || (state.lang === 'en' ? 'script updated' : 'текст обновлён')}. ${state.lang === 'en' ? 'Edit it before voicing.' : 'Проверьте и отредактируйте перед озвучкой.'}`;
      }
      toast(state.lang === 'en' ? 'Live intonation added' : 'Живые интонации расставлены');
    } catch (err) {
      if (note) {
        note.className = 'field-hint is-error';
        note.textContent = `${state.lang === 'en' ? 'Humanize failed' : 'Не удалось расставить интонации'}: ${err && err.message ? err.message : '—'}`;
      }
      toast(state.lang === 'en' ? 'Humanize failed' : 'Не удалось расставить интонации', true);
    } finally {
      if (button) { button.disabled = false; button.classList.remove('is-busy'); }
    }
  }

  /* Instant, fully client-side "live intonation" pass: short comma/dash beats,
     em-dashes and exclamations for a lively phone read. No network and no LLM,
     and no stress marks or long "..." pauses, so gpt-4o-mini-tts acts the
     script out without over-emphasis. */
  function livenIntonation() {
    const field = $('#callOpening');
    if (!field) return;
    let text = String(field.value || '').trim();
    if (!text) {
      toast(state.lang === 'en' ? 'Type the script first' : 'Сначала впишите текст стартовой фразы', true);
      field.focus();
      return;
    }
    text = state.lang === 'en' ? livenEn(text) : livenRu(text);
    field.value = text.slice(0, 400);
    saveOpeningForLang(state.lang);
    persistField(field);
    toast(state.lang === 'en' ? 'Live intonation added' : 'Интонации оживлены');
  }

  function livenRu(text) {
    let t = String(text || '');
    // Long ellipses collapse to a short comma beat (never a long dead-air pause).
    t = t.replace(/\.{2,}|…+/g, ', ');
    // Em-dash before a call-to-action / offer for a natural beat.
    t = t.replace(/(?<!—)\s+(давайте|посмотрите|скину|отправим|пришлём|расскажу|подскажу|предложу|сделаем)\b/gi, ' — $1');
    // Enthusiastic reveals turn into exclamations.
    t = t.replace(/(отличные отзывы|нет сайта|бесплатный пример|бесплатный макет|выгодно|бесплатно)([.!?]?)/gi, '$1!');
    // Tidy accidental duplicates and spacing.
    t = t.replace(/\s*,\s*,+/g, ', ').replace(/\s+/g, ' ').trim();
    return t;
  }

  function livenEn(text) {
    let t = String(text || '');
    t = t.replace(/\.{2,}|…+/g, ', ');
    t = t.replace(/(?<!—)\s+(can I|let me|I'd|I will|shall we|would you|take a look)\b/gi, ' — $1');
    t = t.replace(/(great reviews|no website|free demo|free sample)([.!?]?)/gi, '$1!');
    t = t.replace(/\s*,\s*,+/g, ', ').replace(/\s+/g, ' ').trim();
    return t;
  }

  function slotLabel(lang, gender) {
    const slot = SPEAKER_SLOTS.find((s) => s.lang === lang && s.gender === gender);
    return slot ? `${slot.flag} ${slot.label}` : `${lang}/${gender}`;
  }

  async function uploadVoiceSample(file, lang, gender) {
    if (!file) return;
    if (!hasAuth()) {
      toast('Войдите, чтобы сохранить образец диктора в профиль', true);
      openAuth('register');
      return;
    }
    if (!/\.(mp3|wav|ogg)$/i.test(file.name)) {
      toast('Нужен файл .mp3, .wav или .ogg', true);
      return;
    }
    if (file.size > 8 * 1024 * 1024) {
      toast('Образец больше 8 МБ — загрузите короткий фрагмент', true);
      return;
    }
    const form = new FormData();
    form.append('file', file);
    form.append('style', 'clone');
    form.append('lang', lang);
    form.append('gender', gender);
    const headers = { 'X-Device-Id': state.deviceId };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    try {
      const response = await fetch(`${API}/api/voice/reference`, {
        method: 'POST', headers, body: form, cache: 'no-store'
      });
      let data = {};
      try { data = await response.json(); } catch (_) { /* empty */ }
      if (!response.ok) {
        const detail = typeof data.detail === 'string' ? data.detail : `HTTP ${response.status}`;
        throw new Error(detail);
      }
      // Update the matching slot in place.
      const idx = (state.speaker.slots || []).findIndex((s) => s.lang === lang && s.gender === gender);
      if (idx >= 0) state.speaker.slots[idx].profile = data.profile || null;
      state.speaker.style = 'clone';
      lsSet('dv_speaker_style', 'clone');
      renderSpeakerStyles();
      toast(data.elevenlabs && data.elevenlabs.cloned ? 'Образец принят, голос клонирован' : 'Образец принят, диктор подстроен');
    } catch (err) {
      toast(`Загрузка образца не удалась: ${err && err.message ? err.message : '—'}`, true);
    }
  }

  async function playVoiceReference(lang, gender) {
    const profile = slotProfile(lang, gender);
    const hasRef = Boolean(profile && profile.has_reference);
    // A built-in preset copied into the slot ("preset_ru_male.wav") is not the
    // operator's own recording: clicking it must speak the CURRENT textarea
    // text with this speaker, otherwise the button plays a canned sample.
    const isPresetProfile = hasRef &&
      String(profile.reference_name || '').toLowerCase().indexOf('preset_') === 0;
    if (hasRef && !isPresetProfile) {
      // The operator uploaded this sample: play their own reference file.
      if (!hasAuth()) { openAuth('login'); return; }
      try {
        const query = `?lang=${encodeURIComponent(lang)}&gender=${encodeURIComponent(gender)}`;
        const response = await fetch(`${API}/api/voice/reference/audio${query}`, {
          headers: { Authorization: `Bearer ${state.token}`, 'X-Device-Id': state.deviceId },
          cache: 'no-store'
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.onended = () => { try { URL.revokeObjectURL(url); } catch (_) { /* ignore */ } };
        audio.onerror = () => { try { URL.revokeObjectURL(url); } catch (_) { /* ignore */ } };
        await audio.play();
      } catch (_) {
        toast('Образец ещё не загружен', true);
      }
      return;
    }
    // Built-in preset or active speaker: voice the operator's CURRENT text with
    // this slot's language and gender instead of replaying a canned WAV sample.
    const slotVoice = resolveVoiceKey(SPEAKER_SLOT_VOICES[`${lang}_${gender}`] || state.voice.key);
    try {
      const url = await fetchLiveVoice(livePreviewText(), slotVoice, lang);
      const audio = new Audio(url);
      audio.volume = 1;
      audio.onended = () => { try { URL.revokeObjectURL(url); } catch (_) { /* ignore */ } };
      await audio.play();
      return;
    } catch (_) {
      // TTS unreachable: fall back to the built-in sample so the button still works.
      const base = API || window.location.origin;
      const audio = new Audio(`${base}/api/voice/presets/${lang}_${gender}.wav`);
      audio.volume = 1.0;
      audio.play().catch((e) => toast('Не удалось воспроизвести: ' + (e.message || e), true));
    }
  }

  async function deleteVoiceReference(lang, gender) {
    if (!hasAuth()) return;
    try {
      const query = `?lang=${encodeURIComponent(lang)}&gender=${encodeURIComponent(gender)}`;
      const response = await fetch(`${API}/api/voice/reference${query}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${state.token}`, 'X-Device-Id': state.deviceId },
        cache: 'no-store'
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const idx = (state.speaker.slots || []).findIndex((s) => s.lang === lang && s.gender === gender);
      if (idx >= 0) state.speaker.slots[idx].profile = null;
      // Re-select this slot's preset as default
      state.speaker.selectedVoice = `${lang}_${gender}`;
      renderSpeakerStyles();
      toast('Образец удалён, восстановлен встроенный диктор');
    } catch (_) {
      toast('Не удалось удалить образец', true);
    }
  }

  async function selectPresetVoice(lang, gender) {
    if (!hasAuth()) {
      openAuth('login');
      return;
    }
    try {
      const query = `?lang=${encodeURIComponent(lang)}&gender=${encodeURIComponent(gender)}`;
      const response = await fetch(`${API}/api/voice/select-preset${query}`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${state.token}`, 'X-Device-Id': state.deviceId },
        cache: 'no-store'
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
      // Update the slot profile
      const idx = (state.speaker.slots || []).findIndex((s) => s.lang === lang && s.gender === gender);
      if (idx >= 0) state.speaker.slots[idx].profile = data.profile || null;
      state.speaker.style = 'clone';
      lsSet('dv_speaker_style', 'clone');
      renderSpeakerStyles();
      toast(`🎙 «${data.message || 'Пресет установлен'}»`);
    } catch (err) {
      toast(`Не удалось применить голос: ${err && err.message ? err.message : '—'}`, true);
    }
  }

  async function resetVoiceover() {
    if (!hasAuth()) {
      openAuth('login');
      return;
    }
    if (!confirm('Сбросить все голоса дикторов на стандартные TTS-голоса?')) return;
    try {
      const response = await fetch(`${API}/api/voice/reset-voiceover`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${state.token}`, 'X-Device-Id': state.deviceId },
        cache: 'no-store'
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
      // Clear all slot profiles and reset selection
      if (Array.isArray(state.speaker.slots)) {
        state.speaker.slots.forEach((s) => { s.profile = null; });
      }
      state.speaker.style = 'live';
      state.speaker.selectedVoice = 'ru_male';
      lsSet('dv_speaker_style', 'live');
      renderSpeakerStyles();
      toast(data.message || 'Голоса сброшены');
    } catch (err) {
      toast(`Ошибка сброса: ${err && err.message ? err.message : '—'}`, true);
    }
  }

  function providerLabels(provider, engine) {
    const raw = String(provider || '').trim();
    // The server sends the exact engine and voice, e.g.
    // "Polza gpt-4o-mini-tts (verse)": show it verbatim, never a guess.
    if (raw && /[()]/.test(raw)) {
      return { ru: `Озвучено: ${raw}`, en: `Voiced by: ${raw}` };
    }
    const value = String(engine || raw || '').trim().toLowerCase();
    if (value === 'polza') {
      return { ru: `Озвучено: ${raw || 'Polza.ai · openai/gpt-4o-mini-tts'}`, en: `Voiced by: ${raw || 'Polza.ai · openai/gpt-4o-mini-tts'}` };
    }
    if (value === 'elevenlabs') {
      return { ru: 'Озвучено: ElevenLabs Studio', en: 'Voiced by: ElevenLabs Studio' };
    }
    if (value === 'kokoro') {
      return { ru: 'Озвучено: локальный Kokoro (CPU)', en: 'Voiced by: local Kokoro (CPU)' };
    }
    if (value === 'fish-audio') {
      return { ru: 'Озвучено: Fish Audio, клон голоса', en: 'Voiced by: Fish Audio clone' };
    }
    if (value === 'edge-tts') {
      return {
        ru: 'Озвучено: нативный русский нейроголос Microsoft Edge',
        en: 'Voiced by: native Russian Microsoft Edge neural voice'
      };
    }
    return {
      ru: 'Озвучено: нейроголос сервера',
      en: 'Voiced by: server neural voice'
    };
  }

  // Real X-TTS-Provider header (engine + exact voice) under the preview button.
  function setProviderNote(header) {
    const el = $('#ttsProviderNote');
    if (!el) return;
    const value = String(header || '').trim();
    el.textContent = value
      ? (state.lang === 'en' ? `Engine: ${value}` : `Движок: ${value}`)
      : '';
    el.hidden = !value;
  }

  // The opener field is the single source of the spoken preview: whatever the
  // user typed there ("Стартовая фраза / шаблон начала звонка") is voiced with
  // the selected voice and language through Polza.ai (no browser robot).
  // An empty field falls back to the default live preview line.
  function previewTextFromOpener() {
    const field = $('#callOpening');
    return String(field && field.value ? field.value : '').trim().slice(0, 400);
  }

  function livePreviewText() {
    const custom = previewTextFromOpener();
    if (custom) return custom;
    return state.lang === 'en'
      ? "Hi! I'm calling from AI Voice. How is your day going so far?"
      : 'Здравствуйте! Это AI.Voice. Смотрите, я звоню вашим клиентам, отвечаю на вопросы и записываю на услугу.';
  }

  // The only voice path for buttons and calls: a fresh POST to /api/voice/tts
  // with a unique t=... so neither the browser nor a CDN can replay a stale MP3.
  // There is deliberately no window.speechSynthesis fallback anywhere in the
  // client: a server error is shown as text, never hidden behind a robot voice.
  async function fetchLiveVoice(text, key, lang) {
    const spokenLang = lang === 'en' || lang === 'ru' ? lang : state.lang;
    const response = await fetch(`${API}/api/voice/tts?t=${Date.now()}`, {
      method: 'POST',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        'Cache-Control': 'no-cache',
        Pragma: 'no-cache'
      },
      body: JSON.stringify({
        text: String(text),
        // Never send the "custom" UI label: it is not a library voice.
        voice: resolveVoiceKey(key),
        lang: spokenLang,
        speed: state.voice.speed,
        style: speakerStyleKey(),
        auto_breath: autoBreathEnabled()
      })
    });
    if (!response.ok) {
      let message = '';
      try {
        const raw = await response.text();
        try {
          const data = JSON.parse(raw);
          message = typeof data.detail === 'string'
            ? data.detail
            : (data.detail && data.detail.message) || data.message || raw;
        } catch (_) { message = raw; }
      } catch (_) { message = ''; }
      throw new Error(String(message || `HTTP ${response.status}`).slice(0, 300));
    }
    state.audio.provider = String(response.headers.get('X-TTS-Provider') || '').trim();
    state.audio.engine = String(response.headers.get('X-TTS-Engine') || 'polza').trim();
    setProviderNote(state.audio.provider);
    const blob = await response.blob();
    if (!blob.size) throw new Error('Сервер вернул пустой аудиофайл');
    return URL.createObjectURL(blob);
  }

  async function playVoicePreview(key, button, lang) {
    const status = $('#voiceTestNote');
    if (button) setBusy(button, true, '…');
    setVoiceTestState(false);

    // Every "▶ Послушать" synthesizes the operator's actual text from the
    // opener field with the selected voice, language, gender and speaker
    // preset. The old static-preset shortcut is gone on purpose: it played a
    // canned sample instead of what the user typed. The preset WAV is now only
    // a last-resort fallback when the TTS engine itself is unreachable.

    let objectUrl = '';
    try {
      if (status) {
        status.textContent = state.lang === 'en'
          ? 'Generating live voice…'
          : 'Генерирую живой голос...';
      }
      // The spoken text is read from the textarea at click time, so whatever
      // the operator typed ("привет" included) is exactly what gets voiced.
      objectUrl = await fetchLiveVoice(livePreviewText(), resolveVoiceKey(key), lang);
      const audio = new Audio(objectUrl);
      audio.volume = 1;
      const cleanup = () => {
        if (objectUrl) { try { URL.revokeObjectURL(objectUrl); } catch (_) { /* ignore */ } }
        objectUrl = '';
      };
      audio.onended = () => {
        setVoiceTestState(false);
        cleanup();
      };
      audio.onerror = () => {
        setVoiceTestState(false);
        if (status) status.textContent = 'Ошибка озвучки: браузер не смог воспроизвести MP3.';
        cleanup();
      };
      setVoiceTestState(true);
      await audio.play();
      // The real X-TTS-Provider (engine + voice) lives on its own small line
      // under the button; the status line stays a plain status.
      if (status) status.textContent = state.lang === 'en' ? 'Live voice is playing.' : 'Играет живой голос.';
      const accountStatus = $('#accountVoiceStatus');
      if (accountStatus) accountStatus.textContent = state.lang === 'en' ? 'Playing…' : 'Играет…';
    } catch (err) {
      if (objectUrl) { try { URL.revokeObjectURL(objectUrl); } catch (_) { /* ignore */ } }
      // Last resort only: TTS itself failed, so play the built-in sample.
      const slot = activeSpeakerSlot();
      if (slot) {
        const presetUrl = `${API || window.location.origin}/api/voice/presets/${slot.lang}_${slot.gender}.wav`;
        try {
          const audio = new Audio(presetUrl);
          audio.volume = 1;
          audio.onended = () => setVoiceTestState(false);
          setVoiceTestState(true);
          await audio.play();
          if (status) status.textContent = '▶ Играет встроенный образец диктора (ТТС недоступен)';
          if (button) setBusy(button, false);
          return;
        } catch (_) { /* keep the real error below */ }
      }
      const message = err && err.message ? err.message : 'сервер вернул ошибку';
      if (status) {
        status.textContent = state.lang === 'en'
          ? `Voice error: ${message}`
          : `Ошибка озвучки: ${message}`;
      }
      toast(state.lang === 'en' ? 'Preview failed' : 'Не удалось воспроизвести превью', true);
    } finally {
      if (button) setBusy(button, false);
    }
  }

  function readVoiceControls() {
    const select = $('#voiceSelect');
    const selectValue = select ? select.value : '';
    state.voice.key = selectValue || state.voice.key || (state.voiceLibrary[0] ? state.voiceLibrary[0].key : 'eugene');
    // Heal a stale "custom" saved by an older build: it is a card label, not a
    // library voice, so the request would otherwise be rejected with 422.
    if (state.voice.key === 'custom') state.voice.key = resolveVoiceKey('custom');

    state.voice.speed = Number($('#voiceSpeed') ? $('#voiceSpeed').value : NATURAL_SPEED);
    lsSet('dv_voice_key', state.voice.key);

    lsSet('dv_voice_speed', state.voice.speed);

    if ($('#voiceSpeedOut')) $('#voiceSpeedOut').textContent = `${state.voice.speed.toFixed(2)}x`;
    renderVoiceCards();
  }

  /* ---------------- comfort noise (live phone line) ---------------- */
  function ensureComfortNoise() {
    try {
      if (!state.audio.noise) {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        const ctx = new Ctx();
        const seconds = 2;
        const buffer = ctx.createBuffer(1, ctx.sampleRate * seconds, ctx.sampleRate);
        const data = buffer.getChannelData(0);
        let last = 0;
        for (let i = 0; i < data.length; i += 1) {
          const white = Math.random() * 2 - 1;
          last = (last + 0.02 * white) / 1.02;
          data[i] = last * 3.2 + white * 0.02;
        }
        const source = ctx.createBufferSource();
        source.buffer = buffer;
        source.loop = true;
        const gain = ctx.createGain();
        gain.gain.value = 0.04;
        source.connect(gain);
        gain.connect(ctx.destination);
        source.start();
        state.audio.noise = { ctx, source, gain };
      }
      if (state.audio.noise.ctx.state === 'suspended') {
        state.audio.noise.ctx.resume().catch(() => {});
      }
    } catch (_) { /* audio context is best-effort */ }
  }

  function stopComfortNoise() {
    const noise = state.audio.noise;
    if (!noise) return;
    state.audio.noise = null;
    try {
      const now = noise.ctx.currentTime;
      noise.gain.gain.setValueAtTime(noise.gain.gain.value, now);
      noise.gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.25);
      setTimeout(() => {
        try { noise.source.stop(); } catch (_) { /* ignore */ }
        noise.ctx.close().catch(() => {});
      }, 280);
    } catch (_) { /* ignore */ }
  }

  function stopAudio(silent) {
    state.audio.token += 1;
    const audio = state.audio.el;
    if (audio) {
      try { audio.pause(); } catch (_) { /* ignore */ }
      audio.src = '';
    }
    if (state.audio.fresh && state.audio.url) {
      try { URL.revokeObjectURL(state.audio.url); } catch (_) { /* ignore */ }
    }
    const line = lineByIndex(state.audio.line);
    state.audio.el = null;
    state.audio.url = '';
    state.audio.text = '';
    state.audio.fresh = false;
    if (!silent && line && line.callId && line.status === 'speaking') setLineStatus(line, 'listening');
  }

  function speechCacheKey(text) {
    return `${state.lang}|${state.voice.key}|${state.voice.rate}|${state.voice.pitch}|${state.voice.speed}|${text}`;
  }

  async function fetchSpeechUrl(text, fresh) {
    const key = speechCacheKey(text);
    if (!fresh) {
      const cached = state.audio.cache.get(key);
      if (cached) return cached;
    }
    const controller = new AbortController();
    // gpt-4o-mini-tts may render for 10-35 s after the 200 OK; the old 18 s
    // abort killed a valid stream. Stay just above the server's 90 s read cap.
    const timer = setTimeout(() => controller.abort(), 95000);
    let response;
    try {
      // fresh=true adds a unique t=... so the click always gets a new stream.
      response = await fetch(`${API}/api/voice/tts${fresh ? `?t=${Date.now()}` : ''}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' },
        cache: 'no-store',
        signal: controller.signal,
        body: JSON.stringify({
          text: String(text),
          voice: resolveVoiceKey(state.voice.key),
          lang: state.lang,
          speed: state.voice.speed,
          rate: `${state.voice.rate >= 0 ? '+' : ''}${state.voice.rate}%`,
          pitch: `${state.voice.pitch >= 0 ? '+' : ''}${state.voice.pitch}Hz`,
          style: speakerStyleKey(),
          auto_breath: autoBreathEnabled()
        })
      });
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      let message = '';
      try {
        const raw = await response.text();
        try {
          const data = JSON.parse(raw);
          message = typeof data.detail === 'string'
            ? data.detail
            : (data.detail && data.detail.message) || data.message || raw;
        } catch (_) { message = raw; }
      } catch (_) { message = ''; }
      throw new Error(String(message || `TTS ${response.status}`).slice(0, 300));
    }
    state.audio.provider = String(response.headers.get('X-TTS-Provider') || '').trim();
    state.audio.engine = String(response.headers.get('X-TTS-Engine') || 'server').trim();
    setProviderNote(state.audio.provider);
    const blob = await response.blob();
    if (!blob.size) throw new Error('Сервер вернул пустой аудиофайл');
    const url = URL.createObjectURL(blob);
    if (fresh) return url;
    state.audio.cache.set(key, url);
    while (state.audio.cache.size > 64) {
      const oldest = state.audio.cache.keys().next().value;
      const stale = state.audio.cache.get(oldest);
      state.audio.cache.delete(oldest);
      if (stale) { try { URL.revokeObjectURL(stale); } catch (_) { /* ignore */ } }
    }
    return url;
  }

  async function playText(text, lineIndex, force, fresh) {
    if (!text) return false;
    if (!force && !$('#ttsToggle').checked) return false;
    if (!force && lineIndex !== state.dial.active) return false;
    stopAudio(true);
    const token = state.audio.token;
    state.audio.lastError = '';
    try {
      const url = await fetchSpeechUrl(text, Boolean(fresh));
      if (token !== state.audio.token) return false;
      const audio = new Audio(url);
      state.audio.el = audio;
      state.audio.url = url;
      state.audio.text = text;
      state.audio.line = lineIndex || 0;
      state.audio.fresh = Boolean(fresh);
      const line = lineByIndex(lineIndex);
      if (line) setLineStatus(line, 'speaking');
      audio.onended = () => {
        if (state.audio.el === audio) {
          if (state.audio.fresh) {
            try { URL.revokeObjectURL(url); } catch (_) { /* ignore */ }
            state.audio.fresh = false;
          }
          state.audio.el = null;
          state.audio.url = '';
          if (line && line.status === 'speaking') setLineStatus(line, 'listening');
        }
      };
      await audio.play();
      return true;
    } catch (err) {
      state.audio.lastError = err && err.message ? err.message : 'сервер вернул ошибку';
      if (lineIndex) {
        const line = lineByIndex(lineIndex);
        if (line && line.status === 'speaking') setLineStatus(line, 'listening');
      }
      return false;
    }
  }

  function setVoiceTestState(playing) {
    const button = $('#voiceTestBtn');
    if (!button) return;
    button.classList.toggle('playing', Boolean(playing));
    if (playing) setProviderNote(state.audio.provider);
  }

  async function testVoice() {
    if (state.audio.el) {
      stopAudio();
      setVoiceTestState(false);
      $('#voiceTestNote').textContent = 'Озвучка остановлена.';
      return;
    }

    // The hero button speaks exactly what the operator typed in the opener
    // textarea with the selected speaker. The old static-preset shortcut is
    // gone on purpose: it played a canned WAV and ignored the typed text.
    readVoiceControls();
    $('#voiceTestNote').textContent = state.lang === 'en'
      ? 'Generating live voice…'
      : 'Генерирую живой голос...';
    // fresh=true: no client cache, unique t=... on every click.
    const ok = await playText(livePreviewText(), 0, true, true);
    setVoiceTestState(ok);
    if (ok) {
      $('#voiceTestNote').textContent = state.lang === 'en'
        ? 'Voice is live. Check pace and pitch before the call.'
        : 'Голос звучит. Проверьте темп и тон перед звонком.';
      return;
    }
    const reason = state.audio.lastError || 'сервер вернул ошибку';
    $('#voiceTestNote').textContent = state.lang === 'en'
      ? `Voice error: ${reason}`
      : `Ошибка озвучки: ${reason}`;
  }

  /* ---------------- text editing & intonation buttons ---------------- */
  async function editCallOpeningText() {
    const field = $('#callOpening');
    const status = $('#voiceToolsStatus');
    if (!field) return;
    const text = field.value.trim();
    if (!text) {
      if (status) status.textContent = '✏️ Введите текст для редакции.';
      return;
    }
    if (status) status.textContent = '✏️ Редактирую...';
    try {
      const resp = await fetch(`${API}/api/voice/text-edit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      field.value = data.text || text;
      if (status) status.textContent = '✏️ Текст отредактирован.';
    } catch (err) {
      if (status) status.textContent = `✏️ Ошибка: ${err.message}`;
    }
  }

  async function intonateCallOpeningText() {
    const field = $('#callOpening');
    const status = $('#voiceToolsStatus');
    if (!field) return;
    const text = field.value.trim();
    if (!text) {
      if (status) status.textContent = '🎭 Введите текст для расстановки пауз.';
      return;
    }
    if (status) status.textContent = '🎭 Расставляю интонации...';
    try {
      const resp = await fetch(`${API}/api/voice/text-intonate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      field.value = data.text || text;
      if (status) status.textContent = '🎭 Интонации расставлены.';
    } catch (err) {
      if (status) status.textContent = `🎭 Ошибка: ${err.message}`;
    }
  }

  /* ---------------- services ---------------- */
  const ICONS = {
    trial: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 4h14v5a7 7 0 0 1-14 0V4Z"/><path d="M9 20h6M12 16v4"/></svg>',
    freelancer: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z" stroke-linejoin="round"/></svg>',
    business: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 19V9m5 10V5m5 14v-7m5 7V3"/><path d="M2 21h20"/></svg>',
    enterprise: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 21V7l6-4v18M9 21V9l6 3v9M15 21v-5l6-2v7"/><path d="M2 21h20"/></svg>',
    mockups: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 9h18M8 14h8M8 17h5"/></svg>',
    texts: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M6 3h9l4 4v14H6V3Z"/><path d="M15 3v5h5M9 12h7M9 16h7M9 8h2"/></svg>',
    combo_template: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="3" y="3" width="10" height="10" rx="2"/><rect x="11" y="11" width="10" height="10" rx="2"/></svg>',
    leads100: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7"/></svg>',
    geo_audit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11Z"/><circle cx="12" cy="10" r="2.5"/></svg>',
    scripts10: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M7 4h10a2 2 0 0 1 2 2v14H7a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z"/><path d="M9 8h6M9 12h6M9 16h4"/></svg>',
    combo_quick: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 8h16v12H4V8Z"/><path d="M2 8h20M9 5V3h6v2M9 12h6"/></svg>',
    combo_scale: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 20V10m5 10V4m5 16v-7m5 7V7"/><path d="M2 21h20"/></svg>'
  };

  function renderServices() {
    const grid = $('#serviceGrid');
    if (!grid) return;
    grid.innerHTML = '';
    (state.catalog.services || FALLBACK_SERVICES).forEach((service) => {
      const localized = state.lang === 'en' ? (EN_SERVICES[service.id] || {}) : {};
      const card = document.createElement('article');
      card.className = 'service-card glass';
      if (service.id === 'business') card.classList.add('popular');

      const hasQty = Boolean(service.quantity);
      const top = document.createElement('div');
      top.className = 'service-top';
      const icon = document.createElement('span');
      icon.className = 'service-icon';
      icon.innerHTML = ICONS[service.id] || ICONS.freelancer;
      top.appendChild(icon);
      const badgeText = localized.badge || service.badge;
      if (badgeText) {
        const badge = document.createElement('span');
        badge.className = 'service-badge';
        badge.textContent = badgeText;
        top.appendChild(badge);
      }

      const title = document.createElement('h3');
      title.textContent = localized.title || service.title;
      const sub = document.createElement('p');
      sub.className = 'service-sub';
      sub.textContent = localized.subtitle || service.subtitle;

      const price = document.createElement('div');
      price.className = 'service-price';
      const strong = document.createElement('strong');
      strong.textContent = service.price === 0 ? (state.lang === 'en' ? 'Free' : '0 ₽') : money(service.price);
      const unit = document.createElement('span');
      if (service.price === 0) unit.textContent = state.lang === 'en' ? '/ test' : '/ тест';
      else if (service.unit === 'мес') unit.textContent = state.lang === 'en' ? '/ month' : '/ месяц';
      else if (hasQty) unit.textContent = state.lang === 'en' ? 'per 1 pc' : `за 1 ${pluralUnit(service, 1)}`;
      else unit.textContent = state.lang === 'en' ? '/ once' : '/ раз';
      price.append(strong, unit);

      const meta = document.createElement('p');
      meta.className = 'service-meta';
      if (service.kind === 'tariff') {
        meta.textContent = state.lang === 'en'
          ? `Up to ${service.calls_per_day} calls/day · ${service.lines} ${service.lines === 1 ? 'line' : 'lines'}`
          : `До ${service.calls_per_day} звонков/день · ${service.lines} ${service.lines === 1 ? 'линия' : 'линий'}`;
      } else if (hasQty) {
        meta.textContent = state.lang === 'en'
          ? `from ${money(service.price)} to ${money(service.price * service.quantity.max)} · 1–${service.quantity.max} pcs`
          : `от ${money(service.price)} до ${money(service.price * service.quantity.max)} · 1–${service.quantity.max} ${pluralUnit(service, service.quantity.max)}`;
      } else if (service.compare_at) {
        meta.textContent = state.lang === 'en' ? `instead of ${money(service.compare_at)}` : `вместо ${money(service.compare_at)}`;
      }

      const features = document.createElement('ul');
      features.className = 'service-features';
      (localized.features || service.features || []).forEach((feature) => {
        const li = document.createElement('li');
        li.textContent = feature;
        features.appendChild(li);
      });

      const cta = document.createElement('div');
      cta.className = 'service-cta';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = service.id === 'trial' ? 'btn ghost' : 'btn primary';
      button.textContent = service.id === 'trial'
        ? (state.lang === 'en' ? 'Start for free' : 'Начать бесплатно')
        : hasQty
          ? (state.lang === 'en' ? 'Choose and order' : 'Выбрать и оформить')
          : (state.lang === 'en' ? 'Pay via SBP' : 'Оплатить по СБП');
      button.dataset.service = service.id;
      button.dataset.action = service.id === 'trial' ? 'trial' : 'buy';
      cta.appendChild(button);

      card.append(top, title, sub, price, meta, features, cta);
      grid.appendChild(card);
    });
    observeReveals();
    bindTilt();
  }

  function bindTilt() {
    const grid = $('#serviceGrid');
    if (!grid || grid.dataset.tiltBound) return;
    grid.dataset.tiltBound = '1';
    grid.addEventListener('pointermove', (event) => {
      if (event.pointerType === 'touch') return;
      const card = event.target.closest('.service-card');
      if (!card) return;
      const rect = card.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const rx = ((y - rect.height / 2) / rect.height) * -5;
      const ry = ((x - rect.width / 2) / rect.width) * 5;
      card.style.setProperty('--rx', `${rx.toFixed(2)}deg`);
      card.style.setProperty('--ry', `${ry.toFixed(2)}deg`);
      card.style.setProperty('--mx', `${x}px`);
      card.style.setProperty('--my', `${y}px`);
    });
    grid.addEventListener('pointerleave', (event) => {
      const card = event.target.closest('.service-card');
      if (card) { card.style.setProperty('--rx', '0deg'); card.style.setProperty('--ry', '0deg'); }
    });
    grid.addEventListener('pointerout', (event) => {
      const card = event.target.closest('.service-card');
      if (card && !card.contains(event.relatedTarget)) {
        card.style.setProperty('--rx', '0deg');
        card.style.setProperty('--ry', '0deg');
      }
    });
  }

  /* ---------------- reveal ---------------- */
  let revealObserver = null;
  function observeReveals() {
    if (!('IntersectionObserver' in window) || reducedMotion) {
      $$('[data-reveal], .service-card').forEach((el) => el.classList.add('in'));
      return;
    }
    if (!revealObserver) {
      revealObserver = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('in');
            revealObserver.unobserve(entry.target);
          }
        });
      }, { threshold: 0.1, rootMargin: '0px 0px -24px' });
    }
    $$('[data-reveal], .service-card').forEach((el) => {
      el.classList.add('reveal');
      revealObserver.observe(el);
    });
  }

  /* ---------------- auth ---------------- */
  function openAuth(mode = 'login') {
    // AUTH_ENABLED=false: a login window is never shown. Every explicit call
    // (header button, a locked action, a deep link) simply keeps the working
    // cabinet open as the guest administrator.
    if (!AUTH_ENABLED) { ensureGuestSession(); return; }
    resetAuthFlow();
    setAuthMode(mode);
    $('#authModal').classList.remove('hidden');
    document.body.classList.add('no-scroll');
    setTimeout(() => $('#authPhone').focus(), 60);
  }
  function closeAuth() {
    resetAuthFlow();
    $('#authModal').classList.add('hidden');
    document.body.classList.remove('no-scroll');
  }
  function resetAuthFlow() {
    if (state.verification.poll) clearInterval(state.verification.poll);
    state.verification = { id: '', provider: '', poll: 0, codeSent: false };
    $('#verifyStep').classList.add('hidden');
    $('#authForm').classList.remove('hidden');
    $('.auth-tabs').classList.remove('hidden');
    $('#telegramLink').classList.add('hidden');
    $('#verifyError').classList.add('hidden');
    $('#verifyCode').value = '';
    $('#verifyCode').disabled = false;
    $('#verifySubmit').disabled = false;
  }
  function setAuthMode(mode) {
    state.authMode = mode;
    $$('.auth-tabs button').forEach((btn) => {
      const active = btn.dataset.authTab === mode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    $('#authTitle').textContent = mode === 'login' ? 'Вход в AI.Voice' : 'Создание аккаунта';
    $('#authSubmit').textContent = mode === 'login' ? 'Войти' : 'Получить код';
    $('#registerNameRow').classList.toggle('hidden', mode !== 'register');
    $('#authPassword').autocomplete = mode === 'login' ? 'current-password' : 'new-password';
    $('#authError').classList.add('hidden');
  }

  function beginVerification(data) {
    state.verification.id = data.verification_id;
    state.verification.provider = data.provider;
    state.verification.codeSent = data.status === 'code_sent';
    $('#authForm').classList.add('hidden');
    $('.auth-tabs').classList.add('hidden');
    $('#verifyStep').classList.remove('hidden');
    $('#authTitle').textContent = 'Подтверждение номера';
    $('#telegramLink').classList.toggle('hidden', !data.telegram_url);
    if (data.telegram_url) $('#telegramLink').href = data.telegram_url;

    let hint = data.hint || 'Введите код из 6 цифр.';
    if (data.dev_code) hint = `Демо-режим: код ${data.dev_code}. Введите его ниже.`;
    if (data.status === 'pending' && data.provider === 'telegram') {
      hint = 'Откройте Telegram и нажмите «📱 Поделиться контактом» — код придёт в чат.';
    }
    $('#verifyHint').textContent = hint;
    if (data.dev_code) $('#verifyCode').value = data.dev_code;
    $('#verifyCode').disabled = !state.verification.codeSent;
    $('#verifySubmit').disabled = !state.verification.codeSent;
    $('#verifyCode').focus();
    if (!state.verification.poll) state.verification.poll = setInterval(pollVerification, 3000);
  }

  async function pollVerification() {
    const id = state.verification.id;
    if (!id) return;
    try {
      const data = await api(`/api/auth/register/status/${id}`, { keepSession: true });
      if (data.status === 'code_sent' && !state.verification.codeSent) beginVerification(data);
      else if (data.status === 'expired') {
        $('#verifyHint').textContent = 'Срок действия истёк. Нажмите «Отправить код ещё раз».';
        $('#verifyCode').disabled = true;
        $('#verifySubmit').disabled = true;
      }
    } catch (_) { /* ignore polling errors */ }
  }

  async function verifyPhone() {
    const code = $('#verifyCode').value.trim();
    const errorEl = $('#verifyError');
    errorEl.classList.add('hidden');
    if (!/^\d{6}$/.test(code)) {
      errorEl.textContent = 'Введите 6 цифр из кода.';
      errorEl.classList.remove('hidden');
      return;
    }
    const button = $('#verifySubmit');
    setBusy(button, true, 'Проверяем…');
    try {
      const data = await api('/api/auth/register/verify', {
        method: 'POST',
        body: { verification_id: state.verification.id, code },
        keepSession: true
      });
      storeSession(data);
      closeAuth();
      switchTab('lines');
      toast('Номер подтверждён. Добро пожаловать в AI.Voice!');
      loadSpeakerStyles();
    } catch (error) {
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
      if (error.status === 429 || error.status === 403) {
        $('#verifyCode').disabled = true;
        $('#verifySubmit').disabled = true;
      }
    } finally {
      setBusy(button, false);
    }
  }

  async function resendCode() {
    if (!state.verification.id) return;
    const link = $('#verifyResend');
    setBusy(link, true, 'Отправляем…');
    try {
      const data = await api('/api/auth/register/resend', {
        method: 'POST',
        body: { verification_id: state.verification.id },
        keepSession: true
      });
      beginVerification(data);
      toast('Код отправлен повторно');
    } catch (error) {
      $('#verifyError').textContent = error.message;
      $('#verifyError').classList.remove('hidden');
    } finally {
      setBusy(link, false);
    }
  }

  async function submitAuth(event) {
    event.preventDefault();
    const mode = state.authMode;
    const phone = $('#authPhone').value.trim();
    const password = $('#authPassword').value;
    const displayName = $('#authName').value.trim();
    const errorEl = $('#authError');
    errorEl.classList.add('hidden');
    if (!phone || !password) {
      errorEl.textContent = 'Укажите номер телефона и пароль.';
      errorEl.classList.remove('hidden');
      return;
    }
    const button = $('#authSubmit');
    setBusy(button, true, mode === 'login' ? 'Входим…' : 'Отправляем код…');
    try {
      if (mode === 'login') {
        const data = await api('/api/auth/login', { method: 'POST', body: { phone, password }, keepSession: true });
        storeSession(data);
        closeAuth();
        $('#authForm').reset();
        switchTab('lines');
        toast('Вы вошли в AI.Voice');
        loadSpeakerStyles();
        if (state.pendingOrder) {
          const { serviceId, quantity } = state.pendingOrder;
          state.pendingOrder = null;
          openOrder(serviceId, quantity);
        }
      } else {
        const data = await api('/api/auth/register/start', {
          method: 'POST',
          body: { phone, password, display_name: displayName },
          keepSession: true
        });
        beginVerification(data);
      }
    } catch (error) {
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    } finally {
      setBusy(button, false);
    }
  }

  /* ---------------- password ---------------- */
  function openPasswordModal() {
    if (!state.user) { openAuth('login'); return; }
    $('#passwordForm').reset();
    $('#passwordError').classList.add('hidden');
    $('#passwordStatus').classList.add('hidden');
    $('#passwordModal').classList.remove('hidden');
    document.body.classList.add('no-scroll');
    setTimeout(() => $('#newPassword').focus(), 60);
  }
  function closePasswordModal() {
    $('#passwordModal').classList.add('hidden');
    document.body.classList.remove('no-scroll');
  }
  async function submitPassword(event) {
    event.preventDefault();
    const password = $('#newPassword').value;
    const confirm = $('#confirmPassword').value;
    const errorEl = $('#passwordError');
    errorEl.classList.add('hidden');
    if (password.length < 6) {
      errorEl.textContent = 'Новый пароль должен содержать минимум 6 символов.';
      errorEl.classList.remove('hidden');
      return;
    }
    if (password !== confirm) {
      errorEl.textContent = 'Пароли не совпадают.';
      errorEl.classList.remove('hidden');
      return;
    }
    const button = $('#passwordSubmit');
    setBusy(button, true, 'Сохраняем…');
    try {
      const data = await api('/api/auth/change-password', {
        method: 'POST',
        body: { new_password: password, confirm_password: confirm }
      });
      state.token = data.token;
      if (data.user) state.user = data.user;
      state.authExpired = false;
      persistSession();
      closePasswordModal();
      toast('Пароль изменён. Другие сессии завершены.');
    } catch (error) {
      errorEl.textContent = error.message;
      errorEl.classList.remove('hidden');
    } finally {
      setBusy(button, false);
    }
  }

  async function logout() {
    if (!AUTH_ENABLED) {
      // Demo cabinet: there is no session to end and no login form to show.
      ensureGuestSession();
      switchTab('home');
      toast('Демо-режим: вход не требуется, кабинет открыт.');
      return;
    }
    try { await api('/api/auth/logout', { method: 'POST' }); } catch (_) { /* offline: still sign out locally */ }
    // Only the token goes away: profile cache, draft and saved settings remain.
    clearSession(true);
    switchTab('lines');
    toast('Вы вышли из аккаунта. Настройки сохранены в аккаунте.');
  }

  /* ---------------- call console ---------------- */
  function lineByIndex(index) {
    return state.dial.lines.find((line) => line.index === index) || null;
  }

  function parseNumbers(raw) {
    const seen = new Set();
    const out = [];
    String(raw || '').split(/[\n,;]+/).forEach((chunk) => {
      const d = digits(chunk);
      if (d.length === 11 && d.startsWith('7') && !seen.has(d)) {
        seen.add(d);
        out.push(d);
      }
    });
    return out;
  }

  async function refreshDialPlan() {
    if (!state.user) {
      state.dial.limit = 1;
      if (state.dial.lines.length !== 1 || state.dial.lines[0].callId) renderLineCards();
      renderPlanNote();
      return;
    }
    try {
      const data = await api('/api/calls/limits', { keepSession: true });
      state.dial.plan = data.plan;
      state.dial.limit = Math.max(1, Number(data.plan.lines) || 1);
      if (state.dial.lines.length !== state.dial.limit) renderLineCards();
      renderPlanNote();
    } catch (_) { /* keep current */ }
  }

  function activeLineCount() {
    return state.dial.lines.filter((line) => line.callId).length;
  }

  function renderLineCards() {
    const grid = $('#linesGrid');
    if (!grid) return;
    const existing = new Map(state.dial.lines.filter((line) => line.callId).map((line) => [line.index, line]));
    const count = state.user ? Math.max(1, Number(state.dial.limit) || 1) : 1;
    state.dial.lines = [];
    grid.innerHTML = '';
    for (let i = 1; i <= count; i += 1) {
      const previous = existing.get(i);
      const line = previous || {
        index: i,
        phone: '',
        callId: null,
        isTrial: false,
        startedAt: 0,
        elapsed: 0,
        status: 'idle',
        turns: 0,
        maxTurns: 100,
        maxSeconds: 7200,
        lastAiText: '',
        lastUserText: '',
        history: [],
        takeover: false,
        busy: false
      };
      line.el = null;
      state.dial.lines.push(line);
      grid.appendChild(buildLineCard(line));
    }
    updateLinesStatus();
  }

  function buildLineCard(line) {
    const card = document.createElement('article');
    card.className = 'line-card glass';
    card.dataset.line = String(line.index);

    const head = document.createElement('div');
    head.className = 'line-head';
    const badge = document.createElement('span');
    badge.className = 'line-badge';
    badge.textContent = state.lang === 'en' ? `Line ${line.index}` : `Линия ${line.index}`;
    const status = document.createElement('span');
    status.className = 'line-status idle';
    status.textContent = t('Свободна');
    head.append(badge, status);

    const timer = document.createElement('div');
    timer.className = 'line-timer';
    timer.textContent = '00:00';

    const phone = document.createElement('div');
    phone.className = 'line-phone';
    phone.textContent = t('Номер не задан');

    const subs = document.createElement('div');
    subs.className = 'line-subtitles';
    const empty = document.createElement('p');
    empty.className = 'line-empty';
    empty.textContent = t('Живые субтитры появятся после соединения.');
    subs.appendChild(empty);

    const composer = document.createElement('form');
    composer.className = 'line-composer';
    composer.autocomplete = 'off';
    const input = document.createElement('input');
    input.type = 'text';
    input.maxLength = 500;
    input.placeholder = t('Ответ клиента…');
    input.disabled = true;
    input.setAttribute('aria-label', state.lang === 'en' ? `Client reply on line ${line.index}` : `Реплика клиента на линии ${line.index}`);
    const send = document.createElement('button');
    send.type = 'submit';
    send.className = 'btn primary sm';
    send.textContent = t('Ответить');
    send.disabled = true;
    composer.append(input, send);
    composer.addEventListener('submit', (event) => {
      event.preventDefault();
      sendLineTurn(line.index);
    });

    const actions = document.createElement('div');
    actions.className = 'line-actions';

    // One-click demo delivery straight from the line card: the manager can send
    // the finished demo site to the client without retyping the number.
    const outreach = document.createElement('div');
    outreach.className = 'line-outreach';
    const wa = document.createElement('button');
    wa.type = 'button';
    wa.className = 'btn wa-btn outreach-btn';
    wa.textContent = '💬 Отправить демо в WhatsApp';
    wa.title = t('Готовое сообщение со ссылкой на демо-сайт от Алексея');
    wa.disabled = true;
    wa.addEventListener('click', () => openWhatsAppFor(line.phone || (line.el && line.el.input ? line.el.input.value : '')));
    const tg = document.createElement('button');
    tg.type = 'button';
    tg.className = 'btn tg-btn outreach-btn';
    tg.textContent = '✈️ Отправить демо в Telegram';
    tg.title = t('Открыть Telegram и скопировать сообщение от Алексея со ссылкой на демо');
    tg.disabled = true;
    tg.addEventListener('click', () => openTelegramFor(line.phone || (line.el && line.el.input ? line.el.input.value : '')));
    outreach.append(wa, tg);

    const listen = document.createElement('button');
    listen.type = 'button';
    listen.className = 'btn ghost sm listen-btn';
    listen.textContent = t('🔊 Слушать эфир');
    listen.disabled = true;
    listen.addEventListener('click', () => listenLine(line.index));
    const mic = document.createElement('button');
    mic.type = 'button';
    mic.className = 'icon-btn line-mic';
    mic.title = t('Голосовой ввод');
    mic.setAttribute('aria-label', t('Голосовой ввод'));
    mic.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>';
    mic.disabled = true;
    mic.addEventListener('click', () => toggleMic(line.index));
    const reset = document.createElement('button');
    reset.type = 'button';
    reset.className = 'btn danger sm';
    reset.textContent = t('Сбросить');
    reset.disabled = true;
    reset.addEventListener('click', () => resetLine(line.index));
    actions.append(listen, mic, reset);

    card.append(head, timer, phone, subs, composer, outreach, actions);
    line.el = {
      card, status, timer, phone, subs, empty, input, send, listen, mic, reset, wa, tg
    };
    updateLineUI(line);
    return card;
  }

  function updateLineUI(line) {
    if (!line.el) return;
    const el = line.el;
    el.timer.textContent = formatTime(line.elapsed || 0);
    el.phone.textContent = line.phone ? formatPhone(line.phone) : t('Номер не задан');
    if (el.wa) el.wa.disabled = !line.phone;
    if (el.tg) el.tg.disabled = !line.phone;
    const labels = state.lang === 'en'
      ? {
        idle: 'Free', dialing: 'Connecting', speaking: 'AI speaking', listening: 'Listening',
        takeover: 'Taken over', error: 'Error', ended: 'Ended'
      }
      : {
        idle: 'Свободна', dialing: 'Соединение', speaking: 'ИИ говорит', listening: 'Слушает',
        takeover: 'Перехвачен', error: 'Ошибка', ended: 'Завершён'
      };
    el.status.textContent = labels[line.status] || labels.idle;
    el.status.className = `line-status ${line.status}`;
    const active = Boolean(line.callId);
    el.input.disabled = !active || Boolean(line.takeover);
    el.send.disabled = !active || Boolean(line.takeover);
    el.listen.disabled = !active;
    el.mic.disabled = !active;
    el.reset.disabled = !active;
    el.card.classList.toggle('is-active', active);
    el.card.classList.toggle('is-listening', state.dial.active === line.index && active);
    el.listen.classList.toggle('active', state.dial.active === line.index && active);
  }

  function setLineStatus(line, status) {
    line.status = status;
    updateLineUI(line);
    updateLinesStatus();
  }

  function updateLinesStatus() {
    const box = $('#linesStatus');
    if (!box) return;
    const active = state.dial.lines.filter((line) => line.callId).length;
    const total = state.dial.lines.length;
    const queue = state.dial.queue.length;
    box.textContent = active
      ? `Активных линий: ${active} из ${total}${queue ? ` · в очереди ${queue}` : ''}`
      : `Линии свободны${queue ? ` · в очереди ${queue}` : ''}`;
  }

  function appendLineBubble(line, role, text, typed) {
    if (!line.el) return Promise.resolve();
    if (!Array.isArray(line.history)) line.history = [];
    line.history.push({ role, text: String(text) });
    if (line.history.length > 8) line.history = line.history.slice(-8);
    state.transcriptHistory.push({
      role: role === 'user' ? 'user' : 'ai',
      text: String(text).slice(0, 500),
      line: line.index,
      phone: line.phone || '',
      at: new Date().toISOString()
    });
    if (state.transcriptHistory.length > 60) state.transcriptHistory = state.transcriptHistory.slice(-60);
    persistTranscriptHistory();
    if (state.tab === 'live') renderTranscriptHistory();
    renderLiveMonitor();
    const subs = line.el.subs;
    if (line.el.empty) { line.el.empty.remove(); line.el.empty = null; }
    const bubble = document.createElement('div');
    bubble.className = `bubble ${role} line-bubble`;
    const content = document.createElement('span');
    content.className = 'bubble-text';
    bubble.appendChild(content);
    subs.appendChild(bubble);
    while (subs.children.length > 12) subs.removeChild(subs.firstChild);
    subs.scrollTop = subs.scrollHeight;
    if (typed && !reducedMotion) {
      content.classList.add('is-typing');
      return typeInto(content, text, 10).then(() => {
        content.classList.remove('is-typing');
        subs.scrollTop = subs.scrollHeight;
      });
    }
    content.textContent = text;
    subs.scrollTop = subs.scrollHeight;
    return Promise.resolve();
  }

  function clearLineSubtitles(line) {
    line.history = [];
    renderLiveMonitor();
    if (!line.el) return;
    line.el.subs.innerHTML = '';
    const empty = document.createElement('p');
    empty.className = 'line-empty';
    empty.textContent = t('Живые субтитры появятся после соединения.');
    line.el.subs.appendChild(empty);
    line.el.empty = empty;
  }

  /* ---------------- second phone: QR + live subtitle mirror ---------------- */
  const PHONE_PUBLIC_BASE = 'https://aivoice-api.onrender.com';
  /* The three supported demo-hosting providers. `render` is the built-in
     AI.Voice Cloud host and always works; GitHub Pages / Netlify are used when
     a token is configured on the server, otherwise the backend stores the page
     and returns the same /demo/<slug> URL (never a broken link). */
  const DEMO_PROVIDER_LABELS = {
    render: '☁️ Render',
    github_pages: '🐙 GitHub Pages',
    netlify: '⚡ Netlify'
  };

  function phoneQrNumber() {
    const numbers = parseNumbers($('#numbersInput').value);
    return numbers.length ? numbers[0] : '';
  }

  function phoneQrUrl(number) {
    return `${PHONE_PUBLIC_BASE}/phone${number ? `?num=${number}` : ''}`;
  }

  function openPhoneQr() {
    const number = phoneQrNumber();
    const url = phoneQrUrl(number);
    const canvas = $('#phoneQrCanvas');
    if (canvas && window.AIQR) {
      try {
        window.AIQR.toCanvas(canvas, url, {
          size: 260,
          margin: 3,
          color: '#080a0f',
          background: '#ffffff'
        });
      } catch (error) {
        $('#phoneQrHint').textContent = `Не удалось построить QR-код: ${error.message}`;
      }
    }
    $('#phoneQrUrl').value = url;
    $('#phoneQrNumber').textContent = number
      ? `Номер: ${formatPhone(number)}`
      : 'Номер не указан — введите его в поле обзвона';
    $('#phoneQrHint').textContent = number
      ? 'Сканируйте камерой телефона: номер уже внутри QR. На телефоне останется один тап «Включить приём звонков».'
      : 'QR откроет экран телефона без номера: его можно ввести на телефоне вручную.';
    $('#phoneQrModal').classList.remove('hidden');
    document.body.classList.add('no-scroll');
  }

  function closePhoneQr() {
    const modal = $('#phoneQrModal');
    if (!modal) return;
    modal.classList.add('hidden');
    document.body.classList.remove('no-scroll');
  }

  function copyPhoneQrLink() {
    const input = $('#phoneQrUrl');
    if (!input || !input.value) return;
    input.select();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(input.value)
        .then(() => toast('Ссылка для телефона скопирована'))
        .catch(() => toast('Не удалось скопировать', true));
    } else {
      try { document.execCommand('copy'); toast('Ссылка скопирована'); } catch (_) { toast('Не удалось скопировать', true); }
    }
  }

  /* ---------------- call mode: QR phone vs own SIM ---------------- */
  function applyCallMode(mode, silent) {
    state.dial.mode = mode === 'sim' ? 'sim' : 'phone';
    lsSet('dv_call_mode', state.dial.mode);
    $$('.mode-btn').forEach((btn) => {
      const active = btn.dataset.callMode === state.dial.mode;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    const hint = $('#callModeHint');
    if (hint) {
      hint.textContent = state.dial.mode === 'phone'
        ? 'Второй телефон: откройте /phone по QR — он зазвонит сразу после «Начать обзвон», ответьте и говорите по громкой связи.'
        : 'Свой телефон (SIM): линия идёт в этом браузере, микрофон и звук — с ноутбука.';
    }
    if (!silent) toast(state.dial.mode === 'phone' ? 'Режим: второй телефон по QR' : 'Режим: звонок через свой телефон');
  }

  /* The operator just started a line: make the second smartphone ring. */
  async function ringSecondPhone(line, phone, data) {
    if (state.dial.mode !== 'phone' || !phone) return;
    try {
      const ring = await api('/api/phone/ring', {
        method: 'POST',
        keepSession: true,
        body: {
          number: phone,
          lang: state.lang,
          voice: state.voice.key,
          opening: data && data.greeting ? data.greeting : null,
          call_id: data && data.call_id ? data.call_id : null
        }
      });
      line.phoneRinging = true;
      if (ring && ring.listening === false) {
        toast('Второй телефон ещё не открыл /phone — покажите QR из пульта.', true);
      } else {
        toast('Звоним на второй телефон — нажмите «Ответить».');
      }
    } catch (error) {
      toast(`Не удалось дозвониться до второго телефона: ${error.message}`, true);
    }
  }

  /* ---------------- one-click outreach: WhatsApp / Telegram ---------------- */
  function clientDigits(value) {
    const digits = String(value || '').replace(/\D/g, '');
    if (digits.length === 11 && digits[0] === '8') return `7${digits.slice(1)}`;
    if (digits.length === 10) return `7${digits}`;
    return digits.length === 11 ? digits : '';
  }

  function shareDemo(kind) {
    if (kind && state.share[kind]) return state.share[kind];
    return state.share.vip || state.share.mockup || null;
  }

  function demoLink(kind) {
    const demo = shareDemo(kind);
    return demo && demo.url ? demo.url : `${PHONE_PUBLIC_BASE}/`;
  }

  function demoBusinessName(kind) {
    const demo = shareDemo(kind);
    if (!demo || !demo.title) return 'ваш бизнес';
    return String(demo.title).replace(/\s+—\s+.*$/, '').trim() || 'ваш бизнес';
  }

  function buildOffer(kind) {
    const link = demoLink(kind);
    const name = demoBusinessName(kind);
    return [
      'Здравствуйте! Это Алексей, менеджер веб-студии AI.Voice.',
      `Мы подготовили бесплатный готовый демо-сайт для «${name}»: ${link}`,
      'Посмотрите 30 секунд — услуги, цены и мобильная версия уже готовы, без обязательств.',
      'Если понравится, доработаю под ваш бизнес: домен, формы заявок и ИИ-ассистент для звонков.',
      'Сайт — от 30 000 ₽, ИИ-ассистент — от 2 990 ₽ в месяц. Когда удобно обсудить?'
    ].join('\n');
  }

  function fallbackCopy(text, quiet) {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
    area.remove();
    if (!quiet) toast(ok ? 'Оффер скопирован — вставьте в чат' : 'Не удалось скопировать оффер', !ok);
    return ok;
  }

  function copyOfferText(text, quiet) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text)
        .then(() => { if (!quiet) toast('Оффер скопирован — вставьте в чат'); return true; })
        .catch(() => fallbackCopy(text, quiet));
    }
    return Promise.resolve(fallbackCopy(text, quiet));
  }

  function openWhatsAppFor(phone, kind) {
    const digits = clientDigits(phone);
    if (!digits) { toast('Укажите номер клиента в формате +7 924 000-00-00', true); return; }
    const text = buildOffer(kind);
    copyOfferText(text, true);
    window.open(`https://wa.me/${digits}?text=${encodeURIComponent(text)}`, '_blank', 'noopener');
    toast('WhatsApp открыт · оффер уже в буфере обмена');
  }

  function openTelegramFor(phone, kind) {
    const digits = clientDigits(phone);
    if (!digits) { toast('Укажите номер клиента в формате +7 924 000-00-00', true); return; }
    copyOfferText(buildOffer(kind), true);
    window.open(`https://t.me/+${digits}`, '_blank', 'noopener');
    toast('Telegram открыт · оффер уже в буфере обмена');
  }

  function setShareDemo(kind, id, title, provider) {
    if (!id) return;
    const prov = provider || 'render';
    state.share[kind] = {
      id,
      title: title || '',
      url: `${PHONE_PUBLIC_BASE}/demo/${id}`,
      provider: prov
    };
    const entry = {
      kind,
      id,
      title: title || '',
      url: state.share[kind].url,
      provider: prov,
      at: new Date().toISOString()
    };
    state.demoHistory = [entry, ...(state.demoHistory || []).filter((item) => item && item.id !== id)].slice(0, 12);
    persistDemoHistory();
    renderDemoHistory();
    showOutreachBoxes();
  }

  function showOutreachBoxes() {
    ['mockup', 'vip'].forEach((kind) => {
      if (!state.share[kind]) return;
      const box = kind === 'vip' ? $('#vipOutreach') : $('#mockupOutreach');
      if (box) box.hidden = false;
    });
  }

  function renderDemoHistory() {
    const box = $('#demoHistory');
    if (!box) return;
    box.innerHTML = '';
    const items = state.demoHistory || [];
    if (!items.length) {
      const empty = document.createElement('p');
      empty.className = 'muted small';
      empty.textContent = 'Сгенерированные демо-сайты появятся здесь и сохранятся после перезагрузки.';
      box.appendChild(empty);
      return;
    }
    items.slice(0, 8).forEach((item) => {
      if (!item || !item.url) return;
      const link = document.createElement('a');
      link.className = 'demo-history-item';
      link.href = item.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = `${item.kind === 'vip' ? 'VIP' : 'Демо'} · ${item.title || item.id}`;
      if (item.provider) {
        const badge = document.createElement('span');
        badge.className = 'demo-provider-badge';
        badge.textContent = DEMO_PROVIDER_LABELS[item.provider] || item.provider;
        link.appendChild(badge);
      }
      const when = document.createElement('span');
      when.textContent = item.at ? new Date(item.at).toLocaleString(state.lang === 'en' ? 'en-US' : 'ru-RU') : '';
      link.appendChild(when);
      box.appendChild(link);
    });
  }

  function renderTranscriptHistory() {
    const box = $('#transcriptHistory');
    if (!box) return;
    box.innerHTML = '';
    const items = (state.transcriptHistory || []).slice(-20);
    if (!items.length) {
      const empty = document.createElement('p');
      empty.className = 'muted small';
      empty.textContent = 'Последние субтитры сохранятся здесь после звонков.';
      box.appendChild(empty);
      return;
    }
    items.forEach((item) => {
      if (!item || !item.text) return;
      const bubble = document.createElement('div');
      bubble.className = `bubble ${item.role === 'user' ? 'user' : 'ai'}`;
      const text = document.createElement('span');
      text.textContent = item.text;
      bubble.appendChild(text);
      box.appendChild(bubble);
    });
    box.scrollTop = box.scrollHeight;
  }

  function bindOutreach() {
    const phoneOf = (selector) => {
      const input = $(selector);
      return input ? input.value : '';
    };
    const wire = (selector, handler) => {
      const button = $(selector);
      if (button) button.addEventListener('click', handler);
    };
    wire('#mockupWa', () => openWhatsAppFor(phoneOf('#mockupClientPhone'), 'mockup'));
    wire('#mockupTg', () => openTelegramFor(phoneOf('#mockupClientPhone'), 'mockup'));
    wire('#mockupCopyOffer', () => copyOfferText(buildOffer('mockup')));
    wire('#vipWa', () => openWhatsAppFor(phoneOf('#vipClientPhone'), 'vip'));
    wire('#vipTg', () => openTelegramFor(phoneOf('#vipClientPhone'), 'vip'));
    wire('#vipCopyOffer', () => copyOfferText(buildOffer('vip')));
  }

  function startPhoneMirror() {
    if (state.dial.phonePoll) return;
    state.dial.phonePoll = setInterval(pollPhoneLines, 1600);
  }

  function stopPhoneMirror() {
    if (!state.dial.phonePoll) return;
    clearInterval(state.dial.phonePoll);
    state.dial.phonePoll = 0;
    state.dial.phonePollBusy = false;
  }

  /* Mirror the smartphone's dialogue into the line subtitles, so the operator
     reads exactly what the second phone hears and says. */
  async function pollPhoneLines() {
    if (state.dial.phonePollBusy) return;
    const lines = state.dial.lines.filter((line) => line.callId && line.phone);
    if (!lines.length) return;
    state.dial.phonePollBusy = true;
    try {
      for (const line of lines) {
        try {
          const slot = await api(`/api/phone/poll?number=${encodeURIComponent(line.phone)}`, { keepSession: true });
          mirrorPhoneLine(line, slot);
        } catch (_) { /* a phone that is offline must never break the console */ }
      }
    } finally {
      state.dial.phonePollBusy = false;
    }
  }

  function mirrorPhoneLine(line, slot) {
    if (!slot || !Array.isArray(slot.transcript)) return;
    const seq = Number(slot.seq) || 0;
    if (line.phoneSeq == null) {
      // Wait until the smartphone answered; its opening line is already shown
      // by startLine(), so it must not be appended a second time.
      if (slot.status !== 'talking') return;
      const first = slot.transcript[0];
      const isGreeting = first && first.role === 'assistant' && first.text === line.lastAiText;
      line.phoneSeq = isGreeting ? (Number(first.seq) || 1) : 0;
    }
    if (seq <= line.phoneSeq) return;
    slot.transcript.forEach((item) => {
      const itemSeq = Number(item.seq) || 0;
      if (itemSeq <= line.phoneSeq || !item.text) return;
      appendLineBubble(line, item.role === 'assistant' ? 'ai' : 'user', item.text);
    });
    line.phoneSeq = seq;
    if (state.tab === 'live') renderLiveMonitor();
  }

  async function startDial() {
    if (!state.user) { openAuth('register'); return; }
    const numbers = parseNumbers($('#numbersInput').value);
    if (!numbers.length) {
      toast('Введите хотя бы один номер в формате +7XXXXXXXXXX', true);
      return;
    }
    stopAllLines(true);
    state.dial.queue = [];
    state.dial.running = true;
    ensureComfortNoise();
    $('#stopDialBtn').disabled = false;
    await refreshDialPlan();
    const count = state.dial.lines.length;
    const first = numbers.slice(0, count);
    state.dial.queue = numbers.slice(count);
    $('#dialSummary').textContent = `Запускаем ${first.length} ${first.length === 1 ? 'линию' : 'линий'}${state.dial.queue.length ? ` · в очереди ${state.dial.queue.length}` : ''}…`;
    await Promise.allSettled(first.map((phone, idx) => startLine(state.dial.lines[idx], phone)));
    updateLinesStatus();
    const active = state.dial.lines.filter((line) => line.callId).length;
    $('#dialSummary').textContent = active
      ? `В работе ${active} ${active === 1 ? 'линия' : 'линий'}${state.dial.queue.length ? ` · очередь ${state.dial.queue.length}` : ''}`
      : 'Не удалось начать звонки — проверьте тариф.';
    if (active) {
      toast('Обзвон запущен. Нажмите «Слушать эфир» на нужной линии.');
      startDialTimer();
    }
  }

  async function runDemoStress() {
    if (!state.user) { openAuth('login'); return; }
    const button = $('#demoStressBtn');
    const box = $('#demoStressResult');
    if (!button || !box) return;
    setBusy(button, true, state.lang === 'en' ? 'Starting 5 lines…' : 'Запускаем 5 линий…');
    box.classList.remove('hidden');
    box.innerHTML = `<p class="field-hint">${state.lang === 'en'
      ? 'Starting 5 parallel AI dialogues with different client objections…'
      : 'Запускаем 5 параллельных ИИ-диалогов с разными возражениями клиентов…'}</p>`;
    try {
      const data = await api('/api/calls/demo-stress', { method: 'POST', body: { lang: state.lang } });
      const head = document.createElement('h4');
      head.textContent = state.lang === 'en'
        ? `Stress test: ${data.succeeded}/${data.lines} lines stable · ${data.failed} isolated failures`
        : `Стресс-тест: ${data.succeeded}/${data.lines} линий стабильны · изолированных сбоев: ${data.failed}`;
      const grid = document.createElement('div');
      grid.className = 'demo-lines';
      (data.results || []).forEach((item) => {
        const card = document.createElement('div');
        card.className = `demo-line ${item.ok ? 'ok' : 'fail'}`;
        const title = document.createElement('strong');
        title.textContent = state.lang === 'en' ? `Line ${item.line}` : `Линия ${item.line}`;
        const body = document.createElement('span');
        body.textContent = item.ok ? item.objection : (item.error || '—');
        const tag = document.createElement('span');
        tag.className = 'tag';
        tag.textContent = item.ok ? `✅ ${item.tag_label || item.outcome}` : '⚠️';
        card.append(title, body, tag);
        grid.appendChild(card);
      });
      box.innerHTML = '';
      box.append(head, grid);
      toast(state.lang === 'en' ? '5-line stress test finished — 0 crashes.' : 'Стресс-тест 5 линий завершён — падений нет.');
      if (state.tab === 'reports') loadReports();
    } catch (error) {
      box.innerHTML = '';
      const failed = document.createElement('p');
      failed.className = 'field-hint';
      failed.textContent = error.message;
      box.appendChild(failed);
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  async function startLine(line, phone) {
    if (!line || line.callId) return;
    line.phone = phone;
    line.status = 'dialing';
    line.elapsed = 0;
    line.lastAiText = '';
    line.lastUserText = '';
    line.turns = 0;
    line.takeover = false;
    line.phoneSeq = null;
    clearLineSubtitles(line);
    updateLineUI(line);
    try {
      const data = await api('/api/calls/start', {
        method: 'POST',
        body: {
          kind: 'webrtc_demo',
          to_number: phone,
          opening_line: (() => {
            const value = $('#callOpening').value.trim();
            const preset = state.openings[0] && state.openings[0].text;
            return value && value !== preset ? value : null;
          })(),
          voice: state.voice.key,
          lang: state.lang,
          line_no: line.index
        }
      });
      line.callId = data.call_id;
      line.isTrial = data.is_trial;
      line.maxTurns = data.max_turns || 100;
      line.maxSeconds = data.max_seconds || 7200;
      line.startedAt = Date.now();
      line.plan = data.plan;
      line.lastAiText = data.greeting;
      setLineStatus(line, 'dialing');
      await sleep(500);
      await appendLineBubble(line, 'ai', data.greeting, true);
      setLineStatus(line, 'speaking');
      if (state.dial.mode === 'phone') {
        setLineStatus(line, 'dialing');
        ringSecondPhone(line, phone, data);
      } else {
        if (line.index === state.dial.active) playText(data.greeting, line.index);
        setTimeout(() => {
          if (line.callId && line.status === 'speaking' && !state.audio.el) setLineStatus(line, 'listening');
        }, 2500);
      }
    } catch (error) {
      line.phone = phone;
      setLineStatus(line, 'error');
      appendLineBubble(line, 'ai', error.message || 'Не удалось соединиться.');
      toast(error.message, true);
      if (error.status === 409 || error.status === 429 || error.status === 403 || error.status === 402) {
        state.dial.running = false;
        $('#stopDialBtn').disabled = true;
      }
    }
  }

  async function sendLineTurn(index) {
    const line = lineByIndex(index);
    if (!line || !line.callId || line.busy) return;
    const input = line.el.input;
    const text = input.value.trim();
    if (!text) return;
    stopMicRecognition();
    stopAudio(true);
    line.busy = true;
    input.value = '';
    appendLineBubble(line, 'user', text);
    line.lastUserText = text;
    setLineStatus(line, 'listening');
    const typing = document.createElement('div');
    typing.className = 'bubble ai typing line-bubble';
    typing.textContent = 'печатает…';
    line.el.subs.appendChild(typing);
    try {
      const data = await api(`/api/calls/${line.callId}/turn`, {
        method: 'POST',
        body: { text, lang: state.lang }
      });
      typing.remove();
      line.turns += 1;
      line.lastAiText = data.reply;
      await appendLineBubble(line, 'ai', data.reply, true);
      if (line.index === state.dial.active && state.dial.mode !== 'phone') playText(data.reply, line.index);
      else setLineStatus(line, 'listening');
      if (data.needs_human) {
        line.needsHuman = true;
        toast(state.lang === 'en'
          ? 'Fallback: the call is marked as “needs a human / callback”.'
          : 'Fallback: звонок помечен «Требует человека / Перезвон».');
      }
      if (data.turns_left != null) $('#dialSummary').textContent = `Тест-драйв: осталось реплик ${data.turns_left}`;
    } catch (error) {
      typing.remove();
      appendLineBubble(line, 'ai', error.message || 'Не удалось получить ответ.');
      setLineStatus(line, 'error');
      toast(error.message, true);
    } finally {
      line.busy = false;
      if (line.callId) input.focus();
    }
  }

  async function resetLine(index, silent) {
    const line = lineByIndex(index);
    if (!line) return;
    const callId = line.callId;
    const elapsed = Math.max(0, Math.floor((Date.now() - (line.startedAt || Date.now())) / 1000));
    if (state.audio.line === index) stopAudio(true);
    if (state.dial.mode === 'phone' && line.phone) {
      api('/api/phone/hangup', { method: 'POST', keepSession: true, body: { number: line.phone } })
        .catch(() => { /* the slot expires on its own after two minutes */ });
    }
    line.callId = null;
    line.phone = '';
    line.elapsed = 0;
    line.startedAt = 0;
    line.status = 'idle';
    line.lastAiText = '';
    line.turns = 0;
    line.takeover = false;
    line.phoneSeq = null;
    clearLineSubtitles(line);
    updateLineUI(line);
    if (callId) {
      try {
        await api(`/api/calls/${callId}/end`, { method: 'POST', body: { duration_sec: elapsed }, keepSession: true });
      } catch (_) { /* ignore */ }
    }
    if (!silent) toast(`Линия ${index} сброшена`);
    if (state.dial.running && state.dial.queue.length) {
      const next = state.dial.queue.shift();
      startLine(line, next);
    }
    if (!state.dial.running || !state.dial.queue.length) {
      if (activeLineCount() === 0) stopComfortNoise();
    }
    updateLinesStatus();
    if (state.tab === 'reports') loadReports();
  }

  function stopAllLines(silent) {
    state.dial.running = false;
    state.dial.queue = [];
    clearInterval(state.dial.timer);
    state.dial.timer = 0;
    stopPhoneMirror();
    const lines = state.dial.lines.slice();
    lines.forEach((line) => {
      if (line.callId) resetLine(line.index, true);
      else {
        line.status = 'idle';
        line.phone = '';
        line.elapsed = 0;
        clearLineSubtitles(line);
        updateLineUI(line);
      }
    });
    stopAudio(true);
    stopComfortNoise();
    if ($('#stopDialBtn')) $('#stopDialBtn').disabled = true;
    if ($('#dialSummary')) $('#dialSummary').textContent = silent ? 'Готов к запуску.' : 'Все линии сброшены.';
    updateLinesStatus();
  }

  function resetAllLines() {
    stopAllLines(true);
  }

  function startDialTimer() {
    clearInterval(state.dial.timer);
    startPhoneMirror();
    state.dial.timer = setInterval(() => {
      state.dial.lines.forEach((line) => {
        if (!line.callId) return;
        line.elapsed = Math.floor((Date.now() - line.startedAt) / 1000);
        if (line.isTrial && line.maxSeconds && line.elapsed >= line.maxSeconds) {
          toast('Демо-лимит времени исчерпан — линия завершена');
          resetLine(line.index, true);
          return;
        }
        if (line.el) line.el.timer.textContent = formatTime(line.elapsed);
      });
      if (state.tab === 'live') renderLiveMonitor();
    }, 500);
  }

  function listenLine(index) {
    const line = lineByIndex(index);
    if (!line || !line.callId) return;
    if (state.dial.active === index && state.audio.el) {
      stopAudio();
      setLineStatus(line, 'listening');
      toast('Эфир линии остановлен');
      return;
    }
    state.dial.active = index;
    stopAudio(true);
    state.dial.lines.forEach((item) => updateLineUI(item));
    if (line.lastAiText) {
      toast(`Эфир линии ${index}`);
      setLineStatus(line, 'listening');
      playText(line.lastAiText, index);
    } else {
      toast(`Линия ${index}: ждём реплик агента`);
    }
  }

  /* ---------------- mic ---------------- */
  function stopMicRecognition() {
    const mic = state.mic;
    if (mic.recognition) {
      try { mic.recognition.stop(); } catch (_) { /* ignore */ }
      mic.recognition = null;
    }
    $$('.line-mic').forEach((btn) => btn.classList.remove('recording'));
  }

  function toggleMic(index) {
    const line = lineByIndex(index);
    if (!line || !line.callId) { toast('Сначала начните звонок на этой линии'); return; }
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      toast('Голосовой ввод не поддерживается этим браузером — печатайте текстом.', true);
      return;
    }
    if (state.mic.recognition) { stopMicRecognition(); return; }
    stopAudio(true);
    const recognition = new Recognition();
    recognition.lang = 'ru-RU';
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      const transcript = event.results[0][0].transcript;
      line.el.input.value = transcript;
      line.el.input.focus();
    };
    recognition.onerror = () => toast('Не удалось распознать речь. Попробуйте ещё раз или напишите.', true);
    recognition.onend = () => {
      state.mic.recognition = null;
      line.el.mic.classList.remove('recording');
    };
    recognition.start();
    state.mic.recognition = recognition;
    line.el.mic.classList.add('recording');
  }

  /* ---------------- live monitor / takeover / follow-up ---------------- */
  function renderLiveMonitor() {
    const grid = $('#liveGrid');
    if (!grid) return;
    const active = state.dial.lines.filter((line) => line.callId);
    const counter = $('#liveCount');
    if (counter) counter.textContent = `${active.length} ${active.length === 1 ? 'активный звонок' : 'активных звонков'}`;
    const hint = $('#liveHint');
    if (hint) hint.textContent = active.length
      ? 'Выберите линию и нажмите «Слушать эфир» или «Перехватить разговор».'
      : 'Запустите обзвон на странице «Свободные линии».';
    renderTranscriptHistory();
    grid.innerHTML = '';
    if (!active.length) {
      grid.innerHTML = '<p class="muted small">Пока нет активных звонков.</p>';
      return;
    }
    active.forEach((line) => {
      const card = document.createElement('article');
      card.className = 'line-card live-card glass';
      if (state.dial.active === line.index) card.classList.add('is-listening');
      const head = document.createElement('div');
      head.className = 'line-head';
      const badge = document.createElement('span');
      badge.className = 'line-badge';
      badge.textContent = `Линия ${line.index}`;
      const status = document.createElement('span');
      status.className = `line-status ${line.status}`;
      status.textContent = line.status === 'takeover' ? 'Перехвачен' : line.status === 'speaking' ? 'ИИ говорит' : line.status === 'dialing' ? 'Соединение' : 'Слушает';
      head.append(badge, status);
      const timer = document.createElement('div');
      timer.className = 'line-timer';
      timer.textContent = formatTime(line.elapsed || 0);
      const phone = document.createElement('div');
      phone.className = 'line-phone';
      phone.textContent = line.phone ? formatPhone(line.phone) : 'Номер не задан';
      const subs = document.createElement('div');
      subs.className = 'line-subtitles live-subtitles';
      (line.history || []).slice(-4).forEach((item) => {
        const bubble = document.createElement('div');
        bubble.className = `bubble ${item.role === 'user' ? 'user' : 'ai'} line-bubble`;
        bubble.textContent = item.text;
        subs.appendChild(bubble);
      });
      if (!subs.children.length) {
        const empty = document.createElement('p');
        empty.className = 'line-empty';
        empty.textContent = 'Ждём реплик…';
        subs.appendChild(empty);
      }
      const actions = document.createElement('div');
      actions.className = 'line-actions';
      const listen = document.createElement('button');
      listen.type = 'button';
      listen.className = 'btn ghost sm listen-btn';
      listen.textContent = '🔊 Слушать эфир';
      listen.addEventListener('click', () => listenLine(line.index));
      const takeover = document.createElement('button');
      takeover.type = 'button';
      takeover.className = 'btn danger sm';
      takeover.textContent = line.takeover ? '🎙 Вы в эфире' : '🎙 Перехватить разговор';
      takeover.disabled = Boolean(line.takeover);
      takeover.addEventListener('click', () => takeoverLine(line.index));
      const follow = document.createElement('button');
      follow.type = 'button';
      follow.className = 'btn ghost sm';
      follow.textContent = 'КП клиенту';
      follow.addEventListener('click', () => {
        state.dial.active = line.index;
        prepareFollowup();
      });
      actions.append(listen, takeover, follow);
      card.append(head, timer, phone, subs, actions);
      grid.appendChild(card);
    });
  }

  async function takeoverLine(index) {
    const line = lineByIndex(index);
    if (!line || !line.callId) return;
    try {
      await api(`/api/calls/${line.callId}/takeover`, { method: 'POST', keepSession: true });
      stopAudio(true);
      line.takeover = true;
      setLineStatus(line, 'takeover');
      renderLiveMonitor();
      toast(`Линия ${index}: вы перехватили разговор. ИИ остановлен.`);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function prepareFollowup() {
    const line = state.dial.lines.find((item) => item.callId && (item.index === state.dial.active || item.takeover))
      || state.dial.lines.find((item) => item.callId);
    if (!line) { toast('Сначала начните звонок', true); return; }
    if (!(line.history || []).some((item) => item.role === 'user')) {
      toast('В звонке ещё нет согласия клиента — дождитесь ответа', true);
      return;
    }
    const button = $('#followupBtn');
    setBusy(button, true, 'Готовим КП…');
    try {
      const data = await api(`/api/calls/${line.callId}/followup`, { method: 'POST', keepSession: true });
      $('#followupText').textContent = data.message;
      $('#followupStatus').textContent = `Линия ${line.index} · ${data.phone ? formatPhone(data.phone) : 'номер не задан'} · скопируйте и отправьте в WhatsApp/Telegram`;
      toast('КП готово');
    } catch (error) {
      $('#followupStatus').textContent = error.message;
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  function updateTZWarning() {
    const select = $('#regionSelect');
    const box = $('#tzWarning');
    if (!select || !box) return;
    const offset = Number(select.value) || 7;
    const now = new Date();
    const hour = (now.getUTCHours() + offset + 24) % 24;
    const minute = now.getUTCMinutes();
    const night = hour >= 20 || hour < 9;
    const time = `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
    box.textContent = night
      ? `⚠️ Сейчас ${time} по местному времени региона — ночной обзвон запрещён (20:00–09:00). Запустите после 09:00.`
      : `✅ Сейчас ${time} по местному времени региона — окно обзвона открыто (09:00–20:00).`;
    box.classList.toggle('night', night);
  }

  async function loadTrainer() {
    const button = $('#trainerBtn');
    setBusy(button, true, 'Анализируем…');
    $('#trainerResult').textContent = 'DeepSeek разбирает отказы и перезвоны…';
    try {
      const data = await api('/api/reports/trainer', { keepSession: true });
      $('#trainerResult').textContent = data.analysis;
      $('#trainerMeta').textContent = `Отказов: ${data.refused_count} · перезвонов: ${data.callback_count}`;
    } catch (error) {
      $('#trainerResult').textContent = error.message;
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  /* ---------------- reports ---------------- */
  function outcomeClass(value) {
    return `outcome-${value || 'none'}`;
  }

  async function loadReports() {
    if (!state.user) {
      $('#callsTable').innerHTML = `<tr><td colspan="7" class="muted">${t('Войдите, чтобы увидеть журнал звонков.')}</td></tr>`;
      return;
    }
    try {
      const [summary, calls, trend, ab, notes] = await Promise.all([
        api('/api/reports/summary', { keepSession: true }),
        api(`/api/reports/calls?outcome=${state.reports.outcome}&tag=${state.reports.tag || 'all'}`, { keepSession: true }),
        api('/api/reports/trend?days=14', { keepSession: true }).catch(() => null),
        api('/api/reports/ab', { keepSession: true }).catch(() => null),
        api('/api/reports/notifications', { keepSession: true }).catch(() => null)
      ]);
      state.reports.loaded = true;
      state.reports.calls = calls.calls || [];
      $('#metricTotal').textContent = String(summary.total_calls);
      $('#metricAvg').textContent = formatTime(summary.avg_duration_sec);
      $('#metricSuccess').textContent = `${summary.success_rate}%`;
      $('#metricLeft').textContent = summary.plan && summary.plan.unlimited ? '∞' : String(summary.calls_left_today);
      if ($('#metricHot')) $('#metricHot').textContent = String(ledHotCount(state.reports.calls));
      renderCallsTable(state.reports.calls);
      if (trend) renderTrendChart(trend.series || []);
      if (ab) renderAB(ab);
      if (notes) renderNotifications(notes);
      if ($('#knowledgeInput') && !$('#knowledgeInput').dataset.loaded) loadKnowledge();
    } catch (error) {
      toast(error.message, true);
    }
  }

  function ledHotCount(calls) {
    return calls.filter((call) => (call.tags || '').split(',').includes('hot') || call.outcome === 'lead').length;
  }

  function renderTrendChart(series) {
    const box = $('#trendChart');
    if (!box) return;
    if (!series.length) {
      box.innerHTML = `<p class="muted small">${state.lang === 'en' ? 'No data yet.' : 'Данных пока нет.'}</p>`;
      return;
    }
    const width = 720;
    const height = 220;
    const pad = { l: 36, r: 36, t: 18, b: 28 };
    const innerW = width - pad.l - pad.r;
    const innerH = height - pad.t - pad.b;
    const maxCalls = Math.max(1, ...series.map((item) => item.total));
    const maxConv = 100;
    const stepX = series.length > 1 ? innerW / (series.length - 1) : 0;
    const x = (index) => pad.l + index * stepX;
    const yCalls = (value) => pad.t + innerH - (value / maxCalls) * innerH;
    const yConv = (value) => pad.t + innerH - (value / maxConv) * innerH;
    const callPoints = series.map((item, index) => `${x(index).toFixed(1)},${yCalls(item.total).toFixed(1)}`).join(' ');
    const hotPoints = series.map((item, index) => `${x(index).toFixed(1)},${yCalls(item.hot).toFixed(1)}`).join(' ');
    const convPoints = series.map((item, index) => `${x(index).toFixed(1)},${yConv(item.conversion).toFixed(1)}`).join(' ');
    const grid = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
      const y = pad.t + innerH * ratio;
      return `<line x1="${pad.l}" y1="${y}" x2="${width - pad.r}" y2="${y}" stroke="rgba(255,255,255,.07)" stroke-width="1"/>`;
    }).join('');
    const labels = series.map((item, index) => {
      if (index % 2 !== 0 && index !== series.length - 1) return '';
      return `<text x="${x(index)}" y="${height - 8}" fill="#6b7280" font-size="9" text-anchor="middle">${item.day.slice(5)}</text>`;
    }).join('');
    box.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid meet" role="img">
        ${grid}
        <polyline points="${callPoints}" fill="none" stroke="#6366F1" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
        <polyline points="${hotPoints}" fill="none" stroke="#F59E0B" stroke-width="2" stroke-dasharray="5 4" stroke-linejoin="round"/>
        <polyline points="${convPoints}" fill="none" stroke="#22D3EE" stroke-width="1.6" opacity=".75"/>
        ${series.map((item, index) => `<circle cx="${x(index)}" cy="${yCalls(item.total)}" r="2.6" fill="#818CF8"><title>${item.day}: ${item.total} ${state.lang === 'en' ? 'calls' : 'звонков'}, ${item.hot} hot</title></circle>`).join('')}
        ${labels}
      </svg>`;
  }

  function renderAB(data) {
    if (!data) return;
    if ($('#abScriptA')) $('#abScriptA').value = data.script_a || '';
    if ($('#abScriptB')) $('#abScriptB').value = data.script_b || '';
    if ($('#abEnabled')) $('#abEnabled').checked = Boolean(data.enabled);
    const a = (data.variants && data.variants.a) || { calls: 0, leads: 0, hot: 0 };
    const b = (data.variants && data.variants.b) || { calls: 0, leads: 0, hot: 0 };
    if ($('#abStats')) {
      $('#abStats').textContent = state.lang === 'en'
        ? `A: ${a.calls} calls / ${a.hot || 0} hot · B: ${b.calls} calls / ${b.hot || 0} hot`
        : `А: ${a.calls} звонков / ${a.hot || 0} горячих · Б: ${b.calls} звонков / ${b.hot || 0} горячих`;
    }
    if ($('#abWinner')) {
      $('#abWinner').textContent = data.winner
        ? (state.lang === 'en' ? `Winner: script ${data.winner.toUpperCase()}` : `Победитель: скрипт ${data.winner.toUpperCase()}`)
        : t('распределение 50/50');
    }
  }

  function renderNotifications(data) {
    const card = $('#notificationsCard');
    const list = $('#notificationsList');
    if (!card || !list) return;
    if (!data || !data.count) { card.classList.add('hidden'); return; }
    card.classList.remove('hidden');
    $('#notificationsCount').textContent = `${data.count}`;
    list.innerHTML = '';
    (data.items || []).slice(0, 8).forEach((item) => {
      const row = document.createElement('div');
      row.className = 'notification-item';
      const title = document.createElement('strong');
      title.textContent = `${item.phone ? formatPhone(item.phone) : (state.lang === 'en' ? 'No number' : 'Без номера')} · ${item.outcome_label}`;
      const body = document.createElement('span');
      body.textContent = ` — ${item.summary || (state.lang === 'en' ? 'Fallback used, needs a human.' : 'Сработал fallback, нужен человек.')}`;
      row.append(title, body);
      row.addEventListener('click', () => openCallDetail(item.id));
      list.appendChild(row);
    });
  }

  function renderCallsTable(calls) {
    const body = $('#callsTable');
    body.innerHTML = '';
    if (!calls.length) {
      body.innerHTML = `<tr><td colspan="7" class="muted">${t('Звонков пока нет. Запустите первый обзвон в «Пульте звонков».')}</td></tr>`;
      return;
    }
    const tagMap = { hot: '🔥 Горячий', callback: '⏳ Перезвонить', refusal: '❌ Отказ' };
    calls.forEach((call) => {
      const row = document.createElement('tr');
      row.className = 'call-row';
      row.tabIndex = 0;
      const date = document.createElement('td');
      date.textContent = call.started_at ? new Date(call.started_at).toLocaleString(state.lang === 'en' ? 'en-US' : 'ru-RU') : '—';
      const phone = document.createElement('td');
      phone.textContent = call.phone ? formatPhone(call.phone) : t('Без номера');
      const duration = document.createElement('td');
      duration.textContent = formatTime(call.duration_sec || 0);
      const outcome = document.createElement('td');
      const chip = document.createElement('span');
      chip.className = `outcome-chip ${outcomeClass(call.outcome)}`;
      chip.textContent = call.outcome_label || '—';
      outcome.appendChild(chip);
      const tags = document.createElement('td');
      const tagList = document.createElement('div');
      tagList.className = 'tag-list';
      (call.tags || '').split(',').filter(Boolean).forEach((tag) => {
        const span = document.createElement('span');
        span.className = 'tag-chip';
        span.textContent = t(tagMap[tag] || tag);
        tagList.appendChild(span);
      });
      if (!tagList.children.length) tagList.textContent = '—';
      tags.appendChild(tagList);
      const summary = document.createElement('td');
      summary.className = 'summary-cell';
      summary.textContent = call.summary || t('Нажмите, чтобы открыть расшифровку');
      const outreach = document.createElement('td');
      outreach.className = 'outreach-cell';
      if (call.phone) {
        const wa = document.createElement('button');
        wa.type = 'button';
        wa.className = 'btn wa-btn outreach-btn';
        wa.textContent = '💬 Отправить демо в WhatsApp';
        wa.title = 'Отправить готовое сообщение с демо-сайтом в WhatsApp';
        wa.addEventListener('click', (event) => { event.stopPropagation(); openWhatsAppFor(call.phone); });
        const tg = document.createElement('button');
        tg.type = 'button';
        tg.className = 'btn tg-btn outreach-btn';
        tg.textContent = '✈️ Отправить демо в Telegram';
        tg.title = 'Открыть чат в Telegram и скопировать готовое сообщение от Алексея со ссылкой на демо-сайт';
        tg.addEventListener('click', (event) => { event.stopPropagation(); openTelegramFor(call.phone); });
        outreach.append(wa, tg);
      } else {
        outreach.textContent = '—';
      }
      row.append(date, phone, duration, outcome, tags, summary, outreach);
      row.addEventListener('click', () => openCallDetail(call.id));
      row.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openCallDetail(call.id); }
      });
      body.appendChild(row);
    });
  }

  async function openCallDetail(callId) {
    try {
      const data = await api(`/api/reports/calls/${callId}`, { keepSession: true });
      state.currentCall = data;
      $('#callModalTitle').textContent = data.phone ? formatPhone(data.phone) : `Звонок #${data.id}`;
      $('#callModalMeta').textContent = `${new Date(data.started_at).toLocaleString(state.lang === 'en' ? 'en-US' : 'ru-RU')} · ${formatTime(data.duration_sec)} · ${data.outcome_label || '—'}${data.needs_human ? ' · ⚠️ fallback' : ''}`;
      $('#callModalSummary').textContent = data.summary || t('Резюме появится после обработки звонка.');
      $$('.call-tags-row .tag-chip').forEach((chip) => {
        chip.classList.toggle('active', (data.tags || []).includes(chip.dataset.callTag));
      });
      if ($('#callTagsStatus')) $('#callTagsStatus').textContent = '';
      const box = $('#callModalTranscript');
      box.innerHTML = '';
      (data.transcript || []).forEach((item) => {
        if (!['user', 'assistant'].includes(item.role)) return;
        const bubble = document.createElement('div');
        bubble.className = `bubble ${item.role === 'user' ? 'user' : 'ai'}`;
        bubble.textContent = String(item.content || '');
        box.appendChild(bubble);
      });
      if (!box.children.length) box.innerHTML = '<p class="muted">Расшифровка пуста.</p>';
      $('#callModal').classList.remove('hidden');
      document.body.classList.add('no-scroll');
    } catch (error) {
      toast(error.message, true);
    }
  }

  function closeCallModal() {
    $('#callModal').classList.add('hidden');
    document.body.classList.remove('no-scroll');
  }

  async function exportCsv() {
    if (!state.user) { openAuth('login'); return; }
    const button = $('#exportCsv');
    setBusy(button, true, 'Готовим CSV…');
    try {
      const response = await fetch(`${API}/api/reports/export.csv`, {
        headers: { Authorization: `Bearer ${state.token}`, 'X-Device-Id': state.deviceId }
      });
      if (!response.ok) throw new Error(`Ошибка ${response.status}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `ai-voice-report-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      toast('Отчёт скачан');
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  async function toggleCallTag(tag, chip) {
    const call = state.currentCall;
    if (!call) return;
    const current = new Set(call.tags || []);
    if (current.has(tag)) current.delete(tag); else current.add(tag);
    const tags = Array.from(current);
    try {
      await api(`/api/calls/${call.id}/tags`, { method: 'PATCH', body: { tags } });
      call.tags = tags;
      if (chip) chip.classList.toggle('active', tags.includes(tag));
      if ($('#callTagsStatus')) $('#callTagsStatus').textContent = state.lang === 'en' ? 'Saved' : 'Сохранено';
      loadReports();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function saveAbScripts() {
    if (!state.user) { openAuth('login'); return; }
    const button = $('#saveAb');
    setBusy(button, true, '…');
    try {
      const data = await api('/api/reports/ab', {
        method: 'PUT',
        body: {
          enabled: Boolean($('#abEnabled').checked),
          script_a: $('#abScriptA').value.trim(),
          script_b: $('#abScriptB').value.trim()
        }
      });
      toast(state.lang === 'en' ? 'A/B scripts saved' : 'Скрипты A/B сохранены');
      renderAB({ ...data, variants: { a: { calls: 0, leads: 0 }, b: { calls: 0, leads: 0 } }, winner: '' });
      loadReports();
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  async function exportPdf() {
    if (!state.user) { openAuth('login'); return; }
    const button = $('#exportPdf');
    setBusy(button, true, state.lang === 'en' ? 'Building PDF…' : 'Готовим PDF…');
    try {
      const response = await fetch(`${API}/api/reports/export.pdf`, {
        headers: { Authorization: `Bearer ${state.token}`, 'X-Device-Id': state.deviceId }
      });
      if (!response.ok) throw new Error(`Ошибка ${response.status}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `ai-voice-report-${new Date().toISOString().slice(0, 10)}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      toast(state.lang === 'en' ? 'PDF report downloaded' : 'PDF-отчёт скачан');
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  async function loadKnowledge() {
    if (!state.user) return;
    try {
      const data = await api('/api/reports/knowledge', { keepSession: true });
      const saved = lsGet(fieldStorageKey('knowledgeInput'), '');
      const field = $('#knowledgeInput');
      if (field && !saved) {
        field.value = data.knowledge || '';
        persistField(field);
      }
      if (field) field.dataset.loaded = '1';
    } catch (_) { /* ignore */ }
  }

  async function saveKnowledge() {
    if (!state.user) { openAuth('login'); return; }
    const button = $('#saveKnowledge');
    setBusy(button, true, 'Сохраняем…');
    try {
      const data = await api('/api/reports/knowledge', {
        method: 'PUT',
        body: { knowledge: $('#knowledgeInput').value }
      });
      $('#knowledgeStatus').textContent = `Сохранено · ${data.knowledge.length} символов`;
      toast('База знаний сохранена — агенты будут её использовать');
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  /* ---------------- VIP studio ---------------- */
  async function loadVip() {
    if (!isAdmin()) return;
    try {
      const [status, projects] = await Promise.all([
        api('/api/vip/status', { keepSession: true }),
        api('/api/vip/projects', { keepSession: true })
      ]);
      state.vip.loaded = true;
      $('#vipStatus').textContent = `Безлимитно · ${status.model} · пароль обновлён: ${status.password_rotated_at ? new Date(status.password_rotated_at).toLocaleString('ru-RU') : '—'}`;
      renderVipProjects(projects.projects || []);
    } catch (error) {
      if (error.status === 403) {
        toast('VIP-Студия доступна только владельцу платформы', true);
        switchTab('reports');
      }
    }
  }

  function renderVipProjects(projects) {
    const box = $('#vipProjects');
    box.innerHTML = '';
    if (!projects.length) {
      box.innerHTML = '<p class="muted small">Пока нет проектов.</p>';
      return;
    }
    projects.forEach((project) => {
      const row = document.createElement('div');
      row.className = 'vip-project';
      const info = document.createElement('div');
      const title = document.createElement('strong');
      title.textContent = project.title;
      const meta = document.createElement('small');
      meta.textContent = `${project.kind === 'site' ? 'Сайт' : 'Макет'} · ${new Date(project.created_at).toLocaleString('ru-RU')}`;
      info.append(title, meta);
      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'btn ghost sm';
      open.textContent = 'Открыть';
      open.addEventListener('click', () => openVipProject(project.id));
      row.append(info, open);
      box.appendChild(row);
    });
  }

  async function openVipProject(projectId) {
    try {
      const data = await api(`/api/vip/projects/${projectId}`, { keepSession: true });
      showVipPreview(data.html, data.title, data.kind, projectId);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function showVipPreview(html, title, kind, demoId) {
    renderLivePreview('vip', html, title, { frame: '#vipPreview', link: '#vipOpen' }, demoId);
    $('#vipNote').textContent = `${title || 'Проект'} · ${kind === 'site' ? 'полноценный сайт' : 'шаблонный макет'} · песочница без скриптов.`;
    $('#vipSource').textContent = kind === 'site' ? 'AI-сайт' : 'AI-макет';
  }

  async function generateVip(event) {
    event.preventDefault();
    if (!isAdmin()) return;
    const name = $('#vipName').value.trim();
    if (!name) { toast('Укажите название бизнеса', true); return; }
    const button = $('#vipGenerate');
    setBusy(button, true, 'Генерируем… до 2 минут');
    $('#vipStatus').textContent = 'Генерируем HTML через DeepSeek V4.1 Flash…';
    try {
      const data = await api('/api/vip/generate', {
        method: 'POST',
        body: {
          kind: $('#vipKind').value,
          business_name: name,
          niche: $('#vipNiche').value,
          accent: $('#vipAccent').value,
          brief: $('#vipBrief').value
        },
        keepSession: true
      });
      showVipPreview(data.html, data.title, data.kind, data.id);
      setShareDemo('vip', data.id, data.title);
      $('#vipStatus').textContent = data.source === 'template_fallback'
        ? 'Модель не вернула HTML — показан резервный шаблон, проект сохранён.'
        : 'Готово. Проект сохранён в VIP-Студии.';
      loadVip();
      toast('VIP-проект готов');
    } catch (error) {
      $('#vipStatus').textContent = error.message;
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  /* ---------------- orders list ---------------- */
  const STATUS_LABELS = { pending: 'ожидает оплаты', submitted: 'проверяется', confirmed: 'активирован', rejected: 'отклонён' };

  async function loadOrders() {
    if (!state.user) return;
    try {
      const data = await api('/api/orders/mine', { keepSession: true });
      const list = $('#ordersList');
      list.innerHTML = '';
      if (!data.orders.length) {
        list.innerHTML = '<p class="muted small">Пока нет заказов.</p>';
        return;
      }
      data.orders.forEach((order) => {
        const item = document.createElement('div');
        item.className = 'order-item';
        const top = document.createElement('div');
        top.className = 'order-item-top';
        const title = document.createElement('strong');
        title.textContent = order.service_title;
        const chip = document.createElement('span');
        chip.className = `status-chip status-${order.status}`;
        chip.textContent = STATUS_LABELS[order.status] || order.status;
        top.append(title, chip);
        const meta = document.createElement('small');
        const qtyLabel = order.quantity > 1 ? ` · ${order.quantity} ${order.unit || 'шт.'}` : '';
        meta.textContent = `${order.public_id} · ${money(order.amount)}${qtyLabel} · ${order.bank}`;
        item.append(top, meta);
        list.appendChild(item);
      });
    } catch (_) { /* silent */ }
  }

  /* ---------------- order modal ---------------- */
  function updateOrderTotals() {
    if (!state.order.service) return;
    const service = state.order.service;
    const hasQty = Boolean(service.quantity);
    const min = hasQty ? service.quantity.min : 1;
    const max = hasQty ? service.quantity.max : 1;
    state.order.quantity = Math.min(max, Math.max(min, Number(state.order.quantity) || min));
    const qty = state.order.quantity;
    const amount = service.price * qty;
    const label = pluralUnit(service, qty);

    $('#orderQtyLabel').textContent = `${qty} ${label}`;
    $('#orderQtyRange').value = String(qty);
    $('#orderQtyMinus').disabled = qty <= min;
    $('#orderQtyPlus').disabled = qty >= max;
    $('#orderUnitPrice').textContent = money(service.price);
    $('#orderCalc').textContent = hasQty ? `${money(service.price)} × ${qty} ${label}` : 'фиксированная стоимость';
    $('#orderAmount').textContent = money(amount);
    const compare = $('#orderCompare');
    if (compare) {
      if (service.compare_at) {
        compare.textContent = `вместо ${money(service.compare_at * qty)}`;
        compare.classList.remove('hidden');
      } else {
        compare.textContent = '';
        compare.classList.add('hidden');
      }
    }
    $('#orderTitle').textContent = hasQty ? 'Выберите количество' : 'Оформление заказа';
  }

  function openOrder(serviceId, quantity = 1) {
    const service = (state.catalog.services || FALLBACK_SERVICES).find((s) => s.id === serviceId);
    if (!service) return;
    const qty = service.quantity
      ? Math.min(service.quantity.max, Math.max(service.quantity.min, Number(quantity) || service.quantity.min))
      : 1;
    if (!state.user) {
      state.pendingOrder = { serviceId, quantity: qty };
      openAuth('register');
      return;
    }
    state.order.service = service;
    state.order.bank = null;
    state.order.order = null;
    state.order.quantity = qty;
    $('#orderServiceName').textContent = service.quantity
      ? `${service.title} · ${money(service.price)} за 1 ${pluralUnit(service, 1)}`
      : service.subtitle;
    $('#orderServiceName2').textContent = service.title;
    $('#orderQtyWrap').classList.toggle('hidden', !service.quantity);
    $('#orderQtyRange').min = String(service.quantity ? service.quantity.min : 1);
    $('#orderQtyRange').max = String(service.quantity ? service.quantity.max : 1);
    $('#orderRecipientInline').textContent = 'AI.Voice';
    updateOrderTotals();
    renderBanks();
    $('#orderStep1').classList.remove('hidden');
    $('#orderStep2').classList.add('hidden');
    $('#orderStatus').textContent = '';
    $('#orderStatus').classList.remove('error');
    $('#orderModal').classList.remove('hidden');
    document.body.classList.add('no-scroll');
  }

  function closeOrder() {
    $('#orderModal').classList.add('hidden');
    document.body.classList.remove('no-scroll');
  }

  function renderBanks() {
    const grid = $('#bankGrid');
    if (!grid) return;
    grid.innerHTML = '';
    (state.catalog.banks || FALLBACK_BANKS).forEach((bank) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = bank;
      button.className = state.order.bank === bank ? 'selected' : '';
      button.addEventListener('click', () => {
        state.order.bank = bank;
        renderBanks();
      });
      grid.appendChild(button);
    });
  }

  async function createOrder() {
    if (!state.order.service) return;
    if (!state.order.bank) { toast('Выберите банк для перевода', true); return; }
    const button = $('#orderCreate');
    setBusy(button, true, 'Создаём заявку…');
    try {
      const data = await api('/api/orders', {
        method: 'POST',
        body: {
          service_id: state.order.service.id,
          bank: state.order.bank,
          quantity: state.order.quantity || 1
        }
      });
      state.order.order = data.order;
      $('#orderAmount2').textContent = money(data.order.amount);
      $('#orderPhone').textContent = data.sbp.phone;
      $('#orderRecipient').textContent = data.sbp.recipient || 'AI.Voice';
      $('#orderComment').textContent = data.order.public_id;
      $('#orderBank').textContent = data.order.bank;
      const qty = data.order.quantity;
      const unitLabel = data.order.unit === 'комплект' && qty !== 1 ? 'комплектов' : (data.order.unit || 'шт.');
      $('#orderQuantity2').textContent = `${qty} ${unitLabel}`;
      $('#orderStep1').classList.add('hidden');
      $('#orderStep2').classList.remove('hidden');
      $('#orderStatus').textContent = 'Заявка создана. Переведите сумму и нажмите «Я перевёл».';
      $('#orderStatus').classList.remove('error');
      loadOrders();
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  async function confirmPayment() {
    if (!state.order.order) return;
    const button = $('#orderSent');
    setBusy(button, true, 'Отправляем…');
    try {
      await api(`/api/orders/${state.order.order.public_id}/submit`, { method: 'POST' });
      const status = $('#orderStatus');
      status.classList.remove('error');
      status.textContent = 'Заявка отправлена администратору. После подтверждения доступ появится в кабинете.';
      toast('Заявка отправлена — администратор подтвердит оплату');
      loadOrders();
    } catch (error) {
      const status = $('#orderStatus');
      status.classList.add('error');
      status.textContent = error.message;
    } finally {
      setBusy(button, false);
    }
  }

  function copySbp(kind) {
    let value = '';
    if (kind === 'phone' || kind === 'phone-field') {
      value = kind === 'phone' ? (state.catalog.sbp_phone || '+7 924 162-83-05') : $('#orderPhone').textContent;
    }
    if (kind === 'comment') value = $('#orderComment').textContent;
    if (!value || value === '—') return;
    const done = () => toast('Скопировано');
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(value).then(done).catch(() => toast('Не удалось скопировать', true));
    } else {
      const input = document.createElement('textarea');
      input.value = value;
      document.body.appendChild(input);
      input.select();
      try { document.execCommand('copy'); done(); } catch (_) { toast('Не удалось скопировать', true); }
      input.remove();
    }
  }

  /* ---------------- live preview (inline iframe + view switch) ---------------- */

  function resetViewSwitch(frame) {
    const panel = frame.closest('.mockup-preview, .vip-preview');
    if (!panel) return;
    frame.dataset.view = 'desktop';
    $$('.view-btn', panel).forEach((btn) => {
      const active = btn.dataset.view === 'desktop';
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  function renderLivePreview(key, html, title, config, demoId) {
    const frame = $(config.frame);
    if (!frame || typeof html !== 'string' || !html.trim()) return;
    resetViewSwitch(frame);
    const iframe = document.createElement('iframe');
    iframe.title = title || 'Демо-сайт AI.Voice';
    iframe.setAttribute('sandbox', config.sandbox || '');
    iframe.setAttribute('referrerpolicy', 'no-referrer');
    iframe.setAttribute('loading', 'lazy');
    iframe.srcdoc = html;
    frame.innerHTML = '';
    frame.appendChild(iframe);
    if (!config.link) return;
    const link = $(config.link);
    if (!link) return;
    // Use the official server-side demo URL instead of a blob: URL (fixes the
    // pywebview "Get app to open this link" error). The base is the configured
    // API origin, so a locally-opened window still shares a public link.
    if (demoId) {
      const baseUrl = (API || PHONE_PUBLIC_BASE).replace(/\/$/, '');
      link.href = `${baseUrl}/demo/${demoId}`;
      link.hidden = false;
    } else {
      link.hidden = true;
    }
  }

  function bindViewSwitches() {
    document.addEventListener('click', (event) => {
      const btn = event.target.closest('.view-btn');
      if (!btn) return;
      const frame = btn.dataset.viewTarget ? $(btn.dataset.viewTarget) : null;
      if (!frame) return;
      frame.dataset.view = btn.dataset.view === 'phone' ? 'phone' : 'desktop';
      const group = btn.parentElement;
      if (!group) return;
      $$('.view-btn', group).forEach((el) => {
        const active = el === btn;
        el.classList.toggle('is-active', active);
        el.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
    });
  }

  /* ---------------- mockup ---------------- */
  function demoProvider() {
    const picked = document.querySelector('input[name="demoProvider"]:checked');
    return picked ? picked.value : 'render';
  }

  async function generateMockup(event) {
    event.preventDefault();
    if (!state.user) { openAuth('register'); return; }
    const name = $('#mockupName').value.trim();
    if (!name) { toast('Укажите название бизнеса', true); return; }
    const button = $('#mockupGenerate');
    setBusy(button, true, 'Собираем макет…');
    try {
      const data = await api('/api/mockups/generate', {
        method: 'POST',
        body: { business_name: name, niche: $('#mockupNiche').value, accent: $('#mockupAccent').value }
      });
      // Mirror the page into the persistent demo_sites table so /demo/<slug>
      // is served by the database instead of process memory (no more 404).
      const provider = demoProvider();
      let demo = null;
      try {
        demo = await api('/api/demos', {
          method: 'POST',
          body: { html: data.html, title: data.title, slug: data.id, provider }
        });
      } catch (_) { /* the mockups row is still a valid /demo/<id> */ }
      const demoId = (demo && (demo.slug || demo.id)) || data.id;
      renderLivePreview('mockup', data.html, data.title, { frame: '#previewFrame', link: '#previewOpen' }, demoId);
      $('#previewTitle').textContent = data.title;
      setShareDemo('mockup', demoId, data.title, provider);
      toast('Демо-макет готов. Отправьте ссылку в WhatsApp или Telegram.');
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  /* ---------------- support ---------------- */
  function openSupport() {
    $('#supportPanel').classList.remove('hidden');
    $('#supportFab').classList.add('hidden');
    setTimeout(() => $('#supportInput').focus(), 80);
  }
  function closeSupport() {
    $('#supportPanel').classList.add('hidden');
    $('#supportFab').classList.remove('hidden');
  }

  function supportBubble(role, text) {
    const box = $('#supportMessages');
    const bubble = document.createElement('div');
    bubble.className = `bubble ${role}`;
    bubble.textContent = text;
    box.appendChild(bubble);
    box.scrollTop = box.scrollHeight;
    return bubble;
  }

  async function sendSupport(text) {
    if (state.supportBusy) return;
    const message = String(text || '').trim();
    if (!message) return;
    state.supportBusy = true;
    supportBubble('user', message);
    const typing = supportBubble('ai', 'печатает…');
    try {
      const data = await api('/api/support', {
        method: 'POST',
        body: { message, session_id: state.supportSession || undefined }
      });
      state.supportSession = data.session_id;
      lsSet('dv_support_session', data.session_id);
      typing.remove();
      const bubble = supportBubble('ai', '');
      await typeInto(bubble, data.reply, 12);
      $('#supportMessages').scrollTop = $('#supportMessages').scrollHeight;
    } catch (error) {
      typing.remove();
      supportBubble('ai', error.status === 429
        ? 'Слишком много сообщений. Подождите минуту и напишите снова.'
        : 'Не удалось связаться с поддержкой. Попробуйте ещё раз.');
    } finally {
      state.supportBusy = false;
    }
  }

  /* ---------------- admin ---------------- */
  async function loadAdmin() {
    if (!isAdmin()) return;
    try {
      const [stats, orders, prompts, health, passwordStatus, audit] = await Promise.all([
        api('/api/admin/stats', { keepSession: true }),
        api('/api/admin/orders?status=submitted', { keepSession: true }),
        api('/api/admin/prompts', { keepSession: true }),
        api('/api/models/status', { keepSession: true }),
        api('/api/admin/password/status', { keepSession: true }),
        api('/api/admin/audit', { keepSession: true })
      ]);
      renderAdminStats(stats);
      renderAdminOrders(orders.orders || []);
      renderIncidentLog(audit.events || []);
      renderModelHealth(health);
      // Keep the locally persisted prompt if the server has no newer text:
      // an admin who reloads during a Render wake-up must not lose edits.
      const savedSupport = lsGet(fieldStorageKey('supportPrompt'), '');
      const savedCall = lsGet(fieldStorageKey('callPrompt'), '');
      if (!savedSupport && typeof prompts.support_prompt === 'string') {
        $('#supportPrompt').value = prompts.support_prompt || '';
        persistField($('#supportPrompt'));
      }
      if (!savedCall && typeof prompts.call_prompt === 'string') {
        $('#callPrompt').value = prompts.call_prompt || '';
        persistField($('#callPrompt'));
      }
      $('#passwordStatusInfo').textContent =
        `Обновлён: ${passwordStatus.rotated_at ? new Date(passwordStatus.rotated_at).toLocaleString('ru-RU') : '—'} · файл: ${passwordStatus.file_exists ? 'есть' : 'нет'} · Telegram: ${passwordStatus.telegram_configured ? 'включён' : 'не настроен'}`;
      state.adminLoaded = true;
    } catch (_) { /* silent */ }
  }

  function renderAdminStats(data) {
    const items = [
      ['Пользователи', data.users],
      ['Тест-драйвы', data.trials_used],
      ['Звонки', data.calls],
      ['Ждут оплаты', data.orders_pending],
      ['Подтверждено', data.orders_confirmed],
      ['Выручка', money(data.revenue_confirmed)],
      ['ИИ', data.ai_configured ? 'ON' : 'OFF'],
      ['Статус', 'OK']
    ];
    const box = $('#adminStats');
    box.innerHTML = '';
    items.forEach(([label, value]) => {
      const cell = document.createElement('div');
      cell.className = 'admin-stat glass';
      const span = document.createElement('span');
      span.textContent = label;
      const strong = document.createElement('strong');
      strong.textContent = value;
      cell.append(span, strong);
      box.appendChild(cell);
    });
  }

  function renderModelHealth(data) {
    const box = $('#modelHealth');
    if (!box) return;
    box.innerHTML = '';
    const summary = document.createElement('p');
    summary.className = 'muted small';
    summary.textContent = `Капасити ${data.capacity || 0} · в полёте ${data.inflight || 0} · пик ${data.peak_inflight || 0} · модель ${data.default_model || 'deepseek'}`;
    box.appendChild(summary);
    (data.models || []).forEach((model) => {
      const row = document.createElement('div');
      row.className = 'model-row';
      const top = document.createElement('div');
      top.className = 'model-row-top';
      const name = document.createElement('div');
      name.className = 'model-row-name';
      const strong = document.createElement('strong');
      strong.textContent = model.label;
      const span = document.createElement('span');
      span.textContent = `${model.role || ''} · бюджет ${model.latency_budget_ms} мс`;
      name.append(strong, span);
      const chip = document.createElement('span');
      chip.className = `model-state ${model.circuit_open ? 'open' : model.calls ? 'ok' : 'idle'}`;
      chip.textContent = model.circuit_open ? `пауза ${model.cooldown_left_sec} с` : model.calls ? 'в работе' : 'готова';
      top.append(name, chip);
      const metrics = document.createElement('div');
      metrics.className = 'model-metrics';
      const add = (label, value) => {
        const el = document.createElement('span');
        el.textContent = `${label} `;
        const b = document.createElement('b');
        b.textContent = value;
        el.appendChild(b);
        metrics.appendChild(el);
      };
      add('средняя', `${model.latency_ewma_ms || 0} мс`);
      add('последняя', `${model.last_latency_ms || 0} мс`);
      add('вызовов', model.calls || 0);
      add('ошибок', model.failures || 0);
      row.append(top, metrics);
      box.appendChild(row);
    });
  }

  /* VIP admin incident journal: every auto-ban lands here (audit_log). */
  function renderIncidentLog(events) {
    const box = $('#adminIncidents');
    if (!box) return;
    box.innerHTML = '';
    const items = events.filter((event) => /antifraud|ban/i.test(event.action || '')).slice(0, 12);
    if (!items.length) {
      const empty = document.createElement('p');
      empty.className = 'muted small';
      empty.textContent = state.lang === 'en' ? 'No incidents yet.' : 'Пока нет инцидентов.';
      box.appendChild(empty);
      return;
    }
    items.forEach((event) => {
      const row = document.createElement('div');
      row.className = 'incident-item';
      if (/antifraud/.test(event.action || '')) row.classList.add('danger');
      const head = document.createElement('div');
      head.className = 'incident-head';
      const action = document.createElement('strong');
      action.textContent = event.action || '—';
      const when = document.createElement('span');
      when.textContent = event.created_at ? new Date(event.created_at).toLocaleString(state.lang === 'en' ? 'en-US' : 'ru-RU') : '';
      head.append(action, when);
      const detail = document.createElement('p');
      detail.textContent = `${event.detail || ''}${event.ip ? ` · IP ${event.ip}` : ''}`;
      row.append(head, detail);
      box.appendChild(row);
    });
  }

  function renderAdminOrders(orders) {
    const box = $('#adminOrders');
    box.innerHTML = '';
    if (!orders.length) {
      box.innerHTML = '<p class="muted small">Нет заявок, ожидающих подтверждения.</p>';
      return;
    }
    orders.forEach((order) => {
      const item = document.createElement('div');
      item.className = 'admin-order';
      const top = document.createElement('div');
      top.className = 'admin-order-top';
      const title = document.createElement('strong');
      const qtyLabel = order.quantity > 1 ? ` × ${order.quantity}` : '';
      title.textContent = `${order.public_id} · ${order.title}${qtyLabel}`;
      const amount = document.createElement('span');
      amount.textContent = money(order.amount);
      top.append(title, amount);
      const meta = document.createElement('div');
      meta.className = 'admin-order-meta';
      [order.bank, order.phone, order.submitted_at ? new Date(order.submitted_at).toLocaleString('ru-RU') : '']
        .filter(Boolean)
        .forEach((part) => {
          const span = document.createElement('span');
          span.textContent = part;
          meta.appendChild(span);
        });
      const actions = document.createElement('div');
      actions.className = 'admin-order-actions';
      const confirm = document.createElement('button');
      confirm.type = 'button';
      confirm.className = 'btn primary';
      confirm.textContent = 'Подтвердить';
      confirm.addEventListener('click', () => reviewOrder(order.public_id, 'confirm', confirm));
      const reject = document.createElement('button');
      reject.type = 'button';
      reject.className = 'btn danger';
      reject.textContent = 'Отклонить';
      reject.addEventListener('click', () => reviewOrder(order.public_id, 'reject', reject));
      actions.append(confirm, reject);
      item.append(top, meta, actions);
      box.appendChild(item);
    });
  }

  async function reviewOrder(publicId, action, button) {
    setBusy(button, true, '…');
    try {
      await api(`/api/admin/orders/${publicId}/${action}`, {
        method: 'POST',
        body: action === 'reject' ? { reason: 'Отклонено администратором' } : undefined
      });
      toast(action === 'confirm' ? 'Оплата подтверждена, тариф активирован' : 'Заявка отклонена');
      loadAdmin();
    } catch (error) {
      toast(error.message, true);
      setBusy(button, false);
    }
  }

  async function savePrompts(event) {
    event.preventDefault();
    const button = event.submitter || event.target.querySelector('button[type="submit"]');
    setBusy(button, true, 'Сохраняем…');
    try {
      await api('/api/admin/prompts', {
        method: 'PUT',
        body: { support_prompt: $('#supportPrompt').value.trim(), call_prompt: $('#callPrompt').value.trim() }
      });
      toast('Промпты сохранены');
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  async function rotateAdminPassword() {
    const button = $('#adminChangePassword');
    setBusy(button, true, 'Меняем пароль…');
    try {
      const data = await api('/api/admin/password/rotate', { method: 'POST', keepSession: true });
      $('#revealedPassword').textContent = data.password;
      $('#passwordRevealModal').classList.remove('hidden');
      document.body.classList.add('no-scroll');
      clearSession();
      toast('Пароль изменён. Сохраните его и войдите заново.', true);
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  function closePasswordReveal(openLogin) {
    $('#passwordRevealModal').classList.add('hidden');
    document.body.classList.remove('no-scroll');
    if (openLogin) openAuth('login');
  }

  /* ---------------- hero ---------------- */
  async function heroIntro() {
    await typeInto($('#heroType'), 'Интеллектуальная платформа многопоточных ИИ-продаж', 32);
    const bubble = $('#heroBubble');
    if (bubble) {
      await sleep(300);
      const original = bubble.textContent;
      await typeInto(bubble, original, 13);
    }
    const timer = $('#heroTimer');
    let seconds = 42;
    if (state.heroTimerId) clearInterval(state.heroTimerId);
    state.heroTimerId = setInterval(() => {
      seconds += 1;
      if (timer) timer.textContent = formatTime(seconds);
    }, 1000);
  }

  /* ---------------- events ---------------- */
  function bindEvents() {
    $$('.tab-btn').forEach((btn) => btn.addEventListener('click', () => switchTab(btn.dataset.tab)));
    $$('.mobile-nav [data-tab]').forEach((btn) => btn.addEventListener('click', () => switchTab(btn.dataset.tab)));
    $$('[data-tab-link]').forEach((el) => el.addEventListener('click', (event) => {
      event.preventDefault();
      switchTab(el.dataset.tabLink);
    }));

    $('#loginBtn').addEventListener('click', () => openAuth('login'));
    $$('[data-open-auth]').forEach((el) => el.addEventListener('click', () => openAuth(el.dataset.openAuth)));
    $('#authForm').addEventListener('submit', submitAuth);
    $('#verifySubmit').addEventListener('click', verifyPhone);
    $('#verifyResend').addEventListener('click', resendCode);
    $('#verifyBack').addEventListener('click', () => { resetAuthFlow(); setAuthMode('register'); });
    $('#passwordForm').addEventListener('submit', submitPassword);
    $('#adminChangePassword').addEventListener('click', rotateAdminPassword);
    $('#accountChangePassword').addEventListener('click', openPasswordModal);
    $('#refreshCurrentPassword').addEventListener('click', showCurrentPassword);
    $('#trainerBtn').addEventListener('click', loadTrainer);
    $('#followupBtn').addEventListener('click', prepareFollowup);
    $('#regionSelect').addEventListener('change', updateTZWarning);
    $('#copyFollowup').addEventListener('click', () => {
      const text = $('#followupText').textContent;
      if (!text) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(() => toast('КП скопировано')).catch(() => toast('Не удалось скопировать', true));
      }
    });
    $('#copyCurrentPassword').addEventListener('click', () => {
      const value = $('#currentPasswordValue').textContent;
      if (!value || value === '—') return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(value).then(() => toast('Пароль скопирован')).catch(() => toast('Не удалось скопировать', true));
      }
    });
    $$('.auth-tabs button').forEach((btn) => btn.addEventListener('click', () => setAuthMode(btn.dataset.authTab)));
    $$('[data-close-modal]').forEach((btn) => btn.addEventListener('click', () => {
      if (btn.dataset.closeModal === 'authModal') closeAuth();
      if (btn.dataset.closeModal === 'orderModal') closeOrder();
      if (btn.dataset.closeModal === 'passwordModal') closePasswordModal();
      if (btn.dataset.closeModal === 'callModal') closeCallModal();
      if (btn.dataset.closeModal === 'passwordRevealModal') closePasswordReveal(false);
      if (btn.dataset.closeModal === 'phoneQrModal') closePhoneQr();
    }));
    $$('.modal-backdrop').forEach((backdrop) => backdrop.addEventListener('click', (event) => {
      if (event.target !== backdrop) return;
      if (backdrop.id === 'authModal') closeAuth();
      if (backdrop.id === 'orderModal') closeOrder();
      if (backdrop.id === 'passwordModal') closePasswordModal();
      if (backdrop.id === 'callModal') closeCallModal();
      if (backdrop.id === 'passwordRevealModal') closePasswordReveal(false);
      if (backdrop.id === 'phoneQrModal') closePhoneQr();
    }));
    $('#revealLogin').addEventListener('click', () => closePasswordReveal(true));

    const chipBtn = $('#userChipBtn');
    chipBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      const menu = $('#userMenu');
      const open = menu.classList.toggle('hidden');
      chipBtn.setAttribute('aria-expanded', String(!open));
    });
    document.addEventListener('click', (event) => {
      if (!event.target.closest('#userChip')) {
        $('#userMenu').classList.add('hidden');
        chipBtn.setAttribute('aria-expanded', 'false');
      }
    });
    $$('#userMenu [data-menu]').forEach((btn) => btn.addEventListener('click', () => {
      $('#userMenu').classList.add('hidden');
      if (btn.dataset.menu === 'logout') logout();
      if (btn.dataset.menu === 'admin') {
        switchTab('reports');
        $('#admin').classList.remove('hidden');
        loadAdmin();
        setTimeout(() => document.getElementById('admin').scrollIntoView({ behavior: 'smooth' }), 120);
      }
      if (btn.dataset.menu === 'vip') switchTab('vip');
      if (btn.dataset.menu === 'orders') {
        switchTab('account');
        setTimeout(() => document.getElementById('ordersCard').scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
        loadOrders();
      }
      if (btn.dataset.menu === 'dashboard') switchTab('lines');
      if (btn.dataset.menu === 'home') switchTab('home');
      if (btn.dataset.menu === 'account') switchTab('account');
      if (btn.dataset.menu === 'live') switchTab('live');
      if (btn.dataset.menu === 'lines') switchTab('lines');
      if (btn.dataset.menu === 'reports') switchTab('reports');
      if (btn.dataset.menu === 'password') openPasswordModal();
    }));

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (!$('#supportPanel').classList.contains('hidden')) closeSupport();
      if (!$('#authModal').classList.contains('hidden')) closeAuth();
      if (!$('#orderModal').classList.contains('hidden')) closeOrder();
      if (!$('#passwordModal').classList.contains('hidden')) closePasswordModal();
      if (!$('#callModal').classList.contains('hidden')) closeCallModal();
      if (!$('#passwordRevealModal').classList.contains('hidden')) closePasswordReveal(false);
      if ($('#phoneQrModal') && !$('#phoneQrModal').classList.contains('hidden')) closePhoneQr();
      $('#userMenu').classList.add('hidden');
    });

    $('#serviceGrid').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-action]');
      if (!button) return;
      if (button.dataset.action === 'trial') {
        switchTab('lines');
        if (!state.user) openAuth('register');
        else $('#numbersInput').focus();
      } else {
        openOrder(button.dataset.service, 1);
      }
    });

    $('#orderQtyRange').addEventListener('input', (event) => { state.order.quantity = Number(event.target.value); updateOrderTotals(); });
    $('#orderQtyMinus').addEventListener('click', () => { state.order.quantity -= 1; updateOrderTotals(); });
    $('#orderQtyPlus').addEventListener('click', () => { state.order.quantity += 1; updateOrderTotals(); });
    $('#orderCreate').addEventListener('click', createOrder);
    $('#orderSent').addEventListener('click', confirmPayment);
    $('#orderBack').addEventListener('click', () => {
      $('#orderStep2').classList.add('hidden');
      $('#orderStep1').classList.remove('hidden');
    });
    $$('[data-copy-sbp]').forEach((btn) => btn.addEventListener('click', () => copySbp(btn.dataset.copySbp)));

    if ($('#voiceSpeed')) $('#voiceSpeed').addEventListener('input', readVoiceControls);
    if ($('#voicePreviewBtn')) $('#voicePreviewBtn').addEventListener('click', () => playVoicePreview(state.voice.key, $('#voicePreviewBtn')));
    if ($('#accountVoicePreview')) $('#accountVoicePreview').addEventListener('click', () => playVoicePreview(state.voice.key, $('#accountVoicePreview')));
    $('#heroVoiceBtn').addEventListener('click', testVoice);
    if ($('#editTextBtn')) $('#editTextBtn').addEventListener('click', editCallOpeningText);
    if ($('#intonateTextBtn')) $('#intonateTextBtn').addEventListener('click', intonateCallOpeningText);
    if ($('#humanizeBtn')) $('#humanizeBtn').addEventListener('click', humanizeOpening);
    initEcoMode();

    // Voice upload button handler
    var uploadBtn = $('#voiceUploadBtn');
    var uploadInput = $('#voiceUploadInput');
    if (uploadBtn && uploadInput) {
      uploadBtn.addEventListener('click', function() { uploadInput.click(); });
      uploadInput.addEventListener('change', function(e) {
        var file = e.target.files ? e.target.files[0] : null;
        if (!file) return;
        var status = $('#voiceUploadStatus');
        if (status) status.textContent = state.lang === 'en' ? 'Uploading...' : 'Загрузка...';
        uploadVoiceSample(file, state.lang, 'male').then(function() {
          if (status) status.textContent = state.lang === 'en' ? 'Sample loaded!' : 'Образец загружен!';
          setTimeout(function() { if (status) status.textContent = ''; }, 3000);
          cancelReplace();
          renderVoiceCards();
        }).catch(function(err) {
          if (status) status.textContent = state.lang === 'en' ? 'Upload failed' : 'Ошибка загрузки';
        });
      });
    }

    // Cancel button handler
    var cancelBtn = $('#cancelReplaceBtn');
    if (cancelBtn) {
      cancelBtn.addEventListener('click', function() { cancelReplace(); });
    }

    $$('#stylePresets .style-btn').forEach((button) => {
      button.addEventListener('click', () => setSpeakerStyle(button.dataset.style));
    });

    $('#numbersFile').addEventListener('change', async (event) => {
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      try {
        const text = await file.text();
        $('#numbersInput').value = text.slice(0, 4000);
        const count = parseNumbers(text).length;
        $('#numbersHint').textContent = count ? `Загружено номеров: ${count}` : 'В файле не найдено номеров';
      } catch (_) {
        toast('Не удалось прочитать файл', true);
      }
    });
    if ($('#phoneQrBtn')) $('#phoneQrBtn').addEventListener('click', openPhoneQr);
    $$('.mode-btn').forEach((btn) => btn.addEventListener('click', () => applyCallMode(btn.dataset.callMode)));
    applyCallMode(state.dial.mode, true);
    bindOutreach();
    if ($('#phoneQrCopy')) $('#phoneQrCopy').addEventListener('click', copyPhoneQrLink);
    $('#startDialBtn').addEventListener('click', startDial);
    $('#stopDialBtn').addEventListener('click', () => stopAllLines(false));
    if ($('#banLogout')) $('#banLogout').addEventListener('click', () => {
      hideBanScreen();
      clearSession();
      location.hash = '#home';
      location.reload();
    });
    $('#linesGrid').addEventListener('click', (event) => {
      const card = event.target.closest('.line-card');
      if (!card) return;
      const index = Number(card.dataset.line);
      if (event.target.closest('[data-line-action="listen"]')) listenLine(index);
      if (event.target.closest('[data-line-action="reset"]')) resetLine(index);
    });

    $('#reportsRefresh').addEventListener('click', loadReports);
    $('#exportCsv').addEventListener('click', exportCsv);
    if ($('#exportPdf')) $('#exportPdf').addEventListener('click', exportPdf);
    if ($('#saveAb')) $('#saveAb').addEventListener('click', saveAbScripts);
    $$('.lang-btn').forEach((btn) => btn.addEventListener('click', () => {
      const previousLang = state.lang;
      saveOpeningForLang(previousLang);
      const targetLang = btn.dataset.lang === 'en' ? 'en' : 'ru';
      // Capture the target-language phrase before applyLang() may rewrite the
      // value while translating the currently visible script.
      const targetSaved = lsGet(openingStorageKey(targetLang), '');
      state.lang = targetLang;
      renderVoiceOptions();
      applyLang();
      if (targetSaved) {
        const field = $('#callOpening');
        if (field) field.value = targetSaved;
        saveOpeningForLang(targetLang);
      } else {
        restoreOpeningForLang(targetLang);
      }
    }));
    if ($('#demoStressBtn')) $('#demoStressBtn').addEventListener('click', runDemoStress);
    $$('.call-tags-row .tag-chip').forEach((chip) => chip.addEventListener('click', () => toggleCallTag(chip.dataset.callTag, chip)));
    if ($('#tagFilters')) $('#tagFilters').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-tag]');
      if (!button) return;
      state.reports.tag = button.dataset.tag;
      $$('#tagFilters button').forEach((b) => b.classList.toggle('active', b === button));
      loadReports();
    });
    $('#outcomeFilters').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-outcome]');
      if (!button) return;
      state.reports.outcome = button.dataset.outcome;
      $$('#outcomeFilters button').forEach((b) => b.classList.toggle('active', b === button));
      loadReports();
    });
    $('#saveKnowledge').addEventListener('click', saveKnowledge);

    $('#vipForm').addEventListener('submit', generateVip);
    $('#vipRefresh').addEventListener('click', loadVip);

    $('#mockupForm').addEventListener('submit', generateMockup);
    $$('.demo-platform-btn').forEach((btn) => {
      const pick = () => {
        const input = btn.querySelector('input[name="demoProvider"]');
        if (input) input.checked = true;
        $$('.demo-platform-btn').forEach((other) => {
          const on = other === btn;
          other.classList.toggle('is-active', on);
          other.setAttribute('aria-checked', String(on));
        });
      };
      btn.addEventListener('click', pick);
      btn.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); pick(); }
      });
    });
    bindViewSwitches();

    $('#supportBtn').addEventListener('click', openSupport);
    $('#mobileSupport').addEventListener('click', openSupport);
    $('#supportFab').addEventListener('click', openSupport);
    $('#footerSupport').addEventListener('click', openSupport);
    $('#supportClose').addEventListener('click', closeSupport);
    $('#supportForm').addEventListener('submit', (event) => {
      event.preventDefault();
      const input = $('#supportInput');
      const text = input.value.trim();
      input.value = '';
      sendSupport(text);
    });
    $$('#supportChips button').forEach((button) => button.addEventListener('click', () => sendSupport(button.textContent)));

    $('#adminOrdersRefresh').addEventListener('click', loadAdmin);
    $('#modelHealthRefresh').addEventListener('click', loadAdmin);
    $('#promptForm').addEventListener('submit', savePrompts);

    window.addEventListener('hashchange', () => {
      const name = location.hash.replace('#', '');
      if (['home', 'account', 'reports', 'live', 'lines', 'vip'].includes(name) && name !== state.tab) {
        switchTab(name, { hash: false });
      }
    });

    observeReveals();
  }

  /* Downloads always go through our own HTTPS API domain (also inside the
     Capacitor/Windows shell, where the page origin is not the site). */
  function bindDownloadLinks() {
    const base = API.replace(/\/$/, '');
    if (!base) return;
    $$('.footer-downloads a[href^="/download/"]').forEach((link) => {
      link.href = `${base}${link.getAttribute('href')}`;
    });
  }

  /* ---------------- boot ---------------- */
  async function boot() {
    // Restore auth + every saved field BEFORE any autosave handler is attached,
    // otherwise a default value could overwrite the stored draft on first paint.
    migrateLegacyStorage();
    restorePersistedFields();
    bindEvents();
    bindDownloadLinks();
    bindFieldPersistence();
    showOutreachBoxes();
    renderDemoHistory();
    renderTranscriptHistory();
    heroIntro();
    updateAuthUI();
    renderLineCards();
    const hash = location.hash.replace('#', '');
    await loadMeta();
    await loadSpeakerStyles();
    renderVoiceOptions();
    readVoiceControls();
    applyLang();
    watchI18n();
    if (AUTH_ENABLED) {
      await restoreSession();
    } else {
      // Instant workspace: updateAuthUI() above already painted the cabinet as
      // the guest administrator, so nothing can flash a login modal. The
      // backend call then fills in the real SUPER_ADMIN profile/entitlements.
      await openGuestWorkspace();
    }
    renderLineCards();
    updateTZWarning();
    setInterval(updateTZWarning, 60000);
    switchTab(['home', 'account', 'reports', 'live', 'lines', 'vip'].includes(hash) ? hash : 'home', { keepScroll: true });
    if ('serviceWorker' in navigator && location.protocol !== 'file:') {
      // updateViaCache: 'none' keeps the browser HTTP cache from serving an old
      // sw.js, so a new release activates on the next load; the reload (only
      // when a controller was already present) makes the fresh shell visible
      // immediately instead of one navigation later.
      navigator.serviceWorker
        .register('/sw.js', { updateViaCache: 'none' })
        .then((registration) => registration.update().catch(() => {}))
        .catch(() => {});
      const hadController = Boolean(navigator.serviceWorker.controller);
      let reloading = false;
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (!hadController || reloading) return;
        reloading = true;
        window.location.reload();
      });
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
