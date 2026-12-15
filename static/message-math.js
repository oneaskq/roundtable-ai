/* Local TeX to native MathML. Preserve the exact source for copying and quoting. */
(() => {
  "use strict";

  const scriptURL = typeof document !== "undefined" && document.currentScript?.src;
  const namespace = "http://www.w3.org/1998/Math/MathML";
  let pending;

  function position(slot) {
    const track = slot.parentElement;
    const left = slot.scrollLeft > 1, right = slot.scrollLeft + slot.clientWidth + 1 < slot.scrollWidth;
    slot.classList.toggle("more-left", left);
    slot.classList.toggle("more-right", right);
    if (!track?.classList.contains("formula-track")) return;
    for (const direction of [-1,1]) {
      const show = direction < 0 ? left : right;
      const side = direction < 0 ? "left" : "right";
      let arrow = track.querySelector(".formula-pan."+side);
      if (!arrow && show) {
        arrow = document.createElement("button");
        arrow.type = "button";
        arrow.className = "formula-pan "+side;
        arrow.title = direction < 0 ? "向左查看公式" : "向右查看公式";
        arrow.setAttribute("aria-label", arrow.title);
        arrow.addEventListener("click", () => slot.scrollBy({
          left:direction * Math.max(64,slot.clientWidth * .65),
          behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"
        }));
        track.append(arrow);
      }
      if (arrow) {
        if (!show && document.activeElement === arrow) slot.focus({preventScroll:true});
        arrow.hidden = !show;
      }
    }
  }

  const observeWidth = typeof ResizeObserver !== "undefined" && new ResizeObserver(entries => {
    for (const {target} of entries) {
      if (!target.isConnected) { observeWidth.unobserve(target); continue; }
      if (target.scrollWidth > target.clientWidth+1) {
        target.tabIndex = 0;
        target.setAttribute("role","region");
        target.setAttribute("aria-label","公式，可横向滚动");
        target.onscroll = () => position(target);
      } else {
        target.onscroll = null;
        target.removeAttribute("tabindex");
        target.removeAttribute("role");
        target.removeAttribute("aria-label");
      }
      position(target);
    }
  });

  // Only load the pinned local bundle on a page that actually needs it.
  function engine() {
    if (window.temml?.render) return Promise.resolve(window.temml);
    if (!scriptURL) return Promise.resolve(null);
    if (!pending) pending = new Promise(resolve => {
      const tag = document.createElement("script");
      tag.src = new URL("temml-0141.js",scriptURL).href;
      tag.integrity = "sha384-rrgXoAeRkjyrFF8sChql+YEBo5IEpurNPomZGI9Wm2M2/ej1uTcA/K7oGIT4tae6";
      tag.onload = () => resolve(window.temml);
      tag.onerror = () => resolve(null);
      document.head.append(tag);
    });
    return pending;
  }

  // Keep unsupported features literal. No custom macros, external resources,
  // markup, links, references, color directives or page-wide definitions.
  const commands = new Set((
    "frac dfrac tfrac binom dbinom tbinom sqrt left right mid middle big Big bigg Bigg bigl bigr Bigl Bigr " +
    "langle rangle lvert rvert lVert rVert vert Vert lceil rceil lfloor rfloor lbrace rbrace " +
    "times div cdot pm mp ast star circ bullet degree cdots ldots vdots ddots dots " +
    "leq geq le ge lt gt neq ne approx sim simeq equiv propto cong ll gg subset supset subseteq supseteq " +
    "in notin ni emptyset varnothing forall exists nexists neg land lor wedge vee cap cup bigcap bigcup setminus " +
    "to mapsto implies iff gets rightarrow Rightarrow leftarrow Leftarrow leftrightarrow Leftrightarrow " +
    "uparrow downarrow longrightarrow Longrightarrow therefore because perp angle triangle parallel " +
    "sum prod coprod int iint iiint oint infty partial nabla lim limsup liminf limits nolimits " +
    "sin cos tan cot sec csc asin acos atan arcsin arccos arctan sinh cosh tanh log ln lg exp min max gcd det sup inf " +
    "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho " +
    "sigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega " +
    "vec hat bar dot ddot tilde widehat widetilde overline underline overrightarrow prime ell hbar " +
    "quad qquad enspace thinspace text mathrm mathbf mathit mathsf mathbb operatorname " +
    "displaystyle textstyle scriptstyle mod bmod pmod begin end"
  ).split(" "));
  const limit = 1600;
  function supported(body) {
    if (!body.trim() || body.length > limit || /[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]/u.test(body)) return false;
    let depth = 0, count = 0;
    for (const part of body.matchAll(/\\([a-zA-Z]+|.)|[{}%$]/gu)) {
      if (part[1]) {
        if (++count > 160) return false;
        if (/^[\\{}_%$#!,;: |&]$/u.test(part[1])) continue;
        if (!commands.has(part[1])) return false;
        if ((part[1] === "begin" || part[1] === "end") &&
            !/^\{(?:aligned|gathered|cases|[pbvBV]?matrix)\}/u.test(body.slice(part.index + part[0].length))) return false;
      } else if (part[0] === "{") {
        if (++depth > 24) return false;
      } else if (part[0] === "}") {
        if (--depth < 0) return false;
      } else return false;
    }
    return depth === 0;
  }

  function token(text, start) {
    const pair = text.slice(start,start+2);
    const display = pair === "$$" || pair === "\\[";
    const single = text[start] === "$" && !display;
    if (!display && !single && pair !== "\\(") return null;
    // Dollar amounts, prices, environment names and code keep their spelling.
    if (single && (/[A-Za-z0-9_$]/u.test(text[start-1] || "") || /\s/u.test(text[start+1] || ""))) return null;
    const close = single ? "$" : pair === "$$" ? "$$" : display ? "\\]" : "\\)";
    const begin = start + close.length;
    const chunk = text.slice(begin, begin + limit + close.length);
    let end = chunk.indexOf(close);
    while (end > 0 && chunk[end-1] === "\\") {
      let preceding = end-1;
      while (preceding > 0 && chunk[preceding-1] === "\\") preceding--;
      if ((end - preceding) % 2 === 0) break;
      end = chunk.indexOf(close,end+1);
    }
    if (end <= 0 || end > limit) return null;
    const body = chunk.slice(0,end);
    const next = begin + end + close.length;
    if (!display && body.includes("\n")) return null;
    if (single && (/\s$/u.test(body) || /[A-Za-z0-9_$]/u.test(text[next] || "") ||
        /[`\n]/u.test(body) || !/(?:\\[A-Za-z]+|[_^=±×÷√∑]|^[a-zA-Zα-ωΑ-Ω]$|^\|[a-zA-Zα-ωΑ-Ω0-9]+\|$|[a-zA-Z0-9][ ]*[-+*/<>][ ]*[a-zA-Z0-9])/u.test(body))) return null;
    return {body, next, display, source:text.slice(start,next)};
  }

  function block(lines, start) {
    const line = lines[start].trim();
    if (!/^(?:\$\$|\\\[)/u.test(line)) return null;
    const closing = line.startsWith("$$") ? "$$" : "\\]";
    let text = line;
    for (let at = start; at < lines.length && at - start < 48; at++) {
      if (at !== start) {
        if (/^ {0,3}(?:`{3,}|~{3,})/u.test(lines[at])) return null;
        text += "\n" + lines[at].trimEnd();
      }
      if (text.length > limit + 4) break;
      if (text.length > 2 && text.endsWith(closing)) {
        const found = token(text,0);
        return found && found.next === text.length ? {...found, after:at+1} : null;
      }
    }
    return null;
  }

  function formula(part, copyButton) {
    const parent = document.createElement("span");
    parent.className = part.display ? "message-formula is-display" : "message-formula";
    parent.dataset.tex = part.source;
    const slot = document.createElement("span");
    slot.className = "formula-scroll";
    slot.textContent = part.source;
    parent.append(slot);
    if (!supported(part.body)) return parent;
    engine().then(renderer => {
      if (!renderer?.render) return;
      const math = document.createElementNS(namespace,"math");
      math.setAttribute("display",part.display ? "block" : "inline");
      try {
        renderer.render(part.body.trim(), math, {
          displayMode:part.display, trust:false, strict:true, throwOnError:true,
          maxSize:[8,80], maxExpand:160, wrap:"none"
        });
        const elements = math.querySelectorAll("*");
        if (!math.childNodes.length || elements.length > 640 ||
            [...elements].some(el => el.namespaceURI !== namespace || el.hasAttribute("href") ||
              el.hasAttribute("id") || el.localName === "merror")) return;
        slot.replaceChildren(math);
        parent.classList.add("is-typeset");
        if (observeWidth) observeWidth.observe(slot);
        if (part.display && copyButton) {
          const track = document.createElement("span");
          track.className = "formula-track";
          track.append(slot);
          const copy = copyButton(part.body.trim(), "复制公式", "formula-copy");
          copy.title = "复制 LaTeX 源码";
          parent.append(track,copy);
        }
      } catch {
        // Keep the original delimiters even if the parser rejects input.
      }
    });
    return parent;
  }

  function plain(node, lines = false) {
    if (node.dataset?.tex) return node.dataset.tex;
    if (!node.querySelector?.(".message-formula")) return node.textContent;
    const copy = node.cloneNode(true);
    for (const el of copy.querySelectorAll(".message-formula")) el.replaceWith(el.dataset.tex);
    if (lines) {
      copy.querySelectorAll("br").forEach(el => el.replaceWith("\n"));
      copy.querySelectorAll("li,p,blockquote,h2,h3,h4,h5,h6").forEach(el => el.append("\n"));
    }
    return copy.textContent;
  }
  function selectionText(range, selection) {
    const within = node => (node.nodeType === 1 ? node : node.parentElement)?.closest(".message-formula");
    const first = within(range.startContainer), last = within(range.endContainer);
    if (first && first === last) return first.dataset.tex;
    if (!first && !last && !range.commonAncestorContainer.querySelector?.(".message-formula")) return selection.toString();
    const expanded = range.cloneRange();
    if (first) expanded.setStartBefore(first);
    if (last) expanded.setEndAfter(last);
    const fragment = expanded.cloneContents();
    return fragment.querySelector(".message-formula") ? plain(fragment,true) : selection.toString();
  }
  window.RoundtableMath = Object.freeze({block, token, supported, formula, plain, selectionText});
})();
