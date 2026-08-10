const page = document.body.dataset.page;
const $ = (selector) => document.querySelector(selector);
const create = (tag, className, text) => {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
};
const icon = (path) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
class RequestError extends Error {
  constructor(message, options = {}) {
    super(message); this.name = "RequestError"; Object.assign(this, options);
  }
}
const request = async (url, options = {}) => {
  const method = (options.method || "GET").toUpperCase();
  const attempts = method === "GET" ? 2 : 1;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    const controller = new AbortController();
    const externalSignal = options.signal;
    const forwardAbort = () => controller.abort();
    externalSignal?.addEventListener("abort", forwardAbort, { once: true });
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 8000);
    try {
      const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
      if (!["GET", "HEAD", "OPTIONS"].includes(method) && csrf) headers["X-CSRF-Token"] = csrf;
      const response = await fetch(url, {
        ...options,
        signal: controller.signal,
        headers,
      });
      if (response.status === 204) return null;
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const retryable = [502, 503, 504].includes(response.status);
        const error = new RequestError(data.error || "操作没有完成，请重试。", {
          status: response.status, code: data.code || "http_error", retryable,
          retryAfter: Number(response.headers.get("Retry-After")) || null, data,
        });
        if (response.status === 401 && page !== "login") location.assign("/");
        if (attempt + 1 < attempts && retryable) { await wait(400); continue; }
        throw error;
      }
      return data;
    } catch (error) {
      if (externalSignal?.aborted) throw new RequestError("请求已取消。", { code: "aborted" });
      const normalized = error instanceof RequestError ? error : new RequestError(
        timedOut ? "连接超时，请检查网络后重试。" : "无法连接服务器，请检查网络后重试。",
        { code: timedOut ? "timeout" : "network_error", retryable: true },
      );
      if (attempt + 1 < attempts && normalized.retryable) { await wait(400); continue; }
      throw normalized;
    } finally {
      clearTimeout(timer);
      externalSignal?.removeEventListener("abort", forwardAbort);
    }
  }
  throw new RequestError("操作没有完成，请重试。", { code: "unknown" });
};

const clearLoading = (element) => {
  if (!element) return;
  element.classList.remove("is-loading"); element.setAttribute("aria-busy", "false");
};
const renderErrorState = (host, error, retry, title = "暂时无法加载") => {
  if (!host) return;
  clearLoading(host); host.replaceChildren();
  const state = create("section", "error-state"); state.setAttribute("role", "alert");
  const symbol = create("span", "error-state-icon"); symbol.innerHTML = icon("M12 4v9m0 4h.01M4 20h16L12 4 4 20z");
  state.append(symbol, create("strong", "", title), create("p", "", error.message || "请稍后重试。"));
  if (retry) { const button = create("button", "button button-primary", "重新加载"); button.type = "button"; button.addEventListener("click", retry); state.append(button); }
  host.append(state);
};

let activeAudio = null;
let sequenceToken = 0;
const stopAudio = () => {
  if (activeAudio) { activeAudio.pause(); activeAudio.currentTime = 0; activeAudio = null; }
};
const cancelSequence = () => { sequenceToken += 1; stopAudio(); };
const toastIcons = { loading: "m12 3v3m0 12v3m9-9h-3M6 12H3m15.4-6.4-2.1 2.1M7.7 16.3l-2.1 2.1m0-12.8 2.1 2.1m8.6 8.6 2.1 2.1", progress: "M12 3a9 9 0 1 1-9 9m9-5v5l3 2", success: "m5 12 4 4 10-10", warning: "M12 3 2.5 20h19L12 3zm0 6v4m0 3h.01", error: "m8 8 8 8m0-8-8 8" };
const toast = (message, type = "success", options = {}) => {
  const region = $("#toast-region");
  if (!region) return { close() {}, update() {} };
  const element = create("div", "toast toast--" + type);
  if (options.passive) element.classList.add("toast--passive");
  element.setAttribute("role", type === "error" ? "alert" : "status");
  const symbol = create("span", "toast-icon");
  if (options.sticker) {
    const stickers = options.stickers || [options.sticker];
    element.classList.add("toast--sticker");
    symbol.classList.add("toast-icon--sticker");
    symbol.innerHTML = stickers.map((sticker) => svgSticker(sticker.id)).join("");
  } else {
    symbol.innerHTML = icon(toastIcons[type] || toastIcons.success);
  }
  const copy = create("span", "toast-copy", message);
  const close = create("button", "toast-close", "×");
  close.type = "button"; close.setAttribute("aria-label", "关闭提示");
  close.hidden = Boolean(options.passive);
  const dismiss = () => { clearTimeout(element.timer); element.remove(); };
  close.addEventListener("click", dismiss);
  element.append(symbol, copy, close); region.append(element);
  if (!options.persistent) element.timer = setTimeout(dismiss, options.duration || 4200);
  return { close: dismiss, update(text) { copy.textContent = text; } };
};
const preloadCache = new Map();
const preloadAudio = (url) => {
  if (!url) return Promise.resolve();
  if (preloadCache.has(url)) return preloadCache.get(url);
  const task = new Promise((resolve, reject) => {
    const audio = new Audio();
    audio.preload = "auto";
    audio.oncanplaythrough = () => resolve();
    audio.onerror = () => reject(new Error("音频资源暂时无法加载。"));
    audio.src = url;
    audio.load();
  });
  preloadCache.set(url, task);
  return task.catch((error) => { preloadCache.delete(url); throw error; });
};
const playAudio = (url, button) => new Promise((resolve, reject) => {
  if (!url) { const error = new Error("这个音频还没有准备好。"); toast(error.message, "warning"); reject(error); return; }
  stopAudio();
  const audio = new Audio(url);
  activeAudio = audio;
  if (button) { button.classList.add("is-playing"); button.setAttribute("aria-label", "正在播放，点按可重播"); }
  audio.onended = () => { if (button) button.classList.remove("is-playing"); if (activeAudio === audio) activeAudio = null; resolve(); };
  audio.onerror = () => { if (button) button.classList.remove("is-playing"); if (activeAudio === audio) activeAudio = null; const error = new Error("音频暂时无法播放，请检查本机音频文件。"); toast(error.message, "error"); reject(error); };
  audio.play().catch((error) => { if (button) button.classList.remove("is-playing"); if (activeAudio === audio) activeAudio = null; toast("浏览器需要你先点一下播放按钮，才能播放发音。", "warning"); reject(error); });
});
const audioButton = (url, label, extra = "") => {
  const button = create("button", "audio-button");
  button.type = "button";
  button.setAttribute("aria-label", `播放 ${label} 的发音`);
  button.innerHTML = `${icon("m8 5v14l11-7z")}<span>${extra || "听发音"}</span>`;
  button.addEventListener("click", () => { cancelSequence(); playAudio(url, button).catch(() => {}); });
  return button;
};
const stickerArt = {
  "first-correct": "M23 32l6 6 13-14",
  "warm-up": "M32 15c5 7 10 10 10 19a10 10 0 1 1-20 0c0-6 4-11 8-16l2-3zm0 13c-2 3-4 5-4 8a4 4 0 0 0 8 0c0-3-2-5-4-8z",
  steady: "M18 37c5-12 23-12 28 0M20 42h24M25 27v9m14-9v9",
  century: "M18 25h8v15h-8zm12 0h7v15h-7zm11 0h5v15h-5",
  "day-1": "m20 38 12-18 12 18-12 7zM32 20v25",
  "day-3": "m18 40 14-22 14 22-14 5zM32 18v27",
  "day-5": "m17 39 15-23 15 23-15 6zM32 16v29",
  "day-10": "M18 28h28M22 22l10-8 10 8M24 30v14m8-14v14m8-14v14",
  "sound-5": "M20 38V26l13-7v26zm13-10 10-6v14l-10-6M22 43h20",
  "sound-15": "M18 39V27l10-6v24zm10-7 9-5v10l-9-5m11-8 7-4v24l-7-4",
  "sound-30": "M18 42V22l12-7v34zm12-10 8-5v10l-8-5m10-11 6-4v30l-6-4",
  "sound-44": "M18 40V24l14-8v32zm14-9 11-7v14l-11-7M22 45h20",
};
const svgSticker = (id) => `<svg viewBox="0 0 64 64" aria-hidden="true"><path d="M32 5 39 14l11-2 1 11 9 7-7 9 2 11-11 1-7 9-9-7-11 2-1-11-9-7 7-9-2-11 11-1z"/><path d="${stickerArt[id] || stickerArt["first-correct"]}"/></svg>`;

async function refreshAccountBar() {
  const bar = $("#account-bar");
  if (!bar) return;
  const stats = await request("/api/me");
  bar.replaceChildren();
  const profile = create("a", "profile-chip");
  profile.href = "/rewards";
  const avatar = create("span", "profile-avatar", stats.nickname.slice(0, 1).toUpperCase());
  const copy = create("span", "profile-copy");
  copy.append(create("strong", "", stats.nickname), create("small", "", `${stats.title} · Lv${stats.level}`));
  profile.append(avatar, copy);
  const meter = create("span", "header-xp");
  meter.id = "header-xp";
  meter.textContent = `${stats.xp} XP`;
  const logout = create("button", "logout-button", "退出");
  logout.type = "button";
  logout.addEventListener("click", async () => {
    logout.disabled = true;
    cancelSequence(); preloadCache.clear();
    try {
      await request("/api/logout", { method: "POST" });
      location.assign("/");
    } catch (error) {
      toast(error.message, "error");
      logout.disabled = false;
    }
  });
  bar.append(profile, meter, logout);
  return stats;
}

function setNavState() {
  const active = page === "practice" && document.body.dataset.mode === "review" ? "review" : page === "practice" ? "practice" : page;
  document.querySelectorAll("[data-nav]").forEach((link) => link.classList.toggle("active", link.dataset.nav === active));
}

async function initLogin() {
  const nameInput = $("#login-name");
  const remember = $("#remember-nickname");
  const forget = $("#forget-nickname");
  let remembered = "";
  try { remembered = localStorage.getItem("sound-step:last-nickname") || ""; } catch (_) { remember.checked = false; }
  if (remembered) { nameInput.value = remembered; forget.hidden = false; }
  forget.addEventListener("click", () => {
    try { localStorage.removeItem("sound-step:last-nickname"); } catch (_) {}
    nameInput.value = ""; remember.checked = false; forget.hidden = true; nameInput.focus();
  });
  $("#login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    button.disabled = true; button.textContent = "正在进入…";
    try {
      await request("/api/login", { method: "POST", body: JSON.stringify({ nickname: $("#login-name").value, pin: $("#login-pin").value }) });
      try {
        if (remember.checked) localStorage.setItem("sound-step:last-nickname", nameInput.value.trim());
        else localStorage.removeItem("sound-step:last-nickname");
      } catch (_) {}
      location.assign("/home");
    } catch (error) { $("#login-message").textContent = error.message; toast(error.message, "error"); }
    finally { button.disabled = false; button.textContent = "进入学习首页"; }
  });
}

function statCard(label, value, detail = "") {
  const card = create("div", "stat-card");
  card.append(create("strong", "", value), create("span", "", label));
  if (detail) card.append(create("small", "", detail));
  return card;
}

async function initHome() {
  const [stats, plan, overview] = await Promise.all([refreshAccountBar(), request("/api/days"), request("/api/practice/overview")]);
  const summary = $("#home-summary");
  summary.replaceChildren(); clearLoading(summary);
  const copy = create("div", "hero-copy");
  copy.append(create("p", "eyebrow", `你好，${stats.nickname}`), create("h1", "", stats.completedDays ? "今天再走一步吧。" : "从第一步开始吧。"),
              create("p", "", stats.weakPhonemes.length ? `先留意 /${stats.weakPhonemes.join("/ · /")}/ 这些声音。` : "完成练习后，这里会帮你找到需要多听几次的声音。"));
  const ring = create("div", "mastery-ring");
  const percent = Math.round(stats.masteredPhonemes.length / 44 * 100);
  ring.style.setProperty("--progress", `${percent * 3.6}deg`);
  ring.innerHTML = `<strong>${stats.masteredPhonemes.length}</strong><span>/ 44 音素</span>`;
  summary.append(copy, ring);
  $("#course-summary").textContent = `${plan.meta.sourceWordCount} 个教材词 · 已掌握 ${stats.masteredPhonemes.length} 个音素`;
  const activeDaily = overview.activeRounds.daily || [];
  const activeByDay = new Map(activeDaily.map((round) => [round.day, round]));
  const activeFree = overview.activeRounds.free;
  $("#review-entry-copy").textContent = overview.pendingReviewCount ? `有 ${overview.pendingReviewCount} 道待巩固` : "把薄弱点练扎实";
  const freeEntry = document.querySelector('.home-actions a[href="/practice/free"] small');
  if (activeFree && freeEntry) freeEntry.textContent = `继续第 ${activeFree.currentIndex + 1} / ${activeFree.total} 题`;
  const grid = $("#day-grid");
  grid.replaceChildren(...plan.days.map((day) => {
    const node = create(day.unlocked ? "a" : "button", `day-card day-node ${day.status}`);
    if (day.unlocked) node.href = `/practice/daily/${day.day}`;
    else { node.type = "button"; node.setAttribute("aria-disabled", "true"); node.addEventListener("click", () => toast(day.lockedReason || "请先完成前面的课程。", "warning")); }
    const isScheduledToday = day.day === plan.scheduledDay;
    if (isScheduledToday) { node.classList.add("scheduled"); node.setAttribute("aria-current", "step"); }
    const marker = create("span", "day-node-marker");
    marker.innerHTML = icon(day.status === "completed" ? "m5 12 4 4 10-10" : day.status === "locked" ? "M7 11V8a5 5 0 0 1 10 0v3m-11 0h12v9H6z" : "m9 6 7 6-7 6z");
    const statusText = isScheduledToday ? "今天应完成" : day.status === "completed" ? "已完成" : day.status === "in_progress" ? "继续闯关" : day.status === "locked" ? "尚未解锁" : "可以开始";
    node.append(marker, create("span", "day-node-label", isScheduledToday ? `今天 · 第 ${String(day.day).padStart(2, "0")} 天` : `第 ${String(day.day).padStart(2, "0")} 天`), create("strong", "", `${day.completedCount}/${day.questionCount}`), create("small", "", statusText));
    node.addEventListener("focus", () => renderDayDetail(day));
    node.addEventListener("mouseenter", () => renderDayDetail(day));
    return node;
  }));
  clearLoading(grid);
  const scheduled = plan.days.find((day) => day.day === plan.scheduledDay) || plan.days[0];
  const next = plan.days.find((day) => day.day === plan.recommendedDay) || scheduled;
  renderDayDetail(scheduled);
  $("#continue-course").href = `/practice/daily/${next.day}`;
  const continueCopy = $("#continue-course small");
  if (continueCopy) continueCopy.textContent = next.status === "in_progress" ? `继续第 ${next.day} 天 · 第 ${(next.resumeIndex ?? 0) + 1} 题` : next.completed ? "十天课程已完成" : `从第 ${next.day} 天开始`;

  const lockedDay = Number(new URLSearchParams(location.search).get("lockedDay"));
  if (lockedDay) {
    const locked = plan.days.find((day) => day.day === lockedDay);
    toast(locked?.lockedReason || "请先完成前面的课程。", "warning");
    history.replaceState({}, "", "/home");
  }

  function renderDayDetail(day) {
    const detail = $("#day-detail");
    detail.replaceChildren(); clearLoading(detail);
    const info = create("div");
    const active = activeByDay.get(day.day);
    const current = active?.currentIndex ?? day.resumeIndex ?? day.completedCount;
    const heading = day.completed ? "这一关已经完成" : day.status === "locked" ? "前面的关卡还没完成" : "辨音、选词和填空";
    info.append(create("p", "eyebrow", `第 ${String(day.day).padStart(2, "0")} 天`), create("h3", "", heading), create("p", "muted", day.status === "locked" ? day.lockedReason : `已完成 ${current} / ${day.questionCount} 题`));
    const facts = create("div", "type-facts");
    ["辨音 8", "选词 8", "填空 8"].forEach((text) => facts.append(create("span", "", text)));
    const start = create(day.unlocked ? "a" : "button", day.unlocked ? "button button-primary" : "button button-secondary");
    if (day.unlocked) {
      start.href = `/practice/daily/${day.day}`;
      start.textContent = day.completed ? "再练一次" : day.status === "in_progress" ? `继续第 ${current + 1} 题` : "开始闯关";
    } else {
      start.type = "button"; start.textContent = "尚未解锁"; start.setAttribute("aria-disabled", "true");
      start.addEventListener("click", () => toast(day.lockedReason, "warning"));
    }
    detail.append(info, facts, start);
  }
}

async function initReview() {
  const [stats, overview, review] = await Promise.all([refreshAccountBar(), request("/api/practice/overview"), request("/api/review-items")]);
  const summary = $("#review-summary");
  summary.replaceChildren(); clearLoading(summary);
  const heading = create("div");
  heading.append(create("p", "eyebrow", "待巩固"), create("h2", "", overview.pendingReviewCount ? `还有 ${overview.pendingReviewCount} 道需要再听一听` : "目前没有待巩固的错题"), create("p", "muted", overview.pendingReviewCount ? "连续答对两次即可归档为已巩固；本周期第一次答对可获得 +5 XP。" : "继续每日课程或自由训练，错题会自动来到这里。"));
  summary.append(heading);
  if (overview.pendingReviewCount) {
    const start = create("a", "button button-primary", overview.activeRounds.review ? `继续第 ${overview.activeRounds.review.currentIndex + 1} / ${overview.activeRounds.review.total} 题` : "开始巩固 5 题");
    start.href = "/practice/review"; summary.append(start);
  }
  $("#review-count").textContent = `待巩固 ${overview.pendingReviewCount} · 已归档 ${review.items.filter((item) => item.status === "mastered").length}`;
  const list = $("#review-list"); list.replaceChildren(); clearLoading(list);
  if (!review.items.length) { list.append(create("p", "empty-state", "错题本还是空的。练习时答错的题会自动加入这里。")); return; }
  review.items.forEach((item) => {
    const card = create("article", `review-item ${item.status}`);
    const copy = create("div");
    copy.append(create("strong", "", item.word || item.wordId), create("span", "", `/${item.phoneme}/ · ${item.questionType === "odd_one_out" ? "辨音" : item.questionType === "fill" ? "填写" : "选词"}`), create("small", "", item.status === "mastered" ? "已巩固" : `已连续答对 ${item.consecutiveCorrect} / 2 次 · 错误 ${item.errorCount} 次`));
    const status = create("span", item.status === "mastered" ? "review-status mastered" : "review-status pending", item.status === "mastered" ? "已巩固" : "待巩固");
    card.append(copy, status); list.append(card);
  });
}

async function initPractice() {
  await refreshAccountBar();
  const mode = document.body.dataset.mode;
  const day = Number(document.body.dataset.day);
  const state = { mode, day, round: null, question: null, submitted: false, justCompleted: false, newStickers: [] };
  const audioUrlsFor = (question) => [...new Set([
    question.audioUrl, question.phonemeAudioUrl, ...(question.choices || []).map((choice) => choice.audioUrl),
  ].filter(Boolean))];
  const preloadQuestion = (question) => {
    const urls = audioUrlsFor(question);
    if (!urls.length) return;
    let notice = null;
    const noticeTimer = setTimeout(() => { notice = toast("正在准备这一题的发音…", "progress", { persistent: true }); }, 350);
    Promise.allSettled(urls.map(preloadAudio)).then((results) => {
      clearTimeout(noticeTimer); notice?.close();
      if (results.some((result) => result.status === "rejected")) {
        toast("部分音频暂时无法预加载，点击播放时会再次尝试。", "warning");
      }
    });
  };
  let loading = null;
  const loadingTimer = setTimeout(() => { loading = toast("正在恢复你的练习进度…", "loading", { persistent: true }); }, 400);
  try {
    const response = await request("/api/practice/rounds", { method: "POST", body: JSON.stringify({ mode, day: mode === "daily" ? day : undefined }) });
    state.round = response.round;
    state.mode = response.round.mode;
    state.day = response.round.day || day;
    if (response.resumed) toast("已恢复上次保存的练习。", "success");
  } finally { clearTimeout(loadingTimer); loading?.close(); }
  const labelForRound = () => state.mode === "daily" ? `第 ${state.day} 天` : state.mode === "review" ? "错题巩固" : "自由训练";
  const renderProgress = () => {
    const track = $("#progress-track");
    const completed = state.round.status === "complete" ? state.round.total : state.round.currentIndex;
    track.replaceChildren(...Array.from({ length: state.round.total }, (_, index) => {
      const segment = create("span", "progress-segment");
      if (index < completed) segment.classList.add("complete");
      else if (index === completed && state.round.status === "active") segment.classList.add("current");
      if (state.mode === "daily" && [7, 15, 23].includes(index)) segment.classList.add("checkpoint");
      segment.setAttribute("aria-hidden", "true");
      return segment;
    }));
    track.setAttribute("aria-valuemax", String(state.round.total));
    track.setAttribute("aria-valuenow", String(completed));
    track.setAttribute("aria-valuetext", `已完成 ${completed} / ${state.round.total} 题`);
    $("#practice-progress").textContent = state.round.status === "complete" ? `${labelForRound()} · 已完成` : `${labelForRound()} · ${state.round.currentIndex + 1} / ${state.round.total}`;
  };
  const updateXp = (amount, totalXp) => {
    const meter = $("#header-xp");
    if (!amount || !meter) return;
    meter.textContent = `${totalXp} XP`;
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      meter.classList.add("xp-bump"); setTimeout(() => meter.classList.remove("xp-bump"), 260);
    }
  };
  const load = async () => {
    cancelSequence();
    if (state.round.status !== "active") { renderRoundComplete(); return; }
    if (!state.round.question) state.round = (await request(`/api/practice/rounds/${state.round.id}`)).round;
    const question = state.round.question;
    if (!question) { renderRoundComplete(); return; }
    state.question = question; state.submitted = false;
    renderProgress();
    renderQuestion(question);
    preloadQuestion(question);
    setTimeout(() => autoPlay(question), 120);
  };
  const renderQuestion = (question) => {
    const panel = $("#question-panel");
    panel.className = "surface question-panel";
    panel.setAttribute("aria-busy", "false");
    panel.replaceChildren();
    const kind = question.type === "odd_one_out" ? "辨音题 · 三选一" : question.type === "phoneme_to_word" ? "音标选词 · 三选一" : question.direction === "ipa_to_word" ? "看音标写单词" : "看单词写音标";
    panel.append(create("p", "eyebrow", kind), create("h1", "question-prompt", question.prompt));
    if (question.type === "phoneme_to_word") {
      const audio = audioButton(question.phonemeAudioUrl, `/${question.phoneme}/`, question.phonemeAudioLabel || "播放发音");
      panel.append(audio, create("p", "audio-note", question.phonemeAudioNote || ""));
    } else if (question.type === "odd_one_out") {
      const replay = create("button", "audio-button", "听三段单词");
      replay.type = "button"; replay.innerHTML = `${icon("m8 5v14l11-7z")}<span>听三段单词</span>`;
      replay.addEventListener("click", () => playSequence(question.choices.map((choice) => choice.audioUrl)));
      panel.append(replay, create("p", "audio-note", "依次听完三个单词，再选出不同的一项。"));
    } else if (question.type === "fill" && question.direction === "word_to_ipa") {
      panel.append(audioButton(question.audioUrl, question.word, "听单词"));
    }
    if (question.type === "fill") renderFill(panel, question); else renderChoices(panel, question);
  };
  const renderChoices = (panel, question) => {
    const choices = create("div", "choices");
    question.choices.forEach((choice) => {
      const row = create("div", "choice-row");
      const button = create("button", "choice-button");
      button.type = "button";
      const label = create("strong", "", choice.label);
      button.append(label);
      button.addEventListener("click", () => submit(choice.id, button));
      row.append(button, audioButton(choice.audioUrl, choice.label)); choices.append(row);
    });
    panel.append(choices);
  };
  const renderFill = (panel, question) => {
    const form = create("form", "fill-form");
    const isIpaAnswer = question.direction === "word_to_ipa";
    const label = create("label", "", isIpaAnswer ? "写出完整 IPA 音标" : "写出你听懂的单词");
    label.htmlFor = "fill-answer";
    const line = create("div", "fill-line");
    const input = create("input"); input.id = "fill-answer"; input.autocomplete = "off"; input.spellcheck = false; input.required = true;
    input.placeholder = isIpaAnswer ? "例如：/kæt/" : "例如：cat";
    const button = create("button", "button button-primary", "提交答案"); button.type = "submit";
    let initialFocus = input;
    line.append(input, button); form.append(label, line);
    if (isIpaAnswer) {
      const modes = create("div", "ipa-entry-modes"); modes.setAttribute("role", "group"); modes.setAttribute("aria-label", "音标输入方式");
      const manual = create("button", "ipa-entry-mode", "键盘输入"); manual.type = "button";
      const picker = create("button", "ipa-entry-mode active", "点选音素"); picker.type = "button";
      modes.append(manual, picker);
      const helper = create("p", "ipa-entry-helper", "点按音素组成完整 IPA；答案会自动补上斜杠。");
      const pickerPanel = create("section", "ipa-picker"); pickerPanel.setAttribute("aria-label", "IPA 音素面板");
      const groups = [["元音", ["iː", "ɪ", "e", "æ", "ʌ", "ɒ", "uː", "ʊ", "ɑː", "ɔː", "ɜː", "ə", "eɪ", "aɪ", "ɔɪ", "aʊ", "əʊ", "ɪə", "eə", "ʊə"]], ["辅音", ["b", "d", "dʒ", "f", "h", "j", "k", "l", "m", "n", "p", "r", "s", "t", "tʃ", "v", "w", "z", "ð", "ŋ", "ɡ", "ʃ", "ʒ", "θ"]], ["符号", ["ˈ", "ˌ"]]];
      const coreAnswer = () => input.value.trim().replace(/^[/\[]+/, "").replace(/[/\]]+$/, "");
      const setAnswer = (value) => { input.value = value ? `/${value}/` : ""; };
      const selectionInCore = () => {
        const value = input.value;
        const core = coreAnswer();
        const offset = value.startsWith("/") ? 1 : 0;
        const start = Math.max(0, Math.min(core.length, (input.selectionStart ?? value.length) - offset));
        const end = Math.max(start, Math.min(core.length, (input.selectionEnd ?? value.length) - offset));
        return { core, start, end, offset };
      };
      const moveCaret = (position) => {
        const caret = Math.max(0, Math.min(input.value.length, position));
        input.focus(); input.setSelectionRange(caret, caret);
      };
      const insertSound = (sound) => {
        const { core, start, end } = selectionInCore();
        setAnswer(core.slice(0, start) + sound + core.slice(end));
        moveCaret(start + sound.length + 1);
      };
      const setMode = (mode) => {
        const usePicker = mode === "picker";
        picker.classList.toggle("active", usePicker); manual.classList.toggle("active", !usePicker);
        picker.setAttribute("aria-pressed", String(usePicker)); manual.setAttribute("aria-pressed", String(!usePicker));
        pickerPanel.hidden = !usePicker; helper.hidden = !usePicker;
        input.readOnly = false; input.removeAttribute("aria-readonly");
        input.placeholder = usePicker ? "/点选下方音素/" : "例如：/kæt/";
        if (!usePicker) setTimeout(() => input.focus(), 0);
      };
      groups.forEach(([title, sounds]) => {
        const group = create("section", "ipa-picker-group"); group.append(create("h3", "", title));
        const keys = create("div", "ipa-key-grid");
        sounds.forEach((sound) => {
          const key = create("button", "ipa-key", `/${sound}/`); key.type = "button";
          key.setAttribute("aria-label", `添加音素 /${sound}/`);
          key.addEventListener("click", () => insertSound(sound));
          keys.append(key);
        });
        group.append(keys); pickerPanel.append(group);
      });
      const actions = create("div", "ipa-picker-actions");
      const remove = create("button", "button button-secondary", "删除末尾"); remove.type = "button";
      const clear = create("button", "button button-secondary", "清空"); clear.type = "button";
      remove.addEventListener("click", () => {
        const { core, start, end } = selectionInCore(); const tokens = groups.flatMap(([, sounds]) => sounds).sort((left, right) => right.length - left.length);
        if (start !== end) { setAnswer(core.slice(0, start) + core.slice(end)); moveCaret(start + 1); return; }
        const token = tokens.find((item) => core.slice(0, start).endsWith(item));
        const nextStart = token ? start - token.length : Math.max(0, start - 1);
        setAnswer(core.slice(0, nextStart) + core.slice(start)); moveCaret(nextStart + 1);
      });
      clear.addEventListener("click", () => { setAnswer(""); input.focus(); });
      actions.append(remove, clear); pickerPanel.append(actions);
      manual.addEventListener("click", () => setMode("manual")); picker.addEventListener("click", () => setMode("picker"));
      form.insertBefore(modes, line); form.insertBefore(helper, line); form.insertBefore(pickerPanel, line);
      setMode("picker");
      initialFocus = picker;
    }
    form.addEventListener("submit", (event) => { event.preventDefault(); submit(input.value, null); });
    panel.append(form); setTimeout(() => initialFocus.focus(), 0);
  };
  const autoPlay = (question) => {
    if (question.type === "phoneme_to_word") playAudio(question.phonemeAudioUrl).catch(() => {});
    else if (question.type === "fill" && question.direction === "word_to_ipa") playAudio(question.audioUrl).catch(() => {});
    else if (question.type === "odd_one_out") playSequence(question.choices.map((choice) => choice.audioUrl));
  };
  const playSequence = async (urls) => {
    const token = ++sequenceToken;
    for (const url of urls) {
      if (token !== sequenceToken) return;
      try { await playAudio(url); } catch (_) { return; }
      await new Promise((resolve) => setTimeout(resolve, 260));
    }
  };
  const submit = async (answer, selected) => {
    if (state.submitted) return;
    state.submitted = true; cancelSequence();
    $("#question-panel").querySelectorAll("button, input").forEach((item) => { item.disabled = true; });
    try {
      const result = await request(`/api/practice/rounds/${state.round.id}/answers`, { method: "POST", body: JSON.stringify({ questionId: state.question.id, answer }) });
      if (selected) selected.classList.add(result.correct ? "correct" : "wrong");
      renderFeedback(result);
    } catch (error) {
      if (["timeout", "network_error"].includes(error.code)) {
        try {
          const reconciled = (await request(`/api/practice/rounds/${state.round.id}`)).round;
          if (reconciled.status !== "active" || !reconciled.question || reconciled.question.id !== state.question.id) {
            state.round = reconciled; state.justCompleted = reconciled.status === "complete";
            toast("答案已经保存，进度已恢复。", "success"); await load(); return;
          }
        } catch (_) {}
      }
      toast(error.message, "error");
      state.submitted = false;
      $("#question-panel").querySelectorAll("button, input").forEach((item) => { item.disabled = false; });
    }
  };
  const renderFeedback = (result) => {
    const panel = $("#question-panel");
    panel.classList.add(result.correct ? "answer-correct" : "answer-wrong");
    const feedback = create("section", `feedback ${result.correct ? "feedback-correct" : "feedback-wrong"}`);
    const title = result.correct ? "答对了，听得很认真！" : "这次先记住正确答案。";
    const detail = result.correct ? (result.xpAwarded ? `+${result.xpAwarded} XP` : "这题已经拿过经验啦") : `正确答案：${result.correctAnswer}`;
    feedback.innerHTML = `${icon(result.correct ? "m5 12 4 4 10-10" : "m8 8 8 8m0-8-8 8")}<div><strong>${title}</strong><span>${detail}</span></div>`;
    if (result.addedToReview) feedback.append(create("span", "review-added", "已加入错题巩固，之后再来练一次。"));
    if (result.reviewStatus?.status === "mastered") feedback.append(create("span", "review-mastered", "连续答对两次，这道错题已巩固。"));
    if (result.choiceExplanations?.length) {
      const explanation = create("div", "choice-explanation");
      explanation.append(create("strong", "", "这三项的考查音素"));
      const items = create("div", "choice-explanation-items");
      result.choiceExplanations.forEach((item) => items.append(create("span", "", `${item.label} /${item.phoneme}/`)));
      explanation.append(items);
      feedback.append(explanation);
    }
    state.round = result.round; state.justCompleted = state.round.status === "complete";
    state.newStickers.push(...result.newStickers.filter((item) => !state.newStickers.some((known) => known.id === item.id)));
    renderProgress();
    const next = create("button", "button button-primary", state.round.status === "complete" ? "查看本轮结算" : "下一题");
    next.type = "button"; next.addEventListener("click", () => load()); feedback.append(next);
    panel.append(feedback); next.focus();
    updateXp(result.xpAwarded, result.stats.xp);
    if (result.newStickers.length) {
      const [sticker] = result.newStickers;
      toast(`获得新贴纸：${result.newStickers.map((item) => item.title).join("、")}`, "success", {
        sticker, stickers: result.newStickers, passive: true, duration: 2800,
      });
    }
  };
  const renderRoundComplete = () => {
    const panel = $("#question-panel"); panel.className = "surface question-panel round-complete"; panel.replaceChildren();
    panel.setAttribute("aria-busy", "false"); renderProgress();
    const heading = state.mode === "daily" ? "今天的训练完成了！" : state.mode === "review" ? "这一轮巩固完成了！" : "这一轮自由训练完成了！";
    const description = state.mode === "review" ? "薄弱点正在变成稳定的声音记忆。" : state.mode === "free" ? "十道补充训练已经记入成长记录。" : "这一关已经通过，下一段声音旅程准备好了。";
    const badge = create("span", "completion-badge"); badge.innerHTML = icon("m5 12 4 4 10-10");
    const title = create("h1", "", heading); title.tabIndex = -1;
    panel.append(badge, create("p", "eyebrow", "本轮完成"), title, create("p", "", description));
    const completion = state.round.completion;
    if (completion) {
      const results = create("div", "settlement-grid");
      results.append(statCard("正确率", `${completion.accuracy}%`, `${completion.correctCount} / ${completion.total} 题`), statCard("本轮经验", `+${completion.xpEarned} XP`, `累计 ${completion.totalXp} XP`), statCard("待巩固", String(completion.pendingReviewCount), completion.pendingReviewCount ? "错题已自动收好" : "本轮没有新负担"));
      panel.append(results);
    }
    if (state.newStickers.length) panel.append(create("p", "completion-stickers", `新贴纸：${state.newStickers.map((item) => item.title).join("、")}`));
    const actions = create("div", "complete-actions");
    const home = create("a", "button button-secondary", "回学习首页"); home.href = "/home"; actions.append(home);
    if (state.mode === "free") { const again = create("a", "button button-primary", "再练 10 题"); again.href = "/practice/free"; actions.append(again); }
    if (state.mode === "review") { const again = create("a", "button button-primary", "再巩固 5 题"); again.href = "/review"; actions.append(again); }
    if (state.mode === "daily" && completion?.nextDayUnlocked) { const nextDay = create("a", "button button-primary", `进入第 ${completion.nextDay} 天`); nextDay.href = `/practice/daily/${completion.nextDay}`; actions.append(nextDay); }
    panel.append(actions);
    title.focus();
    if (state.justCompleted && typeof window.confetti === "function" && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      window.confetti({ particleCount: 70, spread: 62, startVelocity: 42, origin: { x: .2, y: .72 }, colors: ["#2563eb", "#16a36a", "#f4a51c", "#ef5b75"] });
      window.confetti({ particleCount: 70, spread: 62, startVelocity: 42, origin: { x: .8, y: .72 }, colors: ["#2563eb", "#16a36a", "#f4a51c", "#ef5b75"] });
      state.justCompleted = false;
    }
  };
  const exitDialog = $("#practice-exit-dialog");
  const exitLink = exitDialog?.querySelector("[data-practice-exit-confirm]");
  let exitTrigger = null;
  const openExit = (event, destination = "/home") => {
    event?.preventDefault(); cancelSequence();
    if (!exitDialog) { location.assign(destination); return; }
    exitTrigger = event?.currentTarget || $("#practice-exit");
    exitLink.href = destination;
    exitDialog.showModal();
  };
  $("#practice-exit")?.addEventListener("click", (event) => openExit(event));
  document.querySelector('.brand[href="/home"]')?.addEventListener("click", (event) => openExit(event));
  document.querySelectorAll(".bottom-nav a").forEach((link) => link.addEventListener("click", (event) => openExit(event, link.href)));
  exitDialog?.querySelectorAll("[data-practice-exit-close]").forEach((button) => button.addEventListener("click", () => exitDialog.close()));
  exitDialog?.addEventListener("close", () => { exitTrigger?.focus(); exitTrigger = null; });
  exitDialog?.addEventListener("cancel", (event) => { event.preventDefault(); exitDialog.close(); });
  window.addEventListener("pagehide", cancelSequence, { once: true });
  load();
}

async function initLibrary() {
  await refreshAccountBar();
  const phonemes = await request("/api/library/phonemes");
  const select = $("#word-phoneme");
  phonemes.forEach((item) => select.append(Object.assign(document.createElement("option"), { value: item.phoneme, textContent: `/${item.phoneme}/` })));
  const renderPhonemes = () => {
    const container = $("#phoneme-library"); container.className = "library-panel"; container.replaceChildren(); clearLoading(container);
    ["元音", "辅音"].forEach((kind) => {
      const section = create("section", "phoneme-group"); section.append(create("h2", "", `${kind} · ${phonemes.filter((item) => item.kind === kind).length} 个`));
      const grid = create("div", "phoneme-grid");
      phonemes.filter((item) => item.kind === kind).forEach((item) => {
        const card = create("article", `phoneme-card ${item.status === "已掌握" ? "mastered" : ""}`);
        card.append(create("strong", "", `/${item.phoneme}/`), create("span", "", item.status), create("small", "", `${item.example} ${item.exampleIpa}`), create("small", "phoneme-audio-note", item.audioNote), audioButton(item.audioUrl, `/${item.phoneme}/`, item.audioLabel));
        grid.append(card);
      }); section.append(grid); container.append(section);
    });
  };
  let wordAbort = null;
  const wordRow = (item) => {
    const row = create("article", "word-row"); const main = create("div"); main.append(create("strong", "", item.word), create("span", "ipa", item.ipa), create("span", "meaning", item.meaning));
    const tags = create("div", "word-tags"); tags.append(create("span", "", ` ${item.grades.map((grade) => `${grade} 年级`).join(" · ")} `), audioButton(item.audioUrl, item.word)); row.append(main, tags); return row;
  };
  const renderWords = async (pageNumber = 1, append = false) => {
    wordAbort?.abort(); wordAbort = new AbortController();
    const params = new URLSearchParams({ q: $("#word-search").value, grade: $("#word-grade").value, phoneme: select.value, page: pageNumber, pageSize: 30 });
    const results = $("#word-results"); const nav = $("#word-pagination");
    if (!append) { results.replaceChildren(create("span", "skeleton skeleton-row")); nav.replaceChildren(); }
    try {
      const data = await request(`/api/library/words?${params}`, { signal: wordAbort.signal });
      const rows = data.items.map(wordRow);
      if (append) results.append(...rows); else results.replaceChildren(...rows);
      $("#word-count").textContent = `已显示 ${results.children.length} / ${data.total} 个词条`;
      nav.replaceChildren();
      if (data.page < data.pages) {
        const more = create("button", "button button-secondary", `加载更多（还剩 ${data.total - results.children.length} 个）`); more.type = "button";
        more.addEventListener("click", () => { more.disabled = true; more.textContent = "正在加载…"; renderWords(data.page + 1, true); });
        nav.append(more);
      }
    } catch (error) {
      if (error.code !== "aborted") renderErrorState(append ? nav : results, error, () => renderWords(pageNumber, append), "词库没有加载完成");
    }
  };
  renderPhonemes(); renderWords();
  const attributionDialog = $("#audio-attributions-dialog");
  $("#audio-attributions-open").addEventListener("click", async () => {
    const content = $("#audio-attributions-content");
    content.replaceChildren(create("p", "muted", "正在读取音频来源…"));
    attributionDialog.showModal();
    try {
      const data = await request("/api/library/audio-attributions");
      const isolated = data.items.filter((item) => item.type === "isolated");
      content.replaceChildren();
      content.append(create("p", "muted", isolated.length ? "独立音素录音会在这里列出作者、来源与许可。" : "当前全部为本机生成的示例词发音，尚未接入已核验的独立音素录音。"));
      const list = create("ul", "audio-attribution-list");
      data.items.forEach((item) => {
        const line = create("li");
        line.append(create("strong", "", `/${item.phoneme}/`), document.createTextNode(` · ${item.attribution}`));
        if (item.sourceUrl) { const link = create("a", "text-link", "来源"); link.href = item.sourceUrl; link.target = "_blank"; link.rel = "noreferrer"; line.append(document.createTextNode(" · "), link); }
        list.append(line);
      });
      content.append(list);
    } catch (error) { content.replaceChildren(create("p", "form-message", error.message)); }
  });
  attributionDialog.querySelector("[data-audio-attributions-close]").addEventListener("click", () => attributionDialog.close());
  $("#word-filters").addEventListener("submit", (event) => { event.preventDefault(); renderWords(1, false); });
  document.querySelectorAll("[data-library-tab]").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll("[data-library-tab]").forEach((item) => { item.classList.toggle("active", item === tab); item.setAttribute("aria-selected", item === tab ? "true" : "false"); });
    const wordTab = tab.dataset.libraryTab === "words"; $("#phoneme-library").hidden = wordTab; $("#word-library").hidden = !wordTab;
  }));
}

async function initRewards() {
  await refreshAccountBar();
  const data = await request("/api/rewards"); const { stats } = data;
  const summary = $("#reward-summary"); summary.replaceChildren(); clearLoading(summary);
  const progress = stats.nextThreshold ? Math.round((stats.xp - stats.threshold) / (stats.nextThreshold - stats.threshold) * 100) : 100;
  const primary = create("article", "surface level-card"); primary.innerHTML = `<p class="eyebrow">当前称号</p><h2>${stats.title}</h2><strong>${stats.xp} XP</strong><div class="xp-track"><span style="width:${progress}%"></span></div><p>${stats.nextThreshold ? `距离下个称号还差 ${stats.remainingXp} XP` : "已达到最高称号"}</p>`;
  summary.append(primary, statCard("已掌握音素", `${stats.masteredPhonemes.length} / 44`), statCard("累计作答", stats.totalAnswers), statCard("正确率", `${stats.accuracy}%`));
  const unlocked = data.stickers.filter((item) => item.unlockedAt);
  $("#sticker-count").textContent = `已收集 ${unlocked.length} / ${data.stickers.length}`;
  $("#sticker-grid").replaceChildren(...data.stickers.map((item) => { const card = create("article", `sticker ${item.unlockedAt ? "unlocked" : "locked"}`); card.innerHTML = `${svgSticker(item.id)}<strong>${item.title}</strong><span>${item.description}</span>`; return card; }));
  $("#mastery-grid").replaceChildren(...stats.mastery.map((item) => { const card = create("article", `mastery-card ${item.status === "已掌握" ? "mastered" : ""}`); card.innerHTML = `<strong>/${item.phoneme}/</strong><span>${item.status}</span><div><i style="width:${item.progress}%"></i></div><small>${item.correct} / 5 次答对</small>`; return card; }));
}

function initFeedback() {
  const dialog = $("#feedback-dialog");
  const open = $("#feedback-open");
  if (!dialog || !open) return;
  const form = $("#feedback-form");
  open.addEventListener("click", () => dialog.showModal());
  dialog.querySelectorAll("[data-feedback-close]").forEach((button) => button.addEventListener("click", () => dialog.close()));
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = form.querySelector("[type=submit]");
    const message = form.querySelector(".form-message");
    submit.disabled = true; submit.textContent = "正在提交…"; message.textContent = "";
    try {
      await request("/api/feedback", { method: "POST", body: JSON.stringify({
        category: $("#feedback-category").value,
        description: $("#feedback-description").value,
        contact: $("#feedback-contact").value,
        page: location.pathname,
        appVersion: "local",
        accountId: window.managerSelectedAccountId || undefined,
      }) });
      form.reset(); dialog.close(); toast("反馈已保存，感谢你的帮助。", "success");
    } catch (error) {
      message.textContent = error.message; toast(error.message, "error");
    } finally {
      submit.disabled = false; submit.textContent = "提交反馈";
    }
  });
}

const managerDisplayDate = (value, fallback = "尚未练习") => {
  const raw = value?.createdAtLocal || value?.createdAtUtc || value;
  if (!raw) return fallback;
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return fallback;
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(date);
};
const workspaceButton = (label, action, className = "button button-secondary") => {
  const button = create("button", className, label); button.type = "button"; button.addEventListener("click", action); return button;
};
const workspaceTrend = (series) => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("trend-chart"); svg.setAttribute("viewBox", "0 0 620 170"); svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "每日答题数量与正确率趋势");
  [30, 70, 110, 150].forEach((y) => { const line = document.createElementNS("http://www.w3.org/2000/svg", "line"); line.setAttribute("x1", "0"); line.setAttribute("x2", "620"); line.setAttribute("y1", y); line.setAttribute("y2", y); line.classList.add("grid-line"); svg.append(line); });
  const points = (key, max) => series.map((item, index) => `${Math.round(index / Math.max(1, series.length - 1) * 600 + 10)},${Math.round(155 - item[key] / max * 120)}`).join(" ");
  [["answers", Math.max(1, ...series.map((item) => item.answers)), "answer-line"], ["accuracy", 100, "accuracy-line"]].forEach(([key, max, className]) => { const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline"); line.setAttribute("points", points(key, max)); line.classList.add(className); svg.append(line); });
  return svg;
};

async function initManagerParent() {
  const panel = $("#parent-panel"); if (!panel) return;
  const pageHeading = document.querySelector(".page-parent .parent-heading");
  let selectedWindow = 7; window.managerSelectedAccountId = null;
  const showLogin = () => {
    pageHeading.hidden = true; panel.className = "parent-layout management-login"; panel.replaceChildren(); clearLoading(panel);
    const intro = create("div"); intro.append(create("p", "eyebrow", "家长 / 老师管理"), create("h1", "", "学习看板"), create("p", "muted", "验证后查看学习者趋势、需要关注和最近答题。"));
    const form = create("form", "surface form-card"); const label = create("label", "", "管理密码"); label.htmlFor = "manager-password"; const input = create("input"); input.id = "manager-password"; input.type = "password"; input.autocomplete = "current-password"; input.required = true; input.placeholder = "家长或老师管理密码"; const submit = create("button", "button button-primary button-wide", "验证并进入看板"); submit.type = "submit"; const message = create("p", "form-message"); form.append(create("p", "eyebrow", "管理验证"), create("h2", "", "进入学习看板"), label, input, submit, message);
    form.addEventListener("submit", async (event) => { event.preventDefault(); submit.disabled = true; message.textContent = ""; try { await request("/api/manager/session", { method: "POST", body: JSON.stringify({ password: input.value }) }); renderDashboard(); } catch (error) { message.textContent = error.message; } finally { submit.disabled = false; } }); panel.append(intro, form);
  };
  const renderDashboard = async () => {
    pageHeading.hidden = false;
    panel.className = "manager-dashboard"; panel.replaceChildren(create("p", "muted", "正在载入学习者数据…"));
    try {
      const list = await request("/api/manager/learners"); const active = list.learners.filter((item) => item.status === "active");
      if (!active.length) {
        const empty = create("section", "surface manager-card empty-state");
        empty.append(create("h2", "", "先创建一个学习者"), create("p", "muted", "创建后就能在这里查看练习趋势、需要关注和最近答题。"));
        const createForm = create("form", "admin-create-form"); const name = create("input"); name.placeholder = "昵称"; name.maxLength = 16; name.required = true; name.setAttribute("aria-label", "学习者昵称"); const pin = create("input"); pin.type = "tel"; pin.inputMode = "numeric"; pin.autocomplete = "off"; pin.pattern = "[0-9]{4}"; pin.maxLength = 4; pin.placeholder = "四位 PIN"; pin.required = true; pin.setAttribute("aria-label", "学习者四位 PIN"); const add = create("button", "button button-primary", "创建学习者"); add.type = "submit"; createForm.append(name, pin, add); createForm.addEventListener("submit", async (event) => { event.preventDefault(); add.disabled = true; try { await request("/api/manager/accounts", { method: "POST", body: JSON.stringify({ nickname: name.value, pin: pin.value }) }); toast("学习者账户已创建。", "success"); renderDashboard(); } catch (error) { toast(error.message, "error"); add.disabled = false; } }); empty.append(createForm); panel.replaceChildren(empty); return;
      }
      const selectedId = window.managerSelectedAccountId && active.some((item) => item.id === window.managerSelectedAccountId) ? window.managerSelectedAccountId : active[0].id;
      const data = await request(`/api/manager/overview?accountId=${selectedId}&window=${selectedWindow}`); window.managerSelectedAccountId = selectedId; panel.replaceChildren();
      const toolbar = create("div", "manager-toolbar surface"); const heading = create("div"); heading.append(create("p", "eyebrow", "当前学习者"), create("h2", "", data.learner.nickname), create("p", "muted", `最近练习：${managerDisplayDate(data.recentAttempts[0])} · 时间按上海显示`)); toolbar.append(heading, workspaceButton("结束管理", async () => { await request("/api/manager/session", { method: "DELETE" }); showLogin(); })); panel.append(toolbar);
      const layout = create("div", "manager-layout"); const rail = create("aside", "learner-rail surface"); rail.append(create("h3", "", "学习者")); list.learners.forEach((learner) => { const tab = create("button", `learner-tab ${learner.id === selectedId ? "active" : ""} ${learner.status === "disabled" ? "disabled" : ""}`); tab.type = "button"; tab.append(create("strong", "", learner.nickname), create("small", "", learner.status === "disabled" ? "已停用" : learner.lastPracticeAt ? `最近 ${managerDisplayDate(learner.lastPracticeAt)}` : "尚未练习")); tab.addEventListener("click", () => { if (learner.status === "active") { window.managerSelectedAccountId = learner.id; renderDashboard(); } }); rail.append(tab); });
      const createForm = create("form", "manager-card manager-create-form"); createForm.append(create("h3", "", "新建学习者")); const name = create("input"); name.id = "manager-learner-name"; name.placeholder = "昵称"; name.maxLength = 16; name.required = true; name.setAttribute("aria-label", "学习者昵称"); const pin = create("input"); pin.id = "manager-learner-pin"; pin.type = "tel"; pin.inputMode = "numeric"; pin.autocomplete = "off"; pin.pattern = "[0-9]{4}"; pin.maxLength = 4; pin.placeholder = "四位 PIN"; pin.required = true; pin.setAttribute("aria-label", "学习者四位 PIN"); const add = create("button", "button button-primary", "创建"); add.type = "submit"; createForm.append(name, pin, add); createForm.addEventListener("submit", async (event) => { event.preventDefault(); add.disabled = true; try { await request("/api/manager/accounts", { method: "POST", body: JSON.stringify({ nickname: name.value, pin: pin.value }) }); toast("学习者账户已创建。", "success"); renderDashboard(); } catch (error) { toast(error.message, "error"); add.disabled = false; } }); rail.append(createForm); layout.append(rail);
      const main = create("div", "manager-main"); const stats = create("div", "manager-stats"); [[data.summary.practiceDays, "练习天数", `近 ${selectedWindow} 天`], [data.summary.answers, "答题数", "重复练习也记录"], [`${data.summary.accuracy}%`, "正确率", "窗口内答题"], [data.summary.pendingReview, "待巩固", "需要再练一次"]].forEach(([value, label, detail]) => { const card = create("article", "surface manager-stat"); card.append(create("strong", "", value), create("span", "", label), create("small", "", detail)); stats.append(card); }); main.append(stats);
      const panels = create("div", "manager-panels"); const trend = create("section", "surface manager-card"); const trendHeading = create("div", "manager-card-heading"); const trendCopy = create("div"); trendCopy.append(create("h3", "", "练习趋势"), create("p", "", `近 ${selectedWindow} 天每日答题数与正确率`)); const toggle = create("div", "window-toggle"); [7, 30].forEach((days) => { const button = create("button", days === selectedWindow ? "active" : "", `${days} 天`); button.type = "button"; button.addEventListener("click", () => { selectedWindow = days; renderDashboard(); }); toggle.append(button); }); trendHeading.append(trendCopy, toggle); trend.append(trendHeading, workspaceTrend(data.series)); const legend = create("div", "trend-legend"); legend.append(create("span", "", "答题数"), create("span", "", "正确率")); trend.append(legend); panels.append(trend);
      const mastery = create("section", "surface manager-card"); const masteryHeading = create("div", "manager-card-heading"); const masteryTitle = create("div"); masteryTitle.append(create("h3", "", "音素掌握"), create("p", "", `${data.summary.masteredPhonemes} / 44 个已掌握`)); masteryHeading.append(masteryTitle); mastery.append(masteryHeading); const masteryList = create("div", "mastery-list"); data.mastery.filter((item) => item.status !== "未开始").slice(0, 8).forEach((item) => { const row = create("div", `mastery-row ${item.status === "已掌握" ? "mastered" : ""}`); row.append(create("strong", "", `/${item.phoneme}/`)); const track = create("span"); const fill = create("i"); fill.style.width = `${item.progress}%`; track.append(fill); row.append(track, create("small", "", item.status)); masteryList.append(row); }); if (!masteryList.children.length) masteryList.append(create("p", "muted", "完成练习后会显示音素掌握情况。")); mastery.append(masteryList); panels.append(mastery); main.append(panels);
      const attention = create("section", "surface manager-card"); const attentionHeading = create("div", "manager-card-heading"); const attentionTitle = create("div"); attentionTitle.append(create("h3", "", "需要关注"), create("p", "", data.attention.length ? "建议优先看这里" : "目前没有明显风险")); attentionHeading.append(attentionTitle); attention.append(attentionHeading); const attentionList = create("ul", "attention-list"); data.attention.forEach((item) => { const li = create("li", `attention-item ${item.severity}`); li.append(create("strong", "", item.title), create("span", "", item.detail)); attentionList.append(li); }); if (!data.attention.length) attentionList.append(create("li", "empty-state", "保持现在的节奏，继续练习就好。")); attention.append(attentionList); main.append(attention);
      const recent = create("section", "surface manager-card"); const recentHeading = create("div", "manager-card-heading"); const recentTitle = create("div"); recentTitle.append(create("h3", "", "最近答题"), create("p", "", "时间均为 Asia/Shanghai")); recentHeading.append(recentTitle); recent.append(recentHeading); const table = document.createElement("table"); table.className = "recent-table"; table.innerHTML = "<thead><tr><th>时间</th><th>音素</th><th>题型</th><th>结果</th></tr></thead>"; const body = document.createElement("tbody"); data.recentAttempts.forEach((item) => { const row = document.createElement("tr"); row.append(create("td", "", managerDisplayDate(item)), create("td", "", `/${item.phoneme}/`), create("td", "", item.questionType === "odd_one_out" ? "辨音" : item.questionType === "fill" ? "填写" : "选词"), create("td", item.isCorrect ? "result-correct" : "result-wrong", item.isCorrect ? "答对" : "待巩固")); body.append(row); }); if (!body.children.length) body.append(Object.assign(document.createElement("tr"), { innerHTML: "<td colspan='4'>还没有答题记录。</td>" })); table.append(body); recent.append(table); main.append(recent); layout.append(main); panel.append(layout);
    } catch (error) { if (error.status === 403) { showLogin(); return; } renderErrorState(panel, error, renderDashboard, "学习看板没有加载完成"); }
  };
  try { const status = await request("/api/manager/status"); if (status.verified) renderDashboard(); else showLogin(); } catch (error) { if (error.status === 403) { showLogin(); return; } renderErrorState(panel, error, initManagerParent, "管理中心暂时不可用"); }
}

async function initDeveloperAdmin() {
  const panel = $("#admin-panel"); if (!panel) return;
  const pageHeading = document.querySelector(".page-admin .parent-heading");
  const showLogin = () => { pageHeading.hidden = true; panel.className = "parent-layout management-login"; panel.replaceChildren(); clearLoading(panel); const intro = create("div"); intro.append(create("p", "eyebrow", "开发者管理员端"), create("h1", "", "独立管理入口"), create("p", "muted", "处理反馈、账户高级操作和服务健康。")); const form = create("form", "surface form-card"); const label = create("label", "", "管理员密码"); label.htmlFor = "admin-password"; const input = create("input"); input.id = "admin-password"; input.type = "password"; input.autocomplete = "current-password"; input.required = true; input.placeholder = "开发者管理员密码"; const submit = create("button", "button button-primary button-wide", "进入管理台"); submit.type = "submit"; const message = create("p", "form-message"); form.append(create("p", "eyebrow", "独立子域"), create("h2", "", "管理员验证"), label, input, submit, message); form.addEventListener("submit", async (event) => { event.preventDefault(); submit.disabled = true; try { await request("/api/admin/session", { method: "POST", body: JSON.stringify({ password: input.value }) }); renderDashboard(); } catch (error) { message.textContent = error.message; } finally { submit.disabled = false; } }); panel.append(intro, form); };
  const renderDashboard = async () => {
    pageHeading.hidden = false;
    panel.className = "developer-dashboard"; panel.replaceChildren(create("p", "muted", "正在载入管理数据…"));
    try {
      const data = await request("/api/admin/overview"); const health = await request("/api/admin/health"); panel.replaceChildren(); const toolbar = create("div", "developer-toolbar surface"); const title = create("div"); title.append(create("p", "eyebrow", "平衡总览"), create("h2", "", "开发者管理台"), create("p", "muted", `${data.learners.length} 位学习者 · 待处理反馈 ${data.feedback.open} 条`)); toolbar.append(title, workspaceButton("结束管理", async () => { await request("/api/admin/session", { method: "DELETE" }); showLogin(); })); panel.append(toolbar);
      const summary = create("div", "developer-summary"); [[data.learners.length, "学习者"], [data.activeToday, "今日活跃"], [data.feedback.open, "待处理反馈"], [health.service === "ok" ? "正常" : "异常", "服务状态"]].forEach(([value, label]) => { const card = create("article", "surface developer-stat"); card.append(create("strong", "", value), create("span", "", label)); summary.append(card); }); panel.append(summary);
      const columns = create("div", "developer-columns"); const feedback = create("section", "surface developer-section"); const heading = create("div", "section-heading"); const headingText = create("div"); headingText.append(create("p", "eyebrow", "用户反馈"), create("h2", "", "待处理反馈")); const filter = create("select"); [["open", "待处理"], ["resolved", "已处理"], ["all", "全部"]].forEach(([value, label]) => filter.append(Object.assign(document.createElement("option"), { value, textContent: label }))); const list = create("div", "feedback-list"); const exportButton = workspaceButton("导出 CSV", async () => { const response = await fetch("/api/admin/feedback.csv", { credentials: "same-origin" }); if (!response.ok) throw new RequestError("反馈导出没有完成。", { status: response.status }); const blob = await response.blob(); const url = URL.createObjectURL(blob); const link = document.createElement("a"); link.href = url; link.download = "sound-step-feedback.csv"; link.click(); URL.revokeObjectURL(url); }); const controls = create("div", "admin-feedback-controls"); controls.append(filter, exportButton); heading.append(headingText, controls); feedback.append(heading, list); columns.append(feedback);
      const renderFeedback = async (status) => { list.replaceChildren(create("p", "muted", "正在加载反馈…")); const result = await request(`/api/admin/feedback?status=${status}&pageSize=20`); list.replaceChildren(); if (!result.items.length) { list.append(create("p", "empty-state", "没有符合条件的反馈。")); return; } result.items.forEach((item) => { const card = create("article", "feedback-item"); const meta = create("div", "feedback-meta"); meta.append(create("span", "feedback-source", item.source === "manager" ? "家长/老师端" : "学习者端"), create("span", "", managerDisplayDate(item.createdAt))); card.append(create("strong", "", item.category), meta, create("p", "", item.description)); if (item.accountId) card.append(create("small", "muted", `关联学习者 #${item.accountId}`)); if (item.contact) card.append(create("small", "muted", `联系方式：${item.contact}`)); const action = workspaceButton(item.status === "open" ? "标记已处理" : "恢复未处理", async () => { action.disabled = true; try { await request(`/api/admin/feedback/${item.id}`, { method: "PATCH", body: JSON.stringify({ status: item.status === "open" ? "resolved" : "open" }) }); toast("反馈状态已更新。", "success"); renderFeedback(status); } catch (error) { toast(error.message, "error"); action.disabled = false; } }); card.append(action); list.append(card); }); };
      filter.addEventListener("change", () => renderFeedback(filter.value)); panel.append(columns); await renderFeedback("open");
      const healthSection = create("section", "surface developer-section"); healthSection.append(create("p", "eyebrow", "系统健康"), create("h2", "", "只读检查")); const healthList = create("ul", "health-list"); [["服务", health.service], ["数据库", health.database], ["完整性", health.integrity], ["最近备份", managerDisplayDate({ createdAtLocal: health.lastBackupAtLocal, createdAtUtc: health.lastBackupAtUtc }, "尚未找到备份")], ["运行角色", health.role], ["显示时区", health.displayTimeZone], ["版本", health.appVersion]].forEach(([label, value]) => { const li = create("li"); li.append(create("span", "", label), create("strong", value === "ok" ? "health-ok" : "", value)); healthList.append(li); }); healthSection.append(healthList); columns.append(healthSection);
      const accountsSection = create("section", "surface developer-section"); const accountsHeading = create("div", "section-heading"); const headingText2 = create("div"); headingText2.append(create("p", "eyebrow", "账户操作"), create("h2", "", "学习者账户")); accountsHeading.append(headingText2); accountsSection.append(accountsHeading); const createForm = create("form", "admin-create-form"); const name = create("input"); name.placeholder = "昵称"; name.maxLength = 16; name.required = true; const pin = create("input"); pin.type = "tel"; pin.inputMode = "numeric"; pin.autocomplete = "off"; pin.pattern = "[0-9]{4}"; pin.maxLength = 4; pin.placeholder = "四位 PIN"; pin.required = true; const add = create("button", "button button-primary", "创建账户"); add.type = "submit"; createForm.append(name, pin, add); createForm.addEventListener("submit", async (event) => { event.preventDefault(); add.disabled = true; try { await request("/api/admin/accounts", { method: "POST", body: JSON.stringify({ nickname: name.value, pin: pin.value }) }); toast("账户已创建。", "success"); renderDashboard(); } catch (error) { toast(error.message, "error"); add.disabled = false; } }); accountsSection.append(createForm);
      const grid = create("div", "developer-accounts"); data.learners.forEach((learner) => { const card = create("article", "developer-account"); const header = create("header"); const headingAccount = create("div"); headingAccount.append(create("h3", "", learner.nickname), create("span", `account-status ${learner.status === "disabled" ? "disabled" : ""}`, learner.status === "disabled" ? "已停用" : "正常")); header.append(headingAccount); card.append(header); const facts = create("div", "admin-facts"); [["正确率", learner.totalAnswers ? `${learner.accuracy}%` : "暂无"], ["音素", `${learner.masteredCount}/44`], ["课程", `${learner.completedDays}/${learner.courseDays} 天`], ["答题", learner.totalAnswers]].forEach(([label, value]) => facts.append(create("span", "", `${label}：${value}`))); card.append(facts); const actions = create("div", "developer-actions"); actions.append(workspaceButton("重置 PIN", async () => { const next = window.prompt("输入新的四位学习者 PIN"); if (!next) return; try { await request(`/api/admin/accounts/${learner.id}/pin`, { method: "PUT", body: JSON.stringify({ pin: next }) }); toast("PIN 已更新。", "success"); } catch (error) { toast(error.message, "error"); } }), workspaceButton(learner.status === "disabled" ? "恢复" : "停用", async () => { const path = learner.status === "disabled" ? "restore" : "disable"; try { await request(`/api/admin/accounts/${learner.id}/${path}`, { method: "POST", body: JSON.stringify({ reason: "管理员操作" }) }); toast("账户状态已更新。", "success"); renderDashboard(); } catch (error) { toast(error.message, "error"); } }), workspaceButton("删除", async () => { if (!window.confirm(`确认永久删除 ${learner.nickname} 及其全部记录？`)) return; try { await request(`/api/admin/accounts/${learner.id}`, { method: "DELETE" }); toast("账户已删除。", "success"); renderDashboard(); } catch (error) { toast(error.message, "error"); } }, "button button-danger")); card.append(actions); grid.append(card); }); if (!data.learners.length) grid.append(create("p", "empty-state", "还没有学习者账户。")); accountsSection.append(grid); panel.append(accountsSection);
      data.learners.forEach((learner, index) => { const actions = grid.querySelectorAll(".developer-actions")[index]; if (!actions) return; const rename = workspaceButton("修改昵称", async () => { const nickname = window.prompt("输入新的学习者昵称", learner.nickname); if (nickname === null) return; try { await request(`/api/admin/accounts/${learner.id}`, { method: "PATCH", body: JSON.stringify({ nickname }) }); toast("昵称已更新。", "success"); renderDashboard(); } catch (error) { toast(error.message, "error"); } }); actions.prepend(rename); });
    } catch (error) { if (error.status === 403) { showLogin(); return; } renderErrorState(panel, error, renderDashboard, "管理数据没有加载完成"); }
  };
  try { const status = await request("/api/admin/status"); if (status.verified) renderDashboard(); else showLogin(); } catch (error) { if (error.status === 403) { showLogin(); return; } renderErrorState(panel, error, initDeveloperAdmin, "管理员端暂时不可用"); }
}

function initNetworkStatus() {
  const banner = $("#network-status");
  if (!banner) return;
  const update = (offline) => {
    banner.hidden = !offline;
    banner.textContent = offline ? "当前没有连接服务器。已保存的练习不会丢失，恢复连接后可重试。" : "连接已恢复，可以继续练习。";
    if (!offline) setTimeout(() => { banner.hidden = true; }, 2600);
  };
  window.addEventListener("offline", () => update(true));
  window.addEventListener("online", () => update(false));
  if (navigator.onLine === false) update(true);
}

const pageHosts = {
  home: "#home-summary", practice: "#question-panel", review: "#review-summary",
  library: "#phoneme-library", rewards: "#reward-summary", parent: "#parent-panel", admin: "#admin-panel",
};
const boot = (initializer, hostSelector) => initializer().catch((error) => {
  renderErrorState($(hostSelector), error, () => boot(initializer, hostSelector));
  toast(error.message || "页面暂时无法加载，请重试。", "error");
});
if (page !== "login" && page !== "parent") setNavState();
initNetworkStatus();
if (page === "login") boot(initLogin, "#login-message");
if (page === "home") boot(initHome, pageHosts.home);
if (page === "practice") boot(initPractice, pageHosts.practice);
if (page === "review") boot(initReview, pageHosts.review);
if (page === "library") boot(initLibrary, pageHosts.library);
if (page === "rewards") boot(initRewards, pageHosts.rewards);
if (page === "parent") initManagerParent();
if (page === "admin") initDeveloperAdmin();
initFeedback();
