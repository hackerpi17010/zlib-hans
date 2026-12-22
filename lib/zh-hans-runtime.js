/* Z-Library 简体中文界面翻译（只处理本地外壳 DOM，不碰远端网页数据与业务逻辑） */
(() => {
  const dict = /*__ZLIB_HANS_DICT__*/{};
  const ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];
  const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA', 'CODE', 'PRE']);
  const hasOwn = Object.prototype.hasOwnProperty;

  const translateCore = (core) => (hasOwn.call(dict, core) ? dict[core] : null);

  function translateTextNode(node) {
    const raw = node.nodeValue;
    if (!raw) return;
    const match = raw.match(/^(\s*)([\s\S]*?)(\s*)$/);
    if (!match) return;
    const next = translateCore(match[2]);
    if (next !== null && next !== match[2]) node.nodeValue = match[1] + next + match[3];
  }

  function hasSkippedAncestor(node) {
    let el = node.parentElement;
    while (el) {
      if (SKIP_TAGS.has(el.tagName) || el.isContentEditable) return true;
      el = el.parentElement;
    }
    return false;
  }

  function translateAttribute(el, attr) {
    if (!el || el.nodeType !== 1 || !el.hasAttribute(attr)) return;
    const raw = el.getAttribute(attr);
    if (!raw) return;
    const core = raw.trim();
    const next = translateCore(core);
    if (next !== null && next !== core) el.setAttribute(attr, raw.replace(core, next));
  }

  function translateTree(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      if (!hasSkippedAncestor(root)) translateTextNode(root);
      return;
    }
    if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
    if (root.nodeType === 1) {
      if (SKIP_TAGS.has(root.tagName) || root.isContentEditable) return;
      for (const attr of ATTRS) translateAttribute(root, attr);
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      if (!hasSkippedAncestor(node)) translateTextNode(node);
    }
  }

  function start() {
    if (!document.documentElement) return;
    translateTree(document.body || document.documentElement);
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        if (mutation.type === 'characterData') {
          if (!hasSkippedAncestor(mutation.target)) translateTextNode(mutation.target);
        } else if (mutation.type === 'attributes') {
          translateAttribute(mutation.target, mutation.attributeName);
        } else {
          for (const node of mutation.addedNodes) translateTree(node);
        }
      }
    });
    observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ATTRS,
    });
    translateTree(document.body || document.documentElement);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();
