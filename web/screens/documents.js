/* Document Intelligence screen: import, search, view, export, delete. */
(function () {
  "use strict";
  var h = PTOS.h;
  var TEXT_EXTS = ["txt", "md", "csv", "tsv", "json", "log", "xml", "html", "htm"];
  var BINARY_EXTS = ["docx", "pdf"];

  function extOf(name) {
    var i = (name || "").lastIndexOf(".");
    return i < 0 ? "" : name.slice(i + 1).toLowerCase();
  }
  function box(el, css) { el.style.cssText = css; return el; }
  function field(labelText, input) {
    var wrap = box(h("label", { "class": "field" }), "display:flex;flex-direction:column;gap:4px;flex:1;min-width:180px");
    wrap.appendChild(h("span", null, labelText));
    wrap.appendChild(input);
    return wrap;
  }
  function textInput(placeholder) {
    var i = h("input", { "class": "input", type: "text", placeholder: placeholder || "" });
    i.type = "text"; i.placeholder = placeholder || "";
    return i;
  }
  function button(label, cls, onClick) {
    var b = h("button", { "class": cls || "btn", type: "button" }, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  function download(payload) {
    var blob = new Blob([payload.content], { type: "text/plain;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url; a.download = payload.filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  PTOS.registerScreen({
    id: "documents",
    title: "Document Intelligence",
    titleAr: "ذكاء المستندات",
    group: "library",
    render: function (el, api) {
      el.textContent = "";
      var state = { docs: [], selected: null };

      var heading = h("h2", null, "Document Intelligence");
      var sub = h("p", { "class": "muted" },
        "Import text, Markdown, CSV/TSV, JSON, log, XML, HTML or .docx" +
        " (.pdf needs the optional pypdf extra). No OCR: scanned files are flagged, not faked.");

      /* ---- import card ---- */
      var titleInput = textInput("Title (optional)");
      var filenameInput = textInput("filename.txt");
      var fileInput = h("input", { "class": "input", type: "file" });
      fileInput.type = "file";
      fileInput.accept = TEXT_EXTS.concat(BINARY_EXTS).map(function (e) { return "." + e; }).join(",");
      var pasteArea = h("textarea", { "class": "input", rows: "6", placeholder: "…or paste document text here" });
      pasteArea.rows = 6; pasteArea.placeholder = "…or paste document text here";
      box(pasteArea, "width:100%;box-sizing:border-box");
      var importMsg = h("p", { "class": "muted", role: "status" });
      var pendingFile = null; // {filename, content_text?|content_b64?}

      fileInput.addEventListener("change", function () {
        var file = fileInput.files && fileInput.files[0];
        pendingFile = null;
        if (!file) return;
        var ext = extOf(file.name);
        filenameInput.value = file.name;
        if (!titleInput.value) titleInput.value = file.name.replace(/\.[^.]+$/, "");
        if (TEXT_EXTS.indexOf(ext) < 0 && BINARY_EXTS.indexOf(ext) < 0) {
          importMsg.textContent = "Unsupported type ." + ext + " — the server will reject it. Supported: " +
            TEXT_EXTS.concat(BINARY_EXTS).join(", ") + ".";
          return;
        }
        var reader = new FileReader();
        reader.onerror = function () { importMsg.textContent = "Could not read that file in the browser."; };
        reader.onload = function () {
          if (BINARY_EXTS.indexOf(ext) >= 0) {
            pendingFile = { filename: file.name, content_b64: String(reader.result).split(",", 2)[1] || "" };
          } else {
            pendingFile = { filename: file.name, content_text: String(reader.result) };
            pasteArea.value = "";
          }
          importMsg.textContent = "Ready to import " + file.name + " (" + file.size + " bytes).";
        };
        if (BINARY_EXTS.indexOf(ext) >= 0) reader.readAsDataURL(file);
        else reader.readAsText(file);
      });

      var importBtn = button("Import document", "btn btn-primary", function () {
        var payload;
        if (pendingFile) {
          payload = { filename: pendingFile.filename, title: titleInput.value.trim() };
          if (pendingFile.content_b64) payload.content_b64 = pendingFile.content_b64;
          else payload.content_text = pendingFile.content_text;
        } else if (pasteArea.value.trim()) {
          payload = {
            filename: filenameInput.value.trim() || "pasted.txt",
            title: titleInput.value.trim(),
            content_text: pasteArea.value
          };
        } else {
          PTOS.toast("Choose a file or paste text first.", "error");
          return;
        }
        importBtn.disabled = true;
        importMsg.textContent = "Importing…";
        api.post("/api/documents", payload).then(function (doc) {
          importMsg.textContent = doc.duplicate
            ? "Already imported — identical content exists as “" + doc.title + "” (duplicate)."
            : "Imported “" + doc.title + "” (" + doc.word_count + " words)." +
              (doc.warning ? " Warning: " + doc.warning : "");
          PTOS.toast(doc.duplicate ? "Duplicate document" : "Document imported", doc.warning ? "error" : "ok");
          pendingFile = null; fileInput.value = ""; pasteArea.value = "";
          return load(searchInput.value.trim());
        }).catch(function (err) {
          importMsg.textContent = "Import failed: " + err.message;
          PTOS.toast(err.message, "error");
        }).then(function () { importBtn.disabled = false; });
      });

      var importCard = h("section", { "class": "card" });
      importCard.appendChild(h("h3", null, "Import"));
      var row1 = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      row1.appendChild(field("Title", titleInput));
      row1.appendChild(field("Filename (for pasted text)", filenameInput));
      row1.appendChild(field("File", fileInput));
      importCard.appendChild(row1);
      importCard.appendChild(field("Pasted text", pasteArea));
      importCard.appendChild(importBtn);
      importCard.appendChild(importMsg);

      /* ---- search + list ---- */
      var searchInput = textInput("Search title, filename and full text…");
      var listBox = h("div");
      var detailBox = h("div");
      var searchBtn = button("Search", "btn", function () { load(searchInput.value.trim()); });
      searchInput.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") load(searchInput.value.trim());
      });
      var clearBtn = button("Clear", "btn", function () { searchInput.value = ""; load(""); });
      var searchRow = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap;align-items:end");
      searchRow.appendChild(field("Full-text search", searchInput));
      searchRow.appendChild(searchBtn);
      searchRow.appendChild(clearBtn);

      function renderList() {
        listBox.textContent = "";
        if (!state.docs.length) {
          listBox.appendChild(h("p", { "class": "muted" },
            searchInput.value.trim() ? "No documents match that search." : "No documents yet — import one above."));
          return;
        }
        state.docs.forEach(function (doc) {
          var card = h("article", { "class": "card" });
          card.appendChild(h("h4", null, doc.title));
          card.appendChild(h("p", { "class": "muted" },
            doc.filename + " · " + doc.word_count + " words · " + doc.char_count +
            " chars · " + doc.created_at));
          if (doc.warning) card.appendChild(h("p", { "class": "error" }, "⚠ " + doc.warning));
          if (doc.snippet) card.appendChild(h("p", null, doc.snippet));
          var actions = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap");
          actions.appendChild(button("View", "btn", function () { view(doc.id); }));
          actions.appendChild(button("Export .txt", "btn", function () { exportDoc(doc.id, "txt"); }));
          actions.appendChild(button("Export .md", "btn", function () { exportDoc(doc.id, "md"); }));
          actions.appendChild(button("Delete", "btn btn-danger", function () {
            if (!window.confirm("Delete “" + doc.title + "”?")) return;
            api.del("/api/documents/" + encodeURIComponent(doc.id)).then(function () {
              PTOS.toast("Deleted", "ok");
              detailBox.textContent = "";
              return load(searchInput.value.trim());
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          card.appendChild(actions);
          listBox.appendChild(card);
        });
      }

      function view(id) {
        detailBox.textContent = "";
        detailBox.appendChild(h("p", { "class": "muted" }, "Loading document…"));
        api.get("/api/documents/" + encodeURIComponent(id)).then(function (doc) {
          state.selected = doc;
          detailBox.textContent = "";
          var card = h("section", { "class": "card" });
          card.appendChild(h("h3", null, doc.title));
          card.appendChild(h("p", { "class": "muted" },
            doc.filename + " · sha256 " + doc.sha256.slice(0, 12) + "… · " +
            doc.word_count + " words"));
          if (doc.warning) card.appendChild(h("p", { "class": "error" }, "⚠ " + doc.warning));
          var pre = h("pre", null, doc.content_text || "(no extractable text)");
          box(pre, "white-space:pre-wrap;word-break:break-word;max-height:480px;overflow:auto");
          card.appendChild(pre);
          detailBox.appendChild(card);
        }).catch(function (err) {
          detailBox.textContent = "";
          detailBox.appendChild(h("p", { "class": "error" }, "Could not load document: " + err.message));
        });
      }

      function exportDoc(id, fmt) {
        api.get("/api/documents/" + encodeURIComponent(id) + "/export?format=" + fmt)
          .then(download)
          .catch(function (err) { PTOS.toast(err.message, "error"); });
      }

      function load(q) {
        listBox.textContent = "";
        listBox.appendChild(h("p", { "class": "muted" }, "Loading documents…"));
        var path = "/api/documents" + (q ? "?q=" + encodeURIComponent(q) : "");
        return api.get(path).then(function (data) {
          state.docs = data.documents || [];
          renderList();
        }).catch(function (err) {
          listBox.textContent = "";
          listBox.appendChild(h("p", { "class": "error" }, "Could not load documents: " + err.message));
          listBox.appendChild(button("Retry", "btn", function () { load(q); }));
        });
      }

      el.appendChild(heading);
      el.appendChild(sub);
      el.appendChild(importCard);
      el.appendChild(searchRow);
      el.appendChild(listBox);
      el.appendChild(detailBox);
      load("");
    }
  });
})();
