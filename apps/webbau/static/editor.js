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

  // ----------------------------------------------------------- Palette
  var ICONS = {hero: "▀", text_image: "▤", text: "≡", events: "📅", cards: "👥", sponsors: "★", cta: "➜", contact: "✉", form: "✍"};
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
    $("designform").innerHTML =
      '<label>Name der Seite<input name="site_name" value="' + esc(d.site_name) + '"></label>' +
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

  // ----------------------------------------------------------- Veröffentlichen
  function renderPub() {
    var pub = state.site.published;
    var dirty = !pub || pub.rev !== state.site.rev;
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
        setStatus("saved", "Veröffentlicht"); if (j.versions) renderVersions(j.versions);
      });
    }, 300);
  });

  function renderAll() {
    if (!state.site) return;
    renderPages(); renderPageForm(); renderPub();
    if (document.querySelector('[data-panel="design"]:not([hidden])') && !document.activeElement.closest("#designform")) renderDesign();
  }

  // ----------------------------------------------------------- Reiter, Geräte
  document.querySelectorAll(".wb-side-tabs button").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll(".wb-side-tabs button").forEach(function (x) { x.setAttribute("aria-selected", String(x === b)); });
      document.querySelectorAll("[data-panel]").forEach(function (s) { s.hidden = s.dataset.panel !== b.dataset.tab; });
      if (b.dataset.tab === "design") renderDesign();
      if (b.dataset.tab === "versions") loadVersions();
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

  renderPalette();
  fetch("/edit/api/site", {credentials: "same-origin"}).then(function (r) { return r.json(); }).then(function (j) {
    take(j.site, j.checks); if (j.history) takeHistory(j.history); show(state.page);
  });
})();
