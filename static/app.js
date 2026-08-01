const page = document.body.dataset.page;
const $ = (selector) => document.querySelector(selector);
const create = (tag, className, text) => {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
};
const icon = (path) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
const request = async (url, options = {}) => {
  const response = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  if (response.status === 204) return null;
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "操作没有完成，请重试。");
  return data;
};

let activeAudio = null;
let sequenceToken = 0;
const stopAudio = () => {
  if (activeAudio) { activeAudio.pause(); activeAudio.currentTime = 0; activeAudio = null; }
};
const cancelSequence = () => { sequenceToken += 1; stopAudio(); };
const toast = (message) => {
  const element = $("#toast");
  if (!element) return;
  element.textContent = message;
  element.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { element.hidden = true; }, 4200);
};
const playAudio = (url, button) => new Promise((resolve, reject) => {
  if (!url) { const error = new Error("这个音频还没有准备好。"); toast(error.message); reject(error); return; }
  stopAudio();
  const audio = new Audio(url);
  activeAudio = audio;
  if (button) { button.classList.add("is-playing"); button.setAttribute("aria-label", "正在播放，点按可重播"); }
  audio.onended = () => { if (button) button.classList.remove("is-playing"); if (activeAudio === audio) activeAudio = null; resolve(); };
  audio.onerror = () => { if (button) button.classList.remove("is-playing"); if (activeAudio === audio) activeAudio = null; const error = new Error("音频暂时无法播放，请检查本机音频文件。"); toast(error.message); reject(error); };
  audio.play().catch((error) => { if (button) button.classList.remove("is-playing"); if (activeAudio === audio) activeAudio = null; toast("浏览器需要你先点一下播放按钮，才能播放发音。"); reject(error); });
});
const audioButton = (url, label, extra = "") => {
  const button = create("button", "audio-button");
  button.type = "button";
  button.setAttribute("aria-label", `播放 ${label} 的发音`);
  button.innerHTML = `${icon("m8 5v14l11-7z")}<span>${extra || "听发音"}</span>`;
  button.addEventListener("click", () => { cancelSequence(); playAudio(url, button).catch(() => {}); });
  return button;
};
const svgSticker = (id) => `<svg viewBox="0 0 64 64" aria-hidden="true"><path d="M32 5 39 14l11-2 1 11 9 7-7 9 2 11-11 1-7 9-9-7-11 2-1-11-9-7 7-9-2-11 11-1z"/><path d="M23 32l6 6 13-14"/></svg>`;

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
  meter.textContent = `${stats.xp} XP`;
  const logout = create("button", "logout-button", "退出");
  logout.type = "button";
  logout.addEventListener("click", async () => { await request("/api/logout", { method: "POST" }); location.assign("/"); });
  bar.append(profile, meter, logout);
  return stats;
}

function setNavState() {
  const active = page === "practice" && document.body.dataset.mode === "free" ? "practice" : page;
  document.querySelectorAll("[data-nav]").forEach((link) => link.classList.toggle("active", link.dataset.nav === active));
}

async function initLogin() {
  const names = await request("/api/accounts");
  $("#accounts").replaceChildren(...names.map((name) => Object.assign(document.createElement("option"), { value: name })));
  $("#login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    button.disabled = true; button.textContent = "正在进入…";
    try {
      await request("/api/login", { method: "POST", body: JSON.stringify({ nickname: $("#login-name").value, pin: $("#login-pin").value }) });
      location.assign("/home");
    } catch (error) { $("#login-message").textContent = error.message; }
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
  const [stats, plan] = await Promise.all([refreshAccountBar(), request("/api/days")]);
  const summary = $("#home-summary");
  summary.replaceChildren();
  const copy = create("div", "hero-copy");
  copy.append(create("p", "eyebrow", `你好，${stats.nickname}`), create("h1", "", stats.completedDays ? "今天再走一步吧。" : "从第一步开始吧。"),
              create("p", "", stats.weakPhonemes.length ? `先留意 /${stats.weakPhonemes.join("/ · /")}/ 这些声音。` : "完成练习后，这里会帮你找到需要多听几次的声音。"));
  const ring = create("div", "mastery-ring");
  const percent = Math.round(stats.masteredPhonemes.length / 44 * 100);
  ring.style.setProperty("--progress", `${percent * 3.6}deg`);
  ring.innerHTML = `<strong>${stats.masteredPhonemes.length}</strong><span>/ 44 音素</span>`;
  summary.append(copy, ring);
  $("#course-summary").textContent = `${plan.meta.sourceWordCount} 个教材词 · 已掌握 ${stats.masteredPhonemes.length} 个音素`;
  const grid = $("#day-grid");
  grid.replaceChildren(...plan.days.map((day) => {
    const link = create("a", "day-card");
    link.href = `/practice/daily/${day.day}`;
    if (day.completedCount === day.questionCount) link.classList.add("complete");
    link.innerHTML = `<span>第 ${String(day.day).padStart(2, "0")} 天</span><strong>${day.completedCount}/${day.questionCount}</strong><small>${day.completedCount === day.questionCount ? "已完成" : day.completedCount ? "继续" : "开始"}</small>`;
    link.addEventListener("focus", () => renderDayDetail(day));
    link.addEventListener("mouseenter", () => renderDayDetail(day));
    return link;
  }));
  const next = plan.days.find((day) => day.completedCount < day.questionCount) || plan.days.at(-1);
  renderDayDetail(next);
  $("#continue-course").href = `/practice/daily/${next.day}`;

  function renderDayDetail(day) {
    const detail = $("#day-detail");
    detail.replaceChildren();
    const info = create("div");
    info.append(create("p", "eyebrow", `第 ${String(day.day).padStart(2, "0")} 天`), create("h3", "", day.completedCount === day.questionCount ? "今天的训练已经完成" : "辨音、选词和填空"), create("p", "muted", `已完成 ${day.completedCount} / ${day.questionCount} 题`));
    const facts = create("div", "type-facts");
    ["辨音 8", "选词 8", "填空 8"].forEach((text) => facts.append(create("span", "", text)));
    const start = create("a", "button button-primary", day.completedCount ? "继续训练" : "开始训练");
    start.href = `/practice/daily/${day.day}`;
    detail.append(info, facts, start);
  }
}

async function initPractice() {
  await refreshAccountBar();
  const mode = document.body.dataset.mode;
  const day = Number(document.body.dataset.day);
  const state = { mode, day, index: 0, total: mode === "daily" ? 24 : 10, questions: [], submitted: false };
  if (mode === "daily") {
    const plan = await request("/api/days");
    const selected = plan.days.find((item) => item.day === day);
    state.total = selected.questionCount;
    state.index = selected.nextQuestionIndex ?? state.total;
  } else {
    const round = await request("/api/free/round", { method: "POST" });
    state.questions = round.questions;
    state.total = round.total;
  }
  const load = async () => {
    cancelSequence();
    if (state.index >= state.total) { renderRoundComplete(); return; }
    const question = mode === "daily" ? await request(`/api/days/${day}/questions/${state.index}`) : state.questions[state.index];
    state.question = question; state.submitted = false;
    $("#practice-progress").textContent = `${mode === "daily" ? `第 ${day} 天` : "自由训练"} · ${state.index + 1} / ${state.total}`;
    $("#progress-fill").style.width = `${state.index / state.total * 100}%`;
    renderQuestion(question);
    setTimeout(() => autoPlay(question), 120);
  };
  const renderQuestion = (question) => {
    const panel = $("#question-panel");
    panel.className = "surface question-panel";
    panel.replaceChildren();
    const kind = question.type === "odd_one_out" ? "辨音题 · 三选一" : question.type === "phoneme_to_word" ? "音标选词 · 三选一" : question.direction === "ipa_to_word" ? "看音标写单词" : "看单词写音标";
    panel.append(create("p", "eyebrow", kind), create("h1", "question-prompt", question.prompt));
    if (question.type === "phoneme_to_word") {
      const audio = audioButton(question.phonemeAudioUrl, `/${question.phoneme}/`, question.isExemplar ? `听示例：${question.exemplarWord}` : "听音素");
      panel.append(audio, create("p", "audio-note", question.isExemplar ? `示例发音：${question.exemplarWord}` : ""));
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
      if (question.type === "odd_one_out") button.append(create("span", "phoneme-label", `/${choice.focusPhoneme}/`));
      button.addEventListener("click", () => submit(choice.id, button));
      row.append(button, audioButton(choice.audioUrl, choice.label)); choices.append(row);
    });
    panel.append(choices);
  };
  const renderFill = (panel, question) => {
    const form = create("form", "fill-form");
    const label = create("label", "", question.direction === "ipa_to_word" ? "写出你听懂的单词" : "写出完整 IPA 音标");
    label.htmlFor = "fill-answer";
    const line = create("div", "fill-line");
    const input = create("input"); input.id = "fill-answer"; input.autocomplete = "off"; input.spellcheck = false; input.required = true;
    input.placeholder = question.direction === "ipa_to_word" ? "例如：cat" : "例如：/kæt/";
    const button = create("button", "button button-primary", "提交答案"); button.type = "submit";
    line.append(input, button); form.append(label, line);
    form.addEventListener("submit", (event) => { event.preventDefault(); submit(input.value, null); });
    panel.append(form); setTimeout(() => input.focus(), 0);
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
      const result = await request("/api/answers", { method: "POST", body: JSON.stringify({ questionId: state.question.id, answer }) });
      if (selected) selected.classList.add(result.correct ? "correct" : "wrong");
      renderFeedback(result);
    } catch (error) { toast(error.message); state.submitted = false; $("#question-panel").querySelectorAll("button, input").forEach((item) => { item.disabled = false; }); }
  };
  const renderFeedback = (result) => {
    const panel = $("#question-panel");
    panel.classList.add(result.correct ? "answer-correct" : "answer-wrong");
    const feedback = create("section", `feedback ${result.correct ? "feedback-correct" : "feedback-wrong"}`);
    const title = result.correct ? "答对了，听得很认真！" : "这次先记住正确答案。";
    feedback.innerHTML = `${icon(result.correct ? "m5 12 4 4 10-10" : "m8 8 8 8m0-8-8 8")}<div><strong>${title}</strong><span>${result.correct ? (result.xpAwarded ? `+${result.xpAwarded} XP` : "这题已经拿过经验啦") : `正确答案：${result.correctAnswer}`}</span></div>`;
    const next = create("button", "button button-primary", state.index + 1 === state.total ? "完成本轮" : "下一题");
    next.type = "button"; next.addEventListener("click", () => { state.index += 1; load(); }); feedback.append(next);
    panel.append(feedback); next.focus();
    if (result.newStickers.length) toast(`获得新贴纸：${result.newStickers.map((item) => item.title).join("、")}`);
  };
  const renderRoundComplete = () => {
    const panel = $("#question-panel"); panel.className = "surface question-panel round-complete"; panel.replaceChildren();
    panel.innerHTML = `${icon("m5 12 4 4 10-10")}<p class="eyebrow">本轮完成</p><h1>${mode === "daily" ? "今天的训练完成了！" : "这一轮自由训练完成了！"}</h1><p>休息一下，明天再回来听一听新的声音。</p>`;
    const actions = create("div", "complete-actions");
    const home = create("a", "button button-secondary", "回学习首页"); home.href = "/home"; actions.append(home);
    if (mode === "free") { const again = create("a", "button button-primary", "再练 10 题"); again.href = "/practice/free"; actions.append(again); }
    panel.append(actions);
  };
  window.addEventListener("pagehide", cancelSequence, { once: true });
  load();
}

async function initLibrary() {
  await refreshAccountBar();
  const phonemes = await request("/api/library/phonemes");
  const select = $("#word-phoneme");
  phonemes.forEach((item) => select.append(Object.assign(document.createElement("option"), { value: item.phoneme, textContent: `/${item.phoneme}/` })));
  const renderPhonemes = () => {
    const container = $("#phoneme-library"); container.replaceChildren();
    ["元音", "辅音"].forEach((kind) => {
      const section = create("section", "phoneme-group"); section.append(create("h2", "", `${kind} · ${phonemes.filter((item) => item.kind === kind).length} 个`));
      const grid = create("div", "phoneme-grid");
      phonemes.filter((item) => item.kind === kind).forEach((item) => {
        const card = create("article", `phoneme-card ${item.status === "已掌握" ? "mastered" : ""}`);
        card.append(create("strong", "", `/${item.phoneme}/`), create("span", "", item.status), create("small", "", `${item.example} ${item.exampleIpa}`), audioButton(item.audioUrl, `/${item.phoneme}/`, "听示例"));
        grid.append(card);
      }); section.append(grid); container.append(section);
    });
  };
  const renderWords = async (pageNumber = 1) => {
    const params = new URLSearchParams({ q: $("#word-search").value, grade: $("#word-grade").value, phoneme: select.value, page: pageNumber, pageSize: 30 });
    const data = await request(`/api/library/words?${params}`);
    $("#word-count").textContent = `找到 ${data.total} 个词条`;
    const results = $("#word-results"); results.replaceChildren(...data.items.map((item) => {
      const row = create("article", "word-row"); const main = create("div"); main.append(create("strong", "", item.word), create("span", "ipa", item.ipa), create("span", "meaning", item.meaning));
      const tags = create("div", "word-tags"); tags.append(create("span", "", ` ${item.grades.map((grade) => `${grade} 年级`).join(" · ")} `), audioButton(item.audioUrl, item.word)); row.append(main, tags); return row;
    }));
    const nav = $("#word-pagination"); nav.replaceChildren();
    const previous = create("button", "button button-secondary", "上一页"); previous.disabled = data.page === 1; previous.addEventListener("click", () => renderWords(data.page - 1));
    const next = create("button", "button button-secondary", "下一页"); next.disabled = data.page === data.pages; next.addEventListener("click", () => renderWords(data.page + 1));
    nav.append(previous, create("span", "", `第 ${data.page} / ${data.pages} 页`), next);
  };
  renderPhonemes(); renderWords();
  $("#word-filters").addEventListener("submit", (event) => { event.preventDefault(); renderWords(1); });
  document.querySelectorAll("[data-library-tab]").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll("[data-library-tab]").forEach((item) => { item.classList.toggle("active", item === tab); item.setAttribute("aria-selected", item === tab ? "true" : "false"); });
    const wordTab = tab.dataset.libraryTab === "words"; $("#phoneme-library").hidden = wordTab; $("#word-library").hidden = !wordTab;
  }));
}

async function initRewards() {
  await refreshAccountBar();
  const data = await request("/api/rewards"); const { stats } = data;
  const summary = $("#reward-summary"); summary.replaceChildren();
  const progress = stats.nextThreshold ? Math.round((stats.xp - stats.threshold) / (stats.nextThreshold - stats.threshold) * 100) : 100;
  const primary = create("article", "surface level-card"); primary.innerHTML = `<p class="eyebrow">当前称号</p><h2>${stats.title}</h2><strong>${stats.xp} XP</strong><div class="xp-track"><span style="width:${progress}%"></span></div><p>${stats.nextThreshold ? `距离下个称号还差 ${stats.remainingXp} XP` : "已达到最高称号"}</p>`;
  summary.append(primary, statCard("已掌握音素", `${stats.masteredPhonemes.length} / 44`), statCard("累计作答", stats.totalAnswers), statCard("正确率", `${stats.accuracy}%`));
  const unlocked = data.stickers.filter((item) => item.unlockedAt);
  $("#sticker-count").textContent = `已收集 ${unlocked.length} / ${data.stickers.length}`;
  $("#sticker-grid").replaceChildren(...data.stickers.map((item) => { const card = create("article", `sticker ${item.unlockedAt ? "unlocked" : "locked"}`); card.innerHTML = `${svgSticker(item.id)}<strong>${item.title}</strong><span>${item.description}</span>`; return card; }));
  $("#mastery-grid").replaceChildren(...stats.mastery.map((item) => { const card = create("article", `mastery-card ${item.status === "已掌握" ? "mastered" : ""}`); card.innerHTML = `<strong>/${item.phoneme}/</strong><span>${item.status}</span><div><i style="width:${item.progress}%"></i></div><small>${item.correct} / 5 次答对</small>`; return card; }));
}

async function initParent() {
  const panel = $("#parent-panel");
  const render = async () => {
    const status = await request("/api/admin/status"); panel.replaceChildren();
    if (!status.verified) {
      const form = create("form"); form.innerHTML = `<p class="eyebrow">管理验证</p><h2>输入管理 PIN</h2><label for="admin-pin">四位管理 PIN</label><input id="admin-pin" type="password" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" required placeholder="仅家长或老师填写"><button class="button button-primary button-wide" type="submit">验证并继续</button><p class="form-message" aria-live="polite"></p>`;
      form.addEventListener("submit", async (event) => { event.preventDefault(); try { await request("/api/admin/session", { method: "POST", body: JSON.stringify({ pin: $("#admin-pin").value }) }); render(); } catch (error) { form.querySelector(".form-message").textContent = error.message; } }); panel.append(form);
    } else {
      const form = create("form"); form.innerHTML = `<p class="eyebrow">已完成验证</p><h2>新建学习者</h2><p class="muted">学习者日常只需要昵称和自己的四位 PIN。</p><label for="create-name">昵称</label><input id="create-name" maxlength="16" required placeholder="例如：小米"><label for="create-pin">学习者 PIN</label><input id="create-pin" type="password" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" required placeholder="四位数字"><button class="button button-primary button-wide" type="submit">创建学习者账户</button><p class="form-message" aria-live="polite"></p><button class="text-button" type="button">结束本次管理</button>`;
      form.addEventListener("submit", async (event) => { event.preventDefault(); try { const account = await request("/api/admin/accounts", { method: "POST", body: JSON.stringify({ nickname: $("#create-name").value, pin: $("#create-pin").value }) }); form.querySelector(".form-message").textContent = `已创建 ${account.nickname}，现在可以返回登录。`; form.reset(); } catch (error) { form.querySelector(".form-message").textContent = error.message; } });
      form.querySelector(".text-button").addEventListener("click", async () => { await request("/api/admin/session", { method: "DELETE" }); render(); }); panel.append(form);
    }
  };
  render();
}

if (page !== "login" && page !== "parent") { setNavState(); refreshAccountBar().catch(() => location.assign("/")); }
if (page === "login") initLogin();
if (page === "home") initHome();
if (page === "practice") initPractice();
if (page === "library") initLibrary();
if (page === "rewards") initRewards();
if (page === "parent") initParent();
