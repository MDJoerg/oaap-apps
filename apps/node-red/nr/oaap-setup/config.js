"use strict";
// Was die Einstellungsdatei aus der Umgebung der Instanz liest (RFC-0146 §3–§5).
// Eigene Datei, damit es ohne Node-RED prüfbar ist.

// D3: der Palette-Manager.
//   off        (Vorgabe) nichts installierbar
//   allowlist  nur Module aus OAAP_NR_PALETTE_ALLOW (Komma-Liste)
//   open       alles aus der Registry -- nur für Test- und Demo-Systeme
function palette(env) {
  const mode = (env.OAAP_NR_PALETTE || "off").trim().toLowerCase();
  const allow = (env.OAAP_NR_PALETTE_ALLOW || "").split(/[\s,]+/).map((s) => s.trim()).filter(Boolean);
  const off = { mode: "off", externalModules: { palette: { allowInstall: false, allowUpload: false },
                                                modules: { allowInstall: false } } };
  if (mode === "off") return Object.assign(off, { warning: "" });
  if (mode === "allowlist") {
    if (!allow.length) return Object.assign(off, { warning: "OAAP_NR_PALETTE=allowlist without OAAP_NR_PALETTE_ALLOW: palette stays off" });
    return { mode, allow, warning: "",
             externalModules: { palette: { allowInstall: true, allowUpload: false, allowList: allow, denyList: ["*"] },
                                modules: { allowInstall: false } } };
  }
  if (mode === "open") {
    return { mode, warning: "palette manager OPEN: any module from the registry can be installed (test/demo only)",
             externalModules: { palette: { allowInstall: true, allowUpload: false },
                                modules: { allowInstall: false } } };
  }
  return Object.assign(off, { warning: "unknown OAAP_NR_PALETTE " + JSON.stringify(mode) + ": palette stays off" });
}

// D2: wer bearbeitet. `*` für Mitglieder einer Bearbeiter-Gruppe, sonst lesen.
function permissionFor(groups, editorGroups) {
  if (!Array.isArray(groups)) return "read";
  for (const g of groups) if (typeof g === "string" && editorGroups.has(g)) return "*";
  return "read";
}

// F1: OAAP_INSTANCE_NAMES trägt Herkünfte (https://…), keine Hostnamen.
function origin(env) {
  const first = (env.OAAP_INSTANCE_NAMES || "").split(/[\s,]+/).filter(Boolean)[0] || "";
  if (!first) return "";
  return (/^https?:\/\//.test(first) ? first : "https://" + first).replace(/\/+$/, "");
}

// RFC-0146 Stufe 3: ein Schlüssel nur für diesen Prozess, damit die
// Einrichtungstür die Flows nach einer Freigabe neu laden lässt
// (adminAuth.tokens, F3). Er steht nirgends auf der Platte und gilt bis zum
// nächsten Start; Einstellungsdatei und Plugin teilen ihn über globalThis.
const LOCAL = Symbol.for("oaap.node-red.local-token");
function localToken() {
  if (!globalThis[LOCAL]) globalThis[LOCAL] = require("crypto").randomBytes(32).toString("hex");
  return globalThis[LOCAL];
}

module.exports = { palette, permissionFor, origin, localToken };
