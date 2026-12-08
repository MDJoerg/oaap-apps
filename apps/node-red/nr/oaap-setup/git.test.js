"use strict";
// RFC-0146 Stufe 3 (§13): Schlüssel, Push nach dem Commit, Freigabe in Produktion.
// Mit echtem git gegen ein Repository auf der Platte (statt Forgejo).
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync } = require("child_process");
const door = require("./door");
const { Git, readOnly } = require("./git");
const steps = require("./steps");

function tmp(p) { return fs.mkdtempSync(path.join(os.tmpdir(), p)); }
function sh(cwd, ...args) { return execFileSync("git", args, { cwd, encoding: "utf8" }).trim(); }

function instance() {
  const userDir = tmp("nr-git-");
  const memory = new door.Memory(path.join(userDir, "oaap", "setup.json"));
  return { userDir, memory, git: new Git(userDir, memory, { label: "test" }) };
}

// Ein Node-RED-Projekt, wie der Editor es anlegt: package.json + flow.json.
function project(userDir, flows) {
  const dir = path.join(userDir, "projects", "halle");
  fs.mkdirSync(dir, { recursive: true });
  sh(dir, "init", "-q", "-b", "main");
  sh(dir, "config", "user.email", "ev23-ta@example.invalid");
  sh(dir, "config", "user.name", "ev23-ta");
  fs.writeFileSync(path.join(dir, "package.json"), JSON.stringify({ name: "halle", "node-red": { settings: { flowFile: "flow.json", credentialsFile: "flow_cred.json" } } }));
  fs.writeFileSync(path.join(dir, "flow.json"), JSON.stringify(flows));
  fs.writeFileSync(path.join(dir, "flow_cred.json"), JSON.stringify({ $: "secret-of-test" }));
  sh(dir, "add", ".");
  sh(dir, "commit", "-q", "-m", "erste Flows");
  fs.writeFileSync(path.join(userDir, ".config.projects.json"), JSON.stringify({ activeProject: "halle" }));
  return dir;
}

test("the instance makes its key once and shows only the public half", async () => {
  const { git } = instance();
  await git.ensureKey();
  const pub = git.publicKey();
  assert.match(pub, /^ssh-ed25519 /);
  await git.ensureKey();
  assert.equal(git.publicKey(), pub);
  const st = await git.status();
  assert.equal(st.public_key, pub);
  assert.ok(!JSON.stringify(steps.gitView("git", st, false, false)).includes("PRIVATE"));
});

test("only an SSH address is a remote", () => {
  const { git } = instance();
  assert.match(git.setRemote("https://git.example/org/r.git", "jo", "t"), /SSH/);
  assert.match(git.setRemote("ssh://git@host/org/r.git; rm -rf /", "jo", "t"), /SSH/);
  assert.equal(git.setRemote("ssh://git@git.inv1.example:2222/inv1/flows-halle.git", "jo", "t"), null);
  assert.equal(git.setRemote("git@git.inv1.example:inv1/flows-halle.git", "jo", "t"), null);
});

test("test instance: status, clean, push after a commit", async () => {
  const { userDir, git } = instance();
  const bare = tmp("nr-bare-");
  sh(bare, "init", "-q", "--bare");
  const dir = project(userDir, [{ id: "a", type: "tab" }]);
  let st = await git.status();
  assert.equal(st.project, "halle");
  assert.equal(st.branch, "main");
  assert.equal(st.head, sh(dir, "rev-parse", "HEAD"));
  assert.equal(st.clean, true);
  assert.equal(steps.gitView("git", st, false, false).promotable, false); // noch nicht gepusht

  assert.equal((await git.pushIfAhead("t1")).why, "no remote");
  git.setState({ remote: bare }); // im Test eine Platte statt Forgejo
  const r = await git.pushIfAhead("t1");
  assert.equal(r.pushed, true, JSON.stringify(r));
  assert.equal(sh(bare, "rev-parse", "refs/heads/main"), st.head);
  assert.equal((await git.pushIfAhead("t2")).why, "up to date");
  st = await git.status();
  assert.equal(steps.gitView("git", st, false, false).promotable, true);

  // F15: was läuft, zählt -- eine committete Datei, die Node-RED nicht lädt, ist nicht freigebbar
  const committed = [{ id: "a", type: "tab" }];
  assert.equal((await git.status(async () => committed)).running_is_head, true);
  assert.equal((await git.status(async () => committed)).clean, true);
  const other = await git.status(async () => [{ id: "a", type: "tab", label: "anders" }]);
  assert.equal(other.running_is_head, false);
  assert.equal(steps.gitView("git", other, false, false).running_is_head, false); // die Tür sagt es
  assert.equal(other.clean, false);
  assert.equal(steps.gitView("git", other, false, false).promotable, false);
  const silent = await git.status(async () => { throw new Error("503"); });
  assert.equal(silent.running_is_head, null); // keine Antwort: nichts freigeben
  assert.equal(silent.clean, false);

  // deployt, aber nicht committet: nicht freigebbar (D14)
  fs.writeFileSync(path.join(dir, "flow.json"), JSON.stringify([{ id: "b", type: "tab" }]));
  st = await git.status();
  assert.equal(st.clean, false);
  assert.equal(steps.gitView("git", st, false, false).promotable, false);
});

test("production: release fetches exactly one commit, loads it, reads only afterwards", async () => {
  const t = instance();
  const bare = tmp("nr-bare-");
  sh(bare, "init", "-q", "--bare");
  const dir = project(t.userDir, [{ id: "a", type: "tab", label: "eins" }]);
  t.git.setState({ remote: bare });
  await t.git.pushIfAhead("t1");
  const first = sh(dir, "rev-parse", "HEAD");
  fs.writeFileSync(path.join(dir, "flow.json"), JSON.stringify([{ id: "a", type: "tab", label: "zwei" }, { id: "n", type: "inject", z: "a" }]));
  sh(dir, "commit", "-q", "-am", "zweite");
  await t.git.pushIfAhead("t2");
  const second = sh(dir, "rev-parse", "HEAD");

  const p = instance();
  p.git.setState({ remote: bare });
  const env = { OAAP_INSTANCE_CHANNEL: "production" };
  assert.equal(readOnly(env, p.memory), false); // ohne Freigabe bearbeitbar
  let reloads = 0;
  const ctx = { git: p.git, actor: "ev23-ta", production: true, now: "t3", reload: async () => { reloads++; } };

  const item = { kind: "release", id: first };
  assert.equal((await steps.apply(item, Object.assign({}, ctx, { production: false }))).result, "refused");
  assert.equal((await steps.apply(item, Object.assign({}, ctx, { dry: true }))).result, "would_make");
  const made = await steps.apply(item, ctx);
  assert.equal(made.result, "made", made.note);
  assert.equal(reloads, 1);
  const flows = JSON.parse(fs.readFileSync(path.join(p.userDir, "flows.json"), "utf8"));
  assert.equal(flows[0].label, "eins");
  assert.equal(fs.existsSync(path.join(p.userDir, "flow_cred.json")), false); // D16
  assert.equal(readOnly(env, p.memory), true);
  assert.equal(readOnly({ OAAP_INSTANCE_CHANNEL: "test" }, p.memory), false);
  assert.equal((await steps.apply(item, ctx)).result, "present");
  assert.equal(reloads, 1);

  const next = await steps.apply({ kind: "release", id: second }, ctx);
  assert.equal(next.result, "made", next.note);
  assert.equal(p.git.state().release.previous, first);
  assert.equal(JSON.parse(fs.readFileSync(path.join(p.userDir, "flows.json"), "utf8")).length, 2);

  // Zurück = Freigabe des vorigen Commits
  assert.equal((await steps.apply({ kind: "release", id: first }, ctx)).result, "made");
  assert.equal(p.git.state().release.previous, second);

  // Laden scheitert: die vorige Datei kommt zurück, nichts wird vermerkt
  const failing = Object.assign({}, ctx, { reload: async () => { throw new Error("503"); } });
  const bad = await steps.apply({ kind: "release", id: second }, failing);
  assert.equal(bad.result, "refused");
  assert.match(bad.note, /previous flows are back/);
  assert.equal(JSON.parse(fs.readFileSync(path.join(p.userDir, "flows.json"), "utf8"))[0].label, "eins");
  assert.equal(p.git.state().release.commit, first);

  // ein Commit, den es nicht gibt
  const none = await steps.apply({ kind: "release", id: "0".repeat(40) }, ctx);
  assert.equal(none.result, "refused");
  assert.match(none.note, /not in the repository/);
});

test("release refuses on an instance with its own project", async () => {
  const p = instance();
  project(p.userDir, []);
  p.git.setState({ remote: "/nowhere" });
  const r = await steps.apply({ kind: "release", id: "a".repeat(40) },
    { git: p.git, actor: "x", production: true, now: "t", reload: async () => {} });
  assert.equal(r.result, "refused");
  assert.match(r.note, /active project/);
});

test("split and check route the git kinds", () => {
  const s = steps.split({ v: 1, items: [{ kind: "editors", id: "/a" }, { kind: "git", id: "remote", url: "ssh://git@h/o/r.git" }] });
  assert.equal(s.rest.items.length, 1);
  assert.equal(s.git.length, 1);
  assert.equal(steps.split({ v: 1, items: [{ kind: "release", id: "a".repeat(40) }] }).rest, null);
  assert.throws(() => steps.split({ items: [] }), door.Malformed);
  assert.match(door.check({ kind: "git", id: "origin", url: "x" }), /only the id remote/);
  assert.match(door.check({ kind: "release", id: "abc" }), /full commit/);
  assert.match(door.check({ kind: "git", id: "remote", url: "x", key: "y" }), /no secrets/);
});

test("git remote item: made, present, refused", async () => {
  const { git } = instance();
  const ctx = { git, actor: "jo", production: false, now: "t" };
  const it = { kind: "git", id: "remote", url: "ssh://git@h:2222/o/r.git" };
  assert.equal((await steps.apply(it, ctx)).result, "made");
  assert.equal((await steps.apply(it, ctx)).result, "present");
  assert.equal((await steps.apply({ kind: "git", id: "remote", url: "http://h/o/r" }, ctx)).result, "refused");
});
