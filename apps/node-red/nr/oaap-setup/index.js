"use strict";
// Node-RED-Plugin: die Einrichtungstür /oaap/setup (RFC-0104) auf dem
// HTTP-Router der Flows. Plugins laden vor den Flows, also gewinnt diese
// Route gegen einen Flow, der denselben Pfad nimmt.
const path = require("path");
const door = require("./door");
const config = require("./config");
const { Git, readOnly } = require("./git");
const steps = require("./steps");
const targets = require("./targets");

const MAX_BODY = 64 * 1024;

function readJson(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on("data", (c) => {
      size += c.length;
      if (size > MAX_BODY) { reject(new door.Malformed("body too large")); req.destroy(); return; }
      chunks.push(c);
    });
    req.on("end", () => {
      try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8") || "null")); }
      catch (e) { reject(new door.Malformed("body is not JSON")); }
    });
    req.on("error", reject);
  });
}

module.exports = function (RED) {
  const env = process.env;
  const memory = new door.Memory(path.join(RED.settings.userDir || "/data", "oaap", "setup.json"));
  const configGroup = () => env.OAAP_NR_EDIT_GROUP || "";
  const userDir = RED.settings.userDir || "/data";
  const git = new Git(userDir, memory, { label: "oaap-node-red " + (config.origin(env) || "instance") });
  const production = (env.OAAP_INSTANCE_CHANNEL || "").trim() === "production";

  // RFC-0146 Stufe 3: der Schlüssel der Instanz entsteht beim ersten Start.
  git.ensureKey().catch((e) => RED.log.error("oaap-setup: " + e.message));

  // Nach einer Freigabe lädt Node-RED die Flows aus der Datei neu -- über die
  // eigene Admin-API mit dem Schlüssel nur dieses Prozesses.
  async function reload() {
    const port = RED.settings.uiPort || 1880;
    const r = await fetch(`http://127.0.0.1:${port}/editor/flows`, {
      method: "POST",
      headers: { Authorization: "Bearer " + config.localToken(), "Content-Type": "application/json",
                 "Node-RED-API-Version": "v2", "Node-RED-Deployment-Type": "reload" },
      body: JSON.stringify({ flows: [] }),
    });
    if (!r.ok) throw new Error("reload answered " + r.status);
  }

  // F15: was Node-RED gerade laufen hat, um es mit dem Commit zu vergleichen.
  async function running() {
    const port = RED.settings.uiPort || 1880;
    const r = await fetch(`http://127.0.0.1:${port}/editor/flows`, {
      headers: { Authorization: "Bearer " + config.localToken(), "Node-RED-API-Version": "v1" },
    });
    if (!r.ok) throw new Error("flows answered " + r.status);
    return r.json();
  }

  // Test: neue Commits pushen, sobald die Plattform eine Adresse gab.
  if (!production) {
    const t = setInterval(() => {
      git.pushIfAhead(door.now()).then((r) => {
        if (r.pushed) RED.log.info("oaap-setup: pushed " + r.sha.slice(0, 12));
      }).catch((e) => RED.log.warn("oaap-setup: push: " + e.message));
    }, 20000);
    if (t.unref) t.unref();
  }

  function send(res, code, doc) {
    res.status(code).set("Cache-Control", "no-store").json(doc);
  }

  RED.httpNode.get("/oaap/setup", (req, res) => {
    if (!door.authorized(req.get("Authorization"), env.OAAP_SETUP_KEY)) return send(res, 403, { v: 1, error: "forbidden" });
    const kind = String(req.query.kind || "");
    if (kind === "git" || kind === "release") {
      return git.status(running).then((st) => send(res, 200, steps.gitView(kind, st, production, readOnly(env, memory))))
        .catch((e) => { RED.log.error("oaap-setup: " + e); send(res, 500, { v: 1, error: "internal" }); });
    }
    // Stufe 4 (D5/D21): die Ziele der laufenden Flows, nur Schema, Host, Port.
    // Bewusst ein Eintrag (id flows), keine Listen-Abfrage: die nennt nie eine Adresse.
    if (kind === "targets") {
      return running().then((flows) => send(res, 200, targets.of(flows)))
        .catch((e) => { RED.log.error("oaap-setup: " + e); send(res, 500, { v: 1, error: "internal" }); });
    }
    const [code, doc] = door.get(kind, String(req.query.id || ""), configGroup(), memory);
    send(res, code, doc);
  });

  RED.httpNode.post("/oaap/setup", async (req, res) => {
    if (!door.authorized(req.get("Authorization"), env.OAAP_SETUP_KEY)) return send(res, 403, { v: 1, error: "forbidden" });
    const actor = door.actorOf(req.get("X-OAAP-Setup-Actor"));
    try {
      // Ein Body-Parser vor uns (http-in) hat vielleicht schon gelesen.
      const body = req.body !== undefined && req._body ? req.body : await readJson(req);
      const split = steps.split(body);
      const [code, doc] = split.rest ? door.post(split.rest, actor, configGroup(), memory) : [200, { v: 1, results: [] }];
      for (const item of split.git) {
        doc.results.push(await steps.apply(item, { git, actor, dry: !!body.dry, production, reload, now: door.now() }));
      }
      RED.log.info("oaap-setup by " + actor + ": " + JSON.stringify(doc).slice(0, 500));
      send(res, code, doc);
    } catch (e) {
      if (e instanceof door.Malformed) return send(res, 400, { v: 1, error: e.message });
      RED.log.error("oaap-setup: " + e);
      send(res, 500, { v: 1, error: "internal" });
    }
  });

  RED.plugins.registerPlugin("oaap-setup", { type: "oaap-setup" });
};
