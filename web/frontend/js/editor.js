// A small, dependency-free code editor: a transparent <textarea> over a syntax-highlighted <pre>, with line numbers,
// auto-indent, Tab/Shift+Tab, comment toggle, find/replace and go-to-line. Edits go through execCommand("insertText")
// so the browser's own undo/redo (Ctrl+Z / Ctrl+Shift+Z) keeps working.
import { h } from "./ui.js";

const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
const KW = {
  py: "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case self",
  js: "await break case catch class const continue debugger default delete do else export extends false finally for function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while with yield async",
  sh: "if then else elif fi for while until do done case esac function in return local export readonly declare echo exit set unset source",
  cs: "abstract as base bool break byte case catch char class const continue decimal default delegate do double else enum event explicit extern false finally fixed float for foreach goto if implicit in int interface internal is lock long namespace new null object operator out override params private protected public readonly ref return sbyte sealed short sizeof static string struct switch this throw true try typeof uint ulong unchecked unsafe ushort using var virtual void volatile while async await",
  c: "auto break case char const continue default do double else enum extern float for goto if int long register return short signed sizeof static struct switch typedef union unsigned void volatile while include define bool true false class public private protected namespace template typename new delete nullptr",
  go: "break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var true false nil",
  rs: "as break const continue crate else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while async await dyn",
  sql: "select from where insert into values update set delete create table drop alter add join left right inner outer on group by order having limit offset as and or not null is in like primary key index",
};
const LANG = { py: "py", pyw: "py", js: "js", mjs: "js", cjs: "js", ts: "js", tsx: "js", jsx: "js", json: "json", sh: "sh", bash: "sh", zsh: "sh",
  cs: "cs", c: "c", h: "c", cpp: "c", hpp: "c", cc: "c", java: "c", go: "go", rs: "rs", sql: "sql", md: "md", css: "css", html: "html", xml: "html",
  yml: "yaml", yaml: "yaml", toml: "yaml", ini: "yaml", conf: "yaml", cfg: "yaml" };
const COMMENT = { py: "#", sh: "#", yaml: "#", js: "//", cs: "//", c: "//", go: "//", rs: "//", sql: "--", css: null, html: null, md: null, json: null };
export const langOf = (name) => LANG[(name.split(".").pop() || "").toLowerCase()] || (/^(Makefile|Dockerfile)$/.test(name) ? "sh" : "text");

function highlighter(lang) {
  if (lang === "text" || lang === "md") return (s) => esc(s);
  const kw = KW[lang] ? new RegExp(`^(?:${KW[lang].split(" ").join("|")})$`, lang === "sql" ? "i" : "") : null;
  const c = COMMENT[lang];
  const parts = [];
  if (lang === "html") parts.push("(?<com><!--[\\s\\S]*?-->)", "(?<tag></?[\\w-]+|/?>)");
  if (lang === "css") parts.push("(?<com>/\\*[\\s\\S]*?\\*/)");
  if (["js", "cs", "c", "go", "rs"].includes(lang)) parts.push("(?<com>/\\*[\\s\\S]*?\\*/|//[^\\n]*)");
  else if (c) parts.push(`(?<com>${c.replace(/[/]/g, "\\/")}[^\\n]*)`);
  if (lang === "py") parts.push(`(?<str>"""[\\s\\S]*?"""|'''[\\s\\S]*?''')`);
  parts.push("(?<str>\"(?:[^\"\\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\\n]|\\\\.)*'" + (lang === "js" || lang === "go" ? "|`(?:[^`\\\\]|\\\\.)*`" : "") + ")");
  parts.push("(?<num>\\b\\d[\\d_]*(?:\\.\\d+)?(?:e[+-]?\\d+)?\\b|\\b0x[\\da-f]+\\b)", "(?<word>[A-Za-z_$][\\w$]*)");
  if (lang === "py") parts.push("(?<dec>@[\\w.]+)");
  const re = new RegExp(parts.join("|"), "gi");
  return (src) => {
    let out = "", last = 0, m;
    re.lastIndex = 0;
    while ((m = re.exec(src))) {
      out += esc(src.slice(last, m.index));
      const g = m.groups, t = m[0];
      if (g.com) out += `<span class="t-com">${esc(t)}</span>`;
      else if (g.str) out += `<span class="t-str">${esc(t)}</span>`;
      else if (g.num) out += `<span class="t-num">${t}</span>`;
      else if (g.tag) out += `<span class="t-kw">${esc(t)}</span>`;
      else if (g.dec) out += `<span class="t-fn">${esc(t)}</span>`;
      else if (g.word) out += kw && kw.test(t) ? `<span class="t-kw">${t}</span>` : src[re.lastIndex] === "(" ? `<span class="t-fn">${t}</span>` : t;
      else out += esc(t);
      last = re.lastIndex;
    }
    return out + esc(src.slice(last));
  };
}

export function createEditor({ value = "", name = "untitled.txt", readOnly = false, onChange, onSave, onCursor } = {}) {
  const lang = langOf(name), hl = highlighter(lang), indentUnit = ["go", "c"].includes(lang) && /\t/.test(value) ? "\t" : (lang === "js" || lang === "json" || lang === "yaml" || lang === "html" || lang === "css") && /\n  \S/.test(value) && !/\n    \S/.test(value) ? "  " : "    ";
  const gutter = h("div", { class: "ed-gutter" }), pre = h("pre", { class: "ed-hl", "aria-hidden": "true" }), code = h("code");
  pre.append(code);
  const ta = h("textarea", { class: "ed-ta", spellcheck: false, autocapitalize: "off", autocomplete: "off", wrap: "off", readOnly });
  ta.value = value;
  const findInput = h("input", { class: "input", placeholder: "Find" }), replInput = h("input", { class: "input", placeholder: "Replace" }), findInfo = h("span", { class: "muted" });
  const findBar = h("div", { class: "ed-find", hidden: true }, findInput, h("button", { class: "btn sm", onclick: () => find(1) }, "Next"), h("button", { class: "btn sm", onclick: () => find(-1) }, "Prev"),
    readOnly ? null : replInput, readOnly ? null : h("button", { class: "btn sm", onclick: () => replace(false) }, "Replace"), readOnly ? null : h("button", { class: "btn sm", onclick: () => replace(true) }, "All"),
    findInfo, h("button", { class: "btn sm", onclick: () => { findBar.hidden = true; ta.focus(); } }, "✕"));
  const root = h("div", { class: "ed" }, findBar, h("div", { class: "ed-body" }, gutter, h("div", { class: "ed-scroll" }, pre, ta)));
  const big = () => ta.value.length > 300_000;
  let raf = 0, lines = -1;
  function paint() {
    raf = 0;
    const v = ta.value;
    code.innerHTML = (big() ? esc(v) : hl(v)) + "\n";
    const n = v.split("\n").length;
    if (n !== lines) { lines = n; gutter.textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n") + "\n"; }
    sync();
  }
  const schedule = () => { if (!raf) raf = requestAnimationFrame(paint); };
  function sync() { pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft; gutter.scrollTop = ta.scrollTop; }
  function cursor() {
    const before = ta.value.slice(0, ta.selectionStart);
    const line = before.split("\n").length, col = ta.selectionStart - before.lastIndexOf("\n");
    onCursor?.({ line, col, selected: ta.selectionEnd - ta.selectionStart, lines: lines, lang });
  }
  const insert = (text) => { if (!document.execCommand("insertText", false, text)) ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, "end"); };
  function lineRange() {
    const v = ta.value, s = v.lastIndexOf("\n", ta.selectionStart - 1) + 1;
    let e = v.indexOf("\n", ta.selectionEnd - (ta.selectionEnd > ta.selectionStart && v[ta.selectionEnd - 1] === "\n" ? 1 : 0));
    if (e === -1) e = v.length;
    return [s, e];
  }
  function mapLines(fn) {
    const [s, e] = lineRange();
    const block = ta.value.slice(s, e), out = block.split("\n").map(fn).join("\n");
    ta.setSelectionRange(s, e); insert(out); ta.setSelectionRange(s, s + out.length);
  }
  function find(dir = 1) {
    const q = findInput.value; if (!q) return;
    const v = ta.value.toLowerCase(), ql = q.toLowerCase();
    let i = dir > 0 ? v.indexOf(ql, ta.selectionEnd) : v.lastIndexOf(ql, Math.max(0, ta.selectionStart - 1));
    if (i === -1) i = dir > 0 ? v.indexOf(ql) : v.lastIndexOf(ql);
    const count = v.split(ql).length - 1;
    findInfo.textContent = count ? `${count} match${count > 1 ? "es" : ""}` : "no matches";
    if (i === -1) return;
    ta.focus(); ta.setSelectionRange(i, i + q.length);
    const line = ta.value.slice(0, i).split("\n").length;
    ta.scrollTop = Math.max(0, (line - 6) * 20);
  }
  function replace(all) {
    const q = findInput.value; if (!q || readOnly) return;
    if (all) {
      const n = ta.value.split(q).length - 1; if (!n) return;
      ta.focus(); ta.setSelectionRange(0, ta.value.length); insert(ta.value.split(q).join(replInput.value));
      findInfo.textContent = `replaced ${n}`;
    } else {
      if (ta.value.slice(ta.selectionStart, ta.selectionEnd).toLowerCase() === q.toLowerCase()) insert(replInput.value);
      find(1);
    }
  }
  function goto(n) {
    const v = ta.value.split("\n"); n = Math.max(1, Math.min(v.length, n));
    const pos = v.slice(0, n - 1).reduce((a, l) => a + l.length + 1, 0);
    ta.focus(); ta.setSelectionRange(pos, pos); ta.scrollTop = Math.max(0, (n - 8) * 20); cursor();
  }
  ta.addEventListener("input", () => { schedule(); onChange?.(ta.value); cursor(); });
  ta.addEventListener("scroll", sync);
  ["click", "keyup", "select"].forEach((ev) => ta.addEventListener(ev, cursor));
  ta.addEventListener("keydown", (e) => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); onSave?.(); return; }
    if (mod && e.key.toLowerCase() === "f") { e.preventDefault(); findBar.hidden = false; const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd); if (sel && !sel.includes("\n")) findInput.value = sel; findInput.focus(); findInput.select(); return; }
    if (mod && e.key.toLowerCase() === "g") { e.preventDefault(); const n = parseInt(prompt("Go to line:") || "", 10); if (n) goto(n); return; }
    if (e.key === "F3") { e.preventDefault(); find(e.shiftKey ? -1 : 1); return; }
    if (readOnly) return;
    if (mod && e.key === "/") {
      e.preventDefault(); const c = COMMENT[lang]; if (!c) return;
      const [s, en] = lineRange(); const blk = ta.value.slice(s, en).split("\n");
      const all = blk.every((l) => !l.trim() || l.trimStart().startsWith(c));
      mapLines((l) => !l.trim() ? l : all ? l.replace(new RegExp(`^(\\s*)${c.replace(/[/]/g, "\\/")} ?`), "$1") : l.replace(/^(\s*)/, `$1${c} `));
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      if (e.shiftKey) mapLines((l) => l.startsWith(indentUnit) ? l.slice(indentUnit.length) : l.replace(/^[ \t]{1,4}/, ""));
      else if (ta.value.slice(ta.selectionStart, ta.selectionEnd).includes("\n")) mapLines((l) => indentUnit + l);
      else insert(indentUnit);
      return;
    }
    if (e.key === "Enter" && !mod) {
      e.preventDefault();
      const v = ta.value, s = v.lastIndexOf("\n", ta.selectionStart - 1) + 1, line = v.slice(s, ta.selectionStart);
      let ind = line.match(/^\s*/)[0];
      if (/[:{[(]\s*$/.test(line)) ind += indentUnit;
      insert("\n" + ind);
      return;
    }
    if (e.key === "Backspace" && ta.selectionStart === ta.selectionEnd) {
      const v = ta.value, s = v.lastIndexOf("\n", ta.selectionStart - 1) + 1, before = v.slice(s, ta.selectionStart);
      if (before.length && /^ +$/.test(before) && before.length % indentUnit.length === 0 && indentUnit !== "\t") {
        e.preventDefault(); ta.setSelectionRange(ta.selectionStart - indentUnit.length, ta.selectionStart); insert("");
      }
    }
  });
  findInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); find(e.shiftKey ? -1 : 1); } else if (e.key === "Escape") { findBar.hidden = true; ta.focus(); } });
  paint();
  return {
    el: root, lang, textarea: ta,
    get value() { return ta.value; },
    set value(v) { ta.value = v; paint(); },
    selection: () => ta.value.slice(ta.selectionStart, ta.selectionEnd),
    focus: () => ta.focus(), goto, find: () => { findBar.hidden = false; findInput.focus(); },
  };
}
