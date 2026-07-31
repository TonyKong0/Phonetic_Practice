const state = { day: 1, index: 0, count: 24, question: null, plan: null };
const $ = (selector) => document.querySelector(selector);
const show = (selector, visible) => { $(selector).hidden = !visible; };
const request = async (url, options = {}) => {
  const response = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  if (response.status === 204) return null;
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "操作未完成，请重试。");
  return data;
};
const play = (url) => { if (url) new Audio(url).play().catch(() => {}); };

async function refreshAccounts() {
  const names = await request("/api/accounts");
  $("#accounts").replaceChildren(...names.map((name) => Object.assign(document.createElement("option"), { value: name })));
}
async function refreshStats() {
  const stats = await request("/api/stats");
  $("#profile").textContent = `${stats.nickname} · Lv${stats.level}`;
  const values = [["已完成", stats.totalAnswers], ["正确率", `${stats.accuracy}%`], ["已掌握音素", stats.masteredPhonemes.length], ["需要巩固", stats.weakPhonemes.join(" · ") || "暂无"]];
  $("#stats").replaceChildren(...values.map(([label, value]) => {
    const item = document.createElement("div"); item.className = "stat";
    const strong = document.createElement("strong"); strong.textContent = value;
    const span = document.createElement("span"); span.textContent = label;
    item.append(strong, span); return item;
  }));
}
async function refreshPlan() {
  state.plan = await request("/api/days");
  state.count = state.plan.meta.questionsPerDay;
  $("#plan-summary").textContent = `${state.plan.meta.sourceWordCount} 个教材词条 · ${state.plan.meta.coveredPhonemes.length} 个音素`;
  $("#day-grid").replaceChildren(...state.plan.days.map((day) => {
    const button = document.createElement("button"); button.type = "button"; button.className = "day-button";
    if (day.day === state.day) button.classList.add("active");
    if (day.completedCount === day.questionCount) button.classList.add("complete");
    button.innerHTML = `<span>DAY ${String(day.day).padStart(2, "0")}</span><strong>${day.completedCount}/${day.questionCount}</strong>`;
    button.onclick = () => selectDay(day.day); return button;
  }));
  selectDay(state.day, false);
}
function selectDay(dayNumber, rerender = true) {
  state.day = dayNumber;
  const day = state.plan.days.find((item) => item.day === dayNumber);
  $("#selected-day-label").textContent = `DAY ${String(dayNumber).padStart(2, "0")}`;
  $("#selected-day-title").textContent = day.completedCount === day.questionCount ? "本日训练已完成" : "辨音、选词与填空";
  $("#selected-day-progress").textContent = `已完成 ${day.completedCount} / ${day.questionCount} 题`;
  $("#start-day").textContent = day.completedCount ? "继续本日训练" : "开始本日训练";
  if (rerender) refreshPlan();
}
async function enterHome() {
  show("#entry", false); show("#practice", false); show("#home", true); show("#profile", true); show("#logout", true);
  await Promise.all([refreshStats(), refreshPlan()]); $("#main").focus();
}
function makeAudioButton(url, label) {
  const button = document.createElement("button"); button.type = "button"; button.className = "choice-audio";
  button.setAttribute("aria-label", `播放 ${label} 的发音`); button.textContent = "▶"; button.onclick = () => play(url); return button;
}
function renderChoices(question) {
  const container = $("#choices"); container.replaceChildren();
  question.choices.forEach((choice) => {
    const row = document.createElement("div"); row.className = "choice-row";
    const button = document.createElement("button"); button.type = "button"; button.className = "choice"; button.dataset.value = choice.id;
    const label = document.createElement("strong"); label.textContent = choice.label;
    button.append(label);
    if (question.type === "odd_one_out") { const sound = document.createElement("span"); sound.textContent = `/${choice.focusPhoneme}/`; button.append(sound); }
    button.onclick = () => submitAnswer(choice.id, button); row.append(button, makeAudioButton(choice.audioUrl, choice.label)); container.append(row);
  });
}
async function nextQuestion() {
  if (state.index >= state.count) return enterHome();
  const question = await request(`/api/days/${state.day}/questions/${state.index}`); state.question = question;
  $("#round-label").textContent = `第 ${state.day} 天`; $("#round-progress").textContent = `${state.index + 1} / ${state.count}`;
  $("#progress-fill").style.width = `${(state.index / state.count) * 100}%`;
  $("#question-kind").textContent = question.type === "odd_one_out" ? "辨音题 · 三选一" : question.type === "phoneme_to_word" ? "音标选单词 · 三选一" : question.direction === "ipa_to_word" ? "看音标写单词" : "看单词写音标";
  $("#question-prompt").textContent = question.prompt; show("#feedback", false); show("#fill-form", question.type === "fill");
  show("#choices", question.type !== "fill"); show("#audio-prompt", question.type !== "odd_one_out");
  if (question.type === "phoneme_to_word") { $("#audio-label").textContent = `/${question.phoneme}/`; $("#audio-prompt").onclick = () => play(question.phonemeAudioUrl); renderChoices(question); }
  else if (question.type === "odd_one_out") renderChoices(question);
  else { $("#audio-label").textContent = question.direction === "ipa_to_word" ? question.ipa : question.word; $("#audio-prompt").onclick = () => play(question.audioUrl); $("#fill-answer").value = ""; setTimeout(() => $("#fill-answer").focus(), 0); }
  $("#question-prompt").focus();
}
async function submitAnswer(answer, button) {
  document.querySelectorAll(".choice, .choice-audio, #fill-form button").forEach((item) => { item.disabled = true; });
  const result = await request("/api/answers", { method: "POST", body: JSON.stringify({ questionId: state.question.id, answer }) });
  if (button) button.classList.add(result.correct ? "correct" : "wrong");
  $("#feedback-title").textContent = result.correct ? "回答正确" : "这题需要再记一次";
  $("#feedback-answer").textContent = `正确答案：${result.correctAnswer}`; show("#feedback", true); $("#next-question").focus();
}

$("#login-form").onsubmit = async (event) => { event.preventDefault(); try { await request("/api/login", { method: "POST", body: JSON.stringify({ nickname: $("#login-name").value, pin: $("#login-pin").value }) }); await enterHome(); } catch (error) { $("#login-message").textContent = error.message; } };
$("#create-form").onsubmit = async (event) => { event.preventDefault(); try { await request("/api/admin/accounts", { method: "POST", body: JSON.stringify({ nickname: $("#create-name").value, pin: $("#create-pin").value, adminPin: $("#admin-pin").value }) }); $("#create-message").textContent = "账户已创建，请返回登录。"; refreshAccounts(); } catch (error) { $("#create-message").textContent = error.message; } };
$("#show-create").onclick = () => { show("#login-form", false); show("#create-form", true); };
$("#show-login").onclick = () => { show("#create-form", false); show("#login-form", true); };
$("#start-day").onclick = () => { const day = state.plan.days.find((item) => item.day === state.day); state.index = Math.min(day.completedCount, state.count - 1); show("#home", false); show("#practice", true); nextQuestion(); };
$("#fill-form").onsubmit = (event) => { event.preventDefault(); submitAnswer($("#fill-answer").value, null); };
$("#next-question").onclick = () => { state.index += 1; document.querySelectorAll("button").forEach((item) => { item.disabled = false; }); nextQuestion(); };
$("#leave-round").onclick = enterHome; $("#brand-home").onclick = () => { if (!$("#profile").hidden) enterHome(); };
$("#logout").onclick = async () => { await request("/api/logout", { method: "POST" }); show("#home", false); show("#practice", false); show("#profile", false); show("#logout", false); show("#entry", true); refreshAccounts(); };
refreshAccounts();
