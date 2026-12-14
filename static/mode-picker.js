(() => {
  "use strict";

  // Public labels describe answer styles. Wire values remain stable for existing
  // drafts and accepted runs; a style must never imply a different provider.
  const styles = [
    {value: "auto", label: "Auto", short: "自动", detail: "根据问题自动选择回答方式"},
    {value: "quick", label: "Instant", short: "快速回答", detail: "由一个模型快速回答"},
    {value: "roundtable", label: "Thinking", short: "多方讨论", detail: "让多个模型独立思考，互相核对"},
    {value: "deep", label: "Pro", short: "深度审查", detail: "深入审查依据，找出共同盲点"},
  ];
  function modes(count) {
    return styles.map((row, index) => count < 2 && index >= 2
      ? {...row, disabled: true, short: "需多选", detail: "选择至少两个模型后可用"} : row);
  }
  function audience(members, limit, preferred, providerName) {
    const [, instant, thinking, pro] = styles;
    const items = [];
    // A provider mention can match more than one model. Surface those choices
    // together without changing the order or identity of the original roster.
    const ordered = preferred ? members.slice().sort((a, b) =>
      Number(b.provider === preferred) - Number(a.provider === preferred)) : members;
    for (const member of ordered) {
      const duplicate = members.some(other => other.id !== member.id && other.provider === member.provider);
      const name = duplicate ? member.model : providerName(member.provider);
      items.push({value: member.id, label: instant.label + " · " + name,
        detail: (duplicate ? providerName(member.provider) : "单独回答") + " · 1 次调用", provider: member.provider});
    }
    if (members.length > 1) {
      items.push({...thinking, value: "team", detail: "交叉核对 · 最多 " + limit + " 次调用"},
        {...pro, detail: "深入审查 · 最多 " + limit + " 次调用"});
    }
    return items;
  }

  const margin = 10;
  function menuWidth(viewport, compact, content) {
    const preferred = compact ? Math.max(182, content) : 280;
    return Math.max(0, Math.min(280, preferred, viewport.width - 2 * margin));
  }

  // Fixed positioning outside scroll containers also works after the software
  // keyboard opens. Prefer the space below the anchor when both sides fit.
  function geometry(rect, viewport, naturalHeight, alignEnd, compact = alignEnd, contentWidth = 0) {
    const gap = 6;
    const width = menuWidth(viewport, compact, contentWidth);
    const x = alignEnd ? rect.right - width : rect.left;
    const left = Math.max(viewport.left + margin, Math.min(x, viewport.left + viewport.width - margin - width));
    const above = rect.top - viewport.top - margin - gap;
    const below = viewport.top + viewport.height - rect.bottom - margin - gap;
    const up = below < naturalHeight && above > below;
    const maxHeight = Math.max(0, Math.min(viewport.height - 2 * margin, up ? above : below));
    const height = Math.min(naturalHeight, maxHeight);
    const y = up ? rect.top - height - gap : rect.bottom + gap;
    const top = Math.max(viewport.top + margin, Math.min(y, viewport.top + viewport.height - margin - height));
    return {left, top, width, maxHeight};
  }

  function create({el, panel, avatar, models, editor, onModelsClose}) {
    let anchor = null;
    let fromDraft = false;
    let contentWidth = 0;
    // Both entry points use the same fieldset, change handlers and constraints.
    const modelHome = models.parentElement;
    const choosingModels = () => models.parentElement === panel;
    const bindings = new Map();
    function close(restore = false) {
      if (!anchor) return;
      const previous = anchor;
      const returnTo = fromDraft ? editor : previous;
      anchor = null;
      fromDraft = false;
      panel.hidden = true;
      if (choosingModels()) {
        modelHome.append(models);
        onModelsClose?.();
        previous.setAttribute("aria-haspopup", "menu");
        panel.setAttribute("role", "menu");
      }
      panel.replaceChildren();
      previous.setAttribute("aria-expanded", "false");
      if (restore) returnTo.focus({preventScroll: true});
    }
    function place() {
      if (!anchor) return;
      const rect = anchor.getBoundingClientRect();
      if (anchor.disabled || !rect.width || !rect.height) return close();
      const viewport = window.visualViewport;
      const area = {left: viewport?.offsetLeft || 0, top: viewport?.offsetTop || 0,
        width: viewport?.width || window.innerWidth, height: viewport?.height || window.innerHeight};
      // A narrower visual viewport can wrap the labels. Measure height at the
      // final width before choosing a side of the trigger.
      const compact = panel.classList.contains("compact");
      const width = menuWidth(area, compact, contentWidth);
      panel.classList.toggle("stacked", compact && contentWidth > width);
      panel.style.width = width + "px";
      const composer = anchor.id === "discussion-mode";
      const height = panel.scrollHeight + 2;
      const measure = bounds => geometry(bounds, area, height, composer, compact, contentWidth);
      let size = measure(rect);
      // Keep the draft and its outline clear. If a keyboard leaves too little
      // room for even one model row, fall back to the edge of the trigger.
      const draft = composer && editor?.getBoundingClientRect();
      if (draft?.height && (fromDraft || (draft.top < rect.top && size.top < rect.top))) {
        const form = editor.form.getBoundingClientRect();
        const clear = measure({top: form.top, bottom: form.bottom, left: rect.left, right: rect.right});
        if (clear.maxHeight >= 104) size = clear;
        else {
          const text = measure({top: Math.min(draft.top, rect.top), bottom: rect.bottom, left: rect.left, right: rect.right});
          if (text.maxHeight >= 72) size = text;
        }
      }
      // On short screens the dialog already names this group. Keep the
      // legend accessible while making space for the first model and its ID.
      panel.classList.toggle("short", choosingModels() && size.maxHeight < 148);
      for (const key of ["left", "top", "maxHeight"]) panel.style[key] = size[key] + "px";
    }
    function backToModes() {
      if (fromDraft) return close(true);
      const button = anchor;
      close();
      open(button, true);
    }
    function showModels(preferred) {
      const back = el("button", {class: "mode-row picker-back", type: "button", "aria-label": fromDraft ? "返回编辑" : "返回回答方式"}, [
        el("span", {class: "picker-forward", "aria-hidden": "true"}), fromDraft ? "返回编辑" : "回答方式",
      ]);
      if (fromDraft) back.setAttribute("aria-describedby", "participant-alert");
      back.addEventListener("click", backToModes);
      anchor.setAttribute("aria-haspopup", "dialog");
      panel.setAttribute("role", "dialog");
      panel.setAttribute("aria-label", "选择模型");
      panel.classList.remove("compact");
      panel.style.width = "";
      panel.style.maxHeight = "";
      panel.replaceChildren(back, models);
      panel.scrollTop = 0;
      place();
      (preferred || back).focus({preventScroll:true});
      if (preferred) revealRow(preferred);
    }
    function start(button) {
      close();
      anchor = button;
      button.setAttribute("aria-expanded", "true");
      panel.hidden = false;
    }
    function openForDraft(button, preferred) {
      if (!editor || !bindings.has(button) || button.disabled || !button.getClientRects().length) return false;
      start(button);
      fromDraft = true;
      showModels(preferred);
      return true;
    }
    function open(button, last = false) {
      if (anchor === button) return close(true);
      const current = bindings.get(button);
      if (!current || button.disabled) return;
      start(button);
      const compact = button.id === "discussion-mode";
      panel.classList.remove("stacked");
      panel.classList.toggle("compact", compact);
      panel.style.width = "";
      panel.style.maxHeight = "";
      panel.setAttribute("aria-label", current.title);
      const rows = current.options.map(option => {
        const row = el("button", {type: "button", class: "mode-row", role: "menuitemradio",
          tabindex: "-1", "aria-checked": button.value === option.value, dataset: {value: option.value},
          "aria-label": option.label + "，" + option.detail, title: compact ? option.detail : ""}, [
          option.provider ? avatar(option.provider) : null,
          el("span", {class: "mode-copy"}, [
            el("span", {class: "mode-name", text: option.label}),
            el("span", {class: "mode-detail", text: compact ? option.short : option.detail}),
          ]),
          el("span", {class: "picker-check", "aria-hidden": "true"}),
        ]);
        row.disabled = Boolean(option.disabled);
        row.addEventListener("click", () => {
          if (anchor !== button || row.disabled) return;
          close(true);
          if (button.value === option.value) return;
          button.value = option.value;
          button.dispatchEvent(new Event("change", {bubbles: true}));
        });
        return row;
      });
      panel.replaceChildren(el("div", {class: "picker-caption", role: "presentation", text: current.title}), ...rows);
      let footer;
      if (compact) {
        footer = el("button", {class: "mode-row mode-models", type: "button", role: "menuitem", tabindex: "-1"}, [
          "选择模型…",
          el("span", {class: "picker-forward", "aria-hidden": "true"}),
        ]);
        footer.title = current.roster;
        footer.setAttribute("aria-haspopup", "dialog");
        footer.addEventListener("click", () => showModels());
        panel.append(el("div", {class: "picker-divider", role: "separator"}), footer);
      }
      panel.scrollTop = 0;
      // Read max-content once per opening, never while the user scrolls.
      contentWidth = compact ? Math.ceil(panel.getBoundingClientRect().width) : 0;
      place();
      const enabled = rows.filter(row => !row.disabled);
      const focus = last ? (footer || enabled.at(-1)) : enabled.find(row => row.getAttribute("aria-checked") === "true");
      (focus || enabled[0])?.focus({preventScroll: true});
      panel.querySelector(":focus")?.scrollIntoView({block: "nearest"});
    }
    function set(button, title, options, roster = "") {
      if (!bindings.has(button)) {
        button.addEventListener("click", () => open(button));
        button.addEventListener("keydown", event => {
          if (!["ArrowDown", "ArrowUp"].includes(event.key) || event.isComposing) return;
          event.preventDefault();
          open(button, event.key === "ArrowUp");
        });
      }
      const current = {title, options, roster};
      if (anchor === button && (button.disabled || button.closest("[hidden]") ||
          (!choosingModels() && JSON.stringify(current) !== JSON.stringify(bindings.get(button))))) close();
      bindings.set(button, current);
      const selected = options.find(row => row.value === button.value);
      button.querySelector(".mode-current").textContent = selected?.label || title;
      button.setAttribute("aria-label", title + "，" + (selected?.label || "请选择"));
      button.title = selected?.detail || title;
      if (anchor === button && choosingModels()) place();
    }

    // The native checkbox is one pixel tall. Reveal its whole label, including
    // the model name, in either scroll container when navigating by keyboard.
    function revealRow(target) {
      (target.closest(".participant-option") || target).scrollIntoView({block: "nearest", inline: "nearest"});
    }
    models.addEventListener("focusin", event => {
      // WebKit can defer its native scroll to the final settings button.
      if (event.target.matches(":focus-visible")) revealRow(event.target);
    });
    // A rotation can shrink the list without moving focus. The confirmation
    // card may finish reflowing after the viewport's resize event, so watch
    // both scroll containers. Leave pointer users free to scroll the list.
    const observer = new ResizeObserver(() => {
      const active = document.activeElement;
      if ((panel.contains(active) || models.contains(active)) && active.matches(":focus-visible")) {
        revealRow(active);
      }
    });
    observer.observe(panel);
    observer.observe(models);
    panel.addEventListener("keydown", event => {
      if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
      const rows = [...panel.querySelectorAll("button:enabled, input:enabled")];
      const i = rows.indexOf(document.activeElement);
      if (event.key === "ArrowRight" && event.target.closest(".mode-models")) {
        event.preventDefault();
        return showModels();
      }
      if (event.key === "ArrowLeft" && choosingModels()) {
        event.preventDefault();
        return backToModes();
      }
      if (event.key === "Escape" || event.key === "Tab") {
        if (event.key === "Tab" && choosingModels() && (event.shiftKey ? i > 0 : i < rows.length - 1)) return;
        if (event.key === "Escape") event.preventDefault();
        event.stopPropagation();
        return close(true);
      }
      const next = {ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: rows.length - 1}[event.key];
      if (typeof next !== "number") return;
      event.preventDefault();
      const target = rows[(next + rows.length) % rows.length];
      if (target) {
        // Firefox can focus a button with just a sliver of it in view.
        target.focus({preventScroll: true});
        revealRow(target);
      }
    });
    function dismiss(event) {
      if (anchor && !panel.contains(event.target) && !anchor.contains(event.target)) close();
    }
    document.addEventListener("pointerdown", dismiss, true);
    document.addEventListener("focusin", dismiss, true);
    document.addEventListener("scroll", event => {
      if (anchor && event.target !== panel && event.target.contains?.(anchor)) place();
    }, true);
    window.addEventListener("resize", place);
    window.visualViewport?.addEventListener("resize", place);
    window.visualViewport?.addEventListener("scroll", place);
    function closeFor(button) {
      if (anchor === button) close();
    }
    return {set, openForDraft, close, closeFor, place};
  }
  window.RoundtablePicker = {modes, audience, geometry, create};
})();
