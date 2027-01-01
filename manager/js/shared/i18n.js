// Only application-owned labels are translated. Values (including file paths,
// model names and Markdown) never become translation keys or patterns.
export function dictionary(messages, language) {
  const column = language === 'en' ? 1 : 0;
  return (key, ...args) => {
    const pattern = Object.hasOwn(messages, key) && messages[key][column];
    if (typeof pattern !== 'string') throw new Error('Unknown message ' + key);
    return pattern.replace(/\{(\d+)\}/g, (_, i) => valueOf(args[i], language));
  };
}

export function valueOf(value, language) {
  return typeof value === 'function' ? value(language) : value;
}

// Views can bind labels to text nodes or attributes. Changing languages then
// touches only those bindings, so inputs, focus and open disclosures survive.
export function labels(messages) {
  const zh = dictionary(messages, 'zh-CN');
  const en = dictionary(messages, 'en');
  return (key, ...args) => language => (language === 'en' ? en : zh)(key, ...args);
}
