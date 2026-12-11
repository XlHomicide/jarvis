// JARVIS icon set – one consistent line-icon style (24×24 grid, 1.7 stroke, round caps) used by the mobile navigation and available to every page.
// Plain SVG strings, no emoji, no external font. `icon(name)` returns an SVG element; `has(name)` tells if a custom icon exists.
const P = {
  city: '<path d="M3 21h18"/><path d="M5 21V9l5-3v15"/><path d="M10 21V4l5 3v14"/><path d="M15 21v-9l4 2v7"/><path d="M7.5 12h.01M7.5 15h.01M12.5 9h.01M12.5 12h.01M12.5 15h.01"/>',
  hub: '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="4" r="1.6"/><circle cx="20" cy="12" r="1.6"/><circle cx="12" cy="20" r="1.6"/><circle cx="4" cy="12" r="1.6"/><path d="M12 9V5.6M15 12h3.4M12 15v3.4M9 12H5.6"/>',
  assistant: '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H11l-4.5 4v-4H6.5A2.5 2.5 0 0 1 4 13.5z"/><path d="M8.5 9.5h7M8.5 12.5h4"/>',
  operations: '<path d="M3 12h4l2-6 4 12 2-6h6"/><circle cx="12" cy="12" r="10" opacity=".35"/>',
  remote: '<rect x="3" y="4" width="14" height="10" rx="1.5"/><path d="M7 18h6M10 14v4"/><rect x="16.5" y="9" width="4.5" height="9" rx="1.2"/><path d="M18.7 16.2h.01"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
};
export const has = (n) => n in P;
export function icon(name, size = 22) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", size); s.setAttribute("height", size); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "1.7"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true"); s.setAttribute("class", `ji ji-${name}`);
  s.innerHTML = P[name] || P.more; return s;
}
