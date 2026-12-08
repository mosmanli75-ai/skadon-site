// SVG backdrop filters are supported in Chromium. Other engines keep the CSS material.
if (/(?:Chrome|Edg|OPR)\//.test(navigator.userAgent) &&
    CSS.supports('backdrop-filter', 'url("#refraction")')) {
  document.documentElement.dataset.glassRefraction = '';
}
