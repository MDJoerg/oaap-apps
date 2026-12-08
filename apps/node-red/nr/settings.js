// RFC-0146 Stufe 1: Node-RED als Kernkomponente.
// Diese Datei gehört dem Paket; /data/settings.js wird nie gelesen.
const path = require("path");
const oaap = require(path.join(__dirname, "node_modules", "@oaap", "node-red-setup", "config.js"));
const door = require(path.join(__dirname, "node_modules", "@oaap", "node-red-setup", "door.js"));
const git = require(path.join(__dirname, "node_modules", "@oaap", "node-red-setup", "git.js"));
const crypto = require("crypto");

const env = process.env;
const issuer = (env.OAAP_OIDC_ISSUER || "").replace(/\/+$/, "");
const origin = oaap.origin(env);
const memory = new door.Memory("/data/oaap/setup.json");
const pal = oaap.palette(env);
if (pal.warning) console.warn("oaap-node-red: " + pal.warning);

// Wer bei der Anmeldung in einer Bearbeiter-Gruppe war (D2). Node-RED legt die
// Rechte beim Anmelden in die Sitzung; ein Neustart braucht diese Liste nicht.
const permissions = new Map();

const settings = {
  uiPort: 1880,
  flowFile: "flows.json",
  // Verschlüsselt den Zugangsspeicher der Flows (D8); wird je Instanz erzeugt.
  // Fehlt er, erzeugt Node-RED selbst einen (in /data/.config.runtime.json).
  credentialSecret: env.OAAP_NR_CREDENTIAL_SECRET || undefined,
  // F2: /auth/ gehört der Plattform -- der Editor liegt unter /editor.
  httpAdminRoot: "/editor",
  httpNodeRoot: "/",
  // D4: Exec aus, überall. Function an, ohne fremde Module.
  nodesExcludes: ["90-exec.js"],
  functionExternalModules: false,
  // D3
  externalModules: pal.externalModules,
  editorTheme: {
    page: { title: "Node-RED · OAAP" },
    header: { title: "Node-RED" },
    // D6: Flows sind ein Projekt in einem Forgejo-Repo der Instanz.
    projects: { enabled: true, workflow: { mode: "manual" } },
    tours: false,
  },
  diagnostics: { enabled: false, ui: false },
  telemetry: { enabled: false },
  logging: { console: { level: "info", metrics: false, audit: true } },
};

const adminAuth = {
  // Wer aus einer Bearbeiter-Gruppe fällt, verliert das Recht spätestens nach
  // einem Arbeitstag (Vorgabe von Node-RED: sieben Tage).
  sessionExpiryTime: 8 * 3600,
};

if (issuer && env.OAAP_OIDC_CLIENT_ID && env.OAAP_OIDC_CLIENT_SECRET && origin) {
  const base = issuer + "/protocol/openid-connect";
  adminAuth.type = "strategy";
  adminAuth.strategy = {
    name: "openidconnect",
    label: env.OAAP_NR_LOGIN_LABEL || "Anmeldedienst",
    icon: "fa-sign-in",
    autoLogin: true,
    strategy: require("passport-openidconnect").Strategy,
    options: {
      issuer: issuer,
      authorizationURL: base + "/auth",
      tokenURL: base + "/token",
      userInfoURL: base + "/userinfo",
      clientID: env.OAAP_OIDC_CLIENT_ID,
      clientSecret: env.OAAP_OIDC_CLIENT_SECRET,
      callbackURL: origin + "/editor/auth/strategy/callback",
      scope: ["profile", "email"],
      verify: function (iss, profile, done) {
        const claims = (profile && profile._json) || {};
        const name = claims.preferred_username || profile.username || profile.id;
        // D15 (RFC-0146 §13): eine Produktionsinstanz, die einen Stand aus
        // Test bekam, bearbeitet niemand -- Änderungen gehen über Test.
        const ro = git.readOnly(env, memory);
        const perm = ro ? "read" : oaap.permissionFor(claims.groups, door.editorGroups(env.OAAP_NR_EDIT_GROUP, memory));
        permissions.set(name, perm);
        console.log("oaap-node-red: sign-in " + name + " -> " + (perm === "*" ? "edit" : "read") + (ro ? " (production, released)" : ""));
        done(null, { username: name });
      },
    },
  };
  adminAuth.users = function (user) {
    const perm = git.readOnly(env, memory) ? "read" : (permissions.get(user) || "read");
    return Promise.resolve({ username: user, permissions: perm });
  };
} else {
  // Ohne Realm-Client meldet sich niemand im Editor an (oaap idp app <connector> --instance <name>).
  console.warn("oaap-node-red: no realm client -- nobody can sign in to the editor");
  adminAuth.type = "credentials";
  adminAuth.users = [];
}
// RFC-0146 Stufe 3: allein die Einrichtungstür im selben Prozess lädt nach
// einer Freigabe die Flows neu (F3); der Schlüssel steht nirgends auf der Platte.
adminAuth.tokens = function (token) {
  const want = Buffer.from(oaap.localToken(), "utf8");
  const got = Buffer.from(String(token || ""), "utf8");
  const ok = got.length === want.length && crypto.timingSafeEqual(got, want);
  return Promise.resolve(ok ? { username: "oaap-platform", permissions: "*" } : null);
};
settings.adminAuth = adminAuth;
module.exports = settings;
