/* PDF Studio screen: merge/split/edit/extract/encrypt/compress PDFs.
   Files are read as base64 and sent to /api/pdf/*; outputs are new files
   under exports/ — originals are never modified. No OCR. */
(function () {
  "use strict";
  var h = PTOS.h;

  function lang() {
    return (window.PTOS && window.PTOS.lang && window.PTOS.lang()) || "en";
  }
  function L(en, ar) { return lang() === "ar" ? ar : en; }
  function box(el, css) { el.style.cssText = css; return el; }
  function field(labelText, input) {
    var wrap = box(h("label", { "class": "field" }),
      "display:flex;flex-direction:column;gap:4px;flex:1;min-width:180px");
    wrap.appendChild(h("span", null, labelText));
    wrap.appendChild(input);
    return wrap;
  }
  function textInput(placeholder, type) {
    var i = h("input", { "class": "input", type: type || "text",
      placeholder: placeholder || "" });
    i.type = type || "text"; i.placeholder = placeholder || "";
    return i;
  }
  function selectOf(options) {
    var sel = h("select", { "class": "input" });
    options.forEach(function (pair) {
      var opt = h("option", { value: pair[0] }, pair[1]);
      opt.value = pair[0];
      sel.appendChild(opt);
    });
    return sel;
  }
  function button(label, cls, onClick) {
    var b = h("button", { "class": cls || "btn", type: "button" }, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  function readFiles(fileList) {
    var files = Array.prototype.slice.call(fileList || []);
    return Promise.all(files.map(function (file) {
      return new Promise(function (resolve, reject) {
        var reader = new FileReader();
        reader.onerror = function () {
          reject(new Error(L("Could not read ", "تعذّرت قراءة ") + file.name));
        };
        reader.onload = function () {
          resolve({ filename: file.name,
            content_b64: String(reader.result).split(",", 2)[1] || "" });
        };
        reader.readAsDataURL(file);
      });
    }));
  }

  PTOS.registerScreen({
    id: "pdf",
    title: "PDF Studio",
    titleAr: "استوديو PDF",
    group: "library",
    render: function (el, api) {
      el.textContent = "";
      var available = false;
      var allButtons = [];

      function fmtSize(n) {
        return api.fmtBytes ? api.fmtBytes(n) : (n + " bytes");
      }
      function setEnabled() {
        allButtons.forEach(function (b) { b.disabled = !available; });
      }

      el.appendChild(h("h2", null, L("PDF Studio", "استوديو PDF")));
      el.appendChild(h("p", { "class": "muted" }, L(
        "Merge, split, reorder, rotate, extract text/images, encrypt, " +
        "decrypt and compress PDFs on this computer. Outputs are new " +
        "files under exports/ — originals are never modified. No OCR: " +
        "scanned pages honestly report no text.",
        "ادمج وقسّم وأعد ترتيب ودوّر واستخرج النصوص والصور وشفّر " +
        "وفكّ تشفير واضغط ملفات PDF على هذا الجهاز. النتائج ملفات " +
        "جديدة في exports/ — الأصول لا تُعدَّل أبدًا. لا يوجد OCR: " +
        "الصفحات الممسوحة تُبلَّغ بصدق أنها بلا نص.")));

      var banner = h("p", { "class": "muted", role: "status" },
        L("Checking pypdf…", "جارٍ التحقق من pypdf…"));
      el.appendChild(banner);

      var results = h("div");
      function showResult(title, res) {
        results.textContent = "";
        var card = h("section", { "class": "card" });
        card.appendChild(h("h3", null, title));
        if (res.page_count !== undefined && res.page_count !== null) {
          card.appendChild(h("p", { "class": "muted" },
            L("Pages: ", "الصفحات: ") + res.page_count));
        }
        if (res.encrypted !== undefined) {
          card.appendChild(h("p", { "class": "muted" },
            L("Encrypted: ", "مشفّر: ") +
            (res.encrypted ? L("yes", "نعم") : L("no", "لا"))));
        }
        if (res.metadata && Object.keys(res.metadata).length) {
          var meta = Object.keys(res.metadata).map(function (k) {
            return k + ": " + res.metadata[k];
          }).join(" · ");
          card.appendChild(h("p", { "class": "muted" }, meta));
        }
        if (res.pages && res.pages.length && res.operation === "info") {
          card.appendChild(h("p", { "class": "muted" }, res.pages.map(
            function (p) {
              return p.page + ": " + Math.round(p.width_pt || 0) + "×" +
                Math.round(p.height_pt || 0) + "pt" +
                (p.rotation ? " (" + p.rotation + "°)" : "");
            }).join(" · ")));
        }
        if (res.size_before !== undefined) {
          card.appendChild(h("p", null, L(
            "Size: " + fmtSize(res.size_before) + " → " +
              fmtSize(res.size_after) + " (saved " +
              fmtSize(res.saved_bytes) + ", " + res.saved_percent + "%)",
            "الحجم: " + fmtSize(res.size_before) + " ← " +
              fmtSize(res.size_after))));
        }
        if (res.algorithm) {
          card.appendChild(h("p", { "class": "muted" },
            L("Encryption: ", "التشفير: ") + res.algorithm));
        }
        (res.outputs || []).forEach(function (out) {
          card.appendChild(h("p", null,
            out.filename + " (" + fmtSize(out.size_bytes) + ")"));
          card.appendChild(h("p", { "class": "muted small" },
            L("Saved at: ", "حُفظ في: ") + out.path));
        });
        if (res.pages && res.operation === "extract_text") {
          res.pages.forEach(function (p) {
            card.appendChild(h("h4", null,
              L("Page ", "صفحة ") + p.page +
              (p.has_text ? "" : L(" — no extractable text",
                                   " — لا نص قابلًا للاستخراج"))));
            if (p.text) {
              var pre = h("pre", null, p.text);
              box(pre, "white-space:pre-wrap;word-break:break-word;" +
                "max-height:240px;overflow:auto");
              card.appendChild(pre);
            }
          });
        }
        if (res.summary) {
          card.appendChild(h("p", null, L(
            "Batch: " + res.summary.succeeded + "/" + res.summary.total +
              " succeeded, " + res.summary.failed + " failed.",
            "الدفعة: نجح " + res.summary.succeeded + "/" +
              res.summary.total + "، وفشل " + res.summary.failed + ".")));
          (res.results || []).forEach(function (item) {
            var line = item.filename + ": " + (item.ok
              ? L("ok", "تم") + ((item.outputs || []).map(function (o) {
                  return " → " + o.filename + " (" +
                    fmtSize(o.size_bytes) + ")";
                }).join(""))
              : L("failed — ", "فشل — ") + item.error);
            card.appendChild(h("p",
              { "class": item.ok ? "" : "error" }, line));
          });
        }
        if (res.note) {
          card.appendChild(h("p", { "class": "notice notice-warn" },
            res.note));
        }
        results.appendChild(card);
      }
      function run(btn, path, payload, title) {
        if (!available) { PTOS.toast(banner.textContent, "error"); return; }
        btn.disabled = true;
        results.textContent = "";
        results.appendChild(h("p", { "class": "muted" },
          L("Working…", "جارٍ العمل…")));
        api.post(path, payload).then(function (res) {
          showResult(title, res);
          PTOS.toast(L("Done", "تم"), "ok");
        }).catch(function (err) {
          results.textContent = "";
          results.appendChild(h("p", { "class": "error" }, err.message));
          PTOS.toast(err.message, "error");
        }).then(function () { btn.disabled = !available; });
      }

      /* ---- single-file operations ---- */
      var singleFile = h("input", { "class": "input", type: "file" });
      singleFile.type = "file"; singleFile.accept = ".pdf";
      var opSelect = selectOf([
        ["info", L("Info / metadata", "معلومات / بيانات وصفية")],
        ["split", L("Split by ranges", "تقسيم بنطاقات")],
        ["extract-pages", L("Extract pages", "استخراج صفحات")],
        ["delete-pages", L("Delete pages", "حذف صفحات")],
        ["reorder", L("Reorder pages", "إعادة ترتيب الصفحات")],
        ["rotate", L("Rotate pages", "تدوير الصفحات")],
        ["extract-text", L("Extract text", "استخراج النص")],
        ["extract-images", L("Extract images", "استخراج الصور")],
        ["encrypt", L("Encrypt (password)", "تشفير (كلمة سر)")],
        ["decrypt", L("Decrypt (remove password)", "فك التشفير")],
        ["compress", L("Compress", "ضغط")]
      ]);
      var pagesInput = textInput(L("e.g. 1-3,5 (blank = all where allowed)",
                                   "مثال: 1-3,5 (فارغ = الكل حيث يُسمح)"));
      var angleSelect = selectOf([["90", "90°"], ["180", "180°"],
                                  ["270", "270°"]]);
      var splitMode = selectOf([
        ["per_range", L("One file per range", "ملف لكل نطاق")],
        ["combined", L("Combine selected into one file",
                       "دمج المحدد في ملف واحد")]
      ]);
      var passwordInput = textInput(
        L("Password (open/decrypt, or new password for encrypt)",
          "كلمة السر (للفتح/فك التشفير، أو الجديدة للتشفير)"), "password");
      var ownerInput = textInput(
        L("Owner password (encrypt only, optional)",
          "كلمة سر المالك (للتشفير فقط، اختياري)"), "password");

      var runBtn = button(L("Run operation", "تنفيذ العملية"),
        "btn btn-primary", function () {
          var files = singleFile.files;
          if (!files || !files.length) {
            PTOS.toast(L("Choose a PDF file first.",
                         "اختر ملف PDF أولًا."), "error");
            return;
          }
          readFiles(files).then(function (loaded) {
            var op = opSelect.value;
            var payload = { filename: loaded[0].filename,
                            content_b64: loaded[0].content_b64 };
            var pages = pagesInput.value.trim();
            if (op === "split") {
              payload.ranges = pages; payload.mode = splitMode.value;
            } else if (op === "reorder") {
              payload.order = pages;
            } else if (pages) {
              payload.pages = pages;
            }
            if (op === "rotate") payload.angle = Number(angleSelect.value);
            if (passwordInput.value) payload.password = passwordInput.value;
            if (op === "encrypt" && ownerInput.value) {
              payload.owner_password = ownerInput.value;
            }
            run(runBtn, "/api/pdf/" + op, payload,
                opSelect.options[opSelect.selectedIndex].textContent);
          }).catch(function (err) { PTOS.toast(err.message, "error"); });
        });
      allButtons.push(runBtn);

      var singleCard = h("section", { "class": "card" });
      singleCard.appendChild(h("h3", null,
        L("Single PDF", "ملف PDF واحد")));
      var row1 = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      row1.appendChild(field(L("PDF file", "ملف PDF"), singleFile));
      row1.appendChild(field(L("Operation", "العملية"), opSelect));
      row1.appendChild(field(L("Pages / ranges / order",
                               "الصفحات / النطاقات / الترتيب"), pagesInput));
      singleCard.appendChild(row1);
      var row2 = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      row2.appendChild(field(L("Rotate angle", "زاوية التدوير"),
                             angleSelect));
      row2.appendChild(field(L("Split mode", "وضع التقسيم"), splitMode));
      row2.appendChild(field(L("Password", "كلمة السر"), passwordInput));
      row2.appendChild(field(L("Owner password", "كلمة سر المالك"),
                             ownerInput));
      singleCard.appendChild(row2);
      singleCard.appendChild(h("p", { "class": "muted small" }, L(
        "Page numbers start at 1. Reorder must list every page exactly " +
        "once (e.g. 3,1,2). Passwords are used in memory only and never " +
        "stored.",
        "ترقيم الصفحات يبدأ من 1. إعادة الترتيب يجب أن تذكر كل صفحة " +
        "مرة واحدة بالضبط (مثال: 3,1,2). كلمات السر تُستخدم في " +
        "الذاكرة فقط ولا تُحفظ أبدًا.")));
      singleCard.appendChild(runBtn);
      el.appendChild(singleCard);

      /* ---- merge ---- */
      var mergeFiles = h("input", { "class": "input", type: "file" });
      mergeFiles.type = "file"; mergeFiles.accept = ".pdf";
      mergeFiles.multiple = true;
      var mergeBtn = button(L("Merge PDFs", "دمج ملفات PDF"),
        "btn btn-primary", function () {
          if (!mergeFiles.files || mergeFiles.files.length < 2) {
            PTOS.toast(L("Choose at least two PDFs to merge.",
                         "اختر ملفَي PDF على الأقل للدمج."), "error");
            return;
          }
          readFiles(mergeFiles.files).then(function (loaded) {
            run(mergeBtn, "/api/pdf/merge", { files: loaded },
                L("Merge", "دمج"));
          }).catch(function (err) { PTOS.toast(err.message, "error"); });
        });
      allButtons.push(mergeBtn);
      var mergeCard = h("section", { "class": "card" });
      mergeCard.appendChild(h("h3", null, L("Merge", "دمج")));
      mergeCard.appendChild(field(
        L("PDF files (in the order chosen)", "ملفات PDF (بالترتيب المختار)"),
        mergeFiles));
      mergeCard.appendChild(mergeBtn);
      el.appendChild(mergeCard);

      /* ---- batch ---- */
      var batchFiles = h("input", { "class": "input", type: "file" });
      batchFiles.type = "file"; batchFiles.accept = ".pdf";
      batchFiles.multiple = true;
      var batchOp = selectOf([
        ["compress", L("Compress each", "ضغط كل ملف")],
        ["rotate", L("Rotate each", "تدوير كل ملف")],
        ["extract_text", L("Extract text from each",
                           "استخراج نص كل ملف")],
        ["encrypt", L("Encrypt each", "تشفير كل ملف")],
        ["decrypt", L("Decrypt each", "فك تشفير كل ملف")],
        ["info", L("Info for each", "معلومات كل ملف")]
      ]);
      var batchPassword = textInput(
        L("Password (encrypt/decrypt)", "كلمة السر (تشفير/فك تشفير)"),
        "password");
      var batchBtn = button(L("Run batch", "تنفيذ الدفعة"),
        "btn btn-primary", function () {
          if (!batchFiles.files || !batchFiles.files.length) {
            PTOS.toast(L("Choose PDF files first.",
                         "اختر ملفات PDF أولًا."), "error");
            return;
          }
          readFiles(batchFiles.files).then(function (loaded) {
            var payload = { operation: batchOp.value, files: loaded,
                            options: {} };
            if (batchOp.value === "rotate") {
              payload.options.angle = Number(angleSelect.value);
            }
            if (batchPassword.value) {
              payload.options.password = batchPassword.value;
            }
            run(batchBtn, "/api/pdf/batch", payload,
                L("Batch", "دفعة"));
          }).catch(function (err) { PTOS.toast(err.message, "error"); });
        });
      allButtons.push(batchBtn);
      var batchCard = h("section", { "class": "card" });
      batchCard.appendChild(h("h3", null, L("Batch", "معالجة جماعية")));
      batchCard.appendChild(h("p", { "class": "muted" }, L(
        "Apply one operation to many PDFs (max 20). Each file succeeds " +
        "or fails independently — failures are reported, not hidden.",
        "طبّق عملية واحدة على ملفات PDF كثيرة (بحد أقصى 20). كل ملف " +
        "ينجح أو يفشل مستقلًا — حالات الفشل تُبلَّغ ولا تُخفى.")));
      var batchRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      batchRow.appendChild(field(L("PDF files", "ملفات PDF"), batchFiles));
      batchRow.appendChild(field(L("Operation", "العملية"), batchOp));
      batchRow.appendChild(field(L("Password", "كلمة السر"),
                                 batchPassword));
      batchCard.appendChild(batchRow);
      batchCard.appendChild(batchBtn);
      el.appendChild(batchCard);

      el.appendChild(results);
      setEnabled();

      api.get("/api/pdf/status").then(function (data) {
        available = !!data.available;
        if (available) {
          banner.textContent = L(
            "pypdf " + (data.version || "") + " is available. Max " +
              fmtSize(data.max_file_bytes) + " per file.",
            "pypdf " + (data.version || "") + " متاح. الحد الأقصى " +
              fmtSize(data.max_file_bytes) + " لكل ملف.");
          banner.className = "muted";
        } else {
          banner.textContent = data.install_hint ||
            (data.pypdf && data.pypdf.message) || L(
              "pypdf is not installed; PDF operations are unavailable.",
              "pypdf غير مثبّت؛ عمليات PDF غير متاحة.");
          banner.className = "notice notice-error";
        }
        setEnabled();
      }).catch(function (err) {
        available = false;
        banner.textContent = L("Could not check PDF status: ",
                               "تعذّر التحقق من حالة PDF: ") + err.message;
        banner.className = "notice notice-error";
        setEnabled();
      });
    }
  });
})();
