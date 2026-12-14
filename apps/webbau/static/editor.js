// Webbaukasten: der Rahmen um die Vorschau. Palette (ziehen oder klicken), Seiten,
// Seiteneinstellungen mit Ampel, Design für alles, Veröffentlichen. Bearbeitet wird
// in der Vorschau selbst (inpage.js); dieser Teil hört über postMessage mit.
(function () {
  "use strict";
  var BOOT = JSON.parse(document.getElementById("wb-boot").textContent);
  var frame = document.getElementById("frame");
  var state = {site: null, checks: {}, page: "", history: {undo: 0, redo: 0}};
  try { state.page = sessionStorage.getItem("wb-page") || ""; } catch (e) {}
  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
    return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; }); };

  function post(url, body) {
    setStatus("saving");
    return fetch(url, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Webbau": "1"}, body: JSON.stringify(body)})
      .then(function (r) { return r.json().then(function (j) {
        if (!r.ok) { setStatus("error", j.error); throw new Error(j.error); }
        if (j.history) takeHistory(j.history);
        if (j.indexnow !== undefined) state.indexnow = j.indexnow;
        if (j.targets !== undefined) state.targets = j.targets;
        setStatus("saved"); if (j.site) take(j.site, j.checks); return j; }); });
  }
  function op(o) { o.page = o.page === undefined ? state.page : o.page; return post("/edit/api/op", o); }
  function setStatus(s, text) {
    var el = $("status");
    el.className = "wb-status wb-st-" + s;
    el.textContent = text || {saving: "Speichert …", saved: "Gespeichert", dirty: "Ungespeichert …",
                              error: "Fehler"}[s] || "";
  }
  function pageOf(slug) {
    return (state.site.pages.filter(function (p) { return p.slug === slug; })[0]) || state.site.pages[0];
  }
  function show(slug) {
    state.page = pageOf(slug).slug;
    try { sessionStorage.setItem("wb-page", state.page); } catch (e) {}
    frame.src = "/edit/preview/" + (state.page ? state.page + "/" : "");
    renderAll();
  }
  function reloadFrame() { frame.contentWindow && frame.contentWindow.location.reload(); }

  function take(site, checks) {
    state.site = site; if (checks) state.checks = checks;
    if (!state.site.pages.some(function (p) { return p.slug === state.page; })) state.page = "";
    renderAll();
  }

  // ----------------------------------------------------------- Rückgängig
  function takeHistory(h) {
    state.history = h; state.dirty = false;
    $("undo").disabled = !h.undo; $("redo").disabled = !h.redo;
    $("undo").title = h.undo ? "Rückgängig: " + (h.undo_label || "letzte Änderung") + " (Strg+Z)" : "Nichts rückgängig zu machen";
    $("redo").title = h.redo ? "Wiederholen: " + (h.redo_label || "Änderung") + " (Strg+Y)" : "Nichts zu wiederholen";
  }
  // Erst schreibt die Vorschau weg, was noch getippt in der Warteschlange steht.
  function settle() {
    return new Promise(function (res) {
      var done = false;
      function on(e) {
        if (e.origin === location.origin && e.data && e.data.wb && e.data.type === "flushed") finish();
      }
      function finish() { if (done) return; done = true; window.removeEventListener("message", on); res(); }
      window.addEventListener("message", on);
      try { frame.contentWindow.postMessage({wb: 1, type: "flush"}, location.origin); } catch (x) { finish(); }
      setTimeout(finish, 2000);
    });
  }
  var stepping = false;
  function step(what) {
    // Getipptes, das noch nicht gespeichert ist, zählt als letzte Änderung.
    if (stepping || !(state.history[what] || (what === "undo" && state.dirty))) return;
    stepping = true;
    settle().then(function () { return post("/edit/api/" + what, {}); })
      .then(function (j) { setStatus("saved", what === "undo" ? "Rückgängig gemacht" : "Wiederholt"); reloadFrame(); },
            function () {})
      .then(function () { stepping = false; });
  }
  $("undo").addEventListener("click", function () { step("undo"); });
  $("redo").addEventListener("click", function () { step("redo"); });
  document.addEventListener("keydown", function (e) {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    var k = e.key.toLowerCase();
    if (k !== "z" && k !== "y") return;
    var t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    e.preventDefault(); step((k === "y" || e.shiftKey) ? "redo" : "undo");
  });

  // ----------------------------------------------------------- Fassungen
  function fmt(at) {
    return new Date(at).toLocaleString("de-DE", {dateStyle: "medium", timeStyle: "medium"});
  }
  function loadVersions() {
    fetch("/edit/api/versions", {credentials: "same-origin"}).then(function (r) { return r.json(); })
      .then(function (j) { renderVersions(j.versions || []); });
  }
  function renderVersions(vs) {
    $("versions").innerHTML = vs.length ? vs.map(function (v) {
      return '<li><div><b>' + esc(fmt(v.at)) + '</b>' + (v.live ? ' <span class="wb-live">öffentlich</span>' : "") +
        '<small>' + (v.by ? "von " + esc(v.by) + " · " : "") + v.pages.length + " Seite(n)</small></div>" +
        '<button type="button" class="oaap-btn" data-restore="' + esc(v.id) + '">In den Entwurf holen</button></li>';
    }).join("") : '<li class="wb-muted">Noch nichts veröffentlicht.</li>';
  }
  $("versions").addEventListener("click", function (e) {
    var id = e.target.dataset.restore; if (!id) return;
    if (!confirm("Diese Fassung in den Entwurf holen? Ihr jetziger Entwurf lässt sich mit „Rückgängig“ zurückholen. " +
                 "Öffentlich wird sie erst mit „Veröffentlichen“.")) return;
    settle().then(function () { return post("/edit/api/restore", {id: id}); })
      .then(function () { setStatus("saved", "Fassung geholt"); show(state.page); }, function () {});
  });

  // ----------------------------------------------------------- Stimmen (0.7.0)
  function loadVoices() {
    fetch("/edit/api/voices", {credentials: "same-origin"}).then(function (r) { return r.json(); })
      .then(function (j) { renderVoices(j.voices || []); }, function () {});
  }
  function renderVoices(vs) {
    var n = $("voicen"); n.hidden = !vs.length; n.textContent = vs.length;
    $("voices").innerHTML = vs.length ? vs.map(function (v) {
      var st = +v.stars ? '<span class="wb-vstars" aria-label="' + v.stars + ' von 5 Sternen">' +
        "★★★★★".slice(0, +v.stars) + "</span> " : "";
      return '<li><div class="wb-vhead"><b>' + esc(v.name) + "</b>" + (v.role ? " · " + esc(v.role) : "") +
        '<small>' + esc(fmt(v.at)) + " · " + esc(v.where) + "</small></div>" +
        "<p>" + st + esc(v.text) + "</p>" +
        '<div class="wb-vact">' + (v.ok ? '<button type="button" class="oaap-btn oaap-btn-primary" data-vok="' + esc(v.id) +
        '">Freigeben</button>' : "") + '<button type="button" class="oaap-btn" data-vno="' + esc(v.id) + '">Ablehnen</button></div></li>';
    }).join("") : '<li class="wb-muted">Keine Stimme wartet auf Freigabe.</li>';
  }
  $("voices").addEventListener("click", function (e) {
    var ok = e.target.dataset.vok, no = e.target.dataset.vno;
    if (!ok && !no) return;
    if (no && !confirm("Diese Stimme ablehnen? Sie wird gelöscht und erscheint nicht.")) return;
    settle().then(function () { return post("/edit/api/voice", {id: ok || no, action: ok ? "accept" : "reject"}); })
      .then(function (j) {
        renderVoices(j.voices || []);
        setStatus("saved", ok ? "Freigegeben – erscheint nach dem Veröffentlichen" : "Abgelehnt");
        if (ok) reloadFrame();
      }, function () { loadVoices(); });
  });

  // ----------------------------------------------------------- Palette
  var ICONS = {hero: "▀", text_image: "▤", text: "≡", events: "📅", cards: "👥", sponsors: "★", cta: "➜", contact: "✉", form: "✍", process: "⚙",
               features: "▦", gallery: "🖼", faq: "?", pricing: "€", hours: "🕑", stats: "#", quotes: "❝", news: "📰"};
  function renderPalette() {
    $("palette").innerHTML = BOOT.blocks.map(function (b) {
      return '<button type="button" class="wb-tile" draggable="true" data-block="' + b.type + '">' +
        '<span class="wb-tile-ic">' + (ICONS[b.type] || "□") + '</span><b>' + esc(b.label) +
        '</b><small>' + esc(b.hint) + '</small></button>';
    }).join("");
    $("palette").querySelectorAll(".wb-tile").forEach(function (t) {
      t.addEventListener("dragstart", function (e) {
        e.dataTransfer.setData("text/x-wb-block", t.dataset.block);
        e.dataTransfer.effectAllowed = "copy";
        frame.classList.add("wb-drop-target");
      });
      t.addEventListener("dragend", function () { frame.classList.remove("wb-drop-target"); });
      t.addEventListener("click", function () {
        frame.contentWindow.postMessage({wb: 1, type: "add", block: t.dataset.block}, location.origin);
      });
    });
  }

  // ----------------------------------------------------------- Seiten
  function renderPages() {
    var sel = $("pagesel");
    sel.innerHTML = state.site.pages.map(function (p) {
      return '<option value="' + esc(p.slug) + '"' + (p.slug === state.page ? " selected" : "") + ">" +
        esc(p.title) + (p.slug ? "" : " (Start)") + "</option>";
    }).join("");
    var legal = ["impressum", "datenschutz"];
    $("pages").innerHTML = state.site.pages.map(function (p, i) {
      var fixed = !p.slug || legal.indexOf(p.slug) >= 0;
      var bad = (state.checks[p.slug] || []).filter(function (c) { return c[0] === "err"; }).length;
      return '<li' + (p.slug === state.page ? ' class="cur"' : "") + '><a href="#" data-go="' + esc(p.slug) + '">' +
        esc(p.title) + '</a><small>/' + esc(p.slug) + (p.in_menu || !p.slug ? "" : " · nicht im Menü") + '</small>' +
        (bad ? '<span class="wb-dot err" title="' + bad + ' rote Punkte"></span>' : "") +
        '<span class="wb-pg-tools">' +
        (fixed ? "" : '<button type="button" data-mv="' + esc(p.slug) + '" data-by="-1" title="Nach oben"' + (i <= 1 ? " disabled" : "") + '>↑</button>' +
          '<button type="button" data-mv="' + esc(p.slug) + '" data-by="1" title="Nach unten">↓</button>' +
          '<button type="button" data-del="' + esc(p.slug) + '" title="Seite löschen">✕</button>') +
        "</span></li>";
    }).join("");
  }
  $("pages").addEventListener("click", function (e) {
    var t = e.target;
    if (t.dataset.go !== undefined) { e.preventDefault(); show(t.dataset.go); }
    if (t.dataset.mv) op({op: "move_page", page: t.dataset.mv, by: +t.dataset.by});
    if (t.dataset.del && confirm("Seite „" + pageOf(t.dataset.del).title + "“ löschen?"))
      op({op: "delete_page", page: t.dataset.del}).then(function () { show(""); });
  });
  $("pagesel").addEventListener("change", function () { show(this.value); });
  $("addpage").addEventListener("submit", function (e) {
    e.preventDefault();
    var f = e.target;
    op({op: "add_page", page: "", title: f.title.value}).then(function (j) { f.reset(); show(j.slug); });
  });

  // ----------------------------------------------------------- Seite + Ampel
  function renderPageForm() {
    var p = pageOf(state.page);
    var home = !p.slug, legal = p.slug === "impressum" || p.slug === "datenschutz";
    $("pageform").innerHTML =
      '<label>Name im Menü<input name="title" value="' + esc(p.title) + '"></label>' +
      (home || legal ? "" : '<label>Adresse<span class="wb-pre">/<input name="slug" value="' + esc(p.slug) + '">/</span></label>') +
      '<label>Beschreibung für Suchmaschinen <small id="dlen"></small><textarea name="description" rows="3" ' +
      'placeholder="Ein, zwei Sätze: worum geht es auf dieser Seite?">' + esc(p.description) + '</textarea></label>' +
      (home ? "" : '<label class="wb-check"><input type="checkbox" name="in_menu"' + (p.in_menu ? " checked" : "") + '> im Menü zeigen</label>') +
      '<div class="wb-serp"><div class="wb-serp-url">' + esc((BOOT.site_url || "https://…") + "/" + (p.slug ? p.slug + "/" : "")) +
      '</div><div class="wb-serp-title">' + esc(home ? state.site.design.site_name : p.title + " · " + state.site.design.site_name) +
      '</div><div class="wb-serp-desc">' + esc(p.description || "(keine Beschreibung)") + '</div></div>';
    var f = $("pageform");
    var d = f.querySelector("[name=description]");
    var len = function () { $("dlen").textContent = d.value.length + " / 70–160"; };
    len(); d.addEventListener("input", len);
    f.querySelectorAll("input,textarea").forEach(function (inp) {
      inp.addEventListener("change", function () {
        var o = {op: "set_page"};
        o[inp.name] = inp.type === "checkbox" ? inp.checked : inp.value;
        op(o).then(function (j) { if (j.slug) state.page = j.slug; show(state.page); }, function () { renderPageForm(); });
      });
    });
    var cs = state.checks[p.slug] || [];
    $("checks").innerHTML = cs.map(function (c) {
      return '<li class="wb-ck-' + c[0] + '"><span class="wb-dot ' + c[0] + '"></span>' + esc(c[1]) + "</li>";
    }).join("");
  }

  // ----------------------------------------------------------- Design
  function renderDesign() {
    var d = state.site.design;
    var styles = BOOT.templates.styles;
    $("designform").innerHTML =
      '<button type="button" class="oaap-btn wb-restart" id="restart">✨ Mit einer Vorlage neu beginnen …</button>' +
      '<label>Name der Seite<input name="site_name" value="' + esc(d.site_name) + '"></label>' +
      '<div class="wb-lbl">Stil</div><div class="wb-styles">' + styles.map(function (st) {
        return '<button type="button" class="wb-style' + ((d.style || "klar") === st.id ? " on" : "") + '" data-style="' + st.id + '">' +
          '<b>' + esc(st.label) + '</b><small>' + esc(st.hint) + '</small></button>';
      }).join("") + '</div>' +
      '<div class="wb-lbl">Farben</div><div class="wb-presets">' + BOOT.presets.map(function (p) {
        var on = p[1] === d.primary && p[2] === d.accent;
        return '<button type="button" class="wb-preset' + (on ? " on" : "") + '" data-p="' + p[1] + '" data-a="' + p[2] + '" title="' + esc(p[0]) + '">' +
          '<span style="background:' + p[1] + '"></span><span style="background:' + p[2] + '"></span><small>' + esc(p[0]) + '</small></button>';
      }).join("") + '</div>' +
      '<div class="wb-row"><label>Hauptfarbe<input type="color" name="primary" value="' + esc(d.primary) + '"></label>' +
      '<label>Akzent<input type="color" name="accent" value="' + esc(d.accent) + '"></label></div>' +
      '<label>Schrift<select name="font">' + BOOT.fonts.map(function (f) {
        return '<option value="' + f[0] + '"' + (f[0] === d.font ? " selected" : "") + ">" + esc(f[1]) + "</option>"; }).join("") +
      '</select></label>' +
      '<div class="wb-lbl">Logo</div><div class="wb-row">' +
      (d.logo ? '<img class="wb-logo-prev" src="/edit/media/' + esc(d.logo.src_small) + '" alt="">' : '<span class="wb-muted">keins</span>') +
      '<button type="button" class="oaap-btn" id="logo">' + (d.logo ? "Ersetzen" : "Hochladen") + '</button>' +
      (d.logo ? '<button type="button" class="oaap-btn" id="nologo">Entfernen</button>' : "") + '</div>' +
      '<label>Fußzeile<input name="footer" value="' + esc(d.footer) + '" placeholder="© ' + new Date().getFullYear() + " " + esc(d.site_name) + '"></label>';
    var f = $("designform");
    f.querySelectorAll("input,select").forEach(function (inp) {
      inp.addEventListener("change", function () {
        var o = {op: "set_design", page: ""}; o[inp.name] = inp.value;
        op(o).then(reloadFrame, function () { renderDesign(); });
      });
    });
    f.querySelectorAll(".wb-style").forEach(function (b) {
      b.addEventListener("click", function () {
        op({op: "set_design", page: "", style: b.dataset.style}).then(function () { reloadFrame(); renderDesign(); });
      });
    });
    $("restart").addEventListener("click", function () { Wizard.open(); });
    f.querySelectorAll(".wb-preset").forEach(function (b) {
      b.addEventListener("click", function () {
        op({op: "set_design", page: "", primary: b.dataset.p, accent: b.dataset.a}).then(reloadFrame);
      });
    });
    $("logo").addEventListener("click", function () {
      var inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/png,image/webp,image/jpeg";
      inp.onchange = function () {
        var file = inp.files[0]; if (!file) return;
        createImageBitmap(file).then(function (bmp) {
          var s = Math.min(1, 256 / Math.max(bmp.width, bmp.height));
          var c = document.createElement("canvas"); c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
          c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
          var data = c.toDataURL("image/png").split(",")[1];
          return post("/edit/api/upload", {large: data, w: c.width, h: c.height});
        }).then(function (j) { return op({op: "set_design", page: "", logo: j.image}); }).then(reloadFrame);
      };
      inp.click();
    });
    if ($("nologo")) $("nologo").addEventListener("click", function () {
      op({op: "set_design", page: "", logo: null}).then(reloadFrame);
    });
  }

  // ----------------------------------------------------------- Sichtbarkeit
  var VIS = {search: true, ai: "yes", share_image: null, indexnow: false, indexnow_key: "", verify_google: "", verify_bing: ""};
  function vis() { var v = {}, s = state.site.visibility || {}; for (var k in VIS) v[k] = k in s ? s[k] : VIS[k]; return v; }
  function firstImage(p) {
    for (var i = 0; i < p.blocks.length; i++) {
      var b = p.blocks[i]; if (b.image) return b.image;
      var its = b.items || []; for (var j = 0; j < its.length; j++) if (its[j].image) return its[j].image;
    }
    return null;
  }
  function host() { try { return new URL(BOOT.site_url).host; } catch (e) { return "ihre-seite.de"; } }
  function renderSeen() {
    var v = vis(), d = state.site.design, home = state.site.pages[0];
    var img = v.share_image || firstImage(home) || d.logo;
    var from = v.share_image ? "eigenes Bild" : firstImage(home) ? "erstes Bild der Startseite" : d.logo ? "Logo" : "";
    var pub = state.site.published, live = pub && pub.rev === state.site.rev;
    var ix = state.indexnow;
    var base = BOOT.site_url || "";
    $("seenform").innerHTML =
      '<p class="wb-hint">Wer Ihre Seite finden und lesen darf. Änderungen gelten ab dem nächsten „Veröffentlichen“.</p>' +
      '<div class="wb-lbl">Suchmaschinen</div>' +
      '<label class="wb-check"><input type="checkbox" name="search"' + (v.search ? " checked" : "") + '> Die Seite darf bei Google, Bing &amp; Co. erscheinen</label>' +
      (v.search ? "" : '<p class="wb-warn">Aus: Suchmaschinen und KI-Dienste werden ausgesperrt – gut, solange die Seite noch im Aufbau ist.</p>') +
      '<div class="wb-lbl">KI-Assistenten <small class="wb-muted">ChatGPT, Claude, Perplexity, Gemini …</small></div>' +
      '<div class="wb-ai"' + (v.search ? "" : ' aria-disabled="true"') + '>' + BOOT.ai_modes.map(function (m) {
        return '<button type="button" class="wb-ai-opt' + (v.ai === m[0] ? " on" : "") + '" data-ai="' + m[0] + '"' + (v.search ? "" : " disabled") + '>' +
          '<b>' + esc(m[1]) + '</b><small>' + esc(m[2]) + '</small></button>';
      }).join("") + '</div>' +
      '<p class="wb-hint">Seriöse Dienste halten sich an diese Bitte (robots.txt); ein Schloss ist sie nicht.' +
      (v.ai !== "no" && v.search ? ' Für sie liegt eine kurze Übersicht der Seite unter <code>/llms.txt</code>.' : "") + '</p>' +
      '<div class="wb-lbl">Bild für geteilte Links</div>' +
      '<div class="wb-share"><div class="wb-share-img">' + (img ? '<img src="/edit/media/' + esc(img.src_small) + '" alt="">' : '<span>kein Bild</span>') + '</div>' +
      '<div class="wb-share-txt"><small>' + esc(host()) + '</small><b>' + esc(d.site_name) + '</b><span>' + esc(home.description || "") + '</span></div></div>' +
      '<p class="wb-hint">So sieht ein Link auf Ihre Startseite in WhatsApp, Signal, LinkedIn oder Mastodon aus' +
      (from ? " (" + from + ")" : "") + '. Ein eigenes Bild wird auf 1200 × 630 zugeschnitten.</p>' +
      '<div class="wb-row"><button type="button" class="oaap-btn" id="shareimg">' + (v.share_image ? "Anderes Bild" : "Eigenes Bild wählen") + '</button>' +
      (v.share_image ? '<button type="button" class="oaap-btn" id="noshare">Entfernen</button>' : "") + '</div>' +
      '<div class="wb-lbl">Sofort Bescheid geben</div>' +
      '<label class="wb-check"><input type="checkbox" name="indexnow"' + (v.indexnow ? " checked" : "") + (v.search ? "" : " disabled") +
      '> Nach dem Veröffentlichen Suchmaschinen melden, was neu ist (IndexNow)</label>' +
      '<p class="wb-hint">Bing (und was Bing nutzt, etwa DuckDuckGo), Yandex und Seznam sehen Änderungen dann in Minuten statt Tagen. Gesendet werden nur die Adressen. Google nimmt nicht teil.' +
      (ix && v.indexnow ? '<br>Zuletzt: ' + esc(fmt(ix.at)) + " · " + ix.count + " Adresse(n) · " + '<span class="' + (ix.ok ? "wb-ok" : "wb-bad") + '">' + esc(ix.says) + "</span>" : "") + '</p>' +
      '<details class="wb-more"' + (v.verify_google || v.verify_bing ? " open" : "") + '><summary>Für Fortgeschrittene</summary>' +
      '<label>Google Search Console: Bestätigungscode<input name="verify_google" value="' + esc(v.verify_google) + '" placeholder="Code oder &lt;meta …&gt; einfügen"></label>' +
      '<label>Bing Webmaster Tools: Bestätigungscode<input name="verify_bing" value="' + esc(v.verify_bing) + '" placeholder="Code oder &lt;meta …&gt; einfügen"></label>' +
      '<p class="wb-hint">Damit beweisen Sie Google oder Bing, dass die Seite Ihnen gehört, und sehen dort, wie oft sie gefunden wird.</p>' +
      (live && base ? '<p class="wb-hint">Ansehen: <a href="/robots.txt" target="_blank" rel="noopener">robots.txt</a> · ' +
        '<a href="/sitemap.xml" target="_blank" rel="noopener">sitemap.xml</a>' +
        (v.ai !== "no" && v.search ? ' · <a href="/llms.txt" target="_blank" rel="noopener">llms.txt</a>' : "") + '</p>' : "") +
      '</details>';
    var f = $("seenform");
    f.querySelectorAll("input").forEach(function (inp) {
      inp.addEventListener("change", function () {
        var o = {op: "set_visibility", page: ""};
        o[inp.name] = inp.type === "checkbox" ? inp.checked : inp.value;
        op(o).then(renderSeen, renderSeen);
      });
    });
    f.querySelectorAll(".wb-ai-opt").forEach(function (b) {
      b.addEventListener("click", function () { op({op: "set_visibility", page: "", ai: b.dataset.ai}).then(renderSeen); });
    });
    $("shareimg").addEventListener("click", function () {
      var inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/png,image/webp,image/jpeg";
      inp.onchange = function () {
        var file = inp.files[0]; if (!file) return;
        createImageBitmap(file).then(function (bmp) {
          // füllend zuschneiden, Mitte bleibt: 1200 × 630 und 600 × 315, als JPEG (kennt jeder Messenger)
          function cut(w, h) {
            var c = document.createElement("canvas"); c.width = w; c.height = h;
            var s = Math.max(w / bmp.width, h / bmp.height), dw = bmp.width * s, dh = bmp.height * s;
            var g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, w, h);
            g.drawImage(bmp, (w - dw) / 2, (h - dh) / 2, dw, dh);
            return c.toDataURL("image/jpeg", 0.86).split(",")[1];
          }
          return post("/edit/api/upload", {large: cut(1200, 630), small: cut(600, 315), w: 1200, h: 630});
        }).then(function (j) {
          j.image.alt = state.site.design.site_name;
          return op({op: "set_visibility", page: "", share_image: j.image});
        }).then(renderSeen, function () { setStatus("error", "Das Bild ließ sich nicht lesen."); });
      };
      inp.click();
    });
    if ($("noshare")) $("noshare").addEventListener("click", function () {
      op({op: "set_visibility", page: "", share_image: null}).then(renderSeen);
    });
  }

  // ----------------------------------------------------------- Veröffentlichen
  // Redaktion (RFC-0151): Veröffentlichen geht an Test (wenn es eines gibt), Übernehmen an Produktiv.
  function vlabel(l) {      // die Fassung heißt nach ihrer Zeit (UTC) -- gezeigt in Ortszeit
    if (!l || !l.version) return "–";
    var v = l.version, d = new Date(Date.UTC(+v.slice(0, 4), +v.slice(4, 6) - 1, +v.slice(6, 8), +v.slice(9, 11),
                                             +v.slice(11, 13), +v.slice(13, 15)));
    return d.toLocaleString("de-DE", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
  }
  function renderOffice(dirty) {
    var t = state.targets || {test: "", production: "", live: {}}, live = t.live || {};
    var first = t.test ? "test" : t.production ? "production" : "";
    $("publish").disabled = !first || !dirty;
    $("publish").textContent = !first ? "Erst ein Ziel wählen" : dirty ? (first === "test" ? "Auf Test veröffentlichen" :
      "Veröffentlichen") : (first === "test" ? "Auf Test ✓" : "Veröffentlicht ✓");
    var pr = $("promote");
    pr.hidden = !(t.test && t.production);
    var lt = live.test || {}, lp = live.production || {};
    pr.disabled = !lt.version || lt.version === lp.version;
    pr.textContent = lt.version && lt.version === lp.version ? "Produktiv = Test ✓" : "Auf Produktiv übernehmen";
    $("pubinfo").textContent = (t.test ? "Test: " + vlabel(lt) + " · " : "") + (t.production ? "Produktiv: " + vlabel(lp) : "") +
      (dirty && first ? " · Änderungen noch nicht " + (first === "test" ? "auf Test" : "öffentlich") : "");
    var open = (first && live[first] && live[first].url) || "";
    $("openpub").hidden = !open; if (open) $("openpub").href = open + "/";
    $("openpub").textContent = first === "test" ? "Test-Seite" : "Öffentliche Seite";
  }
  if (BOOT.mode === "office") $("promote").addEventListener("click", function () {
    if (!confirm("Die Fassung, die auf Test steht, auf die Produktiv-Ausgabe übernehmen? Besucher sehen sie danach sofort.")) return;
    post("/edit/api/promote", {}).then(function (j) {
      setStatus("saved", "Auf Produktiv übernommen (" + j.result.sent + " von " + j.result.total + " Dateien übertragen)");
      renderAll();
    }, function () {});
  });
  function loadTargets() {
    $("targets").innerHTML = '<p class="wb-muted">Frage die Ausgaben …</p>';
    fetch("/edit/api/targets", {credentials: "same-origin"}).then(function (r) { return r.json(); })
      .then(renderTargets, function () { $("targets").innerHTML = '<p class="wb-muted">Nicht erreichbar.</p>'; });
  }
  function renderTargets(v) {
    var opts = function (cur) {
      return '<option value="">– keine –</option>' + v.available.map(function (d) {
        return '<option value="' + esc(d.name) + '"' + (d.name === cur ? " selected" : "") + ">" + esc(d.label) + "</option>";
      }).join("");
    };
    var row = function (role, title) {
      var r = v.roles[role], st = "";
      if (r && r.error) st = '<p class="wb-terr">' + esc(r.error) + "</p>";
      else if (r && r.status) {
        var l = r.status.live || {};
        st = '<p class="wb-muted">' + esc(r.status.site_url || "(keine Adresse)") + "<br>" +
          (l.version ? "Fassung " + esc(vlabel(l)) + " · " + (l.role === "test" ? "als Test" : "als Produktiv") +
            (l.office ? " · von " + esc(l.office) : "") : "hat noch nichts angenommen") + "</p>";
      }
      return '<div class="wb-target"><label>' + title + '<select name="' + role + '">' + opts(v[role]) + "</select></label>" + st + "</div>";
    };
    $("targets").innerHTML = (v.available.length ? "" : '<p class="wb-terr">An diese Redaktion ist noch keine Destination ' +
      "gebunden.</p>") + '<form id="targetform">' + row("test", "Test-Ausgabe") + row("production", "Produktiv-Ausgabe") +
      '<button class="oaap-btn oaap-btn-primary">Ziele speichern</button></form>' +
      '<p class="wb-hint">Mit einem Test-Ziel geht „Veröffentlichen“ dorthin; die Test-Seite ist nie in Suchmaschinen, ' +
      "ihr Formular verschickt nichts. „Auf Produktiv übernehmen“ schickt genau die Fassung, die auf Test steht.</p>";
    $("targetform").addEventListener("submit", function (e) {
      e.preventDefault();
      post("/edit/api/targets", {test: this.test.value, production: this.production.value}).then(function (j) {
        renderTargets(j.targets_view); renderAll();
      }, function () {});
    });
  }

  function renderPub() {
    var pub = state.site.published;
    var dirty = !pub || pub.rev !== state.site.rev;
    if (BOOT.mode === "office") return renderOffice(dirty);
    $("publish").disabled = !dirty;
    $("publish").textContent = dirty ? "Veröffentlichen" : "Veröffentlicht ✓";
    $("pubinfo").textContent = pub ? "zuletzt " + new Date(pub.at).toLocaleString("de-DE", {dateStyle: "short", timeStyle: "short"}) +
      (dirty ? " · Änderungen noch nicht öffentlich" : "") : "noch nie veröffentlicht";
    var reds = 0;
    Object.keys(state.checks).forEach(function (k) { reds += state.checks[k].filter(function (c) { return c[0] === "err"; }).length; });
    $("publish").title = reds ? reds + " rote Punkte in der Prüfung (Reiter „Seite“) – veröffentlichen geht trotzdem" : "";
  }
  $("publish").addEventListener("click", function () {
    frame.contentWindow.postMessage({wb: 1, type: "flush"}, location.origin);
    setTimeout(function () {
      post("/edit/api/publish", {}).then(function (j) {
        setStatus("saved", BOOT.mode === "office" && state.targets && state.targets.test ? "Auf Test veröffentlicht" : "Veröffentlicht"); if (j.versions) renderVersions(j.versions);
        if (vis().indexnow && vis().search) setTimeout(function () {    // IndexNow meldet im Hintergrund
          fetch("/edit/api/site", {credentials: "same-origin"}).then(function (r) { return r.json(); })
            .then(function (k) { state.indexnow = k.indexnow || null; renderAll(); });
        }, 2500);
      });
    }, 300);
  });

  function renderAll() {
    if (!state.site) return;
    renderPages(); renderPageForm(); renderPub();
    if (document.querySelector('[data-panel="design"]:not([hidden])') && !document.activeElement.closest("#designform")) renderDesign();
    if (document.querySelector('[data-panel="seen"]:not([hidden])') && !document.activeElement.closest("#seenform")) renderSeen();
  }

  // ----------------------------------------------------------- Reiter, Geräte
  document.querySelectorAll(".wb-side-tabs button").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll(".wb-side-tabs button").forEach(function (x) { x.setAttribute("aria-selected", String(x === b)); });
      document.querySelectorAll("[data-panel]").forEach(function (s) { s.hidden = s.dataset.panel !== b.dataset.tab; });
      if (b.dataset.tab === "design") renderDesign();
      if (b.dataset.tab === "seen") renderSeen();
      if (b.dataset.tab === "versions") loadVersions();
      if (b.dataset.tab === "voices") loadVoices();
      if (b.dataset.tab === "targets") loadTargets();
    });
  });
  document.querySelectorAll("[data-dev]").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll("[data-dev]").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
      frame.classList.toggle("wb-phone", b.dataset.dev === "phone");
    });
  });

  // Nachrichten aus der Vorschau
  window.addEventListener("message", function (e) {
    if (e.origin !== location.origin || !e.data || !e.data.wb) return;
    var m = e.data;
    if (m.type === "status") {
      setStatus(m.state, m.text);
      if (m.state === "dirty") { state.dirty = true; $("undo").disabled = false; $("undo").title = "Rückgängig: Text (Strg+Z)"; }
    }
    if (m.type === "site") { take(m.site, m.checks); if (m.history) takeHistory(m.history); }
    if (m.type === "key") step(m.what);
    if (m.type === "ready" && m.page !== state.page) {      // im Menü der Vorschau gewechselt
      state.page = m.page; try { sessionStorage.setItem("wb-page", m.page); } catch (x) {}
      renderAll();
    }
  });

  // ----------------------------------------------------------- Schnellstart
  // Thema → Stil → Name, Ort, Logo und Farben. Die Vorschauen sind die echte
  // Startseite der Vorlage (/edit/template-preview), verkleinert.
  var Wizard = (function () {
    var T = BOOT.templates, w = {step: 0, theme: null, style: "klar", name: "", place: "", primary: "", accent: "", logo: null};
    var box = $("start"), body = $("start-body");
    function themeOf(id) { return T.themes.filter(function (t) { return t.id === id; })[0]; }
    function previewUrl(style) {
      var q = {theme: w.theme, style: style || w.style, name: w.name || "Ihr Name", place: w.place,
               primary: w.primary, accent: w.accent};
      if (w.logo) { q.logo = w.logo.src_small; q.lw = w.logo.w; q.lh = w.logo.h; }
      return "/edit/template-preview?" + Object.keys(q).map(function (k) {
        return k + "=" + encodeURIComponent(q[k] == null ? "" : q[k]); }).join("&");
    }
    function scaleThumbs() {
      body.querySelectorAll(".wb-thumb").forEach(function (t) {
        t.style.setProperty("--s", String(t.clientWidth / 1280));
      });
    }
    function open() {
      w.step = 0;
      var d = state.site && state.site.design;
      if (d && !BOOT.fresh) w.name = d.site_name;
      draw(); box.hidden = false;
    }
    function close() { box.hidden = true; body.innerHTML = ""; }
    function draw() {
      $("steps").querySelectorAll("li").forEach(function (li, i) {
        li.className = i === w.step ? "cur" : i < w.step ? "done" : "";
      });
      $("start-back").hidden = w.step === 0;
      $("start-next").textContent = w.step === 2 ? "Webseite anlegen" : "Weiter";
      $("start-next").disabled = (w.step === 0 && !w.theme) || (w.step === 2 && !w.name.trim());
      $("start-note").textContent = "";
      if (w.step === 0) {
        body.innerHTML = '<p class="wb-start-lead">Wofür ist die Seite? Sie bekommen alle passenden Unterseiten mit ' +
          'Beispieltexten – danach ändern Sie nur noch, was nicht stimmt.</p><div class="wb-themes">' +
          T.themes.map(function (t) {
            return '<button type="button" class="wb-theme' + (w.theme === t.id ? " on" : "") + '" data-theme="' + t.id + '">' +
              '<span class="wb-theme-ic">' + t.icon + '</span><b>' + esc(t.label) + '</b><small>' + esc(t.hint) + '</small>' +
              '<span class="wb-theme-pages">' + t.pages.map(esc).join(" · ") + ' · Impressum · Datenschutz</span></button>';
          }).join("") + '</div>' + (BOOT.fresh ? '<p class="wb-start-skip"><a href="#" id="start-empty">Ohne Vorlage mit einer ' +
          'leeren Seite beginnen</a></p>' : "");
        body.querySelectorAll(".wb-theme").forEach(function (b) {
          b.addEventListener("click", function () {
            w.theme = b.dataset.theme; var t = themeOf(w.theme);
            w.primary = t.primary; w.accent = t.accent; w.step = 1; draw();
          });
        });
        if ($("start-empty")) $("start-empty").addEventListener("click", function (e) {
          e.preventDefault(); try { localStorage.setItem("wb-start-skip", "1"); } catch (x) {} close();
        });
      }
      if (w.step === 1) {
        body.innerHTML = '<p class="wb-start-lead">Wie soll die Seite wirken? Den Stil können Sie später unter ' +
          '„Design“ jederzeit wechseln.</p><div class="wb-stylepick">' + T.styles.map(function (st) {
            return '<button type="button" class="wb-stylecard' + (w.style === st.id ? " on" : "") + '" data-style="' + st.id + '">' +
              '<span class="wb-thumb"><iframe tabindex="-1" scrolling="no" loading="lazy" title="Vorschau ' + esc(st.label) + '" src="' +
              esc(previewUrl(st.id)) + '"></iframe></span><b>' + esc(st.label) + '</b><small>' + esc(st.hint) + '</small></button>';
          }).join("") + '</div>';
        body.querySelectorAll(".wb-stylecard").forEach(function (b) {
          b.addEventListener("click", function () {
            w.style = b.dataset.style;
            body.querySelectorAll(".wb-stylecard").forEach(function (x) { x.classList.toggle("on", x === b); });
          });
        });
        scaleThumbs();
      }
      if (w.step === 2) {
        body.innerHTML = '<div class="wb-start-2"><div class="wb-start-form">' +
          '<label>Name <input id="w-name" value="' + esc(w.name) + '" placeholder="z. B. TV Musterstadt 1923 e. V." maxlength="200"></label>' +
          '<label>Ort <input id="w-place" value="' + esc(w.place) + '" placeholder="z. B. Musterstadt" maxlength="200"></label>' +
          '<div class="wb-lbl">Logo (freiwillig)</div><div class="wb-row">' +
          (w.logo ? '<img class="wb-logo-prev" src="/edit/media/' + esc(w.logo.src_small) + '" alt="">' : "") +
          '<button type="button" class="oaap-btn" id="w-logo">' + (w.logo ? "Anderes Logo" : "Logo hochladen") + '</button></div>' +
          '<p class="wb-hint" id="w-logo-note">' + (w.logo ? "Die Farben haben wir aus Ihrem Logo vorgeschlagen." :
            "Mit Logo schlagen wir passende Farben vor.") + '</p>' +
          '<div class="wb-lbl">Farben</div><div class="wb-presets">' + BOOT.presets.map(function (p) {
            var on = p[1] === w.primary && p[2] === w.accent;
            return '<button type="button" class="wb-preset' + (on ? " on" : "") + '" data-p="' + p[1] + '" data-a="' + p[2] + '">' +
              '<span style="background:' + p[1] + '"></span><span style="background:' + p[2] + '"></span><small>' + esc(p[0]) + '</small></button>';
          }).join("") + '</div><div class="wb-row"><label>Hauptfarbe<input type="color" id="w-primary" value="' + esc(w.primary) + '"></label>' +
          '<label>Akzent<input type="color" id="w-accent" value="' + esc(w.accent) + '"></label></div></div>' +
          '<div class="wb-start-prev"><span class="wb-thumb wb-thumb-big"><iframe tabindex="-1" scrolling="no" title="Vorschau" id="w-prev" src="' +
          esc(previewUrl()) + '"></iframe></span><small class="wb-muted">So sieht Ihre Startseite aus. Alle Texte und Bilder ' +
          'ändern Sie danach direkt auf der Seite.</small></div></div>';
        var t = null;
        var refresh = function () { clearTimeout(t); t = setTimeout(function () { $("w-prev").src = previewUrl(); }, 450); };
        $("w-name").addEventListener("input", function () { w.name = this.value; $("start-next").disabled = !w.name.trim(); refresh(); });
        $("w-place").addEventListener("input", function () { w.place = this.value; refresh(); });
        ["primary", "accent"].forEach(function (k) {
          $("w-" + k).addEventListener("input", function () { w[k] = this.value; markPreset(); refresh(); });
        });
        body.querySelectorAll(".wb-preset").forEach(function (b) {
          b.addEventListener("click", function () {
            w.primary = b.dataset.p; w.accent = b.dataset.a;
            $("w-primary").value = w.primary; $("w-accent").value = w.accent; markPreset(); refresh();
          });
        });
        $("w-logo").addEventListener("click", pickLogo);
        scaleThumbs(); $("w-name").focus();
      }
    }
    function markPreset() {
      body.querySelectorAll(".wb-preset").forEach(function (b) {
        b.classList.toggle("on", b.dataset.p === w.primary && b.dataset.a === w.accent);
      });
    }
    // Farben aus dem Logo: die häufigsten kräftigen Farbtöne, Haupt- und Akzentfarbe weit auseinander.
    function logoColors(bmp) {
      var c = document.createElement("canvas"), n = 64; c.width = n; c.height = n;
      var g = c.getContext("2d"); g.drawImage(bmp, 0, 0, n, n);
      var px = g.getImageData(0, 0, n, n).data, buckets = {};
      for (var i = 0; i < px.length; i += 4) {
        if (px[i + 3] < 128) continue;
        var r = px[i], gg = px[i + 1], b = px[i + 2], mx = Math.max(r, gg, b), mn = Math.min(r, gg, b);
        if (mx - mn < 40 || mx < 40 || mn > 225) continue;        // grau, fast schwarz, fast weiß
        var k = (r >> 5) + "," + (gg >> 5) + "," + (b >> 5);
        var e = buckets[k] || (buckets[k] = {n: 0, r: 0, g: 0, b: 0});
        e.n++; e.r += r; e.g += gg; e.b += b;
      }
      var list = Object.keys(buckets).map(function (k) { var e = buckets[k];
        return {n: e.n, r: e.r / e.n, g: e.g / e.n, b: e.b / e.n}; }).sort(function (a, b) { return b.n - a.n; });
      if (!list.length) return null;
      function hue(x) { var r = x.r / 255, g = x.g / 255, b = x.b / 255, mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
        if (!d) return 0; var h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4; return (h * 60 + 360) % 360; }
      function hex(x, dark) { var f = dark ? 0.78 : 1;
        return "#" + [x.r, x.g, x.b].map(function (v) { return ("0" + Math.round(Math.min(255, v * f)).toString(16)).slice(-2); }).join(""); }
      function lum(x) { return (0.299 * x.r + 0.587 * x.g + 0.114 * x.b) / 255; }
      var p = list[0], a = list.filter(function (x) { var d = Math.abs(hue(x) - hue(p)); return Math.min(d, 360 - d) > 40; })[0];
      return [hex(p, lum(p) > 0.55), a ? hex(a) : null];          // zu helle Hauptfarbe abdunkeln (weiße Schrift)
    }
    function pickLogo() {
      var inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/png,image/webp,image/jpeg";
      inp.onchange = function () {
        var file = inp.files[0]; if (!file) return;
        var bmp;
        createImageBitmap(file).then(function (b) {
          bmp = b;
          var s = Math.min(1, 256 / Math.max(b.width, b.height));
          var c = document.createElement("canvas"); c.width = Math.round(b.width * s); c.height = Math.round(b.height * s);
          c.getContext("2d").drawImage(b, 0, 0, c.width, c.height);
          return post("/edit/api/upload", {large: c.toDataURL("image/png").split(",")[1], w: c.width, h: c.height});
        }).then(function (j) {
          w.logo = j.image;
          var cols = logoColors(bmp);
          if (cols) { w.primary = cols[0]; if (cols[1]) w.accent = cols[1]; }
          draw();
        }, function () { $("start-note").textContent = "Das Logo ließ sich nicht hochladen."; });
      };
      inp.click();
    }
    function finish() {
      if (!BOOT.fresh && !confirm("Ihr jetziger Entwurf wird durch die Vorlage ersetzt. Mit „Rückgängig“ holen Sie ihn " +
                                  "zurück. Öffentlich ändert sich erst etwas, wenn Sie veröffentlichen.")) return;
      $("start-next").disabled = true; $("start-note").textContent = "Wird angelegt …";
      settle().then(function () {
        return post("/edit/api/start", {theme: w.theme, style: w.style, name: w.name.trim(), place: w.place.trim(),
                                        primary: w.primary, accent: w.accent, logo: w.logo});
      }).then(function () {
        BOOT.fresh = false; close(); setStatus("saved", "Vorlage übernommen"); show("");
      }, function (e) { $("start-next").disabled = false; $("start-note").textContent = e.message || "Fehler"; });
    }
    $("start-next").addEventListener("click", function () { if (w.step === 2) finish(); else { w.step++; draw(); } });
    $("start-back").addEventListener("click", function () { if (w.step > 0) { w.step--; draw(); } });
    $("start-x").addEventListener("click", close);
    box.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
    window.addEventListener("resize", function () { if (!box.hidden) scaleThumbs(); });
    return {open: open};
  })();

  renderPalette();
  fetch("/edit/api/site", {credentials: "same-origin"}).then(function (r) { return r.json(); }).then(function (j) {
    state.indexnow = j.indexnow || null;
    if (j.targets) state.targets = j.targets;
    take(j.site, j.checks); if (j.history) takeHistory(j.history); show(state.page);
    var skip = false; try { skip = localStorage.getItem("wb-start-skip") === "1"; } catch (x) {}
    if (BOOT.fresh && !skip) Wizard.open();
  });
  loadVoices();
})();
