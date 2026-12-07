"use strict";
// RFC-0146 Stufe 2: die Türen ohne Node-RED, mit einem aufzeichnenden fetch.
const test = require("node:test");
const assert = require("node:assert");
const d = require("./doors");

function fake(routes) {
  const calls = [];
  const fn = async (url, opts) => {
    calls.push({ url, method: opts.method, headers: opts.headers, body: opts.body ? JSON.parse(opts.body) : undefined });
    const hit = routes.find((r) => (r.method || "GET") === opts.method && url.startsWith(r.url));
    if (!hit) return new Response("nicht da", { status: 404 });
    const body = typeof hit.reply === "function" ? hit.reply(url, opts) : hit.reply;
    return new Response(typeof body === "string" ? body : JSON.stringify(body),
      { status: hit.status || 200, headers: hit.headers || { "Content-Type": "application/json" } });
  };
  fn.calls = calls;
  return fn;
}

const ENV = {
  OAAP_CASES_URL: "http://gw:8101/platform/cases/submit", OAAP_CASES_KEY: "ck",
  OAAP_TWIN_URL: "http://gw/twin", OAAP_PLATFORM_KEY: "pk",
  OAAP_EVENTS_URL: "http://gw:8101/platform/events", OAAP_EVENTS_KEY: "ek",
  OAAP_AI_CLIENT_URL: "http://gw:8101/platform/ai/gateways", OAAP_AI_CLIENT_KEY: "ak",
  OAAP_MCP_CLIENT_URL: "http://gw:8101/platform/mcp/gateways", OAAP_MCP_CLIENT_KEY: "mk",
};
const PERSON = { req: { headers: { "x-oaap-user-assertion": "ass.ert.ion" } } };

test("Vorgang: Titel nötig, Form wie bestand, Schlüssel nur im Kopf", async () => {
  const f = fake([{ method: "POST", url: ENV.OAAP_CASES_URL, status: 201, reply: { number: "V-1" } }]);
  await assert.rejects(d.caseSubmit(ENV, f, { body: "x" }), /Titel/);
  const r = await d.caseSubmit(ENV, f, { title: "Alarm", body: "Halle 3" }, { queue: "technik" });
  assert.strictEqual(r.number, "V-1");
  const c = f.calls[0];
  assert.deepStrictEqual(c.body, { kind: "internal", queue: "technik", title: "Alarm", body: "Halle 3" });
  assert.strictEqual(c.headers.Authorization, "Bearer ck");
  assert.ok(!JSON.stringify(c.body).includes("ck"));
});

test("Vorgang: ohne Tür ein Satz, keine Anfrage", async () => {
  const f = fake([]);
  await assert.rejects(d.caseSubmit({}, f, { title: "x" }), /keinen Zugang/);
  assert.strictEqual(f.calls.length, 0);
});

test("Zwilling: query, get, batch, status, Fehler mit Satz", async () => {
  const f = fake([
    { url: "http://gw/twin/v1/objects?", reply: { objects: [{ id: 1 }] } },
    { url: "http://gw/twin/v1/objects/abc", reply: { id: "abc" } },
    { method: "POST", url: "http://gw/twin/v1/batch", reply: { ok: true } },
    { method: "POST", url: "http://gw/twin/v1/objects/x1/status", status: 403,
      reply: "'inv1-flows' neither contributes nor consumes 'T'" },
  ]);
  const q = await d.twin(ENV, f, "query", { where: ["a=1"] }, { type: "StockArticle", fields: "a,b" });
  assert.strictEqual(q.objects.length, 1);
  const u = new URL(f.calls[0].url);
  assert.strictEqual(u.searchParams.get("type"), "StockArticle");
  assert.strictEqual(u.searchParams.get("fields"), "a,b");
  assert.deepStrictEqual(u.searchParams.getAll("where"), ["a=1"]);
  assert.strictEqual((await d.twin(ENV, f, "get", "urn:oaap:obj:abc")).id, "abc");
  await assert.rejects(d.twin(ENV, f, "batch", { operations: [] }), /batch braucht/);
  await d.twin(ENV, f, "batch", { id: "b1", operations: [{ op: "upsert" }] });
  await assert.rejects(d.twin(ENV, f, "status", { id: "urn:oaap:obj:x1", to: "done" }), /403: .*neither/);
  await assert.rejects(d.twin(ENV, f, "nope", {}), /Unbekannte Operation/);
  await assert.rejects(d.twin({}, f, "types", {}), /oaap app rights/);
});

test("Ereignis senden: CloudEvent, data als Objekt, oaapto nur mit Ziel", async () => {
  const f = fake([{ method: "POST", url: ENV.OAAP_EVENTS_URL + "/", status: 202, reply: { id: "E1" } }]);
  await assert.rejects(d.eventPublish(ENV, f, "", "s", {}), /Typ/);
  await assert.rejects(d.eventPublish(ENV, f, "t", "", {}), /subject/);
  await d.eventPublish(ENV, f, "app.nodered.inv1flows.alarm.raised.v1", "halle-3", 42);
  assert.deepStrictEqual(f.calls[0].body, { specversion: "1.0", type: "app.nodered.inv1flows.alarm.raised.v1",
    subject: "halle-3", data: { value: 42 } });
  await d.eventPublish(ENV, f, "t.a.b.v1", "s", { a: 1 }, "inv1-bestand");
  assert.strictEqual(f.calls[1].body.oaapto, "instance:inv1-bestand");
});

test("Feed: Zeiger rückt vor, 400 mit Zeiger setzt zurück", async () => {
  const f = fake([
    { url: ENV.OAAP_EVENTS_URL + "/feed?since=OLD", status: 400, reply: { error: "unknown cursor" } },
    { url: ENV.OAAP_EVENTS_URL + "/feed", reply: { events: [{ id: "A" }, { id: "B" }] } },
  ]);
  const p = await d.eventFeed(ENV, f, "");
  assert.deepStrictEqual([p.events.length, p.cursor, p.reset], [2, "B", false]);
  const r = await d.eventFeed(ENV, f, "OLD");
  assert.deepStrictEqual([r.events.length, r.cursor, r.reset], [0, "", true]);
});

test("KI: Destination ki geht vor, ohne Person kein Weg über die Plattform", async () => {
  const f = fake([
    { method: "POST", url: "http://dest/v1/chat/completions", reply: { choices: [{ message: { content: "ja" } }] } },
    { url: ENV.OAAP_AI_CLIENT_URL, reply: { v: 1, gateways: [{ name: "ki", via: "http://gw:8101/platform/ai/via/ki" }] } },
    { method: "POST", url: "http://gw:8101/platform/ai/via/ki/chat/completions",
      reply: { choices: [{ message: { content: "als Person" } }] } },
  ]);
  const withKi = Object.assign({}, ENV, { OAAP_DESTINATION_KI_URL: "http://dest/v1/" });
  const r1 = await d.aiAsk(withKi, f, { payload: "Hallo" }, { model: "m", system: "kurz" });
  assert.deepStrictEqual([r1.text, r1.way], ["ja", "destination"]);
  assert.deepStrictEqual(f.calls[0].body.messages, [{ role: "system", content: "kurz" }, { role: "user", content: "Hallo" }]);
  assert.ok(!f.calls[0].headers.Authorization, "kein Schlüssel an die Destination");
  await assert.rejects(d.aiAsk(ENV, f, { payload: "x" }, { model: "m" }), /angemeldeten Person/);
  const r2 = await d.aiAsk(ENV, f, Object.assign({ payload: "x" }, PERSON), { model: "m" });
  assert.deepStrictEqual([r2.text, r2.way], ["als Person", "gateway"]);
  const last = f.calls[f.calls.length - 1];
  assert.strictEqual(last.headers["X-OAAP-Act-Assertion"], "ass.ert.ion");
  assert.strictEqual(last.headers.Authorization, "Bearer ak");
  await assert.rejects(d.aiAsk({}, f, PERSON, { model: "m" }), /Kein Weg/);
});

test("MCP: nur als Person, Sitzung, tools/call, Ereignisstrom", async () => {
  const sse = 'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"ok"}]}}\n\n';
  const f = fake([
    { url: ENV.OAAP_MCP_CLIENT_URL, reply: { v: 1, gateways: [{ name: "mcp", via: "http://gw:8101/platform/mcp/via/mcp" }] } },
    { method: "POST", url: "http://gw:8101/platform/mcp/via/mcp/lager", reply: (u, o) => {
      const b = JSON.parse(o.body);
      if (b.method === "initialize") return { jsonrpc: "2.0", id: 1, result: {} };
      if (b.method === "tools/call") return sse;
      return "";
    }, headers: { "Content-Type": "application/json", "Mcp-Session-Id": "S1" } },
  ]);
  await assert.rejects(d.mcpCall(ENV, f, { payload: {} }, { view: "lager", tool: "t" }), /angemeldeten Person/);
  assert.strictEqual(f.calls.length, 0);
  const r = await d.mcpCall(ENV, f, Object.assign({ payload: { q: 1 } }, PERSON), { view: "lager", tool: "suche" });
  assert.strictEqual(r.content[0].text, "ok");
  const call = f.calls.find((c) => c.body && c.body.method === "tools/call");
  assert.deepStrictEqual(call.body.params, { name: "suche", arguments: { q: 1 } });
  assert.strictEqual(call.headers["Mcp-Session-Id"], "S1");
  assert.strictEqual(call.headers["X-OAAP-Act-Assertion"], "ass.ert.ion");
  await assert.rejects(d.mcpCall(ENV, f, PERSON, { view: "lager", gateway: "anders" }), /nicht in der Liste/);
});

test("Zusicherung nur aus msg.req, nie aus payload", () => {
  assert.strictEqual(d.assertionOf({ payload: { "x-oaap-user-assertion": "x" } }), "");
  assert.strictEqual(d.assertionOf(PERSON), "ass.ert.ion");
  assert.strictEqual(d.assertionOf(null), "");
});

test("Ohne Gateway im Mandanten: ein Satz statt 404", async () => {
  const f = fake([]);
  await assert.rejects(d.aiAsk(ENV, f, Object.assign({ payload: "x" }, PERSON), { model: "m" }), /kein KI-Gateway installiert/);
  await assert.rejects(d.mcpCall(ENV, f, Object.assign({ payload: {} }, PERSON), { view: "v" }), /kein MCP-Gateway installiert/);
});
