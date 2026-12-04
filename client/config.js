/* AI.Voice — client API configuration (single source for web/desktop/mobile).
 *
 * Empty string = same origin (backend serves this PWA).
 * For a cloud backend set the HTTPS URL, e.g. https://voiceai-api.onrender.com
 */
window.VOICEAI_API = window.VOICEAI_API || "";
window.DVOICE_API = window.DVOICE_API || window.VOICEAI_API;
