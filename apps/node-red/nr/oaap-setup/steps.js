"use strict";
// Die Arten git und release der Einrichtungstür (RFC-0146 Stufe 3, §13).
// Getrennt von index.js, damit sie ohne Node-RED prüfbar sind.

const fs = require("fs");
const door = require("./door");

const GIT_KINDS = ["git", "release"];

// Teilt einen POST in die Einträge, die door.post kennt, und die git-Einträge.
function split(body) {
  if (!body || typeof body !== "object" || Array.isArray(body) || body.v !== 1) throw new door.Malformed("body must be {\"v\": 1, ...}");
  if ("remove" in body) return { rest: body, git: [] };
  const items = door.list(body, "items");
  const git = items.filter((i) => i && typeof i === "object" && GIT_KINDS.includes(i.kind));
  const others = items.filter((i) => !git.includes(i));
  return { rest: others.length || !git.length ? Object.assign({}, body, { items: others }) : null, git };
}

function row(item, result, note) {
  return { kind: item.kind, id: item.id, result, note: note || "" };
}

async function apply(item, ctx) {
  const refused = door.check(item);
  if (refused) return row(item, "refused", refused);
  const git = ctx.git;
  if (item.kind === "git") {
    if ((git.state().remote || "") === item.url) return row(item, "present");
    if (ctx.dry) return row(item, "would_make");
    const err = git.setRemote(item.url, ctx.actor, ctx.now);
    if (err) return row(item, "refused", err);
    return row(item, "made", ctx.production ? "releases are fetched from here" : "new commits are pushed here");
  }
  // release
  if (!ctx.production) return row(item, "refused", "a release lands only on a production instance; this one is not (OAAP_INSTANCE_CHANNEL)");
  const cur = git.state().release || {};
  if (cur.commit === item.id) return row(item, "present");
  if (ctx.dry) return row(item, "would_make");
  let got;
  try { got = await git.fetchRelease(item.id); } catch (e) { return row(item, "refused", e.message); }
  const file = git.writeFlows(got.flows);
  try {
    await ctx.reload();
  } catch (e) {
    // Zurück auf die vorige Datei: sonst liefe nach dem nächsten Start ein
    // Stand, den niemand freigegeben hat.
    if (fs.existsSync(file + ".prev")) fs.copyFileSync(file + ".prev", file);
    return row(item, "refused", "flows written but not loaded (" + e.message + "); the previous flows are back");
  }
  git.recordRelease(item.id, ctx.actor, ctx.now);
  return row(item, "made", "flows of " + item.id.slice(0, 12) + " (" + got.flowFile + ", " + got.flows.length
             + " nodes) loaded; credentials stay this instance's own");
}

// Antwort auf GET ?kind=git | ?kind=release -- nie der private Schlüssel.
function gitView(kind, st, production, readOnly) {
  const rel = st.release || null;
  const base = { v: 1, kind, channel: production ? "production" : "other", read_only: !!readOnly,
                 public_key: st.public_key || "", remote: st.remote || "" };
  if (kind === "release") {
    return Object.assign(base, { id: (rel && rel.commit) || "", state: rel ? "present" : "absent", ready: !!rel,
                                 release: rel });
  }
  const pushed = !!st.head && st.pushed === st.head;
  return Object.assign(base, {
    id: "remote", state: st.remote ? "present" : "absent", ready: !!st.public_key,
    project: st.project || "", branch: st.branch || "", head: st.head || "", flow_file: st.flow_file || "",
    clean: !!st.clean, running_is_head: st.running_is_head === undefined ? null : st.running_is_head, pushed, pushed_at: st.pushed_at || "", push_error: st.push_error || "", release: rel,
    // D14: was eine Promotion mitnähme -- nur ein deployter, committeter und gepushter Stand.
    promotable: !!(st.head && st.clean && pushed),
  });
}

module.exports = { GIT_KINDS, split, apply, gitView };
