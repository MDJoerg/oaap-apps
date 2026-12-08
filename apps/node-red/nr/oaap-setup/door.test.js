"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const door = require("./door");
const config = require("./config");

function mem() {
  return new door.Memory(path.join(fs.mkdtempSync(path.join(os.tmpdir(), "nr-door-")), "oaap", "setup.json"));
}

test("only the setup key opens the door", () => {
  assert.equal(door.authorized("Bearer abc", "abc"), true);
  assert.equal(door.authorized("Bearer abd", "abc"), false);
  assert.equal(door.authorized("Bearer abc", ""), false); // ohne Schlüssel: keiner
  assert.equal(door.authorized("abc", "abc"), false);
  assert.equal(door.authorized(undefined, "abc"), false);
});

test("GET lists kinds and states", () => {
  const m = mem();
  assert.deepEqual(door.get("", "", "/oaap-verwalter", m)[1].kinds, ["editors", "git", "release", "targets"]);
  assert.equal(door.get("editors", "/oaap-verwalter", "/oaap-verwalter", m)[1].state, "present");
  assert.equal(door.get("editors", "/Teams/halle", "/oaap-verwalter", m)[1].state, "absent");
});

test("made then present, dry makes nothing", () => {
  const m = mem();
  const body = { v: 1, items: [{ kind: "editors", id: "/Teams/halle" }] };
  assert.equal(door.post({ ...body, dry: true }, "jo", "/oaap-verwalter", m)[1].results[0].result, "would_make");
  assert.equal(door.editorGroups("/oaap-verwalter", m).has("/Teams/halle"), false);
  assert.equal(door.post(body, "jo", "/oaap-verwalter", m)[1].results[0].result, "made");
  assert.equal(door.post(body, "jo", "/oaap-verwalter", m)[1].results[0].result, "present");
  assert.equal(door.post({ ...body, dry: true }, "jo", "/oaap-verwalter", m)[1].results[0].result, "present");
  assert.equal(m.made()["editors:/Teams/halle"].actor, "jo");
  assert.deepEqual([...door.editorGroups("/oaap-verwalter", m)].sort(), ["/Teams/halle", "/oaap-verwalter"]);
});

test("the configured group is present and cannot be removed", () => {
  const m = mem();
  const r = door.post({ v: 1, items: [{ kind: "editors", id: "/oaap-verwalter" }] }, "jo", "/oaap-verwalter", m)[1].results[0];
  assert.equal(r.result, "present");
  assert.deepEqual(m.made(), {});
  const rm = door.post({ v: 1, remove: [{ kind: "editors", id: "/oaap-verwalter" }] }, "jo", "/oaap-verwalter", m)[1].results[0];
  assert.equal(rm.result, "conflict");
});

test("remove takes only what setup made", () => {
  const m = mem();
  door.post({ v: 1, items: [{ kind: "editors", id: "/Teams/halle" }] }, "jo", "", m);
  const body = { v: 1, remove: [{ kind: "editors", id: "/Teams/halle" }] };
  assert.equal(door.post(body, "jo", "", m)[1].results[0].result, "removed");
  assert.equal(door.post(body, "jo", "", m)[1].results[0].result, "gone");
  assert.equal(door.editorGroups("", m).size, 0);
});

test("secrets, unknown kinds and fields are refused", () => {
  const m = mem();
  const res = door.post({ v: 1, items: [
    { kind: "editors", id: "/a", token: "x" },
    { kind: "project", id: "p" },
    { kind: "editors", id: "/a", title: "A" },
    { kind: "editors", id: "a" },
    { kind: "editors", id: "/a,/b" },
  ] }, "jo", "", m)[1].results.map((r) => r.result);
  assert.deepEqual(res, ["refused", "refused", "refused", "refused", "refused"]);
  assert.deepEqual(m.made(), {});
});

test("malformed bodies", () => {
  const m = mem();
  for (const b of [null, [], { items: [] }, { v: 2, items: [] }, { v: 1 }, { v: 1, items: {} }, { v: 1, items: [5] },
                   { v: 1, items: new Array(51).fill({ kind: "editors", id: "/a" }) }]) {
    assert.throws(() => door.post(b, "jo", "", m), door.Malformed, JSON.stringify(b).slice(0, 40));
  }
});

test("actor header is cleaned", () => {
  assert.equal(door.actorOf("anna\r\nX: y"), "annaX: y");
  assert.equal(door.actorOf(""), "?");
});

test("palette: off by default, allowlist, open, unknown", () => {
  assert.equal(config.palette({}).externalModules.palette.allowInstall, false);
  const a = config.palette({ OAAP_NR_PALETTE: "allowlist", OAAP_NR_PALETTE_ALLOW: "node-red-contrib-modbus, @x/y" });
  assert.deepEqual(a.externalModules.palette.allowList, ["node-red-contrib-modbus", "@x/y"]);
  assert.deepEqual(a.externalModules.palette.denyList, ["*"]);
  assert.equal(a.externalModules.palette.allowInstall, true);
  const empty = config.palette({ OAAP_NR_PALETTE: "allowlist" });
  assert.equal(empty.externalModules.palette.allowInstall, false);
  assert.ok(empty.warning);
  const open = config.palette({ OAAP_NR_PALETTE: "OPEN" });
  assert.equal(open.externalModules.palette.allowInstall, true);
  assert.equal(open.externalModules.palette.allowList, undefined);
  assert.ok(open.warning);
  const odd = config.palette({ OAAP_NR_PALETTE: "yes" });
  assert.equal(odd.externalModules.palette.allowInstall, false);
  for (const p of [config.palette({}), a, open]) {
    assert.equal(p.externalModules.palette.allowUpload, false);
    assert.equal(p.externalModules.modules.allowInstall, false);
  }
});

test("permission from groups", () => {
  const eds = new Set(["/oaap-verwalter", "/Teams/halle"]);
  assert.equal(config.permissionFor(["/x", "/Teams/halle"], eds), "*");
  assert.equal(config.permissionFor(["/Teams/halle/sub"], eds), "read");
  assert.equal(config.permissionFor(undefined, eds), "read");
  assert.equal(config.permissionFor("/oaap-verwalter", eds), "read");
});

test("origin from instance names (F1)", () => {
  assert.equal(config.origin({ OAAP_INSTANCE_NAMES: "https://a.example/ https://b.example" }), "https://a.example");
  assert.equal(config.origin({ OAAP_INSTANCE_NAMES: "a.example" }), "https://a.example");
  assert.equal(config.origin({}), "");
});
