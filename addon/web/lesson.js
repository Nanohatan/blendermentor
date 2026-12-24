// SPDX-License-Identifier: GPL-3.0-or-later
(() => {
  const panel = document.querySelector("#lesson");
  const toggle = document.querySelector("#lessonToggle");
  const file = document.querySelector("#lessonFile");
  const body = document.querySelector("#lessonBody");
  const error = document.querySelector("#lessonError");
  let revision, pending = false, sequence = 0;

  async function request(action, payload) {
    if (pending && action === "status") return;
    const ticket = ++sequence;
    pending = true;
    const poll = action === "status";
    if (!poll) error.textContent = "";
    try {
      if (!poll && revision === undefined) {
        // Every change must name the revision it was based on (If-Match).
        const current = await fetch("/api/lesson/status");
        revision = (await current.json()).revision;
      }
      const headers = {"Content-Type": "application/json", "If-Match": '"' + revision + '"'};
      const response = await fetch("/api/lesson/" + action,
        poll ? {} : {method: "POST", headers, body: payload});
      const data = await response.json();
      if (ticket !== sequence) return;
      if (!response.ok) throw new Error(data.error);
      if (!poll || revision !== data.revision) render(data);
      revision = data.revision;
    } catch (e) {
      if (ticket === sequence) error.textContent = e.message;
    } finally {
      if (ticket === sequence) pending = false;
    }
  }

  function render(data) {
    body.replaceChildren();
    function add(tag, text = "") {
      const el = document.createElement(tag);
      el.textContent = text;
      body.append(el);
      return el;
    }
    function button(label, action, value) {
      const el = add("button", label);
      el.onclick = () => request(action, JSON.stringify(value));
      return el;
    }
    const {state, steps, index, done} = data;
    file.disabled = state === "running" || state === "paused";
    if (state === "idle") return;
    add("h2", data.title);
    if (state === "ready" || state === "completed") {
      if (state === "completed") add("h3", "全ステップ完了");
      data.objectives.forEach(goal => add("p", goal));
      button(state === "ready" ? "開始" : "再挑戦", "start").className = "primary";
    } else {
      add("p", done.length + " / " + steps.length + " 完了");
      const progress = add("progress");
      progress.max = steps.length;
      progress.value = done.length;
      if (state === "paused") {
        button("再開", "resume");
      } else {
        const select = add("select");
        select.setAttribute("aria-label", "ステップ");
        steps.forEach((title, i) => select.add(new Option(
          (done.includes(i) ? "✓ " : "") + (i + 1) + ". " + title, i)));
        select.value = index;
        select.onchange = () => request("select", select.value);
        add("h3", data.instruction);
        add("code", data.shortcut.join(" → "));
        if (data.explanation) add("p", data.explanation);
        data.hints.forEach(h => add("p", "ヒント　" + h));
        if (data.more) button("ヒント", "hint");
        add("button", "読み上げ").onclick = () =>
          speakStep({instruction:data.instruction, description:data.explanation}, index, true);
        add("hr");
        if (index) button("前へ", "select", index - 1);
        if (index + 1 < steps.length) button("次へ", "select", index + 1);
        button("完了して次へ", "complete-step").className = "primary";
        button("中断", "pause");
      }
    }
    button("終了", "stop");
  }

  file.onchange = () => {
    const selected = file.files[0];
    file.value = "";
    if (selected) request("load", selected);
  };
  toggle.onclick = () => {
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? "レッスン" : "チャットへ";
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) request("status");
  };
  setInterval(() => { if (!panel.hidden) request("status"); }, 700);
})();
