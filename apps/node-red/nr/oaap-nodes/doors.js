"use strict";
// RFC-0146 Stufe 2 (§12.3): die Türen der Plattform für Flows.
//
// Kein Knoten hält einen Schlüssel. Jede Tür liest URL und Schlüssel aus der
// Umgebung, die die Plattform der Instanz gibt; fehlt sie, sagt der Knoten es
// in einem Satz. MCP und KI über die Plattform handeln nur als die Person, die
// den Flow über HTTP-in angestoßen hat (D10): ihre Zusicherung kommt aus
// msg.req, nie aus einem Flow. Ohne Node-RED testbar: fetch und env kommen
// von außen.

const ASSERTION_IN = "x-oaap-user-assertion";      // was die Plattform der App gibt
const ACT_ASSERTION = "X-OAAP-Act-Assertion";       // was die via-Tür erwartet
const MCP_VERSION = "2025-11-25";

class DoorError extends Error {
  constructor(sentence, status) {
    super(sentence);
    this.status = status || 0;
  }
}

function need(env, url, key, what) {
  const u = (env[url] || "").trim();
  const k = (env[key] || "").trim();
  if (!u || !k) {
    throw new DoorError(`Diese Instanz hat keinen Zugang: ${what}.`);
  }
  return { url: u.replace(/\/+$/, ""), key: k };
}

/** Die Zusicherung der Person aus dem Auslöser (HTTP-in) oder "". */
function assertionOf(msg) {
  const h = (msg && msg.req && msg.req.headers) || {};
  const v = h[ASSERTION_IN] || h["X-OAAP-User-Assertion"] || "";
  return typeof v === "string" ? v.trim() : "";
}

async function call(fetchFn, method, url, headers, body, timeoutMs) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), timeoutMs || 20000);
  let resp;
  try {
    resp = await fetchFn(url, {
      method,
      headers: Object.assign(body !== undefined ? { "Content-Type": "application/json" } : {}, headers),
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: ctl.signal,
    });
  } catch (e) {
    throw new DoorError(`Die Tür ist nicht erreichbar (${e.name === "AbortError" ? "Zeit abgelaufen" : e.name}).`);
  } finally {
    clearTimeout(t);
  }
  const text = await resp.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (_e) {
      data = text;
    }
  }
  if (!resp.ok) {
    const why = (data && typeof data === "object" && (data.error && (data.error.message || data.error))) ||
      (typeof data === "string" ? data.slice(0, 300) : "");
    throw new DoorError(`${resp.status}: ${typeof why === "string" ? why : JSON.stringify(why)}`, resp.status);
  }
  return { status: resp.status, data, headers: resp.headers };
}

// ------------------------------------------------------------------ Vorgang
/** Einen Vorgang eröffnen (cases.submit, RFC-0061 §3.2). */
async function caseSubmit(env, fetchFn, input, defaults) {
  const d = need(env, "OAAP_CASES_URL", "OAAP_CASES_KEY", "Vorgänge (Manifest cases.submit)");
  const p = input && typeof input === "object" ? input : { body: String(input == null ? "" : input) };
  const title = String(p.title || (defaults && defaults.title) || "").trim();
  if (!title) {
    throw new DoorError("Ein Vorgang braucht einen Titel (msg.payload.title, msg.topic oder die Einstellung).");
  }
  const body = {
    kind: p.kind || "internal",
    queue: p.queue || (defaults && defaults.queue) || "eingang",
    title: title.slice(0, 200),
    body: String(p.body || ""),
  };
  if (p.object && typeof p.object === "object") body.object = p.object;
  return (await call(fetchFn, "POST", d.url, { Authorization: `Bearer ${d.key}` }, body)).data;
}

/** Die Eingänge der Vorgänge (GET an derselben Tür). */
async function caseQueues(env, fetchFn) {
  const d = need(env, "OAAP_CASES_URL", "OAAP_CASES_KEY", "Vorgänge (Manifest cases.submit)");
  return (await call(fetchFn, "GET", d.url, { Authorization: `Bearer ${d.key}` })).data;
}

// ------------------------------------------------------------------ Zwilling
const TWIN_OPS = ["get", "by-key", "query", "batch", "status", "types"];

function bareId(oid) {
  return String(oid || "").split(":").pop();
}

/** Eine Frage an /twin/v1 mit OAAP_PLATFORM_KEY (D9: Typen je Instanz). */
async function twin(env, fetchFn, op, input, opts) {
  const d = need(env, "OAAP_TWIN_URL", "OAAP_PLATFORM_KEY",
    "Zwilling (der Mandant vergibt Typen je Instanz: oaap app rights)");
  const o = opts || {};
  const p = input && typeof input === "object" ? input : {};
  const base = d.url + "/v1";
  const auth = { Authorization: `Bearer ${d.key}` };
  if (!TWIN_OPS.includes(op)) throw new DoorError(`Unbekannte Operation ${op}.`);
  if (op === "types") return (await call(fetchFn, "GET", base + "/types", auth)).data;
  if (op === "get") {
    const id = bareId(typeof input === "string" ? input : p.id);
    if (!id) throw new DoorError("get braucht eine Objekt-Kennung (msg.payload oder msg.payload.id).");
    return (await call(fetchFn, "GET", `${base}/objects/${encodeURIComponent(id)}`, auth)).data;
  }
  if (op === "by-key") {
    const key = typeof input === "string" ? input : p.key;
    if (!key) throw new DoorError("by-key braucht einen Schlüssel (msg.payload oder msg.payload.key).");
    return (await call(fetchFn, "GET", `${base}/objects/by-key/${encodeURIComponent(key)}`, auth)).data;
  }
  if (op === "query") {
    const type = p.type || o.type;
    if (!type) throw new DoorError("query braucht einen Typ (Einstellung oder msg.payload.type).");
    const qs = new URLSearchParams({ type, limit: String(p.limit || o.limit || 100) });
    const fields = p.fields || o.fields;
    if (fields) qs.set("fields", Array.isArray(fields) ? fields.join(",") : String(fields));
    for (const w of [].concat(p.where || [])) qs.append("where", String(w));
    if (p.cursor) qs.set("cursor", String(p.cursor));
    return (await call(fetchFn, "GET", `${base}/objects?${qs}`, auth)).data;
  }
  if (op === "batch") {
    if (!p.id || !Array.isArray(p.operations)) {
      throw new DoorError("batch braucht msg.payload = {id, operations: [...]}.");
    }
    return (await call(fetchFn, "POST", base + "/batch", auth, { id: String(p.id), operations: p.operations })).data;
  }
  // status
  if (!p.id || !p.to) throw new DoorError("status braucht msg.payload = {id, to, reason}.");
  return (await call(fetchFn, "POST", `${base}/objects/${encodeURIComponent(bareId(p.id))}/status`, auth,
    { to: String(p.to), reason: String(p.reason || "") })).data;
}

// ------------------------------------------------------------------ Ereignisse
/** Ein Ereignis veröffentlichen (oaap.events.bus, CloudEvents strukturiert). */
async function eventPublish(env, fetchFn, type, subject, data, to) {
  const d = need(env, "OAAP_EVENTS_URL", "OAAP_EVENTS_KEY",
    "Ereignisse (der Mandant vergibt Typen je Instanz: oaap app rights)");
  if (!type) throw new DoorError("Ein Ereignis braucht einen Typ (Einstellung oder msg.eventType).");
  if (!subject) throw new DoorError("Ein Ereignis braucht ein subject (Einstellung oder msg.topic).");
  const body = { specversion: "1.0", type, subject: String(subject).slice(0, 200),
    data: data && typeof data === "object" && !Array.isArray(data) ? data : { value: data } };
  if (to) body.oaapto = String(to).startsWith("instance:") ? String(to) : `instance:${to}`;
  return (await call(fetchFn, "POST", d.url + "/", { Authorization: `Bearer ${d.key}` }, body)).data;
}

/** Eine Seite des Feeds nach `since` ({events, cursor, reset}). */
async function eventFeed(env, fetchFn, since) {
  const d = need(env, "OAAP_EVENTS_URL", "OAAP_EVENTS_KEY",
    "Ereignisse (der Mandant vergibt Typen je Instanz: oaap app rights)");
  const url = d.url + "/feed" + (since ? `?since=${encodeURIComponent(since)}` : "");
  try {
    const page = (await call(fetchFn, "GET", url, { Authorization: `Bearer ${d.key}` })).data || {};
    const events = Array.isArray(page.events) ? page.events : [];
    return { events, cursor: events.length ? (events[events.length - 1].id || since) : since, reset: false };
  } catch (e) {
    if (e.status === 400 && since) return { events: [], cursor: "", reset: true };
    throw e;
  }
}

// ------------------------------------------------------------------ KI
/** Die Gateway-Liste einer Art; 404 heißt: der Mandant hat keins (die Plattform
 * schreibt die Liste nur, wenn es eins gibt). */
async function gatewayList(fetchFn, url, key, what) {
  try {
    const doc = (await call(fetchFn, "GET", url, { Authorization: `Bearer ${key}`, Accept: "application/json" })).data || {};
    return (Array.isArray(doc.gateways) ? doc.gateways : []).filter((g) => g && typeof g.name === "string");
  } catch (e) {
    if (e.status === 404) throw new DoorError(`Im Mandanten ist kein ${what} installiert.`, 404);
    throw e;
  }
}

/** Der Weg zum Modell (D10): Destination ki geht vor, sonst die via-Tür mit der Person. */
async function aiWay(env, fetchFn, msg, gatewayName) {
  const ki = (env.OAAP_DESTINATION_KI_URL || "").trim();
  if (ki) return { kind: "destination", base: ki.replace(/\/+$/, ""), headers: {} };
  const u = (env.OAAP_AI_CLIENT_URL || "").trim();
  const k = (env.OAAP_AI_CLIENT_KEY || "").trim();
  if (!u || !k) {
    throw new DoorError("Kein Weg zum Modell: weder eine Destination ki noch der KI-Zugang der Plattform.");
  }
  const assertion = assertionOf(msg);
  if (!assertion) {
    throw new DoorError("Ohne Destination ki nur im Auftrag einer angemeldeten Person: " +
      "den Flow über HTTP-in hinter der Plattform auslösen (D10).", 401);
  }
  const gws = await gatewayList(fetchFn, u, k, "KI-Gateway");
  const hit = gatewayName ? gws.filter((g) => g.name === gatewayName) : (gws.length === 1 ? gws : []);
  if (!hit.length || !hit[0].via) {
    throw new DoorError(gws.length > 1 && !gatewayName
      ? `Mehrere KI-Gateways (${gws.map((g) => g.name).join(", ")}): die Einstellung nennt keins.`
      : `KI-Gateway ${gatewayName || "(keins)"} nicht in der Liste des Mandanten.`);
  }
  return { kind: "gateway", base: String(hit[0].via).replace(/\/+$/, ""),
    headers: { Authorization: `Bearer ${k}`, [ACT_ASSERTION]: assertion } };
}

/** Eine Frage an das Modell (OpenAI-Form) -- {text, reply, way}. */
async function aiAsk(env, fetchFn, msg, cfg) {
  const c = cfg || {};
  const way = await aiWay(env, fetchFn, msg, c.gateway);
  let messages;
  if (Array.isArray(msg.payload)) messages = msg.payload;
  else {
    messages = [];
    if (c.system) messages.push({ role: "system", content: String(c.system) });
    messages.push({ role: "user", content: typeof msg.payload === "string" ? msg.payload : JSON.stringify(msg.payload) });
  }
  if (!c.model) throw new DoorError("Die Einstellung nennt kein Modell.");
  const body = { model: c.model, stream: false, messages, temperature: c.temperature == null ? 0.2 : Number(c.temperature) };
  const reply = (await call(fetchFn, "POST", way.base + "/chat/completions", way.headers, body, 120000)).data || {};
  const choice = (reply.choices || [])[0] || {};
  return { text: ((choice.message || {}).content) || "", reply, way: way.kind };
}

// ------------------------------------------------------------------ MCP
/** Ein Werkzeug am MCP-Gateway, als die Person (D10) -- tools/list ohne Werkzeug. */
async function mcpCall(env, fetchFn, msg, cfg) {
  const c = cfg || {};
  const d = need(env, "OAAP_MCP_CLIENT_URL", "OAAP_MCP_CLIENT_KEY", "MCP (Manifest mcp_client)");
  const assertion = assertionOf(msg);
  if (!assertion) {
    throw new DoorError("MCP nur im Auftrag einer angemeldeten Person: den Flow über HTTP-in " +
      "hinter der Plattform auslösen (D10).", 401);
  }
  if (!c.view) throw new DoorError("Die Einstellung nennt keine Sicht des MCP-Gateways.");
  const gws = await gatewayList(fetchFn, d.url, d.key, "MCP-Gateway");
  const hit = c.gateway ? gws.filter((g) => g.name === c.gateway) : (gws.length === 1 ? gws : []);
  if (!hit.length || !hit[0].via) {
    throw new DoorError(`MCP-Gateway ${c.gateway || "(keins genannt)"} nicht in der Liste des Mandanten: ` +
      (gws.map((g) => g.name).join(", ") || "die Liste ist leer") + ".");
  }
  const url = `${String(hit[0].via).replace(/\/+$/, "")}/${c.view}`;
  const base = { Authorization: `Bearer ${d.key}`, [ACT_ASSERTION]: assertion,
    Accept: "application/json, text/event-stream" };
  const rpc = async (body, session) => {
    const h = Object.assign({}, base, session ? { "Mcp-Session-Id": session, "MCP-Protocol-Version": MCP_VERSION } : {});
    const r = await call(fetchFn, "POST", url, h, body, 120000);
    return { session: (r.headers && r.headers.get && r.headers.get("Mcp-Session-Id")) || session, data: parseRpc(r.data) };
  };
  const init = await rpc({ jsonrpc: "2.0", id: 1, method: "initialize",
    params: { protocolVersion: MCP_VERSION, capabilities: {}, clientInfo: { name: "oaap-node-red", version: "0.2.1" } } });
  if (!init.session) throw new DoorError("Das MCP-Gateway hat keine Sitzung eröffnet.");
  await rpc({ jsonrpc: "2.0", method: "notifications/initialized" }, init.session);
  const out = c.tool
    ? await rpc({ jsonrpc: "2.0", id: 2, method: "tools/call",
      params: { name: c.tool, arguments: msg.payload && typeof msg.payload === "object" ? msg.payload : {} } }, init.session)
    : await rpc({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} }, init.session);
  const m = out.data.find((x) => x && (x.result || x.error)) || {};
  if (m.error) throw new DoorError(`Das MCP-Gateway lehnte ab: ${m.error.message || JSON.stringify(m.error)}`);
  return m.result || null;
}

/** JSON oder ein Ereignisstrom (text/event-stream) -> [Nachrichten]. */
function parseRpc(data) {
  if (data && typeof data === "object") return [data];
  if (typeof data !== "string") return [];
  const out = [];
  for (const block of data.split("\n\n")) {
    const lines = block.split("\n").filter((l) => l.startsWith("data: ")).map((l) => l.slice(6));
    if (!lines.length) continue;
    try {
      out.push(JSON.parse(lines.join("\n")));
    } catch (_e) { /* kein JSON: übergehen */ }
  }
  return out;
}

module.exports = {
  DoorError, assertionOf, caseSubmit, caseQueues, twin, TWIN_OPS, eventPublish, eventFeed,
  aiWay, aiAsk, mcpCall, parseRpc, bareId,
};
