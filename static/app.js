"use strict";

const $ = (selector) => document.querySelector(selector);
const state = { user: null, auth: null, view: "roundtable", mode: "login", registrationMode: "open", projects: [], conversations: [], conversation: null, messages: [], tasks: [], dialogHandler: null, viewVersion: 0, authVersion: 0, workspaceVersion: 0 };
Object.assign(state, { capabilities: null, capabilityError: "", capabilityVersion: 0, conversationRevision: 0, aiConsentFor: null, activeReply: null, activeSave: null, replyFeedback: {}, deliveryMode: "text", participantSelection: null, artifactVersion: 0 });
state.teamChatDrafts = new Map();
state.teamChatSending = new Map();
state.pendingSubmissions = new Map();
state.acceptanceEditor = null;
state.acceptanceStatus = null;
state.pendingConsent = null;
state.messageSaveIds = new Map();
state.messageSignature = "";
state.messageEdit = null;
state.scrollConversation = null;
state.followLatest = true;
state.chatScrollFrame = null;
state.answerScrollTarget = null;
// Keep recovery credentials out of the address bar and browser history. Support
// older query-string links as well as new links whose secrets are in fragments.
function captureRecoveryLink() {
  const url = new URL(window.location.href);
  const fragment = new URLSearchParams(url.hash.slice(1));
  const source = fragment.has("reset_uid") || fragment.has("reset_token") ? fragment : url.searchParams;
  if (!source.has("reset_uid") && !source.has("reset_token")) return false;
  state.resetLink = { uid: source.get("reset_uid") || "", token: source.get("reset_token") || "" };
  url.searchParams.delete("reset_uid"); url.searchParams.delete("reset_token");
  if (source === fragment) url.hash = "";
  history.replaceState(history.state, "", url.pathname + url.search + url.hash);
  return true;
}
captureRecoveryLink();
const viewNames = { roundtable: "圆桌", projects: "我的项目", decisions: "决策复盘", models: "模型与密钥", memories: "个人记忆", data: "数据中心", security: "账号安全" };
let toastTimer;
let afterDialog = null;
let sourcesUI = null;
let guestHome = null;
let sourcesResetting = false;
function resetSources() {
  sourcesResetting = true;
  try { sourcesUI?.reset(); } finally { sourcesResetting = false; }
}

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (value !== undefined && value !== null) node.setAttribute(key, String(value));
  }
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child !== null && child !== undefined) node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function showToast(message, error = false, roundSetting = false) {
  const toast = $("#toast");
  toast.toggleAttribute("data-round-setting", roundSetting);
  toast.textContent = message; toast.classList.toggle("error", error); toast.hidden = false;
  const lifetime = error ? 7500 : message === "已复制" ? 1500 : 4500;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { toast.hidden = true; }, lifetime);
}

function csrfToken() {
  const cookie = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("csrftoken="));
  return cookie ? decodeURIComponent(cookie.slice(10)) : $("[name=csrfmiddlewaretoken]")?.value || "";
}

// A reverse proxy can reject the upload before the API returns its usual JSON.
function nonJsonError(status, body) {
  const file = body instanceof FormData && body.get("file");
  if (file && status === 413) {
    return window.RoundtableAttachments?.isImage(file)
      ? "图片超过网站接收上限，请裁剪需要的部分后再上传。"
      : "文件超过网站接收上限，请拆分后再上传。";
  }
  if (file && status === 403) return "上传未通过验证，请先保留草稿，刷新页面后重试。";
  if (file && [502, 503, 504].includes(status)) return "暂时无法确认上传结果，请先查看材料列表，缺少这份材料时再重试。";
  return "服务暂时无法响应，请稍后重试。";
}

async function api(path, options = {}) {
  const method = options.method || "GET"; const authVersion = state.authVersion;
  const multipart = options.body instanceof FormData;
  const response = await fetch(path, {
    credentials: "same-origin", method,
    headers: { Accept: options.binary ? options.binary + ", application/json" : "application/json", ...(method !== "GET" ? { ...(!multipart ? { "Content-Type": "application/json" } : {}), "X-CSRFToken": csrfToken() } : {}) },
    ...(options.body !== undefined ? { body: multipart ? options.body : JSON.stringify(options.body) } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
    ...(options.keepalive ? { keepalive: true } : {}),
  });
  let data = {};
  if (options.binary && response.ok) {
    data = await response.blob();
    if (options.withCopyProof) data = {blob:data, proof:response.headers.get("X-Roundtable-Copy")};
  } else if (response.status !== 204) {
    try { data = await response.json(); } catch (cause) {
      if (cause.name === "AbortError") throw cause;
      const error = new Error(nonJsonError(response.status, options.body)); error.status = response.status; throw error;
    }
  }
  if (authVersion !== state.authVersion) throw new Error("登录状态已更新，请重试。");
  if (!response.ok) {
    if (response.status === 401 && state.user && data.code !== "credential_invalid") { state.user = null; showAuth(); }
    const error = new Error(typeof data.error === "string" ? data.error : "操作未完成，请稍后重试。");
    error.status = response.status; error.code = data.code;
    if (data.code === "draft_conflict") error.draft = data.draft;
    throw error;
  }
  if (method !== "PATCH" && (data?.conversation || data?.snapshot?.conversation)) {
    chatOrganizer.reconcile(data.conversation || data.snapshot.conversation);
  }
  options.onStatus?.(response.status);
  return data;
}

async function busy(button, action) {
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try { return await action(); } catch (error) { showToast(error.message || "网络连接失败，请重试。", true); }
  finally { if (button) button.disabled = false; }
}

function button(text, action, className = "button") {
  const result = el("button", { type: "button", class: className, text });
  result.addEventListener("click", () => busy(result, action)); return result;
}
function dateText(value) { if (!value) return ""; const date = new Date(value); return Number.isNaN(date.getTime()) ? "" : date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }); }
function heading(title, description, action) { return el("div", { class: "page-heading" }, [el("div", {}, [el("h1", { text: title }), el("p", { text: description })]), action]); }
function notice(text, error = false) { return el("p", { class: `notice${error ? " error-notice" : ""}`, text }); }
function empty(title, description) { return el("div", { class: "empty-card" }, [el("span", { class: "empty-symbol simple-circle", "aria-hidden": "true" }), el("h2", { text: title }), el("p", { text: description })]); }
function exportLink(url, label = "导出") { return el("a", { href: url, class: "button", text: label, download: "" }); }
function isMfaBlocked() { return Boolean(state.auth?.mfa?.required && !state.auth?.mfa?.verified); }

function syncSidebarFocus() {
  const mobile = window.matchMedia("(max-width:760px)").matches;
  const open = $("#sidebar").classList.contains("open");
  const collapsed = document.body.classList.contains("sidebar-collapsed");
  $("#sidebar").inert = mobile && !open;
  $("#main-content").inert = mobile && open;
  $("#menu-toggle").setAttribute("aria-expanded", String(mobile ? open : !collapsed));
  $("#menu-toggle").setAttribute("aria-label", (mobile ? open : !collapsed) ? "收起导航" : "打开导航");
  const side = $("#sidebar-toggle");
  side.setAttribute("aria-expanded", String(mobile ? open : !collapsed));
  side.title = (mobile ? open : !collapsed) ? "收起侧边栏" : "展开侧边栏";
  side.setAttribute("aria-label", side.title);
}
let sidebarMotionTimer;
function endSidebarMotion() {
  clearTimeout(sidebarMotionTimer);
  document.body.classList.remove("sidebar-motion");
}
function beginSidebarMotion() {
  clearTimeout(sidebarMotionTimer);
  document.body.classList.add("sidebar-motion");
  sidebarMotionTimer = setTimeout(endSidebarMotion, 220);
}
function closeSidebar() {
  if ($("#sidebar").classList.contains("open") && window.matchMedia("(max-width:760px)").matches) beginSidebarMotion();
  $("#sidebar").classList.remove("open");
  $("#sidebar-shade").hidden = true;
  document.body.classList.remove("nav-open");
  syncSidebarFocus();
}
function rememberConversation() {
  if (!state.user) return;
  try {
    const key = `roundtable:conversation:${state.user.id}`;
    if (state.conversation) sessionStorage.setItem(key, state.conversation.id);
    else sessionStorage.removeItem(key);
  } catch { /* Browsing with storage disabled still works. */ }
}
function submissionKey(conversationId) { return `roundtable:pending-submission:${state.user?.id}:${conversationId}`; }
function pendingSubmission(conversationId) {
  if (!state.user || !conversationId) return null;
  if (state.pendingSubmissions.has(conversationId)) return state.pendingSubmissions.get(conversationId);
  try {
    const saved = JSON.parse(sessionStorage.getItem(submissionKey(conversationId)) || "null");
    if (saved && typeof saved.id === "string" && saved.body?.client_request_id === saved.id && saved.body?.background === true) {
      state.pendingSubmissions.set(conversationId, saved); return saved;
    }
  } catch { /* Keep working in memory if browser storage is unavailable. */ }
  return null;
}
function rememberSubmission(conversationId, value) {
  state.pendingSubmissions.set(conversationId, value);
  try { sessionStorage.setItem(submissionKey(conversationId), JSON.stringify(value)); return true; }
  catch { state.pendingSubmissions.delete(conversationId); return false; }
}
function forgetSubmission(conversationId, expectedId) {
  const existing = pendingSubmission(conversationId);
  if (!existing || existing.id !== expectedId) return;
  state.pendingSubmissions.delete(conversationId);
  try { sessionStorage.removeItem(submissionKey(conversationId)); } catch {}
}
function syncChatScroll() {
  const scroller = $("#chat-scroll");
  if (!scroller) return;
  const distance = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
  // A single unread line still counts. The button itself takes up space,
  // so only collapse it at the end of the scroll, not during the animation.
  state.followLatest = distance <= 24;
  const latest = $("#scroll-to-bottom");
  if (latest) latest.hidden = !state.messages.length || distance <= (latest.hidden ? 24 : 2);
}
// Use the user's activation, not the native toggle event. Restoring open
// disclosures after polling must never move a reader to another message.
function revealExpandedText(event) {
  if (event.target.closest?.(".chart-switch,summary")) requestAnimationFrame(syncChatScroll);
  const detail = event.target.closest?.("summary")?.parentElement;
  if (!detail || detail.tagName !== "DETAILS" || detail.open) return;
  requestAnimationFrame(() => {
    if (event.defaultPrevented || !detail.open || !detail.isConnected) return;
    const scroller = $("#chat-scroll");
    const bounds = scroller.getBoundingClientRect();
    const box = detail.getBoundingClientRect();
    const delta = Math.min(box.bottom - bounds.bottom + 24, box.top - bounds.top - 12);
    if (delta > 1) {
      cancelAutomaticChatScroll();
      scroller.scrollTop += Math.ceil(delta);
    }
  });
}
function scrollToLatest(smooth = false) {
  const scroller = $("#chat-scroll"); if (!scroller) return;
  cancelAutomaticChatScroll();
  state.followLatest = true;
  const animate = smooth && !window.matchMedia("(prefers-reduced-motion:reduce)").matches;
  scroller.scrollTo({ top: scroller.scrollHeight, behavior: animate ? "smooth" : "instant" });
  if (!animate) syncChatScroll();
}
function cancelAutomaticChatScroll() {
  if (state.chatScrollFrame !== null) cancelAnimationFrame(state.chatScrollFrame);
  state.chatScrollFrame = null;
  state.answerScrollTarget = null;
}
function closeAiConsent() {
  if (state.pendingConsent) modePicker.closeFor($("#consent-audience"));
  state.deliveryFormatCheck = null;
  state.pendingConsent = null;
  state.consentAction = null;
  state.consentDraft = null;
  if ($("#ai-consent")) {
    $("#ai-consent").hidden = true;
    $("#consent-question-text").textContent = $("#consent-excerpt").textContent = "";
  }
}
function pauseRoundMemory() {
  return Boolean(state.pauseMemory || state.roundSourcesOnly);
}
function resetRoundOptions() {
  const notice = $("#toast[data-round-setting]");
  if (notice) notice.hidden = true;
  state.roundSourcesOnly = false;
  state.pauseMemory = false;
  state.discussionMode = "auto";
  state.editingScope = null;
}
function roundOptionsKey() {
  return state.user && state.conversation?.id ? `roundtable:next-round:${state.user.id}:${state.conversation.id}` : "";
}
function roundOptions() {
  if (!state.pauseMemory && !state.roundSourcesOnly && state.discussionMode === "auto") return null;
  return {pauseMemory:state.pauseMemory, sourcesOnly:state.roundSourcesOnly, mode:state.discussionMode};
}
function applyRoundOptions(saved) {
  resetRoundOptions();
  if (!saved) return;
  state.pauseMemory = saved.pauseMemory === true;
  state.roundSourcesOnly = saved.sourcesOnly === true;
  if (["quick", "roundtable", "deep"].includes(saved.mode)) state.discussionMode = saved.mode;
}
function rememberRoundOptions(clear = false) {
  const settings = clear ? null : roundOptions();
  if (!state.conversation) return composerDrafts.rememberOptions(settings);
  const key = roundOptionsKey();
  if (!key) return;
  try {
    if (!settings) {
      sessionStorage.removeItem(key);
    } else {
      const task = currentTask();
      sessionStorage.setItem(key, JSON.stringify({task:task?.id, run:task?.runs?.[0]?.id, ...settings}));
    }
  } catch { /* A missing session store must not prevent changing the current round. */ }
}
function restoreRoundOptions() {
  resetRoundOptions();
  const key = roundOptionsKey();
  if (!key) return;
  try {
    const saved = JSON.parse(sessionStorage.getItem(key));
    const task = currentTask();
    if (!saved || saved.task !== task?.id || saved.run !== task?.runs?.[0]?.id) return;
    applyRoundOptions(saved);
  } catch { /* Use the defaults for a new round. */ }
}
async function messageSaveReceipt(userId, draftKey, project, content) {
  const key = `roundtable:message-save:${userId}:${draftKey}`;
  const bytes = new TextEncoder().encode(JSON.stringify([project, content]));
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
    byte => byte.toString(16).padStart(2, "0")).join("");
  let receipt = state.messageSaveIds.get(key);
  try { receipt ||= JSON.parse(sessionStorage.getItem(key)); } catch { /* Storage may be disabled. */ }
  if (receipt?.digest !== digest || !receipt?.id) {
    receipt = {id: crypto.randomUUID(), digest};
    try { sessionStorage.setItem(key, JSON.stringify(receipt)); } catch { /* Keep the key in memory for retries. */ }
  }
  state.messageSaveIds.set(key, receipt);
  return {id: receipt.id, clear() {
    state.messageSaveIds.delete(key);
    try { sessionStorage.removeItem(key); } catch { /* In-memory key is cleared. */ }
  }};
}
function composerText() {
  return window.RoundtableFollowup?.readText?.() ?? $("#message-input").value;
}
function writeComposer(text) {
  if (window.RoundtableFollowup?.writeText) window.RoundtableFollowup.writeText(text);
  else $("#message-input").value = text;
}
const composerDrafts = window.RoundtableDrafts.create({
  readText: composerText, writeText: writeComposer,
  state, $, api, csrfToken, resizeComposer, renderModelControls, roundOptions, applyRoundOptions,
});
function resizeComposer(typing = false) {
  const input = $("#message-input");
  if (!input.clientWidth) return;
  const composer = $("#composer");
  // An overflowing full-width draft cannot fit beside the buttons. Keep
  // its width and scroll position while typing instead of wrapping twice.
  if (typing === true && composer.classList.contains("is-multiline") && input.scrollHeight > input.clientHeight) {
    input.style.height = `${input.scrollHeight}px`;
    return;
  }
  composer.classList.remove("is-multiline");
  input.style.height = "auto";
  input.style.overflowY = "hidden";
  if (input.value && input.scrollHeight > input.clientHeight) composer.classList.add("is-multiline");
  input.style.height = `${input.scrollHeight}px`;
  // The keyboard or a confirmation card can lower the CSS height limit
  // without changing the draft. Allow scrolling as soon as it is needed.
  input.style.overflowY = "auto";
}

function renderComposerLimit(limit) {
  const input = $("#message-input"), count = $("#composer-count");
  const {length, excess, counter} = window.RoundtableText.measure(composerText(), limit);
  input.dataset.limit = String(limit);
  input.setAttribute("aria-invalid", String(excess > 0));
  count.hidden = length < limit * 0.9;
  if (!count.hidden) count.textContent = counter;
  const note = $("#composer-length-note");
  note.hidden = !excess;
  const reason = length > window.RoundtableText.messageLimit ? "全文保留在本页，缩短后再同步和发送。" : "请分条补充。";
  const notice = excess ? "超出 " + excess.toLocaleString("zh-CN") + " 字。" + reason : "";
  if (note.textContent !== notice) note.textContent = notice;
  if (excess) $("#send-message").disabled = true;
}
function showAuth() {
  resetFileDrop();
  guestHome?.reset();
  chatOrganizer.reset();
  answerReviews.close();
  if ($("#chat-search-dialog")?.open) $("#chat-search-dialog").close();
  if ($("#chat-actions").open) $("#chat-actions").close();
  $("#chat-actions-title").textContent = "";
  $("#menu-chat-title").textContent = "";
  $("#pinned-list").replaceChildren();
  $("#sidebar-pinned").hidden = true;
  $("#search-results").replaceChildren();
  resetSources();
  clearTimeout(hourlyBudgetTimer);
  closeAiConsent(); state.messageSignature = ""; state.messageEdit = null; state.scrollConversation = null;
  closeAcceptanceEditor(); state.acceptanceStatus = null;
  stopReplyWaiting("navigation");
  state.viewVersion++; state.authVersion++; state.workspaceVersion++;
  state.capabilityVersion++; state.capabilities = null; state.capabilityError = ""; state.aiConsentFor = null; state.activeSave = null; state.replyFeedback = {};
  composerDrafts.reset();
  if ($("#conversation-search")) $("#conversation-search").value = "";
  state.teamChatDrafts.clear(); state.teamChatSending.clear();
  state.pendingSubmissions.clear();
  state.deliveryMode = "text"; state.participantSelection = null; state.artifactVersion++;
  state.user = null; state.auth = null; state.conversation = null; state.messages = []; state.tasks = []; state.projects = []; state.conversations = [];
  $("#messages").replaceChildren(); $("#conversation-list").replaceChildren(); $("#artifacts-list").replaceChildren(); $("#work-log-list").replaceChildren(); delete $("#work-log-list").dataset.signature;
  conversationOutline?.refresh();
  $("#team-runs").replaceChildren(); delete $("#team-runs").dataset.signature; $("#participant-options").replaceChildren(); delete $("#participant-options").dataset.signature; $("#team-progress").hidden = true; $("#conversation-menu").open = false; $("#team-record").open = false;
  document.querySelectorAll(".content-view").forEach((view) => view.replaceChildren());
  writeComposer(""); $("#composer-project").replaceChildren(el("option", { value: "", text: "未归入项目" }));
  $("#reply-feedback").hidden = true; $("#connection-help").open = false;
  $("#sidebar-projects").replaceChildren();
  $("#team-picker").open = false; $("#composer-options").open = false;
  $(".account-settings").open = false;
  closeSidebar();
  closeDialog();
  $("#auth-screen").hidden = false; $("#app-shell").hidden = true; $("#loading-screen").hidden = true;
  clearPasswordFields(); $("#auth-code").value = ""; $("#auth-code-field").hidden = true;
  if ($("#auth-invite")) $("#auth-invite").value = "";
  applyRegistrationPolicy(state.registrationMode);
  if ($(".account-settings")) $(".account-settings").open = false;
  closeSidebar();
}
function applyRegistrationPolicy(mode) {
  const normalized = ["open", "invite", "closed"].includes(mode) ? mode : "open";
  state.registrationMode = normalized;
  const tabRegister = $("#tab-register");
  if (tabRegister) tabRegister.hidden = normalized === "closed";
  if (normalized === "closed" && state.mode === "register") setAuthMode("login");
  else if (state.mode === "login" || state.mode === "register") {
    const inviteField = $("#auth-invite-field");
    const inviteInput = $("#auth-invite");
    const needInvite = state.mode === "register" && normalized === "invite";
    if (inviteField) inviteField.hidden = !needInvite;
    if (inviteInput) inviteInput.required = needInvite;
    if (state.mode === "login" && normalized === "closed" && $("#auth-description")) {
      $("#auth-description").textContent = "继续你的想法与项目。当前未开放自助注册，如需账号请联系管理员。";
    }
  }
}
function newPasswordProblem(value) {
  // Count Unicode code points like Django. The server still applies all validators.
  if (Array.from(value).length < 12) return "密码至少 12 位，不能全是数字。";
  if (/^\p{Decimal_Number}+$/u.test(value)) return "密码不能全是数字，请加入字母或符号。";
  return "";
}
function refreshPasswordHint(submitting = false) {
  const input = $("#auth-password"), hint = $("#auth-password-hint");
  const registering = state.mode === "register";
  hint.hidden = !registering;
  const problem = registering && (submitting || input.value.length >= 12) ? newPasswordProblem(input.value) : "";
  const message = problem || "密码至少 12 位，不能全是数字。";
  if (hint.textContent !== message) hint.textContent = message;
  input.setAttribute("aria-invalid", String(Boolean(problem)));
  input.setAttribute("aria-describedby", registering ? "auth-password-hint" : "");
  return problem;
}
function refreshPasswordMatch(check = false) {
  const input = $("#auth-password-confirm"), hint = $("#auth-password-match");
  const password = $("#auth-password").value;
  const active = state.mode === "register";
  const mismatch = active && password !== input.value;
  // Wait for blur or submit while the user is still retyping a matching prefix.
  const invalid = mismatch && (check || (input.value && !password.startsWith(input.value)));
  const message = invalid ? (input.value ? "两次输入的密码不一致，请再检查一下。" : "请再输入一次密码。") :
    active && input.value && !mismatch && !newPasswordProblem(password) ? "两次密码一致。" : "";
  input.setAttribute("aria-invalid", String(Boolean(invalid)));
  hint.hidden = !message;
  if (hint.textContent !== message) hint.textContent = message;
  return mismatch;
}

function showPassword(input, reveal) {
  const toggle = $("#" + input.id + "-toggle");
  const label = $("label[for='" + input.id + "']").textContent.split("（")[0];
  const action = (reveal ? "隐藏" : "显示") + label;
  input.type = reveal ? "text" : "password";
  toggle.setAttribute("aria-pressed", String(reveal));
  toggle.setAttribute("aria-label", action);
  toggle.title = action;
}
function clearPasswordFields() {
  for (const id of ["auth-password", "auth-password-confirm", "recovery-password", "recovery-password-confirm"]) {
    const input = $("#" + id);
    input.value = "";
    if (input.type === "text") showPassword(input, false);
  }
  refreshPasswordMatch();
}

function setAuthMode(mode) {
  if (mode === "register" && state.registrationMode === "closed") mode = "login";
  const ordinary = mode === "login" || mode === "register";
  const openTrial = state.registrationMode === "open" && $("#auth-screen").dataset?.openTrial === "true";
  if (state.mode !== mode) {
    clearPasswordFields();
    $("#auth-code").value = "";
  }
  state.mode = mode;
  $("#auth-password-confirm-field").hidden = mode !== "register";
  $("#auth-password-confirm").disabled = mode !== "register";
  $("#auth-password-confirm").required = mode === "register";
  for (const tab of ["login", "register"]) {
    const button = $("#tab-" + tab);
    button.classList.toggle("active", mode === tab);
    button.setAttribute("aria-pressed", String(mode === tab));
  }
  $("#auth-heading").textContent = {
    login: openTrial ? "欢迎使用圆桌" : "欢迎回来",
    register: "创建账号", recover: "找回密码", reset: "设置新密码",
  }[mode];
  $("#auth-description").textContent = {
    login: state.registrationMode === "closed" ? "继续你的想法与项目。当前未开放自助注册，如需账号请联系管理员。" :
      openTrial ? "写好初稿，再请多个 AI 检查错漏。\n注册后不限次数，无需个人密钥。" : "继续你的想法与项目。",
    register: state.registrationMode === "invite" ? "输入管理员提供的邀请码，创建你的圆桌账号。" :
      openTrial ? "用圆桌写作、整理数据、写代码，也能请多个 AI 交叉检查。" : "创建属于你的圆桌空间。",
    recover: state.recoveryScope === "this_computer" ? "输入账号邮箱，并在这台电脑上打开收到的链接。" : "输入账号邮箱，我们会发送恢复链接。",
    reset: "设置新密码后，请重新登录。",
  }[mode];
  $("#auth-tabs").hidden = !ordinary; $("#auth-form").hidden = !ordinary;
  $("#auth-forgot").hidden = mode !== "login"; $("#auth-back").hidden = ordinary;
  $("#recovery-request-form").hidden = mode !== "recover"; $("#recovery-confirm-form").hidden = mode !== "reset";
  $("#auth-info").hidden = true; $("#recovery-request-error").hidden = true; $("#recovery-confirm-error").hidden = true;
  $("#auth-name-field").hidden = mode !== "register"; $("#register-note").hidden = mode !== "register";
  const needInvite = mode === "register" && state.registrationMode === "invite";
  if ($("#auth-invite-field")) $("#auth-invite-field").hidden = !needInvite;
  if ($("#auth-invite")) $("#auth-invite").required = needInvite;
  $("#auth-code-field").hidden = true; $("#auth-error").hidden = true;
  $("#auth-password").autocomplete = mode === "login" ? "current-password" : "new-password";
  $("#auth-password").minLength = mode === "register" ? 12 : 1;
  refreshPasswordHint();
  $("#auth-submit").textContent = mode === "login" ? "登录圆桌" : "创建账号";
}

async function useAuth(data) {
  if (state.user?.id !== data.user?.id) composerDrafts.reset();
  state.authVersion++; state.auth = data; state.user = data.user; state.recoveryScope = data.recovery_scope || null;
  if (data.registration_mode) state.registrationMode = data.registration_mode;
  if (!data.authenticated) { showAuth(); setAuthMode("login"); guestHome?.show(); return; }
  const version = state.authVersion;
  state.participantSelection = null;
  resetRoundOptions();
  try {
    const saved = JSON.parse(localStorage.getItem(`roundtable:participants:${data.user.id}`));
    if (Array.isArray(saved) && saved.length >= 1 && saved.length <= 3 && saved.every(id => typeof id === "string")) {
      state.participantSelection = saved;
    }
  } catch { /* Member selection also works without browser storage. */ }
  $("#auth-screen").hidden = true; $("#app-shell").hidden = false; $("#loading-screen").hidden = true;
  let collapsed = false;
  try { collapsed = localStorage.getItem(`roundtable:sidebar:${data.user.id}`) === "collapsed"; } catch {}
  document.body.classList.toggle("sidebar-collapsed", collapsed);
  syncSidebarFocus();
  $("#user-name").textContent = data.user.display_name || "我的账号"; $("#user-email").textContent = data.user.email || "";
  $("#user-avatar").textContent = (data.user.display_name || data.user.email || "你").slice(0, 1).toUpperCase();
  clearPasswordFields(); $("#auth-code").value = "";
  if (isMfaBlocked()) { await switchView("security"); return; }
  $("#message-input").disabled = true;
  try {
    await Promise.all([composerDrafts.load(), refreshWorkspace(), refreshCapabilities().catch(() => {})]);
    if (version !== state.authVersion) return;
    composerDrafts.restore(); await switchView("roundtable");
  } finally {
    if (version === state.authVersion) { $("#message-input").disabled = false; renderModelControls(); }
  }
  if (version !== state.authVersion || guestHome?.offer()) return;
  let previous; try { previous = sessionStorage.getItem(`roundtable:conversation:${state.user.id}`); } catch {}
  if (previous && state.conversations.some((item) => item.id === previous)) await openConversation(previous);
}

async function refreshWorkspace() {
  const version = ++state.workspaceVersion;
  const [projectData, conversationData] = await Promise.all([api("/api/projects"), api("/api/conversations?summary=1")]);
  if (version !== state.workspaceVersion) return;
  state.projects = projectData.projects || []; state.conversations = conversationData.conversations || [];
  renderProjectChoices();
  renderConversationList();
}

function renderProjectChoices() {
  const selection = state.conversation ? state.conversation.project_id : $("#composer-project").value;
  $("#composer-project").replaceChildren(el("option", { value: "", text: "未归入项目" }), ...state.projects.map((item) => el("option", { value: item.id, text: item.title })));
  if (state.projects.some((item) => item.id === selection)) $("#composer-project").value = selection;
  renderProjectTitle();
}

function renderProjectTitle() {
  const project = $("#composer-project");
  const title = project.value ? project.selectedOptions[0]?.textContent : "";
  $("#project-title").hidden = !title;
  $("#project-title").textContent = title || "";
  $("#project-title").title = title || "";
}

const chatOrganizer = window.RoundtableOrganization.create({
  $, el, api, state, openForm, showToast, renderList: renderConversationList, refresh: refreshWorkspace, renderProjectChoices,
  afterForm: action => { afterDialog = action; }
});

function renderConversationList() {
  const list = $("#conversation-list");
  const regular = [], pinned = [];
  for (const item of state.conversations) (item.pinned ? pinned : regular).push(item);
  $("#sidebar-pinned").hidden = !pinned.length;
  $("#pinned-list").replaceChildren(...conversationLinks(pinned));
  $("#sidebar-chats").hidden = !regular.length;
  list.replaceChildren(...conversationLinks(regular));
  const projects = $("#sidebar-projects");
  const grouped = new Map();
  for (const chat of state.conversations) {
    if (!chat.project_id) continue;
    if (!grouped.has(chat.project_id)) grouped.set(chat.project_id, []);
    grouped.get(chat.project_id).push(chat);
  }
  const expanded = new Set([...projects.querySelectorAll("details[open]")].map(row => row.dataset.id));
  projects.replaceChildren(...state.projects.map(project => {
    const row = el("details", {class: "project-group", dataset: {id: project.id}});
    row.open = expanded.has(project.id);
    const summary = el("summary", {title: project.title}, el("span", {text: project.title, dir: "auto"}));
    summary.prepend($(".sidebar-actions .nav-icon").cloneNode(true));
    const start = button("新对话", () => newConversation({projectId: project.id}), "conversation-item project-start");
    row.append(summary, start, ...conversationLinks(grouped.get(project.id) || []));
    return row;
  }));
}
function searchText(className, text, query) {
  const line = el("span",{class:className,dir:"auto"});
  const match = query && searchPattern(query).exec(text);
  if (!match) line.textContent = text;
  else line.append(text.slice(0,match.index),el("mark",{text:match[0],class:query.length<=8?"short-match":""}),
    text.slice(match.index+match[0].length));
  return line;
}
function searchPattern(text) {
  return new RegExp(text.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&"),"iu");
}
function conversationLinks(items, fromSearch = false, query = "") {
  return items.map((item) => {
    const entry = button(item.title || "新对话", () => {
      if (fromSearch) $("#chat-search-dialog").close();
      return openConversation(item.id,fromSearch && item.match ? {id:item.match.id,query} : null);
    }, `conversation-item${state.conversation?.id === item.id ? " selected" : ""}`);
    entry.title = item.title || "新对话";
    if (state.conversation?.id === item.id) entry.setAttribute("aria-current", "page");
    if (!fromSearch) return chatOrganizer.wrap(entry, item);
    entry.replaceChildren(searchText("search-title",entry.title,query));
    if (item.match) {
      const who = item.match.role === "user" ? "你" : "圆桌";
      entry.append(searchText("search-excerpt",who + " · " + item.match.excerpt,query));
    }
    return entry;
  });
}
let searchTimer, searchController, searchVersion = 0;
function updateChatSearch(event) {
  clearTimeout(searchTimer);
  searchController?.abort();
  const version = ++searchVersion;
  const input = $("#conversation-search"), results = $("#search-results");
  const status = $("#search-status");
  $("#search-clear").hidden = !input.value;
  status.textContent = "";
  results.scrollTop = 0;
  if (event?.isComposing) {results.replaceChildren(); return;}
  const query = input.value.trim();
  if (!query) {
    results.replaceChildren();
    const recent = state.conversations.slice(0,12);
    for (const [label,items] of [["置顶",recent.filter(c=>c.pinned)],["最近对话",recent.filter(c=>!c.pinned)]]) {
      if (items.length) results.append(el("p",{class:"search-group",text:label}),...conversationLinks(items,true));
    }
    if (!recent.length) results.append(el("p", {class:"search-note", text:"还没有历史对话"}));
    status.textContent = recent.length ? "显示 " + recent.length + " 条对话" : "还没有历史对话";
    return;
  }
  results.replaceChildren();
  searchTimer = setTimeout(async () => {
    searchController = new AbortController();
    try {
      results.replaceChildren(el("p",{class:"search-note",text:"正在搜索…"}));
      const data = await api("/api/conversations/search", {method:"POST",body:{q:query},signal:searchController.signal});
      if (version !== searchVersion || !$("#chat-search-dialog").open) return;
      status.textContent = data.conversations.length ? "显示 " + data.conversations.length + " 条匹配的对话" :
        "没有找到相关对话，试试更短的关键词。";
      results.replaceChildren(...(data.conversations.length ? conversationLinks(data.conversations,true,query)
        : [el("p", {class:"search-note", text:status.textContent})]));
    } catch {
      if (version !== searchVersion || !$("#chat-search-dialog").open) return;
      status.textContent = "搜索未完成，请重新输入。";
      results.replaceChildren(el("p", {class:"search-note", text:status.textContent}));
    }
  }, 140);
}
function openChatSearch() {
  if (!state.user || isMfaBlocked() || document.querySelector("dialog[open]")) return;
  closeSidebar();
  $("#conversation-search").value = "";
  $("#chat-search-dialog").showModal();
  updateChatSearch();
  $("#conversation-search").focus();
}

function hasTeamConsent() {
  return Boolean(state.aiConsentFor) && state.aiConsentFor === modelIdentity();
}
function acknowledgesReport(text) {
  const task = currentTask();
  const run = task?.runs?.[0], decision = run?.decision;
  if (task?.status !== "completed" || !decision?.acknowledgements) return false;
  if (run.source_revision ? run.source_revision !== state.conversation?.sources_revision : state.conversation?.sources_count) return false;
  const last = state.messages.findLast(message => message.role === "assistant" && !message.superseded_by);
  return last?.id === decision.result_message_id && decision.acknowledgements.includes(text.trim().replace(/[。.!！~～]+$/u, "").trim().toLowerCase());
}
function selectedMembers() {
  const team = state.capabilities?.team;
  const ids = state.participantSelection ?? team?.default_member_ids ?? [];
  return (team?.members || []).filter(member => member.ready && ids.includes(member.id));
}
// A draft keeps its mode per tab, while another tab or a connection change
// can leave just one model available. Use the visible mode for consent, too.
function effectiveDiscussionMode(count, preference = state.discussionMode || "auto") {
  return count === 1 && ["roundtable", "deep"].includes(preference) ? "auto" : preference;
}
function minimumModels(mode) {
  if (mode === "files" && state.capabilities?.team?.solo_files && !state.conversation?.acceptance_cases?.length) return 1;
  return mode && mode !== "text" ? 2 : 1;
}
function soloFiles(mode = state.deliveryMode) {
  return mode === "files" && minimumModels(mode) === 1 && selectedMembers().length === 1;
}
function selectedTeamReady(mode = state.deliveryMode) {
  return Boolean(state.capabilities?.team?.revision) && selectedMembers().length >= minimumModels(mode);
}
function needsModelSetup(mode = state.deliveryMode) {
  const team = state.capabilities?.team;
  return !team?.revision || (team.members || []).filter(member => member.ready).length < minimumModels(mode);
}
function teamSetupHint(mode = state.deliveryMode) {
  const team = state.capabilities?.team;
  if (!team) return state.capabilityError || "正在读取模型状态。";
  if (!team.revision && team.notice && team.decision_hint === team.notice) return team.notice;
  if (!(team.members || []).some(member => member.ready)) return "请先连接一个模型。";
  if (mode && mode !== "text") return "文件协作需要至少两个模型。可再选一个，或改为文字回答。";
  return team.revision ? "请选择至少一个可用的模型。" : "连接未配置完整，请检查模型设置。";
}
function activeHourlyBudget() {
  const budget = state.capabilities?.hourly_budget;
  return budget && Date.parse(budget.resets_at) > Date.now() ? budget : null;
}
function chatAvailable(mode = state.deliveryMode) {
  return selectedTeamReady(mode) && activeHourlyBudget()?.remaining !== 0;
}
function prioritizeModel(provider) {
  const group = $("#participant-options");
  const rows = Array.from(group.children).sort((a, b) => a.dataset.index - b.dataset.index);
  const matches = rows.filter(row => row.dataset.provider === provider && !row.querySelector("input").disabled);
  const order = [...matches, ...rows.filter(row => !matches.includes(row))];
  // Keep keyboard and visual order in sync. Restore the original order on
  // dismissal, without replacing focused controls during routine refreshes.
  if (order.some((row, i) => row !== group.children[i])) group.replaceChildren(...order);
  return matches[0]?.querySelector("input");
}
function showMissingModel(provider) {
  const note = $("#participant-alert");
  const missing = provider && !selectedMembers().some(member => member.provider === provider);
  let preferred;
  if (missing || note.dataset.provider) {
    $(".participant-picker legend").classList.toggle("sr-only", Boolean(missing));
    preferred = prioritizeModel(missing ? provider : null);
  }
  note.hidden = !missing;
  if (!missing) {
    note.textContent = "";
    delete note.dataset.provider;
    return;
  }
  note.dataset.provider = provider;
  const message = preferred ? `${providerName(provider)} 未选中，请勾选或修改点名。`
    : `${providerName(provider)} 暂不可用，请修改点名或检查模型设置。`;
  if (note.textContent !== message) note.textContent = message;
  return preferred;
}
function showParticipantCount(row, attemptedCount) {
  const note = $("#participant-count-note");
  $("#participant-options .selection-limit")?.classList.remove("selection-limit", "tight-limit");
  if (!row) {
    const description = note.dataset.description || "";
    if (note.textContent !== description) note.textContent = description;
    return;
  }
  const belowMinimum = attemptedCount === 0;
  note.textContent = belowMinimum ? "请至少保留一个模型" : "最多选 3 个模型，请先取消一个";
  // A short list can show the reason in the usual footer. On a longer
  // list, keep the one live region beside the model the user just tried.
  const popup = row.closest("#mode-menu") || row.closest(".team-popover");
  const fits = () => note.getBoundingClientRect().bottom - row.getBoundingClientRect().top <= popup.clientHeight;
  if (!fits() || note.getBoundingClientRect().bottom > popup.getBoundingClientRect().bottom) {
    row.classList.add("selection-limit");
    if (!fits()) {
      row.classList.add("tight-limit");
      note.textContent = belowMinimum ? "至少选 1 个模型" : "最多选 3 个模型";
    }
  }
  note.scrollIntoView({block: "nearest"});
  row.scrollIntoView({block: "nearest"});
}
function clearPickerFeedback() {
  showMissingModel();
  showParticipantCount();
}
function providerLabels(members) {
  const counts = new Map();
  for (const {provider} of members) counts.set(provider, (counts.get(provider) || 0) + 1);
  return Array.from(counts, ([provider, count]) =>
    providerName(provider) + (count > 1 ? ` ×${count}` : ""));
}
function renderParticipantOptions(locked) {
  const group = $("#participant-options");
  const team = state.capabilities?.team;
  const members = team?.members || [];
  const run = currentTask()?.runs?.[0];
  const frozen = locked && ["queued", "running", "awaiting_input"].includes(run?.status) && run.decision?.selected_members;
  const listed = frozen?.length ? frozen : members;
  const roster = frozen?.length ? frozen : selectedMembers();
  const selected = roster.map(member => member.id);
  const names = $("#team-names");
  const labels = providerLabels(roster);
  names.textContent = labels.join(" + ") || "选择模型";
  names.dataset.count = String(roster.length);
  $("#team-short").textContent = roster.length > 1 ? roster.length + " 个模型" : "";
  names.title = roster.map(member => `${providerName(member.provider)} · ${member.model}`).join("、") || "选择模型";
  const description = labels.length < roster.length ? names.title : labels.join("、");
  $("#team-picker > summary").setAttribute("aria-label", "选择模型" + (description ? "，" + description : ""));
  const signature = JSON.stringify(listed);
  if (group.dataset.signature !== signature) {
    group.replaceChildren(...listed.map((member, index) => el("label", {
      class: "participant-option", dataset: {index, provider: member.provider},
    }, [
      el("input", {type: "checkbox", class: "sr-only", value: member.id}),
      teamChatAvatar(member.provider),
      el("span", {class: "participant-details"}, [
        el("strong", {text: providerName(member.provider)}),
        el("span", {class: "participant-model", text: [member.model, member.ready === false && "待验收"].filter(Boolean).join(" · ")})
      ]),
      el("span", {class: "picker-check", "aria-hidden": "true"}),
    ])));
    group.dataset.signature = signature;
  }
  group.querySelectorAll("input").forEach(input => {
    input.checked = selected.includes(input.value);
    input.disabled = locked || !members.find(member => member.id === input.value)?.ready;
  });
  const note = $("#participant-count-note");
  note.dataset.description = !members.length || (!locked && needsModelSetup("text"))
    ? teamSetupHint("text")
    : locked ? "本轮模型已确定" : selected.length === 1 ? "一个模型用 Low，选择多个模型可讨论" : `已选 ${selected.length} 个模型 · 最多 3 个`;
  showParticipantCount();
  const missing = $("#participant-alert").dataset.provider;
  if (missing) showMissingModel(locked ? "" : missing);
}
$("#participant-options").addEventListener("change", event => {
  const input = event.target;
  if (input.type !== "checkbox" || input.disabled) return;
  const group = event.currentTarget;
  const row = input.closest(".participant-option");
  // A WebKit tap on a label may toggle the checkbox without moving focus.
  // Keep arrow keys and Escape attached to the visible picker.
  if (document.activeElement !== input) input.focus({preventScroll:true});
  const ids = Array.from(group.querySelectorAll("input:checked"))
    .sort((a, b) => a.parentElement.dataset.index - b.parentElement.dataset.index)
    .map(item => item.value);
  if (!ids.length || ids.length > 3) {
    input.checked = !input.checked;
    showParticipantCount(row, ids.length);
    return;
  }
  const shown = effectiveDiscussionMode(selectedMembers().length);
  const missing = $("#participant-alert").dataset.provider;
  state.participantSelection = ids;
  const next = effectiveDiscussionMode(ids.length, shown);
  if (next !== state.discussionMode) {
    state.discussionMode = next;
    rememberRoundOptions();
  }
  try { localStorage.setItem(`roundtable:participants:${state.user.id}`, JSON.stringify(ids)); } catch {}
  state.aiConsentFor = null; closeAiConsent(); renderModelControls();
  if (missing && !$("#participant-alert").dataset.provider) modePicker.close(true);
  // Removing a limit message can move the newly selected row above the viewport.
  else row.scrollIntoView({block: "nearest"});
});
function modelIdentity() {
  const revision = state.capabilities?.team?.revision; const cases = state.conversation?.acceptance_cases || [];
  const members = selectedMembers();
  return revision ? JSON.stringify([revision, state.deliveryMode === "text" ? "decision_v1" : "adaptive", state.deliveryMode, members.map(member => member.id), cases,
    ...(state.deliveryMode === "text" ? [effectiveDiscussionMode(members.length)] : []),
    ...(state.deliveryMode === "text" && state.roundSourcesOnly ? ["round_sources_only"] : []),
    ...(pauseRoundMemory() ? ["pause_memory"] : []),
    ...(state.conversation?.sources_count ? [state.conversation.id, state.conversation.sources_revision] : []),
    ...(cases.length ? [state.conversation?.id, currentTask()?.id || null, currentTask()?.goal || ""] : [])]) : "";
}
function deliveryLimit(mode = state.deliveryMode) {
  if (soloFiles(mode)) return 1;
  if (mode === "text") {
    const configured = state.capabilities?.team?.decision_max_calls;
    return Number.isInteger(configured) && configured > 0 ? configured : 14;
  }
  const configured = state.capabilities?.team?.adaptive_modes?.find((item) => item.id === (mode === "files" ? "files" : "text"))?.max_calls;
  return Number.isInteger(configured) && configured > 0 ? configured : mode === "files" ? 10 : 8;
}
function setDeliveryMode(mode) {
  mode = ["files", "text_adaptive"].includes(mode) ? mode : "text";
  if (mode !== state.deliveryMode) { state.aiConsentFor = null; closeAiConsent(); }
  state.deliveryMode = mode;
}
function setRequestedDeliveryMode(content) {
  const previousFiles = allTeamRuns()[0]?.delivery_mode === "files" &&
    !window.RoundtableDelivery.scopeLimits(content, $("#message-input").dataset).noHistory;
  const mode = state.conversation?.acceptance_cases?.length
    ? "files" : window.RoundtableDelivery.requestedMode(content, previousFiles);
  setDeliveryMode(mode);
}
function restoreConversationMode() {
  const task = currentTask();
  const run = task?.runs?.[0];
  if (run && (task.status !== "waiting" || run.status === "awaiting_input")) {
    setDeliveryMode(run.delivery_mode === "files" ? "files" : run.workflow === "decision_v1" ? "text" : "text_adaptive");
  } else {
    setRequestedDeliveryMode(task?.goal || "");
  }
}
function providerName(provider) { return ({ deepseek: "DeepSeek", kimi: "Kimi", qwen: "千问", gateway: "AI Gateway" })[provider] || provider || "未配置服务"; }
let hourlyBudgetTimer;
function applyCapabilities(data) {
  const previous = modelIdentity(); state.capabilities = data; state.capabilityError = "";
  // A switched key source or a rotated key can invalidate the saved selection.
  if (state.participantSelection && !selectedMembers().length) state.participantSelection = null;
  if (previous !== modelIdentity()) { state.aiConsentFor = null; }
  clearTimeout(hourlyBudgetTimer);
  const budget = activeHourlyBudget();
  if (budget) {
    hourlyBudgetTimer = setTimeout(() => {
      if (state.user && state.capabilities === data) renderModelControls();
    }, Date.parse(budget.resets_at) - Date.now() + 1);
  }
  renderModelControls();
}
async function refreshCapabilities() {
  const version = ++state.capabilityVersion;
  try { const data = await api("/api/capabilities"); if (version === state.capabilityVersion) applyCapabilities(data); return data; }
  catch (error) { if (version === state.capabilityVersion) { state.capabilities = null; state.capabilityError = "暂时无法读取团队状态，请在对话设置中刷新连接。"; state.aiConsentFor = null; renderModelControls(); } throw error; }
}
let lastTypedMode = null;
function renderModelControls(trigger) {
  const team = state.capabilities?.team;
  const pending = Boolean(state.activeReply) && state.activeReply.conversationId === state.conversation?.id;
  const task = currentTask(); const run = task?.runs?.[0];
  const waiting = run?.status === "awaiting_input" && !state.replyFeedback[state.conversation?.id]?.briefStale;
  const lookupOnly = waiting && lookupOnlyWait(run);
  const running = pending || task?.status === "running" || lookupOnly;
  const clarifying = waiting && !lookupOnly;
  const budgetWait = clarifying && run.decision?.waiting_for_budget;
  const unresolved = Boolean(pendingSubmission(state.conversation?.id));
  const draftText = composerText();
  const draft = window.RoundtableText.tooLong(draftText, window.RoundtableText.messageLimit) ? "" : draftText.trim();
  const textRound = draft ? !state.conversation?.acceptance_cases?.length &&
    window.RoundtableDelivery.requestedMode(draft, run?.delivery_mode === "files") === "text" : state.deliveryMode === "text";
  const previewMode = textRound ? "text" : "files";
  const available = chatAvailable(previewMode);
  if (state.pendingConsent && (state.pendingConsent !== modelIdentity() || running || !chatAvailable())) closeAiConsent();
  const sourceState = sourcesUI?.getState();
  const sourcesBusy = Boolean(sourceState?.busy);
  // Consecutive edits to a nonempty draft need no roster or history
  // updates. Every other render (including poll, picker, source and
  // conversation changes) invalidates this shortcut. Never cache text.
  const typingMode = trigger === "typing" && draft && $("#message-input").value.trim() && !running && !waiting && !unresolved &&
    !state.activeSave && !sourcesBusy && !state.pendingConsent && !interjectionDraft() && !interjectionRun()
    ? previewMode : null;
  const unchanged = typingMode && lastTypedMode === typingMode;
  lastTypedMode = typingMode;
  if (unchanged) {
    const limit = window.RoundtableText.messageLimit;
    if (draftText.length >= limit * 0.9 || !$("#composer-count").hidden) renderComposerLimit(limit);
    return;
  }
  renderParticipantOptions(running || Boolean(state.activeSave) || unresolved || clarifying);
  $("#home-team").hidden = Boolean(state.conversation) || !needsModelSetup("text") || (!team && !state.capabilityError);
  const roster = selectedMembers();
  const retry = document.querySelector("#messages [data-repeat-run]");
  if (retry?.dataset?.repeatRun) {
    retry.hidden = retry.dataset.repeatRun !== run?.id || !canSwitchAnswer(run, roster);
    retry.disabled = Boolean(running || unresolved || sourcesBusy || state.activeSave || state.pendingConsent);
  }
  const names = roster.map(member => roster.filter(other => other.provider === member.provider).length > 1
    ? [providerName(member.provider), member.model].filter(Boolean).join(" · ") : providerName(member.provider));
  $("#home-team-settings").textContent = names.length ? "已就绪 · " + names.join("、") + " · 去配置" : "配置模型";
  if ($("#composer-options-label")) $("#composer-options-label").textContent = names.length ? names.join(" · ") : "讨论成员";
  $("#starter-prompts").hidden = Boolean(state.conversation || $("#message-input").value || $("#message-input").disabled || state.activeSave);
  if ($("#starter-prompts").hidden && $("#prompt-menu")?.open) $("#prompt-menu").open = false;
  if (!$("#chat-empty").hidden) {
    const count = state.conversation?.included_sources_count || 0;
    const slides = count && sourceState?.revision === state.conversation.sources_revision &&
      sourceState?.sources?.some(source => source.included && source.metadata?.format === "pptx");
    $("#material-summary").hidden = Boolean(slides);
    $("#material-presentation").hidden = !slides;
    $("#opening-title").textContent = count ? (count > 1 ? "想用这些材料做什么？" : "想用这份材料做什么？") : "今天想完成什么？";
    $("#material-compare").hidden = count < 2;
    const original = count === 1 && sourceState?.revision === state.conversation?.sources_revision
      ? sourceState?.sources?.find(source => source.included) : null;
    const output = original && window.RoundtableCopies?.outputFormat(original.name);
    const revise = $("#material-revise");
    if (revise) {
      revise.hidden = !output;
      if (output) revise.dataset.prompt = window.RoundtableCopies.revisionPrompt(output);
      else delete revise.dataset.prompt;
    }
    $("#material-prompts").hidden = !count || Boolean($("#message-input").value || $("#message-input").disabled || state.activeSave || sourcesBusy);
  } else $("#material-prompts").hidden = true;
  const scope = $("#round-sources-only");
  scope.parentElement.hidden = !textRound && !state.roundSourcesOnly;
  scope.disabled = running || Boolean(state.activeSave) || unresolved || clarifying;
  const mode = $("#discussion-mode");
  const visibleLabel = () => mode.parentElement.hidden ? "" : mode.textContent;
  const previousLabel = visibleLabel();
  mode.parentElement.hidden = !textRound || !selectedTeamReady("text") || running || clarifying;
  mode.disabled = scope.disabled;
  mode.value = effectiveDiscussionMode(roster.length);
  modePicker.set(mode, "回答方式", window.RoundtablePicker.modes(roster.length), names.join(" + "));
  // Fit the draft before painting a wider label, including automatic changes
  // when the roster drops to one model or the question becomes a file task.
  if (draft && previousLabel !== visibleLabel()) resizeComposer();
  scope.checked = run && ["queued", "running", "awaiting_input"].includes(run.status)
    ? Boolean(run.decision?.round_sources_only) : Boolean(state.roundSourcesOnly);
  const shortcut = $("#scope-toggle");
  shortcut.hidden = !textRound || scope.disabled;
  shortcut.setAttribute("aria-pressed", String(scope.checked));
  shortcut.title = scope.checked ? "恢复按需检索，保留单独的记忆设置" : "仅用本次对话和所选资料，暂停联网与记忆";
  shortcut.setAttribute("aria-label", shortcut.title);
  renderProjectTitle();
  const memory = $("#pause-memory");
  memory.disabled = scope.disabled || scope.checked;
  memory.checked = run && ["queued", "running", "awaiting_input"].includes(run.status)
    ? Boolean(run.decision?.pause_memory || run.decision?.round_sources_only) : pauseRoundMemory();
  renderClarificationPrompt(clarifying, run);
  $("#message-input").placeholder = budgetWait ? "需要时，可更新你的回答…" : clarifying ? "写下你的回答…" :
    window.matchMedia("(max-width:360px)").matches ? "问问圆桌" : "提问、写作或检查初稿";
  $("#connection-summary").textContent = state.capabilityError || team?.notice || (team ? "团队仍需完成模型连接与验收。" : "正在读取团队状态。");
  $("#availability-text").textContent = budgetWait ? "回答已保存，额度恢复后可以继续。" : clarifying ? "回答或跳过后，会按本轮已确认的额度继续。" : running ? "后台处理本轮任务 · 停止后可继续发送" : state.capabilityError || (available ? (hasTeamConsent() ? `本轮最多 ${deliveryLimit()} 次模型调用` : "发送前确认参与成员和调用额度") : team?.configured ? "模型待验收 · 可先保存需求" : team ? "AI 未配置 · 可先保存需求" : "读取团队状态中…");
  if (!running && !clarifying && team && !selectedTeamReady(previewMode)) {
    $("#availability-text").textContent = teamSetupHint(previewMode) + " 可先保存问题。";
    $("#message-input").placeholder = "写下问题或任务，可先保存";
  }
  const actionLabel = budgetWait ? "更新回答并继续" : clarifying ? "回答后继续" : running ? "协作中" : task?.status === "paused" ? "保存补充" : available ? "发送前确认" : "保存问题";
  $("#send-message").setAttribute("aria-label", actionLabel); $("#send-message").title = actionLabel;
  $("#composer-hint").textContent = `Enter ${actionLabel} · Shift + Enter 换行`;
  if ($("#send-label")) $("#send-label").textContent = state.activeSave ? "保存中…" : actionLabel;
  $("#send-message").disabled = Boolean(state.activeSave) || running || unresolved || sourcesBusy || !$("#message-input").value.trim();
  $("#delete-conversation").disabled = running || unresolved || Boolean(state.activeSave);
  $("#composer").setAttribute("aria-busy", String(Boolean(state.activeSave)));
  const editReason = messageEditBlockedReason();
  document.querySelectorAll(".message-edit-action").forEach((edit) => {
    edit.setAttribute("aria-disabled", String(Boolean(editReason)));
    edit.title = editReason || "编辑消息";
  });
  renderInterjectionControls();
  renderComposerLimit(clarifying || interjectionRun() ? window.RoundtableText.supplementLimit : window.RoundtableText.messageLimit);
  // Keep sending available for new facts while the team is working.
  const canStop = task?.status === "running" && !waiting && !state.activeSave;
  $("#stop-round").hidden = !canStop || Boolean($("#message-input").value.trim());
  if ($("#review-dialog").open) answerReviews.refresh();
  const budget = activeHourlyBudget();
  if (!running && !clarifying && selectedTeamReady(previewMode) && budget && budget.remaining < deliveryLimit()) {
    const when = new Date(budget.resets_at).toLocaleTimeString("zh-CN", {hour: "2-digit", minute: "2-digit"});
    $("#availability-text").textContent = budget.remaining
      ? `本小时还可调用 ${budget.remaining} 次，${when} 恢复。较长的讨论可能提前结束。`
      : `本小时调用次数已用完，${when} 恢复。现在发送会先保存问题。`;
  }
  $("#availability-text").hidden = (!running && !clarifying && task?.status === "waiting" && !selectedTeamReady())
    || (available && !running && !clarifying && !state.capabilityError && !(budget && budget.remaining < deliveryLimit()));
  renderAcceptanceControls(running);
  sourcesUI?.setContext({conversationId: state.view === "roundtable" ? state.conversation?.id || null : null,
    allowDraft: Boolean(state.user && state.view === "roundtable"),
    projectId: $("#composer-project").value, revision: state.conversation?.sources_revision,
    running: running || Boolean(state.activeSave), blocked: isMfaBlocked()});
  renderReplyFeedback();
}
function acceptanceContextCurrent(context) {
  return Boolean(state.user) && context.authVersion === state.authVersion && context.viewVersion === state.viewVersion && state.view === "roundtable" && context.conversationId === state.conversation?.id;
}
function renderAcceptanceControls(running = currentTask()?.status === "running") {
  $("#acceptance-controls").hidden = state.deliveryMode !== "files";
  $("#acceptance-open").disabled = !state.conversation || running || Boolean(state.activeSave);
  const cases = state.conversation?.acceptance_cases || [];
  const known = state.acceptanceStatus;
  const unavailable = known && acceptanceContextCurrent(known) && known.revision === state.conversation?.acceptance_revision && known.available === false;
  $("#acceptance-summary").textContent = !state.conversation ? "先保存需求" : cases.length
    ? `${cases.length} 个用例 · ${unavailable ? "环境待准备" : "已保存"}${running ? " · 本轮已锁定" : ""}`
    : "可选 · Python 输入输出用例";
  const editor = state.acceptanceEditor;
  if (editor && acceptanceContextCurrent(editor)) syncAcceptanceEditorControls(editor);
}
function closeAcceptanceEditor() {
  state.acceptanceEditor = null;
  $("#acceptance-dialog").close();
  $("#acceptance-cases").replaceChildren();
}
function acceptanceEditorCurrent(editor) {
  return state.acceptanceEditor === editor && acceptanceContextCurrent(editor) && $("#acceptance-dialog").open;
}
function syncAcceptanceEditorControls(editor) {
  const running = currentTask()?.status === "running" || state.activeReply?.conversationId === editor.conversationId;
  const disabled = editor.loading || editor.saving || running;
  $("#acceptance-form").setAttribute("aria-busy", String(editor.loading || editor.saving));
  $("#acceptance-save").disabled = disabled || !editor.loaded || editor.conflict;
  $("#acceptance-save").textContent = editor.saving ? "保存中…" : "保存用例";
  $("#acceptance-add").disabled = disabled || !editor.loaded || editor.cases.length >= 5;
  $("#acceptance-close").disabled = editor.saving;
  $("#acceptance-cancel").disabled = editor.saving;
  $("#acceptance-reload").disabled = disabled;
  $("#acceptance-cases").querySelectorAll("textarea, button").forEach((node) => { node.disabled = disabled; });
  $("#acceptance-count").textContent = editor.loaded ? `${editor.cases.length} / 5 个用例` : "";
  if (running) $("#acceptance-environment").textContent = "团队正在协作，暂不能修改用例。请在本轮结束后重新打开。";
}
function renderAcceptanceEditor(editor) {
  $("#acceptance-cases").replaceChildren(...editor.cases.map((item, index) => {
    const remove = button("移除", () => {
      if (!acceptanceEditorCurrent(editor) || editor.saving || editor.loading || currentTask()?.status === "running") return;
      editor.cases.splice(index, 1); renderAcceptanceEditor(editor);
    }, "text-button");
    remove.setAttribute("aria-label", `移除用例 ${index + 1}`);
    return el("fieldset", { class: "acceptance-case" }, [
      el("legend", { text: `用例 ${index + 1}` }),
      el("div", { class: "acceptance-case-heading" }, [el("span", { text: "保留原文中的空格与换行" }), remove]),
      ...[["stdin", "标准输入"], ["expected_stdout", "预期标准输出"]].map(([key, label]) => {
        const id = `acceptance-${index}-${key}`; const countId = `${id}-count`;
        const input = el("textarea", { id, rows: 4, maxlength: 2000, spellcheck: "false", "aria-describedby": countId });
        input.value = item[key];
        const count = el("small", { id: countId, class: "acceptance-field-count", text: `${item[key].length} / 2,000 字符${item[key].endsWith("\n") ? " · 末尾有换行" : ""}` });
        input.addEventListener("input", () => { item[key] = input.value; count.textContent = `${item[key].length} / 2,000 字符${item[key].endsWith("\n") ? " · 末尾有换行" : ""}`; });
        return el("label", { for: id }, [label, input, count]);
      }),
    ]);
  }));
  if (!editor.cases.length) $("#acceptance-cases").append(notice("尚无用例。保存后，本对话将不设置用户输入输出验收。"));
  syncAcceptanceEditorControls(editor);
}
async function loadAcceptanceEditor(editor) {
  if (!acceptanceEditorCurrent(editor) || editor.loading || editor.saving) return;
  editor.loading = true; $("#acceptance-error").hidden = true; $("#acceptance-reload").hidden = true;
  $("#acceptance-environment").textContent = "正在读取已保存的用例与运行环境状态…";
  syncAcceptanceEditorControls(editor);
  try {
    const data = await api(`/api/conversations/${encodeURIComponent(editor.conversationId)}/acceptance-cases`);
    if (!acceptanceEditorCurrent(editor)) return;
    if (!Array.isArray(data.cases) || typeof data.revision !== "string") throw new Error("验收用例暂时无法读取，请重试。");
    const previous = modelIdentity();
    state.conversationRevision++;
    state.conversation = { ...state.conversation, acceptance_cases: data.cases, acceptance_revision: data.revision };
    if (previous !== modelIdentity()) { state.aiConsentFor = null; }
    state.acceptanceStatus = { conversationId: editor.conversationId, authVersion: editor.authVersion, viewVersion: editor.viewVersion, revision: data.revision, available: data.execution_available };
    editor.cases = data.cases.map((item) => ({ stdin: item.stdin, expected_stdout: item.expected_stdout }));
    editor.revision = data.revision; editor.loaded = true; editor.conflict = false;
    $("#acceptance-environment").textContent = data.execution_available === false
      ? "运行环境未准备好：可以保存标准，当前不会运行，也不能认定通过。保存用例不会调用模型。"
      : data.execution_available === true ? "运行环境可用。保存仅记录标准，不会调用模型或立即运行；下一轮多文件协作时按此版本验收。"
      : "保存仅记录标准，不会调用模型或立即运行。运行环境状态尚未确认，用例保持待运行。";
    renderAcceptanceEditor(editor); renderModelControls();
  } catch (error) {
    if (acceptanceEditorCurrent(editor)) { $("#acceptance-error").textContent = error.message || "暂时无法读取用例，请重试。"; $("#acceptance-error").hidden = false; $("#acceptance-reload").hidden = false; $("#acceptance-environment").textContent = "暂未读取到已保存的标准。"; }
  } finally { if (acceptanceEditorCurrent(editor)) { editor.loading = false; syncAcceptanceEditorControls(editor); } }
}
async function openAcceptanceEditor() {
  if (!state.conversation) { showToast("保存需求后可设置验收用例。"); return; }
  if (state.activeSave || state.activeReply?.conversationId === state.conversation.id || currentTask()?.status === "running") return;
  const editor = { conversationId: state.conversation.id, authVersion: state.authVersion, viewVersion: state.viewVersion, cases: [], revision: "", loaded: false, loading: false, saving: false, conflict: false };
  state.acceptanceEditor = editor; $("#acceptance-cases").replaceChildren(); $("#acceptance-dialog").showModal();
  await loadAcceptanceEditor(editor);
}
async function saveAcceptanceEditor(event) {
  event.preventDefault(); const editor = state.acceptanceEditor;
  if (!editor || !acceptanceEditorCurrent(editor) || editor.loading || editor.saving || !editor.loaded || editor.conflict || currentTask()?.status === "running" || state.activeReply?.conversationId === editor.conversationId) return;
  if (editor.cases.length > 5 || editor.cases.some((item) => item.stdin.length > 2000 || item.expected_stdout.length > 2000)) { $("#acceptance-error").textContent = "最多保存 5 个用例，每个输入和预期输出最多 2,000 字符。"; $("#acceptance-error").hidden = false; return; }
  editor.saving = true; $("#acceptance-error").hidden = true; syncAcceptanceEditorControls(editor);
  try {
    const data = await api(`/api/conversations/${encodeURIComponent(editor.conversationId)}/acceptance-cases`, { method: "PUT", body: { cases: editor.cases.map((item) => ({ stdin: item.stdin, expected_stdout: item.expected_stdout })), expected_revision: editor.revision } });
    if (!acceptanceEditorCurrent(editor)) return;
    if (data.conversation?.id !== editor.conversationId || !Array.isArray(data.cases) || typeof data.revision !== "string") throw new Error("保存结果暂时无法确认。请重新载入用例后检查。");
    state.conversationRevision++;
    state.conversation = { ...data.conversation, acceptance_cases: data.cases, acceptance_revision: data.revision };
    const available = typeof data.execution_available === "boolean" ? data.execution_available : state.acceptanceStatus?.available;
    state.acceptanceStatus = { conversationId: editor.conversationId, authVersion: editor.authVersion, viewVersion: editor.viewVersion, revision: data.revision, available };
    state.aiConsentFor = null;
    closeAcceptanceEditor(); renderModelControls();
    $("#acceptance-open").focus();
  } catch (error) {
    if (!acceptanceEditorCurrent(editor)) return;
    editor.conflict = error.status === 409;
    $("#acceptance-error").textContent = editor.conflict ? `${error.message || "用例已更新或团队正在协作。"} 本次修改仍保留；请重新载入已保存用例后再编辑。` : error.message || "用例暂未保存，本次修改仍保留，请重试。";
    $("#acceptance-error").hidden = false; $("#acceptance-reload").hidden = false;
  } finally { if (acceptanceEditorCurrent(editor)) { editor.saving = false; syncAcceptanceEditorControls(editor); } }
}
function renderClarificationPrompt(visible, run) {
  const prompt = $("#clarification-prompt");
  prompt.hidden = !visible;
  const input = $("#message-input");
  input.setAttribute("aria-describedby", (visible ? "clarification-heading clarification-questions " : "") +
    "quote-status composer-hint composer-count composer-length-note");
  if (!visible) return;
  const decision = run.decision || {};
  const questions = Array.isArray(decision.brief_draft?.questions)
    ? decision.brief_draft.questions.filter(question => typeof question === "string" && question.trim()) : [];
  const heading = decision.waiting_for_budget ? "等待额度恢复" : "等你补充";
  const text = decision.waiting_for_budget ? "额度恢复后，可以沿用已保存的回答继续原讨论。" : questions.join("\n") || "还有需要团队了解的条件吗？也可以跳过，直接继续讨论。";
  if ($("#clarification-heading").textContent !== heading) $("#clarification-heading").textContent = heading;
  if ($("#clarification-questions").textContent !== text) $("#clarification-questions").textContent = text;
}
let watchedRecovery, recoveryBudgetTimer;
function watchRecoveryReset(id, recovery, availability) {
  if (watchedRecovery === recovery) return;
  watchedRecovery = recovery;
  clearTimeout(recoveryBudgetTimer);
  if (availability?.limit !== "hour" || !recovery.budget?.resets_at) return;
  const reset = Date.parse(recovery.budget.resets_at);
  if (!Number.isFinite(reset)) return;
  recoveryBudgetTimer = setTimeout(() => {
    if (state.view === "roundtable" && state.conversation?.id === id && currentTask()?.runs?.[0]?.decision?.recovery === recovery) {
      reloadConversation(id).catch(() => showToast("未能更新调用额度，可点「刷新状态」再试。", true));
    }
  }, Math.max(0, reset - Date.now() + 1));
}
function renderResumeCard(run, availability) {
  const card = $("#resume-card"), details = $("#resume-saved");
  card.hidden = !run;
  if (!run) {
    if (card.dataset.run) {
      delete card.dataset.run;
      details.open = false;
      $("#resume-steps").replaceChildren();
      for (const node of card.querySelectorAll("h3, p, summary")) node.textContent = "";
    }
    return;
  }
  const recovery = run.decision.recovery, info = window.RoundtableDiscussion.resumeInfo(run);
  const key = run.id + "/" + recovery.revision;
  const blocked = availability.limit === "round" ? "本轮次数不足。可以在输入框发起新一轮讨论。" :
    availability.limit === "hour" ? (recovery.budget.resets_at ?
      dateText(recovery.budget.resets_at) + " 将重新检查额度。" : "当前每小时额度不足以继续。") : "";
  const lines = [
    ["#resume-heading", info.title], ["#resume-description", info.description],
    ["#resume-count", "查看已保存的 " + info.saved.length + " 步"],
    ["#resume-budget", availability.allowance], ["#resume-blocked", blocked],
  ];
  for (const [selector, text] of lines) {
    const node = $(selector);
    if (node.textContent !== text) node.textContent = text;
  }
  $("#resume-blocked").hidden = !blocked;
  if (card.dataset.run !== key) {
    card.dataset.run = key;
    details.open = false;
    details.hidden = !info.saved.length;
    $("#resume-steps").replaceChildren(...info.saved.map(text => el("li", {text})));
  }
}
function renderReplyFeedback() {
  const task = currentTask(); const id = state.conversation?.id; const pending = state.activeReply?.conversationId === id && Boolean(id);
  const feedback = id ? state.replyFeedback[id] : null;
  const unresolved = pendingSubmission(id);
  let text = feedback?.text || "";
  if (unresolved && !pending) text = "本次提交的回执尚未确认。请先核对状态；系统不会自动再次提交，已发出的请求可能使用额度。";
  const run = task?.runs?.[0];
  const waiting = run?.status === "awaiting_input" && !feedback?.briefStale;
  const recovery = run?.decision?.recovery;
  const availability = recovery && window.RoundtableDiscussion.recoveryAvailability(recovery);
  watchRecoveryReset(id, recovery, availability);
  const needsBrief = waiting && !lookupOnlyWait(run);
  if (waiting) text = feedback?.error ? text : run.decision?.waiting_for_budget ? "问题说明和回答已保存。额度恢复后可以继续原讨论。" : "";
  else if (task?.runs?.[0]?.status === "needs_review" && !text) text = "核验发现待修订项，可查看协作记录并补充要求。";
  else if (task?.status === "failed" && !text) text = task.runs?.[0]?.error || "本轮未完成。需求已保存，可查看记录后重新协作。";
  else if (task?.status === "waiting" && !text) {
    if (!selectedTeamReady()) {
      text = "问题已保存。" + teamSetupHint();
    } else {
      text = chatAvailable() ? "问题已保存，确认后即可开始。" : "问题已保存。额度恢复后，点下方按钮开始讨论。";
    }
  }
  const showResume = recovery && !pending && !unresolved;
  renderResumeCard(showResume ? run : null, availability);
  if (showResume) text = "";
  else if (run?.decision?.recovery_unavailable && !unresolved && !pending) {
    text = run.error + " " + run.decision.recovery_unavailable;
  }
  $("#reply-feedback").hidden = !text && !showResume;
  $("#reply-feedback-text").hidden = !text;
  if ($("#reply-feedback-text").textContent !== text) $("#reply-feedback-text").textContent = text;
  $("#reply-feedback").classList.toggle("has-error", !pending && (feedback?.error || task?.status === "failed"));
  $("#request-reply").hidden = waiting || Boolean(unresolved) || !task || !["waiting", "failed"].includes(task.status) || pending || !selectedTeamReady();
  $("#setup-saved-question").hidden = Boolean(recovery) || waiting || Boolean(unresolved) || pending || !["waiting", "failed"].includes(task?.status)
    || selectedTeamReady() || (!state.capabilities && !state.capabilityError);
  $("#setup-saved-question").textContent = needsModelSetup() ? "去配置模型" : "选择模型";
  $("#skip-clarification").hidden = !needsBrief;
  $("#skip-clarification").textContent = run?.decision?.waiting_for_budget ? "使用已保存的回答继续" : "跳过，继续讨论";
  $("#skip-clarification").disabled = Boolean(state.activeSave) || Boolean(state.activeReply) || Boolean(needsBrief && (state.teamChatSending.has(run.id) || interjectionDraft()?.receipt));
  $("#request-reply").textContent = feedback?.briefStale ? "重新整理问题" : task?.status === "failed" || feedback?.error ? "重新尝试" : "开始回答";
  $("#request-reply").disabled = !chatAvailable() || Boolean(state.activeSave) || Boolean(state.activeReply) || Boolean(sourcesUI?.getState().busy) || Boolean(unresolved);
  if (recovery) {
    $("#request-reply").hidden = pending || Boolean(unresolved);
    $("#request-reply").textContent = window.RoundtableDiscussion.resumeInfo(run).action;
    $("#request-reply").disabled = !availability.enabled || Boolean(state.activeReply || state.activeSave || sourcesUI?.getState().busy);
  }
  $("#retry-pending-submission").hidden = !unresolved || pending || !task || !["waiting", "failed"].includes(task.status) || task.id !== unresolved.body.expected_task;
  $("#retry-pending-submission").disabled = Boolean(state.activeSave) || Boolean(state.activeReply);
  $("#stop-waiting").hidden = true;
  $("#refresh-conversation").hidden = !id || (!recovery && !unresolved && (!task || !feedback?.error));
  $("#refresh-conversation").textContent = unresolved ? "核对提交状态" : "刷新状态";
  $("#refresh-conversation").disabled = Boolean(state.activeSave);
}
function stopReplyWaiting(reason) {
  if (state.memberMonitor) { clearReplyMonitoring(state.memberMonitor); state.memberMonitor = null; }
  const request = state.activeReply; if (!request) return;
  state.activeReply = null; clearReplyMonitoring(request);
  if (reason === "pause") state.replyFeedback[request.conversationId] = { text: "本轮已停止。已发出的调用可能仍计费，迟到结果不会写入。" };
  request.controller.abort();
}
function clearReplyMonitoring(request) {
  request.monitoringStopped = true;
  clearTimeout(request.timeout); clearTimeout(request.pollTimer); clearTimeout(request.pollTimeout);
  request.pollController?.abort();
}
function memberReplyPending(run) {
  return run?.status === "awaiting_input" && (run.discussion || []).some(item =>
    item.kind === "user" && ["mention_queued", "mention_running"].includes(item.status));
}
function lookupOnlyWait(run) {
  if (run?.status !== "awaiting_input" || run.workflow !== "decision_v1" || run.decision?.waiting_for_budget) return false;
  const draft = run.decision?.brief_draft;
  if (!(draft?.public_search_query || draft?.public_search_requested) || !Array.isArray(draft.questions) || draft.questions.length) return false;
  const saved = interjectionDraft();
  if (saved?.runId === run.id && saved.receipt) return false;
  return !(run.discussion || []).some(item => item.kind === "user" && ["pending", "mention_queued", "mention_running"].includes(item.status));
}
function monitoringCurrent(request) {
  return !request.monitoringStopped && replyContextCurrent(request) &&
    (request.memberOnly ? state.memberMonitor === request : state.activeReply === request);
}
function refreshActiveProgress() {
  for (const request of [state.activeReply, state.memberMonitor]) {
    if (!request?.submitted || !monitoringCurrent(request)) continue;
    renderWaitLine(currentTask()?.runs?.[0]);
    scheduleReplyPoll(request, !document.hidden && navigator.onLine !== false);
  }
}
function scheduleReplyPoll(request, immediate = false) {
  if (!request.submitted || !monitoringCurrent(request)) return;
  clearTimeout(request.pollTimer);
  if (request.pollController) {
    if (immediate) request.wakeOnFailure = true;
    return;
  }
  const run = currentTask()?.runs?.[0];
  const waitingForFirstReply = run?.workflow === "decision_v1" &&
    !(run.discussion || []).some(item => item.kind === "assistant" && item.content);
  const finishing = (run?.steps || []).some(step => step.role === "synthesizer" && step.status === "running");
  const quick = request.memberOnly || waitingForFirstReply || finishing || run?.decision?.response_kind === "direct_member";
  const delay = window.RoundtableTiming.pollDelay({
    quick, hidden: document.hidden, online: navigator.onLine, failures: request.pollFailures, immediate,
  });
  request.pollTimer = setTimeout(async () => {
    if (!monitoringCurrent(request)) return;
    const revision = state.conversationRevision;
    request.pollController = new AbortController();
    request.pollTimeout = setTimeout(() => request.pollController?.abort(), 10000);
    try {
      let version = null, snapshot = null;
      if (request.runId) {
        const query = new URLSearchParams({include:"conversation"});
        if (request.progressVersion) query.set("since", request.progressVersion);
        const progress = await api(`/api/conversations/${encodeURIComponent(request.conversationId)}/runs/${encodeURIComponent(request.runId)}/status?${query}`, { signal: request.pollController.signal });
        if (!monitoringCurrent(request) || revision !== state.conversationRevision) return;
        version = progress.version;
        snapshot = progress.snapshot;
        if (version && version === request.progressVersion && (request.memberOnly || progress.task_status === "running")) {
          request.pollFailures = 0;
          if (state.replyFeedback[request.conversationId]?.pollError) { delete state.replyFeedback[request.conversationId]; renderReplyFeedback(); }
          return;
        }
      }
      // Older servers return just a status token during a rolling upgrade.
      const data = snapshot || await api(`/api/conversations/${encodeURIComponent(request.conversationId)}`, { signal: request.pollController.signal });
      if (!monitoringCurrent(request) || revision !== state.conversationRevision) return;
      if (data.conversation?.id !== request.conversationId || !Array.isArray(data.messages) || !Array.isArray(data.tasks)) {
        throw new Error("无法确认本次对话的进度。");
      }
      state.conversation = data.conversation; state.messages = data.messages || []; state.tasks = data.tasks || [];
      request.progressVersion = version;
      request.pollFailures = 0;
      if (state.replyFeedback[request.conversationId]?.pollError) delete state.replyFeedback[request.conversationId];
      if (request.memberOnly ? !memberReplyPending(currentTask()?.runs?.[0]) : currentTask()?.status !== "running") {
        clearReplyMonitoring(request);
        if (request.memberOnly) state.memberMonitor = null; else state.activeReply = null;
        renderChat(true); renderConversationList(); resumeReplyMonitoring();
        if (!$("#artifacts-panel").hidden) await loadConversationArtifacts();
        void refreshWorkspace().catch(() => {});
        void refreshCapabilities().catch(() => {});
        return;
      }
      renderChat(true);
    } catch {
      if (!monitoringCurrent(request)) return;
      request.pollFailures = (request.pollFailures || 0) + 1;
      if (request.pollFailures >= 2 && navigator.onLine !== false) {
        state.replyFeedback[request.conversationId] = { text: "进度连接暂时中断，正在重连。不会重复提交任务。", error: true, pollError: true };
        renderReplyFeedback();
      }
    }
    finally {
      clearTimeout(request.pollTimeout);
      request.pollController = null;
      const retryNow = request.wakeOnFailure && request.pollFailures > 0;
      request.wakeOnFailure = false;
      if (monitoringCurrent(request)) scheduleReplyPoll(request, retryNow);
    }
  }, delay);
}
function resumeReplyMonitoring() {
  if (state.view !== "roundtable" || !state.conversation || state.activeReply) return;
  const task = currentTask();
  const latest = task?.runs?.[0];
  const feedback = state.replyFeedback[state.conversation.id];
  if (lookupOnlyWait(latest) && !state.activeSave && !feedback?.briefStale && !feedback?.lookupResumeFailed && !pendingSubmission(state.conversation.id)) {
    void submitClarification("", null, {resumeLookupOnly: true});
    return;
  }
  const memberOnly = memberReplyPending(latest);
  if (state.memberMonitor) {
    if (memberOnly && state.memberMonitor.runId === latest.id) return;
    clearReplyMonitoring(state.memberMonitor); state.memberMonitor = null;
  }
  if (!memberOnly && task?.status !== "running") return;
  const request = {conversationId: state.conversation.id, taskId: task.id, runId: latest?.id,
    viewVersion: state.viewVersion, authVersion: state.authVersion, controller: new AbortController(), submitted: true, memberOnly};
  if (memberOnly) state.memberMonitor = request; else state.activeReply = request;
  scheduleReplyPoll(request); renderModelControls();
}
function replyContextCurrent(request) {
  return state.user && request.authVersion === state.authVersion && request.viewVersion === state.viewVersion && state.view === "roundtable" && state.conversation?.id === request.conversationId;
}
async function reloadConversation(id, version = state.viewVersion) {
  const revision = state.conversationRevision;
  const data = await api(`/api/conversations/${encodeURIComponent(id)}`);
  if (version !== state.viewVersion || revision !== state.conversationRevision || state.view !== "roundtable" || state.conversation?.id !== id) return false;
  state.conversation = data.conversation; state.messages = data.messages || []; state.tasks = data.tasks || [];
  if (["completed", "paused"].includes(currentTask()?.status)) delete state.replyFeedback[id];
  renderChat(true); renderConversationList(); resumeReplyMonitoring(); return true;
}
async function submitClarification(answer, previous = null, {resumeLookupOnly = false} = {}) {
  const run = previous || currentTask()?.runs?.[0]; const conversationId = state.conversation?.id;
  if (!conversationId || !run || state.activeSave || state.teamChatSending.has(run.id)) return;
  if (!previous && (run.status !== "awaiting_input" || state.activeReply)) return;
  if (window.RoundtableText.tooLong(answer, window.RoundtableText.supplementLimit)) { showToast("补充回答最多 2000 字。", true); return; }
  const operation = {version: state.viewVersion, authVersion: state.authVersion, conversationId};
  const saved = interjectionDraft(conversationId);
  const receipt = answer ? (saved?.kind === "clarification" && saved.runId === run.id && saved.text === answer && saved.receipt || crypto.randomUUID()) : null;
  // Preserve an edited query only when replaying an already-sent pre-upgrade answer.
  const search = previous && saved?.receipt === receipt ? saved?.search : null;
  const restricted = previous ? saved?.roundSourcesOnly === true : run.decision?.round_sources_only === true;
  if (answer) saveInterjectionDraft(conversationId, {kind: "clarification", runId: run.id, text: answer, maxCalls: run.max_calls,
    ...(search ? {search} : {}), ...(restricted ? {roundSourcesOnly: true} : {}), receipt});
  state.activeSave = operation; state.conversationRevision++; renderModelControls();
  try {
    await api(`/api/conversations/${encodeURIComponent(conversationId)}/confirm-decision`, {method: "POST", signal: AbortSignal.timeout?.(30000),
      body: {run_id: run.id, answer, confirm_continue: true, expected_max_calls: run.max_calls, ...(receipt ? {client_request_id: receipt} : {}),
        ...(search ? {public_search_query: search.query, public_search_provider: search.provider, public_search_consent: true} : {auto_public_search: !restricted}),
        ...(resumeLookupOnly ? {resume_lookup_only: true} : {}),
        ...(!answer && run.decision?.waiting_for_budget ? {resume_saved_brief: true} : {})}}).catch(error => {
      // A quota wait acknowledges that this confirmation is now saved on the server.
      if (error.code !== "hourly_budget_exhausted") throw error;
    });
    if (operation.authVersion !== state.authVersion) return;
    if (answer && interjectionDraft(conversationId)?.kind === "clarification" && interjectionDraft(conversationId)?.text === answer) {
      saveInterjectionDraft(conversationId, null);
      const draftText = composerDrafts.text(conversationId);
      if (draftText?.trim() === answer) composerDrafts.forget(conversationId, draftText);
    }
    if (state.view !== "roundtable" || state.conversation?.id !== conversationId) return;
    if (answer && composerText().trim() === answer) {
      const draftText = composerText();
      composerDrafts.forget(conversationId, draftText); writeComposer(""); composerDrafts.remember();
    }
    delete state.replyFeedback[conversationId]; state.followLatest = true;
    await reloadConversation(conversationId, state.viewVersion);
  } catch (error) {
    if (operation.authVersion !== state.authVersion || operation.version !== state.viewVersion || state.conversation?.id !== conversationId) return;
    const stale = ["brief_stale", "sources_changed", "team_changed", "acceptance_changed"].includes(error.code);
    if (stale && interjectionDraft(conversationId)?.kind === "clarification") saveInterjectionDraft(conversationId, null);
    state.replyFeedback[conversationId] = {text: stale ? "需求或配置已改变，请重新整理问题。" : resumeLookupOnly ? "本轮继续状态待核对，请刷新状态。" : error.status >= 400 && error.status < 500 ? error.message : "回复状态暂未确认；可用相同内容重试或刷新查看，不会重复开始本轮。", error: true, briefStale: stale, lookupResumeFailed: resumeLookupOnly};
    if (resumeLookupOnly && error.code === "lookup_resume_conflict") {
      if (await reloadConversation(conversationId, operation.version).catch(() => false)) delete state.replyFeedback[conversationId];
    }
    renderReplyFeedback();
  } finally {
    if (state.activeSave === operation) state.activeSave = null;
    if (operation.authVersion === state.authVersion) renderModelControls();
  }
}
async function requestReply(reusePending = false, acceptedGoal = null, choice = null) {
  const task = currentTask();
  if (task?.runs?.[0]?.status === "awaiting_input" && !state.replyFeedback[state.conversation?.id]?.briefStale) return;
  if (sourcesUI?.getState().busy) return;
  if (!state.conversation || state.activeReply || state.activeSave || !["waiting", "failed"].includes(task?.status)) return;
  const saved = pendingSubmission(state.conversation.id);
  const authorized = choice ? choice.identity === modelIdentity() : hasTeamConsent();
  if (reusePending ? (!saved || saved.body.expected_task !== task.id) : (saved || !chatAvailable() || !authorized)) return;
  const clientRequestId = reusePending ? saved.id : crypto.randomUUID();
  const body = reusePending ? saved.body : { background: true, client_request_id: clientRequestId, confirm_cost: true,
    expected_team: state.capabilities.team.revision, expected_acceptance: state.conversation.acceptance_revision,
    expected_task: task.id, expected_task_updated_at: task.updated_at, expected_sources: state.conversation.sources_revision,
    delivery_mode: state.deliveryMode === "files" ? "files" : "text", workflow: state.deliveryMode === "text" ? "decision_v1" : "adaptive",
    expected_max_calls: choice?.audience === "member" ? 1 : deliveryLimit(),
    ...(soloFiles() ? {solo_files:true} : {}),
    ...(choice ? {round_audience: choice.recentIds ? "recent_member" : choice.audience} : {}),
    ...(choice?.recentIds ? {recent_message_ids:choice.recentIds, pause_memory:true, round_sources_only:true} : {}),
    ...(choice?.mode ? {discussion_mode: choice.mode} : {}),
    ...(choice?.audience === "member" ? {direct_member_id: choice.memberId} : {}),
    participant_ids: choice?.reviewModels || selectedMembers().map(member => member.id),
    ...(choice?.reviewMessageId ? {expected_review:choice.reviewMessageId, pause_memory:true, round_sources_only:true} : {}),
    ...(choice?.questionOnly ? {question_only:true, pause_memory:true, round_sources_only:true} : {}),
    ...(state.deliveryMode === "text" && (state.roundSourcesOnly || choice?.noSearch) ? {round_sources_only: true} : {}),
    ...(pauseRoundMemory() || choice?.noMemory ? {pause_memory: true} : {}),
    ...(acceptedGoal ? {accepted_delivery_goal: acceptedGoal} : {}) };
  const request = { conversationId: state.conversation.id, taskId: task.id, viewVersion: state.viewVersion, authVersion: state.authVersion, controller: new AbortController(), clientRequestId };
  if (!reusePending && !rememberSubmission(request.conversationId, {id: clientRequestId, body})) {
    showToast("浏览器无法保存本次提交标识，请允许会话存储后重试；本轮未开始。", true); return;
  }
  state.conversationRevision++; state.activeReply = request; delete state.replyFeedback[request.conversationId]; task.status = "running"; renderChat();
  request.timeout = setTimeout(() => request.controller.abort(), 30000);
  try {
    const result = await api(`/api/conversations/${encodeURIComponent(request.conversationId)}/collaborate`, { method: "POST", body, signal: request.controller.signal });
    if (state.activeReply !== request || !replyContextCurrent(request)) return;
    if (!result.run?.id || !result.task?.id) throw new Error("提交回执不完整，请核对状态。");
    request.runId = result.run.id;
    rememberRoundOptions(true);
    resetRoundOptions();
    forgetSubmission(request.conversationId, request.clientRequestId);
    clearTimeout(request.timeout);
    if (result.message && !state.messages.some((message) => message.id === result.message.id)) state.messages.push(result.message);
    if (result.task && result.run) result.task.runs = [result.run, ...(task.runs || []).filter((item) => item.id !== result.run.id)];
    if (result.task) state.tasks = [result.task, ...state.tasks.filter((item) => item.id !== result.task.id)];
    if (result.queued || ["queued", "running"].includes(result.run?.status)) {
      request.submitted = true;
      renderChat(true); scheduleReplyPoll(request);
      return;
    }
    clearReplyMonitoring(request);
    renderChat();
    try { await reloadConversation(request.conversationId, request.viewVersion); } catch { if (replyContextCurrent(request)) showToast("结果已保存，协作记录暂未刷新。请稍后刷新对话状态。"); }
    if (state.activeReply !== request || !replyContextCurrent(request)) return;
    state.activeReply = null; renderChat();
    await refreshWorkspace().catch(() => {});
  } catch (error) {
    if (state.activeReply !== request || !replyContextCurrent(request)) return;
    if ((!reusePending && error.status >= 400 && error.status < 500 && error.status !== 408) ||
        (reusePending && ["acceptance_task_changed", "unsupported_delivery_format", "history_too_long", "recent_context_changed"].includes(error.code))) forgetSubmission(request.conversationId, request.clientRequestId);
    else { state.aiConsentFor = null; }
    state.activeReply = null;
    clearReplyMonitoring(request);
    const taskChanged = error.code === "acceptance_task_changed";
    const taskChangedText = "任务已更新，本次协作未启动。请核对最新需求与验收用例，重新确认 AI 团队后再开始。";
    if (["connection_changed", "team_changed", "acceptance_changed", "acceptance_task_changed", "sources_changed"].includes(error.code)) { state.aiConsentFor = null; }
    state.replyFeedback[request.conversationId] = { text: taskChanged ? taskChangedText : ["connection_changed", "team_changed"].includes(error.code) ? "团队或模型连接已变更，协作已停止。你的原文已保存。请刷新团队状态，重新确认参与成员。已经发出的请求可能产生费用。" : `${error.message || "网络连接中断。"} 你的原文已保存，无需再次发送。`, error: true };
    renderModelControls();
    try {
      await reloadConversation(request.conversationId, request.viewVersion);
      if (taskChanged && replyContextCurrent(request)) state.replyFeedback[request.conversationId] = { text: taskChangedText, error: true };
    }
    catch { if (replyContextCurrent(request)) state.replyFeedback[request.conversationId] = { text: taskChanged ? "任务已更新，本次协作未启动，暂未读取到最新需求。请先刷新对话状态，再核对需求与验收用例并重新确认 AI 团队。" : "暂时无法确认协作状态。你的原文已保存；模型服务可能仍在处理，请先刷新对话状态。", error: true }; }
    if (["capability_pending", "team_pending", "connection_changed", "team_changed", "hourly_budget_exhausted"].includes(error.code)) await refreshCapabilities().catch(() => {});
    if (error.code === "hourly_budget_exhausted" && !reusePending && replyContextCurrent(request) &&
        currentTask()?.id === request.taskId && currentTask()?.status === "waiting" && state.capabilities?.hourly_budget) {
      delete state.replyFeedback[request.conversationId];
    }
    if (pendingSubmission(request.conversationId) && replyContextCurrent(request)) {
      try { await checkPendingSubmission(request.conversationId); } catch { /* Keep the receipt marker for a later check. */ }
    }
    if (replyContextCurrent(request)) renderChat();
  } finally { clearTimeout(request.timeout); if (!request.submitted || state.activeReply !== request) clearReplyMonitoring(request); }
}

async function checkPendingSubmission(id) {
  const saved = pendingSubmission(id); if (!saved) { await reloadConversation(id); return; }
  const version = state.viewVersion; const authVersion = state.authVersion;
  const result = await api(`/api/conversations/${encodeURIComponent(id)}/submissions/${encodeURIComponent(saved.id)}`);
  if (authVersion !== state.authVersion || version !== state.viewVersion || state.conversation?.id !== id) return;
  if (result.found) {
    rememberRoundOptions(true);
    resetRoundOptions();
    forgetSubmission(id, saved.id);
    state.replyFeedback[id] = {text: "已找到这次提交，下面显示当前状态；没有重复提交。"};
  }
  await reloadConversation(id, version);
  if (!result.found && version === state.viewVersion && state.conversation?.id === id) {
    state.replyFeedback[id] = {text: "暂未找到本次回执；原请求仍可能在途中。可以再次核对，或明确确认后继续同一次提交。", error: true};
    renderChat();
  }
}

async function switchView(view) {
  modePicker.close();
  answerReviews.close(view === "models");
  resetSources();
  closeAiConsent();
  closeAcceptanceEditor();
  composerDrafts.remember();
  if (isMfaBlocked() && view !== "security") { showToast("请先完成账号的多因素验证。", true); view = "security"; }
  if (!Object.hasOwn(viewNames, view)) view = "roundtable";
  if (view !== "decisions") $("#decisions-view").replaceChildren();
  if (view !== "memories") $("#memories-view").replaceChildren();
  if (view !== state.view && !$("#toast").classList.contains("error")) $("#toast").hidden = true;
  stopReplyWaiting("navigation"); state.view = view; const version = ++state.viewVersion; closeSidebar();
  $(".account-settings").open = false;
  $("#team-picker").open = false;
  $("#composer-options").open = false;
  $("#conversation-menu").open = false;
  for (const name of Object.keys(viewNames)) $(`#${name}-view`).hidden = name !== view;
  document.querySelectorAll(".nav-item").forEach((node) => { node.classList.toggle("active", node.dataset.view === view); if (node.dataset.view === view) node.setAttribute("aria-current", "page"); else node.removeAttribute("aria-current"); });
  $("#view-title").textContent = ["security", "data", "models", "memories"].includes(view) ? "个人设置" : "工作空间";
  $("#view-subtitle").textContent = viewNames[view];
  if (view === "roundtable") { renderChat(); resumeReplyMonitoring(); return; }
  const target = $(`#${view}-view`); target.replaceChildren(heading(viewNames[view], "正在读取你的内容…"));
  try {
    const render = { projects: projectsPage, decisions: journal.page, models: modelsPage, memories: memoriesPage, data: dataPage, security: securityPage }[view];
    const nodes = await render(); if (version === state.viewVersion) target.replaceChildren(...nodes);
  } catch (error) { if (version === state.viewVersion) target.replaceChildren(heading(viewNames[view], ""), notice(error.message, true), button("重新加载", () => switchView(view))); }
}

function taskLabel(task) {
  const run = task?.runs?.[0];
  if (run?.status === "queued") return "已排队";
  if (run?.decision?.direct_provider && run.status === "running") return "回复中";
  if (run?.status === "failed" && run.workflow === "decision_v1") return "讨论中断";
  if (run?.status === "awaiting_input" && !state.replyFeedback[state.conversation?.id]?.briefStale) {
    if (run.decision?.waiting_for_budget) return "等待额度恢复";
    return lookupOnlyWait(run) ? "协作中" : "等你补充";
  }
  if (task?.status === "failed" && task?.runs?.[0]?.status === "needs_review") return "核验待修订";
  const labels = { waiting: "已保存", pending: "等待执行", draft: "草稿", paused: "已暂停", running: "协作中", completed: "已完成本轮", failed: "待处理", cancelled: "已取消", interrupted: "已中断" };
  return labels[task?.status] || "等待需求";
}
function currentTask() {
  const tasks = state.tasks.filter(task => !task.superseded_by);
  return tasks.find(task => ["draft", "waiting", "running", "paused"].includes(task.status)) || tasks[0];
}
function messageIcon(kind) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor"); svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round"); svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", ({
    copy: "M8 8h10a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2Zm8-3H5a2 2 0 0 0-2 2v10",
    copied: "M5 12.5 10 17.5 20 6.5",
    download: "M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4",
    repeat: "M3.5 10A8.5 8.5 0 0 1 18 6l2 2m0-5v5h-5M20.5 14A8.5 8.5 0 0 1 6 18l-2-2m0 5v-5h5",
    quote: "M10 6 4 12l6 6M4 12h9a7 7 0 0 1 7 7",
    search: "M17.5 10a7.5 7.5 0 1 1-15 0a7.5 7.5 0 1 1 15 0Zm-2 5.5L21 21",
    remove: "M3 6h18M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M5 6l1 13a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-13M10 10v7m4-7v7",
    add: "M4 12h16m-8-8v16",
  })[kind] || "M13.5 5.5 18.5 10.5M4 20l4.3-.8L19 8.5a2.1 2.1 0 0 0-3-3L5.3 16.2 4 20Z");
  svg.append(path); return svg;
}
function messageEditBlockedReason() {
  if (state.activeSave) return "正在保存，请稍后编辑消息。";
  if (state.activeReply || currentTask()?.status === "running") return "协作正在进行，结束或停止后可编辑消息。";
  if (pendingSubmission(state.conversation?.id)) return "请先核对上一轮提交状态，再编辑消息。";
  return "";
}
function beginMessageEdit(message) {
  if (!state.conversation || message.role !== "user" || message.superseded_by) return;
  const reason = messageEditBlockedReason();
  if (reason) { showToast(reason); return; }
  state.messageEdit = {id: message.id, conversationId: state.conversation.id, original: message.content || "", draft: message.content || "", requestId: crypto.randomUUID()};
  state.messageSignature = ""; renderChat(true);
  $(".message-edit-input")?.focus();
}
async function sendMessageEdit() {
  const edit = state.messageEdit; const task = currentTask();
  if (!edit || state.activeSave || state.activeReply || task?.status === "running" || pendingSubmission(edit.conversationId)) return;
  const content = edit.draft.trim();
  if (!content) { showToast("请输入修改后的消息。", true); return; }
  if (window.RoundtableText.tooLong(content, window.RoundtableText.messageLimit)) return;
  if (content === edit.original) { state.messageEdit = null; state.messageSignature = ""; renderChat(true); return; }
  setRequestedDeliveryMode(content);
  const operation = {version: state.viewVersion, authVersion: state.authVersion, conversationId: edit.conversationId,
    wantReply: chatAvailable() && hasTeamConsent(), model: modelIdentity()};
  state.activeSave = operation; state.conversationRevision++; renderModelControls();
  const save = $(".message-edit-save"); const cancel = $(".message-edit-cancel");
  if (save) save.disabled = true; if (cancel) cancel.disabled = true;
  let shouldReply = false;
  try {
    await api(`/api/messages/${encodeURIComponent(edit.id)}/edit`, {method: "POST", body: {content,
      expected_content: edit.original, client_edit_id: edit.requestId, ...(pauseRoundMemory() ? {pause_memory: true} : {})}});
    if (operation.authVersion !== state.authVersion || operation.version !== state.viewVersion || state.conversation?.id !== operation.conversationId) return;
    state.messageEdit = null; state.messageSignature = ""; state.followLatest = true;
    delete state.replyFeedback[operation.conversationId];
    await reloadConversation(operation.conversationId, operation.version);
    shouldReply = operation.wantReply && hasTeamConsent() && chatAvailable() && operation.model === modelIdentity() && currentTask()?.status === "waiting";
    await refreshWorkspace().catch(() => {});
  } catch (error) {
    if (operation.authVersion === state.authVersion && operation.version === state.viewVersion) showToast(error.message || "修改未确认，请重试。", true);
  } finally {
    if (state.activeSave === operation) state.activeSave = null;
    if (save?.isConnected) save.disabled = false; if (cancel?.isConnected) cancel.disabled = false;
    if (operation.authVersion === state.authVersion) renderModelControls();
  }
  if (shouldReply && operation.authVersion === state.authVersion && operation.version === state.viewVersion && state.conversation?.id === operation.conversationId) await startSavedDelivery();
}
function chartWarning(schedule, number) {
  return el("div", {class:"format-feedback calculation-feedback chart-warning"}, [
    el("strong", {text:schedule ? "时间需要核对" : "数值需要核对"}), el("span", {text:schedule || number}),
  ]);
}

function chatMessage({message, report, sendable, chart, scheduleWarning, numberWarning}, openReports) {
  if (state.messageEdit?.id === message.id && state.messageEdit.conversationId === state.conversation?.id) {
    const input = el("textarea", {class:"message-edit-input", "aria-label":"编辑消息内容", "aria-describedby":"edit-length-note", rows:3});
    const note = el("p", {id:"edit-length-note", role:"status"});
    input.value = state.messageEdit.draft;
    function validateEdit() {
      const {excess} = window.RoundtableText.measure(input.value.trim(), window.RoundtableText.messageLimit);
      note.textContent = excess ? "超出 " + excess + " 字。已保留全文，请缩短后再发送。" : "修改后从这条消息继续，之前的对话会保留在历史中。";
      input.setAttribute("aria-invalid", String(excess > 0));
      save.disabled = Boolean(excess || state.activeSave || !input.value.trim());
    }
    input.addEventListener("input", () => {
      if (state.messageEdit?.id !== message.id) return;
      state.messageEdit.draft = input.value;
      state.messageEdit.requestId = crypto.randomUUID();
      validateEdit();
    });
    const cancel = button("取消", () => { state.messageEdit = null; state.messageSignature = ""; renderChat(true); }, "button message-edit-cancel");
    const save = button("发送修改", sendMessageEdit, "button primary message-edit-save");
    validateEdit();
    return el("article", {class: "message user is-editing", dataset: {message: message.id}}, [
      el("div", {class: "message-editor"}, [input, note, el("div", {class: "message-edit-actions"}, [cancel, save])])]);
  }
  const content = el("div", {class: report ? "message-content report-content" : "message-content"});
  if (message.role === "assistant" && window.RoundtableMessage) content.append(window.RoundtableMessage.render(
    message.content || "", report?.decision, openReports.has(report?.id), sendable, chart, message.id));
  else {
    const quoted = message.role === "user" && window.RoundtableDelivery.answerQuote(message.content);
    if (quoted) {
      const quote = el("details", {class:"message-quote"}, [
        el("summary", {"aria-label":"引用的回答"}, [
          el("span", {class:"quote-preview", dir:"auto", text:window.RoundtableDelivery.quotePreview(quoted.excerpt)}),
          el("span", {class:"quote-heading", text:"收起引用"}),
        ]),
        el("blockquote", {dir:"auto", tabindex:"0", text:quoted.excerpt}),
      ]);
      content.append(quote, el("span", {class:"quoted-question", dir:"auto", text:quoted.question}));
    } else content.textContent = message.content || "";
  }
  const timeCaution = scheduleWarning || report?.decision?.schedule_warning;
  const numberCaution = numberWarning || report?.decision?.number_warning;
  if (message.role === "assistant" && (timeCaution || numberCaution)) {
    content.prepend(chartWarning(timeCaution, numberCaution));
  }
  if (report) {
    answerReviews.attachReport(content, report);
    const questions = window.RoundtableFollowup?.questions?.(content, report.decision);
    if (questions) content.append(questions);
  }
  const copyLabel = message.role === "user" ? "复制消息" : report ? "复制完整报告" : "复制回复";
  const copy = copyButton(copyLabel, message.content || "", "message-copy message-action");
  const quote = message.role === "assistant" && !report ?
    window.RoundtableFollowup?.answerButton?.(content, message.content, messageIcon("quote")) : null;
  if (message.review_target) content.append(el("details", {class:"review-quoted"}, [
    el("summary", {text:"查看审查原文"}), el("blockquote", {dir:"auto", text:message.review_target.text}),
  ]));
  const review = message.role === "assistant" ? answerReviews.action({kind:"message", id:message.id, text:message.content}) : null;
  const edit = message.role === "user" && !message.review_target ? el("button", {type: "button", class: "message-action message-edit-action", title: "编辑消息", "aria-label": "编辑消息"}, [messageIcon("edit")]) : null;
  edit?.addEventListener("click", () => beginMessageEdit(message));
  const actions = message.role === "assistant" ?
    journal.controls(message,{source:message.content,content,report:Boolean(report)}) : null;
  return el("article", {class: `message ${["user", "assistant", "system"].includes(message.role) ? message.role : "system"}`, dataset: report ? {message: message.id, reportId: report.id} : {message: message.id}}, [content,
    el("div", {class: "message-footer"}, [copy, quote, review, message.role === "assistant" ? fileExportButton(message.content) : null, actions, edit, message.edited_from ? el("span", {class: "message-meta", text: "已编辑"}) : null,
      el("time", {class: "message-meta", datetime: message.created_at || "", text: dateText(message.created_at)})])]);
}

function nativeChecks(bundle, items) {
  const record = bundle.file_review || {};
  const {writer, reviewer} = record;
  const label = m => providerName(m.provider) + " · " + m.model;
  const reviewers = record.reviewers || (reviewer ? [reviewer] : []);
  const comparisons = record.comparisons || [];
  const changes = record.changes || [];
  const same = writer && reviewer && writer.provider === reviewer.provider && writer.model === reviewer.model;
  const about = !writer ? "文件检查记录" : !reviewer ? "单模型制作，未做交叉复核" :
    reviewers.length > 1 ? providerName(writer.provider) + " 起草，" + reviewers.map(r => providerName(r.provider)).join("、") + " 独立复核" :
    same ? "同一模型起草与复核" : providerName(writer.provider) + " 起草，" + providerName(reviewer.provider) + " 复核";
  const reasons = Array.isArray(record.reasons) ? record.reasons : [];
  return el("details", {class:"native-checks"}, [
    el("summary", {text: about + (record.revised ? " · 已返修 1 次" : "")}),
    writer ? el("p", {text: "制作模型　" + label(writer)}) : null,
    ...reviewers.map(member => el("p", {text:"复核模型　" + label(member)})),
    record.revised ? el("h4", {text: "初稿问题"}) : null,
    ...reasons.map(text => el("p", {text})),
    record.revised && !reasons.length ? el("p", {text:"初稿未通过，详见协作记录。"}) : null,
    changes.length ? el("details", {class:"native-changes"}, [
      el("summary", {text:"查看修改前后 · 稿件节选"}),
      ...changes.map(change => el("div", {}, [
        el("strong",{dir:"auto", text:change.path}),
        el("p", {class:"change-before",dir:"auto", text:"修改前　" + (change.before || "（新增）")}),
        el("p", {class:"change-after",dir:"auto", text:"修改后　" + (change.after || "（删除）")}),
      ])),
    ]) : null,
    comparisons.length ? el("h4", {text:"数据对照"}) : null,
    ...comparisons.map(row => el("p", {text:row.detail})),
    el("h4", {text:"最终文件检查"}),
    ...items.filter(file => file.detail).map(file => el("p", {}, [
      el("strong",{text:file.format + "　"}),file.detail])),
    el("p", {class:"native-limit",text:(reviewer ? "模型复核的是稿件与检查记录。" : "") +
      "回读只核对文件内容能否按稿件取回，数据来源和实际显示效果仍需确认。"}),
  ]);
}
function fileReviewNote(bundle) {
  const review = bundle.file_review;
  if (!review) return null;
  const draft = bundle.review_status === "draft";
  const matched = review.comparisons?.find(row => row.status === "passed");
  const skipped = review.comparisons?.find(row => row.status === "not_run");
  const issue = draft ? review.unresolved?.[0] : review.reasons?.[0];
  const note = issue || skipped?.detail || matched?.detail;
  if (!note && !draft && !review.reviewers?.length) return null;
  const paired = review.reviewers?.length > 1;
  const title = draft ? "仍需修改 · 仅保留草稿" : paired ? "两位模型已分别复核成稿" :
    review.reviewer ? "成稿已复核" : "文件检查";
  return el("section", {class:"file-review-note" + (draft ? " pending" : "")}, [
    el("strong", {text:title + (review.revised && !draft ? " · 已返修" : "")}),
    note ? el("p", {dir:"auto",text:(issue && !draft ? "初稿问题　" : "") + note}) : null,
    draft && review.unresolved?.length > 1 ? el("details",{},[
      el("summary",{text:"还有 " + (review.unresolved.length - 1) + " 项待处理"}),
      ...review.unresolved.slice(1).map(text => el("p",{dir:"auto",text})),
    ]) : null,
    !draft && (skipped && issue) ? el("p",{text:skipped.detail}) : null,
    !draft && bundle.exports?.some(item => item.format === "PPTX") ?
      el("small",{text:"尚未核对实际放映效果，提交前请打开预览。"}) : null,
  ]);
}
function nativeLinks(bundle) {
  if (bundle.review_status !== "ready" || !Array.isArray(bundle.exports)) return null;
  const items = bundle.exports.filter(file => /^(?:PPTX|DOCX|XLSX|PDF)$/.test(file.format));
  if (!items.length) return null;
  const links = items.map(file => {
    const url = "/api/artifacts/" + encodeURIComponent(bundle.id) + "/exports/" + file.format.toLowerCase();
    const link = el("a", {href:url, class:"native-file", download:file.name, "aria-label":"下载 " + file.name}, [
      el("span", {class:"native-file-type",dataset:{format:file.format}, text:file.format}),
      el("span", {class:"native-file-info"}, [
        el("strong", {dir:"auto",text:file.name}),
        el("small", {text:"第 " + bundle.revision + " 版 · " + Math.ceil(file.size/1024) + " KB"}),
      ]),
      el("span", {class:"native-file-save",text:"下载 ↓"}),
    ]);
    link.addEventListener("click", async event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (link.getAttribute("aria-busy") === "true") return;
      link.setAttribute("aria-busy","true");
      try {
        const blob = await api(url, {binary:"application/octet-stream"});
        if (!link.isConnected) return;
        if (blob.size !== file.size || !/^(application\/pdf|application\/vnd\.openxmlformats-officedocument\.)/i.test(blob.type))
          throw new Error("未收到完整文件，请重新下载。");
        const objectUrl = URL.createObjectURL(blob);
        const save = el("a", {href:objectUrl, download:file.name});
        try { save.click(); }
        finally { setTimeout(() => URL.revokeObjectURL(objectUrl), 30000); }
      } catch (error) {
        if (link.isConnected) showToast(error.message || "下载失败，请稍后重试。", true);
      } finally { link.removeAttribute("aria-busy"); }
    });
    return link;
  });
  return el("div", {class:"native-downloads"}, [fileReviewNote(bundle), ...links, nativeChecks(bundle, items)]);
}
function bundleMessage(bundle) {
  const label = bundle.review_status === "draft" ? "下载待复核草稿" : "下载文件成果";
  const exports = nativeLinks(bundle);
  const link = exportLink("/api/artifacts/" + encodeURIComponent(bundle.id) + "/download",
    exports ? "全部文件和源稿（ZIP）" : label + " · 第 " + bundle.revision + " 版（ZIP）");
  if (exports) link.className = "native-archive";
  return el("div", {class: "message assistant"}, [exports || fileReviewNote(bundle), link]);
}

function jumpToChatSection(node, focus) {
  const scroller = $("#chat-scroll");
  cancelAutomaticChatScroll();
  // The header is a sibling. The scroll viewport already starts below it.
  const top = scroller.scrollTop + node.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 8;
  scroller.scrollTo({top:Math.max(0,top),behavior:"instant"});
  focus?.focus({preventScroll:true});
  syncChatScroll();
}

// Only keep rows still attached to this conversation. No message body or
// reference is stored as a DOM attribute or retained after the row is gone.
const messageRowKeys = new WeakMap();
const reportRowGroups = new WeakMap();
function reportRows(entries, container, switched) {
  // Fold and jump controls point at specific member nodes. Reuse a finished
  // report and its members together, or rebuild the entire group.
  const groups = new Map(), rows = new Map();
  entries.forEach(({run, report}, index) => {
    const round = run || report;
    if (round?.status !== "completed" || !round.decision?.summary?.recommendation) return;
    if (!groups.has(round)) groups.set(round, {indexes:[]});
    const group = groups.get(round);
    group.indexes.push(index);
    if (report) group.final = index;
  });
  if (!groups.size) return rows;
  const previous = switched ? [] : [...container.children].filter(row => !row.classList.contains("message-history"));
  for (const [round, {indexes, final}] of groups) {
    if (final === undefined) continue;
    const order = indexes.map(i => [i, entries[i].item?.id, entries[i].stage, entries[i].members?.map(m => m.id)]);
    const key = JSON.stringify([round.id, round.decision, round.review_passage, round.discussion, entries[final].message, order]);
    const old = reportRowGroups.get(previous[final]);
    const same = old?.key === key && indexes.every(i => reportRowGroups.get(previous[i]) === old);
    const group = same ? old : {key};
    for (const index of indexes) rows.set(index, {group, previous:same ? previous[index] : null});
  }
  return rows;
}
function messageRowKey(entry) {
  if (entry.message) {
    if (entry.report || entry.message.id === state.messageEdit?.id) return null;
    return JSON.stringify(["message", entry]);
  }
  const {run, answer, item} = entry;
  // Reports, live turns and correction actions also depend on their peers
  // or on the current task. Build those afresh on each relevant update.
  if (!answer || run.status !== "completed" || run.decision?.response_kind !== "direct_member" ||
      entry.members || item.turn || item.later_user_notes?.length || item.source_warning ||
      item.output_format?.issues?.length || item.output_format?.calculation_warning) return null;
  return JSON.stringify(["direct", run.id, run.decision.participants, run.decision.question_turns_back, item, entry.stage, answer]);
}
function updateMessageRows(container, rows, kept) {
  if (!kept.size) {
    container.replaceChildren(...rows);
    return;
  }
  // A replaceChildren of even the same nodes closes native dialogs, drops
  // selections and resets horizontal scroll. Leave unchanged rows in place.
  for (const child of [...container.children]) if (!kept.has(child)) child.remove();
  let next = container.firstElementChild;
  for (const row of rows) {
    if (row === next) next = next.nextElementSibling;
    else container.insertBefore(row, next);
  }
}
function renderMessages(runs, bundles, switched) {
  const container = $("#messages");
  const archived = state.messages.filter(message => message.superseded_by);
  const history = archived.length ? el("details", {class: "message-history"}, [el("summary", {text: `查看编辑前的对话（${archived.length} 条）`}),
    ...archived.map(message => el("div", {class: "message-history-entry", dataset:{archived:message.id}}, [el("strong", {text: message.role === "user" ? "你" : "圆桌"}), el("p", {text: message.content || ""}), message.feedback || message.has_note ? journal.controls(message) : null]))]) : null;
  const openReports = new Set(switched ? [] : Array.from(container.querySelectorAll("article[data-report-id] .report-details[open]"),
    detail => detail.closest("article[data-report-id]").dataset.reportId));
  const entries = window.RoundtableJournal.attachAnswers(
    window.RoundtableDiscussion.timeline(state.messages, runs, bundles), state.messages);
  const previous = new Map(), kept = new Set();
  if (!switched) for (const row of container.children) {
    if (messageRowKeys.has(row)) previous.set(row.dataset.message, row);
  }
  const latestRunId = currentTask()?.runs?.[0]?.id;
  const reports = reportRows(entries, container, switched);
  const nodes = entries.map((entry, index) => {
    if (entry.bundle) return bundleMessage(entry.bundle);
    const report = reports.get(index);
    if (report?.previous) {
      kept.add(report.previous);
      return report.previous;
    }
    const key = messageRowKey(entry);
    const before = key && previous.get((entry.message || entry.answer).id);
    if (before && messageRowKeys.get(before) === key) {
      const repeat = entry.answer && before.querySelector("[data-repeat-run]");
      const latest = entry.answer && entry.run.id === latestRunId;
      if (!latest || repeat) {
        if (repeat && !latest) repeat.remove();
        previous.delete(before.dataset.message);
        kept.add(before);
        return before;
      }
    }
    const row = entry.message ? chatMessage(entry, openReports)
      : teamChatMessage(entry.item, entry.run, entry.stage, entry.members, entry.answer);
    if (report) reportRowGroups.set(row, report.group);
    if (key) messageRowKeys.set(row, key);
    return row;
  });
  window.RoundtableComparison?.attach(state.messages,entries,nodes,{providerName,jump:jumpToChatSection});
  window.RoundtableReportNavigation?.attach(entries,nodes,{container,switched,el,
    jump:jumpToChatSection,refresh:() => conversationOutline?.refresh()});
  const expanded = new Map(switched ? [] : [...container.querySelectorAll("details[data-analysis-key]")].map(node => [node.dataset.analysisKey, node.open]));
  const focusKey = !switched && document.activeElement?.closest("summary")?.parentElement?.dataset.analysisKey;
  const chartViews = new Map();
  if (!switched) for (const chart of container.querySelectorAll(".answer-chart[data-chart-key]")) {
    chartViews.set(chart.dataset.chartKey, {view: chart.dataset.view, focused: chart.contains(document.activeElement)});
  }
  updateMessageRows(container, history ? [history, ...nodes] : nodes, kept);
  for (const chart of container.querySelectorAll(".answer-chart[data-chart-key]")) {
    if (kept.has(chart.closest("#messages > article"))) continue;
    const saved = chartViews.get(chart.dataset.chartKey);
    if (!saved) continue;
    const toggle = [...chart.querySelectorAll(".chart-switch button")].find(button => button.dataset.view === saved.view);
    toggle?.click();
    if (saved.focused) toggle?.focus({preventScroll:true});
  }
  conversationOutline?.refresh();
  for (const detail of container.querySelectorAll("details[data-analysis-key]")) {
    if (kept.has(detail.closest("#messages > article"))) continue;
    if (expanded.has(detail.dataset.analysisKey)) detail.open = expanded.get(detail.dataset.analysisKey);
    if (focusKey === detail.dataset.analysisKey) detail.querySelector("summary").focus({preventScroll: true});
  }
}

function renderChat(preserveArtifacts = false) {
  const scroller = $("#chat-scroll");
  const switched = state.scrollConversation !== (state.conversation?.id || null);
  const selection = window.getSelection();
  const reading = !switched && ($("#messages dialog[open]") ||
    (selection && !selection.isCollapsed && $("#messages").contains(selection.anchorNode)));
  if (reading) cancelAutomaticChatScroll();
  const follow = switched || (state.followLatest && !reading);
  if (switched) cancelAutomaticChatScroll();
  state.scrollConversation = state.conversation?.id || null;
  const hasConversation = Boolean(state.conversation);
  // Saving an attachment creates a draft chat. Keep the composer in place
  // until a turn exists, including when returning to a materials-only draft.
  $("#chat-empty").hidden = Boolean(state.messages.length || state.tasks.length);
  $("#conversation-heading").hidden = !hasConversation;
  $("#conversation-title").textContent = state.conversation?.title || "新对话";
  $("#menu-chat-title").textContent = $("#conversation-title").textContent;
  $("#view-subtitle").textContent = "圆桌";
  $("#composer-project").disabled = hasConversation;
  if (hasConversation) $("#composer-project").value = state.conversation.project_id || "";
  const task = currentTask();
  const runsForChat = allTeamRuns();
  const bundles = state.tasks.filter(task => !task.superseded_by)
    .flatMap(task => (task.artifacts || []).filter(artifact => artifact.kind === "bundle"));
  if (!switched && follow && !state.answerScrollTarget) {
    const existingMessageIds = new Set([...$("#messages").querySelectorAll("[data-message]")].map(node => node.dataset.message));
    // A new answer may be taller than the screen. Start at its first line,
    // leaving history navigation and a reader who scrolled up alone.
    const answer = runsForChat.find(run => run.workflow === "decision_v1" && run.status === "completed"
      && run.decision?.result_message_id && !existingMessageIds.has(run.decision.result_message_id)
      && state.messages.some(message => message.id === run.decision.result_message_id && !message.superseded_by));
    if (answer) state.answerScrollTarget = {conversationId: state.conversation?.id, messageId: answer.decision.result_message_id};
  }
  const signature = JSON.stringify([
    state.messages.map(item => [item.id, item.role, item.content, item.created_at, item.superseded_by, item.edited_from, item.has_note, item.feedback]),
    state.messageEdit?.id, task?.status,
    bundles.map(file => [file.id, file.revision, file.review_status, file.exports]),
    runsForChat.map(run => [run.id, run.status, run.decision?.response_kind, run.decision?.result_message_id,
      run.decision?.sendable_text, run.decision?.concise_reply, run.decision?.answer_chart, run.decision?.option_comparison,
      run.decision?.schedule_warning, run.decision?.number_warning, run.decision?.question_turns_back, run.discussion]),
  ]);
  if (signature !== state.messageSignature || switched) {
    renderMessages(runsForChat, bundles, switched);
    state.messageSignature = signature;
  }
  $("#task-status").textContent = taskLabel(task);
  $("#task-status").hidden = !task || task.status === "completed";
  $("#pause-task").hidden = !task || (!["paused", "running"].includes(task.status) && task.runs?.[0]?.status !== "awaiting_input");
  $("#task-controls").hidden = $("#pause-task").hidden;
  $("#pause-task").textContent = task?.status === "paused" ? "恢复待办" : "停止本轮";
  $("#work-log").hidden = !task;
  $("#team-record").hidden = !task && !runsForChat.length;
  $("#artifacts-toggle").hidden = !task;
  const logSignature = JSON.stringify(task?.events || []);
  if ($("#work-log-list").dataset.signature !== logSignature) {
    $("#work-log-list").dataset.signature = logSignature;
    $("#work-log-list").replaceChildren(...(task?.events || []).map((event) => el("div", { class: "log-entry" }, [el("span", { text: event.content }), el("time", { datetime: event.created_at || "", text: dateText(event.created_at) })])));
  }
  renderTeamProgress(task, runsForChat);
  if (switched || !preserveArtifacts) hideArtifacts();
  renderModelControls();
  resizeComposer();
  if (state.chatScrollFrame !== null) cancelAnimationFrame(state.chatScrollFrame);
  state.chatScrollFrame = null;
  if (scroller && (follow || state.answerScrollTarget)) {
    const conversationId = state.conversation?.id;
    state.chatScrollFrame = requestAnimationFrame(() => {
      state.chatScrollFrame = null;
      if (state.conversation?.id !== conversationId) return;
      const target = state.answerScrollTarget;
      state.answerScrollTarget = null;
      const answerNode = target?.conversationId === conversationId
        ? [...$("#messages").querySelectorAll("[data-message]")].find(node => node.dataset.message === target.messageId) : null;
      if (answerNode) jumpToChatSection(answerNode);
      else scrollToLatest();
    });
  } else syncChatScroll();
}

function acceptanceText(label, value) {
  const content = typeof value === "string" ? value : "";
  return el("div", { class: "acceptance-original" }, [
    el("div", { class: "acceptance-original-label" }, [el("strong", { text: label }), el("small", { text: content.length ? `${content.length} 字符${content.endsWith("\n") ? " · 末尾有换行" : " · 末尾无换行"}` : "空字符串" })]),
    el("pre", { class: "artifact-source", "aria-label": label }, [el("code", { text: content })]),
  ]);
}
function acceptanceRunSnapshot(run, opened) {
  if (!Array.isArray(run.acceptance_cases) || !run.acceptance_cases.length) return null;
  const cases = run.acceptance_cases; const recordId = `${run.id}-acceptance`;
  const details = el("details", { class: "team-system-check acceptance-snapshot", dataset: { record: recordId } }, [
    el("summary", {}, [el("strong", { text: `用户提供的 ${cases.length} 个验收用例` }), el("span", { text: cases.length ? "查看本轮使用的原文" : "未设置输入输出验收" })]),
    el("p", { class: "team-scope", text: "这是本轮保存的用户标准，模型不能修改；后续修改对话用例不会改变这份记录。仅用于 Python main.py 的标准输入输出逐字比较，通过这些用例不代表整个程序已完成。" }),
    ...cases.map((item, index) => el("section", { class: "acceptance-original-case" }, [el("h4", { text: `用例 ${index + 1}` }), acceptanceText("标准输入", item.stdin), acceptanceText("预期标准输出", item.expected_stdout)])),
  ]);
  details.open = opened.has(recordId); return details;
}
function acceptanceExecution(report, expectedCount = 0) {
  const execution = report?.execution?.report || report?.execution;
  const checks = Array.isArray(execution?.checks) ? execution.checks : Array.isArray(report?.checks) ? report.checks : [];
  const stdio = checks.find((check) => check.tool === "python_stdio");
  if (!stdio && !expectedCount) return null;
  const outcomes = Array.isArray(stdio?.cases) ? stdio.cases : [];
  const requested = Number.isInteger(stdio?.requested_cases) ? stdio.requested_cases : 0;
  const count = Math.min(5, Math.max(expectedCount, requested, outcomes.length));
  const labels = { passed: "通过", failed: "未通过", not_run: "未运行" };
  return el("section", { class: "acceptance-results" }, [
    el("h4", { text: "用户验收用例 · 运行结果" }),
    el("p", { class: "artifact-scope", text: stdio?.detail || "本阶段尚无用户用例的运行记录，不能认定通过。" }),
    ...Array.from({ length: count }, (_, index) => {
      const outcome = outcomes[index]; const status = outcome?.status || "not_run";
      return el("details", { class: "acceptance-result" }, [
        el("summary", {}, [el("strong", { text: `用例 ${index + 1}` }), el("span", { class: "check-status", text: labels[status] || "未确认" })]),
        el("p", { class: "artifact-scope", text: outcome?.detail || (stdio?.status === "not_run" ? stdio.detail : "没有此用例的执行记录，未运行。") }),
        typeof outcome?.matched_stdout === "boolean" ? el("p", { class: "artifact-scope", text: outcome.matched_stdout ? "标准输出与预期原文完全一致。" : "标准输出与预期原文不一致。" }) : null,
        typeof outcome?.output === "string" ? acceptanceText("实际标准输出", outcome.output) : null,
        typeof outcome?.stderr === "string" ? acceptanceText("错误输出", outcome.stderr) : null,
      ]);
    }),
    el("p", { class: "artifact-scope", text: "以上只依据系统记录的实际运行结果。模型自行生成的测试或通过声明不能替代用户用例验收；通过用例也不代表整个程序已完成。" }),
  ]);
}

function teamChatAvatar(provider, isUser) {
  const avatar = el("span", { class: "team-chat-avatar", dataset: { provider: isUser ? "user" : (provider || "ai") }, "aria-hidden": "true" });
  const fallback = el("span", { class: "team-chat-avatar-fallback", text: isUser ? "你" : ({deepseek: "D", kimi: "K", qwen: "千", gateway: "G"})[provider] || "AI" });
  avatar.append(fallback);
  const icon = !isUser && ["deepseek", "kimi", "qwen"].includes(provider)
    ? $("#team-progress").getAttribute("data-icon-" + provider) : "";
  if (icon) {
    // A transparent logo can be painted a frame before its load event.
    // Switch the two layers together so the letter never bleeds through.
    const logo = el("img", {alt: "", class: "team-chat-logo", hidden: true});
    const showLogo = () => { fallback.hidden = true; logo.hidden = false; };
    logo.addEventListener("load", showLogo, {once: true});
    logo.addEventListener("error", () => { logo.remove(); fallback.hidden = false; }, {once: true});
    logo.src = icon;
    if (logo.complete && logo.naturalWidth) showLogo();
    avatar.append(logo);
  }
  return avatar;
}
function teamChatMessage(item, run, stage = null, members = [item], answer = null) {
  const isUser = item.kind === "user";
  const speakers = members.map(member => {
    const id = /^analysis_(p\d+)$/.exec(member.role)?.[1];
    const assignment = id && run.decision?.participants?.find(part => part.id === id)?.assignment;
    return {member, assignment};
  });
  const name = isUser ? "你" : speakers.map(({member, assignment}) =>
    providerName(member.provider) + (speakers.length > 1 && assignment ? '（' + assignment.label + '）' : '')
  ).join("、");
  const metadata = speakers.map(({member, assignment}) =>
    [member.model, member.label, assignment?.task, assignment?.focus, dateText(member.created_at)].filter(Boolean).join(" · ")
  ).join("\n");
  const label = stage ?? (item.role !== 'clarifier' && !item.role?.startsWith('quick_') ? item.label : "");
  const sameProvider = !isUser && speakers.length === 1 && run.decision?.participants?.some(
    person => person.provider === item.provider && person.model && person.model !== item.model);
  const subtitle = [label, sameProvider && item.model, speakers.length === 1 && speakers[0].assignment?.label].filter(Boolean).join(" · ");
  const target = isUser && item.target_provider ? `@${providerName(item.target_provider)}` : "";
  const carried = isUser && item.forwarded_from;
  const text = el("div", { class: carried ? "carried-note" : "team-chat-bubble" });
  if (item.later_user_notes?.length) {
    const notes = run.discussion.filter(entry => item.later_user_notes.includes(entry.id));
    text.append(el("details", {class: "turn-reference", dataset: {analysisKey: item.id + "/updates"}}, [
      el("summary", {text: item.draft_withheld ? "旧稿未包含新补充 · 查看补充" : "依据补充前的信息 · 查看后续补充"}),
      ...notes.map(entry => el("blockquote", {text: entry.content})),
    ]));
  }
  const address = (item.content || "").trimStart().replace(/^[@＠]\s*/, "").toLowerCase();
  if (!carried && target && ![target.slice(1), item.target_provider].some(name => address.startsWith(name.toLowerCase()))) {
    text.append(el("span", { class: "team-chat-mention", text: target + " " }));
  }
  const renderText = value => !isUser && window.RoundtableMessage ? window.RoundtableMessage.render(value) : document.createTextNode(value);
  const turn = window.RoundtableDiscussion?.turnPresentation(item);
  const draftFirst = !isUser && !turn && item.draft_first === true && item.sendable_text &&
    typeof window.RoundtableMessage?.shortReply === "function";
  if (carried) {
    text.append(el("details", {class: "turn-reference", dataset: {analysisKey: item.id + "/origin"}}, [
      el("summary", {text: ["查看随附的历史补充", target].filter(Boolean).join(" · ")}),
      el("blockquote", {text: item.content}),
      copyButton("复制消息", item.content),
    ]));
  } else if (turn) {
    const key = JSON.stringify([run.id, item.id || item.role, item.provider, item.created_at]);
    if (turn.reference) text.append(el("details", {class: "turn-reference", dataset: {analysisKey: key + "/source"}}, [
      el("summary", {text: turn.reference.label}), el("blockquote", {text: turn.reference.text}),
    ]));
    if (item.sendable_text && window.RoundtableMessage) {
      if (turn.decision) text.append(el("span", {class: "turn-decision", text: turn.decision}));
      text.append(window.RoundtableMessage.render(turn.text, null, false, item.sendable_text));
    } else if (turn.text) text.append(el("p", {class: "discussion-turn-text"}, [
      turn.decision ? el("span", {class: "turn-decision", text: turn.decision}) : null, document.createTextNode(turn.text),
    ]));
    if (item.turn?.reply_to?.evidence_ids) {
      text.append(...window.RoundtableMessage.sourceDetails(run.decision, item.turn.reply_to.evidence_ids));
    }
    if (turn.detail) text.append(el("details", {class: "full-analysis", dataset: {analysisKey: key}}, [
      el("summary", {text: turn.detailLabel}), el("div", {class: "analysis-original"}, [renderText(turn.detail)]),
    ]));
  } else if (item.draft_withheld) {
    text.append(el("details", {class: "full-analysis", dataset: {analysisKey: item.id + "/prior"}}, [
      el("summary", {text: "查看当时的回复说明"}),
      el("div", {class: "analysis-original"}, [renderText(item.content)]),
    ]));
  } else if (!isUser && item.output_format?.type === "json") {
    text.append(window.RoundtableMessage.literalJSON(item.content));
  } else if (draftFirst) {
    text.append(window.RoundtableMessage.shortReply(item.content, item.sendable_text, run.id + "/" + item.id + "/reply"));
  } else if (!isUser && item.sendable_text && window.RoundtableMessage) {
    text.append(window.RoundtableMessage.render(item.content, null, false, item.sendable_text));
  } else if (!isUser && item.answer_chart && window.RoundtableMessage && !item.output_format?.calculation_warning) {
    text.append(window.RoundtableMessage.render(item.content, null, false, null, item.answer_chart, item.id));
  } else text.append(renderText(item.content || ""));
  if (!isUser && item.draft_change && item.sendable_text) {
    window.RoundtableMessage?.showDraftChange?.(text, item);
  }
  if (!isUser && item.output_format?.calculation_warning) {
    text.prepend(formatFeedback(item, run));
  } else if (!isUser && (item.schedule_warning || item.number_warning)) {
    text.prepend(chartWarning(item.schedule_warning, item.number_warning));
  } else if (!isUser && item.output_format?.issues?.length) {
    text.append(formatFeedback(item, run));
  }
  if (!isUser && item.review_passage) {
    const passage = answerReviews.passage(item);
    if (passage) text.append(passage);
  }
  if (!isUser && (item.source_quotes?.length || item.source_warning) && window.RoundtableMessage?.directSources) {
    const sources = window.RoundtableMessage.directSources(item, text);
    if (item.source_warning) {
      const warning = sources.querySelector(".direct-source-warning");
      if (warning) appendRevisionAction(warning, item, run, "补查出处",
        "请按本轮勾选的资料复核上一条回复，标明出处并附上对应原文。找不到依据时请说明，纠正不符合资料的说法。");
    }
    text.append(sources);
  }
  if (run.decision?.concise_reply === item.content && members.length > 1) {
    text.append(el("details", {class: "full-analysis", dataset: {analysisKey: run.id + "/members"}}, [
      el("summary", {text: "查看成员答复"}),
      ...members.map(member => el("p", {}, [el("strong", {text: providerName(member.provider) + "："}), document.createTextNode(member.content)])),
    ]));
  }
  let reassessment = null;
  if (isUser && item.reassessment) {
    const {changes, missing} = item.reassessment;
    const underway = ["queued", "running", "awaiting_input"].includes(run.status);
    const gap = missing.length && missing.join("、") + (underway ? " 暂无复评" : " 未记录复评");
    const title = [changes.length && `${changes.length} 位成员已复评`, gap].filter(Boolean).join(" · ");
    reassessment = changes.length ? el("details", {class:"note-recheck", dataset:{analysisKey:item.id + "/reassessment"}}, [
      el("summary", {text:title}),
      ...changes.map(change => el("p", {}, [el("strong", {text:change.by + " · " + change.label}), "　" + change.reason])),
    ]) : el("small", {class:"team-chat-status", text:title});
  }
  const copyLabel = isUser ? "复制消息" : item.sendable_text ? "复制完整回复" : "复制回复";
  const body = turn?.text && !turn.detail ? [turn.decision, turn.text].filter(Boolean).join("。") : item.content || "";
  const copyText = item.full_text || (item.later_user_notes?.length ? "【依据补充前的信息】\n" + body : body);
  const copy = draftFirst || carried ? null : copyButton(copyLabel, copyText);
  const quote = answer && !turn && !item.draft_withheld && !item.later_user_notes?.length &&
    run.decision?.response_kind === "direct_member" ?
    window.RoundtableFollowup?.answerButton?.(text, item.content, messageIcon("quote")) : null;
  const review = !isUser && run.status === "completed" && run.decision && typeof answerReviews !== "undefined"
    ? answerReviews.action({kind:"turn", id:run.id, text:item.full_text || item.content,
      role:run.decision.concise_reply === item.content && members.length > 1 ? "concise" : item.role}) : null;
  const repeat = answer && run.decision?.response_kind === "direct_member" && currentTask()?.runs?.[0]?.id === run.id
    ? el("button", {type:"button", class:"message-action", "aria-label":"换个模型回答",
      dataset:{repeatRun:run.id,hint:"换个模型回答"}, onclick:event => prepareAlternateAnswer(event.currentTarget)}, [messageIcon("repeat")]) : null;
  const status = isUser ? window.RoundtableDiscussion.noteReceipt(run, item.status, providerName, item.target_provider) : "";
  return el("article", { class: `team-chat-message${isUser ? " is-user" : ""}`, dataset: isUser ? {userTurn: item.id} : answer ? {message: answer.id} : {} }, [
    carried ? null : teamChatAvatar(item.provider, isUser),
    el("div", { class: "team-chat-message-body" }, [el("div", { class: "team-chat-meta" }, [el("strong", { text: name, title: metadata }), !isUser && subtitle ? el("span", {text:subtitle}) : null]), text, copy, quote, repeat, review,
      answer && !item.draft_withheld && copy ? fileExportButton(copyText) : null,
      answer ? journal.controls(answer,{source:item.draft_withheld ? null : copyText,content:text}) : null, ...speakers.flatMap(({member}) => memberReplyActions(member, run)), status && !reassessment ? el("small", { class: "team-chat-status", text: status }) : null, reassessment]),
  ]);
}
function fileExportButton(text) {
  if (!text || !window.RoundtableCopies) return null;
  return el("button", {type:"button", class:"message-action office-export", "aria-label":"导出文件",
    dataset:{hint:"导出文件"}, onclick:() => window.RoundtableCopies.exportText(text, {openForm, api, el})},
    [messageIcon("download")]);
}
function copyButton(label, text, className = "message-action") {
  const copy = el("button", {type: "button", class: className, "aria-label": label, dataset:{hint:label}}, [messageIcon("copy")]);
  let reset;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      if (!copy.isConnected) return;
      copy.replaceChildren(messageIcon("copied"));
      copy.setAttribute("data-copied","");
      showToast("已复制");
      clearTimeout(reset);
      reset = setTimeout(()=>{
        copy.replaceChildren(messageIcon("copy"));
        copy.removeAttribute("data-copied");
      },1600);
    }
    catch { showToast("复制失败，请选中文字复制。", true); }
  });
  return copy;
}
function teamChatHistory(run) {
  const discussion = Array.isArray(run.discussion) ? run.discussion : null;
  const items = discussion || (run.steps || []).filter((step) => step.status === "completed" && step.output && step.role !== "planner").map((step) => ({kind: "assistant", id: step.id, role: step.role, provider: step.provider, label: step.label, content: step.output}));
  return el("div", { class: "team-chat-history", "aria-label": "团队讨论记录" }, items.length
    ? items.filter((item) => item.content).map((item) => teamChatMessage(item, run))
    : [el("p", { class: "team-scope", text: "成员完成发言后会显示在这里。" })]);
}
function allTeamRuns() {
  return state.tasks.filter(task => !task.superseded_by).flatMap((task) => task.runs || []).sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")) || String(b.id).localeCompare(String(a.id)));
}
function interjectionRun() {
  const draft = interjectionDraft();
  if (draft?.kind === "clarification" && draft.text === composerText().trim()) return null;
  const latest = currentTask()?.runs?.[0];
  if ((draft?.text || draft?.target) && draft.text === composerText().trim()) {
    const origin = latest?.id === draft.runId ? latest : allTeamRuns().find(item => item.id === draft.runId);
    // A question arriving mid-draft must not turn a supplement into consent to resume.
    return origin || {id: draft.runId, status: "unavailable"};
  }
  if (!latest || !["decision_v1", "adaptive"].includes(latest.workflow)) return null;
  if (["running", "queued"].includes(latest.status)) return latest;
  return null;
}
function interjectionDraft(id = state.conversation?.id) {
  if (!id || !state.user) return null;
  if (state.teamChatDrafts.has(id)) return state.teamChatDrafts.get(id);
  try {
    const saved = JSON.parse(sessionStorage.getItem(`roundtable:interjection:${state.user.id}:${id}`) || "null");
    if (typeof saved?.runId === "string" && typeof saved.text === "string") {
      state.teamChatDrafts.set(id, saved); return saved;
    }
  } catch { /* In-memory use still works. */ }
  return null;
}
function saveInterjectionDraft(id, draft) {
  if (!id || !state.user) return;
  if (draft) state.teamChatDrafts.set(id, draft); else state.teamChatDrafts.delete(id);
  try {
    const key = `roundtable:interjection:${state.user.id}:${id}`;
    if (draft) sessionStorage.setItem(key, JSON.stringify(draft)); else sessionStorage.removeItem(key);
  } catch { /* In-memory use still works. */ }
}
function formatFeedback(item, run) {
  const warning = item.output_format.calculation_warning;
  const feedback = el("div", {class:"format-feedback" + (warning ? " calculation-feedback" : "")}, [
    warning ? el("strong", {text:"算式需要核对"}) : null,
    el("span", {text:warning || item.output_format.issues.join(" ")}),
  ]);
  if (item.output_format.request) {
    const task = warning ? "请修正上一条回复。" : "请保留原意，按上次要求重写上一条回复。";
    appendRevisionAction(feedback, item, run, "填入修改要求", task + item.output_format.request);
  }
  return feedback;
}

const switchRequest = "请换个模型再答一次。";
function canSwitchAnswer(run, members) {
  return run?.status === "completed" && run.decision?.response_kind === "direct_member" &&
    !state.conversation?.included_sources_count && !state.conversation?.acceptance_cases?.length &&
    state.messages.findLast(message => !message.superseded_by)?.id === run.decision.result_message_id &&
    members.length > 1 && chatAvailable("text") &&
    Boolean(window.RoundtableDelivery.alternateMember(switchRequest, members, run));
}
function priorSwitchProvider(run) {
  if (run?.decision?.response_kind !== "direct_member") return "";
  const [before, question, answer] = state.messages.filter(message => !message.superseded_by).slice(-3);
  if (answer?.id !== run.decision.result_message_id || before?.role !== "assistant" || question?.role !== "user" ||
      !window.RoundtableDelivery.isSwitch(question.content)) return "";
  const earlier = allTeamRuns().find(entry => entry.decision?.result_message_id === before.id);
  return earlier?.decision?.response_kind === "direct_member" ? earlier.decision.direct_provider : "";
}
function prepareAlternateAnswer(button) {
  const input = $("#message-input");
  const run = currentTask()?.runs?.[0];
  if (run?.id !== button.dataset.repeatRun || !canSwitchAnswer(run,selectedMembers()) || input.disabled ||
      state.activeSave || state.activeReply || state.messageEdit || state.pendingConsent || sourcesUI?.getState().busy ||
      pendingSubmission(state.conversation?.id)) return;
  if (composerText() || interjectionDraft()?.text) {
    showToast("输入框已有草稿，请先保留或清空草稿。"); input.focus(); return;
  }
  setDeliveryMode("text");
  input.value = switchRequest;
  input.dispatchEvent(new Event("input",{bubbles:true}));
  // Always reuse the ordinary recipient, scope and cost confirmation.
  // The global mode and selected roster remain unchanged.
  promptAIConsent("send", null, false, button);
}
function switchDraft(member) {
  if (!member || state.consentAction !== "send" || !$("#consent-current").checked ||
      !window.RoundtableDelivery.isSwitch(state.consentDraft?.text)) return "";
  const members = selectedMembers();
  if (!canSwitchAnswer(currentTask()?.runs?.[0], members) ||
      !["auto", "quick"].includes(effectiveDiscussionMode(members.length))) return "";
  const text = window.RoundtableDelivery.switchQuestion(state.messages, allTeamRuns(), providerName(member.provider));
  if (!text) return "";
  if (window.RoundtableText.tooLong(text, window.RoundtableText.messageLimit) ||
      window.RoundtableDelivery.discussionChoice(text).provider !== member.provider ||
      window.RoundtableDelivery.requestedMode(text) !== "text") return "";
  return text;
}
function fillSwitchQuestion(draft, member, text) {
  const input = $("#message-input");
  if (!text || state.consentDraft !== draft || draft.text !== composerText() || input.disabled ||
      draft.choice?.memberId !== member.id || state.pendingConsent !== modelIdentity() ||
      state.activeReply || state.activeSave || switchDraft(member) !== text) return;
  writeComposer(text);
  // Editing closes consent and preserves only the narrow scope. The user
  // can now revise the question and must review it again before sending.
  input.dispatchEvent(new Event("input", {bubbles:true}));
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}
function appendRevisionAction(container, item, run, label, request) {
  const latest = () => run.status === "completed" && currentTask()?.runs?.[0]?.id === run.id &&
    state.messages.filter(message => !message.superseded_by).at(-1)?.id === run.decision?.result_message_id;
  if (!latest() || !item.provider || item.later_user_notes?.length) return;
  const name = providerName(item.provider);
  container.append(el("button", {type:"button", class:"report-question", text:label,
    title:"在输入框准备给 " + name + " 的修改要求，由你确认发送",
    onclick:() => {
      const input = $("#message-input");
      if (!latest() || input.disabled || state.activeSave || state.messageEdit || interjectionDraft()?.receipt) {
        showToast("会话状态已变化，请先查看最新消息。"); return;
      }
      if (composerText().trim()) {
        showToast("输入框已有草稿，请先保留或清空草稿。"); input.focus(); return;
      }
      if (item.source_warning && !state.conversation?.included_sources_count)
        showToast("当前没有勾选资料，发送前请选好要核对的原文。");
      input.value = "@" + name + " " + request;
      input.dispatchEvent(new Event("input", {bubbles:true}));
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    }}));
}
function memberReplyActions(member, run) {
  if (run.decision?.direct_provider || member.kind !== "assistant" || !member.id || !member.provider ||
      !["running", "queued"].includes(run.status) || interjectionRun()?.id !== run.id) return [];
  const members = run.decision?.selected_members;
  if (members && members.filter(choice => choice.provider === member.provider).length !== 1) return [];
  const name = providerName(member.provider);
  return [el("button", {type: "button", class: "message-action member-reply-action",
    text: "回复 " + name, onclick: () => selectMemberReply(run.id, member.provider, member.id)})];
}
function selectMemberReply(runId, target, stepId) {
  const run = interjectionRun();
  const draft = interjectionDraft();
  const select = $("#team-chat-target");
  if (!run || run.id !== runId || !["running", "queued"].includes(run.status) ||
      state.teamChatSending.has(runId) || state.activeSave || draft?.receipt ||
      !Array.from(select.options).some(option => option.value === target)) return;
  const input = $("#message-input");
  select.value = target;
  saveInterjectionDraft(state.conversation.id, {runId, text: composerText().trim(), target, replyTo: stepId});
  renderInterjectionControls();
  input.focus();
}
function useDraftAsAnswer() {
  const run = interjectionRun();
  if (run?.status !== "awaiting_input" || run.id !== currentTask()?.runs?.[0]?.id ||
      $("#clarification-prompt").hidden || state.activeSave || state.teamChatSending.has(run.id) || interjectionDraft()?.receipt) return;
  saveInterjectionDraft(state.conversation.id, null);
  renderModelControls();
  $("#message-input").focus();
}
function renderInterjectionControls() {
  const run = interjectionRun();
  const select = $("#team-chat-target");
  const direct = run?.decision?.direct_provider;
  $("#team-chat-target-row").hidden = !run || Boolean(direct);
  const pendingAnswer = interjectionDraft();
  if (pendingAnswer?.kind === "clarification" && pendingAnswer.text === composerText().trim() && !state.activeSave) {
    $("#send-message").disabled = false;
    $("#send-message").setAttribute("aria-label", "核对上次回答"); $("#send-message").title = "核对上次回答";
    $("#send-label").textContent = "核对上次回答";
    $("#availability-text").textContent = "上次回答尚未收到回执，按发送可核对同一轮。";
  }
  if (select.dataset.run !== (run?.id || "")) {
    const saved = interjectionDraft();
    const frozen = run?.decision?.selected_members;
    const candidates = frozen ? frozen.map(member => member.provider).filter((provider, i, all) =>
      all.indexOf(provider) === all.lastIndexOf(provider)) :
      [...(run?.steps || []).map(step => step.provider), ...(state.capabilities?.team?.roles || []).map(role => role.provider)];
    const providers = [...new Set([...candidates, saved?.runId === run?.id ? saved?.target : ""].filter(Boolean))];
    select.replaceChildren(el("option", {value: "", text: "全体成员"}), ...providers.map(provider => el("option", {value: provider, text: providerName(provider)})));
    select.dataset.run = run?.id || "";
    const draft = interjectionDraft();
    if (run && draft?.runId === run.id) select.value = draft.target || "";
  }
  const replyContext = $("#member-reply-context");
  const waiting = run?.status === "awaiting_input" && run.id === currentTask()?.runs?.[0]?.id && !$("#clarification-prompt").hidden;
  replyContext.hidden = !run || (!select.value && !waiting);
  if (!run) return;
  const locked = state.teamChatSending.has(run.id) || Boolean(state.activeSave) || Boolean(pendingAnswer?.receipt);
  $("#member-reply-label").textContent = select.value ? "回复 " + providerName(select.value) : "补充给全体成员";
  $("#member-reply-clear").hidden = !select.value;
  $("#member-reply-clear").disabled = locked;
  $("#draft-as-answer").hidden = !waiting;
  $("#draft-as-answer").disabled = locked;
  const open = ["queued", "running", "awaiting_input"].includes(run.status);
  const closed = !open && !["completed", "failed", "needs_review"].includes(run.status);
  const sending = state.teamChatSending.has(run.id);
  const input = $("#message-input");
  input.placeholder = open ? "随时补充信息，或向团队提问…" : closed ? "这条补充属于已停止的讨论…" : "把这条补充留给下一轮…";
  const dispatched = direct && (run.calls_used > 0 || run.steps?.some(step => ["running", "completed"].includes(step.status)));
  const recipient = direct ? (dispatched ? "保存给下一轮" : "保存补充") :
    select.value ? "发送给 " + providerName(select.value) : "发送补充给全体";
  const label = open ? recipient : closed ? "核对这条补充" : "保存给下一轮";
  $("#composer-hint").textContent = `Enter ${label} · Shift + Enter 换行`;
  $("#send-message").setAttribute("aria-label", label);
  $("#send-message").title = label;
  $("#send-label").textContent = sending ? "发送中…" : label;
  $("#send-message").disabled = sending || Boolean(state.activeSave) || !input.value.trim();
  $("#availability-text").textContent = open ? "讨论进行中，随时可以补充。" : closed ? "原轮次已停止，可以核对是否已送达。" : "本轮已结束，这条补充将留给下一轮。";
  if (direct && open) {
    input.placeholder = dispatched ? "补充给下一轮…" : "补充条件…";
    $("#availability-text").textContent = dispatched ? "回复已开始，补充会留给下一轮。" :
      "只问 " + providerName(direct) + "，未赶上的补充留给下一轮。";
  } else if (run.status === "running" && run.decision?.phase === "synthesis") {
    input.placeholder = "补充最新条件…";
    $("#availability-text").textContent = "正在生成建议。此时补充可能需要确认再次调用模型，剩余次数不足时将留给下一轮。";
  }
  if (waiting) {
    input.placeholder = select.value ? "写下给成员的消息…" : "补充本轮信息…";
    $("#availability-text").textContent = select.value ? "点名后仍会等你回答或跳过。" : "发送补充后仍会等你回答或跳过。";
  }
  $("#composer").setAttribute("aria-busy", String(sending || Boolean(state.activeSave)));
  select.disabled = locked;
}
$("#message-input").addEventListener("input", () => {
  const id = state.conversation?.id;
  if (!id) return;
  const text = composerText().trim();
  const select = $("#team-chat-target");
  const runId = select.dataset.run || interjectionRun()?.id;
  const draft = interjectionDraft(id);
  if (!runId || (!text && !select.value)) saveInterjectionDraft(id, null);
  else {
    const replyTo = draft?.runId === runId && draft.target === select.value ? draft.replyTo : null;
    const reuse = draft?.runId === runId && draft.text === text && draft.target === select.value;
    saveInterjectionDraft(id, {runId, text, target: select.value, replyTo, receipt: reuse ? draft.receipt : null,
      waitingMention: reuse && draft.waitingMention});
  }
});
$("#message-input").addEventListener("keydown", (event) => {
  if (event.key !== "@" || $("#team-chat-target-row").hidden || !interjectionRun() ||
      event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
  const before = event.currentTarget.value.slice(0, event.currentTarget.selectionStart);
  if (/[A-Za-z0-9._%+-]$/.test(before)) return;
  event.preventDefault();
  $("#composer-options").open = true;
  const select = $("#team-chat-target"); select.focus();
  try { select.showPicker?.(); } catch { /* Use keyboard selection when needed. */ }
});
$("#draft-as-answer").addEventListener("click", useDraftAsAnswer);
$("#team-chat-target").addEventListener("change", () => {
  const select = $("#team-chat-target");
  const runId = select.dataset.run;
  if (!runId || select.disabled || interjectionDraft()?.receipt) return;
  const text = composerText().trim();
  saveInterjectionDraft(state.conversation.id, text || select.value ? {runId, text, target: select.value} : null);
  $("#composer-options").open = false;
  renderModelControls();
  $("#message-input").focus();
});
$("#member-reply-clear").addEventListener("click", () => {
  const select = $("#team-chat-target");
  select.value = "";
  select.dispatchEvent(new Event("change"));
});
async function sendInterjection(run, content) {
  const conversationId = state.conversation?.id;
  const input = $("#message-input");
  const original = composerText();
  if (state.teamChatSending.has(run.id) || state.activeSave) return;
  if (window.RoundtableText.tooLong(content, window.RoundtableText.supplementLimit)) { showToast("每条补充最多 2000 字，可分两次发送。", true); return; }
  const draft = interjectionDraft(conversationId);
  const target = draft?.receipt && draft.runId === run.id && draft.text === content ? draft.target : $("#team-chat-target").value;
  const replyTo = draft?.runId === run.id && draft.target === target ? draft.replyTo : null;
  const replay = draft?.text === content && draft.target === target && draft.runId === run.id && draft.receipt;
  const receipt = replay || crypto.randomUUID();
  const waitingMention = replay ? draft.waitingMention : Boolean(target && run.status === "awaiting_input");
  saveInterjectionDraft(conversationId, {runId: run.id, text: content, target, replyTo, receipt, waitingMention});
  const request = {runId: run.id, auth: state.authVersion, version: state.viewVersion, receipt};
  const current = () => state.conversation?.id === conversationId && state.authVersion === request.auth && state.viewVersion === request.version;
  state.teamChatSending.set(run.id, request);
  renderModelControls();
  try {
    const result = await api(`/api/conversations/${encodeURIComponent(conversationId)}/team-messages`, {method: "POST", signal: AbortSignal.timeout?.(30000),
      body: {run_id: run.id, content, target_provider: target, client_request_id: receipt,
        ...(waitingMention ? {intent: "clarification_mention"} : {}), ...(replyTo ? {reply_to_step: replyTo} : {})}});
    if (state.authVersion !== request.auth) return;
    if (result?.accepted !== true) throw new Error("补充的保存状态尚未确认，请用原文重试。");
    if (interjectionDraft(conversationId)?.receipt === receipt) saveInterjectionDraft(conversationId, null);
    composerDrafts.forget(conversationId, original);
    if (state.conversation?.id !== conversationId || state.view !== "roundtable") return;
    if (composerText() === original) {
      writeComposer(""); $("#team-chat-target").value = "";
      composerDrafts.remember(); resizeComposer();
    }
    if (result.status === "mention_queued") showToast("已点名，等待成员回复。");
    else if (result.reply_style_applied) showToast(result.message.content);
    else if (result.continuation_required) showToast("本轮已结束，补充已保存给下一轮。");
    else if (!run.decision?.direct_provider) showToast("补充已保存。");
    state.conversationRevision++;
    await reloadConversation(conversationId, state.viewVersion).catch(() => {
      if (current()) showToast("补充已保存，暂时无法刷新本轮进度。", true);
    });
  } catch (error) {
    if ([400, 404, 409, 429].includes(error.status) && state.authVersion === request.auth &&
        interjectionDraft(conversationId)?.receipt === receipt) {
      saveInterjectionDraft(conversationId, {runId: run.id, text: content, target, replyTo});
    }
    if (current()) {
      if (error.code === "interjection_round_closed" || error.status === 404) {
        openForm("这条补充所属的讨论已结束", [], "转为当前草稿", async () => {
          if (!current() || composerText() !== original) return;
          saveInterjectionDraft(conversationId, null); renderModelControls(); input.focus();
        }, "保留原文后，你可以修改并决定是否发送给当前讨论。");
      } else showToast(error.status && error.status < 500 ? error.message : "补充尚未收到回执，可以用原文重试。", true);
      if (error.status === 409) await reloadConversation(conversationId, request.version).catch(() => {});
    }
  } finally {
    if (state.teamChatSending.get(run.id) === request) state.teamChatSending.delete(run.id);
    if (current()) renderModelControls();
  }
}
function decisionRecord(run, opened) {
  const decision = run.decision;
  if (run.workflow !== "decision_v1" || !decision) return null;
  const recordId = `${run.id}-decision`;
  const brief = decision.brief || {};
  const names = {goal: "目标", metrics: "衡量指标", constraints: "硬约束", preferences: "偏好", assumptions: "假设", unknowns: "未知项", answers: "用户补充"};
  const briefRows = Object.entries(names).filter(([key]) => brief[key]).map(([key, label]) =>
    el("p", {}, [el("strong", {text: `${label}：`}), document.createTextNode(brief[key])]));
  const evidence = Array.isArray(decision.evidence) ? decision.evidence : [];
  const findings = [...(decision.reviews || []), ...(decision.extra_round?.reviews || [])];
  const responses = [...(decision.responses || []), ...(decision.extra_round?.responses || [])];
  const statuses = {supported: "依据支持", refuted: "依据反驳", unverified: "暂无法核实", user_decision: "待用户确定"};
  const evidenceNodes = evidence.map(item => {
    const label = item.type === "calculation" ? `系统计算 · ${item.status === "executed" ? "已执行" : "未执行"}` : item.type === "user" ? "用户提供" : "选定资料";
    const body = item.type !== "calculation" ? item.excerpt : item.status === "executed"
      ? `${item.expression} = ${item.result}` : [item.expression, item.result].filter(Boolean).join(" · ");
    return el("li", {}, [el("strong", {text: `${item.id} · ${label}`}), el("p", {text: body || ""}),
      el("p", {class: "team-scope", text: [item.name, item.source, item.scope, item.url].filter(Boolean).join(" · ")})]);
  });
  const findingNodes = findings.map(item => {
    const claim = (decision.analyses || []).flatMap(a => a.claims || []).find(c => c.id === item.claim_id);
    const response = responses.find(r => r.finding_id === item.id);
    const status = item.verdict === "unverified" && item.metric_limit_explained
      ? "指标关系未证实" : statuses[item.verdict] || "暂无法核实";
    const skipped = item.verdict === "supported" && item.important === false && item.evidence_ids?.length &&
      decision.reviews?.includes(item) && decision.skipped_agreements?.includes(item.author);
    return el("li", {}, [el("strong", {text: `${status} · ${claim?.text || item.claim_id}`}),
      el("p", {text: item.reason || ""}), el("p", {class: "team-scope", text: `影响：${item.impact || "未说明"}；依据：${(item.evidence_ids || []).join("、") || "暂无可追溯依据"}`}),
      response ? el("p", {text: `提出者回应：${response.reason}`}) :
        el("p", {class: "team-scope", text: skipped ? "已记录认可理由和依据，无需重复回应。" : "尚无回应记录。"})]);
  });
  const detail = el("details", {class: "team-system-check", dataset: {record: recordId}}, [
    el("summary", {text: "问题说明、依据与分歧"}),
    briefRows.length ? el("div", {}, briefRows) : el("p", {class: "team-scope", text: "成员正在整理问题。"}),
    el("p", {class: "team-scope", text: "来源原文与实际计算分别记录；资料是否支持主张属于模型判断，不代表外部事实已经证实。"}),
    evidenceNodes.length ? el("ul", {}, evidenceNodes) : el("p", {class: "team-scope", text: "尚无可追溯的资料或计算记录。"}),
    findingNodes.length ? el("ul", {}, findingNodes) : el("p", {class: "team-scope", text: "尚无交叉核验记录。"}),
    decision.stop_reason ? el("p", {text: `停止原因：${decision.stop_reason}`}) : null,
  ]);
  detail.open = opened.has(recordId); return detail;
}
function renderWaitLine(latest) {
  const pending = state.activeReply?.conversationId === state.conversation?.id && Boolean(state.conversation);
  const attempts = latest?.status === "failed" ? (latest.calls_used ? ` · 已记录 ${latest.calls_used} 次调用尝试，可能计费；未自动重试` : " · 没有记录模型调用尝试；未自动重试") : "";
  const submitting = pending && !state.activeReply.runId && !state.activeReply.submitted && !["queued", "running"].includes(latest?.status);
  const wait = window.RoundtableDiscussion.waiting(latest, submitting, providerName);
  const offline = wait.busy && !submitting && navigator.onLine === false &&
    [state.activeReply, state.memberMonitor].some(request => request?.submitted && monitoringCurrent(request));
  const progress = offline ? "网络已断开，联网后自动查看进度。不会重复发送。" :
    wait.text || (latest?.status === "failed" ? `本轮未完成${attempts}` : "");
  $("#team-wait-mark").hidden = offline || !wait.busy;
  $("#team-progress").hidden = !progress;
  if ($("#team-progress-text").textContent !== progress) $("#team-progress-text").textContent = progress;
  $("#team-progress-text").hidden = !progress;
  window.RoundtableTiming?.monitor($("#discussion-time"), offline ? null : latest);
}
function renderTeamProgress(task, runs) {
  const latest = task?.runs?.[0];
  const labels = { queued: "已排队", running: "协作中", awaiting_input: "等你回复", completed: "成果已保存", failed: "本轮未完成", paused: "已暂停", needs_review: "核验待修订" };
  renderWaitLine(latest);
  window.RoundtableDiscussion.renderStages($("#discussion-stages"), latest);
  const recordSignature = JSON.stringify(runs.map((run) => ({...run, steps: (run.steps || []).map((step) => step.status === "running" ? {...step, output: ""} : step)})));
  if ($("#team-runs").dataset.signature === recordSignature) return;
  $("#team-runs").dataset.signature = recordSignature;
  const opened = new Set([...$("#team-runs").querySelectorAll("details[open]")].map((node) => node.dataset.record));
  const renderedRuns = runs.map((run, runIndex) => {
    const stepLabels = { pending: "等待处理", running: "处理中", completed: "已完成", failed: "未完成", skipped: "未执行", paused: "已暂停" };
    const isQuick = run.status === "completed" && ['quick', 'quick_group', 'direct_member'].includes(run.decision?.response_kind);
    const steps = (run.steps || []).filter(step => !isQuick || step.status !== "skipped").map((step, index) => {
      const recordId = `${run.id}-${step.role}-${index}`;
      const detail = el("details", { class: `team-step${step.status === "running" ? " is-running" : ""}`, dataset: { record: recordId } }, [
        el("summary", {}, [el("span", { class: "team-step-number", text: String(index + 1), "aria-hidden": "true" }), el("span", { class: "team-step-title", text: step.label || step.role }), el("span", { class: "team-step-status", text: stepLabels[step.status] || "等待处理" })]),
        el("p", { class: "team-step-model", text: `${providerName(step.provider)} · ${step.model || "未配置模型"}` }),
        step.output && step.status !== "running" ? el("div", { class: "team-step-output", text: step.output }) : null,
        step.error ? el("p", { class: "team-step-error", text: step.error }) : null,
        !step.output && !step.error ? el("p", { class: "team-scope", text: "尚无阶段成果。" }) : null,
      ]);
      detail.open = opened.has(recordId); return detail;
    });
    const systemChecks = (Array.isArray(run.checks) ? run.checks : []).map((report, index) => {
      const recordId = `${run.id}-system-check-${report.stage || "unknown"}-${index}`;
      const stageLabel = ({ synthesizer: "首次文件", repair: "修订后文件" })[report.stage] || "阶段文件";
      const checkLabels = { passed: "通过", failed: "未通过", not_run: "未执行" };
      const checks = Array.isArray(report.checks) ? report.checks : [];
      const detail = el("details", { class: "team-system-check", dataset: { record: recordId } }, [
        el("summary", {}, [el("strong", { text: `系统检查 · ${stageLabel}` }), el("span", { text: report.passed === true ? "已执行的检查通过" : "发现待处理项" })]),
        el("p", { class: "team-scope", text: report.scope || "检查文件格式与部分源码语法；没有运行生成的程序。" }),
        checks.length ? el("ul", { class: "artifact-checks" }, checks.map((check) => el("li", { class: check.status === "failed" ? "check-failed" : "" }, [
          el("span", { class: "check-status", text: checkLabels[check.status] || "未确认" }),
          el("div", {}, [el("strong", { text: [check.path, check.check].filter(Boolean).join(" · ") || "文件检查" }), el("p", { text: check.detail || "" })]),
        ]))) : el("p", { class: "team-scope", text: "没有可展示的检查项目。" }),
        acceptanceExecution(report, run.acceptance_cases?.length || 0),
        el("p", { class: "team-scope", text: "每项检查分别记录通过、未通过或未执行。模型自行声明的测试结果不作为系统执行证据。" }),
      ]);
      detail.open = opened.has(recordId); return detail;
    });
    const plan = run.plan;
    let planView = null;
    if (plan && Array.isArray(plan.work_items)) {
      const recordId = `${run.id}-plan`;
      const names = { analysis: "分析", material_research: "材料研究", coding: "编程", critique: "质疑与审查", writing: "写作" };
      planView = el("details", { class: "team-system-check", dataset: { record: recordId } }, [
        el("summary", {}, [el("strong", { text: "任务计划与验收条件" }), el("span", { text: `${plan.work_items.length} 项分工` })]),
        el("p", { text: plan.goal || "" }),
        el("ul", {}, (plan.criteria || []).map((item) => el("li", { text: item }))),
        ...plan.work_items.map((item, index) => el("div", { class: "team-step" }, [el("strong", { text: `工作 ${index + 1} · ${names[item.specialty] || item.specialty}` }), el("p", { text: item.instruction }), el("p", { class: "team-scope", text: item.depends_on?.length ? `接续工作：${item.depends_on.map((id) => String(plan.work_items.findIndex((prior) => prior.id === id) + 1)).join("、")}` : "计划未列依赖；此流程的成员仍可能看到此前公开讨论。" })])),
      ]);
      planView.open = opened.has(recordId);
    }
    const sourceView = run.sources?.length ? el("details", { class: "team-system-check" }, [
      el("summary", { text: `本轮参考资料 · ${run.sources.length} 份` }),
      el("ul", {}, run.sources.map(source => el("li", {}, [
        el("strong", { text: `[${source.reference}] ${source.name}` }),
        el("span", { text: ` · ${source.char_count} 字符` }),
        source.kind === "web" ? el("p", { text: source.source_url }) : null,
      ]))), el("p", { class: "team-scope", text: "这里记录启动时选定的资料，后续选择不改变本轮记录。网页读取不代表事实核验。" }),
    ]) : null;
    const timing = window.RoundtableTiming?.metrics(run) || [];
    const usage = run.token_usage && run.token_usage.total_tokens > 0 ? run.token_usage : null;
    const usageParts = usage ? [
      `输入 ${usage.prompt_tokens.toLocaleString("zh-CN")}`,
      `输出 ${usage.completion_tokens.toLocaleString("zh-CN")}`,
      `共 ${usage.total_tokens.toLocaleString("zh-CN")} tokens`,
      ...(usage.reasoning_tokens > 0 ? [`含思考 ${usage.reasoning_tokens.toLocaleString("zh-CN")}`] : []),
      ...(usage.cached_tokens > 0 ? [`缓存命中 ${usage.cached_tokens.toLocaleString("zh-CN")}`] : []),
    ] : [];
    const details = el("details", { class: "team-chat-details", dataset: { record: `${run.id}-details` } }, [el("summary", { text: "查看阶段记录与检查" }),
      timing.length ? el("p", { class: "team-scope", text: timing.join(" · ") }) : null,
      usageParts.length ? el("p", { class: "team-scope team-usage", text: `本轮用量：${usageParts.join(" · ")}` }) : null,
      isQuick ? null : decisionRecord(run, opened), sourceView, acceptanceRunSnapshot(run, opened), planView, ...steps, ...systemChecks]);
    details.open = opened.has(`${run.id}-details`);
    const historyId = `${run.id}-discussion`;
    const discussion = run.workflow === "decision_v1" ? null : el("details", { class: "team-chat-details", dataset: { record: historyId } }, [el("summary", { text: "查看团队发言" }), teamChatHistory(run)]);
    if (discussion) discussion.open = opened.has(historyId);
    const headingUsage = usage ? ` · ${usage.total_tokens.toLocaleString("zh-CN")} tokens` : "";
    return el("section", { class: "team-run" }, [el("div", { class: "team-run-heading" }, [el("span", { text: `${labels[run.status] || "等待处理"} · 已尝试 ${run.calls_used || 0}/${run.max_calls || 5} 次调用${headingUsage}` }), el("time", { datetime: run.created_at || "", text: dateText(run.created_at) })]), discussion, details]);
  });
  const previous = runs.length > 1 ? el("details", { class: "team-run-history", dataset: { record: "previous-runs" } }, [el("summary", { text: `查看之前的记录（${runs.length - 1}）` }), ...renderedRuns.slice(1)]) : null;
  if (previous) previous.open = opened.has("previous-runs");
  $("#team-runs").replaceChildren(...[renderedRuns[0], previous].filter(Boolean));
}

let searchHighlightTimer;
function focusSearchHit(hit) {
  const node = Array.from($("#messages").querySelectorAll("[data-message]")).find(n=>n.dataset.message===hit.id);
  if (!node) {showToast("这条消息已变化，请重新搜索。");return;}
  // A DOM range keeps copying, folding and code formatting intact. When
  // the matching passage is folded, land on the message without opening it.
  const pattern = searchPattern(hit.query);
  const walk = document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
  let target = node;
  for (let text; (text = walk.nextNode());) {
    const match = pattern.exec(text.data);
    if (!match || text.parentElement.closest("button, [hidden], [aria-hidden=true]")) continue;
    const range = document.createRange();
    range.setStart(text,match.index); range.setEnd(text,match.index+match[0].length);
    if (!range.getClientRects().length) continue;
    target = range;
    break;
  }
  clearTimeout(searchHighlightTimer);
  CSS.highlights?.delete("roundtable-match");
  $(".search-landing")?.classList.remove("search-landing");
  if (target !== node && CSS.highlights && window.Highlight)
    CSS.highlights.set("roundtable-match",new Highlight(target));
  node.tabIndex = -1;
  node.classList.add("search-landing");
  const fits = node.offsetHeight + 16 <= $("#chat-scroll").clientHeight;
  jumpToChatSection(fits ? node : target,node);
  searchHighlightTimer = setTimeout(()=>{
    CSS.highlights?.delete("roundtable-match");
    node.classList.remove("search-landing");
  },4000);
}
async function openConversation(id, hit = null) {
  closeAiConsent();
  resetSources();
  closeAcceptanceEditor();
  composerDrafts.remember();
  stopReplyWaiting("navigation");
  if (state.conversation?.id !== id) { state.messageEdit = null; $("#conversation-menu").open = false; $("#team-record").open = false; $("#work-log").open = false; }
  const version = ++state.viewVersion;
  const data = await api(`/api/conversations/${encodeURIComponent(id)}`);
  if (version !== state.viewVersion) return;
  const switched = state.conversation?.id !== id;
  state.conversation = data.conversation; state.messages = data.messages || []; state.tasks = data.tasks || [];
  if (switched) restoreRoundOptions();
  rememberConversation();
  composerDrafts.restore();
  restoreConversationMode();
  if (["completed", "paused"].includes(currentTask()?.status)) delete state.replyFeedback[id];
  await switchView("roundtable"); renderConversationList();
  if (hit && state.view === "roundtable" && state.conversation?.id === id) focusSearchHit(hit);
  if (pendingSubmission(id)) void checkPendingSubmission(id).catch(() => { if (state.conversation?.id === id) renderReplyFeedback(); });
}
function newConversation(options = {}) {
  closeAiConsent();
  resetSources();
  if (isMfaBlocked()) { showToast("请先完成账号的多因素验证。", true); return; }
  if (!options.skipRemember) composerDrafts.remember();
  stopReplyWaiting("navigation"); state.conversation = null; state.messages = []; state.tasks = []; state.messageEdit = null;
  resetRoundOptions();
  rememberConversation(); state.followLatest = true;
  setDeliveryMode("text");
  $("#conversation-menu").open = false; $("#team-record").open = false; $("#work-log").open = false;
  composerDrafts.restore();
  if (options.projectId) $("#composer-project").value = options.projectId;
  switchView("roundtable"); renderConversationList(); $("#message-input").focus();
}

function hideArtifacts() {
  state.artifactVersion++; $("#artifacts-panel").hidden = true;
  $("#artifacts-toggle").textContent = "历史文件"; $("#artifacts-toggle").setAttribute("aria-expanded", "false");
}
function artifactContextCurrent(context) {
  return Boolean(state.user) && context.authVersion === state.authVersion && context.viewVersion === state.viewVersion && context.artifactVersion === state.artifactVersion && state.view === "roundtable" && state.conversation?.id === context.conversationId && !$("#artifacts-panel").hidden;
}
function renderBundleDetails(artifact) {
  const validation = artifact.validation || {}; const checks = Array.isArray(validation.checks) ? validation.checks : [];
  const labels = { passed: "通过", failed: "未通过", not_run: "未执行" };
  const checkList = el("ul", { class: "artifact-checks" }, checks.map((check) => el("li", { class: check.status === "failed" ? "check-failed" : "" }, [
    el("span", { class: "check-status", text: labels[check.status] || "未确认" }),
    el("div", {}, [el("strong", { text: [check.path, check.check].filter(Boolean).join(" · ") || "文件检查" }), el("p", { text: check.detail || "" })]),
  ])));
  const files = Array.isArray(artifact.files) ? artifact.files : [];
  const fileList = el("div", { class: "artifact-files" }, files.map((file, index) => {
    const content = el("div", { class: "artifact-file-body" });
    const detail = el("details", { class: "artifact-file" }, [el("summary", { text: file.path || `文件 ${index + 1}` }), content]);
    let rendered = false;
    detail.addEventListener("toggle", () => {
      if (!detail.open || rendered) return;
      rendered = true;
      content.append(exportLink(`/api/artifacts/${encodeURIComponent(artifact.id)}/files/${index}`, "下载此文件"), el("pre", { class: "artifact-source" }, [el("code", { text: typeof file.content === "string" ? file.content : "" })]));
    });
    return detail;
  }));
  return el("div", { class: "artifact-detail-content" }, [
    artifact.content ? el("p", { class: "artifact-summary", text: artifact.content }) : null,
    el("h4", { text: validation.passed === true ? "已执行的文件检查通过" : "文件检查仍有待处理项" }),
    el("p", { class: "artifact-scope", text: validation.scope || "仅检查文件格式与部分源码语法，不执行生成的程序。" }),
    checks.length ? checkList : notice("尚无可展示的文件检查记录。"),
    acceptanceExecution(validation),
    el("p", { class: "artifact-scope", text: validation.execution ? "运行情况和独立验收范围以逐项检查记录为准；生成测试的自报结果不能代替独立验收。点击文件名查看内容。" : "源码未实际运行，文件检查不能代替功能测试。点击文件名查看文本内容。" }),
    fileList,
  ]);
}
function artifactCard(artifact, context) {
  const bundle = artifact.kind === "bundle";
  const draft = artifact.review_status === "draft";
  const detailBody = el("div", { class: "artifact-detail-body" });
  const detail = bundle ? el("details", { class: "artifact-detail" }, [el("summary", { text: "查看文件与检查结果" }), detailBody]) : null;
  const card = el("section", { class: "artifact-card" }, [
    el("div", { class: "artifact-card-heading" }, [
      el("div", {}, [el("h3", { text: artifact.name || "成果文件" }), el("p", { class: "artifact-meta", text: [bundle ? `版本 ${artifact.revision || 1}` : "文字文件", bundle ? draft ? "待复核草稿" : "已交付" : "", dateText(artifact.created_at)].filter(Boolean).join(" · ") })]),
      exportLink(`/api/artifacts/${encodeURIComponent(artifact.id)}/download`, bundle ? "下载 ZIP" : "下载"),
    ]),
    bundle ? (nativeLinks(artifact) || fileReviewNote(artifact)) : null,
    bundle && draft ? notice("这是待复核版本，尚未通过全部检查或团队核验。可以在对话中补充修改要求。") : null,
    detail,
  ]);
  if (detail) {
    let loaded = false; let loading = false;
    const load = async () => {
      if (loaded || loading || !artifactContextCurrent(context) || !detail.isConnected) return;
      loading = true; detailBody.replaceChildren(notice("正在读取文件与检查结果…"));
      try {
        const data = await api(`/api/artifacts/${encodeURIComponent(artifact.id)}/detail`);
        if (!artifactContextCurrent(context) || !detail.isConnected) return;
        if (data.artifact?.id !== artifact.id || data.artifact?.kind !== "bundle") throw new Error("成果信息已改变，请重新打开成果列表。");
        detailBody.replaceChildren(renderBundleDetails(data.artifact)); loaded = true;
      } catch (error) {
        if (artifactContextCurrent(context) && detail.isConnected) detailBody.replaceChildren(notice(error.message || "暂时无法读取文件。", true), button("重新加载", load));
      } finally { loading = false; }
    };
    detail.addEventListener("toggle", () => { if (detail.open) void load(); });
  }
  return card;
}
async function loadConversationArtifacts() {
  if (!state.conversation) return;
  const panel = $("#artifacts-panel"); const list = $("#artifacts-list");
  const context = { conversationId: state.conversation.id, viewVersion: state.viewVersion, authVersion: state.authVersion, artifactVersion: ++state.artifactVersion };
  panel.hidden = false; list.replaceChildren(notice("正在读取本对话的成果与历史版本…"));
  $("#artifacts-toggle").textContent = "收起文件"; $("#artifacts-toggle").setAttribute("aria-expanded", "true");
  try {
    const data = await api(`/api/conversations/${encodeURIComponent(context.conversationId)}/artifacts`);
    if (!artifactContextCurrent(context)) return;
    const artifacts = (Array.isArray(data.artifacts) ? data.artifacts : []).slice().sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")) || (Number(b.revision) || 0) - (Number(a.revision) || 0));
    list.replaceChildren(el("h2", { class: "artifact-list-title", text: "本对话的成果" }), el("p", { class: "artifact-history-note", text: "新版本显示在前。历史版本会保留；继续修改时，直接在此对话补充要求。" }), ...(artifacts.length ? artifacts.map((artifact) => artifactCard(artifact, context)) : [notice("尚无成果文件。可以在对话中请团队制作文件。") ]));
  } catch (error) {
    if (artifactContextCurrent(context)) list.replaceChildren(notice(error.message || "暂时无法读取成果。", true), button("重新加载成果", loadConversationArtifacts));
  }
}

function openForm(title, fields, submitLabel, handler, description) {
  state.dialogHandler = handler; $("#dialog-title").textContent = title; $("#dialog-submit").textContent = submitLabel;
  $("#dialog-submit").disabled = false; $("#dialog-error").hidden = true;
  const children = description ? [typeof description === "string" ? notice(description) : description] : [];
  for (const field of fields) {
    const input = field.choices
      ? el("select", {name:field.name}, field.choices.map(([value, text]) => el("option", {value, text})))
      : el(field.multiline ? "textarea" : "input", { name: field.name, ...(field.multiline ? {} : { type: field.type || "text" }), ...(field.required === false ? {} : { required: "" }), ...(field.maxLength ? { maxlength: field.maxLength } : {}), ...(field.placeholder ? { placeholder: field.placeholder } : {}), ...(field.autocomplete ? { autocomplete: field.autocomplete } : {}) });
    input.value = field.value || ""; children.push(el("label", {}, [field.label, input]));
  }
  $("#dialog-fields").replaceChildren(...children); $("#form-dialog").showModal();
}

function createProject() {
  if (isMfaBlocked()) { void switchView("security"); return; }
  openForm("新建项目", [
    {name: "title", label: "项目名称", maxLength: 120},
    {name: "description", label: "你希望完成什么", multiline: true, required: false, maxLength: 4000}
  ], "创建项目", async values => {
    await api("/api/projects", {method: "POST", body: values});
    await refreshWorkspace();
    await switchView("projects");
    showToast("项目已创建");
  });
}
async function projectsPage() {
  const data = await api("/api/projects"); state.projects = data.projects || [];
  const add = button("＋ 新建项目", createProject, "button primary");
  const nodes = [heading("我的项目", "把相关目标与对话放在一起，继续推进。", add)];
  if (!state.projects.length) { nodes.push(empty("给想法一个位置", "创建第一个项目，再把对话归入其中。", "▤")); return nodes; }
  nodes.push(el("div", { class: "card-grid" }, state.projects.map((project) => el("article", { class: "card" }, [el("h2", { text: project.title }), el("p", { text: project.description || "还没有项目说明。" }), el("div", { class: "card-footer" }, [el("small", { text: `创建于 ${dateText(project.created_at)}` }), el("div", {}, [button("开始对话", () => newConversation({projectId: project.id})), document.createTextNode(" "), exportLink(`/api/projects/${encodeURIComponent(project.id)}/export`)])])]))));
  return nodes;
}

async function memoriesPage() {
  const data = await api("/api/memories");
  let entries = data.memories || [];
  const toggle = el("input", {type:"checkbox", role:"switch", "aria-label":"跨对话记忆"});
  toggle.checked = data.enabled;
  const detail = el("p", {id:"memory-policy"});
  toggle.setAttribute("aria-describedby", detail.id);
  const describe = () => {
    detail.textContent = toggle.checked ? "记住长期偏好和背景，在相关对话中提供给参与模型。" :
      "已暂停读取和自动保存。已有记忆会保留，可随时修改或删除。";
  };
  describe();
  toggle.addEventListener("change", async () => {
    const enabled = toggle.checked;
    toggle.disabled = true;
    try {
      await api("/api/memories", {method:"PATCH", body:{enabled}});
      if (toggle.isConnected) showToast(enabled ? "跨对话记忆已开启" : "已暂停学习和使用记忆");
    } catch (error) {
      toggle.checked = !enabled;
      if (toggle.isConnected) showToast(error.message, true);
    } finally { toggle.disabled = false; describe(); }
  });
  const search = el("input", {type:"search", placeholder:"搜索记忆", "aria-label":"搜索记忆", autocomplete:"off", maxlength:120});
  const source = el("select", {"aria-label":"记忆来源"}, [["","全部来源"],["conversation","来自对话"],["manual","手动保存"]]
    .map(([value,text]) => el("option", {value,text})));
  const filter = el("div", {class:"memory-filter"}, [messageIcon("search"),search,source]);
  const summary = el("p", {class:"memory-total",role:"status"});
  const list = el("ul", {class:"memory-list","aria-label":"已保存的记忆"});
  const pageSize = 24;
  let limit = pageSize;
  const more = el("button", {type:"button", class:"memory-more text-button", text:"显示更多"});
  const add = button("添加记忆", () => edit(), "button primary memory-add");
  add.prepend(messageIcon("add"));
  async function change(item, values) {
    if (!item) return api("/api/memories", {method:"POST", body:values});
    try {
      return await api("/api/memories/" + encodeURIComponent(item.id), {
        method: values ? "PATCH" : "DELETE", body:{...values, previous_updated_at:item.updated_at}
      });
    } catch (error) {
      if (list.isConnected && [404,409].includes(error.status)) {
        // Refresh behind the open dialog. The text being edited stays
        // available to copy, and a stale confirmation cannot be replayed.
        const fresh = await api("/api/memories");
        if (list.isConnected) { entries = fresh.memories; render(); }
        throw new Error(error.status === 404 ? "这条记忆已删除。关闭后可查看其他记忆。" : error.message);
      }
      throw error;
    }
  }
  function edit(item) {
    openForm(item ? "修改记忆" : "添加记忆", [
      {name:"content", label:"希望保留的偏好或背景", multiline:true, value:item?.content || "", maxLength:6000}
    ], "保存记忆", async values => {
      const response = await change(item, values);
      if (!list.isConnected) return;
      if (item) entries.splice(entries.indexOf(item),1);
      entries.unshift(response.memory);
      if (!item) { search.value = ""; source.value = ""; }
      render();
      afterDialog = () => {
        const updated = [...list.children].find(row => row.dataset.id === response.memory.id);
        (updated?.querySelector("button") || search).focus();
        showToast(updated ? "记忆已保存" : "已保存，当前筛选条件下不可见");
      };
    });
  }
  function remove(item) {
    const index = [...list.children].findIndex(row => row.dataset.id === item.id);
    openForm("删除这条记忆？", [], "确认删除", async () => {
      await change(item);
      if (!list.isConnected) return;
      entries.splice(entries.indexOf(item),1);
      render();
      afterDialog = () => {
        (list.children[Math.min(index, list.childElementCount-1)]?.querySelector("button") || (entries.length ? search : add)).focus();
        showToast("记忆已删除");
      };
    }, el("div",{class:"memory-confirm"},[
      el("p",{text:item.content,dir:"auto"}), el("small",{text:"删除后不再作为个人记忆引用。原对话中的消息会保留。"})
    ]));
  }
  function action(name, icon, item, handler) {
    const control = button("", () => handler(item), "message-action");
    control.title = name;
    control.setAttribute("aria-label", name);
    control.setAttribute("aria-describedby", "memory-" + item.id);
    control.append(messageIcon(icon));
    return control;
  }
  function memoryBody(item, query, pattern) {
    const raw = item.content;
    const origin = item.source === "conversation" ? "来自对话" : "手动保存";
    const meta = el("small",{text:origin + " · " + dateText(item.updated_at)});
    const id = "memory-" + item.id;
    const text = searchText("memory-text",raw,query);
    text.id = id;
    if (raw.length <= 180 && raw.split("\n",5).length < 5) return el("div",{},[text,meta]);
    // A match may be thousands of characters into a personal note.
    // Render its surroundings, then restore the complete original on demand.
    const start = pattern ? pattern.exec(raw).index : 0;
    const left = Array.from(raw.slice(0,start)).slice(-38).join("");
    const right = Array.from(raw.slice(start)).slice(0,query.length + 62).join("");
    const snippet = (left.length < start ? "…" : "") + left + right + (start + right.length < raw.length ? "…" : "");
    const preview = searchText("memory-text memory-preview",snippet,query);
    preview.id = id;
    const expand = el("button", {type:"button", class:"memory-expand text-button", text:"展开全文",
      "aria-expanded":"false", "aria-controls":id});
    expand.addEventListener("click", () => {
      const opening = !text.isConnected;
      (opening ? preview : text).replaceWith(opening ? text : preview);
      expand.setAttribute("aria-expanded",String(opening));
      expand.textContent = opening ? "收起" : "展开全文";
      const target = opening ? text.querySelector("mark") : preview;
      target?.scrollIntoView({block:"nearest"});
    });
    return el("div",{},[preview,expand,meta]);
  }
  function render() {
    const query = search.value.trim();
    const pattern = query && searchPattern(query);
    const results = entries.filter(item => (!source.value || item.source === source.value) && (!pattern || pattern.test(item.content)));
    filter.hidden = !entries.length;
    summary.textContent = !entries.length ? "还没有记忆。可以先添加一条常用偏好。" :
      !results.length ? "没有匹配的记忆" : (source.value || query ? "找到 " : "已保存 ") + results.length + " 条";
    function appendRows() {
      list.append(...results.slice(list.childElementCount, limit).map(item => el("li", {dataset:{id:item.id}}, [
        memoryBody(item,query,pattern),
        action("修改记忆","edit",item,edit),action("删除记忆","remove",item,remove)
      ])));
      more.hidden = list.childElementCount >= results.length;
    }
    more.onclick = () => {
      const next = list.childElementCount;
      limit += pageSize;
      appendRows();
      list.children[next]?.querySelector("button")?.focus();
    };
    list.replaceChildren();
    appendRows();
  }
  function filterChanged(event) {
    if (event.isComposing) return;
    limit = pageSize;
    render();
  }
  search.addEventListener("input",filterChanged);
  search.addEventListener("compositionend",filterChanged);
  source.addEventListener("change",filterChanged);
  render();
  return [
    el("div",{class:"memory-heading"},[el("h1",{text:"个人记忆"}),add]),
    el("label",{class:"memory-policy"},[el("span",{text:"跨对话记忆"}),toggle,detail]),
    filter,summary,list,more
  ];
}

function row(title, description, actions) { return el("div", { class: "settings-row" }, [el("div", {}, [el("h3", { text: title }), el("p", { text: description })]), el("div", { class: "row-actions" }, Array.isArray(actions) ? actions : [actions])]); }

async function dataPage() {
  const data = await api("/api/data/overview");
  const names = { projects: "项目", conversations: "对话", messages: "消息", tasks: "任务", artifacts: "成果", memories: "记忆" };
  if (data.counts?.decision_notes > 0) names.decision_notes = "复盘记录";
  if (data.counts?.answer_feedback > 0) names.answer_feedback = "回答反馈";
  if (data.counts?.quality_rounds > 0) names.quality_rounds = "历史评估记录";
  const nodes = [heading("数据中心", "查看你的数据，决定如何保存和带走。", exportLink("/api/data/export", "↓ 导出全部数据")), el("div", { class: "stat-grid" }, Object.entries(data.counts || {}).filter(([key]) => names[key]).map(([key, count]) => el("div", { class: "stat-card" }, [el("strong", { text: String(count) }), el("span", { text: names[key] })])))];
  const policy = data.policy || {}; const retention = el("select", { "aria-label": "数据保留期限" }, [{ value: 0, title: "长期保留" }, { value: 30, title: "30 天" }, { value: 90, title: "90 天" }, { value: 365, title: "365 天" }].map((item) => el("option", { value: item.value, text: item.title }))); retention.value = String(policy.retention_days || 0);
  const automatic = el("input", { type: "checkbox", role: "switch", "aria-label": "自动清理超期对话" }); automatic.checked = Boolean(policy.auto_cleanup);
  const autoChoice = el("label", { class: "retention-choice" }, [automatic, "自动清理超期对话"]);
  nodes.push(el("section", { class: "card" }, [row("数据保留偏好", "设置对话的保留期限。清理对话时，关联的消息、任务、成果、复盘记录和反馈会一并删除。", [retention, autoChoice, button("保存", async () => {
    if (automatic.checked && Number(retention.value) === 0) throw new Error("请先选择 30、90 或 365 天的保留期限。");
    const result = await api("/api/data/policy", { method: "POST", body: { retention_days: Number(retention.value), auto_cleanup: automatic.checked, confirm_auto_cleanup: automatic.checked } });
    showToast(result.policy.notice); await switchView("data");
  })]), notice(`${policy.auto_cleanup ? "已开启自动清理，后台服务运行时会处理超期对话。" : "当前为手动清理；勾选并保存后，后台服务运行时会自动处理超期对话。"}进行中的任务会保留。历史备份、导出文件和外部服务需另行处理。`), row("个人数据导出", "下载项目、对话、任务、成果、复盘记录、反馈和个人记忆。导出文件不含密码或认证密钥。", exportLink("/api/data/export", "导出 JSON"))]));
  nodes.push(notice(data.notice || "保留期限设置已保存为偏好。自动定期清理尚待交付，当前不会因设置期限而自动删除数据。"));
  const requests = data.deletion_requests || [];
  nodes.push(el("h2", { class: "section-title", text: "账号注销与删除申请" }), el("section", { class: "card" }, [row("申请注销账号", "提交后记录申请并等待处理。当前版本不会自动删除账号或数据。", button("提交申请", () => openForm("申请注销账号", [{ name: "password", label: "输入当前密码确认", type: "password", autocomplete: "current-password" }], "提交注销申请", async (values) => { const result = await api("/api/data/deletion-requests", { method: "POST", body: { password: values.password, confirm: true } }); await switchView("data"); showToast(result.notice || "申请已提交，等待处理。"); }, "此操作会创建注销与删除申请，并不立即删除数据。你可以在处理前撤回。"), "button danger")), ...requests.map((request) => {
    const labels = { pending: "等待处理", cancelled: "已撤回", completed: "已完成", processing: "处理中", rejected: "未获批准" };
    return el("div", { class: "list-row" }, [el("div", {}, [el("h3", { text: labels[request.status] || request.status }), el("p", { text: `申请时间 ${dateText(request.requested_at)}${request.processed_at ? ` · 处理时间 ${dateText(request.processed_at)}` : ""}` })]), request.status === "pending" ? button("撤回", async () => { await api(`/api/data/deletion-requests/${encodeURIComponent(request.id)}/cancel`, { method: "POST", body: {} }); await switchView("data"); showToast("申请已撤回"); }) : el("span", { class: "tag", text: "申请记录" })]);
  })]));
  const deletion = data.account_deletion || {};
  const removeAccount = button("删除账号", () => openForm("删除账号和当前数据", [
    { name: "password", label: "当前密码", type: "password", autocomplete: "current-password" },
    { name: "confirmation", label: "输入“删除我的账号”确认", maxLength: 20 },
  ], "确认删除", async (values) => {
    if (values.confirmation !== "删除我的账号") throw new Error("请完整输入确认文字。");
    const result = await api("/api/data/delete-account", { method: "POST", body: { password: values.password, confirmation: values.confirmation, acknowledge_backup: true } });
    composerDrafts.clearStorage(state.user.id);
    afterDialog = () => {
      showAuth(); setAuthMode("login");
      openForm("当前账号已注销", [], "知道了", async () => {}, `当前数据库中的账号及关联记录已删除。历史备份仍需人工处理，导出文件及外部服务的数据不在本次删除范围内。处理编号：${result.receipt}`);
    };
  }, "注销后，当前数据库中的账号及其全部关联数据都会删除，无法撤销。会保留不含账号内容的核对记录。历史备份、已导出文件及外部模型已收到的数据不会自动删除；恢复旧备份前需处理已注销账号。建议先导出需要保留的数据。"), "button danger");
  removeAccount.disabled = deletion.available === false;
  nodes.push(el("section", { class: "card card-danger" }, [row("立即注销并删除当前数据", deletion.available === false ? "当前是最后一名管理员，请先设置另一名管理员。" : "删除当前数据库中的账号及关联记录；历史备份仍需人工处理。", removeAccount)]));
  nodes.push(notice(deletion.backup_notice || "历史备份、已导出文件和外部服务的数据不会自动删除。"));
  return nodes;
}

function showRecoveryCodes(codes) {
  state.dialogHandler = null; $("#dialog-title").textContent = "保存你的恢复码"; $("#dialog-error").hidden = true;
  $("#dialog-fields").replaceChildren(notice("每个恢复码仅可使用一次。请复制并保存在安全的地方，关闭后不会再次显示。"), el("div", { class: "recovery-codes" }, codes.map((code) => el("code", { text: code }))));
  $("#dialog-submit").textContent = "我已保存"; $("#form-dialog").showModal();
}

function rotateRecoveryCodes() {
  openForm("更换恢复码", [
    { name: "password", label: "当前密码", type: "password", autocomplete: "current-password" },
    { name: "code", label: "验证器中的 6 位验证码", autocomplete: "one-time-code", maxLength: 6 },
  ], "生成新的恢复码", async (values) => {
    const data = await api("/api/auth/mfa/recovery/rotate", { method: "POST", body: values });
    afterDialog = () => showRecoveryCodes(data.recovery_codes || []);
  }, "更换后旧恢复码立即失效；新恢复码只显示一次，请妥善保存。请使用验证器验证码。");
}

function startMfaSetup() {
  openForm("设置验证器", [{ name: "password", label: "输入当前密码", type: "password", autocomplete: "current-password" }], "获取设置密钥", async (values) => {
    const data = await api("/api/auth/mfa/setup", { method: "POST", body: values });
    afterDialog = () => {
      openForm("连接验证器", [{ name: "code", label: "验证器中的 6 位验证码", autocomplete: "one-time-code", maxLength: 8 }], "确认开启", async (codes) => {
        const result = await api("/api/auth/mfa/enable", { method: "POST", body: codes });
        state.auth.mfa = { ...state.auth.mfa, enabled: true, required: false, verified: true, setup_required: false };
        afterDialog = () => {
          showRecoveryCodes(result.recovery_codes || []);
          busy(null, async () => { await switchView("security"); if (!isMfaBlocked()) await refreshWorkspace(); });
        };
      }, "在你使用的身份验证器中手动添加账号，输入下方设置密钥，再填写生成的验证码。");
      $("#dialog-fields").prepend(el("p", { class: "mono-box", text: data.secret }));
    };
  });
}

function verifyMfa() {
  openForm("完成安全验证", [{ name: "code", label: "验证器验证码或恢复码", autocomplete: "one-time-code", maxLength: 32 }], "验证", async (values) => {
    const auth = await api("/api/auth/mfa/verify", { method: "POST", body: values }); await useAuth(auth); showToast("验证通过");
  });
}

function changePassword() {
  openForm("修改登录密码", [
    { name: "current_password", label: "当前密码", type: "password", autocomplete: "current-password", maxLength: 1024 },
    { name: "new_password", label: "新密码（至少 12 位，不能全是数字）", type: "password", autocomplete: "new-password", maxLength: 1024 },
    { name: "confirm_password", label: "再输入一次新密码", type: "password", autocomplete: "new-password", maxLength: 1024 },
  ], "保存新密码", async (values) => {
    const problem = newPasswordProblem(values.new_password);
    if (problem) throw new Error(problem);
    if (values.new_password !== values.confirm_password) throw new Error("两次新密码不一致。");
    const result = await api("/api/auth/password/change", { method: "POST", body: values });
    afterDialog = () => { void switchView("security"); showToast(result.message || "密码已更新"); };
  }, "修改后，其他设备需要重新登录。");
}

function formatDeviceLabel(device) {
  const raw = String(device || "").trim();
  if (!raw) return "浏览器会话";
  if (!raw.startsWith("Mozilla/")) return raw;
  const browser = /Edg\//.test(raw) ? "Edge" : /OPR\/|Opera/.test(raw) ? "Opera" : /Firefox\//.test(raw) ? "Firefox" : /Chrome\//.test(raw) ? "Chrome" : /Safari\//.test(raw) ? "Safari" : "浏览器";
  const os = /Windows/.test(raw) ? "Windows" : /iPhone|iPad|iOS/.test(raw) ? "iOS" : /Android/.test(raw) ? "Android" : /Mac OS X|Macintosh/.test(raw) ? "macOS" : /Linux/.test(raw) ? "Linux" : "";
  return os ? `${browser} · ${os}` : browser;
}

async function securityPage() {
  const auth = await api("/api/auth/me"); state.auth = auth;
  const mfa = auth.mfa || {};
  const nodes = [heading("账号安全", "管理验证方式、登录设备与安全记录。"), el("section", { class: "card" }, [row("当前账号", `${auth.user?.email || ""}${auth.user?.role === "admin" ? " · 管理员" : ""}`, el("span", { class: "tag", text: "邮箱与密码" })), row("多因素认证", mfa.enabled ? "已开启验证器保护，登录时需额外验证。" : auth.user?.role === "admin" ? "管理员必须开启多因素认证后才能继续使用。" : "可使用验证器为账号增加一道保护。", mfa.enabled ? (isMfaBlocked() ? button("完成验证", verifyMfa, "button primary") : el("span", { class: "tag tag-ok", text: "已开启" })) : button("设置验证器", startMfaSetup, "button primary"))])];
  if (isMfaBlocked()) { nodes.push(notice("请先完成多因素认证设置或验证，之后即可使用圆桌并管理设备。")); return nodes; }
  nodes.push(el("section", { class: "card" }, [row("登录密码", "建议使用至少 12 位的独立密码。", button("修改密码", changePassword))]));
  if (mfa.enabled) nodes.push(el("section", { class: "card" }, [row("恢复码", "验证器不可用时可使用，每个恢复码只能使用一次。", button("更换恢复码", rotateRecoveryCodes))]));
  const results = await Promise.allSettled([api("/api/auth/sessions"), api("/api/auth/security-events")]);
  nodes.push(el("h2", { class: "section-title", text: "登录设备" }));
  if (results[0].status === "fulfilled") {
    const sessions = results[0].value.sessions || [];
    nodes.push(sessions.length ? el("section", { class: "card" }, sessions.map((session) => el("div", { class: "list-row" }, [el("div", {}, [el("h3", { text: formatDeviceLabel(session.device), title: session.device || "" }), el("p", { text: `${session.ip_address || ""} · 最近活动 ${dateText(session.last_seen_at || session.created_at)}` })]), session.current ? el("span", { class: "tag tag-ok", text: "当前设备" }) : session.active === false ? el("span", { class: "tag", text: "已失效" }) : button("退出此设备", async () => { await api(`/api/auth/sessions/${encodeURIComponent(session.id)}/revoke`, { method: "POST", body: {} }); await switchView("security"); showToast("该设备已退出"); })]))) : empty("暂无其他设备", "设备登录后会在这里显示。", "⊙"));
  } else nodes.push(notice(results[0].reason.message, true));
  nodes.push(el("h2", { class: "section-title", text: "近期安全记录" }));
  if (results[1].status === "fulfilled") {
    const events = results[1].value.events || [];
    nodes.push(events.length ? el("section", { class: "card" }, events.slice(0, 15).map((event) => el("div", { class: "list-row" }, [el("div", {}, [el("h3", { text: event.message || event.kind }), el("p", { text: dateText(event.created_at) })])]))) : empty("暂无安全记录", "登录与账号安全操作会记录在这里。", "⊙"));
  } else nodes.push(notice(results[1].reason.message, true));
  nodes.push(el("h2", { class: "section-title", text: "待交付保护" }), notice("邮件通知与邮箱账号恢复需接入并验证邮件服务。当前不能将安全记录视作已完成异常登录提醒。"));
  return nodes;
}

function reviewBlocked(saved, allowSetup = false) {
  const task = currentTask();
  if (state.activeSave || state.activeReply || sourcesUI?.getState().busy ||
      (state.conversation && pendingSubmission(state.conversation.id))) return "请先等当前提交完成，再发起审查。";
  if (!saved && ["draft", "waiting", "running", "paused"].includes(task?.status)) return "请先结束当前任务，或在新对话粘贴回答。";
  if (saved && window.RoundtableReview.pending(state.messages, task)?.id !== saved.id) return "问题已变化，请刷新对话。";
  if (state.conversation?.acceptance_cases?.length) return "这里已设置程序验收用例。请在新对话粘贴回答。";
  if (needsModelSetup("review")) return allowSetup ? "" : "独立审查需要至少两个可用模型。请先在模型设置里完成配置。";
  if (!selectedTeamReady("text")) return "请先在左上角选择模型。";
  if (!allowSetup && activeHourlyBudget()?.remaining === 0) return "额度恢复后即可审查。";
  return "";
}

async function submitAnswerReview({content, target, models, saved, valid, close, questionOnly}) {
  let question = saved;
  if (!question) {
    const operation = {authVersion: state.authVersion}, id = state.conversation?.id;
    const project = id ? null : $("#composer-project").value || null;
    const context = state.conversation;
    state.activeSave = operation; state.conversationRevision++; renderModelControls();
    try {
      const receipt = await messageSaveReceipt(state.user.id, "review-" + (id || "new"), project, JSON.stringify([content, target]));
      if (!valid()) throw new Error("对话或模型已变化。请重新打开审查。");
      const path = id ? "/api/conversations/" + encodeURIComponent(id) : "/api/conversations";
      const result = await api(path, {method:"POST", body:{content, client_message_id:receipt.id,
        review_target:target, pause_memory:true, ...(id ? {review_context:context.updated_at} : {project_id:project})}});
      if (!valid()) throw new Error("审查问题已保存，未开始调用模型。请刷新后核对。");
      receipt.clear();
      composerDrafts.remember();
      state.conversation = result.conversation;
      rememberConversation();
      if (!id) composerDrafts.restore();
      question = result.message;
      if (!state.messages.some(item => item.id === question.id)) state.messages.push(question);
      state.tasks = [result.task, ...state.tasks.filter(task => task.id !== result.task.id)];
      delete state.replyFeedback[state.conversation.id];
      state.followLatest = true;
      close();
      renderChat();
      void refreshWorkspace().catch(() => {});
      if (context && (result.conversation.sources_revision !== context.sources_revision ||
          result.conversation.acceptance_revision !== context.acceptance_revision)) {
        showToast("审查问题已保存。材料或验收设置已更改，确认后再开始。", true);
        return;
      }
    } finally {
      if (state.activeSave === operation) state.activeSave = null;
      if (operation.authVersion === state.authVersion) renderModelControls();
    }
  } else close();
  if (window.RoundtableReview.pending(state.messages, currentTask())?.id !== question.id) return;
  setDeliveryMode("text");
  await requestReply(false, null, {identity:modelIdentity(), mode:"deep", audience:"team",
    reviewMessageId:question.id, reviewModels:models, ...(questionOnly ? {questionOnly:true} : {})});
}

const answerReviews = window.RoundtableReview.create({
  $, state, el, currentTask, avatar:teamChatAvatar, providerName, selectedMembers,
  switchView, refreshCapabilities,
  deliveryLimit, activeHourlyBudget, blocked:reviewBlocked, submit:submitAnswerReview, showToast,
  closeMenus() {
    closeAiConsent();
    $("#composer-options").open = false;
    $("#team-picker").open = false;
    modePicker.close();
  },
});

const journal = window.RoundtableJournal.create({
  $, state, el, button, api, heading, empty, openForm, showToast, dateText, switchView, openConversation,
  cancelScroll:cancelAutomaticChatScroll, review:(target, focus) => answerReviews.open(target, null, focus),
});

const modePicker = window.RoundtablePicker.create({
  el, panel: $("#mode-menu"), avatar: teamChatAvatar, models: $(".team-popover"),
  editor: $("#message-input"), onModelsClose: clearPickerFeedback,
});

const modelSettingsUI = window.RoundtableModelSettings?.create({
  avatar: teamChatAvatar,
  api, el, button, heading, row, notice, showToast, refreshCapabilities, switchView,
});

async function modelsPage() {
  if (!modelSettingsUI) return [heading("模型与密钥", ""), notice("页面组件未能加载，请刷新页面后重试。", true)];
  const back = answerReviews.returnAction();
  if (!back) return modelSettingsUI.renderPage();
  try {
    return [back, ...await modelSettingsUI.renderPage()];
  } catch (error) {
    return [back, notice(error.message, true), button("重新加载", () => switchView("models"))];
  }
}

function hideVisiblePasswords() {
  document.querySelectorAll('.password-control input[type="text"]').forEach(input => showPassword(input, false));
}
document.querySelectorAll(".password-control input").forEach(input => {
  const toggle = $("#password-eye").content.firstElementChild.cloneNode(true);
  toggle.id = input.id + "-toggle";
  toggle.setAttribute("aria-controls", input.id);
  input.parentElement.append(toggle);
  input.autocapitalize = "none";
  input.spellcheck = false;
  input.setAttribute("autocorrect", "off");
  showPassword(input, false);
  toggle.addEventListener("pointerdown", event => {
    if (document.activeElement === input) event.preventDefault();
  });
  toggle.addEventListener("click", () => {
    const start = input.selectionStart, end = input.selectionEnd;
    showPassword(input, input.type === "password");
    if (start !== null) input.setSelectionRange(start, end);
  });
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) hideVisiblePasswords();
  refreshActiveProgress();
});
window.addEventListener("online", refreshActiveProgress);
window.addEventListener("offline", refreshActiveProgress);
window.addEventListener("pageshow", event => { if (event.persisted) refreshActiveProgress(); });
$("#tab-login").addEventListener("click", () => setAuthMode("login"));
$("#tab-register").addEventListener("click", () => setAuthMode("register"));
window.addEventListener("hashchange", () => {
  if (captureRecoveryLink()) { showAuth(); setAuthMode("reset"); $("#recovery-password").focus(); }
});
$("#auth-forgot").addEventListener("click", () => { $("#recovery-email").value = $("#auth-email").value.trim(); setAuthMode("recover"); $("#recovery-email").focus(); });
$("#auth-back").addEventListener("click", async () => {
  state.resetLink = null; $("#recovery-password").value = ""; $("#recovery-password-confirm").value = "";
  setAuthMode("login");
  try { const auth = await api("/api/auth/me"); if (auth.authenticated) await useAuth(auth); } catch { /* Login remains available. */ }
});
$("#recovery-request-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const submit = $("#recovery-request-submit"); if (submit.disabled) return;
  submit.disabled = true; $("#recovery-request-error").hidden = true;
  try {
    const result = await api("/api/auth/password-reset/request", { method: "POST", body: { email: $("#recovery-email").value.trim() } });
    $("#auth-info").textContent = result.message; $("#auth-info").hidden = false;
  } catch (error) { $("#recovery-request-error").textContent = error.message || "连接失败，请重试。"; $("#recovery-request-error").hidden = false; }
  finally { submit.disabled = false; }
});
$("#recovery-confirm-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const submit = $("#recovery-confirm-submit"); if (submit.disabled) return;
  hideVisiblePasswords();
  submit.disabled = true; $("#recovery-confirm-error").hidden = true;
  try {
    const password = $("#recovery-password").value;
    const problem = newPasswordProblem(password);
    if (problem) throw new Error(problem);
    if (!state.resetLink?.uid || !state.resetLink?.token) throw new Error("恢复链接无效，请重新申请。 ");
    if (password !== $("#recovery-password-confirm").value) throw new Error("两次新密码不一致。");
    await api("/api/auth/password-reset/confirm", { method: "POST", body: { ...state.resetLink, password } });
    state.resetLink = null; $("#recovery-password").value = ""; $("#recovery-password-confirm").value = "";
    setAuthMode("login"); $("#auth-info").textContent = "密码已更新，请重新登录。已启用的验证器仍然有效。"; $("#auth-info").hidden = false;
  } catch (error) { $("#recovery-confirm-error").textContent = error.message || "连接失败，请重试。"; $("#recovery-confirm-error").hidden = false; }
  finally { submit.disabled = false; }
});
$("#auth-password").addEventListener("input", () => {
  if (state.mode !== "register") return;
  $("#auth-error").hidden = true;
  refreshPasswordHint();
  refreshPasswordMatch();
});
$("#auth-password-confirm").addEventListener("input", () => {
  $("#auth-error").hidden = true;
  refreshPasswordMatch();
});
$("#auth-password-confirm").addEventListener("blur", () => {
  if ($("#auth-password-confirm").value) refreshPasswordMatch(true);
});
$("#auth-password-confirm").addEventListener("invalid", () => refreshPasswordMatch(true));
$("#auth-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const submit = $("#auth-submit"); if (submit.disabled) return;
  if (state.mode === "register" && refreshPasswordHint(true)) {
    $("#auth-password").focus();
    return;
  }
  if (state.mode === "register" && refreshPasswordMatch(true)) {
    $("#auth-password-confirm").focus();
    return;
  }
  hideVisiblePasswords();
  submit.disabled = true; $("#auth-error").hidden = true;
  try {
    const payload = { email: $("#auth-email").value.trim(), password: $("#auth-password").value };
    if (state.mode === "register") {
      payload.display_name = $("#auth-name").value.trim();
      if (state.registrationMode === "invite" && $("#auth-invite")) payload.invite_code = $("#auth-invite").value.trim();
    }
    if (!$("#auth-code-field").hidden && $("#auth-code").value.trim()) payload.code = $("#auth-code").value.trim();
    const data = await api(`/api/auth/${state.mode}`, { method: "POST", body: payload });
    if (data.mfa?.enabled && data.mfa?.required && !data.mfa?.verified) {
      $("#guest-back").hidden = true;
      state.auth = data; state.user = data.user; $("#auth-code-field").hidden = false; $("#auth-submit").textContent = "验证并登录";
      $("#auth-error").textContent = "请输入验证器验证码，也可以使用恢复码。"; $("#auth-error").hidden = false;
      if (payload.code) { const verified = await api("/api/auth/mfa/verify", { method: "POST", body: { code: payload.code } }); await useAuth(verified); }
      else $("#auth-code").focus();
    } else await useAuth(data);
  } catch (error) { $("#auth-error").textContent = error.message || "连接失败，请重试。"; $("#auth-error").hidden = false; }
  finally { submit.disabled = false; }
});

document.querySelectorAll(".nav-item").forEach((node) => node.addEventListener("click", () => switchView(node.dataset.view)));
$("#new-conversation").addEventListener("click", newConversation);
$("#new-project").addEventListener("click", createProject);
$("#return-chat").addEventListener("click", () => switchView("roundtable"));
$("#scope-toggle").addEventListener("click", () => {
  const scope = $("#round-sources-only");
  if (scope.disabled) return;
  scope.click();
  showToast(scope.checked ? "本轮已暂停联网与记忆" :
    state.pauseMemory ? "已恢复按需检索，本轮记忆仍暂停" : "已恢复按需检索，记忆遵循个人设置", false, true);
});
$("#stop-round").addEventListener("click", () => {
  const stop = $("#pause-task");
  if (!stop.hidden && currentTask()?.status === "running") stop.click();
});
$("#mobile-new").addEventListener("click", newConversation);
$("#team-picker").addEventListener("keydown", event => {
  const buttons = [...$("#team-picker").querySelectorAll("input:enabled, button:enabled")];
  const i = buttons.indexOf(document.activeElement);
  if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
  const next = {ArrowDown: i + 1, ArrowUp: i < 0 ? buttons.length - 1 : i - 1,
    Home: 0, End: buttons.length - 1}[event.key];
  if (typeof next !== "number" || !buttons.length) return;
  event.preventDefault();
  $("#team-picker").open = true;
  buttons[(next + buttons.length) % buttons.length].focus();
});
$("#team-manage").addEventListener("click", () => switchView("models"));
$("#choose-team").addEventListener("click", () => openTeamPicker());
$("#team-picker").addEventListener("toggle", event => {
  // A delayed toggle must not clear a notice that has moved into the composer.
  if (!event.currentTarget.open && event.currentTarget.contains($("#participant-alert"))) clearPickerFeedback();
});
function openTeamPicker(provider, fromDraft = false) {
  modePicker.close();
  $("#composer-options").open = false;
  const preferred = showMissingModel(provider);
  if (fromDraft && modePicker.openForDraft($("#discussion-mode"), preferred)) return;
  $("#team-picker").open = true;
  $("#team-picker .team-popover").scrollTop = 0;
  $("#team-picker > summary").focus();
}
$("#menu-toggle").addEventListener("click", () => {
  beginSidebarMotion();
  if (!window.matchMedia("(max-width:760px)").matches) {
    const collapsed = document.body.classList.toggle("sidebar-collapsed");
    try { localStorage.setItem(`roundtable:sidebar:${state.user.id}`, collapsed ? "collapsed" : "expanded"); } catch {}
    syncSidebarFocus();
    return;
  }
  if ($("#sidebar").classList.contains("open")) { closeSidebar(); return; }
  $("#sidebar").classList.add("open"); $("#sidebar-shade").hidden = false; document.body.classList.add("nav-open"); syncSidebarFocus(); $("#new-conversation").focus();
});
$("#sidebar-shade").addEventListener("click", () => { closeSidebar(); $("#menu-toggle").focus(); });
window.addEventListener("resize", endSidebarMotion);
window.matchMedia("(max-width:760px)").addEventListener("change", () => { closeSidebar(); resizeComposer(); });
window.matchMedia("(max-width:360px)").addEventListener("change", () => {
  if (state.user) { renderModelControls(); resizeComposer(); }
});
function placeComposerSettings() {
  if (!$("#composer-options").open || $("#roundtable-view").hidden) return;
  const anchor = $("#composer-options > summary").getBoundingClientRect();
  const composer = $("#composer").getBoundingClientRect();
  const top = $(".topbar").getBoundingClientRect().bottom;
  const panel = $(".composer-settings");
  // Anchor to the tools button even when a long draft fills the composer.
  const above = anchor.top - top - 16;
  const viewport = window.visualViewport;
  const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight;
  const below = bottom - anchor.bottom - 16;
  const openUp = above >= below;
  panel.style.width = Math.min(360, composer.width) + "px";
  panel.style.right = Math.max(8, window.innerWidth - composer.right) + "px";
  panel.style.maxHeight = Math.max(0, Math.min(520, Math.max(above, below))) + "px";
  panel.style.top = openUp ? "auto" : anchor.bottom + 8 + "px";
  panel.style.bottom = openUp ? window.innerHeight - anchor.top + 8 + "px" : "auto";
}
$("#composer-options").addEventListener("toggle", placeComposerSettings);
window.addEventListener("resize", placeComposerSettings);
$("#roundtable-view").addEventListener("scroll", placeComposerSettings, {passive: true});
let composerWidth, modeWidth, composerFrame = null;
const composerObserver = new ResizeObserver(() => {
  // Changing the input height also resizes the composer. Do the layout
  // outside the observer and combine notifications from the same frame.
  if (composerFrame !== null) return;
  composerFrame = requestAnimationFrame(() => {
    composerFrame = null;
    const width = $("#composer").clientWidth;
    const button = $("#discussion-mode").offsetWidth;
    if (width !== composerWidth || button !== modeWidth) {
      composerWidth = width;
      modeWidth = button;
      resizeComposer();
    }
    placeComposerSettings();
    modePicker.place();
  });
});
composerObserver.observe($("#composer"));
// Auto and High leave different amounts of room for a one-line draft.
composerObserver.observe($("#discussion-mode"));

// Some mobile keyboards only reduce the visual viewport. Keep the text and
// its submit button together in the visible area. Never fight pinch zoom.
if (window.visualViewport) {
  const viewport = window.visualViewport;
  const root = document.documentElement;
  let frame;
  const fitKeyboard = () => {
    frame = null;
    const writing = document.activeElement?.matches("textarea, input, [contenteditable=true]");
    const height = Math.round(viewport.height);
    const active = (writing || root.hasAttribute("data-keyboard")) && height > 0 &&
      Math.abs(viewport.scale - 1) < 0.02 && innerHeight - height > 100;
    if (active) {
      root.dataset.keyboard = height <= 390 ? "short" : "open";
      root.style.setProperty("--visible-top", Math.round(viewport.offsetTop) + "px");
      root.style.setProperty("--visible-height", height + "px");
    } else if (root.hasAttribute("data-keyboard")) {
      root.removeAttribute("data-keyboard");
      root.style.removeProperty("--visible-top");
      root.style.removeProperty("--visible-height");
    } else return;
    if (state.messages.length && state.followLatest && !state.answerScrollTarget) {
      const scroller = $("#chat-scroll");
      scroller.scrollTop = scroller.scrollHeight;
    }
    placeComposerSettings();
    modePicker.place();
  };
  const scheduleFit = () => { if (!frame) frame = requestAnimationFrame(fitKeyboard); };
  for (const event of ["resize", "scroll"]) viewport.addEventListener(event, scheduleFit, {passive:true});
  document.addEventListener("focusin", scheduleFit);
  window.addEventListener("resize", scheduleFit);
}
$("#open-model-settings")?.addEventListener("click", () => {
  if ($("#composer-options")) $("#composer-options").open = false;
  void switchView("models");
});
$("#conversation-search").addEventListener("input", updateChatSearch);
$("#conversation-search").addEventListener("compositionend", updateChatSearch);
$("#chat-search-dialog").addEventListener("keydown", event => {
  if (event.isComposing || event.keyCode === 229 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if (event.key === "Escape") {
    // Explicitly close on the first Escape, even when the query is nonempty.
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.close();
    return;
  }
  const input = $("#conversation-search");
  const results = [...$("#search-results").querySelectorAll(".conversation-item")];
  if (!results.length) return;
  if (event.key === "Enter" && event.target === input && input.value.trim()) {
    event.preventDefault();
    results[0].click();
  } else if (["ArrowUp", "ArrowDown"].includes(event.key)) {
    event.preventDefault();
    const index = results.indexOf(event.target) + (event.key === "ArrowDown" ? 1 : -1);
    (index < 0 ? input : results[Math.min(index, results.length - 1)]).focus();
  }
});
$("#chat-search-dialog").addEventListener("click", event => {
  if (event.target !== event.currentTarget) return;
  const {left, right, top, bottom} = event.currentTarget.getBoundingClientRect();
  if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) event.currentTarget.close();
});
$("#search-open").addEventListener("click", openChatSearch);
$("#search-clear").addEventListener("click", () => {
  const input = $("#conversation-search");
  input.value = "";
  updateChatSearch();
  input.focus();
});
$("#search-close").addEventListener("click", () => $("#chat-search-dialog").close());
$("#chat-search-dialog").addEventListener("close", () => {
  if ($("#chat-search-dialog").open) return;
  clearTimeout(searchTimer); searchController?.abort(); searchVersion++;
  $("#conversation-search").value = "";
  $("#search-status").textContent = "";
  $("#search-results").replaceChildren();
});
$("#sidebar-toggle").addEventListener("click", () => {
  $("#menu-toggle").click();
  if (window.matchMedia("(max-width:760px)").matches) $("#menu-toggle").focus();
});
document.addEventListener("keydown", event => {
  if (!(event.ctrlKey || event.metaKey) || event.altKey || event.isComposing || event.repeat || !state.user || document.querySelector("dialog[open]")) return;
  const key = event.key.toLowerCase();
  if (!event.shiftKey && key === "k") { event.preventDefault(); openChatSearch(); }
  if (event.shiftKey && key === "o") { event.preventDefault(); newConversation(); }
  if (event.shiftKey && key === "s") { event.preventDefault(); $("#menu-toggle").click(); }
});
$("#composer-project").addEventListener("change", () => { composerDrafts.remember(); renderModelControls(); });
$("#discussion-mode").addEventListener("change", event => {
  state.discussionMode = event.target.value;
  rememberRoundOptions();
  state.aiConsentFor = null; closeAiConsent(); renderModelControls();
});
$("#round-sources-only").addEventListener("change", event => {
  state.roundSourcesOnly = event.target.checked;
  rememberRoundOptions();
  state.aiConsentFor = null; closeAiConsent(); renderModelControls();
});
$("#pause-memory").addEventListener("change", event => {
  state.pauseMemory = event.target.checked;
  rememberRoundOptions();
  state.aiConsentFor = null; closeAiConsent(); renderModelControls();
});
$("#draft-use-local").addEventListener("click", () => composerDrafts.resolveConflict(true));
$("#draft-use-saved").addEventListener("click", () => composerDrafts.resolveConflict(false));
$("#logout").addEventListener("click", () => busy($("#logout"), async () => {
  composerDrafts.remember(); await composerDrafts.flushAll();
  await api("/api/auth/logout", { method: "POST", body: {} });
  try { sessionStorage.removeItem(`roundtable:conversation:${state.user.id}`); } catch {}
  showAuth(); setAuthMode("login"); guestHome?.show();
}));
$("#acceptance-open").addEventListener("click", () => { void openAcceptanceEditor(); });
$("#acceptance-close").addEventListener("click", closeAcceptanceEditor);
$("#acceptance-cancel").addEventListener("click", closeAcceptanceEditor);
$("#acceptance-dialog").addEventListener("cancel", (event) => { event.preventDefault(); if (!state.acceptanceEditor?.saving) closeAcceptanceEditor(); });
$("#acceptance-add").addEventListener("click", () => {
  const editor = state.acceptanceEditor;
  if (!editor || !acceptanceEditorCurrent(editor) || !editor.loaded || editor.loading || editor.saving || editor.cases.length >= 5 || currentTask()?.status === "running") return;
  editor.cases.push({ stdin: "", expected_stdout: "" }); renderAcceptanceEditor(editor);
  $("#acceptance-cases").querySelector("fieldset:last-child textarea")?.focus();
});
$("#acceptance-reload").addEventListener("click", () => { if (state.acceptanceEditor) void loadAcceptanceEditor(state.acceptanceEditor); });
$("#acceptance-form").addEventListener("submit", saveAcceptanceEditor);
function promptAIConsent(action, format = null, chooseFormat = false, repeatButton = null) {
  if (!chatAvailable() || state.activeSave || state.activeReply || sourcesUI?.getState().busy) return;
  state.pendingConsent = modelIdentity();
  state.consentAction = action;
  state.consentDraft = {conversationId: state.conversation?.id, version: state.viewVersion,
    text: action === "send" ? composerText() : null, taskId: currentTask()?.id,
    taskRevision: currentTask()?.updated_at, format, chooseFormat, repeatButton};
  $("#consent-current").checked = false;
  $("#consent-window").value = "all";
  const goal = state.consentDraft.text ?? currentTask()?.goal ?? "";
  // A small keyboard viewport hides the editor, and the message above a
  // saved task may not be its question. Preview the exact text under review.
  $("#consent-question").open = false;
  $("#consent-question-text").textContent = goal;
  const quoted = window.RoundtableDelivery.answerQuote(goal.trim());
  state.consentDraft.hasQuote = Boolean(quoted);
  if (quoted && $("#composer-quote details")) $("#composer-quote details").open = false;
  $("#consent-question-label").textContent = quoted ? "问题和引用" : "本次问题";
  const excerpt = Array.from((quoted?.question ?? goal).trim().replace(/\s+/g, " "));
  $("#consent-excerpt").textContent = excerpt.slice(0, 96).join("") + (excerpt.length > 96 ? "…" : "");
  const limits = window.RoundtableDelivery.scopeLimits(goal, $("#message-input").dataset);
  state.consentDraft.limits = limits;
  state.consentDraft.recent = limits.noHistory ? [] : window.RoundtableText.recentMessages(state.messages, state.consentDraft.text);
  const chooseAudience = state.deliveryMode === "text" && !chooseFormat;
  // Reopening or editing invalidates consent. Keep only the narrower scope
  // in the next review, never the old permission or additional history IDs.
  const editing = state.editingScope;
  if (action === "send") state.editingScope = null;
  if (editing && action === "send" && chooseAudience && editing.version === state.viewVersion &&
      editing.conversation === state.conversation?.id &&
      (editing.sameText === undefined || editing.sameText === goal)) {
    const recent = state.consentDraft.recent;
    const keepRecent = recent.length && recent.every(id => editing.recent?.includes(id));
    $("#consent-current").checked = !keepRecent;
    $("#consent-window").value = keepRecent ? "recent" : "current";
  }
  $("#consent-audience-label").hidden = !chooseAudience;
  if (chooseAudience) {
    const select = $("#consent-audience");
    const members = selectedMembers();
    const preference = repeatButton ? "auto" : effectiveDiscussionMode(members.length);
    const previous = limits.noHistory ? null : currentTask()?.runs?.[0];
    const scheduleHint = action === "send" && !state.conversation?.included_sources_count && previous &&
      !state.messageEdit && !repeatButton && !quoted && window.RoundtableCharts?.scheduleHint?.(
        goal, previous, state.messages.findLast(m=>!m.superseded_by)?.id,
        () => ({messages:state.messages, runs:allTeamRuns()}));
    const scheduleLookup = Boolean(scheduleHint);
    if (scheduleLookup) state.consentDraft.scheduleHint = scheduleHint;
    const sameMember = preference === "auto" && window.RoundtableDelivery.continuingMember(goal, members, previous, scheduleLookup);
    const recommendation = window.RoundtableDelivery.discussionChoice(goal, preference, {
      materials: Boolean(state.conversation?.included_sources_count),
      followup: !limits.noHistory && Boolean(currentTask()?.runs?.length || state.conversation?.sources_count),
      directFollowup: Boolean(sameMember),
      scheduleLookup,
    });
    const named = members.filter(person => person.provider === recommendation.provider);
    const direct = ["address", "quick"].includes(recommendation.mode) && recommendation.address;
    if (direct && !named.length) {
      closeAiConsent();
      openTeamPicker(recommendation.provider, action === "send");
      return;
    }
    const one = members.length === 1;
    const ambiguous = direct && named.length > 1;
    const quick = one || recommendation.mode === "quick" || direct;
    state.consentDraft.addressed = recommendation.address ? recommendation.provider : null;
    state.consentDraft.options = window.RoundtablePicker.audience(members, deliveryLimit(),
      ambiguous ? recommendation.provider : null, providerName);
    if (ambiguous) {
      state.consentDraft.matchCount = named.length;
      select.value = "";
    } else {
      const suggestMember = preference === "auto" && !one && !direct && quick;
      const alternate = suggestMember && window.RoundtableDelivery.alternateMember(goal, members, previous,
        window.RoundtableDelivery.isSwitch(goal) ? priorSwitchProvider(previous) : "");
      const continuation = suggestMember && !alternate && sameMember;
      select.value = quick ? (named[0] || alternate?.member || continuation || members[0]).id : recommendation.mode === "deep" ? "deep" : "team";
      const reason = one || direct ? "" :
        alternate?.interrupted ? "上次连接中断，建议改问 " + providerName(alternate.member.provider) + "。" :
        continuation ? "延续上一轮的 " + providerName(continuation.provider) + "。" : recommendation.reason;
      const automatic = preference === "auto" && !direct && !one && !repeatButton;
      state.consentDraft.suggestion = {value:select.value, reason, automatic};
    }
  }
  renderConsentCost();
  $("#ai-consent-save").hidden = action !== "send";
  $("#ai-consent").hidden = false;
  $(".consent-details").scrollTop = 0;
  $("#composer-options").open = false;
  (chooseAudience ? $("#consent-audience") : $("#ai-consent-confirm")).focus();
}
function recipientNotice(addressed, selected) {
  if (!addressed || (selected.length === 1 && selected[0].provider === addressed)) return "";
  const labels = providerLabels(selected);
  const recipients = labels.join("、");
  if (!selected.some(member => member.provider === addressed)) {
    return `${providerName(addressed)} 未参与。本轮发给 ${recipients}。`;
  }
  if (labels.length < selected.length) return labels.join(" + ");
  return `${recipients} 都会收到本轮消息。`;
}
function renderConsentCost() {
  const draft = state.consentDraft;
  if (!draft) return;
  const {format, chooseFormat, limits: inputLimits} = draft;
  const select = $("#consent-audience");
  const choosing = state.deliveryMode === "text" && !chooseFormat;
  const member = choosing && selectedMembers().find(person => person.id === select.value);
  const mode = member ? "quick" : ({team:"roundtable", deep:"deep"})[select.value];
  const unresolved = choosing && !mode;
  const confirm = $("#ai-consent-confirm");
  const recipients = $("#consent-recipients");
  const usage = $("#consent-usage");
  const list = $("#consent-models"), scope = $("#consent-scope"), privacy = $("#consent-privacy");
  const targets = $("#consent-targets");
  targets.textContent = "";
  const limit = $("#consent-limit");
  const recommended = choosing && draft.suggestion?.value === select.value;
  $("#consent-title").textContent = recommended && draft.suggestion.automatic ? "Auto 推荐"
    : mode === "deep" ? "深度审查" : mode === "roundtable" ? "多方讨论" : "本轮回答";
  limit.hidden = unresolved || !choosing;
  limit.textContent = limit.hidden ? "" : member ? "调用 1 次" : "最多调用 " + deliveryLimit() + " 次";
  list.replaceChildren();
  list.hidden = scope.hidden = privacy.hidden = unresolved || chooseFormat;
  scope.textContent = privacy.textContent = "";
  const canScope = choosing && !unresolved && !inputLimits.noHistory && Boolean(state.conversation?.id);
  const long = canScope && window.RoundtableText.longHistory(state.messages, draft.text, member);
  const range = $("#consent-window");
  const offerRecent = canScope && member && draft.recent?.length;
  // Switching to a team must never silently expand a restricted selection.
  if (!offerRecent && range.value === "recent") {
    range.value = "current";
    $("#consent-current").checked = true;
  }
  $("#consent-window-label").hidden = !offerRecent;
  $("#consent-history").hidden = !canScope || Boolean(offerRecent);
  $("#consent-long").hidden = !long;
  if (offerRecent) $("#consent-recent-option").textContent = "最近 " + draft.recent.length/2 + " 组问答";
  const recentIds = offerRecent && range.value === "recent" ? draft.recent : null;
  const questionOnly = inputLimits.noHistory || canScope && $("#consent-current").checked;
  confirm.disabled = unresolved;
  if (choosing) modePicker.set(select, unresolved ? "选择型号" : "本轮回答", draft.options);
  if (unresolved) {
    draft.choice = null;
    recipients.textContent = `已选 ${draft.matchCount} 个 ${providerName(draft.addressed)} 型号。`;
    recipients.hidden = false;
    usage.hidden = true;
    usage.textContent = "";
    $("#ai-consent-text").textContent = "选 Low 只问一个型号。改选 High 或 Max 会发给所有已勾选的模型。";
    confirm.textContent = "请先选择";
    return;
  }
  draft.choice = !choosing ? null : {identity:state.pendingConsent, mode,
    ...(inputLimits.noSearch ? {noSearch:true} : {}), ...(inputLimits.noMemory ? {noMemory:true} : {}),
    audience:member ? "member" : "team", ...(member ? {memberId:member.id} : {}),
    ...(questionOnly ? {questionOnly:true} : recentIds ? {recentIds} : {})};
  const count = state.conversation?.included_sources_count || 0;
  const materials = count ? `和所选 ${count} 份材料的文字与出处` : "";
  const native = format?.native_goal ? format.native_formats : null;
  const dualFinal = new Set(selectedMembers().map(member => member.provider + "/" + member.model)).size >= 3;
  const cost = choosing ? "" : soloFiles() ? "单模型制作，只调用 1 次。圆桌会做文件检查，不含其他模型复核、自动返修或运行测试。" :
    (native ? (dualFinal ? "一位模型起草，另两位分别复核完整稿件。最多返修一次，圆桌排版并回读文件。" :
      "模型核对内容，圆桌排版并回读文件。") : state.deliveryMode === "files" ?
    "本轮将制作可下载的文件，支持 Markdown、纯文本、CSV、JSON、网页和源码。" : "") + `每轮最多调用 ${deliveryLimit()} 次。`;
  $("#consent-current-label").textContent = $("#consent-current-option").textContent =
    "仅带当前问题" + (draft.hasQuote ? "（含引用）" : "") + (count ? "和所选材料" : "");
  const keyNote = state.capabilities?.key_source === "personal" ? "使用个人 API 密钥，由服务商计费。" : "无需个人密钥。";
  const search = !choosing ? "" : member || questionOnly || state.roundSourcesOnly || inputLimits.noSearch ? "不联网检索。" : "按需自动检索公开关键词。";
  const memoryNote = questionOnly || recentIds || pauseRoundMemory() || inputLimits.noMemory ? "暂停读取和学习个人记忆。" : "按设置使用个人记忆。";
  const suggested = recommended && draft.suggestion.reason;
  const purpose = choosing && mode === "deep" ? "交叉核对后，检查可能共同忽略的前提和验证方法。" :
    choosing && mode === "roundtable" ? "先独立判断，再交叉核对依据。" : "";
  const withoutOriginal = questionOnly && (draft.repeatButton || window.RoundtableDelivery.isSwitch(draft.text));
  const original = withoutOriginal && switchDraft(member);
  const reason = draft.scheduleHint && member ? (questionOnly ? "模型看不到上一张时间表。" : draft.scheduleHint) :
    withoutOriginal ? (original ? "模型看不到原题。" : "模型看不到原题，请在上方补充。") :
    draft.repeatButton && recommended ? "上次由 " + providerName(currentTask()?.runs?.[0]?.decision?.direct_provider) + " 回答。" :
    suggested || purpose;
  $("#ai-consent-text").textContent = cost + reason;
  if (original) $("#ai-consent-text").append(button("填入原题", () => fillSwitchQuestion(draft, member, original), "consent-fill"));
  const selected = member ? [member] : selectedMembers();
  if (!chooseFormat) {
    // A single member's button already names its provider. With two
    // versions from the same provider the button shows the model ID instead.
    const namedProvider = member && selectedMembers().filter(m => m.provider === member.provider).length === 1;
    const models = selected.map(person => providerName(person.provider) + " · " + person.model);
    targets.textContent = "发给 " + models.join("、") + "。";
    list.replaceChildren(...models.map(name => el("li", {text: namedProvider ? "型号 " + member.model : name})));
    const firstQuestion = state.consentAction === "send" && !state.messages.length && !state.tasks.length;
    scope.textContent = questionOnly
      ? (inputLimits.noHistory ? "按你的要求，" : "") + "只发送当前问题" + materials + "。不带历史消息和待处理补充。" + (withoutOriginal || inputLimits.noHistory ? "" : "请写明仍适用的条件。")
      : recentIds ? "只发送当前问题、最近 " + recentIds.length/2 + " 组问答" + materials + "。不带更早消息和待处理补充。"
      : firstQuestion ? "将发送当前问题" + materials + "。"
      : (long && offerRecent ? "历史较长，可改选最近问答。" : "") + "将发送本次对话、成员回复" + (materials ? "、成果" + materials : "和成果") + "。";
    if (draft.hasQuote) scope.textContent += "会发送你引用的原文。";
    const retention = inputLimits.memoryRequest || state.pauseMemory ? "消息仍保存在当前对话。" : "";
    privacy.textContent = search + memoryNote + retention + keyNote;
  }
  // An explicit group mode or a change in the confirmation menu can override
  // a direct address. State the actual recipients before the user authorizes it.
  const notice = choosing ? recipientNotice(draft.addressed, selected) : "";
  recipients.textContent = notice;
  recipients.hidden = !notice;
  const modelsKey = models => JSON.stringify(models.map(model => JSON.stringify(model)).sort());
  const selectedKey = modelsKey(selected.map(person => [person.provider, person.model]));
  const history = state.capabilities?.recent_round_usage?.find(item =>
    item.workflow === (state.deliveryMode === "text" ? "decision_v1" : "adaptive") &&
    item.mode === (state.deliveryMode === "files" ? "files" : "text") && item.single === Boolean(member || soloFiles()) &&
    (member || (item.discussion_mode || "") === (choosing ? mode || "" : "")) &&
    modelsKey(item.models) === selectedKey);
  usage.hidden = chooseFormat || !history;
  if (history) {
    const seconds = history.seconds;
    const elapsed = seconds === 0 ? "不到 1 秒" : seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
    const tokenNote = Number.isInteger(history.total_tokens) && history.total_tokens > 0
      ? `，消耗约 ${history.total_tokens.toLocaleString("zh-CN")} tokens` : "";
    usage.textContent = `上次${member ? "单问该模型" : "同组同类任务"}调用 ${history.calls} 次，用时 ${elapsed}（含等待）${tokenNote}。`;
  } else {
    usage.textContent = "";
  }
  if (native) {
    const note = native.includes("XLSX") ? "Excel 按数据表导出，公式样式的输入保留为文字。" : "";
    const revision = format.previous_revision ? "沿用第 " + format.previous_revision + " 版的格式，另存新版本。" : "";
    const pages = format.required_slides ? "演示稿含封面共 " + format.required_slides + " 页，交付前会核对页数。" : "";
    const sourceState = count && sourcesUI?.getState();
    const included = sourceState?.revision === state.conversation?.sources_revision
      ? sourceState?.sources?.filter(source => source.included) : null;
    const selectedFiles = count && included?.length === count
      ? "将使用" + included.slice(0,2).map(source => "「" + source.name + "」").join("、") + (count > 2 ? "等 " + count + " 份材料。" : "。")
      : count ? "将使用所选 " + count + " 份材料。" : "";
    $("#ai-consent-text").textContent = revision + "将制作 " + native.join("、") + " 新文件。"
      + pages + selectedFiles + (count ? "根据材料文字重新排版，不覆盖原件。" : "") + note + cost;
  } else if (chooseFormat) {
    const mapping = format.format_description || `可按 ${format.replacement_formats.join("、")} 交付`;
    $("#ai-consent-text").textContent = `目前无法生成 ${format.requested_formats.join("、")} 文件。\n${mapping}。其余要求沿用原文。`;
  } else if (format) {
    $("#ai-consent-text").textContent = `已选择交付 ${format.replacement_formats.join("、")}，其余要求沿用原文。\n` + $("#ai-consent-text").textContent;
  }
  const sendTo = member ? providerName(member.provider) : selected.length + " 个模型";
  confirm.textContent = native ? "确认制作" : chooseFormat ? `改用 ${format.replacement_formats.join("、")}`
    : notice ? `发给 ${sendTo}` : withoutOriginal ? "仍要发送" : member ? "确认发送" : "确认并开始";
}
$("#consent-current").addEventListener("change", () => {
  $("#consent-window").value = $("#consent-current").checked ? "current" : "all";
  renderConsentCost();
});
$("#consent-window").addEventListener("change", () => {
  $("#consent-current").checked = $("#consent-window").value === "current";
  renderConsentCost();
});
$("#consent-audience").addEventListener("change", () => {
  renderConsentCost();
  $(".consent-details").scrollTop = 0;
});
function previousNativeFile(content) {
  if (state.deliveryMode !== "files" || allTeamRuns()[0]?.delivery_mode !== "files" ||
      window.RoundtableDelivery.requestedMode(content, false) === "files" ||
      window.RoundtableDelivery.requestedMode(content, true) !== "files" ||
      window.RoundtableDelivery.scopeLimits(content, $("#message-input").dataset).noHistory) return null;
  const latest = state.tasks.filter(task => !task.superseded_by)
    .flatMap(task => (task.artifacts || []).filter(item => item.kind === "bundle"))
    .sort((a, b) => b.revision - a.revision)[0];
  return latest?.exports?.length ? latest.id : null;
}
async function checkDeliveryFormat(action, content, previous) {
  const check = {version: state.viewVersion, account: state.authVersion, conversation: state.conversation?.id,
    task: currentTask()?.id, revision: currentTask()?.updated_at, model: modelIdentity()};
  state.deliveryFormatCheck = check;
  const current = () => state.deliveryFormatCheck === check && state.view === "roundtable" &&
    check.version === state.viewVersion && check.account === state.authVersion && check.conversation === state.conversation?.id &&
    check.task === currentTask()?.id && check.revision === currentTask()?.updated_at && check.model === modelIdentity() &&
    (action === "send" ? composerText().trim() : currentTask()?.goal) === content &&
    !state.activeSave && !state.activeReply && !sourcesUI?.getState().busy && chatAvailable();
  try {
    const result = await api("/api/delivery-format", {method: "POST", body: {content,
      ...(previous ? {previous_artifact:previous} : {})}});
    if (!current()) return false;
    if (!Array.isArray(result.requested_formats)) throw new Error("暂时无法确认可交付的文件格式，请重试。");
    if (!result.requested_formats.length) return true;
    const native = Boolean(result.native_goal && Array.isArray(result.native_formats) && result.native_formats.length);
    if (!native && (!result.replacement_formats?.length || !result.replacement_goal)) throw new Error("此文件格式暂不支持，请调整需求。");
    if (!selectedTeamReady("files")) {
      showToast(teamSetupHint("files"), true);
      return false;
    }
    setDeliveryMode("files");
    state.aiConsentFor = null;
    promptAIConsent(action, result, !native);
  } catch (error) {
    if (current()) showToast(error.message || "暂时无法确认可交付的文件格式，请重试。", true);
  } finally {
    if (state.deliveryFormatCheck === check) state.deliveryFormatCheck = null;
  }
  return false;
}
async function startSavedDelivery() {
  const run = currentTask()?.runs?.[0];
  const recovery = run?.decision?.recovery;
  const review = window.RoundtableReview.pending(state.messages, currentTask());
  if (review && !recovery) return answerReviews.open(review.review_target, review);
  if (recovery) {
    const availability = window.RoundtableDiscussion.recoveryAvailability(recovery);
    if (!availability.enabled) return;
    const id = state.conversation.id;
    if (state.activeSave || state.activeReply || sourcesUI?.getState().busy || pendingSubmission(id)) return;
    const info = window.RoundtableDiscussion.resumeInfo(run);
    const explanation = el("div", {class:"resume-confirm"}, [
      el("p", {text:info.reuse}),
      info.names.length ? el("p", {class:"resume-models", text:info.names.join(" · ")}) : null,
      el("p", {text:info.scope}),
      el("div", {class:"resume-cost"}, [
        document.createTextNode(availability.allowance),
        el("small", {text:info.variable + "后续模型调用可能计费。"}),
      ]),
    ]);
    openForm(info.action, [], "确认继续", async () => {
      const latest = currentTask()?.runs?.[0];
      if (id !== state.conversation?.id || latest?.id !== run.id ||
          latest?.decision?.recovery?.revision !== recovery.revision || state.activeSave ||
          state.activeReply || sourcesUI?.getState().busy || pendingSubmission(id)) {
        throw new Error("讨论状态已变化，请关闭并刷新后重新核对。");
      }
      await api(`/api/conversations/${encodeURIComponent(id)}/runs/${encodeURIComponent(run.id)}/continue`,
        {method:"POST", body:{confirm_cost:true, revision:recovery.revision}});
      delete state.replyFeedback[id];
      await reloadConversation(id);
      await refreshCapabilities();
    }, explanation);
    return;
  }
  restoreConversationMode();
  if (!chatAvailable()) return;
  const goal = currentTask()?.goal || "";
  const previous = previousNativeFile(goal);
  if ((previous || window.RoundtableDelivery.mentionsOfficeFormat(goal)) &&
      !await checkDeliveryFormat("saved", goal, previous)) return;
  if (state.deliveryMode === "text" || !hasTeamConsent() ||
      window.RoundtableDelivery.scopeLimits(goal, $("#message-input").dataset).noHistory) { promptAIConsent("saved"); return; }
  await requestReply();
}
$("#ai-consent-confirm")?.addEventListener("click", () => {
  const draft = state.consentDraft;
  if (!draft || draft.version !== state.viewVersion || draft.conversationId !== state.conversation?.id ||
      draft.taskId !== currentTask()?.id || draft.taskRevision !== currentTask()?.updated_at ||
      (draft.text !== null && draft.text !== composerText()) ||
      !state.pendingConsent || state.pendingConsent !== modelIdentity() || !chatAvailable() || currentTask()?.status === "running") {
    closeAiConsent(); renderModelControls(); return;
  }
  const action = state.consentAction;
  if (draft.chooseFormat) {
    promptAIConsent(action, draft.format);
    return;
  }
  if (state.deliveryMode === "text" && !draft.choice) return;
  state.aiConsentFor = draft.choice ? null : state.pendingConsent; closeAiConsent(); renderModelControls();
  if ($("#composer-options")) $("#composer-options").open = false;
  $("#message-input").focus();
  if (action === "send") {
    // requestSubmit dispatches synchronously. The handler takes its own copy.
    state.confirmedSend = draft;
    try { $("#composer").requestSubmit(); } finally { state.confirmedSend = null; }
  } else if (action === "saved") void requestReply(false, draft.format?.native_goal || draft.format?.replacement_goal, draft.choice);
});
function rememberNarrowScope(sameDraft = false) {
  const draft = state.consentDraft;
  if (state.consentAction !== "send" || !(draft?.choice?.questionOnly || draft?.choice?.recentIds)) return;
  state.editingScope = {version:draft.version, conversation:draft.conversationId, recent:draft.choice.recentIds,
    ...(sameDraft ? {sameText:draft.text} : {})};
}
$("#ai-consent-cancel")?.addEventListener("click", () => {
  const button = state.consentDraft?.repeatButton;
  const input = $("#message-input");
  if (!button) rememberNarrowScope(true);
  closeAiConsent();
  if (button && composerText() === switchRequest) {
    input.value = "";
    input.dispatchEvent(new Event("input",{bubbles:true}));
  } else renderModelControls();
  (button?.isConnected && !button.hidden ? button : input).focus();
});
$("#refresh-connection").addEventListener("click", () => busy($("#refresh-connection"), async () => {
  const version = state.viewVersion, auth = state.authVersion;
  $("#connection-refresh-result").textContent = "";
  await refreshCapabilities();
  if (version !== state.viewVersion || auth !== state.authVersion || !$("#composer-options").open) return;
  if (!selectedTeamReady()) {
    $("#connection-refresh-result").textContent = "已刷新。" + teamSetupHint();
    if (!needsModelSetup()) openTeamSettings();
    return;
  }
  $("#composer-options").open = false;
  showToast("成员已就绪。");
  const start = $("#request-reply");
  if (!start.hidden && !start.disabled) start.focus();
  else $("#message-input").focus();
}));
function openTeamSettings() {
  if (!needsModelSetup()) { $("#choose-team").click(); return; }
  $("#composer-options").open = true;
  $("#connection-help").open = true;
  $("#connection-help > summary").focus();
}
$("#setup-saved-question").addEventListener("click", openTeamSettings);
$("#home-team-settings").addEventListener("click", openTeamSettings);
$("#starter-prompts").addEventListener("click", insertStarter);
$("#material-prompts").addEventListener("click", insertStarter);
function insertStarter(event) {
  const prompt = event.target.closest("button[data-prompt]")?.dataset.prompt;
  const input = $("#message-input");
  if (!prompt || composerText() || input.disabled || state.activeSave) return;
  if (event.currentTarget === $("#material-prompts")) {
    if ($("#material-prompts").hidden || !state.conversation?.included_sources_count) return;
  } else if (state.conversation) return;
  input.value = prompt;
  input.dispatchEvent(new Event("input", {bubbles: true}));
  input.focus();
}
$("#request-reply").addEventListener("click", startSavedDelivery);
$("#skip-clarification").addEventListener("click", () => { void submitClarification(""); });
$("#delete-conversation").addEventListener("click", () => {
  const id = state.conversation?.id; const authVersion = state.authVersion;
  if (!id || state.activeReply || state.activeSave || pendingSubmission(id)) return;
  openForm("删除对话", [
    { name: "password", label: "当前密码", type: "password", autocomplete: "current-password" },
    { name: "confirmation", label: "输入“删除此对话”确认", maxLength: 20 },
  ], "确认删除", async (values) => {
    if (values.confirmation !== "删除此对话") throw new Error("请完整输入确认文字。");
    await api(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE", body: values });
    afterDialog = () => {
      if (state.authVersion !== authVersion || state.conversation?.id !== id) return;
      composerDrafts.remove(id);
      newConversation({skipRemember: true}); void refreshWorkspace().catch(() => {}); showToast("对话已从当前数据库删除。");
    };
  }, "对话、消息、资料、任务和成果将从当前数据库删除，无法撤销。已保存的个人记忆会保留，可在「个人记忆」中单独删除。已有备份、导出文件和外部模型已收到的数据不会自动删除。");
});
$("#retry-pending-submission").addEventListener("click", () => {
  const id = state.conversation?.id; const saved = pendingSubmission(id); const authVersion = state.authVersion;
  if (!saved) return;
  openForm("继续同一次提交", [], "确认继续", async () => {
    afterDialog = () => { if (state.authVersion === authVersion && state.conversation?.id === id && pendingSubmission(id)?.id === saved.id) void requestReply(true); };
  }, `将使用原来的提交编号。如果之前未进入后台，这次可能开始处理，最多 ${saved.body.expected_max_calls} 次模型调用并使用额度；已收到的同一次提交不会重复创建。`);
});
$("#stop-waiting").addEventListener("click", () => { stopReplyWaiting("user"); renderChat(); });
$("#refresh-conversation").addEventListener("click", () => busy($("#refresh-conversation"), async () => {
  if (!state.conversation || state.activeSave) return;
  if (state.replyFeedback[state.conversation.id]?.lookupResumeFailed) delete state.replyFeedback[state.conversation.id];
  await checkPendingSubmission(state.conversation.id);
}));
$("#chat-scroll")?.addEventListener("scroll", syncChatScroll, {passive: true});
$("#messages")?.addEventListener("click", revealExpandedText);
const conversationOutline = window.RoundtableOutline?.attach({
  panel: $("#conversation-outline"), list: $(".outline-marks"), preview: $(".outline-preview"),
  scroller: $("#chat-scroll"), content: $("#chat-content"), messages: $("#messages"),
  beforeJump() { cancelAutomaticChatScroll(); state.followLatest = false; }
});
for (const type of ["wheel", "touchstart", "pointerdown", "keydown"]) {
  $("#chat-scroll")?.addEventListener(type, cancelAutomaticChatScroll, {passive: true});
}
$("#scroll-to-bottom")?.addEventListener("click", () => scrollToLatest(true));
$("#message-input").addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) { event.preventDefault(); $("#composer").requestSubmit(); } });
$("#message-input").addEventListener("input", () => {
  if (state.editingScope?.sameText !== undefined && state.editingScope.sameText !== composerText()) state.editingScope = null;
  if (state.consentAction === "send") {
    rememberNarrowScope();
    closeAiConsent();
  }
  composerDrafts.remember(); resizeComposer(true); renderModelControls("typing");
});
window.addEventListener("pagehide", composerDrafts.saveOnPageHide);
window.addEventListener("pagehide", hideVisiblePasswords);
$("#composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("#message-input");
  const draftText = composerText();
  if (!input.value.trim() || window.RoundtableText.tooLong(draftText, Number(input.dataset?.limit) || window.RoundtableText.messageLimit)) return;
  const content = draftText.trim();
  if (!content) return;
  const pendingAnswer = interjectionDraft();
  if (pendingAnswer?.kind === "clarification" && pendingAnswer.text === content) {
    await submitClarification(content, {id: pendingAnswer.runId, max_calls: pendingAnswer.maxCalls}); return;
  }
  const liveRun = interjectionRun();
  if (liveRun) { await sendInterjection(liveRun, content); return; }
  if (pendingSubmission(state.conversation?.id)) { showToast("请先核对上一轮提交状态。", true); return; }
  if (state.activeSave || state.activeReply || currentTask()?.status === "running") return;
  if (currentTask()?.runs?.[0]?.status === "awaiting_input" && !state.replyFeedback[state.conversation?.id]?.briefStale) {
    await submitClarification(content); return;
  }
  if (sourcesUI?.getState().busy) return;
  const confirmed = state.confirmedSend;
  const choice = confirmed?.choice;
  const authorized = () => choice ? choice.identity === modelIdentity() : hasTeamConsent();
  const acceptedGoal = confirmed?.format?.native_goal || confirmed?.format?.replacement_goal;
  const stylePattern = $("#message-input").dataset?.replyStyle;
  const styleOnly = stylePattern && content.length <= 96 && new RegExp(stylePattern, "u").test(content);
  if (acceptedGoal) setDeliveryMode("files");
  else if (!styleOnly) setRequestedDeliveryMode(content);
  const saveOnly = event.submitter?.id === "ai-consent-save";
  const scopeChoice = saveOnly ? state.consentDraft?.choice : choice;
  const restrictedHistory = scopeChoice?.questionOnly || scopeChoice?.recentIds;
  const receiptOnly = acknowledgesReport(content) || styleOnly;
  if (saveOnly) {
    if (state.consentAction !== "send") return;
    closeAiConsent();
  } else if (!receiptOnly && chatAvailable() && currentTask()?.status !== "paused") {
    const previous = !confirmed && previousNativeFile(content);
    if (!confirmed && (previous || window.RoundtableDelivery.mentionsOfficeFormat(content)) &&
        !await checkDeliveryFormat("send", content, previous)) return;
    if ((!confirmed && (state.deliveryMode === "text" ||
        window.RoundtableDelivery.scopeLimits(content, $("#message-input").dataset).noHistory)) || !authorized()) {
      promptAIConsent("send"); return;
    }
  }
  const operation = { version: state.viewVersion, authVersion: state.authVersion, wantReply: !saveOnly && !receiptOnly && chatAvailable() && authorized(), model: modelIdentity(), draftKey: state.conversation?.id || "new", draftText: composerText() };
  state.conversationRevision++; state.activeSave = operation; renderModelControls(); let shouldReply = false;
  let conversationId = state.conversation?.id;
  const contextCurrent = () => operation.authVersion === state.authVersion && operation.version === state.viewVersion && state.view === "roundtable" && state.conversation?.id === conversationId;
  try {
    const project = conversationId ? null : $("#composer-project").value || null;
    const receipt = await messageSaveReceipt(state.user.id, operation.draftKey, project, content);
    if (!contextCurrent()) return;
    const path = conversationId ? `/api/conversations/${encodeURIComponent(conversationId)}` : "/api/conversations";
    const prior = currentTask();
    const run = prior?.runs?.[0];
    const answer = state.messages.findLast(message => !message.superseded_by);
    const chat = state.conversation;
    // Only append to the completed, visible answer that was on screen.
    // The server checks these preconditions under its write lock. A replay
    // or a response from a server without this support must refresh in full.
    const after = operation.wantReply && choice && conversationId && prior?.status === "completed" &&
      run?.decision?.response_kind === "direct_member" && answer?.role === "assistant" &&
      answer.id === run.decision.result_message_id && chat?.updated_at && prior.updated_at &&
      chat.sources_revision && chat.acceptance_revision ? {
        message:answer.id, updated_at:chat.updated_at, task:prior.id, task_updated_at:prior.updated_at,
        sources:chat.sources_revision, acceptance:chat.acceptance_revision,
      } : null;
    let fresh = false;
    const saved = await api(path, {method:"POST", onStatus: status => { fresh = status === 201; },
      body: {content, client_message_id: receipt.id,
      ...(after ? {after_answer:after} : {}),
      ...(restrictedHistory || pauseRoundMemory() || window.RoundtableDelivery.scopeLimits(content, $("#message-input").dataset).noMemory
        ? {pause_memory: true} : {}),
      ...(!conversationId ? {project_id: project} : {})}});
    if (!contextCurrent()) return;
    receipt.clear();
    const committed = fresh && saved.message?.id === receipt.id && saved.task?.status === "waiting" &&
      saved.task?.conversation_id === saved.conversation?.id && saved.conversation?.id === (conversationId || receipt.id);
    const appended = committed && after && saved.appended_after === after.message &&
      saved.task.id !== prior.id && saved.message.role === "user" && saved.message.content === content &&
      saved.conversation.sources_revision === after.sources && saved.conversation.acceptance_revision === after.acceptance &&
      currentTask()?.id === prior.id && currentTask()?.updated_at === after.task_updated_at &&
      state.messages.findLast(message => !message.superseded_by)?.id === after.message;
    const created = committed && !conversationId;
    if (!conversationId) {
      conversationId = saved.conversation.id;
      state.conversation = saved.conversation;
    }
    if (operation.authVersion === state.authVersion) composerDrafts.forget(operation.draftKey, operation.draftText);
    if (contextCurrent()) {
      if (saved.conversation) state.conversation = saved.conversation;
      rememberConversation(); state.followLatest = true;
      if (saved.message && !state.messages.some(item => item.id === saved.message.id)) state.messages.push(saved.message);
      if (saved.task) state.tasks = [saved.task, ...state.tasks.filter((task) => task.id !== saved.task.id)];
      rememberRoundOptions();
      delete state.replyFeedback[conversationId];
      if (composerText().trim() === content) writeComposer("");
      if (operation.draftKey === "new" && composerDrafts.text("new") === composerText()) {
        composerDrafts.forget("new", composerText());
      }
      composerDrafts.remember(); resizeComposer();
      renderChat();
      if (!created && !appended) {
        try { await reloadConversation(conversationId, operation.version); } catch { /* Submission checks the saved task revision too. */ }
      }
      const task = currentTask();
      const changed = task?.id !== saved.task?.id || task?.updated_at !== saved.task?.updated_at ||
        state.conversation?.acceptance_revision !== saved.conversation?.acceptance_revision ||
        state.conversation?.sources_revision !== saved.conversation?.sources_revision;
      shouldReply = !saved.reply_style_applied && contextCurrent() && operation.wantReply && authorized() &&
        chatAvailable() && operation.model === modelIdentity() && task?.status === "waiting" && !changed;
      if (contextCurrent() && operation.wantReply && changed && task?.status === "waiting") {
        showToast("对话已在其他地方更新。请核对最新内容，再确认发送。", true);
      }
      if (contextCurrent()) $("#message-input").focus();
    }
    // Sidebar refreshes have their own version guard and do not affect consent.
    void refreshWorkspace().catch(() => {});
  } catch (error) {
    if (error.code === "previous_answer_changed" && conversationId && contextCurrent()) {
      if (restrictedHistory) state.editingScope = {version:operation.version,conversation:conversationId,recent:scopeChoice.recentIds};
      try { await reloadConversation(conversationId, operation.version); }
      catch { if (contextCurrent()) showToast("对话已改变，草稿已保留。请刷新后再发送。", true); return; }
    }
    if (operation.authVersion === state.authVersion && operation.version === state.viewVersion)
      showToast(error.message || "需求暂未保存，请重试。", true);
  }
  finally { if (state.activeSave === operation) state.activeSave = null; if (operation.authVersion === state.authVersion) renderModelControls(); }
  if (shouldReply && contextCurrent() && (!acceptedGoal || currentTask()?.goal === content)) await requestReply(false, acceptedGoal, choice);
});
$("#pause-task").addEventListener("click", () => busy($("#pause-task"), async () => {
  const task = currentTask(); if (!task) return; const version = state.viewVersion; const conversationId = state.conversation.id;
  const revision = ++state.conversationRevision;
  const resuming = task.status === "paused";
  const wasQueued = task.runs?.[0]?.status === "queued" && !task.runs?.[0]?.calls_used;
  const result = await api(`/api/tasks/${encodeURIComponent(task.id)}/transition`, { method: "POST", body: { action: resuming ? "resume" : "pause" } });
  if (state.activeReply?.conversationId === conversationId) stopReplyWaiting("pause");
  if (version === state.viewVersion && revision === state.conversationRevision && state.conversation?.id === conversationId) {
    delete state.replyFeedback[conversationId];
    if (result.task) state.tasks = [result.task, ...state.tasks.filter((item) => item.id !== result.task.id)];
    renderChat(); await reloadConversation(conversationId, version);
    if (!resuming) state.replyFeedback[conversationId] = {text: wasQueued && currentTask()?.runs?.[0]?.calls_used === 0 ? "排队任务已取消，未调用模型。" : "本轮已停止。已发出的请求可能仍计费，迟到结果不会写入。"};
    renderReplyFeedback();
  }
}));
$("#brief-task").addEventListener("click", () => busy($("#brief-task"), async () => {
  const task = currentTask(); if (!task) return; const version = state.viewVersion; const authVersion = state.authVersion; const conversationId = state.conversation.id;
  await api(`/api/tasks/${encodeURIComponent(task.id)}/brief`, { method: "POST", body: {} });
  if (version !== state.viewVersion || authVersion !== state.authVersion || conversationId !== state.conversation?.id) return;
  if (!$("#artifacts-panel").hidden) await loadConversationArtifacts();
  showToast("需求已导出，可在“下载成果”中查看。");
}));
$("#artifacts-toggle").addEventListener("click", () => busy($("#artifacts-toggle"), async () => {
  if (!$("#artifacts-panel").hidden) { hideArtifacts(); return; }
  await loadConversationArtifacts();
}));
const openMenus = ".conversation-menu[open], .account-settings[open], #team-picker[open], #composer-options[open], #prompt-menu[open]";
let pressedMenu = null;
function dismissMenus(event) {
  if (event.type === "pointerdown") pressedMenu = event.target.closest?.(openMenus) || null;
  if (document.querySelector("dialog[open]")) return;
  // Clicking text in a label briefly focuses the closest focusable ancestor
  // (main) before the browser forwards the click to the associated checkbox.
  // The pointerdown handler already handled genuine outside clicks.
  if (event.type === "focusin" && event.target === $("#main-content")) return;
  for (const menu of document.querySelectorAll(openMenus)) {
    // WebKit focuses a scrollable ancestor on mousedown for some buttons.
    // Allow the pending click to reach its intended button before closing.
    if (event.type === "focusin" && pressedMenu === menu && event.target.contains(menu)) continue;
    if (menu.contains(event.target) || $("#ai-consent").contains(event.target)) continue;
    menu.open = false;
  }
}
document.addEventListener("pointerdown", dismissMenus);
for (const kind of ["pointerup", "pointercancel"]) {
  document.addEventListener(kind, () => { pressedMenu = null; }, true);
}
document.addEventListener("focusin", dismissMenus);
document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
  const menu = document.querySelector(openMenus);
  if (menu) {
    event.preventDefault();
    menu.open = false;
    menu.querySelector(":scope > summary").focus();
  } else if ($("#sidebar").classList.contains("open")) {
    closeSidebar();
    $("#menu-toggle").focus();
  } else if (!$("#ai-consent").hidden) {
    $("#ai-consent-cancel").click();
  }
});
function closeDialog() { $("#form-dialog").close(); $("#dialog-fields").replaceChildren(); state.dialogHandler = null; afterDialog = null; }
$("#dialog-close").addEventListener("click", closeDialog); $("#dialog-cancel").addEventListener("click", closeDialog);
$("#form-dialog").addEventListener("cancel", (event) => { if ($("#dialog-submit").disabled) { event.preventDefault(); return; } $("#dialog-fields").replaceChildren(); state.dialogHandler = null; afterDialog = null; });
$("#dialog-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const submit = $("#dialog-submit"); if (submit.disabled) return;
  if (!state.dialogHandler) { closeDialog(); return; }
  submit.disabled = true; $("#dialog-close").disabled = true; $("#dialog-cancel").disabled = true; $("#dialog-error").hidden = true;
  try { const handler = state.dialogHandler; const values = Object.fromEntries(new FormData(event.currentTarget)); await handler(values); const next = afterDialog; closeDialog(); if (next) next(); }
  catch (error) { $("#dialog-error").textContent = error.message || "操作未完成，请重试。"; $("#dialog-error").hidden = false; }
  finally { submit.disabled = false; $("#dialog-close").disabled = false; $("#dialog-cancel").disabled = false; }
});

$("#source-paste-export")?.addEventListener("click", () =>
  window.RoundtableCopies.exportText($("#source-paste-text").value, {openForm, api, el}));
sourcesUI = window.RoundtableSources?.create({api,
  onReflow: (content, format) => window.RoundtableCopies.exportText(content, {openForm, api, el, reflow:format}),
  onDraftReady(conversation) {
    state.conversation = conversation;
    rememberRoundOptions();
    composerDrafts.forget("new", composerText());
    rememberConversation(); composerDrafts.remember(); renderChat(true);
    void refreshWorkspace().catch(() => {});
  },
  onMutationStart() { state.aiConsentFor = null; closeAiConsent(); renderModelControls(); },
  onBusyChange() { if (!sourcesResetting) renderModelControls(); },
  onChange(data) {
    if (!state.conversation || data.conversationId !== state.conversation.id) return;
    if (state.conversation.sources_revision !== data.revision) {
      state.aiConsentFor = null; closeAiConsent();
    }
    state.conversation.sources_revision = data.revision;
    state.conversation.sources_count = data.sources.length;
    state.conversation.included_sources_count = data.sources.filter(source => source.included).length;
    renderModelControls();
  },
});

guestHome = window.RoundtableGuest?.create({
  state, setAuthMode, clearPasswordFields, importFiles: files => sourcesUI.importFiles(files),
});

const resetFileDrop = window.RoundtableAttachments.bindTransfers($("#roundtable-view"),$("#message-input"),{
  hint:"添加到当前对话。确认发送后，模型才能看到勾选的材料。",
  blocked() {
    if (!state.user || state.view !== "roundtable" || isMfaBlocked()) return "请先登录并完成验证。";
    if (state.pendingConsent) return "请先取消发送确认，再添加材料。";
    if (state.activeSave || state.activeReply || currentTask()?.status === "running") return "请在本轮结束后添加材料。";
    const {busy,loading} = sourcesUI.getState();
    return busy || loading ? "正在处理材料，请稍后再添加。" : "";
  },
  receive:files => void sourcesUI.importFiles(files,state.conversation?.id || null),
  notify:message => showToast(message,true),
});

(async () => {
  try {
    const auth = await api("/api/auth/me");
    if (auth.registration_mode) state.registrationMode = auth.registration_mode;
    if (state.resetLink) { showAuth(); setAuthMode("reset"); $("#recovery-password").focus(); }
    else await useAuth(auth);
  }
  catch (error) { showAuth(); $("#auth-error").textContent = error.message || "无法连接本地服务，请稍后重试。"; $("#auth-error").hidden = false; }
})();
