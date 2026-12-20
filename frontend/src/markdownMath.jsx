import katex from "katex";

// Math in chat messages. Models write formulas as $...$, $$...$$, \(...\) or \[...\].
// Single-dollar math must not swallow prices: "$5 and $10" stays text because the
// closing $ may not follow a space, and "$5-$10" stays text because the closing $
// may not be followed by a digit.
const INLINE_MATH = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$(?![\s$])([^$`\n]+?)(?<![\s\\])\$(?!\d)/g;
const CODE_SPAN = /(`[^`]+`)/;

// asBlock: a standalone block (a <div>); otherwise a <span>, which is valid inside <p> and <li>
// (display math inside a sentence becomes a centred span).
export function renderTex(tex, displayMode, key, asBlock = false) {
  try {
    const html = katex.renderToString(String(tex).trim(), { displayMode, throwOnError: false, strict: "ignore", output: "htmlAndMathml" });
    if (asBlock) return <div key={key} className="md-math-block" dangerouslySetInnerHTML={{ __html: html }} />;
    return <span key={key} className={displayMode ? "md-math-display" : "md-math-inline"} dangerouslySetInnerHTML={{ __html: html }} />;
  } catch {
    return <code key={key}>{tex}</code>;
  }
}

// Replaces each formula with a placeholder, so Markdown emphasis around it ("**$E=mc^2$**")
// still parses and characters inside it (* _ |) are not read as Markdown.
// Code spans are left alone, so `$HOME` inside backticks stays literal.
const OPEN = "\uE000";
const CLOSE = "\uE001";
const PLACEHOLDER = /\uE000(\d+)\uE001([。，、；：！？）」』”’,.;:!?)\]]*)/g;

export function extractInlineMath(text) {
  const formulas = [];
  const source = String(text ?? "").split(CODE_SPAN).map((segment) => {
    if (segment.startsWith("`") && segment.endsWith("`") && segment.length > 1) return segment;
    return segment.replace(INLINE_MATH, (whole, dbl, bracket, paren, single) => {
      formulas.push({ tex: dbl ?? bracket ?? paren ?? single, display: dbl !== undefined || bracket !== undefined });
      return `${OPEN}${formulas.length - 1}${CLOSE}`;
    });
  }).join("");
  return { source, formulas };
}

// Turns a plain string that may contain placeholders back into text and formulas. Closing
// punctuation right after an inline formula is kept on its line ("$c$。" never wraps the "。").
export function expandInlineMath(text, formulas, keyPrefix) {
  if (!formulas?.length || !text.includes(OPEN)) return text;
  const nodes = [];
  let last = 0;
  for (const match of text.matchAll(PLACEHOLDER)) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const formula = formulas[Number(match[1])];
    const key = `${keyPrefix}-m${match.index}`;
    if (!formula) nodes.push(match[0]);
    else if (match[2] && !formula.display) nodes.push(<span key={key} className="md-math-nowrap">{renderTex(formula.tex, false, `${key}-f`)}{match[2]}</span>);
    else { nodes.push(renderTex(formula.tex, formula.display, key)); if (match[2]) nodes.push(match[2]); }
    last = match.index + match[0].length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

// Block math: a line that opens with $$ or \[ starts a block that ends at the line
// that closes it (possibly the same line, as in "$$ E = mc^2 $$").
export function mathBlockOpener(line) {
  const trimmed = line.trim();
  if (trimmed.startsWith("$$")) return { close: "$$", rest: trimmed.slice(2) };
  if (trimmed.startsWith("\\[")) return { close: "\\]", rest: trimmed.slice(2) };
  return null;
}
