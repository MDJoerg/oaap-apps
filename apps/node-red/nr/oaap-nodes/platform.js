"use strict";
// RFC-0146 Stufe 2 (§12.3): sechs Knoten zu den Türen der Plattform. Die
// Logik liegt in doors.js; hier nur Node-RED: Einstellungen, Status, Fehler.
const fs = require("fs");
const path = require("path");
const doors = require("./doors");

const env = process.env;
const fetchFn = (...a) => fetch(...a);

module.exports = function (RED) {
  // Gemeinsam: grün mit kurzem Text, rot mit dem Satz der Tür; der Fehler geht
  // an catch-Knoten, die Nachricht trägt msg.error.
  function wire(node, work) {
    node.on("input", async (msg, send, done) => {
      node.status({ fill: "blue", shape: "dot", text: "…" });
      try {
        const out = await work(msg);
        if (out !== undefined) send(out);
        done();
      } catch (e) {
        node.status({ fill: "red", shape: "ring", text: String(e.message || e).slice(0, 60) });
        msg.error = { message: String(e.message || e), status: e.status || 0 };
        done(e);
      }
    });
  }

  function OaapCase(cfg) {
    RED.nodes.createNode(this, cfg);
    const node = this;
    wire(node, async (msg) => {
      if (cfg.mode === "queues") {
        msg.payload = await doors.caseQueues(env, fetchFn);
        node.status({ fill: "green", shape: "dot", text: "Eingänge gelesen" });
        return msg;
      }
      const input = msg.payload && typeof msg.payload === "object"
        ? Object.assign({ title: msg.topic }, msg.payload)
        : { title: msg.topic, body: msg.payload };
      msg.payload = await doors.caseSubmit(env, fetchFn, input, { title: cfg.title, queue: cfg.queue });
      node.status({ fill: "green", shape: "dot", text: `Vorgang ${msg.payload && msg.payload.number || ""}` });
      return msg;
    });
  }
  RED.nodes.registerType("oaap case", OaapCase);

  function OaapTwin(cfg) {
    RED.nodes.createNode(this, cfg);
    const node = this;
    wire(node, async (msg) => {
      const op = msg.operation || cfg.operation || "query";
      msg.payload = await doors.twin(env, fetchFn, op, msg.payload,
        { type: cfg.objectType, fields: cfg.fields, limit: cfg.limit });
      const n = msg.payload && Array.isArray(msg.payload.objects) ? ` · ${msg.payload.objects.length}` : "";
      node.status({ fill: "green", shape: "dot", text: op + n });
      return msg;
    });
  }
  RED.nodes.registerType("oaap twin", OaapTwin);

  function OaapEventOut(cfg) {
    RED.nodes.createNode(this, cfg);
    const node = this;
    wire(node, async (msg) => {
      const res = await doors.eventPublish(env, fetchFn, msg.eventType || cfg.eventType,
        msg.topic || cfg.subject, msg.payload, msg.to || cfg.to);
      msg.result = res;
      node.status({ fill: "green", shape: "dot", text: "gesendet" });
      return msg;
    });
  }
  RED.nodes.registerType("oaap event out", OaapEventOut);

  function OaapEventIn(cfg) {
    RED.nodes.createNode(this, cfg);
    const node = this;
    const every = Math.max(5, Number(cfg.every) || 30) * 1000;
    const only = String(cfg.eventType || "").trim();
    // Der Zeiger überlebt einen Neustart: je Knoten eine Datei unter /data/oaap.
    const dir = path.join(RED.settings.userDir || "/data", "oaap");
    const file = path.join(dir, `feed-${node.id.replace(/[^A-Za-z0-9_-]/g, "")}.json`);
    let since = "";
    try {
      since = JSON.parse(fs.readFileSync(file, "utf8")).since || "";
    } catch (_e) { since = ""; }
    const keep = () => {
      try {
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(file + ".tmp", JSON.stringify({ since }));
        fs.renameSync(file + ".tmp", file);
      } catch (e) { node.warn(`Zeiger nicht gespeichert: ${e.message}`); }
    };
    let busy = false;
    const tick = async () => {
      if (busy) return;
      busy = true;
      try {
        const page = await doors.eventFeed(env, fetchFn, since);
        for (const ev of page.events) {
          if (!only || ev.type === only) {
            node.send({ topic: ev.type, payload: ev.data, event: ev });
          }
        }
        since = page.cursor || "";
        if (page.events.length || page.reset) keep();
        node.status({ fill: "green", shape: "dot",
          text: page.events.length ? `${page.events.length} Ereignis(se)` : "wartet" });
      } catch (e) {
        node.status({ fill: "red", shape: "ring", text: String(e.message || e).slice(0, 60) });
      } finally {
        busy = false;
      }
    };
    const timer = setInterval(tick, every);
    setTimeout(tick, 2000);
    node.on("close", () => clearInterval(timer));
  }
  RED.nodes.registerType("oaap event in", OaapEventIn);

  function OaapAi(cfg) {
    RED.nodes.createNode(this, cfg);
    const node = this;
    wire(node, async (msg) => {
      const r = await doors.aiAsk(env, fetchFn, msg, { model: cfg.model, system: cfg.system,
        gateway: cfg.gateway, temperature: cfg.temperature === "" ? null : cfg.temperature });
      msg.payload = r.text;
      msg.ai = { way: r.way, reply: r.reply };
      node.status({ fill: "green", shape: "dot", text: r.way === "destination" ? "Destination ki" : "als Person" });
      return msg;
    });
  }
  RED.nodes.registerType("oaap ai", OaapAi);

  function OaapMcp(cfg) {
    RED.nodes.createNode(this, cfg);
    const node = this;
    wire(node, async (msg) => {
      msg.payload = await doors.mcpCall(env, fetchFn, msg, { gateway: cfg.gateway, view: cfg.view, tool: cfg.tool });
      node.status({ fill: "green", shape: "dot", text: cfg.tool || "tools/list" });
      return msg;
    });
  }
  RED.nodes.registerType("oaap mcp", OaapMcp);
};
