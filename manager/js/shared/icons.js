const one = (selector, area = document) => area.querySelector(selector);
const all = (selector, area = document) => Array.from(area.querySelectorAll(selector));
const node = (tag, cls, text) => {
  const result = document.createElement(tag);
  if (cls) result.className = cls;
  if (text !== undefined) result.textContent = text;
  return result;
};
const paths = {
  library:'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17v-1a3 3 0 0 1 3-3h11',
  sidebar:'M3 4h18v16H3zM9 4v16',
  close:'m6 6 12 12M6 18 18 6', menu:'M4 6h16M4 12h16M4 18h16',
  theme:'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z',
  sun:'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5',
  preferences:'M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0',
  more:'M5 12h.1M12 12h.1M19 12h.1',
  attention:'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4',
  hits:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 12h.1',
  activity:'M3 12h4l3-8 4 16 3-8h4', quotas:'M4 19h16M7 15v-4M12 15V6M17 15v-7',
  index:'M5 3h10l4 4v14H5zM14 3v5h5M9 12h6m-6 4h5',
  vault:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v3',
  l0_review:'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10zM12 8v4M12 16h.01',
  return:'M20 12H4m6-7-7 7 7 7',
  collection:'m3 7 9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5',
  review:'M5 4h14v16H5zM9 9h6M9 13l2 2 4-4',
  calendar:'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18',
  cloud:'M7 18h10a5 5 0 1 0-1-10A6 6 0 0 0 4.5 10 4.3 4.3 0 0 0 7 18Z',
  clients:'M12 16v5M7 8h10v3a5 5 0 0 1-10 0zM9 3v5m6-5v5',
  skills:'M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z',
  tag:'M3 4h9l9 9-8 8-10-10zM7 8h.2',
  send:'M3 11 21 3l-7 18-3-7zM11 14 21 3',
  auto:'M3 4h18v13H3zM8 21h8m-4 0v-4',
  book:'M12 6c-3-2-6-2-10-1v14c4-1 7-1 10 1 3-2 6-2 10-1V5c-4-1-7-1-10 1Zm0 0v14',
  split:'M3 4h18v16H3ZM12 4v16',
  toc:'M4 6h.2M4 12h.2M4 18h.2M9 6h11M9 12h11M9 18h11',
  check:'m4 12 5 5L20 6', arrow:'m9 6 6 6-6 6', down:'M6 9l6 6 6-6',
  sliders:'M3 7h5m4 0h9M3 17h10m4 0h4M12 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0m5 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0m-2 6 5 5',
  star:'M12 3q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9ZM19 3v4M17 5h4',
  history:'M4 5v5h5M4 10a8.4 8.4 0 1 1 1 7M12 7v5l3 2',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  source:'M5 4h14v11H9l-4 4zM9 8h6m-6 3h4',
  screen:'M3 5h18v12H3zM8 21h8m-4-4v4',
  target:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  link:'m10 14 4-4m-6 1-2 2a4 4 0 1 0 5 5l2-2M11 8l2-2a4 4 0 1 1 5 5l-2 2',
  copy:'M9 8h11v13H9zM5 16H4V3h11v2',
  code:'m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
  upload:'M12 16V4m-6 6 6-6 6 6M4 15v5h16v-5',
  plus:'M12 4v16M4 12h16',
  shield:'m12 3 8 3v5c0 5-4 9-8 10-4-1-8-5-8-10V6zM9 12l2 2 4-4',
  bolt:'M13 2 4 14h7l-1 8 10-12h-8Z',
  zoom:'M9 4H4v5m11-5h5v5m0 6v5h-5M4 15v5h5',
  edit:'M16 4l4 4M4 20l5-1L21 6l-3-3L5 15z',
  file:'M5 3h9l5 5v13H5zM14 3v5h5M9 12h6m-6 4h5',
  grid:'M4 4h6v6H4zM14 4h6v6h-6zM14 14h6v6h-6zM4 14h6v6H4z',
  cube:'m3 7 9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10',
  pulse:'M2 12h5l3-8 4 16 3-8h5',
  tools:'M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0',
  sync:'M20 5v5h-5M4 19v-5h5M20 10A8 8 0 0 0 5 8m-1 6a8 8 0 0 0 15 2',
  branch:'M8 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m12 0a2 2 0 1 1-4 0 2 2 0 1 1 4 0M8 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0M6 8v8M18 8c0 6-9 2-12 7',
  folder:'M3 5h7l2 3h9v12H3z',
};
const glyph = (name, size=16) => {
  const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const path=document.createElementNS(icon.namespaceURI,'path');
  for (const [attr,value] of Object.entries({class:'glyph g-'+name,width:size,height:size,viewBox:'0 0 24 24',
      fill:'none',stroke:'currentColor','stroke-width':1.75,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'}))
    icon.setAttribute(attr,value);
  if (!Object.hasOwn(paths,name)) throw Error('Unknown icon ' + name);
  path.setAttribute('d',paths[name]);
  if (name === 'more') path.setAttribute('stroke-width',4);
  icon.append(path);return icon;
};
const addIcon = (target, name, size=16) => {
  if (target&&!one('svg',target)) target.prepend(glyph(name,size));
};
const mark = [
  ['M2.1 21.7 16.2 29a4 4 0 0 0 3.6 0l14.1-7.3v3.9a2 2 0 0 1-1.1 1.8l-13 6.7a4 4 0 0 1-3.6 0l-13-6.7a2 2 0 0 1-1.1-1.8Z', '#768cef'],
  ['M2.1 14.3 16.2 21.6a4 4 0 0 0 3.6 0l14.1-7.3v3.9a2 2 0 0 1-1.1 1.8l-13 6.7a4 4 0 0 1-3.6 0l-13-6.7a2 2 0 0 1-1.1-1.8Z', '#a8bafb'],
  ['M16.2 1.9a4 4 0 0 1 3.6 0l13 6.7c1.5.8 1.5 2.7 0 3.5l-13 6.7a4 4 0 0 1-3.6 0l-13-6.7c-1.5-.8-1.5-2.7 0-3.5Z', '#f1f4ff'],
  ['M17.9 1.46a4 4 0 0 1 1.9.44l13 6.7c1.5.8 1.5 2.7 0 3.5l-13 6.7a4 4 0 0 1-1.9.43Z', '#cdd8ff'],
];
export function symbol() {
  const ns = 'http://www.w3.org/2000/svg';
  const logo = document.createElementNS(ns,'svg');
  for (const [key, value] of Object.entries({class:'symbol', width:34, height:34, viewBox:'0 0 36 36', 'aria-hidden':'true'}))
    logo.setAttribute(key, value);
  for (const [d,fill] of mark) {
    const path = document.createElementNS(ns,'path');
    path.setAttribute('d',d);
    path.setAttribute('fill',fill);
    logo.append(path);
  }
  return logo;
}

export { one, all, node, glyph, addIcon };

export const agentSymbols = {
  codex:'M4 7a4 4 0 0 1 4-4h8a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4Z M8 9l3 3-3 3m5 0h3',
  antigravity:'M3 18C9 17 9 5 12 5s3 12 9 13M9 14q3 4 6 0',
  claude:'M12 3v18M3 12h18M4 7l16 10M7 4l10 16M4 17 20 7M7 20 17 4',
  'claude-desktop':'M3 4h18v13H3zM8 21h8m-4-4v4m0-14v7m-3-5 6 3m-6 0 6-3',
  deepseek:'M3 10q9 0 12 4 2-7 7-7l-2 5 2 3h-4C11 24 4 16 3 10ZM8 13h.5',
  cursor:'m12 2 9 5-9 15L3 17V7zM3 7h18m-18 0 9 7v8',
  gemini:'M12 2c0 5 5 10 10 10-5 0-10 5-10 10 0-5-5-10-10-10C7 12 12 7 12 2Z',
  workbuddy:'M2 6l5 13 5-9 5 9 5-13M9 5h6',
};
