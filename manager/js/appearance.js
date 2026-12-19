// Apply the small set of visual preferences before the first paint. No document
// content or account state is persisted here. The main bundle handles live changes.
(() => {
  window.saveUmemAppearance = (key, value) => {
    try { localStorage.setItem(key, value); } catch {}
    window.umemDesktop?.saveAppearance?.(key, value)?.catch(() => {});
  };
  const uiLanguage = choice => {
    if (choice === 'auto') return /^zh(?:-|$)/i.test(navigator.language) ? 'zh-CN' : 'en';
    return choice === 'en' ? 'en' : 'zh-CN';
  };
  window.umemLanguage = uiLanguage;
  try {
    const value = key => localStorage.getItem('umem-ui-' + key);
    document.documentElement.lang = uiLanguage(value('language'));
    const tone = value('tone');
    const prefs = document.documentElement.dataset;
    if (tone === 'light' || tone === 'dark') prefs.tone = tone;
    if (value('density') === 'dense') prefs.density = 'dense';
    if (value('rail') === 'small') prefs.rail = 'small';
    if (value('reduce') === '1') prefs.calm = 'yes';
  } catch { /* Storage may be disabled. CSS follows the OS by default. */ }
})();
