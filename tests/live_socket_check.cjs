// Live check of the real server over Socket.IO (real API, a few cents).
// Start the server locally (PORT=5001), then from the repo root run:
//   node tests/live_socket_check.cjs
// Checks that story text is streamed while it is written, that a turn ends
// with exactly one set of choices, and that a dropped connection catches up.
const { io } = require("socket.io-client");
const URL = process.env.ANACHRON_URL || "http://localhost:5001", USER = "stream-test";
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
function connect() {
  const s = io(URL, { transports: ["websocket"], reconnection: false });
  s.log = [];
  s.on("message", m => s.log.push({ ...m, at: Date.now() }));
  return new Promise((res, rej) => { s.on("connect", () => { s.emit("init", { user_id: USER }); res(s); }); s.on("connect_error", rej); });
}
async function waitFor(s, type, ms = 120000) {
  const t = Date.now();
  while (Date.now() - t < ms) { const m = s.log.find(x => x.type === type); if (m) return m; await sleep(100); }
  throw new Error("timeout waiting for " + type + "; got " + s.log.map(x => x.type).join(","));
}
const text = s => s.log.filter(x => x.type === "narrative" || x.type === "narrative_chunk").map(x => x.data.text || "").join("");
let ok = true; const check = (n, c) => { ok = ok && !!c; console.log((c ? "PASS " : "FAIL ") + n); };
function timing(s, start) {
  const chunks = s.log.filter(x => x.type === "narrative_chunk");
  const choices = s.log.find(x => x.type === "choices");
  return { chunks: chunks.length, first: (chunks[0].at - start) / 1000, last: (chunks[chunks.length - 1].at - start) / 1000, done: (choices.at - start) / 1000 };
}
(async () => {
  let s = await connect(); await waitFor(s, "ready");
  s.emit("new_game"); await sleep(800); s.emit("set_name", { name: "Stream" }); await sleep(800); s.emit("set_region", { region: "european" }); await sleep(800);
  let t0 = Date.now(); s.emit("enter_first_era"); await waitFor(s, "choices");
  let a = timing(s, t0); console.log("arrival:", a);
  check("arrival text arrives in many pieces spread over time", a.chunks > 20 && a.last - a.first > 2);
  check("first words well before the turn is complete", a.first < a.done * 0.6);
  const results = [];
  for (const c of ["A", "B", "C"]) {
    s.log.length = 0; t0 = Date.now(); s.emit("choose", { choice: c }); if (c === "B") s.emit("choose", { choice: "A" });
    await waitFor(s, "choices"); await sleep(1500);
    const r = timing(s, t0); results.push(r); console.log("turn " + c + ":", r);
    check("turn " + c + ": streamed, one set of choices, no hidden tags", r.chunks > 20 && s.log.filter(x => x.type === "choices").length === 1 && !/<\/?(anchors|key_npc|wisdom|character_name)/.test(text(s)));
    const order = s.log.map(x => x.type); check("turn " + c + ": choices come after the text", order.lastIndexOf("narrative_chunk") < order.indexOf("choices"));
  }
  console.log("average wait for first words: " + (results.reduce((x, r) => x + r.first, 0) / 3).toFixed(1) + "s; average full turn: " + (results.reduce((x, r) => x + r.done, 0) / 3).toFixed(1) + "s");
  // drop the connection in the middle of a streaming turn
  s.log.length = 0; s.emit("choose", { choice: "A" }); await waitFor(s, "narrative_chunk"); await sleep(2500);
  const before = text(s); s.disconnect(); await sleep(1500);
  const s2 = await connect(); const r = await waitFor(s2, "ready"); check("reconnect mid-stream reattaches", r.data.reattached === true);
  s2.emit("sync"); const full = await waitFor(s2, "narrative");
  check("catch-up text covers what was already shown and more", full.data.text.startsWith(before.slice(0, Math.min(200, before.length))) && full.data.text.length >= before.length && full.data.streaming === true);
  await waitFor(s2, "choices"); await sleep(500);
  const whole = text(s2);
  check("rest of the turn continues on the new connection without a gap or repeat", whole.length > full.data.text.length && whole.indexOf(whole.slice(0, 120), 1) === -1);
  s2.log.length = 0; s2.emit("choose", { choice: "Q" }); await waitFor(s2, "final_score"); check("quit streams a debrief", s2.log.filter(x => x.type === "narrative_chunk").length > 10);
  s2.disconnect(); console.log(ok ? "ALL PASS" : "SOME FAILED"); process.exit(ok ? 0 : 1);
})().catch(e => { console.log("ERROR", e.message); process.exit(2); });
