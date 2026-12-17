/* Document Intelligence screen: import, search, view, export, delete. */
(function () {
  "use strict";
  var h = PTOS.h;
  var TEXT_EXTS = ["txt", "md", "csv", "tsv", "json", "log", "xml", "html", "htm"];
  var BINARY_EXTS = ["docx", "pdf"];
  var CONVERT_EXTS = ["docx", "doc", "odt", "rtf", "odp", "pptx", "ppt",
    "xlsx", "xls", "ods", "txt", "md", "csv", "html", "htm"];

  function lang() {
    return (window.PTOS && window.PTOS.lang && window.PTOS.lang()) || "en";
  }
  function L(en, ar) { return lang() === "ar" ? ar : en; }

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

      /* ---- Document Studio: LibreOffice conversion panel ---- */
      var convStatus = h("p", { "class": "muted", role: "status" },
        L("Checking LibreOffice…", "جارٍ التحقق من LibreOffice…"));
      var convFile = h("input", { "class": "input", type: "file" });
      convFile.type = "file";
      convFile.accept = CONVERT_EXTS.map(function (e) { return "." + e; }).join(",");
      var convDocSelect = h("select", { "class": "input" });
      var convFormat = h("select", { "class": "input" });
      ["pdf", "txt"].forEach(function (fmt) {
        var opt = h("option", { value: fmt }, "." + fmt);
        opt.value = fmt;
        convFormat.appendChild(opt);
      });
      var convMsg = h("p", { "class": "muted", role: "status" });
      var convResult = h("div");
      var convPending = null; // {filename, content_b64}
      var convAvailable = false;

      function refreshConvDocs() {
        var current = convDocSelect.value;
        convDocSelect.textContent = "";
        var none = h("option", { value: "" },
          L("— use uploaded file —", "— استخدام الملف المرفوع —"));
        none.value = "";
        convDocSelect.appendChild(none);
        state.docs.forEach(function (doc) {
          var opt = h("option", { value: doc.id },
            doc.title + " (" + doc.filename + ")");
          opt.value = doc.id;
          convDocSelect.appendChild(opt);
        });
        convDocSelect.value = current;
      }

      convFile.addEventListener("change", function () {
        var file = convFile.files && convFile.files[0];
        convPending = null;
        if (!file) return;
        if (CONVERT_EXTS.indexOf(extOf(file.name)) < 0) {
          convMsg.textContent = L(
            "Unsupported type for conversion. Supported: " + CONVERT_EXTS.join(", ") + ".",
            "نوع غير مدعوم للتحويل. الأنواع المدعومة: " + CONVERT_EXTS.join(", ") + ".");
          return;
        }
        var reader = new FileReader();
        reader.onerror = function () {
          convMsg.textContent = L("Could not read that file in the browser.",
            "تعذّرت قراءة الملف في المتصفح.");
        };
        reader.onload = function () {
          convPending = {
            filename: file.name,
            content_b64: String(reader.result).split(",", 2)[1] || ""
          };
          convMsg.textContent = L(
            "Ready to convert " + file.name + " (" + file.size + " bytes).",
            "جاهز لتحويل " + file.name + " (" + file.size + " بايت).");
        };
        reader.readAsDataURL(file);
      });

      function doConvert(importResult, btn) {
        if (!convAvailable) {
          PTOS.toast(convStatus.textContent, "error");
          return;
        }
        var payload = { format: convFormat.value, import_result: !!importResult };
        if (convDocSelect.value) {
          payload.document_id = convDocSelect.value;
        } else if (convPending) {
          payload.filename = convPending.filename;
          payload.content_b64 = convPending.content_b64;
        } else {
          PTOS.toast(L("Choose an office file or an imported document first.",
            "اختر ملف أوفيس أو مستندًا مستوردًا أولًا."), "error");
          return;
        }
        btn.disabled = true;
        convMsg.textContent = L("Converting with LibreOffice… (can take a while)",
          "جارٍ التحويل بواسطة LibreOffice… (قد يستغرق بعض الوقت)");
        convResult.textContent = "";
        api.post("/api/documents/convert", payload).then(function (res) {
          convMsg.textContent = L(
            "Converted to " + res.output.filename + " (" +
              res.output.size_bytes + " bytes).",
            "تم التحويل إلى " + res.output.filename + " (" +
              res.output.size_bytes + " بايت).");
          var card = h("section", { "class": "card" });
          card.appendChild(h("h4", null, res.output.filename));
          card.appendChild(h("p", { "class": "muted" },
            L("Saved at: ", "حُفظ في: ") + res.output.path));
          if (res.page_count) {
            card.appendChild(h("p", { "class": "muted" },
              L("Pages: ", "الصفحات: ") + res.page_count));
          }
          if (res.note) card.appendChild(h("p", { "class": "muted" }, res.note));
          if (res.imported) {
            card.appendChild(h("p", null, L(
              "Imported into the library as “" + res.imported.title + "”" +
                (res.imported.duplicate ? " (already existed)." : "."),
              "تم الاستيراد إلى المكتبة باسم «" + res.imported.title + "»" +
                (res.imported.duplicate ? " (كان موجودًا بالفعل)." : "."))));
          }
          if (res.import_note) {
            card.appendChild(h("p", { "class": "error" }, res.import_note));
          }
          if (res.text_preview) {
            var pre = h("pre", null, res.text_preview);
            box(pre, "white-space:pre-wrap;word-break:break-word;max-height:320px;overflow:auto");
            card.appendChild(pre);
          }
          convResult.appendChild(card);
          PTOS.toast(L("Conversion done", "اكتمل التحويل"), "ok");
          if (res.imported) return load(searchInput.value.trim());
        }).catch(function (err) {
          convMsg.textContent = L("Conversion failed: ", "فشل التحويل: ") + err.message;
          PTOS.toast(err.message, "error");
        }).then(function () { btn.disabled = !convAvailable; });
      }

      var convBtn = button(L("Convert", "حوّل"), "btn btn-primary", function () {
        doConvert(false, convBtn);
      });
      var convImportBtn = button(
        L("Convert + import to library", "حوّل واستورد إلى المكتبة"), "btn",
        function () { doConvert(true, convImportBtn); });
      convBtn.disabled = true;
      convImportBtn.disabled = true;

      var convCard = h("section", { "class": "card" });
      convCard.appendChild(h("h3", null,
        L("Document Studio — office conversion", "استوديو المستندات — تحويل ملفات الأوفيس")));
      convCard.appendChild(h("p", { "class": "muted" }, L(
        "Convert Word/PowerPoint/Excel/OpenDocument files to PDF or text " +
        "with LibreOffice on this computer. Original files are not kept " +
        "in the library, so converting an imported document uses its " +
        "stored text (no original formatting).",
        "حوّل ملفات Word وPowerPoint وExcel وOpenDocument إلى PDF أو نص " +
        "باستخدام LibreOffice على هذا الجهاز. الملفات الأصلية لا تُحفظ " +
        "في المكتبة، لذا تحويل مستند مستورد يستخدم نصه المحفوظ " +
        "(بدون التنسيق الأصلي).")));
      convCard.appendChild(convStatus);
      var convRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      convRow.appendChild(field(L("Office file", "ملف الأوفيس"), convFile));
      convRow.appendChild(field(
        L("…or imported document", "…أو مستند مستورد"), convDocSelect));
      convRow.appendChild(field(L("Convert to", "التحويل إلى"), convFormat));
      convCard.appendChild(convRow);
      var convActions = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap");
      convActions.appendChild(convBtn);
      convActions.appendChild(convImportBtn);
      convCard.appendChild(convActions);
      convCard.appendChild(convMsg);
      convCard.appendChild(convResult);

      api.get("/api/documents/convert/status").then(function (data) {
        var lo = data.libreoffice || {};
        convAvailable = !!lo.available;
        convStatus.textContent = lo.message || "";
        convStatus.className = convAvailable ? "muted" : "error";
        convBtn.disabled = !convAvailable;
        convImportBtn.disabled = !convAvailable;
        if (!convAvailable) {
          convMsg.textContent = L(
            "Conversion is disabled until LibreOffice is installed.",
            "التحويل معطّل حتى يتم تثبيت LibreOffice.");
        }
      }).catch(function (err) {
        convAvailable = false;
        convStatus.textContent = L(
          "Could not check LibreOffice status: ", "تعذّر التحقق من حالة LibreOffice: ") +
          err.message;
        convStatus.className = "error";
      });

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
          refreshConvDocs();
        }).catch(function (err) {
          listBox.textContent = "";
          listBox.appendChild(h("p", { "class": "error" }, "Could not load documents: " + err.message));
          listBox.appendChild(button("Retry", "btn", function () { load(q); }));
        });
      }

      el.appendChild(heading);
      el.appendChild(sub);
      el.appendChild(importCard);
      el.appendChild(convCard);
      el.appendChild(searchRow);
      el.appendChild(listBox);
      el.appendChild(detailBox);
      load("");
    }
  });
})();
