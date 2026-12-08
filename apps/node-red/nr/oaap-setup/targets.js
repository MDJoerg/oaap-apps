"use strict";
// Die Art targets der Einrichtungstür (RFC-0146 Stufe 4, D5/D21): mit wem
// die laufenden Flows nach außen sprechen. Nur Schema, Host und Port --
// kein Pfad, keine Query, kein Benutzer, denn darin stehen oft Schlüssel.
// Ein Ziel, das erst zur Laufzeit feststeht (msg.url, {{...}}, ${...}),
// heißt "runtime" und nennt nur den Knotentyp.

// Knoten der Plattform sprechen über die Türen der Instanz, nicht nach außen.
const PLATFORM_PREFIX = "oaap ";

function dynamic(s) {
  return /\{\{|\$\{/.test(s);
}

// Aus einer Adresse Schema, Host und Port; ohne Schema gilt `fallback`.
function parse(raw, fallback) {
  const s = String(raw || "").trim();
  if (!s || dynamic(s)) return null;
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(s) ? s : fallback + "://" + s;
  let u;
  try { u = new URL(withScheme); } catch (e) { return null; }
  if (!u.hostname) return null;
  return { scheme: u.protocol.replace(/:$/, "").toLowerCase(), host: u.hostname.toLowerCase(),
           port: u.port ? Number(u.port) : null };
}

function hostPort(scheme, host, port) {
  const h = String(host || "").trim();
  if (!h || dynamic(h)) return null;
  const p = Number(port);
  return { scheme, host: h.toLowerCase(), port: Number.isInteger(p) && p > 0 ? p : null };
}

// Ein Knoten -> ein Ziel, "runtime" oder null (spricht nicht nach außen).
function targetOf(n) {
  switch (n.type) {
    case "http request":
      return parse(n.url, "http") || "runtime";
    case "http proxy":
      return parse(n.url, "http");
    case "websocket-client":
      return parse(n.path, "ws");
    case "mqtt-broker": {
      if (/:\/\//.test(String(n.broker || ""))) return parse(n.broker, "mqtt");
      return hostPort(n.usetls ? "mqtts" : "mqtt", n.broker, n.port || 1883);
    }
    case "tcp request":
      return hostPort("tcp", n.server, n.port) || "runtime";
    case "tcp out":
      return n.beserver === "client" ? (hostPort("tcp", n.host, n.port) || "runtime") : null;
    case "tcp in":
      return n.server === "client" ? hostPort("tcp", n.host, n.port) : null;
    case "udp out":
      return hostPort("udp", n.addr, n.port) || "runtime";
    default:
      break;
  }
  if (String(n.type || "").startsWith(PLATFORM_PREFIX)) return null;
  // Ein Knoten aus einem erlaubten Zusatzmodul (D3): Felder, die wie eine
  // Verbindung aussehen. Lieber einmal zu viel genannt als verschwiegen.
  const host = n.host || n.server || n.hostname || n.broker;
  if (typeof host === "string" && host.trim() && !/^(true|false)$/.test(host)) {
    if (/:\/\//.test(host)) return parse(host, "tcp");
    return hostPort("tcp", host, n.port);
  }
  return null;
}

// Die laufenden Flows (Admin-API v1: eine Liste von Knoten) -> Antwort.
function of(flows) {
  const nodes = Array.isArray(flows) ? flows : (flows && Array.isArray(flows.flows) ? flows.flows : []);
  const off = new Set(nodes.filter((n) => n && n.type === "tab" && n.disabled).map((n) => n.id));
  const fixed = new Map();
  const runtime = new Map();
  for (const n of nodes) {
    if (!n || typeof n !== "object" || n.d === true || off.has(n.z)) continue;
    const t = targetOf(n);
    if (!t) continue;
    if (t === "runtime") {
      runtime.set(n.type, (runtime.get(n.type) || 0) + 1);
      continue;
    }
    const key = t.scheme + " " + t.host + (t.port ? ":" + t.port : "");
    const row = fixed.get(key) || Object.assign({ id: key, types: [], nodes: 0 }, t);
    if (!row.types.includes(n.type)) row.types.push(n.type);
    row.nodes += 1;
    fixed.set(key, row);
  }
  const items = [...fixed.values()].sort((a, b) => a.id.localeCompare(b.id));
  const rt = [...runtime.entries()].sort().map(([type, count]) => ({ type, nodes: count }));
  return { v: 1, kind: "targets", id: "flows", state: "present", ready: true, items, runtime: rt };
}

module.exports = { of, targetOf, parse };
