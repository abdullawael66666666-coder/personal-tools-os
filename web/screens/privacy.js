/* Privacy (Sitr) screen: offline sensitive-data detection + sanitization.
   Analyze never shows originals (masked previews only). Pseudonymize with a
   passphrase stores mappings encrypted in a local vault session; without one
   the mappings come back to this page and are stored nowhere. */
(function () {
  "use strict";
  var h = PTOS.h;

  var STR = {
    en: {
      title: "Privacy Vault (Sitr)",
      sub: "Find and sanitize sensitive data locally before sharing text " +
        "with anyone or any external AI. Nothing leaves this device.",
      warning: "Detection is not guaranteed complete — review the result " +
        "before sharing it anywhere.",
      input: "Text to check",
      inputPh: "Paste text here, or load a .txt / .md / .csv / .json file…",
      loadFile: "Load file", fileLoaded: "Loaded file: ",
      fileBad: "Only .txt, .md, .csv or .json files can be loaded.",
      fileBig: "File is too large (1,000,000 character limit).",
      mode: "Mode",
      modes: {
        pseudonymize: ["Pseudonymize", "Replace with tokens like [EMAIL_1]; reversible with the vault."],
        redact: ["Redact", "Replace with [EMAIL_REDACTED]; not reversible."],
        mask: ["Mask", "Keep only the last 4 characters visible."],
        hash: ["Hash", "Replace with a one-way hash token; same value, same token in this run."]
      },
      passphrase: "Vault passphrase (pseudonymize only)",
      passphrasePh: "Leave empty to get the mappings back instead of storing them",
      sessionName: "Session name (optional)",
      custom: "Custom terms (one per line)",
      customPh: "Names or words that must always be hidden",
      allow: "Allowlist (one per line)",
      allowPh: "Exact values that must never be touched",
      categories: "Categories",
      minConf: "Minimum confidence",
      analyze: "Analyze", sanitize: "Sanitize",
      analyzing: "Analyzing…", sanitizing: "Sanitizing…",
      noText: "Paste or load some text first.",
      findings: "Findings", noFindings: "No sensitive data detected. Still review before sharing.",
      colType: "Type", colPreview: "Masked preview", colConf: "Confidence", colPos: "Position",
      total: " finding(s) detected",
      output: "Sanitized output", copy: "Copy", download: "Download .txt",
      copied: "Copied", copyFailed: "Copy failed — select the text and copy manually.",
      sessionStored: "Mappings stored encrypted. Session id: ",
      mappingsBack: "No passphrase: mappings returned below and NOT stored. " +
        "Keep them safe — anyone holding them can restore the originals.",
      mappings: "Mappings (JSON, keep private)",
      useOutput: "Use sanitized output for restore",
      restore: "Restore", restoring: "Restoring…",
      restoreInput: "Sanitized text to restore",
      restoreSession: "Vault session", noSession: "— use mappings JSON instead —",
      restorePass: "Vault passphrase",
      restoreMappings: "…or paste mappings JSON",
      restored: "Restored text", restoredCount: " token(s) restored",
      sessions: "Vault sessions", noSessions: "No vault sessions yet.",
      mappingsCount: " mapping(s)", del: "Delete", refresh: "Refresh",
      confirmDelete: "Delete this vault session? Its originals will be unrecoverable.",
      deleted: "Session deleted", loadFailed: "Could not load sessions: ",
      cats: { contact: "Contact", financial: "Financial", identity: "Identity",
              secret: "Secrets", network: "Network", location: "Location", custom: "Custom terms" }
    },
    ar: {
      title: "خزنة الخصوصية (ستر)",
      sub: "اكتشف البيانات الحساسة ونظّفها محليًا قبل مشاركة النص مع أي شخص " +
        "أو أي ذكاء اصطناعي خارجي. لا شيء يغادر هذا الجهاز.",
      warning: "الكشف غير مضمون الاكتمال — راجع النتيجة قبل مشاركتها في أي مكان.",
      input: "النص المراد فحصه",
      inputPh: "الصق النص هنا، أو حمّل ملف .txt / .md / .csv / .json…",
      loadFile: "تحميل ملف", fileLoaded: "تم تحميل الملف: ",
      fileBad: "يمكن تحميل ملفات .txt أو .md أو .csv أو .json فقط.",
      fileBig: "الملف كبير جدًا (الحد 1,000,000 حرف).",
      mode: "الوضع",
      modes: {
        pseudonymize: ["استبدال برموز", "استبدال برموز مثل [EMAIL_1]؛ قابل للاسترجاع من الخزنة."],
        redact: ["حجب", "استبدال بـ [EMAIL_REDACTED]؛ غير قابل للاسترجاع."],
        mask: ["إخفاء جزئي", "إبقاء آخر 4 أحرف فقط ظاهرة."],
        hash: ["بصمة", "استبدال برمز بصمة أحادي الاتجاه؛ نفس القيمة = نفس الرمز في هذه المرة."]
      },
      passphrase: "كلمة سر الخزنة (لوضع الاستبدال فقط)",
      passphrasePh: "اتركها فارغة لاستلام جدول الاستبدال بدل تخزينه",
      sessionName: "اسم الجلسة (اختياري)",
      custom: "مصطلحات مخصصة (واحد في كل سطر)",
      customPh: "أسماء أو كلمات يجب إخفاؤها دائمًا",
      allow: "قائمة السماح (واحد في كل سطر)",
      allowPh: "قيم دقيقة يجب ألا تُمس أبدًا",
      categories: "الفئات",
      minConf: "الحد الأدنى للثقة",
      analyze: "تحليل", sanitize: "تنظيف",
      analyzing: "جارٍ التحليل…", sanitizing: "جارٍ التنظيف…",
      noText: "الصق نصًا أو حمّل ملفًا أولًا.",
      findings: "النتائج", noFindings: "لم يُكتشف شيء حساس. راجع النص قبل المشاركة على أي حال.",
      colType: "النوع", colPreview: "معاينة مخفية", colConf: "الثقة", colPos: "الموضع",
      total: " نتيجة مكتشفة",
      output: "النص بعد التنظيف", copy: "نسخ", download: "تنزيل .txt",
      copied: "تم النسخ", copyFailed: "فشل النسخ — حدّد النص وانسخه يدويًا.",
      sessionStored: "خُزّن جدول الاستبدال مشفرًا. رقم الجلسة: ",
      mappingsBack: "بدون كلمة سر: جدول الاستبدال ظاهر أسفل ولم يُخزَّن. " +
        "احتفظ به في مكان آمن — من يملكه يستطيع استرجاع الأصول.",
      mappings: "جدول الاستبدال (JSON، احتفظ به سرًا)",
      useOutput: "استخدام النص المنظّف للاسترجاع",
      restore: "استرجاع", restoring: "جارٍ الاسترجاع…",
      restoreInput: "النص المنظّف المراد استرجاعه",
      restoreSession: "جلسة الخزنة", noSession: "— استخدم JSON الجدول بدلًا من ذلك —",
      restorePass: "كلمة سر الخزنة",
      restoreMappings: "…أو الصق JSON جدول الاستبدال",
      restored: "النص المسترجَع", restoredCount: " رمز تم استرجاعه",
      sessions: "جلسات الخزنة", noSessions: "لا توجد جلسات خزنة بعد.",
      mappingsCount: " قيمة مخزنة", del: "حذف", refresh: "تحديث",
      confirmDelete: "حذف جلسة الخزنة هذه؟ لن يمكن استرجاع أصولها بعد ذلك.",
      deleted: "حُذفت الجلسة", loadFailed: "تعذّر تحميل الجلسات: ",
      cats: { contact: "تواصل", financial: "مالي", identity: "هوية",
              secret: "أسرار", network: "شبكة", location: "موقع", custom: "مصطلحات مخصصة" }
    }
  };
  var CATEGORY_IDS = ["contact", "financial", "identity", "secret",
                      "network", "location", "custom"];
  var MODE_IDS = ["pseudonymize", "redact", "mask", "hash"];

  function box(el, css) { el.style.cssText = css; return el; }
  function field(labelText, input) {
    var wrap = box(h("label", { "class": "field" }),
      "display:flex;flex-direction:column;gap:4px;flex:1;min-width:180px");
    wrap.appendChild(h("span", null, labelText));
    wrap.appendChild(input);
    return wrap;
  }
  function textInput(placeholder, type) {
    var i = h("input", { "class": "input", type: type || "text" });
    i.type = type || "text"; i.placeholder = placeholder || "";
    i.setAttribute("dir", "auto");
    return i;
  }
  function textArea(placeholder, rows, readOnly) {
    var t = h("textarea", { "class": "input" });
    t.rows = rows || 5; t.placeholder = placeholder || "";
    t.readOnly = !!readOnly;
    t.setAttribute("dir", "auto");
    box(t, "width:100%;box-sizing:border-box");
    return t;
  }
  function button(label, cls, onClick) {
    var b = h("button", { "class": cls || "btn", type: "button" }, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  function rowOf(children) {
    var r = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap;align-items:end");
    children.forEach(function (c) { r.appendChild(c); });
    return r;
  }
  function lines(value) {
    return value.split(/[\n,]+/).map(function (v) { return v.trim(); })
      .filter(function (v) { return v.length > 0; });
  }
  function downloadText(filename, text) {
    var url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    var a = h("a", { href: url, download: filename });
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  PTOS.registerScreen({
    id: "privacy",
    title: "Privacy Vault (Sitr)",
    titleAr: "خزنة الخصوصية (ستر)",
    group: "library",
    render: function (el, api) {
      el.textContent = "";
      var lang = (PTOS.lang && PTOS.lang()) || "en";
      var s = STR[lang] || STR.en;
      var other = STR[lang === "ar" ? "en" : "ar"];
      var state = { mode: "pseudonymize", sessions: [] };

      function copyText(text) {
        function fallback() {
          var t = textArea("", 2);
          t.value = text;
          box(t, "position:fixed;opacity:0");
          document.body.appendChild(t);
          t.select();
          var ok = false;
          try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
          document.body.removeChild(t);
          PTOS.toast(ok ? s.copied : s.copyFailed, ok ? "ok" : "error");
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(function () {
            PTOS.toast(s.copied, "ok");
          }).catch(fallback);
        } else { fallback(); }
      }

      el.appendChild(h("h2", null, s.title));
      el.appendChild(h("p", { "class": "muted" }, s.sub));
      var warn = h("section", { "class": "card", role: "alert" });
      box(warn, "border-inline-start:4px solid var(--warn,#c90)");
      warn.appendChild(h("strong", null, "⚠ " + s.warning));
      warn.appendChild(h("p", { "class": "muted" }, other.warning));
      el.appendChild(warn);

      /* ---- input + file ---- */
      var input = textArea(s.inputPh, 9);
      var fileMsg = h("p", { "class": "muted", role: "status" });
      var fileInput = h("input", { type: "file", accept: ".txt,.md,.csv,.json" });
      fileInput.type = "file";
      fileInput.accept = ".txt,.md,.csv,.json";
      fileInput.addEventListener("change", function () {
        var file = fileInput.files && fileInput.files[0];
        if (!file) return;
        if (!/\.(txt|md|csv|json)$/i.test(file.name)) {
          PTOS.toast(s.fileBad, "error"); fileInput.value = ""; return;
        }
        var reader = new FileReader();
        reader.onload = function () {
          var text = String(reader.result || "");
          if (text.length > 1000000) { PTOS.toast(s.fileBig, "error"); return; }
          input.value = text;
          fileMsg.textContent = s.fileLoaded + file.name +
            " (" + text.length + ")";
        };
        reader.onerror = function () { PTOS.toast(s.fileBad, "error"); };
        reader.readAsText(file); /* client-side only; nothing is uploaded */
      });

      /* ---- mode cards ---- */
      var modeCards = {};
      var modeRow = box(h("div"),
        "display:flex;gap:10px;flex-wrap:wrap;margin:6px 0");
      MODE_IDS.forEach(function (mode) {
        var card = h("button", { "class": "card", type: "button" });
        card.type = "button";
        box(card, "flex:1;min-width:160px;text-align:start;cursor:pointer");
        card.appendChild(h("strong", null, s.modes[mode][0]));
        card.appendChild(h("p", { "class": "muted" }, s.modes[mode][1]));
        card.addEventListener("click", function () {
          state.mode = mode;
          paintModes();
        });
        modeCards[mode] = card;
        modeRow.appendChild(card);
      });
      function paintModes() {
        MODE_IDS.forEach(function (mode) {
          var active = state.mode === mode;
          modeCards[mode].setAttribute("aria-pressed", active ? "true" : "false");
          modeCards[mode].style.outline = active
            ? "2px solid var(--accent,#36c)" : "";
          modeCards[mode].style.opacity = active ? "1" : "0.75";
        });
        passField.style.display = state.mode === "pseudonymize" ? "" : "none";
        nameField.style.display = state.mode === "pseudonymize" ? "" : "none";
      }

      var passphrase = textInput(s.passphrasePh, "password");
      var sessionName = textInput("");
      var passField = field(s.passphrase, passphrase);
      var nameField = field(s.sessionName, sessionName);
      var customTerms = textArea(s.customPh, 3);
      var allowlist = textArea(s.allowPh, 3);

      var catChecks = {};
      var catRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      CATEGORY_IDS.forEach(function (cat) {
        var cb = h("input", { type: "checkbox" });
        cb.type = "checkbox"; cb.checked = true;
        catChecks[cat] = cb;
        var lab = box(h("label"),
          "display:flex;gap:6px;align-items:center;cursor:pointer");
        lab.appendChild(cb);
        lab.appendChild(h("span", null, s.cats[cat]));
        catRow.appendChild(lab);
      });
      var minConf = h("select", { "class": "input" });
      [["0.5", "0.50"], ["0.65", "0.65"], ["0.8", "0.80"], ["0.9", "0.90"]]
        .forEach(function (opt) {
          var o = h("option", { value: opt[0] }, opt[1]);
          o.value = opt[0];
          minConf.appendChild(o);
        });

      function payload(extra) {
        var body = {
          text: input.value,
          custom_terms: lines(customTerms.value),
          allowlist: lines(allowlist.value),
          categories: CATEGORY_IDS.filter(function (c) {
            return catChecks[c].checked;
          }),
          min_confidence: parseFloat(minConf.value)
        };
        Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
        return body;
      }

      /* ---- findings table ---- */
      var findingsBox = h("div");
      function renderFindings(res) {
        findingsBox.textContent = "";
        findingsBox.appendChild(h("h3", null,
          s.findings + " — " + (res.total || 0) + s.total));
        var counts = res.counts || {};
        var summary = Object.keys(counts).sort().map(function (t) {
          return t + ": " + counts[t];
        }).join(" · ");
        if (summary) findingsBox.appendChild(h("p", { "class": "muted" }, summary));
        if (!res.findings || !res.findings.length) {
          findingsBox.appendChild(h("p", { "class": "muted" }, s.noFindings));
          return;
        }
        var table = h("table", { "class": "table" });
        var head = h("tr", null,
          h("th", { scope: "col" }, s.colType),
          h("th", { scope: "col" }, s.colPreview),
          h("th", { scope: "col" }, s.colConf),
          h("th", { scope: "col" }, s.colPos));
        table.appendChild(h("thead", null, head));
        var tbody = h("tbody");
        res.findings.forEach(function (f) {
          tbody.appendChild(h("tr", null,
            h("td", null, f.type),
            h("td", { "class": "mono" }, f.preview),
            h("td", null, Number(f.confidence).toFixed(2)),
            h("td", null, f.start + "–" + f.end)));
        });
        table.appendChild(tbody);
        var wrap = h("div", { "class": "table-wrap" });
        box(wrap, "overflow:auto;max-height:320px");
        wrap.appendChild(table);
        findingsBox.appendChild(wrap);
      }

      /* ---- output ---- */
      var output = textArea("", 9, true);
      var outputMsg = h("p", { "class": "muted", role: "status" });
      var mappingsOut = textArea("", 4, true);
      var mappingsWrap = h("div");
      mappingsWrap.appendChild(field(s.mappings, mappingsOut));
      mappingsWrap.style.display = "none";

      var analyzeBtn = button(s.analyze, "btn", function () {
        if (!input.value) { PTOS.toast(s.noText, "error"); return; }
        findingsBox.textContent = "";
        findingsBox.appendChild(h("p", { "class": "muted" }, s.analyzing));
        api.post("/api/privacy/analyze", payload()).then(renderFindings)
          .catch(function (err) {
            findingsBox.textContent = "";
            findingsBox.appendChild(h("p", { "class": "error" }, err.message));
            PTOS.toast(err.message, "error");
          });
      });
      var sanitizeBtn = button(s.sanitize, "btn btn-primary", function () {
        if (!input.value) { PTOS.toast(s.noText, "error"); return; }
        outputMsg.textContent = s.sanitizing;
        api.post("/api/privacy/sanitize", payload({
          mode: state.mode,
          passphrase: passphrase.value || null,
          session_name: sessionName.value.trim() || null
        })).then(function (res) {
          output.value = res.sanitized || "";
          renderFindings(res);
          if (res.session_id) {
            outputMsg.textContent = s.sessionStored + res.session_id;
            mappingsWrap.style.display = "none";
            loadSessions(res.session_id);
          } else if (res.mappings && Object.keys(res.mappings).length) {
            outputMsg.textContent = s.mappingsBack;
            mappingsOut.value = JSON.stringify(res.mappings, null, 2);
            mappingsWrap.style.display = "";
          } else {
            outputMsg.textContent = res.note || "";
            mappingsWrap.style.display = "none";
          }
          PTOS.toast(s.sanitize + " ✓", "ok");
        }).catch(function (err) {
          outputMsg.textContent = err.message;
          PTOS.toast(err.message, "error");
        });
      });

      var mainCard = h("section", { "class": "card" });
      mainCard.appendChild(field(s.input, input));
      mainCard.appendChild(rowOf([field(s.loadFile, fileInput)]));
      mainCard.appendChild(fileMsg);
      mainCard.appendChild(h("h3", null, s.mode));
      mainCard.appendChild(modeRow);
      mainCard.appendChild(rowOf([passField, nameField]));
      mainCard.appendChild(rowOf([
        field(s.custom, customTerms), field(s.allow, allowlist)]));
      mainCard.appendChild(h("h3", null, s.categories));
      mainCard.appendChild(catRow);
      mainCard.appendChild(rowOf([field(s.minConf, minConf)]));
      mainCard.appendChild(rowOf([analyzeBtn, sanitizeBtn]));
      mainCard.appendChild(findingsBox);
      mainCard.appendChild(field(s.output, output));
      mainCard.appendChild(outputMsg);
      mainCard.appendChild(mappingsWrap);
      mainCard.appendChild(rowOf([
        button(s.copy, "btn", function () { copyText(output.value); }),
        button(s.download, "btn", function () {
          downloadText("sanitized.txt", output.value);
        }),
        button(s.useOutput, "btn", function () {
          restoreInput.value = output.value;
          if (mappingsOut.value) restoreMappings.value = mappingsOut.value;
        })
      ]));
      el.appendChild(mainCard);

      /* ---- restore ---- */
      var restoreInput = textArea("", 7);
      var restoreSession = h("select", { "class": "input" });
      var restorePass = textInput("", "password");
      var restoreMappings = textArea("", 4);
      var restoredOut = textArea("", 7, true);
      var restoreMsg = h("p", { "class": "muted", role: "status" });
      var restoreBtn = button(s.restore, "btn btn-primary", function () {
        if (!restoreInput.value) { PTOS.toast(s.noText, "error"); return; }
        var body = { text: restoreInput.value };
        if (restoreSession.value) {
          body.session_id = restoreSession.value;
          body.passphrase = restorePass.value;
        } else if (restoreMappings.value.trim()) {
          body.mappings = restoreMappings.value.trim();
        }
        restoreMsg.textContent = s.restoring;
        api.post("/api/privacy/restore", body).then(function (res) {
          restoredOut.value = res.restored || "";
          restoreMsg.textContent = (res.restored_count || 0) + s.restoredCount;
        }).catch(function (err) {
          restoreMsg.textContent = err.message;
          PTOS.toast(err.message, "error");
        });
      });
      var restoreCard = h("section", { "class": "card" });
      restoreCard.appendChild(h("h3", null, s.restore));
      restoreCard.appendChild(field(s.restoreInput, restoreInput));
      restoreCard.appendChild(rowOf([
        field(s.restoreSession, restoreSession),
        field(s.restorePass, restorePass)]));
      restoreCard.appendChild(field(s.restoreMappings, restoreMappings));
      restoreCard.appendChild(restoreBtn);
      restoreCard.appendChild(restoreMsg);
      restoreCard.appendChild(field(s.restored, restoredOut));
      restoreCard.appendChild(rowOf([
        button(s.copy, "btn", function () { copyText(restoredOut.value); }),
        button(s.download, "btn", function () {
          downloadText("restored.txt", restoredOut.value);
        })
      ]));
      el.appendChild(restoreCard);

      /* ---- sessions ---- */
      var sessionsBox = h("div");
      function renderSessions(selectedId) {
        sessionsBox.textContent = "";
        restoreSession.textContent = "";
        var none = h("option", { value: "" }, s.noSession);
        none.value = "";
        restoreSession.appendChild(none);
        if (!state.sessions.length) {
          sessionsBox.appendChild(h("p", { "class": "muted" }, s.noSessions));
          return;
        }
        state.sessions.forEach(function (sess) {
          var label = sess.name + " · " + sess.created_at + " · " +
            sess.mapping_count + s.mappingsCount;
          var opt = h("option", { value: sess.id }, label);
          opt.value = sess.id;
          if (sess.id === selectedId) opt.selected = true;
          restoreSession.appendChild(opt);
          var r = box(h("div"),
            "display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:6px 0");
          r.appendChild(h("span", null, label));
          r.appendChild(h("span", { "class": "muted mono" }, sess.id));
          r.appendChild(button(s.del, "btn btn-danger", function () {
            if (!window.confirm(s.confirmDelete)) return;
            api.del("/api/privacy/sessions/" + encodeURIComponent(sess.id))
              .then(function () {
                PTOS.toast(s.deleted, "ok");
                return loadSessions();
              })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          sessionsBox.appendChild(r);
        });
        if (selectedId) restoreSession.value = selectedId;
      }
      function loadSessions(selectedId) {
        return api.get("/api/privacy/sessions").then(function (data) {
          state.sessions = data.sessions || [];
          renderSessions(selectedId);
        }).catch(function (err) {
          sessionsBox.textContent = "";
          sessionsBox.appendChild(h("p", { "class": "error" },
            s.loadFailed + err.message));
          sessionsBox.appendChild(button(s.refresh, "btn", function () {
            loadSessions();
          }));
        });
      }
      var sessionsCard = h("section", { "class": "card" });
      sessionsCard.appendChild(h("h3", null, s.sessions));
      sessionsCard.appendChild(sessionsBox);
      sessionsCard.appendChild(button(s.refresh, "btn", function () {
        loadSessions();
      }));
      el.appendChild(sessionsCard);

      paintModes();
      loadSessions();
    }
  });
})();
