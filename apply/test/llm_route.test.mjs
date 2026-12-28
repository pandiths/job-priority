// Which route a Claude call takes: subscription (Claude Code) first, the paid API only when the caller allows it.
import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { cliLlm, realLlm } from "../claude.mjs";

const req = { system: "s", user: "u", schema: { type: "object" }, effort: "medium" };
const ok = () => async () => ({ via: "cli" });
const bad = () => async () => { throw new Error("limit reached"); };
const api = () => async () => ({ via: "api" });

function withEnv(vars, fn) {
  const old = Object.fromEntries(Object.keys(vars).map((k) => [k, process.env[k]]));
  Object.assign(process.env, vars);
  return Promise.resolve(fn()).finally(() => { for (const k in old) old[k] === undefined ? delete process.env[k] : (process.env[k] = old[k]); });
}
const ENV = { RADAR_CLAUDE_BIN: process.execPath, ANTHROPIC_API_KEY: "test-key", RADAR_LLM: "" };

test("the subscription route answers when it works", () => withEnv(ENV, async () => {
  assert.deepEqual(await realLlm({ apiFallback: true, cli: ok, api })(req), { via: "cli" });
}));

test("a failed subscription call never reaches the paid API unless the caller allows it", () => withEnv(ENV, async () => {
  await assert.rejects(realLlm({ cli: bad, api })(req), /limit reached/);
}));

test("resume edits may fall back to the paid API", () => withEnv(ENV, async () => {
  const notes = [];
  assert.deepEqual(await realLlm({ apiFallback: true, cli: bad, api, log: (m) => notes.push(m) })(req), { via: "api" });
  assert.match(notes[0], /paid API/);
}));

test("RADAR_LLM=api goes straight to the API", () => withEnv({ ...ENV, RADAR_LLM: "api" }, async () => {
  assert.deepEqual(await realLlm({ cli: ok, api })(req), { via: "api" });
}));

function fakeRun(stdout, seen = {}) {
  return (bin, args, opts) => {
    Object.assign(seen, { args, env: opts.env });
    const c = new EventEmitter();
    c.stdout = new EventEmitter(); c.stderr = new EventEmitter(); c.kill = () => {};
    c.stdin = { on() {}, end(u) { seen.user = u; setImmediate(() => { c.stdout.emit("data", stdout); c.emit("close", 0); }); } };
    return c;
  };
}

test("the Claude Code call has no tools, and the API key is kept out of its environment", () => withEnv(ENV, async () => {
  const seen = {};
  const out = await cliLlm("/x/claude", fakeRun(JSON.stringify({ subtype: "success", is_error: false, structured_output: { a: 1 } }), seen))(req);
  assert.deepEqual(out, { a: 1 });
  assert.equal(seen.user, "u");
  assert.equal(seen.args[seen.args.indexOf("--tools") + 1], "");
  assert.ok(!("ANTHROPIC_API_KEY" in seen.env));
}));

test("an error answer from Claude Code is an error, not an empty result", () => withEnv(ENV, async () => {
  await assert.rejects(cliLlm("/x/claude", fakeRun(JSON.stringify({ subtype: "success", is_error: true, result: "usage limit" })))(req), /usage limit/);
  await assert.rejects(cliLlm("/x/claude", fakeRun("not json"))(req), /no answer/);
}));

test("a paid call is written down with its token counts, and nothing else", async () => {
  const { recordUsage, apiLlm } = await import("../claude.mjs");
  const { mkdtempSync, readFileSync, existsSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const { join } = await import("node:path");
  const file = join(mkdtempSync(join(tmpdir(), "usage-")), "api_usage.jsonl");
  recordUsage({ model: "m", usage: { input_tokens: 1200, output_tokens: 300, cache_read_input_tokens: 50 } }, file);
  const row = JSON.parse(readFileSync(file, "utf8").trim());
  assert.deepEqual({ model: row.model, input: row.input, output: row.output, cache_read: row.cache_read, cache_write: row.cache_write }, { model: "m", input: 1200, output: 300, cache_read: 50, cache_write: 0 });
  assert.deepEqual(Object.keys(row).sort(), ["at", "cache_read", "cache_write", "input", "model", "output"]);
  // a test client never writes to the real log
  const seen = [];
  const fake = { beta: { messages: { create: async () => ({ stop_reason: "end_turn", usage: { input_tokens: 1, output_tokens: 1 }, content: [{ type: "text", text: "{}" }] }) } } };
  await apiLlm(fake)({ system: "s", user: "u", schema: {}, effort: "low" });
  await apiLlm(fake, { record: (r) => seen.push(r.usage.input_tokens) })({ system: "s", user: "u", schema: {}, effort: "low" });
  assert.deepEqual(seen, [1]);
});
