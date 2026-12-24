// SPDX-License-Identifier: GPL-3.0-or-later
// node --test tests/js   (no dependencies; a tiny fake DOM drives addon/web/lesson.js)
import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../addon/web/lesson.js", import.meta.url), "utf8");
const flush = () => new Promise(resolve => setImmediate(resolve));

class Element {
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); }
  constructor(tag) {
    Object.assign(this, {tag, children: [], textContent: "", disabled: false, hidden: false,
                         attributes: {}, className: "", value: "", options: []});
  }
  append(child) { child.parent = this; this.children.push(child); }
  replaceChildren() { this.children = []; }
  setAttribute(name, value) { this.attributes[name] = value; }
  add(option) { this.options.push(option); }
  querySelectorAll(selector) {
    const tags = selector.split(",").map(s => s.trim());
    const found = [];
    const walk = el => el.children.forEach(c => { if (tags.includes(c.tag)) found.push(c); walk(c); });
    walk(this);
    return found;
  }
}

const RUNNING = {state: "running", revision: 3, session: "s1", title: "T", objectives: [], steps: ["a", "b", "c"],
                 index: 0, done: [], instruction: "立方体を選択", explanation: "説明", shortcut: ["S"],
                 hints: [], more: false};

function harness({voices = [], selectedVoice = null, online = true} = {}) {
  const elements = Object.fromEntries(
    ["lesson", "lessonToggle", "lessonFile", "lessonBody", "lessonError", "lessonConnection", "lessonVideo"]
      .map(id => [id, new Element(id)]));
  elements.lesson.hidden = true;
  const requests = [];
  const timers = [];
  const spoken = [];
  const intervals = [];
  const context = {
    document: {
      querySelector: sel => elements[sel.slice(1)],
      createElement: tag => new Element(tag),
    },
    Option: function (text, value) { this.text = text; this.value = value; },
    AbortController,
    setTimeout: (fn) => { timers.push(fn); return timers.length; },
    clearTimeout: () => {},
    setInterval: fn => { intervals.push(fn); return intervals.length; },
    selectedVoice,
    navigator: {onLine: online},
    ttsRate: 1.2,
    SpeechSynthesisUtterance: function (text) { this.text = text; },
    // Each request waits until the test resolves it.
    fetch: (url, options = {}) => new Promise((resolve, reject) => {
      const aborted = () => Object.assign(new Error("aborted"), {name: "AbortError"});
      const request = {url, options, reject,
        resolve: (status, data) => resolve({ok: status < 400, status, json: async () => data}),
        resolveText: (status, text) => resolve({ok: status < 400, status,
          json: async () => JSON.parse(text)}),
        // Headers arrive but the body never completes unless the request is aborted.
        resolveStalled: status => resolve({ok: status < 400, status, json: () => new Promise((_, fail) =>
          options.signal?.addEventListener("abort", () => fail(aborted())))}),
      };
      options.signal?.addEventListener("abort", () => reject(aborted()));
      requests.push(request);
    }),
  };
  context.window = {speechSynthesis: {getVoices: () => voices, cancel: () => {}, speak: u => spoken.push(u)}};
  vm.createContext(context);
  vm.runInContext(SOURCE, context);
  const open = async (status = RUNNING) => {
    elements.lessonToggle.onclick();
    requests.shift().resolve(200, status);
    await flush();
  };
  const buttons = () => elements.lessonBody.children.filter(c => c.tag === "button");
  const press = label => buttons().find(b => b.textContent === label).onclick();
  const pollNow = () => intervals.forEach(fn => fn());
  return {elements, requests, timers, spoken, open, buttons, press, pollNow};
}

test("a double click sends one change, with If-Match", async () => {
  const h = harness();
  await h.open();
  h.press("完了して次へ");
  h.press("完了して次へ");
  await flush();
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].options.headers["If-Match"], '"s1.3"');
  assert.ok(h.buttons().every(b => b.disabled), "buttons are disabled while sending");
  h.requests.shift().resolve(200, {...RUNNING, revision: 4, index: 1, done: [0]});
  await flush();
  assert.ok(h.buttons().every(b => !b.disabled));
  assert.equal(h.elements.lessonError.textContent, "");
});

test("a poll that started before a change cannot overwrite its result", async () => {
  const h = harness();
  await h.open();
  h.elements.lessonToggle.onclick();      // close
  h.elements.lessonToggle.onclick();      // reopen: starts a poll
  const stalePoll = h.requests.shift();
  h.press("完了して次へ");
  await flush();
  h.requests.shift().resolve(200, {...RUNNING, revision: 4, index: 1, done: [0]});
  await flush();
  stalePoll.resolve(200, {...RUNNING, revision: 3});
  await flush();
  assert.match(h.elements.lessonBody.children[0].textContent, /T/);
  assert.equal(h.elements.lessonBody.children.find(c => c.tag === "p").textContent, "1 / 3 完了");
});

test("a stale revision shows a message and re-reads the server state", async () => {
  const h = harness();
  await h.open();
  h.press("中断");
  await flush();
  h.requests.shift().resolve(412, {error: "進捗が変わりました", code: "stale_revision"});
  await flush();
  assert.match(h.elements.lessonError.textContent, /ほかの画面で進捗が変わった/);
  assert.equal(h.requests[0].url, "/api/lesson/status");
  h.requests.shift().resolve(200, {...RUNNING, revision: 9, state: "paused"});
  await flush();
  assert.ok(h.buttons().some(b => b.textContent === "再開"));
});

test("a hung change times out, unlocks the view and resynchronises", async () => {
  const h = harness();
  await h.open();
  h.press("中断");
  await flush();
  h.timers.at(-1)();                       // fire the abort timer
  await flush();
  assert.equal(h.elements.lessonError.textContent, "Blenderから応答がありません");
  assert.equal(h.requests.at(-1).url, "/api/lesson/status");
  assert.ok(h.buttons().every(b => b.disabled), "locked until the latest state is shown");
  h.requests.at(-1).resolve(200, {...RUNNING, revision: 5, state: "paused"});
  await flush();
  assert.ok(h.buttons().every(b => !b.disabled));
});

test("connection errors while polling stay out of the alert region", async () => {
  const h = harness();
  h.elements.lessonToggle.onclick();
  h.requests.shift().reject(new TypeError("Failed to fetch"));
  await flush();
  assert.equal(h.elements.lessonConnection.textContent, "Blenderに接続できません");
  assert.equal(h.elements.lessonError.textContent, "");
});

test("the first change without a known revision fetches it first", async () => {
  const h = harness();
  h.elements.lessonFile.files = [{name: "lesson.json"}];
  h.elements.lessonFile.onchange();
  await flush();
  assert.equal(h.requests[0].url, "/api/lesson/status");
  h.requests.shift().resolve(200, {state: "idle", revision: 7, session: "s1"});
  await flush();
  assert.equal(h.requests[0].options.headers["If-Match"], '"s1.7"');
});

test("read aloud uses a Japanese voice and Japanese text", async () => {
  const en = {lang: "en-US", name: "Samantha"}, ja = {lang: "ja-JP", name: "Kyoko"};
  const h = harness({voices: [en, ja], selectedVoice: en});
  await h.open();
  h.press("読み上げ");
  assert.equal(h.spoken.length, 1);
  assert.equal(h.spoken[0].lang, "ja-JP");
  assert.equal(h.spoken[0].voice, ja);
  assert.equal(h.spoken[0].text, "ステップ1。立方体を選択。説明");
  assert.equal(h.spoken[0].rate, 1.2);
});

test("read aloud keeps a chosen Japanese voice", async () => {
  const ja1 = {lang: "ja-JP", name: "Kyoko"}, ja2 = {lang: "ja-JP", name: "Otoya"};
  const h = harness({voices: [ja1, ja2], selectedVoice: ja2});
  await h.open();
  h.press("読み上げ");
  assert.equal(h.spoken[0].voice, ja2);
});

test("read aloud refuses to garble Japanese with a foreign voice", async () => {
  const h = harness({voices: [{lang: "en-US", name: "Samantha"}]});
  await h.open();
  h.press("読み上げ");
  assert.equal(h.spoken.length, 0);
  assert.match(h.elements.lessonError.textContent, /日本語の読み上げ音声が見つかりません/);
});

test("read aloud lets the browser pick by language before voices load", async () => {
  const h = harness({voices: []});
  await h.open();
  h.press("読み上げ");
  assert.equal(h.spoken[0].lang, "ja-JP");
  assert.equal(h.spoken[0].voice, undefined);
});

test("after a conflict, controls stay locked until the latest state is shown", async () => {
  const h = harness();
  await h.open();
  h.press("中断");
  await flush();
  h.requests.shift().resolve(412, {error: "進捗が変わりました", code: "stale_revision"});
  await flush();
  // The resync GET is still pending: a click on the outdated view must not send anything.
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].url, "/api/lesson/status");
  h.press("完了して次へ");
  await flush();
  assert.equal(h.requests.length, 1, "no change is sent from the outdated view");
  h.requests.shift().resolve(200, {...RUNNING, revision: 9, index: 2, done: [0, 1]});
  await flush();
  assert.ok(h.buttons().every(b => !b.disabled));
  h.press("完了して次へ");
  await flush();
  assert.equal(h.requests[0].options.headers["If-Match"], '"s1.9"');
});

test("a change without a shown revision only shows the latest state", async () => {
  const h = harness();
  await h.open();
  h.elements.lessonToggle.onclick();
  h.elements.lessonToggle.onclick();
  h.requests.shift().reject(new TypeError("Failed to fetch"));   // poll fails
  await flush();
  h.press("中断");                                             // view from revision 3 is still shown
  await flush();
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].options.method, "POST");          // revision 3 is known: allowed
  h.requests.shift().reject(new TypeError("Failed to fetch"));  // change fails: revision unknown now
  await flush();
  h.requests.shift().reject(new TypeError("Failed to fetch"));  // resync fails too
  await flush();
  h.press("完了して次へ");
  await flush();
  assert.equal(h.requests[0].url, "/api/lesson/status", "it re-reads instead of posting");
  h.requests.shift().resolve(200, {...RUNNING, revision: 12, index: 4, done: [0, 1, 2, 3]});
  await flush();
  assert.equal(h.requests.length, 0, "nothing is posted against an unseen revision");
  assert.match(h.elements.lessonError.textContent, /最新の状態を表示しました/);
});

test("a stalled response body times out and is not treated as success", async () => {
  const h = harness();
  await h.open();
  h.press("中断");
  await flush();
  const pending = h.requests.shift();
  // Headers arrive, the body never does.
  pending.resolveStalled(200);
  await flush();
  h.timers.at(-1)();
  await flush();
  assert.equal(h.elements.lessonError.textContent, "Blenderから応答がありません");
  h.requests.shift().resolve(200, {...RUNNING, revision: 5});
  await flush();
  assert.ok(h.buttons().every(b => !b.disabled));
});

test("a 200 response that is not lesson JSON is an error", async () => {
  const h = harness();
  h.elements.lessonToggle.onclick();
  h.requests.shift().resolveText(200, "<html>");
  await flush();
  assert.match(h.elements.lessonConnection.textContent, /応答を読み取れません/);
  h.requests.splice(0);
  h.elements.lessonToggle.onclick();
  h.elements.lessonToggle.onclick();
  h.requests.shift().resolve(200, {state: "idle"});            // no revision
  await flush();
  assert.match(h.elements.lessonConnection.textContent, /応答を読み取れません/);
});

test("a Blender restart with the same revision number still refreshes the view", async () => {
  const h = harness();
  await h.open();
  h.elements.lessonToggle.onclick();
  h.elements.lessonToggle.onclick();
  h.requests.shift().resolve(200, {...RUNNING, session: "s2", instruction: "別の教材"});
  await flush();
  assert.ok(h.elements.lessonBody.children.some(c => c.textContent === "別の教材"));
  h.press("中断");
  await flush();
  assert.equal(h.requests[0].options.headers["If-Match"], '"s2.3"');
});

test("a file chosen after the view changed is not loaded", async () => {
  const h = harness();
  await h.open({state: "ready", revision: 4, session: "s1", title: "A", objectives: [], steps: ["a"],
                index: 0, done: []});
  h.elements.lessonFile.onclick();                       // dialog opens on lesson A
  h.elements.lessonToggle.onclick();
  h.elements.lessonToggle.onclick();
  h.requests.shift().resolve(200, {state: "ready", revision: 6, session: "s1", title: "B",
                                   objectives: [], steps: ["b"], index: 0, done: []});
  await flush();                                         // another view replaced it with B
  h.elements.lessonFile.files = [{name: "c.json"}];
  h.elements.lessonFile.onchange();
  await flush();
  assert.equal(h.requests.length, 0, "C must not replace B unseen");
  assert.match(h.elements.lessonError.textContent, /表示が更新されました/);
  h.elements.lessonFile.onclick();
  h.elements.lessonFile.files = [{name: "c.json"}];
  h.elements.lessonFile.onchange();
  await flush();
  assert.equal(h.requests[0].options.headers["If-Match"], '"s1.6"');
});

// M2-05: scene judgements change feedback_seq without changing the revision.
const GRADED = {...RUNNING, graded: true, auto: [], feedback_seq: 1, feedback: null};
const texts = el => el.children.flatMap(c => [c.textContent, ...texts(c)]);
const reopen = h => { h.elements.lessonToggle.onclick(); h.elements.lessonToggle.onclick(); };

test("new feedback is shown though the revision did not change", async () => {
  const h = harness();
  await h.open(GRADED);
  assert.ok(texts(h.elements.lessonBody).includes("Blenderの操作を確認しています…"));
  reopen(h);
  h.requests.shift().resolve(200, {...GRADED, feedback_seq: 2,
    feedback: {result: "fail", messages: ["条件に合うオブジェクトが3個です（必要: 4個）"]}});
  await flush();
  const shown = texts(h.elements.lessonBody);
  assert.ok(shown.includes("まだ条件を満たしていません"));
  assert.ok(shown.includes("条件に合うオブジェクトが3個です（必要: 4個）"));
  h.press("完了して次へ");                    // the click still carries the same revision
  await flush();
  assert.equal(h.requests.at(-1).options.headers["If-Match"], '"s1.3"');
});

test("feedback text is inserted as text, not markup", async () => {
  const h = harness();
  await h.open({...GRADED, feedback: {result: "fail", messages: ["<img src=x onerror=alert(1)>"]}});
  assert.ok(texts(h.elements.lessonBody).includes("<img src=x onerror=alert(1)>"));
});

test("auto and manual completions are marked differently", async () => {
  const h = harness();
  await h.open({...GRADED, index: 0, done: [0, 1], auto: [0]});
  const select = h.elements.lessonBody.children.find(c => c.tag === "select");
  assert.deepEqual(select.options.map(o => o.text), ["✓自動 1. a", "✓ 2. b", "3. c"]);
  assert.ok(texts(h.elements.lessonBody).includes("✓ 自動で確認済み"));
});

test("a manual step shows no check box", async () => {
  const h = harness();
  await h.open({...GRADED, graded: false});
  assert.ok(!texts(h.elements.lessonBody).some(t => t.includes("確認しています")));
});

test("a new judgement refreshes only the check, keeping the controls", async () => {
  const h = harness();
  await h.open({...GRADED, feedback: {result: "fail", messages: ["一つ目"]}});
  const select = h.elements.lessonBody.children.find(c => c.tag === "select");
  const done = h.buttons().find(b => b.textContent === "完了して次へ");
  reopen(h);
  h.requests.shift().resolve(200, {...GRADED, feedback_seq: 2, feedback: {result: "fail", messages: ["二つ目"]}});
  await flush();
  assert.equal(h.elements.lessonBody.children.find(c => c.tag === "select"), select);
  assert.equal(h.buttons().find(b => b.textContent === "完了して次へ"), done);
  const shown = texts(h.elements.lessonBody);
  assert.ok(shown.includes("二つ目") && !shown.includes("一つ目"));
});

// M3: the video segment of the current step.
const WITH_VIDEO = {...GRADED, video_id: "M3testVideo", segment: [12.4, 34.2], visit: 1};
const videoParts = h => h.elements.lessonVideo.children;
const frameOf = h => videoParts(h).find(c => c.tag === "iframe");
const videoButton = h => videoParts(h).find(c => c.tag === "button");

test("a step's segment plays in a privacy-enhanced embed", async () => {
  const h = harness();
  await h.open(WITH_VIDEO);
  assert.equal(videoParts(h)[0].textContent, "動画の該当場面 0:12〜0:35");
  assert.equal(frameOf(h), undefined, "nothing plays until asked");
  videoButton(h).onclick();
  const frame = frameOf(h);
  assert.equal(frame.src, "https://www.youtube-nocookie.com/embed/M3testVideo?start=12&end=35&autoplay=1&rel=0");
  assert.match(frame.attributes.sandbox, /allow-scripts/);
  assert.equal(videoButton(h).textContent, "もう一度見る");
  const link = videoParts(h).find(c => c.tag === "a");
  assert.equal(link.href, "https://www.youtube.com/watch?v=M3testVideo&t=12s");
  assert.equal(link.rel, "noopener noreferrer");
});

test("replaying restarts with a fresh player", async () => {
  const h = harness();
  await h.open(WITH_VIDEO);
  videoButton(h).onclick();
  const first = frameOf(h);
  videoButton(h).onclick();
  assert.notEqual(frameOf(h), first);
  assert.equal(videoParts(h).filter(c => c.tag === "iframe").length, 1);
});

test("moving to another step stops the previous segment; a redraw of the same step does not", async () => {
  const h = harness();
  await h.open(WITH_VIDEO);
  videoButton(h).onclick();
  const playing = frameOf(h);
  h.pollNow();
  h.requests.shift().resolve(200, {...WITH_VIDEO, revision: 4, hints: ["ヒント1"]});   // same step
  await flush();
  assert.equal(frameOf(h), playing);
  h.pollNow();
  h.requests.shift().resolve(200, {...WITH_VIDEO, revision: 5, index: 1, segment: [40, 50], visit: 2});
  await flush();
  assert.equal(frameOf(h), undefined, "the old player is gone");
  assert.equal(videoParts(h)[0].textContent, "動画の該当場面 0:40〜0:50");
  h.pollNow();
  h.requests.shift().resolve(200, {...WITH_VIDEO, revision: 6, index: 1, segment: [40, 50], state: "paused", visit: 3});
  await flush();
  assert.equal(videoParts(h).length, 0);
});

test("offline: the steps stay usable and the player is not loaded", async () => {
  const h = harness({online: false});
  await h.open(WITH_VIDEO);
  videoButton(h).onclick();
  assert.equal(frameOf(h), undefined);
  assert.match(videoParts(h)[1].textContent, /オフライン/);
  assert.ok(h.buttons().some(b => b.textContent === "完了して次へ"));
});

test("no video, no segment, or an invalid id", async () => {
  let h = harness();
  await h.open(GRADED);
  assert.equal(videoParts(h).length, 0);
  h = harness();
  await h.open({...WITH_VIDEO, segment: null});
  assert.equal(videoButton(h), undefined);
  assert.equal(videoParts(h)[0].textContent, "この手順に対応する動画の場面はありません");
  assert.equal(videoParts(h).find(c => c.tag === "a").href, "https://www.youtube.com/watch?v=M3testVideo");
  for (const bad of ["x\"><script>", "M3testVideo&list=1", "../../etc", 42]) {
    h = harness();
    await h.open({...WITH_VIDEO, video_id: bad});
    assert.equal(videoParts(h).length, 0, String(bad));
  }
  for (const segment of [[5, 5], [-1, 3], ["1", 3], [1], [1, Infinity]]) {
    h = harness();
    await h.open({...WITH_VIDEO, segment});
    assert.equal(videoButton(h), undefined, JSON.stringify(segment));
  }
});

test("the end of the video is not a pass condition", async () => {
  const h = harness();
  await h.open(WITH_VIDEO);
  videoButton(h).onclick();
  // Nothing listens to the player: no request is sent when it ends.
  const before = h.requests.length;
  await flush();
  assert.equal(h.requests.length, before);
  assert.ok(!SOURCE.includes("onStateChange") && !SOURCE.includes("postMessage"));
});

test("switching to the chat stops the segment; coming back shows the current step", async () => {
  const h = harness();
  await h.open(WITH_VIDEO);
  videoButton(h).onclick();
  h.elements.lessonToggle.onclick();                 // to the chat
  assert.equal(videoParts(h).length, 0, "no player keeps running behind the chat");
  h.elements.lessonToggle.onclick();                 // back: same revision, nothing else changed
  h.requests.shift().resolve(200, WITH_VIDEO);
  await flush();
  assert.equal(videoParts(h)[0].textContent, "動画の該当場面 0:12〜0:35");
  assert.equal(frameOf(h), undefined);
});

test("a round trip missed between polls still restarts the player", async () => {
  const h = harness();
  await h.open(WITH_VIDEO);
  videoButton(h).onclick();
  const playing = frameOf(h);
  h.pollNow();
  // Blender went to another step and back (or paused and resumed) between two polls.
  h.requests.shift().resolve(200, {...WITH_VIDEO, revision: 9, visit: 3});
  await flush();
  assert.notEqual(frameOf(h), playing);
  assert.equal(frameOf(h), undefined);
});
