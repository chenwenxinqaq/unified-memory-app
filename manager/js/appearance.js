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
  window.umemTheme = choice => choice === 'bento' ? 'bento' : 'classic';
  try {
    const value = key => localStorage.getItem('umem-ui-' + key);
    document.documentElement.lang = uiLanguage(value('language'));
    const tone = value('tone');
    const prefs = document.documentElement.dataset;
    prefs.theme = window.umemTheme(value('theme'));
    if (tone === 'light' || tone === 'dark') prefs.tone = tone;
    if (value('density') === 'dense') prefs.density = 'dense';
    if (value('rail') === 'small') prefs.rail = 'small';
    if (value('reduce') === '1') prefs.calm = 'yes';
  } catch { /* Storage may be disabled. CSS follows the OS by default. */ }

  // Resolve the incoming document's @view-transition before pagereveal, even
  // when the deferred app bundle is still loading. No layout measurement.
  if ('onpagereveal' in window && window.navigation?.activation?.from) {
    document.head.addEventListener('load', ({target}) => {
      if (target.rel === 'stylesheet') void getComputedStyle(document.documentElement).viewTransitionName;
    }, true);
  }
})();
