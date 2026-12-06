/* AI.Voice — second-smartphone incoming call screen (/phone).
 *
 * Three screens, no menus:
 *   1. one tap unlocks Web Audio + microphone and starts polling;
 *   2. a ringing signal plays the loud phone ring + vibration and shows the
 *      green «Ответить» / red «Сбросить» buttons;
 *   3. after answering the phone voices the opening line through
 *      /api/voice/tts, listens with SpeechRecognition (ru-RU / en-US), posts
 *      every final phrase to /api/phone/transcript and voices the agent reply.
 *
 * Subtitles are mirrored to the laptop by the backend (the same transcript is
 * returned by /api/phone/poll), so both screens show the same dialogue.
 */
(function () {
  'use strict';

  var API = String(window.AIVOICE_API || '').replace(/\/$/, '');
  var STATE_LABELS = { idle: 'idle', ring: 'ring', talk: 'talk' };

  function $(selector) { return document.querySelector(selector); }

  var state = {
    number: '',
    lang: 'ru',
    enabled: false,
    ringing: false,
    talking: false,
    ringId: 0,
    seqSeen: 0,
    callId: null,
    voice: '',
    opening: '',
    busy: false,
    speaking: false,
    listening: false,
    polling: false,
    offline: 0,
    pollTimer: null,
    ringTimer: null,
    timerId: null,
    timerStart: 0,
    ctx: null,
    source: null,
    rec: null,
    wakeLock: null,
    deviceId: '',
    hangupBusy: false
  };

  /* ---------------- helpers ---------------- */

  function digitsOf(raw) {
    return String(raw == null ? '' : raw).replace(/\D/g, '');
  }

  function normalizeNumber(raw) {
    var digits = digitsOf(raw);
    if (digits.length === 10) digits = '7' + digits;
    if (digits.length === 11 && digits.charAt(0) === '8') digits = '7' + digits.slice(1);
    if (digits.length !== 11 || digits.charAt(0) !== '7') return '';
    return digits;
  }

  function pretty(number) {
    var digits = digitsOf(number);
    if (digits.length !== 11) return number ? String(number) : '—';
    return '+' + digits.charAt(0) + ' (' + digits.slice(1, 4) + ') '
      + digits.slice(4, 7) + '-' + digits.slice(7, 9) + '-' + digits.slice(9, 11);
  }

  function deviceId() {
    var stored = '';
    try { stored = localStorage.getItem('dv_phone_device') || ''; } catch (e) { stored = ''; }
    if (/^[A-Za-z0-9_-]{16,128}$/.test(stored)) return stored;
    var bytes = new Uint8Array(16);
    if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(bytes);
    else for (var i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    var id = Array.prototype.map.call(bytes, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
    try { localStorage.setItem('dv_phone_device', id); } catch (e) { /* private mode */ }
    return id;
  }

  function hint(text, kind) {
    var el = $('#idleHint');
    if (!el) return;
    el.textContent = text;
    el.className = 'hint' + (kind ? ' ' + kind : '');
  }

  function setTalkState(text, kind) {
    var el = $('#talkState');
    if (!el) return;
    el.textContent = text;
    el.className = 'talk-state' + (kind ? ' ' + kind : '');
  }

  function showScreen(name) {
    ['idle', 'ring', 'talk'].forEach(function (key) {
      var el = $('#screen' + key.charAt(0).toUpperCase() + key.slice(1));
      if (!el) return;
      el.classList.toggle('hidden', key !== name);
    });
    if (name !== STATE_LABELS.talk) {
      document.body.scrollTop = 0;
    }
  }

  function request(path, options) {
    options = options || {};
    var controller = null;
    var timer = null;
    if (typeof AbortController !== 'undefined') {
      controller = new AbortController();
      timer = setTimeout(function () { controller.abort(); }, 15000);
    }
    var headers = { 'X-Device-Id': state.deviceId };
    if (options.body) headers['Content-Type'] = 'application/json';
    return fetch(API + path, {
      method: options.method || 'GET',
      headers: headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: controller ? controller.signal : undefined,
      cache: 'no-store',
      credentials: 'omit'
    }).then(function (response) {
      return response.text().then(function (text) {
        var data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (e) { data = {}; }
        if (!response.ok) {
          var detail = data && data.detail;
          var message = typeof detail === 'string'
            ? detail
            : (detail && detail.message) || ('Ошибка ' + response.status);
          var error = new Error(message);
          error.status = response.status;
          throw error;
        }
        return data;
      });
    }).finally(function () { if (timer) clearTimeout(timer); });
  }

  /* ---------------- audio ---------------- */

  function audioContext() {
    if (state.ctx) return state.ctx;
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    state.ctx = new Ctx({ latencyHint: 'interactive' });
    return state.ctx;
  }

  function unlockAudio() {
    return new Promise(function (resolve, reject) {
      var ctx = audioContext();
      if (!ctx) { reject(new Error('Web Audio не поддерживается')); return; }
      var prime = function () {
        try {
          var buffer = ctx.createBuffer(1, 1, 22050);
          var src = ctx.createBufferSource();
          src.buffer = buffer;
          src.connect(ctx.destination);
          src.start(0);
        } catch (e) { /* ignore */ }
        setTimeout(resolve, 80);
      };
      if (ctx.state === 'suspended') {
        ctx.resume().then(prime).catch(function (err) { reject(err); });
      } else {
        prime();
      }
    });
  }

  function requestMic() {
    return new Promise(function (resolve) {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { resolve(false); return; }
      navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
      }).then(function (stream) {
        // Release the device right away: SpeechRecognition opens its own stream.
        stream.getTracks().forEach(function (track) { track.stop(); });
        resolve(true);
      }).catch(function () { resolve(false); });
    });
  }

  function ringBurst(startAt) {
    var ctx = state.ctx;
    if (!ctx) return;
    var gain = ctx.createGain();
    gain.connect(ctx.destination);
    gain.gain.setValueAtTime(0.0001, startAt);
    gain.gain.linearRampToValueAtTime(0.3, startAt + 0.04);
    gain.gain.setValueAtTime(0.3, startAt + 0.42);
    gain.gain.linearRampToValueAtTime(0.0001, startAt + 0.47);
    [440, 480].forEach(function (freq) {
      var osc = ctx.createOscillator();
      osc.type = 'sine';
      osc.frequency.value = freq;
      osc.connect(gain);
      osc.start(startAt);
      osc.stop(startAt + 0.5);
    });
  }

  function ringCycle() {
    if (!state.ringing) return;
    if (state.ctx && state.ctx.state === 'suspended') state.ctx.resume().catch(function () {});
    var now = (state.ctx ? state.ctx.currentTime : 0) + 0.03;
    ringBurst(now);
    ringBurst(now + 0.62);
    if (navigator.vibrate) {
      try { navigator.vibrate([400, 200, 400]); } catch (e) { /* unsupported */ }
    }
  }

  function startRing() {
    stopRing();
    ringCycle();
    state.ringTimer = setInterval(ringCycle, 2300);
  }

  function stopRing() {
    if (state.ringTimer) {
      clearInterval(state.ringTimer);
      state.ringTimer = null;
    }
    if (navigator.vibrate) {
      try { navigator.vibrate(0); } catch (e) { /* ignore */ }
    }
  }

  function stopSpeech() {
    if (state.source) {
      try { state.source.stop(); } catch (e) { /* already stopped */ }
      state.source = null;
    }
  }

  function playElement(buffer) {
    return new Promise(function (resolve, reject) {
      var blob = new Blob([buffer], { type: 'audio/mpeg' });
      var url = URL.createObjectURL(blob);
      var audio = new Audio(url);
      var finish = function (ok) {
        URL.revokeObjectURL(url);
        if (ok) resolve(); else reject(new Error('Не удалось воспроизвести голос'));
      };
      audio.onended = function () { finish(true); };
      audio.onerror = function () { finish(false); };
      var play = audio.play();
      if (play && play.catch) play.catch(function () { finish(false); });
    });
  }

  function playBuffer(buffer) {
    return new Promise(function (resolve, reject) {
      var ctx = state.ctx;
      if (!ctx) { playElement(buffer).then(resolve).catch(reject); return; }
      var started = false;
      var fallback = function () {
        if (started) return;
        started = true;
        playElement(buffer).then(resolve).catch(reject);
      };
      var onDecoded = function (decoded) {
        if (started) return;
        started = true;
        try {
          var src = ctx.createBufferSource();
          src.buffer = decoded;
          var gain = ctx.createGain();
          gain.gain.value = 1;
          src.connect(gain);
          gain.connect(ctx.destination);
          state.source = src;
          src.onended = function () {
            if (state.source === src) state.source = null;
            resolve();
          };
          src.start(0);
        } catch (err) {
          reject(err);
        }
      };
      try {
        var result = ctx.decodeAudioData(buffer.slice(0), onDecoded, fallback);
        if (result && typeof result.then === 'function') result.then(onDecoded).catch(fallback);
      } catch (err) {
        fallback();
      }
    });
  }

  function ttsError(response) {
    return response.text().then(function (body) {
      var message = '';
      try {
        var data = JSON.parse(body);
        if (data) {
          if (typeof data.detail === 'string') message = data.detail;
          else if (data.detail && data.detail.message) message = data.detail.message;
          else if (data.message) message = data.message;
        }
      } catch (e) { message = body; }
      return new Error(String(message || ('TTS ' + response.status)).slice(0, 300));
    });
  }

  function speakTts(text) {
    var payload = {
      text: String(text || '').slice(0, 600),
      lang: state.lang,
      speed: 1.12
    };
    if (state.voice) payload.voice = state.voice;
    /* Unique t=... on every phrase: no browser/CDN may replay an old MP3. */
    return fetch(API + '/api/voice/tts?t=' + Date.now(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Device-Id': state.deviceId },
      body: JSON.stringify(payload),
      cache: 'no-store',
      credentials: 'omit'
    }).then(function (response) {
      if (!response.ok) return ttsError(response).then(function (error) { throw error; });
      return response.arrayBuffer();
    }).then(function (buffer) {
      setTalkState('Говорю…', 'speak');
      return playBuffer(buffer);
    });
  }

  function speak(text) {
    if (!text) return Promise.resolve();
    state.speaking = true;
    stopListening();
    setTalkState('Генерирую живой голос…', 'speak');
    return speakTts(text).catch(function (err) {
      /* Never fall back to the browser robot: show the server error instead. */
      setTalkState('Голос недоступен: ' + (err && err.message ? err.message : 'ошибка сервера'));
      state.speaking = false;
      return Promise.reject(err);
    }).then(function () {
      state.speaking = false;
    }, function () {
      state.speaking = false;
    });
  }

  /* ---------------- recognition ---------------- */

  function speechRecognitionClass() {
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function startListening() {
    if (!state.talking || state.speaking || state.busy) return;
    var SR = speechRecognitionClass();
    if (!SR) {
      setTalkState('Микрофон недоступен — напишите текстом');
      if ($('#typeInput')) $('#typeInput').focus();
      return;
    }
    if (!state.rec) {
      state.rec = new SR();
      state.rec.continuous = true;
      state.rec.interimResults = true;
      state.rec.maxAlternatives = 1;
      state.rec.onresult = onRecResult;
      state.rec.onerror = onRecError;
      state.rec.onend = onRecEnd;
    }
    state.rec.lang = state.lang === 'en' ? 'en-US' : 'ru-RU';
    if (state.listening) return;
    try {
      state.rec.start();
      state.listening = true;
      setTalkState('Слушаю вас…', 'rec');
    } catch (err) {
      state.listening = true; // InvalidStateError: already running
    }
  }

  function stopListening() {
    if (state.rec && state.listening) {
      try { state.rec.stop(); } catch (e) { /* ignore */ }
    }
    state.listening = false;
  }

  function onRecResult(event) {
    if (!state.talking || state.speaking) return;
    var interim = '';
    for (var i = event.resultIndex; i < event.results.length; i += 1) {
      var result = event.results[i];
      var phrase = (result[0] && result[0].transcript ? result[0].transcript : '').trim();
      if (!phrase) continue;
      if (result.isFinal) sendPhrase(phrase);
      else interim += phrase + ' ';
    }
    if (interim.trim()) setTalkState('«' + interim.trim() + '»', 'rec');
  }

  function onRecError(event) {
    var code = event && event.error ? event.error : '';
    if (code === 'not-allowed' || code === 'service-not-allowed') {
      state.listening = false;
      setTalkState('Микрофон запрещён — напишите текстом');
      if ($('#typeInput')) $('#typeInput').focus();
      return;
    }
    if (code === 'audio-capture') {
      state.listening = false;
      setTalkState('Микрофон занят — напишите текстом');
    }
  }

  function onRecEnd() {
    state.listening = false;
    if (!state.talking || state.speaking || state.busy) return;
    setTimeout(function () {
      if (state.talking && !state.speaking && !state.busy && !state.listening) startListening();
    }, 400);
  }

  /* ---------------- transcript ---------------- */

  function appendBubble(role, text) {
    var box = $('#subtitles');
    if (!box || !text) return;
    var bubble = document.createElement('div');
    bubble.className = 'bubble ' + (role === 'assistant' ? 'assistant' : role === 'user' ? 'user' : 'system');
    bubble.textContent = text;
    box.appendChild(bubble);
    while (box.children.length > 60) box.removeChild(box.firstChild);
    box.scrollTop = box.scrollHeight;
  }

  function appendSystem(text) {
    var box = $('#subtitles');
    if (!box) return;
    appendBubble('system', text);
  }

  function sendPhrase(text) {
    var phrase = String(text == null ? '' : text).trim();
    if (!phrase || !state.talking || state.busy) return Promise.resolve(false);
    state.busy = true;
    stopListening();
    appendBubble('user', phrase);
    setTalkState('Думаю…');
    return request('/api/phone/transcript', {
      method: 'POST',
      body: { number: state.number, text: phrase, lang: state.lang }
    }).then(function (data) {
      if (typeof data.seq === 'number') state.seqSeen = data.seq;
      appendBubble('assistant', data.reply || '');
      return speak(data.reply || '');
    }).catch(function (error) {
      appendSystem(error && error.message ? error.message : 'Сбой связи с сервером');
    }).then(function () {
      state.busy = false;
      if (state.talking) startListening();
      return true;
    });
  }

  /* ---------------- call flow ---------------- */

  function wakeLock() {
    if (!('wakeLock' in navigator) || !navigator.wakeLock) return;
    try {
      navigator.wakeLock.request('screen').then(function (lock) {
        state.wakeLock = lock;
      }).catch(function () { /* not allowed */ });
    } catch (e) { /* ignore */ }
  }

  function releaseWakeLock() {
    if (state.wakeLock) {
      try { state.wakeLock.release(); } catch (e) { /* ignore */ }
      state.wakeLock = null;
    }
  }

  function showRing(slot) {
    state.ringing = true;
    var langEn = state.lang === 'en';
    var number = pretty(slot && slot.number ? slot.number : state.number);
    if ($('#ringNumber')) $('#ringNumber').textContent = number;
    if ($('#ringSub')) $('#ringSub').textContent = langEn ? 'AI agent on the line' : 'ИИ-агент на линии';
    if ($('#ringTip')) {
      $('#ringTip').textContent = langEn
        ? 'Answer to talk on speaker — the agent speaks first'
        : 'Ответьте, чтобы слушать и говорить по громкой связи';
    }
    showScreen('ring');
    if (state.ctx && state.ctx.state === 'suspended') state.ctx.resume().catch(function () {});
    startRing();
    wakeLock();
  }

  function dismissRing() {
    stopRing();
    state.ringing = false;
    releaseWakeLock();
    showScreen('idle');
  }

  function enable() {
    if (state.enabled) return;
    var number = normalizeNumber($('#phoneNumber').value);
    if (!number) {
      hint('Введите номер в формате +7 924 162-83-05 или откройте QR-код заново.', 'error');
      $('#phoneNumber').focus();
      return;
    }
    var button = $('#enableBtn');
    button.disabled = true;
    button.textContent = 'Включаем…';
    state.number = number;
    state.deviceId = state.deviceId || deviceId();

    unlockAudio().catch(function () {
      hint('Звук не включился — нажмите кнопку ещё раз.', 'error');
    }).then(function () {
      return requestMic();
    }).then(function (micOk) {
      state.enabled = true;
      $('#phoneNumber').value = pretty(number);
      $('#phoneNumber').readOnly = true;
      button.textContent = '✓ Приём включён';
      button.disabled = true;
      if (micOk) {
        hint('Звук и микрофон включены. Ждём звонок — отвечать можно одной кнопкой.', 'ok');
      } else {
        hint('Звук включён, микрофон не разрешён — отвечать можно текстом.', '');
      }
      startPolling();
      pollOnce();
      wakeLock();
    }).catch(function (error) {
      button.disabled = false;
      button.textContent = 'Включить приём звонков';
      hint('Не удалось включить приём: ' + (error && error.message ? error.message : 'ошибка'), 'error');
    });
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(pollOnce, 1300);
  }

  function pollOnce() {
    if (!state.enabled || state.polling || !state.number) return;
    state.polling = true;
    request('/api/phone/poll?number=' + encodeURIComponent(state.number))
      .then(function (slot) {
        state.offline = 0;
        onSlot(slot);
      })
      .catch(function () {
        state.offline += 1;
        if (state.offline === 3 && !state.ringing && !state.talking) {
          hint('Нет связи с сервером — пробуем снова…', 'error');
        }
      })
      .then(function () { state.polling = false; });
  }

  function onSlot(slot) {
    if (!slot || !slot.status) return;
    if (slot.status === 'ringing') {
      if (slot.ring_id !== state.ringId) {
        state.ringId = slot.ring_id;
        state.lang = String(slot.lang || 'ru').toLowerCase().indexOf('en') === 0 ? 'en' : 'ru';
        state.voice = slot.voice || '';
        state.opening = slot.opening || '';
        state.callId = slot.call_id || null;
        showRing(slot);
      }
      return;
    }
    if (slot.status === 'idle') {
      if (state.ringing) {
        dismissRing();
        hint('Вызов отменён оператором. Ждём следующий звонок.', '');
      } else if (state.talking) {
        endTalk('Звонок завершён оператором.');
      }
    }
  }

  function decline() {
    stopRing();
    state.ringing = false;
    state.ringId = state.ringId || 0;
    releaseWakeLock();
    request('/api/phone/hangup', { method: 'POST', body: { number: state.number } })
      .catch(function () { /* the poll will settle the state */ })
      .then(function () {
        showScreen('idle');
        hint('Вызов сброшен. Приём включён — ждём следующий звонок.', '');
      });
  }

  function answer() {
    var button = $('#answerBtn');
    if (button) button.disabled = true;
    stopRing();
    if (state.ctx && state.ctx.state === 'suspended') state.ctx.resume().catch(function () {});
    request('/api/phone/answer', { method: 'POST', body: { number: state.number } })
      .then(function (slot) {
        state.ringing = false;
        state.talking = true;
        state.seqSeen = slot.seq || 0;
        if (slot.lang) state.lang = String(slot.lang).toLowerCase().indexOf('en') === 0 ? 'en' : 'ru';
        if (slot.voice) state.voice = slot.voice;
        var opening = slot.opening || state.opening;
        $('#subtitles').innerHTML = '';
        $('#talkNumber').textContent = pretty(state.number);
        showScreen('talk');
        startTimer();
        if (opening) appendBubble('assistant', opening);
        setTalkState('Говорю…', 'speak');
        speak(opening).then(function () {
          if (state.talking) startListening();
        });
      })
      .catch(function (error) {
        if (button) button.disabled = false;
        dismissRing();
        hint('Не удалось ответить: ' + (error && error.message ? error.message : 'ошибка'), 'error');
        pollOnce();
      });
  }

  function startTimer() {
    stopTimer();
    state.timerStart = Date.now();
    updateTimer();
    state.timerId = setInterval(updateTimer, 1000);
  }

  function updateTimer() {
    var elapsed = Math.max(0, Math.floor((Date.now() - state.timerStart) / 1000));
    var mm = String(Math.floor(elapsed / 60)).padStart(2, '0');
    var ss = String(elapsed % 60).padStart(2, '0');
    if ($('#talkTimer')) $('#talkTimer').textContent = mm + ':' + ss;
  }

  function stopTimer() {
    if (state.timerId) {
      clearInterval(state.timerId);
      state.timerId = null;
    }
  }

  function endTalk(reason) {
    state.talking = false;
    state.busy = false;
    stopListening();
    stopSpeech();
    stopTimer();
    releaseWakeLock();
    showScreen('idle');
    if (reason) hint(reason, '');
  }

  function hangup() {
    if (state.hangupBusy) return;
    state.hangupBusy = true;
    state.talking = false;
    stopListening();
    stopSpeech();
    stopTimer();
    request('/api/phone/hangup', { method: 'POST', body: { number: state.number } })
      .catch(function () { /* the poll will settle the state */ })
      .then(function () {
        state.hangupBusy = false;
        releaseWakeLock();
        showScreen('idle');
        hint('Разговор завершён. Приём включён — ждём следующий звонок.', 'ok');
      });
  }

  /* ---------------- init ---------------- */

  function prefill() {
    var params = new URLSearchParams(location.search);
    var raw = params.get('num') || params.get('number') || params.get('phone') || '';
    var number = normalizeNumber(raw);
    if (number) {
      state.number = number;
      if ($('#phoneNumber')) $('#phoneNumber').value = pretty(number);
    }
    var lang = (params.get('lang') || '').toLowerCase();
    if (lang.indexOf('en') === 0) state.lang = 'en';
  }

  function bind() {
    state.deviceId = deviceId();
    if ($('#enableBtn')) $('#enableBtn').addEventListener('click', enable);
    if ($('#answerBtn')) $('#answerBtn').addEventListener('click', answer);
    if ($('#declineBtn')) $('#declineBtn').addEventListener('click', decline);
    if ($('#hangupBtn')) $('#hangupBtn').addEventListener('click', hangup);
    if ($('#typeForm')) {
      $('#typeForm').addEventListener('submit', function (event) {
        event.preventDefault();
        var input = $('#typeInput');
        if (!input) return;
        var text = input.value.trim();
        input.value = '';
        if (text) sendPhrase(text);
      });
    }
    if ($('#phoneNumber')) {
      $('#phoneNumber').addEventListener('keydown', function (event) {
        if (event.key === 'Enter') {
          event.preventDefault();
          enable();
        }
      });
    }
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState !== 'visible') return;
      if (state.ctx && state.ctx.state === 'suspended') state.ctx.resume().catch(function () {});
      if (state.enabled) pollOnce();
    });
    window.addEventListener('pagehide', function () {
      stopRing();
      stopSpeech();
      if (state.number && state.enabled) {
        try {
          var payload = JSON.stringify({ number: state.number });
          if (navigator.sendBeacon) {
            navigator.sendBeacon(API + '/api/phone/hangup', new Blob([payload], { type: 'application/json' }));
          }
        } catch (e) { /* ignore */ }
      }
    });
  }

  function boot() {
    bind();
    prefill();
    showScreen('idle');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
