"use strict";
// Node-RED-Plugin: die Einrichtungstür /oaap/setup (RFC-0104) auf dem
// HTTP-Router der Flows. Plugins laden vor den Flows, also gewinnt diese
// Route gegen einen Flow, der denselben Pfad nimmt.
const path = require("path");
const door = require("./door");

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

  function send(res, code, doc) {
    res.status(code).set("Cache-Control", "no-store").json(doc);
  }

  RED.httpNode.get("/oaap/setup", (req, res) => {
    if (!door.authorized(req.get("Authorization"), env.OAAP_SETUP_KEY)) return send(res, 403, { v: 1, error: "forbidden" });
    const [code, doc] = door.get(String(req.query.kind || ""), String(req.query.id || ""), configGroup(), memory);
    send(res, code, doc);
  });

  RED.httpNode.post("/oaap/setup", async (req, res) => {
    if (!door.authorized(req.get("Authorization"), env.OAAP_SETUP_KEY)) return send(res, 403, { v: 1, error: "forbidden" });
    const actor = door.actorOf(req.get("X-OAAP-Setup-Actor"));
    try {
      // Ein Body-Parser vor uns (http-in) hat vielleicht schon gelesen.
      const body = req.body !== undefined && req._body ? req.body : await readJson(req);
      const [code, doc] = door.post(body, actor, configGroup(), memory);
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
