"use strict";
// RFC-0146 Stufe 3 (§13): Flows in Forgejo, Test -> Produktion.
//
// - Die Instanz hält ihren eigenen SSH-Schlüssel (/data/oaap/git/id_ed25519);
//   der private Teil verlässt das Volume nie, die Tür zeigt nur den öffentlichen.
// - Test: Personen committen im Editor als sie selbst; diese Datei pusht das
//   aktive Projekt mit dem Schlüssel der Instanz an die Adresse, die die
//   Plattform über die Einrichtungstür gab (kind git, id remote).
// - Produktion: `release` holt genau einen Commit mit dem lesenden Schlüssel,
//   schreibt dessen Flow-Datei nach /data/flows.json und lädt die Flows neu.
//   Zugangsdaten gehen nie mit (D16).
//
// Alles, was git aufruft, geht durch `run`, damit es ohne git prüfbar ist.

const fs = require("fs");
const path = require("path");
const { execFile } = require("child_process");

const SHA = /^[0-9a-f]{40}$/;
// ssh://git@host[:port]/org/repo.git oder git@host:org/repo.git -- nie https
// (F4: HTTPS-Zugangsdaten lebten nur im Speicher), nie mit Leerzeichen.
const REMOTE = /^(ssh:\/\/[A-Za-z0-9._-]+@[A-Za-z0-9.-]+(:\d{1,5})?\/[A-Za-z0-9._\/-]+|[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[A-Za-z0-9._\/-]+)$/;
const BRANCH = /^[A-Za-z0-9._\/-]{1,100}$/;

function defaultRun(cmd, args, opts) {
  return new Promise((resolve) => {
    execFile(cmd, args, Object.assign({ timeout: 60000, maxBuffer: 32 * 1024 * 1024 }, opts || {}),
      (err, stdout, stderr) => resolve({ code: err ? (typeof err.code === "number" ? err.code : 1) : 0,
                                         out: String(stdout || ""), err: String(stderr || (err && err.message) || "") }));
  });
}

function short(s) {
  return String(s || "").replace(/\s+/g, " ").trim().slice(0, 300);
}

class Git {
  constructor(userDir, memory, opts) {
    opts = opts || {};
    this.userDir = userDir;
    this.memory = memory;
    this.dir = path.join(userDir, "oaap", "git");
    this.key = path.join(this.dir, "id_ed25519");
    this.run = opts.run || defaultRun;
    this.label = opts.label || "oaap-node-red";
  }

  sshEnv() {
    const known = path.join(this.dir, "known_hosts");
    // accept-new: der erste Kontakt merkt sich den Schlüssel des Servers,
    // jeder spätere muss derselbe sein.
    return Object.assign({}, process.env, {
      GIT_SSH_COMMAND: `ssh -i ${this.key} -o IdentitiesOnly=yes -o UserKnownHostsFile=${known} -o StrictHostKeyChecking=accept-new -o BatchMode=yes`,
      GIT_TERMINAL_PROMPT: "0",
    });
  }

  async ensureKey() {
    if (fs.existsSync(this.key) && fs.existsSync(this.key + ".pub")) return true;
    fs.mkdirSync(this.dir, { recursive: true, mode: 0o700 });
    const r = await this.run("ssh-keygen", ["-q", "-t", "ed25519", "-N", "", "-C", this.label, "-f", this.key]);
    if (r.code !== 0) throw new Error("ssh-keygen failed: " + short(r.err));
    return true;
  }

  publicKey() {
    try { return fs.readFileSync(this.key + ".pub", "utf8").trim(); } catch (e) { return ""; }
  }

  state() { return this.memory.load().git || {}; }
  setState(patch) {
    const m = this.memory.load();
    m.git = Object.assign({}, m.git || {}, patch);
    this.memory.save(m);
    return m.git;
  }

  // Das aktive Node-RED-Projekt: /data/.config.projects.json -> activeProject.
  activeProject() {
    try {
      const c = JSON.parse(fs.readFileSync(path.join(this.userDir, ".config.projects.json"), "utf8"));
      const name = c && c.activeProject;
      if (typeof name === "string" && /^[A-Za-z0-9._-]{1,100}$/.test(name)) {
        const dir = path.join(this.userDir, "projects", name);
        if (fs.existsSync(path.join(dir, ".git"))) return { name, dir };
      }
    } catch (e) { /* kein Projekt */ }
    return null;
  }

  // Welche Datei des Projekts die Flows hält (package.json -> node-red.settings.flowFile).
  static flowFileOf(pkgText) {
    try {
      const p = JSON.parse(pkgText);
      const f = p && p["node-red"] && p["node-red"].settings && p["node-red"].settings.flowFile;
      if (typeof f === "string" && /^[A-Za-z0-9._\/-]{1,200}$/.test(f) && !f.includes("..")) return f;
    } catch (e) { /* Vorgabe */ }
    return "flow.json";
  }

  async git(args, cwd) {
    return this.run("git", args, { cwd: cwd || this.userDir, env: this.sshEnv() });
  }

  // D14: was die Testinstanz läuft. clean = die Flow-Datei des Projekts
  // gleicht dem Commit (deployt und committet), pushed = der Commit liegt in Forgejo.
  // `running` (optional): async () => die Flows, die Node-RED gerade laufen
  // hat. Dann heißt clean auch: genau das, was läuft, ist committet (F15).
  async status(running) {
    const st = this.state();
    const out = { public_key: this.publicKey(), remote: st.remote || "", pushed: st.pushed || "",
                  pushed_at: st.pushed_at || "", push_error: st.push_error || "",
                  release: st.release || null };
    const p = this.activeProject();
    if (!p) return Object.assign(out, { project: "", head: "", clean: false });
    const head = await this.git(["rev-parse", "HEAD"], p.dir);
    const branch = await this.git(["rev-parse", "--abbrev-ref", "HEAD"], p.dir);
    const pkg = await this.git(["show", "HEAD:package.json"], p.dir);
    const flowFile = Git.flowFileOf(pkg.code === 0 ? pkg.out : "");
    const dirty = await this.git(["status", "--porcelain", "--", flowFile], p.dir);
    const sha = head.code === 0 ? head.out.trim() : "";
    let runs = null; // null = nicht gefragt oder keine Antwort
    if (running && SHA.test(sha)) {
      const committed = await this.git(["show", "HEAD:" + flowFile], p.dir);
      try {
        const live = await running();
        runs = committed.code === 0 && Array.isArray(live)
          && JSON.stringify(live) === JSON.stringify(JSON.parse(committed.out));
      } catch (e) { runs = null; }
    }
    const fileClean = dirty.code === 0 && dirty.out.trim() === "" && SHA.test(sha);
    return Object.assign(out, { project: p.name, branch: branch.code === 0 ? branch.out.trim() : "",
                                head: SHA.test(sha) ? sha : "", flow_file: flowFile,
                                running_is_head: runs,
                                // Wer fragt und keine Antwort bekommt, gibt nichts frei.
                                clean: fileClean && (running ? runs === true : true) });
  }

  setRemote(url, actor, at) {
    if (!REMOTE.test(url || "")) return "remote must be an SSH address (ssh://git@host:port/org/repo.git)";
    const st = this.state();
    if (st.remote === url) return null;
    this.setState({ remote: url, remote_by: actor, remote_at: at, pushed: "", push_error: "" });
    return null;
  }

  // Test: neue Commits des aktiven Projekts an die Adresse der Plattform.
  async pushIfAhead(now) {
    const st = this.state();
    if (!st.remote) return { pushed: false, why: "no remote" };
    const p = this.activeProject();
    if (!p) return { pushed: false, why: "no project" };
    const head = await this.git(["rev-parse", "HEAD"], p.dir);
    const sha = head.out.trim();
    if (head.code !== 0 || !SHA.test(sha)) return { pushed: false, why: "no commit" };
    if (st.pushed === sha) return { pushed: false, why: "up to date" };
    const br = await this.git(["rev-parse", "--abbrev-ref", "HEAD"], p.dir);
    const branch = br.out.trim();
    if (br.code !== 0 || !BRANCH.test(branch) || branch === "HEAD") return { pushed: false, why: "no branch" };
    const r = await this.git(["push", st.remote, `HEAD:refs/heads/${branch}`], p.dir);
    if (r.code !== 0) {
      this.setState({ push_error: short(r.err), push_tried: now });
      return { pushed: false, why: short(r.err) };
    }
    this.setState({ pushed: sha, pushed_at: now, pushed_branch: branch, push_error: "" });
    return { pushed: true, sha };
  }

  // Produktion: genau diesen Commit holen und seine Flows laden lassen.
  // Gibt { flows, commit, flowFile } zurück oder wirft mit einem Satz.
  async fetchRelease(commit) {
    if (!SHA.test(commit || "")) throw new Error("release needs a full commit (40 hex characters)");
    const st = this.state();
    if (!st.remote) throw new Error("no remote: the platform has not given this instance its repository yet");
    if (this.activeProject()) throw new Error("this instance has an active project of its own; a release writes only the default flow file");
    const mirror = path.join(this.dir, "mirror.git");
    if (!fs.existsSync(path.join(mirror, "HEAD"))) {
      const i = await this.run("git", ["init", "-q", "--bare", mirror], { env: this.sshEnv() });
      if (i.code !== 0) throw new Error("git init failed: " + short(i.err));
    }
    const f = await this.git(["--git-dir", mirror, "fetch", "-q", "--prune", st.remote, "+refs/heads/*:refs/heads/*"]);
    if (f.code !== 0) throw new Error("fetch failed: " + short(f.err));
    const ok = await this.git(["--git-dir", mirror, "cat-file", "-e", commit + "^{commit}"]);
    if (ok.code !== 0) throw new Error("commit " + commit.slice(0, 12) + " is not in the repository");
    const pkg = await this.git(["--git-dir", mirror, "show", commit + ":package.json"]);
    const flowFile = Git.flowFileOf(pkg.code === 0 ? pkg.out : "");
    const fl = await this.git(["--git-dir", mirror, "show", commit + ":" + flowFile]);
    if (fl.code !== 0) throw new Error("commit " + commit.slice(0, 12) + " has no " + flowFile);
    let flows;
    try { flows = JSON.parse(fl.out); } catch (e) { throw new Error(flowFile + " is not JSON"); }
    if (!Array.isArray(flows)) throw new Error(flowFile + " is not a list of nodes");
    return { flows, commit, flowFile };
  }

  // Schreibt die Flows atomar; die vorige Datei bleibt als flows.json.prev.
  writeFlows(flows) {
    const file = path.join(this.userDir, "flows.json");
    const tmp = file + ".new";
    fs.writeFileSync(tmp, JSON.stringify(flows, null, 4), "utf8");
    if (fs.existsSync(file)) fs.copyFileSync(file, file + ".prev");
    fs.renameSync(tmp, file);
    return file;
  }

  recordRelease(commit, actor, at) {
    const cur = this.state().release || {};
    const previous = cur.commit && cur.commit !== commit ? cur.commit : (cur.previous || "");
    return this.setState({ release: { commit, actor, at, previous } });
  }
}

// D15: auf einer Produktionsinstanz, die einen Stand aus Test bekam, liest
// jeder nur. Eine Produktionsinstanz ohne Test-Partner bleibt bearbeitbar.
function readOnly(env, memory) {
  if ((env.OAAP_INSTANCE_CHANNEL || "").trim() !== "production") return false;
  const g = memory.load().git || {};
  return !!(g.release && g.release.commit);
}

module.exports = { Git, readOnly, SHA, REMOTE };
