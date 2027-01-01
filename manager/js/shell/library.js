// Native details and ordinary links also work without script.
(() => {
  const menus = () => document.querySelectorAll('details.library-pop');
  const dismissOutside = event => {
    for (const menu of menus()) {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    }
  };
  document.addEventListener('pointerdown', dismissOutside);
  document.addEventListener('focusin', dismissOutside);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing || event.defaultPrevented) return;
    const menu = document.querySelector('details.library-pop[open]');
    if (menu) {
      event.preventDefault();
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });
})();
