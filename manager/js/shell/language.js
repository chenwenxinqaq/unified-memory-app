// Views bind their own labels. Changing language never inspects document text.
const html = document.documentElement;
const key = 'umem-ui-language';
const buttons = Array.from(document.querySelectorAll('[data-language-choice]'));
let choice;

function setLanguage(value) {
  choice = buttons.some(b => b.dataset.languageChoice === value) ? value : 'zh-CN';
  html.lang = window.umemLanguage(choice);
  for (const button of buttons) {
    button.setAttribute('aria-pressed', String(button.dataset.languageChoice === choice));
  }
  document.dispatchEvent(new Event('umem:languagechange'));
}
let saved;
try { saved = localStorage.getItem(key); } catch { /* Use the local default. */ }
setLanguage(saved);
for (const button of buttons) {
  button.addEventListener('click', () => {
    setLanguage(button.dataset.languageChoice);
    window.saveUmemAppearance(key, choice);
  });
}
window.addEventListener('storage', event => {
  if (event.key === key || event.key === null) setLanguage(event.newValue);
});
window.addEventListener('languagechange', () => {
  if (choice === 'auto') setLanguage(choice);
});
