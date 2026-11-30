"use strict";

function setupPracticeDay() {
  const panel = document.querySelector("#practice-day");
  const date = document.querySelector("#practice-date");
  const entries = document.querySelector("#practice-entries");
  const note = document.querySelector("#practice-note");
  const generate = document.querySelector("#practice-generate");
  const message = document.querySelector("#practice-status");
  const dayFormat = new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Shanghai"});
  const clock = new Intl.DateTimeFormat("zh-CN", {timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit"});
  let request = 0;
  let generating = false;
  let followToday = true;
  panel.hidden = false;
  date.value = dayFormat.format(new Date());

  async function refresh() {
    if (!panel.open) return;
    const ticket = ++request;
    if (followToday) date.value = dayFormat.format(new Date());
    generate.disabled = true;
    try {
      const data = await requestJson("practice/day?day=" + encodeURIComponent(date.value));
      if (ticket !== request) return;
      entries.replaceChildren();
      for (const row of data.entries) {
        const item = document.createElement("li");
        const stamp = item.appendChild(document.createElement("small"));
        const summary = row.user_text === "🎙 语音通话";
        stamp.textContent = clock.format(new Date(row.created_at)) + " · " + (summary ? "通话纪要" : row.voice ? "语音" : "文字");
        for (const line of summary ? [row.assistant_text] : ["你 · " + row.user_text, "Nora · " + row.assistant_text]) {
          item.appendChild(document.createElement("p")).textContent = line;
        }
        entries.append(item);
      }
      document.querySelector("#practice-log summary").textContent = "当日对话流水（" + data.entries.length + " 条）";
      document.querySelector("#practice-review-title").textContent = date.value === dayFormat.format(new Date()) ? "今日知识点" : "当日知识点";
      note.replaceChildren();
      if (data.review) renderMarkdown(note, data.review.note);
      const fresh = data.review?.through_id === data.revision;
      generate.textContent = generating ? "正在整理…" : fresh ? "知识点已更新" : data.review ? "更新知识点" : "整理知识点";
      generate.disabled = generating || !data.entries.length || fresh;
      message.textContent = !data.entries.length ? "这一天还没有练习记录。" : data.review && !fresh ? "有新的练习可以整理。" : "";
    } catch (error) {
      if (ticket === request) message.textContent = "无法读取练习记录。" + error.message;
    }
  }
  date.addEventListener("change", () => {
    followToday = !date.value || date.value === dayFormat.format(new Date());
    entries.replaceChildren();
    note.replaceChildren();
    refresh();
  });
  panel.addEventListener("toggle", refresh);
  generate.addEventListener("click", async () => {
    const key = date.value;
    generating = generate.disabled = true;
    generate.textContent = "正在整理…";
    message.textContent = "";
    let failure = "";
    try {
      await requestJson("practice/review", {day: key});
    } catch (error) {
      failure = "知识点整理失败，可重试。" + error.message;
    } finally {
      generating = false;
      await refresh();
      if (failure && date.value === key) message.textContent = failure;
    }
  });
  return refresh;
}

function setupPracticeCaptions() {
  const box = document.querySelector("#voice-captions");
  const lines = document.querySelector("#caption-lines");
  const status = document.querySelector("#caption-status");
  const rows = new Map();
  function reset() {
    box.hidden = false;
    rows.clear();
    lines.replaceChildren();
    status.textContent = "等待第一句话…";
  }
  function show(id, speaker, value) {
    if (!value) return;
    const follow = lines.scrollHeight - lines.scrollTop - lines.clientHeight < 32;
    let row = rows.get(id);
    if (!row) {
      row = document.createElement("article");
      for (const label of ["你", "Nora"]) {
        const block = row.appendChild(document.createElement("div"));
        block.hidden = true;
        block.appendChild(document.createElement("small")).textContent = label;
        block.appendChild(document.createElement("p"));
      }
      rows.set(id, row);
      lines.append(row);
    }
    const block = row.children[speaker === "user" ? 0 : 1];
    block.hidden = false;
    block.lastElementChild.textContent = value;
    if (follow) lines.scrollTop = lines.scrollHeight;
  }
  return {reset, show, status};
}
