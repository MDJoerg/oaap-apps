// Webbaukasten: läuft IN der Vorschau (Rahmen). Texte direkt bearbeiten, Bausteine
// verschieben, Bilder wählen. Jede Änderung geht als Operation an /edit/api/op; der
// Rahmen um die Seite (editor.js) hört über postMessage mit und lädt neu, wenn sich
// der Aufbau ändert. Ein Renderer für alles: was hier steht, wird veröffentlicht.
(function () {
  "use strict";
  var body = document.body;
  var PAGE = body.getAttribute("data-wb-page") || "";
  var parentWin = window.parent !== window ? window.parent : null;
  var pending = {}, timer = null;

  function tell(msg) { if (parentWin) parentWin.postMessage(Object.assign({wb: 1}, msg), location.origin); }
  function status(s, text) { tell({type: "status", state: s, text: text || ""}); }

  function api(op) {
    op.page = PAGE;
    status("saving");
    return fetch("/edit/api/op", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Webbau": "1"}, body: JSON.stringify(op)})
      .then(function (r) { return r.json().then(function (j) { return {ok: r.ok, j: j}; }); })
      .then(function (res) {
        if (!res.ok) { status("error", res.j.error || "Fehler"); throw new Error(res.j.error); }
        status("saved"); tell({type: "site", site: res.j.site, checks: res.j.checks, history: res.j.history});
        return res.j;
      });
  }
  function structural(op) {
    return api(op).then(function () { reload(); }, function () {});
  }
  function reload() {
    try { sessionStorage.setItem("wb-scroll:" + PAGE, String(window.scrollY)); } catch (e) {}
    location.reload();
  }
  try {
    var y = sessionStorage.getItem("wb-scroll:" + PAGE);
    if (y) { sessionStorage.removeItem("wb-scroll:" + PAGE); window.scrollTo(0, +y); }
  } catch (e) {}

  function blockOf(el) { return el.closest("[data-wb-block]"); }

  // ------------------------------------------------------------ Texte
  function flush() {
    clearTimeout(timer); timer = null;
    var keys = Object.keys(pending);
    return Promise.all(keys.map(function (k) {
      var it = pending[k]; delete pending[k];
      return api({op: "set_field", block: it.block, path: it.path, value: it.value}).catch(function () {});
    }));
  }
  function queue(el) {
    var b = blockOf(el); if (!b) return;
    var v = el.innerText.replace(/ /g, " ");
    if (el.getAttribute("data-wb-kind") === "line") v = v.replace(/\n/g, " ");
    pending[b.dataset.wbBlock + "|" + el.dataset.wbF] = {block: b.dataset.wbBlock, path: el.dataset.wbF, value: v.trim()};
    status("dirty"); clearTimeout(timer); timer = setTimeout(flush, 700);
  }
  document.querySelectorAll("[data-wb-f]").forEach(function (el) {
    try { el.contentEditable = "plaintext-only"; } catch (e) { el.contentEditable = "true"; }
    if (el.contentEditable !== "plaintext-only") el.contentEditable = "true";
    el.spellcheck = true;
    el.addEventListener("input", function () { queue(el); });
    el.addEventListener("blur", flush);
    el.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && el.getAttribute("data-wb-kind") === "line") { e.preventDefault(); el.blur(); }
    });
    el.addEventListener("paste", function (e) {   // nur Text, nie fremdes HTML
      e.preventDefault();
      var t = (e.clipboardData || window.clipboardData).getData("text/plain");
      document.execCommand("insertText", false, t);
    });
  });
  window.addEventListener("beforeunload", flush);

  // Links und Knöpfe in der Vorschau führen nirgendwohin, außer im Menü.
  document.addEventListener("click", function (e) {
    var a = e.target.closest("a");
    if (a && !a.closest(".wb-nav") && !a.closest(".wb-foot") && !a.closest(".wb-brand")) e.preventDefault();
  }, true);

  // ------------------------------------------------------------ Datum
  document.querySelectorAll("[data-wb-date]").forEach(function (inp) {
    inp.addEventListener("change", function () {
      var b = blockOf(inp);
      api({op: "set_field", block: b.dataset.wbBlock, path: inp.dataset.wbDate, value: inp.value}).catch(function () {});
    });
  });

  // ------------------------------------------------------------ Links
  document.querySelectorAll("[data-wb-link]").forEach(function (el) {
    var chip = document.createElement("button");
    chip.type = "button"; chip.className = "wb-link-chip"; chip.title = "Wohin führt das?";
    chip.textContent = "🔗";
    if (el.classList.contains("wb-edit-chip")) { chip = el; }
    else el.appendChild(chip);
    chip.addEventListener("click", function (e) {
      e.preventDefault(); e.stopPropagation();
      var b = blockOf(el);
      var v = prompt("Adresse (https://…, mailto:…, tel:… oder der Name einer eigenen Seite):",
                     el.getAttribute("data-wb-href") || "");
      if (v === null) return;
      api({op: "set_field", block: b.dataset.wbBlock, path: el.dataset.wbLink, value: v})
        .then(function (j) { reload(); }, function () {});
    });
  });

  // ------------------------------------------------------------ Auswahl
  document.querySelectorAll("[data-wb-choice]").forEach(function (el) {
    el.addEventListener("click", function () {
      structural({op: "set_field", block: blockOf(el).dataset.wbBlock, path: el.dataset.wbChoice, value: el.dataset.wbValue});
    });
  });

  // ------------------------------------------------------------ Eingang des Formulars
  // (auch: Sterne einer Stimme)
  document.querySelectorAll("[data-wb-queue],[data-wb-select]").forEach(function (sel) {
    sel.addEventListener("change", function () {
      structural({op: "set_field", block: blockOf(sel).dataset.wbBlock,
                  path: sel.dataset.wbQueue || sel.dataset.wbSelect, value: sel.value});
    });
  });
  // ------------------------------------------------------------ Schalter (Stimmen sammeln)
  document.querySelectorAll("[data-wb-flag]").forEach(function (box) {
    box.addEventListener("change", function () {
      structural({op: "set_field", block: blockOf(box).dataset.wbBlock, path: box.dataset.wbFlag, value: box.checked});
    });
  });

  // ------------------------------------------------------------ Bilder
  function shrink(file, max) {
    return createImageBitmap(file).then(function (bmp) {
      var s = Math.min(1, max / Math.max(bmp.width, bmp.height));
      var w = Math.round(bmp.width * s), h = Math.round(bmp.height * s);
      var c = document.createElement("canvas"); c.width = w; c.height = h;
      c.getContext("2d").drawImage(bmp, 0, 0, w, h);
      return new Promise(function (res) {
        c.toBlob(function (blob) {
          if (blob && blob.type === "image/webp") return res({blob: blob, w: w, h: h});
          c.toBlob(function (b2) { res({blob: b2, w: w, h: h}); }, "image/jpeg", 0.85);
        }, "image/webp", 0.82);
      });
    });
  }
  function b64(blob) {
    return new Promise(function (res) {
      var r = new FileReader();
      r.onload = function () { res(String(r.result).split(",")[1]); };
      r.readAsDataURL(blob);
    });
  }
  function upload(file) {
    status("saving", "Bild wird verkleinert …");
    return Promise.all([shrink(file, 1600), shrink(file, 800)]).then(function (v) {
      var big = v[0], small = v[1];
      return Promise.all([b64(big.blob), big.w < 900 ? null : b64(small.blob)]).then(function (d) {
        return fetch("/edit/api/upload", {method: "POST", credentials: "same-origin",
          headers: {"Content-Type": "application/json", "X-Webbau": "1"},
          body: JSON.stringify({large: d[0], small: d[1], w: big.w, h: big.h})});
      });
    }).then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error); return j.image; }); })
      .catch(function (e) { status("error", e.message || "Bild nicht hochgeladen"); throw e; });
  }
  function pick() {
    return new Promise(function (res) {
      var inp = document.createElement("input");
      inp.type = "file"; inp.accept = "image/jpeg,image/png,image/webp";
      inp.onchange = function () { if (inp.files[0]) res(inp.files[0]); };
      inp.click();
    });
  }
  var imgMenu = null;
  function closeMenu() { if (imgMenu) { imgMenu.remove(); imgMenu = null; } }
  document.addEventListener("click", function (e) {
    var el = e.target.closest("[data-wb-img],[data-wb-img-proxy]");
    if (el && el.hasAttribute("data-wb-img-proxy")) el = blockOf(el).querySelector("img[data-wb-img]");
    if (!el) { if (imgMenu && !e.target.closest(".wb-img-menu")) closeMenu(); return; }
    e.preventDefault(); e.stopPropagation(); closeMenu();
    var b = blockOf(el), path = el.dataset.wbImg;
    var replace = function () {
      pick().then(upload).then(function (img) {
        img.alt = el.getAttribute("data-wb-alt") || "";
        return structural({op: "set_field", block: b.dataset.wbBlock, path: path, value: img});
      }).catch(function () {});
    };
    if (el.tagName !== "IMG") return replace();
    imgMenu = document.createElement("div"); imgMenu.className = "wb-img-menu";
    var r = el.getBoundingClientRect();
    imgMenu.style.top = (window.scrollY + r.top + 12) + "px"; imgMenu.style.left = (r.left + 12) + "px";
    [["Bild ersetzen", replace],
     ["Beschreibung", function () {
        var alt = prompt("Was zeigt das Bild? (für Suchmaschinen und Menschen, die nicht sehen)",
                         el.getAttribute("data-wb-alt") || "");
        if (alt === null) return;
        var cur = {src: el.getAttribute("src").split("/").pop(), w: +el.getAttribute("width"),
                   h: +el.getAttribute("height"), alt: alt};
        var ss = el.getAttribute("srcset");
        cur.src_small = ss ? ss.split(" ")[0].split("/").pop() : cur.src;
        structural({op: "set_field", block: b.dataset.wbBlock, path: path, value: cur});
      }],
     ["Bild entfernen", function () { structural({op: "set_field", block: b.dataset.wbBlock, path: path, value: null}); }]
    ].forEach(function (x) {
      var btn = document.createElement("button"); btn.type = "button"; btn.textContent = x[0];
      btn.onclick = function () { closeMenu(); x[1](); }; imgMenu.appendChild(btn);
    });
    document.body.appendChild(imgMenu);
  }, true);

  // ------------------------------------------------------------ Einträge
  document.addEventListener("click", function (e) {
    var t = e.target, b = blockOf(t); if (!b) return;
    if (t.matches("[data-wb-item-add]")) structural({op: "add_item", block: b.dataset.wbBlock});
    else if (t.matches("[data-wb-item-del]")) {
      if (confirm("Diesen Eintrag entfernen?")) structural({op: "delete_item", block: b.dataset.wbBlock, index: +t.dataset.wbItemDel});
    } else if (t.matches("[data-wb-item-move]"))
      structural({op: "move_item", block: b.dataset.wbBlock, index: +t.dataset.wbItemMove, by: +t.dataset.wbBy});
  });

  // ------------------------------------------------------------ Bausteine
  var blocks = Array.prototype.slice.call(document.querySelectorAll("[data-wb-block]"));
  blocks.forEach(function (b, i) {
    var bar = document.createElement("div"); bar.className = "wb-bar-block";
    bar.innerHTML = '<span class="wb-grip" draggable="true" title="Ziehen zum Verschieben">⠿ ' +
      b.dataset.wbLabel.replace(/[<&]/g, "") + '</span>' +
      '<button type="button" data-a="up" title="Nach oben"' + (i === 0 ? " disabled" : "") + '>↑</button>' +
      '<button type="button" data-a="down" title="Nach unten"' + (i === blocks.length - 1 ? " disabled" : "") + '>↓</button>' +
      (b.dataset.wbOpts ? '<button type="button" data-a="opts" title="Ansicht und Hintergrund">Ansicht ▾</button>' : "") +
      '<button type="button" data-a="dup" title="Verdoppeln">⧉</button>' +
      '<button type="button" data-a="del" title="Entfernen">✕</button>';
    b.appendChild(bar);
    bar.addEventListener("click", function (e) {
      var a = e.target.dataset && e.target.dataset.a; if (!a) return;
      var id = b.dataset.wbBlock;
      if (a === "up") structural({op: "move_block", block: id, to: i - 1});
      if (a === "down") structural({op: "move_block", block: id, to: i + 2});
      if (a === "dup") structural({op: "duplicate_block", block: id});
      if (a === "opts") { e.stopPropagation(); optsMenu(b, e.target); }
      if (a === "del" && confirm("Baustein „" + b.dataset.wbLabel + "“ entfernen?"))
        structural({op: "delete_block", block: id});
    });
    bar.querySelector(".wb-grip").addEventListener("dragstart", function (e) {
      e.dataTransfer.setData("text/x-wb-move", b.dataset.wbBlock);
      e.dataTransfer.effectAllowed = "move";
      b.classList.add("wb-dragging");
    });
    bar.querySelector(".wb-grip").addEventListener("dragend", function () { b.classList.remove("wb-dragging"); hideLine(); });
  });

  // Ansicht (Odoo „Optionen“) und Hintergrund eines Bausteins
  var optMenu = null;
  function closeOpts() { if (optMenu) { optMenu.remove(); optMenu = null; } }
  document.addEventListener("click", function (e) { if (optMenu && !e.target.closest(".wb-opt-menu")) closeOpts(); });
  function optsMenu(b, btn) {
    closeOpts();
    var o = JSON.parse(b.dataset.wbOpts), id = b.dataset.wbBlock;
    optMenu = document.createElement("div"); optMenu.className = "wb-opt-menu";
    [["variant", "Ansicht"], ["bg", "Hintergrund"]].forEach(function (k) {
      if (!o[k[0]]) return;
      var h = document.createElement("h4"); h.textContent = k[1]; optMenu.appendChild(h);
      o[k[0]][1].forEach(function (c) {
        var x = document.createElement("button"); x.type = "button"; x.textContent = c[1];
        if (c[0] === o[k[0]][0]) x.className = "on";
        x.onclick = function () {
          closeOpts();
          if (c[0] !== o[k[0]][0]) structural({op: "set_field", block: id, path: k[0], value: c[0]});
        };
        optMenu.appendChild(x);
      });
    });
    var r = btn.getBoundingClientRect();
    optMenu.style.top = (window.scrollY + r.bottom + 6) + "px";
    optMenu.style.left = Math.max(8, Math.min(r.left, window.innerWidth - 220)) + "px";
    document.body.appendChild(optMenu);
  }

  // Einfügelinie: aus der Palette (text/x-wb-block) oder Verschieben (text/x-wb-move)
  var line = document.createElement("div"); line.className = "wb-dropline"; line.hidden = true;
  document.body.appendChild(line);
  var dropAt = null;
  function hideLine() { line.hidden = true; dropAt = null; }
  function slot(y) {
    var list = Array.prototype.slice.call(document.querySelectorAll("[data-wb-block]"));
    if (!list.length) { var m = document.querySelector("main"); return {at: 0, y: m.getBoundingClientRect().top + 40}; }
    for (var k = 0; k < list.length; k++) {
      var r = list[k].getBoundingClientRect();
      if (y < r.top + r.height / 2) return {at: k, y: r.top};
    }
    return {at: list.length, y: list[list.length - 1].getBoundingClientRect().bottom};
  }
  function accepts(e) {
    var t = e.dataTransfer && e.dataTransfer.types;
    return t && (Array.prototype.indexOf.call(t, "text/x-wb-block") >= 0 || Array.prototype.indexOf.call(t, "text/x-wb-move") >= 0);
  }
  document.addEventListener("dragover", function (e) {
    if (!accepts(e)) return;
    e.preventDefault();
    var s = slot(e.clientY); dropAt = s.at;
    line.hidden = false; line.style.top = (window.scrollY + s.y - 3) + "px";
  });
  document.addEventListener("dragleave", function (e) { if (!e.relatedTarget) hideLine(); });
  document.addEventListener("drop", function (e) {
    if (!accepts(e) || dropAt === null) return;
    e.preventDefault();
    var at = dropAt; hideLine();
    var type = e.dataTransfer.getData("text/x-wb-block"), move = e.dataTransfer.getData("text/x-wb-move");
    if (type) structural({op: "add_block", type: type, at: at});
    else if (move) structural({op: "move_block", block: move, to: at});
  });

  // Der Rahmen sagt: Baustein ans Ende (Klick in der Palette) oder Seite neu laden.
  window.addEventListener("message", function (e) {
    if (e.origin !== location.origin || !e.data || !e.data.wb) return;
    if (e.data.type === "add") structural({op: "add_block", type: e.data.block, at: "end"}).then(function () {});
    if (e.data.type === "flush") flush().then(function () { tell({type: "flushed"}); });
  });

  // Strg+Z / Strg+Y: in einem Textfeld nimmt der Browser Buchstaben zurück, sonst
  // macht der Editor die letzte Änderung rückgängig (der Rahmen führt sie aus).
  document.addEventListener("keydown", function (e) {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    var k = e.key.toLowerCase();
    if (k !== "z" && k !== "y") return;
    var t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    e.preventDefault();
    tell({type: "key", what: (k === "y" || e.shiftKey) ? "redo" : "undo"});
  });
  tell({type: "ready", page: PAGE});
})();
