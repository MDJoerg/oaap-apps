"use strict";
const test = require("node:test");
const assert = require("node:assert");
const targets = require("./targets");

test("schema, host and port only -- never path, query or user", () => {
  const doc = targets.of([
    { id: "1", type: "http request", z: "t", url: "https://bob:geheim@api.example.org/v1/x?token=abc" },
    { id: "2", type: "http request", z: "t", url: "api.example.org:8080/y" },
  ]);
  assert.deepStrictEqual(doc.items.map((i) => i.id), ["http api.example.org:8080", "https api.example.org"]);
  const s = JSON.stringify(doc);
  for (const secret of ["bob", "geheim", "token", "abc", "/v1"]) assert.ok(!s.includes(secret), secret);
});

test("a target set at runtime names only the node type", () => {
  const doc = targets.of([
    { id: "1", type: "http request", z: "t", url: "" },
    { id: "2", type: "http request", z: "t", url: "https://{{host}}/x" },
    { id: "3", type: "udp out", z: "t", addr: "", port: "" },
  ]);
  assert.deepStrictEqual(doc.items, []);
  assert.deepStrictEqual(doc.runtime, [{ type: "http request", nodes: 2 }, { type: "udp out", nodes: 1 }]);
});

test("mqtt broker in both forms, tls gives mqtts", () => {
  const doc = targets.of([
    { id: "b1", type: "mqtt-broker", broker: "broker.example.org", port: "8883", usetls: true },
    { id: "b2", type: "mqtt-broker", broker: "ws://mq.example.org:9001/mqtt" },
    { id: "b3", type: "mqtt-broker", broker: "10.0.0.5" },
  ]);
  assert.deepStrictEqual(doc.items.map((i) => i.id),
    ["mqtt 10.0.0.5:1883", "mqtts broker.example.org:8883", "ws mq.example.org:9001"]);
});

test("tcp only as a client; servers listen and are not targets", () => {
  const doc = targets.of([
    { id: "1", type: "tcp out", z: "t", beserver: "server", port: "4000" },
    { id: "2", type: "tcp out", z: "t", beserver: "client", host: "plc.local", port: "502" },
    { id: "3", type: "tcp in", z: "t", server: "server", port: "4001" },
    { id: "4", type: "tcp request", z: "t", server: "plc.local", port: "502" },
  ]);
  assert.deepStrictEqual(doc.items.map((i) => [i.id, i.nodes, i.types]),
    [["tcp plc.local:502", 2, ["tcp out", "tcp request"]]]);
});

test("disabled nodes and disabled tabs do not count; platform nodes are doors", () => {
  const doc = targets.of([
    { id: "t2", type: "tab", disabled: true },
    { id: "1", type: "http request", z: "t2", url: "https://a.example.org" },
    { id: "2", type: "http request", z: "t", d: true, url: "https://b.example.org" },
    { id: "3", type: "oaap case", z: "t", host: "gateway" },
  ]);
  assert.deepStrictEqual(doc.items, []);
  assert.deepStrictEqual(doc.runtime, []);
});

test("a node of an allowed extra module with host and port is named", () => {
  const doc = targets.of([{ id: "1", type: "MySQLdatabase", host: "db.example.org", port: "3306" }]);
  assert.deepStrictEqual(doc.items.map((i) => i.id), ["tcp db.example.org:3306"]);
});

test("answer shape", () => {
  const doc = targets.of({ flows: [] });
  assert.strictEqual(doc.kind, "targets");
  assert.strictEqual(doc.id, "flows");
  assert.deepStrictEqual(doc.items, []);
});
