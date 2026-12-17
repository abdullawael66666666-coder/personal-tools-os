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
        if (typeof uniDocSelect !== "undefined" && uniDocSelect) {
          var uniCurrent = uniDocSelect.value;
          uniDocSelect.textContent = "";
          var uniNone = h("option", { value: "" },
            L("— use uploaded file —", "— استخدام الملف المرفوع —"));
          uniNone.value = "";
          uniDocSelect.appendChild(uniNone);
          state.docs.forEach(function (doc) {
            var opt = h("option", { value: doc.id },
              doc.title + " (" + doc.filename + ")");
            opt.value = doc.id;
            uniDocSelect.appendChild(opt);
          });
          uniDocSelect.value = uniCurrent;
        }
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

      /* ---- Universal Document Studio: matrix + wider conversions ---- */
      var uniFile = h("input", { "class": "input", type: "file" });
      uniFile.type = "file";
      uniFile.multiple = true;
      uniFile.accept = CONVERT_EXTS.concat(
        ["pdf", "jpg", "jpeg", "png", "gif", "bmp"])
        .map(function (e) { return "." + e; }).join(",");
      var uniDocSelect = h("select", { "class": "input" });
      var uniTarget = h("select", { "class": "input" });
      ["pdf", "txt", "docx", "odt", "rtf", "html", "pptx", "odp",
       "xlsx", "ods", "csv", "png", "jpg"].forEach(function (fmt) {
        var opt = h("option", { value: fmt }, "." + fmt);
        opt.value = fmt;
        uniTarget.appendChild(opt);
      });
      var uniPreset = h("select", { "class": "input" });
      var uniDpi = h("input", { "class": "input", type: "number" });
      uniDpi.type = "number"; uniDpi.value = "150";
      uniDpi.min = "36"; uniDpi.max = "300";
      var uniPassword = h("input", { "class": "input", type: "password" });
      uniPassword.type = "password";
      uniPassword.placeholder = L("PDF password (if protected)",
                                  "كلمة سر PDF (إن كان محميًا)");
      var uniMsg = h("p", { "class": "muted", role: "status" });
      var uniResult = h("div");
      var matrixBox = h("div");

      function renderMatrix(data) {
        matrixBox.textContent = "";
        if (data.note) {
          matrixBox.appendChild(h("p", { "class": "muted small" },
            data.note));
        }
        var tools = [];
        tools.push("LibreOffice: " + (data.libreoffice &&
          data.libreoffice.available ? L("found", "موجود")
          : L("not found", "غير موجود")));
        tools.push("pdftoppm: " + (data.pdftoppm &&
          data.pdftoppm.available ? L("found", "موجود")
          : L("not found", "غير موجود")));
        tools.push("pypdf: " + (data.pypdf_available
          ? L("installed", "مثبّت") : L("not installed", "غير مثبّت")));
        matrixBox.appendChild(h("p", { "class": "muted small" },
          tools.join(" · ")));
        var table = h("table", { "class": "table" });
        var head = h("tr");
        [L("From", "من"), L("To", "إلى"), L("Available", "متاح"),
         L("Method", "الطريقة"),
         L("Fidelity / reason", "الدقة / السبب")].forEach(function (t) {
          head.appendChild(h("th", null, t));
        });
        table.appendChild(head);
        (data.conversions || []).forEach(function (entry) {
          var tr = h("tr");
          tr.appendChild(h("td", null, "." + entry.from));
          tr.appendChild(h("td", null, "." + entry.to));
          var badge = h("span",
            { "class": "badge " + (entry.available
                ? "badge-ok" : "badge-error") },
            entry.available ? L("yes", "نعم") : L("no", "لا"));
          var tdAvail = h("td"); tdAvail.appendChild(badge);
          tr.appendChild(tdAvail);
          tr.appendChild(h("td", null, entry.method || "—"));
          tr.appendChild(h("td", null,
            entry.available ? (entry.fidelity || "")
                            : (entry.reason || "")));
          table.appendChild(tr);
        });
        var wrap = h("div", { "class": "table-wrap" });
        box(wrap, "max-height:360px;overflow:auto");
        wrap.appendChild(table);
        matrixBox.appendChild(wrap);
        // Preset picker from the server (single source of truth).
        uniPreset.textContent = "";
        (data.presets || []).forEach(function (preset) {
          var opt = h("option", { value: preset.name },
            preset.label + " — " + preset.description);
          opt.value = preset.name;
          uniPreset.appendChild(opt);
        });
        if (!uniPreset.options.length) {
          var fallback = h("option", { value: "standard" }, "Standard");
          fallback.value = "standard";
          uniPreset.appendChild(fallback);
        }
      }

      function readUniFiles() {
        var files = Array.prototype.slice.call(uniFile.files || []);
        return Promise.all(files.map(function (file) {
          return new Promise(function (resolve, reject) {
            var reader = new FileReader();
            reader.onerror = function () {
              reject(new Error(L("Could not read ",
                                 "تعذّرت قراءة ") + file.name));
            };
            reader.onload = function () {
              resolve({ filename: file.name,
                content_b64: String(reader.result).split(",", 2)[1] || "" });
            };
            reader.readAsDataURL(file);
          });
        }));
      }

      var uniBtn = button(L("Convert (universal)", "حوّل (شامل)"),
        "btn btn-primary", function () {
          var payload = { target_format: uniTarget.value,
                          preset: uniPreset.value || "standard" };
          var dpi = Number(uniDpi.value);
          if (dpi) payload.dpi = dpi;
          if (uniPassword.value) payload.password = uniPassword.value;
          var send = function () {
            uniBtn.disabled = true;
            uniMsg.textContent = L("Converting…", "جارٍ التحويل…");
            uniResult.textContent = "";
            api.post("/api/documents/conversions", payload)
              .then(function (res) {
                uniMsg.textContent = L("Converted via ",
                                       "تم التحويل بواسطة ") +
                  (res.method || "") + ".";
                var card = h("section", { "class": "card" });
                (res.outputs || [res.output]).forEach(function (out) {
                  if (!out) return;
                  card.appendChild(h("p", null, out.filename + " (" +
                    out.size_bytes + " bytes)"));
                  card.appendChild(h("p", { "class": "muted small" },
                    L("Saved at: ", "حُفظ في: ") + out.path));
                });
                if (res.fidelity) {
                  card.appendChild(h("p", { "class": "muted" },
                    res.fidelity));
                }
                if (res.preset) {
                  card.appendChild(h("p", { "class": "muted" },
                    L("Formatting preset: ", "قالب التنسيق: ") +
                    res.preset));
                }
                if (res.note) {
                  card.appendChild(h("p",
                    { "class": "notice notice-warn" }, res.note));
                }
                uniResult.appendChild(card);
                PTOS.toast(L("Conversion done", "اكتمل التحويل"), "ok");
              }).catch(function (err) {
                uniMsg.textContent = L("Conversion failed: ",
                                       "فشل التحويل: ") + err.message;
                PTOS.toast(err.message, "error");
              }).then(function () { uniBtn.disabled = false; });
          };
          if (uniDocSelect.value) {
            payload.document_id = uniDocSelect.value;
            send();
          } else if (uniFile.files && uniFile.files.length > 1) {
            if (uniTarget.value !== "pdf") {
              PTOS.toast(L("Multiple files (images) can only be " +
                "combined into a PDF.",
                "الملفات المتعددة (صور) يمكن دمجها في PDF فقط."),
                "error");
              return;
            }
            readUniFiles().then(function (loaded) {
              payload.files = loaded;
              send();
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          } else if (uniFile.files && uniFile.files.length === 1) {
            readUniFiles().then(function (loaded) {
              payload.filename = loaded[0].filename;
              payload.content_b64 = loaded[0].content_b64;
              send();
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          } else {
            PTOS.toast(L("Choose a file or an imported document first.",
                         "اختر ملفًا أو مستندًا مستوردًا أولًا."),
                       "error");
          }
        });

      var uniCard = h("section", { "class": "card" });
      uniCard.appendChild(h("h3", null, L(
        "Universal Document Studio — conversion matrix",
        "استوديو المستندات الشامل — مصفوفة التحويل")));
      uniCard.appendChild(h("p", { "class": "muted" }, L(
        "What can actually be converted on this computer right now, " +
        "and how. Images (JPG/PNG) become PDF with the built-in " +
        "converter; PDF pages become images via pdftoppm if installed; " +
        "office files convert via LibreOffice within their family " +
        "(Word ↔ PowerPoint is not something LibreOffice can do, so it " +
        "is honestly listed as unavailable). No conversion is 100% " +
        "faithful — always check the output.",
        "ما يمكن تحويله فعليًا على هذا الجهاز الآن وكيف. الصور " +
        "(JPG/PNG) تصبح PDF بالمحوّل المدمج؛ وصفحات PDF تصبح صورًا " +
        "عبر pdftoppm إن كان مثبّتًا؛ وملفات الأوفيس تتحول عبر " +
        "LibreOffice داخل عائلتها (Word ↔ PowerPoint ليس مما يستطيعه " +
        "LibreOffice، لذا يُذكر بصدق أنه غير متاح). لا تحويل دقيق " +
        "100% — تحقق دائمًا من النتيجة.")));
      var uniRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      uniRow.appendChild(field(
        L("File(s) — multiple images combine into one PDF",
          "ملف/ملفات — صور متعددة تُدمج في PDF واحد"), uniFile));
      uniRow.appendChild(field(L("…or imported document",
                                 "…أو مستند مستورد"), uniDocSelect));
      uniRow.appendChild(field(L("Convert to", "التحويل إلى"), uniTarget));
      uniCard.appendChild(uniRow);
      var uniRow2 = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      uniRow2.appendChild(field(
        L("Formatting preset (for .docx output)",
          "قالب التنسيق (لإخراج .docx)"), uniPreset));
      uniRow2.appendChild(field(
        L("DPI (PDF → image)", "الدقة DPI (PDF ← صورة)"), uniDpi));
      uniRow2.appendChild(field(L("Password", "كلمة السر"), uniPassword));
      uniCard.appendChild(uniRow2);
      uniCard.appendChild(uniBtn);
      uniCard.appendChild(uniMsg);
      uniCard.appendChild(uniResult);
      uniCard.appendChild(matrixBox);

      api.get("/api/documents/conversions/matrix").then(renderMatrix)
        .catch(function (err) {
          matrixBox.textContent = "";
          matrixBox.appendChild(h("p", { "class": "error" }, L(
            "Could not load the conversion matrix: ",
            "تعذّر تحميل مصفوفة التحويل: ") + err.message));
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
      el.appendChild(uniCard);
      el.appendChild(searchRow);
      el.appendChild(listBox);
      el.appendChild(detailBox);
      load("");
    }
  });
})();
