/* AI.Voice runtime API base.
 *
 * Empty string = same origin (backend serves this PWA, recommended).
 * For standalone Windows/Android builds that talk to a cloud backend, set
 * the HTTPS URL in client/config.js before building, or set localStorage.dv_api_base.
 */
(function () {
  var stored = '';
  try { stored = localStorage.getItem('dv_api_base') || ''; } catch (e) { /* private mode */ }
  var configured = window.AIVOICE_API || window.VOICEAI_API || window.DVOICE_API || stored || '';
  window.AIVOICE_API = configured.replace(/\/$/, '');
  window.VOICEAI_API = window.AIVOICE_API;
  window.DVOICE_API = window.AIVOICE_API;
})();
