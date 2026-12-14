(function () {
  'use strict';
  var DS = window.DS;
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var LS_KEY = 'dstudio.builder.v1';

  var flags = { tagline: false, services: false, adv: false, theme: false, accent: false };

  function preset(niche) { return DS.NICHES[niche] || DS.NICHES.other; }

  function presetTagline(niche, city) {
    return preset(niche).tagline
      .replace(/\{cityPrep\}/g, DS.cityPrep(city))
      .replace(/\{city\}/g, city);
  }

  function defaultState() {
    return {
      brand: 'Полдень', niche: 'cafe', city: 'Якутск',
      phone: '+7 914 000-00-00', wa: '', addr: '', hours: '08:00–21:00',
      tagline: '', about: '', rating: '4.8', reviews: '126', quote: '',
      services: [], advantages: [], theme: 'cafe', accent: '#7a4a2b', demo: true
    };
  }

  // Пустая основа для внешних данных: ничего не подставляем за лида.
  function blankState() {
    return {
      brand: '', niche: 'other', city: 'Якутск',
      phone: '', wa: '', addr: '', hours: '',
      tagline: '', about: '', rating: '', reviews: '', quote: '',
      services: [], advantages: [], theme: 'warm', accent: '#a86b4a', demo: true
    };
  }

  var state = defaultState();

  function applyPreset(niche, force) {
    var p = preset(niche);
    if (force || !flags.tagline) state.tagline = presetTagline(niche, state.city);
    if (force || !flags.services) state.services = p.services.map(function (r) { return { name: r[0], desc: r[1], price: r[2] }; });
    if (force || !flags.adv) state.advantages = p.advantages.map(function (r) { return { title: r[0], text: r[1] }; });
    if (force || !flags.theme) state.theme = p.theme;
    if (force || !flags.accent) state.accent = p.accent;
  }

  function specFromState() {
    return {
      brand: state.brand, niche: state.niche, city: state.city,
      phone: state.phone, wa: state.wa, addr: state.addr, hours: state.hours,
      tagline: state.tagline, about: state.about, rating: state.rating, reviews: state.reviews,
      quote: state.quote, services: state.services, advantages: state.advantages,
      theme: state.theme, accent: state.accent, demo: state.demo, url: state.url || ''
    };
  }

  /* ---------- form ---------- */

  function buildNicheSelect() {
    var sel = $('#f-niche');
    Object.keys(DS.NICHES).forEach(function (k) {
      var o = document.createElement('option');
      o.value = k; o.textContent = DS.NICHES[k].label;
      sel.appendChild(o);
    });
  }

  function fillFields() {
    $$('[data-k]').forEach(function (el) {
      var k = el.getAttribute('data-k');
      if (k === 'niche') el.value = state.niche;
      else if (k === 'accent') el.value = /^#[0-9a-f]{6}$/i.test(state.accent) ? state.accent : '#e2572b';
      else el.value = state[k] == null ? '' : state[k];
    });
  }

  function renderServices() {
    var box = $('#services');
    box.textContent = '';
    state.services.forEach(function (s, i) {
      var item = document.createElement('div');
      item.className = 'svc-item';
      item.dataset.i = i;

      var head = document.createElement('div');
      head.className = 'head';
      var b = document.createElement('b');
      b.textContent = 'Услуга ' + (i + 1);
      var rm = document.createElement('button');
      rm.type = 'button'; rm.className = 'mini'; rm.dataset.act = 'rm-svc'; rm.textContent = '×';
      head.appendChild(b); head.appendChild(rm);

      var name = document.createElement('input');
      name.placeholder = 'Название'; name.value = s.name || ''; name.dataset.f = 'name';
      var two = document.createElement('div'); two.className = 'two';
      var desc = document.createElement('textarea');
      desc.placeholder = 'Коротко, что входит'; desc.value = s.desc || ''; desc.dataset.f = 'desc';
      var price = document.createElement('input');
      price.placeholder = 'Цена'; price.value = s.price || ''; price.dataset.f = 'price';
      two.appendChild(desc); two.appendChild(price);

      item.appendChild(head); item.appendChild(name); item.appendChild(two);
      box.appendChild(item);
    });
  }

  function renderAdvantages() {
    var box = $('#advantages');
    box.textContent = '';
    state.advantages.forEach(function (a, i) {
      var item = document.createElement('div');
      item.className = 'svc-item';
      item.dataset.i = i;
      var head = document.createElement('div');
      head.className = 'head';
      var b = document.createElement('b');
      b.textContent = 'Пункт ' + (i + 1);
      var rm = document.createElement('button');
      rm.type = 'button'; rm.className = 'mini'; rm.dataset.act = 'rm-adv'; rm.textContent = '×';
      head.appendChild(b); head.appendChild(rm);
      var title = document.createElement('input');
      title.placeholder = 'Заголовок'; title.value = a.title || ''; title.dataset.f = 'title';
      var text = document.createElement('textarea');
      text.placeholder = 'Одно предложение'; text.value = a.text || ''; text.dataset.f = 'text';
      item.appendChild(head); item.appendChild(title); item.appendChild(text);
      box.appendChild(item);
    });
  }

  function renderThemes() {
    var box = $('#themes');
    box.textContent = '';
    Object.keys(DS.THEMES).forEach(function (k) {
      var t = DS.THEMES[k];
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'swatch' + (state.theme === k ? ' is-on' : '');
      b.dataset.theme = k; b.title = t.name;
      var i = document.createElement('i');
      i.style.background = 'linear-gradient(135deg,' + t.ink + ' 0 55%,' + t.accent + ' 55% 100%)';
      var s = document.createElement('span'); s.textContent = t.name;
      b.appendChild(i); b.appendChild(s);
      box.appendChild(b);
    });
  }

  /* ---------- preview ---------- */

  var renderTimer = null;
  function scheduleRender() {
    clearTimeout(renderTimer);
    renderTimer = setTimeout(render, 120);
  }

  function render() {
    var html = DS.renderSite(specFromState());
    var frame = $('#frame');
    frame.srcdoc = html;
    window.__lastHtml = html;
    $('#stageUrl').textContent = state.brand ? (state.brand + ' · ' + preset(state.niche).label) : 'превью';
  }

  function save() {
    try { localStorage.setItem(LS_KEY, JSON.stringify(state)); } catch (e) { /* приватный режим */ }
  }

  function loadSaved() {
    try {
      var raw = localStorage.getItem(LS_KEY);
      if (!raw) return false;
      var s = JSON.parse(raw);
      if (!s || typeof s !== 'object') return false;
      state = Object.assign(defaultState(), s);
      ['tagline', 'services', 'adv', 'theme', 'accent'].forEach(function (k) { flags[k] = true; });
      return true;
    } catch (e) { return false; }
  }

  /* ---------- url ---------- */

  function readParams() {
    var q = new URLSearchParams(location.search);
    var map = { n: 'brand', brand: 'brand', niche: 'niche', city: 'city', phone: 'phone', wa: 'wa', addr: 'addr', hours: 'hours', tagline: 'tagline', about: 'about', rating: 'rating', reviews: 'reviews', quote: 'quote', theme: 'theme', accent: 'accent' };
    var got = false;
    Object.keys(map).forEach(function (p) {
      if (!q.has(p)) return;
      var v = q.get(p);
      state[map[p]] = v;
      got = true;
      if (map[p] === 'tagline') flags.tagline = true;
      if (map[p] === 'theme') flags.theme = true;
      if (map[p] === 'accent') flags.accent = true;
    });
    if (q.get('demo') === '0') state.demo = false;
    return got;
  }

  function shareLink() {
    var u = new URL(location.href);
    u.search = '';
    var p = new URLSearchParams();
    if (state.brand) p.set('n', state.brand);
    p.set('niche', state.niche);
    if (state.city) p.set('city', state.city);
    if (state.phone) p.set('phone', state.phone);
    if (state.wa) p.set('wa', state.wa);
    if (state.addr) p.set('addr', state.addr);
    if (state.hours) p.set('hours', state.hours);
    if (state.tagline) p.set('tagline', state.tagline);
    if (state.about) p.set('about', state.about);
    if (state.rating) p.set('rating', state.rating);
    if (state.reviews) p.set('reviews', state.reviews);
    if (state.quote) p.set('quote', state.quote);
    p.set('theme', state.theme);
    p.set('accent', state.accent);
    u.hash = p.toString();
    return u.toString();
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast('Ссылка скопирована'); },
        function () { fallbackCopy(text); });
    } else fallbackCopy(text);
  }
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast('Ссылка скопирована'); }
    catch (e) { toast('Не удалось скопировать — выделите адрес вручную'); }
    document.body.removeChild(ta);
  }

  var toastTimer = null;
  function toast(msg) {
    var t = $('#toast');
    t.textContent = msg;
    t.classList.add('is-on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove('is-on'); }, 2600);
  }

  function slugify(s) {
    var map = { а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'c', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya' };
    return String(s || 'site').toLowerCase().split('').map(function (c) { return map[c] !== undefined ? map[c] : c; }).join('')
      .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'site';
  }

  function download() {
    var html = DS.renderSite(specFromState());
    var blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = slugify(state.brand) + '.html';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 3000);
    toast('Макет скачан — пришлите файл в WhatsApp');
  }

  function publish() {
    var p = preset(state.niche);
    var lines = [
      'Здравствуйте! Собрал макет сайта для «' + (state.brand || 'моего бизнеса') + '» (' + p.label + ', ' + state.city + ').',
      'Хочу опубликовать: адрес, правки и 30 дней поддержки — 2 990 ₽.',
      'Макет скачал и прикрепляю файл.'
    ];
    if (/^https?:/.test(location.protocol)) lines.push('Превью: ' + shareLink());
    var url = 'https://wa.me/' + DS.SELLER_WA + '?text=' + encodeURIComponent(lines.join('\n'));
    window.open(url, '_blank', 'noopener');
  }

  /* ---------- events ---------- */

  function bind() {
    document.addEventListener('input', function (e) {
      var el = e.target;
      if (el.matches('[data-k]')) {
        var k = el.getAttribute('data-k');
        state[k] = el.value;
        if (k === 'tagline') flags.tagline = true;
        if (k === 'accent') flags.accent = true;
        if (k === 'city' && !flags.tagline) {
          state.tagline = presetTagline(state.niche, state.city);
          $('#f-tagline').value = state.tagline;
        }
        scheduleRender(); save();
        return;
      }
      var item = el.closest('.svc-item');
      if (item && el.dataset.f) {
        var idx = +item.dataset.i;
        var list = item.parentElement.id === 'services' ? state.services : state.advantages;
        if (list[idx]) {
          list[idx][el.dataset.f] = el.value;
          if (item.parentElement.id === 'services' || item.parentElement.id === 'advantages') {
            if (item.parentElement.id === 'services') flags.services = true; else flags.adv = true;
          }
          scheduleRender(); save();
        }
      }
    });

    document.addEventListener('change', function (e) {
      var el = e.target;
      if (el.id === 'f-niche') {
        state.niche = el.value;
        applyPreset(state.niche, false);
        renderServices(); renderAdvantages(); renderThemes();
        $('#f-accent').value = state.accent;
        $('#f-tagline').value = state.tagline;
        scheduleRender(); save();
      }
    });

    $('#services').addEventListener('click', function (e) {
      if (e.target.dataset.act === 'rm-svc') {
        var i = +e.target.closest('.svc-item').dataset.i;
        state.services.splice(i, 1); flags.services = true;
        renderServices(); scheduleRender(); save();
      }
    });
    $('#advantages').addEventListener('click', function (e) {
      if (e.target.dataset.act === 'rm-adv') {
        var i = +e.target.closest('.svc-item').dataset.i;
        state.advantages.splice(i, 1); flags.adv = true;
        renderAdvantages(); scheduleRender(); save();
      }
    });
    $('#btnAddSvc').addEventListener('click', function () {
      if (state.services.length >= 8) return toast('Максимум 8 услуг');
      state.services.push({ name: '', desc: '', price: '' });
      flags.services = true; renderServices(); scheduleRender(); save();
    });
    $('#btnAddAdv').addEventListener('click', function () {
      if (state.advantages.length >= 6) return toast('Максимум 6 пунктов');
      state.advantages.push({ title: '', text: '' });
      flags.adv = true; renderAdvantages(); scheduleRender(); save();
    });
    $('#themes').addEventListener('click', function (e) {
      var b = e.target.closest('[data-theme]');
      if (!b) return;
      state.theme = b.dataset.theme;
      var t = DS.THEMES[state.theme];
      state.accent = t.accent;
      $('#f-accent').value = t.accent;
      flags.theme = true; flags.accent = true;
      renderThemes(); scheduleRender(); save();
    });
    $$('[data-dev]').forEach(function (b) {
      b.addEventListener('click', function () {
        $$('[data-dev]').forEach(function (x) { x.classList.remove('is-on'); });
        b.classList.add('is-on');
        $('#frameWrap').classList.toggle('is-mobile', b.dataset.dev === 'mobile');
      });
    });
    $('#btnDownload').addEventListener('click', download);
    $('#btnPublish').addEventListener('click', publish);
    $('#btnCopy').addEventListener('click', function () {
      copyText(shareLink());
      if (location.protocol === 'file:') toast('Ссылка скопирована, но откроется после публикации');
    });
    $('#btnReset').addEventListener('click', function () {
      state = defaultState();
      flags = { tagline: false, services: false, adv: false, theme: false, accent: false };
      applyPreset(state.niche, true);
      fillFields(); renderServices(); renderAdvantages(); renderThemes();
      scheduleRender(); save();
      toast('Сброшено');
    });
  }

  /* ---------- boot ---------- */

  function boot() {
    buildNicheSelect();
    var saved = false;
    var fromUrl = readParams();
    if (!fromUrl) saved = loadSaved();
    if (!saved) applyPreset(state.niche, true);
    if (flags.tagline) $('#f-tagline').value = state.tagline;
    fillFields();
    renderServices(); renderAdvantages(); renderThemes();
    bind();
    render();

    if (new URLSearchParams(location.search).get('render') === '1') {
      document.getElementById('app').style.gridTemplateColumns = '1fr';
      document.querySelector('.panel').style.display = 'none';
    }
  }

  window.DSApp = {
    getState: function () { return JSON.parse(JSON.stringify(state)); },
    getHtml: function () { return DS.renderSite(specFromState()); },
    render: render,
    setSpec: function (spec) {
      state = Object.assign(blankState(), spec || {});
      ['tagline', 'services', 'adv', 'theme', 'accent'].forEach(function (k) {
        flags[k] = !!(spec && spec[k] !== undefined && spec[k] !== '');
      });
      if (!state.services || !state.services.length) { flags.services = false; state.services = []; }
      if (!state.advantages || !state.advantages.length) { flags.adv = false; state.advantages = []; }
      applyPreset(state.niche, false);
      fillFields(); renderServices(); renderAdvantages(); renderThemes(); render();
    }
  };

  boot();
})();
