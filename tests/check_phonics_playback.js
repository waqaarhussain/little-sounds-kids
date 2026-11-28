// Check the actual inline player using fake audio events and a controlled clock.
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const html = fs.readFileSync("site/sounds/index.html", "utf8");
const script = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)].map(match => match[1]).find(text => text.includes("async function audio"));
assert.ok(script);
const clips = [];
const timers = new Map();
let nextTimer = 0;
class Audio {
  constructor(path) { this.path = path; this.paused = false; clips.push(this); }
  play() { return Promise.resolve(); }
  pause() { this.paused = true; }
}
const context = vm.createContext({
  Audio,
  document: { getElementById: () => ({textContent:""}), querySelectorAll: () => [], addEventListener() {} },
  window: {addEventListener() {}},
  speechSynthesis: { cancel() {} },
  fetch: () => new Promise(() => {}),
  setTimeout: (callback, delay) => { const id = ++nextTimer; timers.set(id, {callback, delay}); return id; },
  clearTimeout: id => timers.delete(id),
});
vm.runInContext(script, context);
const drain = async () => { for (let index=0; index<6; index++) await Promise.resolve(); };
(async () => {
  const first = vm.runInContext("audio('/b.mp3')", context);
  assert.equal(clips.length, 1);
  assert.equal(timers.size, 0, "Pause must start after the first sound ends");
  clips[0].onended();
  await drain();
  assert.equal(timers.size, 1);
  const [id, timer] = [...timers][0];
  assert.equal(timer.delay, 2000);
  assert.equal(clips.length, 1);
  timers.delete(id); timer.callback();
  await drain();
  assert.equal(clips.length, 2);
  assert.equal(clips[1].path, "/b.mp3");
  clips[1].onended();
  await first;
  assert.equal(timers.size, 0);
  assert.equal(clips.length, 2, "A tap plays exactly twice");

  const previous = vm.runInContext("audio('/old.mp3')", context);
  clips.at(-1).onended();
  await drain();
  assert.equal(timers.size, 1);
  const replacement = vm.runInContext("audio('/new.mp3')", context);
  await previous;
  assert.equal(timers.size, 0, "New tap cancels the previous repeat");
  assert.equal(clips.at(-1).path, "/new.mp3");
  vm.runInContext("stopPlayback()", context);
  await replacement;
  assert.equal(clips.at(-1).paused, true);
  assert.ok(html.includes('id="whole">Hear the word</button>'));
  assert.ok(html.includes("/phonics-audio/sounds/"));
  assert.ok(!html.includes("/phonics-audio/blends/"));
  const wordStart = clips.length;
  const wordPlayback = vm.runInContext("speakWord('cat')", context);
  assert.equal(clips.length, wordStart + 1);
  assert.ok(clips.at(-1).path.startsWith("/phonics-audio/words/cat.mp3"));
  clips.at(-1).onended();
  await wordPlayback;
  assert.equal(clips.length, wordStart + 1, "Complete AI word plays once");
  console.log("Two phonics plays, end-relative 2000ms pause and cancellation checks passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
