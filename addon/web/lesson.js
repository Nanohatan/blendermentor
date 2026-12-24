// SPDX-License-Identifier: GPL-3.0-or-later
(() => {
  const panel = document.querySelector("#lesson");
  const toggle = document.querySelector("#lessonToggle");
  const file = document.querySelector("#lessonFile");
  const body = document.querySelector("#lessonBody");
  const error = document.querySelector("#lessonError");
  const connection = document.querySelector("#lessonConnection");
  const video = document.querySelector("#lessonVideo");
  const TIMEOUT_MS = 8000;
  const STATUS = "/api/lesson/status";
  // shown: the version tag ("<session>.<revision>") of the rendered view, sent
  // as If-Match with every change. The session part changes when Blender
  // restarts, so a view from an earlier run never matches a new lesson.
  // busy: a change is in flight; further clicks are ignored until it settles.
  // sequence: bumped by each change so a poll that started earlier is dropped.
  // shownFeedback: feedback_seq of the rendered view. Scene judgements change
  // it without changing the revision, so they never make a click stale.
  // checkBox: the rendered check of the current step, refreshed in place.
  let checkBox;
  let shown, shownFeedback, busy = false, polling = false, sequence = 0, fileLocked = false, fileBase;
  const tagOf = data => data.session + "." + data.revision;

  async function fetchJSON(url, options = {}) {
    // The timeout covers the whole exchange: headers and body.
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let response, data;
    try {
      response = await fetch(url, {...options, signal: controller.signal});
      try {
        data = await response.json();
      } catch (e) {
        if (e && e.name === "AbortError") throw e;
        data = undefined;  // not JSON
      }
    } catch (e) {
      throw new Error(e && e.name === "AbortError"
        ? "Blenderから応答がありません" : "Blenderに接続できません");
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      const failure = new Error((data && data.error)
        || "Blenderでエラーが起きました（" + response.status + "）");
      failure.code = data && data.code;
      throw failure;
    }
    if (!data || typeof data.revision !== "number" || typeof data.session !== "string") {
      throw new Error("Blenderからの応答を読み取れません");
    }
    return data;
  }

  function setBusy(flag) {
    busy = flag;
    panel.setAttribute("aria-busy", String(flag));
    body.querySelectorAll("button, select").forEach(el => { el.disabled = flag; });
    file.disabled = flag || fileLocked;
  }

  async function poll() {
    if (busy || polling) return;
    polling = true;
    const ticket = sequence;
    try {
      const data = await fetchJSON(STATUS);
      if (ticket !== sequence || busy) return;  // a change started meanwhile
      connection.textContent = "";
      if (shown !== tagOf(data)) {
        render(data);
      } else {
        if (shownFeedback !== data.feedback_seq) {
          // Only the judgement changed: refresh the check in place so focus,
          // an open step list and the buttons stay as they are.
          shownFeedback = data.feedback_seq;
          if (checkBox) fillCheck(checkBox, data);
        }
        renderVideo(data);  // rebuilds the video area after the view was hidden
      }
    } catch (e) {
      if (ticket === sequence) connection.textContent = e.message;
    } finally {
      polling = false;
    }
  }

  // Show the server's state while the view stays locked (busy), so nothing
  // can be sent from an outdated view in the meantime.
  async function resync() {
    try {
      render(await fetchJSON(STATUS));
      connection.textContent = "";
    } catch (e) {
      connection.textContent = e.message;
    }
  }

  async function act(action, payload) {
    if (busy) return;
    sequence++;
    setBusy(true);
    error.textContent = "";
    try {
      if (shown === undefined) {
        // The shown view is not tied to a revision (after a failure, or before
        // the first poll). Never apply a change to a state the user has not
        // seen: show the latest state and let them act again. Loading into an
        // empty session is the one change that cannot overwrite anything.
        const latest = await fetchJSON(STATUS);
        render(latest);
        if (!(action === "load" && latest.state === "idle")) {
          error.textContent = "最新の状態を表示しました。内容を確認してからもう一度操作してください";
          return;
        }
      }
      const data = await fetchJSON("/api/lesson/" + action, {
        method: "POST",
        headers: {"Content-Type": "application/json", "If-Match": '"' + shown + '"'},
        body: payload,
      });
      render(data);
    } catch (e) {
      error.textContent = e.code === "stale_revision"
        ? "ほかの画面で進捗が変わったため表示を更新しました。もう一度操作してください"
        : e.message;
      // After a timeout the change may still have been applied; after a
      // conflict the view is outdated. Either way the shown view is no longer
      // a known revision until the server's state has been rendered.
      shown = undefined;
      await resync();
    } finally {
      setBusy(false);
    }
  }

  function japaneseVoice() {
    const voices = window.speechSynthesis.getVoices();
    const isJapanese = v => v && (v.lang || "").toLowerCase().startsWith("ja");
    // Respect the voice chosen in settings when it can speak Japanese.
    if (typeof selectedVoice !== "undefined" && isJapanese(selectedVoice)) return selectedVoice;
    return voices.find(isJapanese) || (voices.length ? null : undefined);
  }

  function readAloud(data) {
    if (!window.speechSynthesis || typeof SpeechSynthesisUtterance === "undefined") {
      error.textContent = "このブラウザは読み上げに対応していません";
      return;
    }
    const voice = japaneseVoice();
    if (voice === null) {
      // Voices are listed but none speaks Japanese: an English voice would garble the text.
      error.textContent = "日本語の読み上げ音声が見つかりません。OSの設定で日本語の音声を追加してください";
      return;
    }
    const parts = ["ステップ" + (data.index + 1), data.instruction];
    if (data.explanation) parts.push(data.explanation);
    const utterance = new SpeechSynthesisUtterance(parts.join("。"));
    utterance.lang = "ja-JP";
    if (voice) utterance.voice = voice;  // undefined: voices not loaded yet, let lang decide
    if (typeof ttsRate === "number" && ttsRate > 0) utterance.rate = ttsRate;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  }

  // ---- Video (M3). The video area lives outside the body so redraws of the
  // same step (a hint, a judgement) leave a playing segment alone; moving to
  // another step, pausing or stopping empties it, which stops the player.
  // Only the 11-character ID and whole seconds reach the URLs built here.
  const VIDEO_ID = /^[A-Za-z0-9_-]{11}$/;
  let videoKey = "";

  function clockText(total) {
    const h = Math.floor(total / 3600), m = Math.floor(total / 60) % 60, s = total % 60;
    const two = n => String(n).padStart(2, "0");
    return h ? h + ":" + two(m) + ":" + two(s) : m + ":" + two(s);
  }

  function segmentOf(data) {
    const seg = data.segment;
    if (!Array.isArray(seg) || seg.length !== 2
        || !seg.every(n => typeof n === "number" && Number.isFinite(n) && n >= 0) || seg[0] >= seg[1]) {
      return null;
    }
    return [Math.floor(seg[0]), Math.ceil(seg[1])];
  }

  function renderVideo(data) {
    const id = data.state === "running" && typeof data.video_id === "string"
      && VIDEO_ID.test(data.video_id) ? data.video_id : null;
    const seg = id && segmentOf(data);
    const key = id ? [data.session, data.visit, id, data.index, seg].join("|") : "";
    if (key === videoKey) return;
    videoKey = key;
    video.replaceChildren();
    if (!id) return;
    const add = (tag, text = "") => {
      const el = document.createElement(tag);
      el.textContent = text;
      video.append(el);
      return el;
    };
    add("h3", seg ? "動画の該当場面 " + clockText(seg[0]) + "〜" + clockText(seg[1])
                  : "この手順に対応する動画の場面はありません");
    const status = add("p");
    status.setAttribute("aria-live", "polite");
    let frame;
    if (seg) {
      const play = add("button", "この場面を再生");
      play.onclick = () => {
        if (typeof navigator !== "undefined" && navigator.onLine === false) {
          status.textContent = "オフラインのため動画を再生できません。手順と採点はこのまま使えます";
          return;
        }
        status.textContent = "";
        if (frame) frame.remove();  // a new player restarts the segment from its start
        frame = document.createElement("iframe");
        frame.title = "動画の該当場面";
        frame.setAttribute("allow", "autoplay; encrypted-media; picture-in-picture; fullscreen");
        frame.setAttribute("referrerpolicy", "strict-origin-when-cross-origin");
        frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-presentation allow-popups");
        frame.src = "https://www.youtube-nocookie.com/embed/" + id + "?start=" + seg[0]
          + "&end=" + seg[1] + "&autoplay=1&rel=0";
        video.append(frame);
        play.textContent = "もう一度見る";
      };
    }
    const link = add("a", "YouTubeで開く");
    link.href = "https://www.youtube.com/watch?v=" + id + (seg ? "&t=" + seg[0] + "s" : "");
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    add("p", "再生できない場合（埋め込みが許可されていない動画など）は「YouTubeで開く」を使ってください。"
      + "手順と採点は動画なしでも進められます。").className = "lessonNote";
  }

  function render(data) {
    renderVideo(data);
    shown = tagOf(data);
    shownFeedback = data.feedback_seq;
    checkBox = undefined;
    body.replaceChildren();
    function add(tag, text = "") {
      const el = document.createElement(tag);
      el.textContent = text;
      body.append(el);
      return el;
    }
    function button(label, action, value) {
      const el = add("button", label);
      el.onclick = () => act(action, JSON.stringify(value));
      return el;
    }
    const {state, steps, index, done} = data;
    const auto = Array.isArray(data.auto) ? data.auto : [];
    const mark = i => done.includes(i) ? (auto.includes(i) ? "✓自動 " : "✓ ") : "";
    fileLocked = state === "running" || state === "paused";
    file.disabled = busy || fileLocked;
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
        add("p", "教材を読み込み直すには、先にレッスンを終了してください。");
        button("再開", "resume");
      } else {
        const select = add("select");
        select.setAttribute("aria-label", "ステップ");
        steps.forEach((title, i) => select.add(new Option(mark(i) + (i + 1) + ". " + title, i)));
        select.value = index;
        select.onchange = () => act("select", JSON.stringify(Number(select.value)));
        add("h3", data.instruction);
        add("code", data.shortcut.join(" → "));
        if (data.explanation) add("p", data.explanation);
        data.hints.forEach(h => add("p", "ヒント　" + h));
        if (data.more) button("ヒント", "hint");
        renderCheck(add, data);
        add("button", "読み上げ").onclick = () => readAloud(data);
        add("hr");
        if (index) button("前へ", "select", index - 1);
        if (index + 1 < steps.length) button("次へ", "select", index + 1);
        button("完了して次へ", "complete-step").className = "primary";
        button("中断", "pause");
      }
    }
    button("終了", "stop");
  }

  // Scene check of the current step: what is still wrong, or that Blender is
  // watching. A passed step completes on its own and the view moves on.
  function renderCheck(add, data) {
    checkBox = add("div");
    checkBox.className = "lessonCheck";
    checkBox.setAttribute("role", "status");
    fillCheck(checkBox, data);
  }

  function fillCheck(box, data) {
    box.replaceChildren();
    box.setAttribute("data-result", "");
    const line = text => {
      const p = document.createElement("p");
      p.textContent = text;
      box.append(p);
    };
    if (data.done.includes(data.index)) {
      line((data.auto || []).includes(data.index) ? "✓ 自動で確認済み" : "✓ 完了済み（手動）");
      return;
    }
    if (!data.graded) return;
    const fb = data.feedback;
    if (!fb) {
      line("Blenderの操作を確認しています…");
    } else if (fb.result === "pass") {
      line("✓ 条件を満たしました。確認が終わると次へ進みます");
    } else {
      box.setAttribute("data-result", fb.result);
      line(fb.result === "fail" ? "まだ条件を満たしていません" : "今は確認できません");
      fb.messages.forEach(line);
    }
  }

  // The file dialog can stay open while polling renders a newer state; the
  // chosen file must replace what was on screen when the dialog was opened.
  file.onclick = () => { fileBase = shown; };
  file.onchange = () => {
    const selected = file.files[0];
    file.value = "";
    if (!selected) return;
    if (fileBase !== shown) {
      error.textContent = "ファイルを選んでいる間に表示が更新されました。内容を確認してからもう一度選んでください";
      return;
    }
    act("load", selected);
  };
  function stopVideo() {
    videoKey = "";
    video.replaceChildren();
  }

  toggle.onclick = () => {
    panel.hidden = !panel.hidden;
    // Hidden, the view is not polled and cannot follow the lesson: stop the
    // segment now rather than let it play for a step the learner has left.
    if (panel.hidden) stopVideo();
    toggle.textContent = panel.hidden ? "レッスン" : "チャットへ";
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) poll();
  };
  setInterval(() => { if (!panel.hidden) poll(); }, 700);
})();
