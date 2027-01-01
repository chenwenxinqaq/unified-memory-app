import { mount } from '../shared/page.js';
import { setupMarkdown } from '../shared/markdown.js';
import { render } from './view.js';

mount(render, (root, data, context) => {
  setupMarkdown(root, context);
  const menu = root.querySelector('.doc-toc-links');
  if (!menu) return;
  const {signal} = context;
  const wide = matchMedia('(min-width:1110px)');
  const jump = root.querySelector('.toc-jump');
  const links = [...menu.querySelectorAll('a')];
  const headings = links.map(a => document.getElementById(a.hash.slice(1)));
  let frame, current;
  function position() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      if (signal.aborted) return;
      const index = headings.findLastIndex(h => h && h.getBoundingClientRect().top <= 130);
      const next = links[Math.max(0,index)];
      if (current !== next) {
        current?.removeAttribute('aria-current');
        current = next;
        current.setAttribute('aria-current','location');
      }
      if (!wide.matches || menu.hidden) return;
      const box = menu.getBoundingClientRect();
      const rect = current.getBoundingClientRect();
      if (rect.top < box.top || rect.bottom > box.bottom) menu.scrollTop += rect.top - box.top - 38;
    });
  }
  function sizeMenu() {
    if (wide.matches === menu.hidden) jump.click();
    position();
  }
  jump.addEventListener('click', position);
  wide.addEventListener('change', sizeMenu, {signal});
  window.addEventListener('scroll', position, {passive:true, signal});
  window.addEventListener('resize', position, {passive:true, signal});
  sizeMenu();
});
