"use strict";
// Die Einrichtungstür von Node-RED (RFC-0104 §3.1, RFC-0146 §3/§4).
//
// Eine Art: `editors` -- eine weitere Realm-Gruppe, deren Mitglieder Flows
// bearbeiten dürfen (neben OAAP_NR_EDIT_GROUP aus der Konfiguration).
//
//     {"kind": "editors", "id": "/Teams/halle"}
//
// `id` ist der Gruppenpfad, wie er im Claim `groups` steht (mit führendem /).
// Die Gruppe aus der Konfiguration ist immer `present`; `remove` nimmt nur,
// was diese Tür angelegt hat.
//
// RFC-0146 Stufe 3 (§13), behandelt in index.js mit git.js:
//
//     {"kind": "git", "id": "remote", "url": "ssh://git@host:2222/org/repo.git"}
//     {"kind": "release", "id": "<commit, 40 hex>"}
//
// `GET ?kind=git` nennt den öffentlichen Schlüssel der Instanz, das aktive
// Projekt, den Commit und ob er deployt und gepusht ist; nie den privaten.
//
// Geprüft wird nur der Schlüssel (Authorization: Bearer <OAAP_SETUP_KEY>);
// Identitäts-Kopfzeilen liest diese Tür nie.

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const KINDS = ["editors", "git", "release"];
// Nur zu lesen (GET ?kind=targets&id=flows, Stufe 4): was die Flows nach außen ansprechen.
const READ_KINDS = ["targets"];
const ITEM_FIELDS = { editors: ["kind", "id"], git: ["kind", "id", "url"], release: ["kind", "id"] };
const SHA = /^[0-9a-f]{40}$/;
const SECRET_FIELDS = ["key", "token", "secret", "password", "credentials"];
const GROUP = /^\/[^\s,\x00-\x1f\x7f]{1,199}$/;
const MAX_ITEMS = 50;

class Malformed extends Error {}

function now() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function authorized(header, want) {
  want = (want || "").trim();
  if (!want) return false;
  header = header || "";
  if (!header.startsWith("Bearer ")) return false;
  const got = Buffer.from(header.slice(7).trim(), "utf8");
  const exp = Buffer.from(want, "utf8");
  return got.length === exp.length && crypto.timingSafeEqual(got, exp);
}

function actorOf(header) {
  return ((header || "").replace(/[\x00-\x1f\x7f]/g, "").trim().slice(0, 200)) || "?";
}

function digest(item) {
  const keys = Object.keys(item).sort();
  const norm = {};
  for (const k of keys) norm[k] = item[k];
  return crypto.createHash("sha256").update(JSON.stringify(norm)).digest("hex").slice(0, 16);
}

// --- Erinnerung -------------------------------------------------------------
class Memory {
  constructor(file) { this.file = file; }
  load() {
    try {
      const m = JSON.parse(fs.readFileSync(this.file, "utf8"));
      return m && typeof m === "object" && !Array.isArray(m) ? m : {};
    } catch (e) { return {}; }
  }
  save(m) {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    const tmp = this.file + ".new";
    fs.writeFileSync(tmp, JSON.stringify(m, null, 1), "utf8");
    fs.renameSync(tmp, this.file);
  }
  made() { return this.load().made || {}; }
  put(key, value) { const m = this.load(); (m.made = m.made || {})[key] = value; this.save(m); }
  drop(key) { const m = this.load(); if (m.made) delete m.made[key]; this.save(m); }
}

// Die Gruppen, deren Mitglieder bearbeiten: Konfiguration + was die Tür anlegte.
function editorGroups(configGroup, memory) {
  const out = new Set();
  const c = (configGroup || "").trim();
  if (c) out.add(c);
  for (const k of Object.keys(memory.made())) {
    if (k.startsWith("editors:")) out.add(k.slice("editors:".length));
  }
  return out;
}

function check(item) {
  if (!item || typeof item !== "object" || Array.isArray(item)) throw new Malformed("item is not an object");
  const kind = item.kind, id = item.id;
  if (typeof kind !== "string" || typeof id !== "string") throw new Malformed("item needs kind and id");
  for (const f of Object.keys(item)) {
    if (SECRET_FIELDS.includes(f.toLowerCase())) return "no secrets through the setup door";
  }
  if (!KINDS.includes(kind)) return "unknown kind " + JSON.stringify(kind) + "; this app knows " + KINDS.join(", ");
  for (const f of Object.keys(item)) {
    if (!ITEM_FIELDS[kind].includes(f)) return "unknown field " + JSON.stringify(f);
  }
  if (kind === "git") return id === "remote" ? (typeof item.url === "string" ? null : "git remote needs url") : "git knows only the id remote";
  if (kind === "release") return SHA.test(id) ? null : "release id must be a full commit (40 hex characters)";
  if (!GROUP.test(id)) return "id must be a group path like /Teams/halle (no spaces or commas)";
  return null;
}

function list(body, field) {
  const v = body[field];
  if (!Array.isArray(v)) throw new Malformed(field + " must be a list");
  if (v.length > MAX_ITEMS) throw new Malformed("at most " + MAX_ITEMS + " items");
  return v;
}

function get(kind, id, configGroup, memory) {
  if (!kind) return [200, { v: 1, kinds: KINDS.concat(READ_KINDS) }];
  if (!KINDS.includes(kind)) return [200, { v: 1, kind, id, state: "absent", ready: false, note: "unknown kind" }];
  const on = editorGroups(configGroup, memory).has(id);
  return [200, { v: 1, kind, id, state: on ? "present" : "absent", ready: on,
                 note: on ? "members of this group edit flows" : "" }];
}

function post(body, actor, configGroup, memory) {
  if (!body || typeof body !== "object" || Array.isArray(body) || body.v !== 1) throw new Malformed("body must be {\"v\": 1, ...}");
  const results = [];
  if ("remove" in body) {
    for (const item of list(body, "remove")) {
      const refused = check({ kind: item && item.kind, id: item && item.id });
      const kind = item.kind, id = item.id;
      if (refused) { results.push({ kind, id, result: "refused", note: refused }); continue; }
      const key = kind + ":" + id;
      if (memory.made()[key]) {
        if (!body.dry) memory.drop(key);
        results.push({ kind, id, result: body.dry ? "would_remove" : "removed", note: "" });
      } else if ((configGroup || "").trim() === id) {
        results.push({ kind, id, result: "conflict", note: "set by the configuration (OAAP_NR_EDIT_GROUP), not by setup" });
      } else {
        results.push({ kind, id, result: "gone", note: "" });
      }
    }
    return [200, { v: 1, results }];
  }
  for (const item of list(body, "items")) {
    const refused = check(item);
    if (refused) { results.push({ kind: item.kind, id: item.id, result: "refused", note: refused }); continue; }
    const key = item.kind + ":" + item.id;
    if (editorGroups(configGroup, memory).has(item.id)) {
      results.push({ kind: item.kind, id: item.id, result: "present", note: "" });
    } else if (body.dry) {
      results.push({ kind: item.kind, id: item.id, result: "would_make", note: "" });
    } else {
      memory.put(key, { actor, at: now(), digest: digest(item) });
      results.push({ kind: item.kind, id: item.id, result: "made", note: "takes effect at the next sign-in" });
    }
  }
  return [200, { v: 1, results }];
}

module.exports = { KINDS, Malformed, Memory, authorized, actorOf, editorGroups, check, list, now, get, post };
