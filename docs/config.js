/* AI.Voice runtime API base — GitHub Pages build.
 *
 * On GitHub Pages the frontend is static; the API comes from the
 * local desktop server OR a configured backend URL.
 *
 * Default: desktop `http://127.0.0.1:8000` (local server via AI.Voice.exe).
 * Override via localStorage `dv_api_base` (e.g. `https://aivoice-api.onrender.com`).
 */
(function () {
  var stored = '';
  try { stored = localStorage.getItem('dv_api_base') || ''; } catch (e) { /* private mode */ }
  var configured = window.AIVOICE_API || window.VOICEAI_API || window.DVOICE_API || stored || 'http://127.0.0.1:8000';
  window.AIVOICE_API = configured.replace(/\/$/, '');
  window.VOICEAI_API = window.AIVOICE_API;
  window.DVOICE_API = window.AIVOICE_API;
})();