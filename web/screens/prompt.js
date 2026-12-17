/* Prompt Studio + Prompt Laboratory screen: templates, version history,
   heuristic auditor, instruction blocks, master composer, prompt chains,
   experiment tracking, model profiles, optimizer, external-AI bridge.
   All user data goes through PTOS.h / textContent — never innerHTML. */
(function () {
  "use strict";
  var h = PTOS.h;

  function box(extra) {
    var d = h("div", { "class": "card" });
    d.style.border = "1px solid rgba(128,128,128,.35)";
    d.style.borderRadius = "10px";
    d.style.padding = "14px";
    d.style.marginBottom = "14px";
    if (extra) Object.assign(d.style, extra);
    return d;
  }
  function field(labelText, control) {
    var wrap = h("label", {}, labelText);
    wrap.style.display = "block";
    wrap.style.marginBottom = "10px";
    wrap.style.fontWeight = "600";
    control.style.display = "block";
    control.style.width = "100%";
    control.style.boxSizing = "border-box";
    control.style.marginTop = "4px";
    control.style.padding = "8px";
    control.style.background = "transparent";
    control.style.color = "inherit";
    control.style.border = "1px solid rgba(128,128,128,.45)";
    control.style.borderRadius = "6px";
    wrap.appendChild(control);
    return wrap;
  }
  function input(value, placeholder) {
    var i = h("input", {});
    i.type = "text";
    i.value = value || "";
    if (placeholder) i.placeholder = placeholder;
    return i;
  }
  function textarea(value, rows, placeholder) {
    var t = h("textarea", {});
    t.rows = rows || 6;
    t.value = value || "";
    if (placeholder) t.placeholder = placeholder;
    return t;
  }
  function btn(label, onClick, primary) {
    var b = h("button", { "class": primary ? "btn primary" : "btn" }, label);
    b.type = "button";
    b.style.padding = "7px 14px";
    b.style.marginRight = "8px";
    b.style.marginBottom = "6px";
    b.style.cursor = "pointer";
    b.style.borderRadius = "6px";
    b.onclick = function () { onClick(b); };
    return b;
  }
  function pre(text) {
    var p = h("pre", {}, text || "");
    p.style.whiteSpace = "pre-wrap";
    p.style.wordBreak = "break-word";
    p.style.border = "1px solid rgba(128,128,128,.3)";
    p.style.borderRadius = "6px";
    p.style.padding = "10px";
    p.style.maxHeight = "360px";
    p.style.overflow = "auto";
    return p;
  }
  function note(text, kind) {
    var d = h("div", {}, text);
    d.style.padding = "9px 12px";
    d.style.borderRadius = "6px";
    d.style.marginBottom = "10px";
    d.style.background = kind === "error" ? "rgba(220,60,60,.14)"
      : kind === "warn" ? "rgba(230,170,40,.16)"
      : kind === "ok" ? "rgba(60,180,90,.14)" : "rgba(128,128,128,.12)";
    return d;
  }
  function heading(text, level) {
    var el = h(level || "h3", {}, text);
    el.style.marginTop = "0";
    return el;
  }
  function copyText(text, what) {
    function done() { PTOS.toast((what || "Text") + " copied.", "ok"); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () {
        PTOS.toast("Copy failed — select the text and copy manually.", "error");
      });
    } else {
      PTOS.toast("Clipboard unavailable — select the text and copy manually.", "error");
    }
  }
  function variablesOf(body) {
    var seen = {}, out = [], m;
    var re = /\{\{\s*([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}/g;
    while ((m = re.exec(body || "")) !== null) {
      if (!seen[m[1]]) { seen[m[1]] = true; out.push(m[1]); }
    }
    return out;
  }
  /* Simple LCS line diff for the optimizer view. */
  function lineDiff(before, after) {
    var a = before.split("\n"), b = after.split("\n");
    if (a.length > 400 || b.length > 400) return null;
    var dp = [], i, j;
    for (i = 0; i <= a.length; i++) dp.push(new Array(b.length + 1).fill(0));
    for (i = a.length - 1; i >= 0; i--)
      for (j = b.length - 1; j >= 0; j--)
        dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1
          : Math.max(dp[i + 1][j], dp[i][j + 1]);
    var out = []; i = 0; j = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { out.push([" ", a[i]]); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(["-", a[i]]); i++; }
      else { out.push(["+", b[j]]); j++; }
    }
    while (i < a.length) out.push(["-", a[i++]]);
    while (j < b.length) out.push(["+", b[j++]]);
    return out;
  }

  PTOS.registerScreen({
    id: "prompt",
    title: "Prompt Studio",
    titleAr: "استوديو الأوامر",
    group: "ai",
    render: function (el, api) {
      var lang = (PTOS.lang && PTOS.lang()) || "en";
      function t(en, ar) { return lang === "ar" ? ar : en; }
      var state = {
        templates: [], selectedId: null, sessions: [], sessionId: null,
        blocks: [], profiles: [], chains: [], experiments: [],
        selectedBlockId: null, selectedProfileId: null,
        selectedChainId: null, composerOrder: [], currentRun: null
      };

      el.appendChild(heading("Prompt Studio", "h2"));
      el.appendChild(note(
        "Templates with {{variables}}, a deterministic optimizer that never " +
        "rewrites URLs or quoted text, and a source-only bridge to external AI " +
        "with a human approve gate. The Prompt Laboratory tabs add version " +
        "history, a heuristic auditor, reusable blocks, a composer, chains, " +
        "experiment tracking and model profiles."));

      var tabBar = h("div", {});
      var sections = {};
      var tabLabels = {
        "Templates": t("Templates", "القوالب"),
        "Versions & Audit": t("Versions & Audit", "الإصدارات والتدقيق"),
        "Blocks & Composer": t("Blocks & Composer", "الكتل والمؤلّف"),
        "Chains": t("Chains", "السلاسل"),
        "Experiments": t("Experiments", "التجارب"),
        "Profiles": t("Profiles", "ملفات النماذج"),
        "Optimizer": t("Optimizer", "المحسّن"),
        "External-AI Bridge": t("External-AI Bridge", "جسر الذكاء الخارجي")
      };
      Object.keys(tabLabels).forEach(function (name) {
        var sec = h("div", {});
        sections[name] = sec;
        var b = btn(tabLabels[name], function () {
          Object.keys(sections).forEach(function (k) {
            sections[k].style.display = k === name ? "" : "none";
          });
          if (name !== "Templates" && name !== "Optimizer" &&
              name !== "External-AI Bridge") loadLab();
          if (name === "Versions & Audit") loadVersions();
        });
        tabBar.appendChild(b);
      });
      el.appendChild(tabBar);
      Object.keys(sections).forEach(function (k) { el.appendChild(sections[k]); });
      Object.keys(sections).forEach(function (k) {
        if (k !== "Templates") sections[k].style.display = "none";
      });

      function fail(err) {
        PTOS.toast(err.message || String(err), "error");
      }

      /* ---------------- Templates ---------------- */
      var tSec = sections["Templates"];
      var search = input("", "Search title, body or tag…");
      var listBox = box();
      var titleIn = input("", "Template title");
      var bodyIn = textarea("", 8, "Write the prompt. Use {{variable}} placeholders.");
      var tagsIn = input("", "tags, comma, separated");
      var changeNoteIn = input("", t(
        "Optional note saved with this version snapshot",
        "ملاحظة اختيارية تُحفظ مع لقطة هذا الإصدار"));
      var varBox = box();
      var renderOut = h("div", {});
      var renderProfileSel = h("select", {});
      var formBox = box();
      formBox.appendChild(heading("Template"));
      formBox.appendChild(field("Title", titleIn));
      formBox.appendChild(field("Body", bodyIn));
      formBox.appendChild(field("Tags", tagsIn));
      formBox.appendChild(field(t("Change note (version history)",
        "ملاحظة التغيير (سجل الإصدارات)"), changeNoteIn));
      var saveBtn = btn("Save template", function () { saveTemplate(); }, true);
      var newBtn = btn("New", function () { selectTemplate(null); });
      var delBtn = btn("Delete", function () { deleteTemplate(); });
      formBox.appendChild(saveBtn);
      formBox.appendChild(newBtn);
      formBox.appendChild(delBtn);

      var renderBox = box();
      renderBox.appendChild(heading("Render"));
      renderBox.appendChild(field(t("Model profile (optional wrap)",
        "ملف النموذج (تغليف اختياري)"), renderProfileSel));
      renderBox.appendChild(varBox);
      renderBox.appendChild(btn("Render", function () { doRender(); }, true));
      renderBox.appendChild(renderOut);

      tSec.appendChild(field("Search", search));
      tSec.appendChild(listBox);
      tSec.appendChild(formBox);
      tSec.appendChild(renderBox);
      search.oninput = function () { loadTemplates(); };
      bodyIn.oninput = function () { buildVarInputs(); };

      function selected() {
        return state.templates.filter(function (t) {
          return t.id === state.selectedId;
        })[0] || null;
      }
      function selectTemplate(t) {
        state.selectedId = t ? t.id : null;
        titleIn.value = t ? t.title : "";
        bodyIn.value = t ? t.body : "";
        tagsIn.value = t ? t.tags.join(", ") : "";
        renderOut.textContent = "";
        buildVarInputs();
        drawList();
      }
      function drawList() {
        listBox.textContent = "";
        listBox.appendChild(heading("Templates (" + state.templates.length + ")"));
        if (!state.templates.length) {
          listBox.appendChild(note("No templates yet. Write one below and save it."));
          return;
        }
        state.templates.forEach(function (t) {
          var row = h("div", {});
          row.style.padding = "6px 0";
          row.style.borderBottom = "1px solid rgba(128,128,128,.2)";
          var link = btn(t.title, function () { selectTemplate(t); });
          if (t.id === state.selectedId) link.style.fontWeight = "700";
          row.appendChild(link);
          var meta = h("span", {},
            (t.version ? "  v" + t.version : "") +
            (t.tags.length ? " [" + t.tags.join(", ") + "]" : "") +
            (t.variables.length ? "  variables: " + t.variables.join(", ") : ""));
          row.appendChild(meta);
          listBox.appendChild(row);
        });
      }
      function loadTemplates() {
        listBox.textContent = "";
        listBox.appendChild(note("Loading templates…"));
        var q = search.value.trim();
        api.get("/api/prompts" + (q ? "?q=" + encodeURIComponent(q) : ""))
          .then(function (data) {
            state.templates = data.templates;
            drawList();
            refreshTemplateSelects();
          })
          .catch(function (err) {
            listBox.textContent = "";
            listBox.appendChild(note("Could not load templates: " + err.message, "error"));
          });
      }
      function saveTemplate() {
        var payload = {
          title: titleIn.value.trim(),
          body: bodyIn.value,
          tags: tagsIn.value.split(",").map(function (s) { return s.trim(); })
            .filter(Boolean),
          change_note: changeNoteIn.value.trim()
        };
        if (!payload.title || !payload.body.trim()) {
          PTOS.toast("Title and body are required.", "error");
          return;
        }
        var req = state.selectedId
          ? api.post("/api/prompts/" + state.selectedId + "/update", payload)
          : api.post("/api/prompts", payload);
        req.then(function (saved) {
          PTOS.toast("Template saved as version " + (saved.version || "?") +
            ".", "ok");
          state.selectedId = saved.id;
          changeNoteIn.value = "";
          loadTemplates();
          buildVarInputs();
          loadVersions();
        }).catch(fail);
      }
      function deleteTemplate() {
        if (!state.selectedId) { PTOS.toast("Select a template first.", "error"); return; }
        if (!window.confirm("Delete this template?")) return;
        api.del("/api/prompts/" + state.selectedId).then(function () {
          PTOS.toast("Template deleted.", "ok");
          selectTemplate(null);
          loadTemplates();
        }).catch(fail);
      }
      function buildVarInputs() {
        varBox.textContent = "";
        var vars = variablesOf(bodyIn.value);
        if (!vars.length) {
          varBox.appendChild(note("No {{variables}} in the current body."));
          return;
        }
        vars.forEach(function (name) {
          var inp = input("", "{{" + name + "}}");
          inp.dataset.varName = name;
          varBox.appendChild(field(name, inp));
        });
      }
      function doRender() {
        var variables = {};
        varBox.querySelectorAll("input[data-var-name]").forEach(function (inp) {
          if (inp.value !== "") variables[inp.dataset.varName] = inp.value;
        });
        renderOut.textContent = "";
        renderOut.appendChild(note("Rendering…"));
        var renderPayload = { variables: variables };
        if (renderProfileSel.value) {
          renderPayload.model_profile_id = renderProfileSel.value;
        }
        var req = state.selectedId
          ? api.post("/api/prompts/" + state.selectedId + "/render", renderPayload)
          : api.post("/api/prompts/render",
              Object.assign({ body: bodyIn.value }, renderPayload));
        req.then(function (r) {
          renderOut.textContent = "";
          if (!r.complete) {
            renderOut.appendChild(note(
              "Missing variables (left as placeholders, never blanked): " +
              r.missing_variables.join(", "), "warn"));
          } else {
            renderOut.appendChild(note("All variables filled.", "ok"));
          }
          if (r.warning) renderOut.appendChild(note("⚠ " + r.warning, "warn"));
          renderOut.appendChild(pre(r.rendered));
          renderOut.appendChild(btn("Copy rendered prompt", function () {
            copyText(r.rendered, "Rendered prompt");
          }));
        }).catch(function (err) {
          renderOut.textContent = "";
          renderOut.appendChild(note("Render failed: " + err.message, "error"));
        });
      }
      buildVarInputs();
      loadTemplates();

      /* ---------------- Prompt Laboratory (shared) ---------------- */
      function fillSelect(sel, options) {
        var keep = sel.value;
        sel.textContent = "";
        options.forEach(function (opt) {
          var o = h("option", {}, opt.label);
          o.value = opt.value;
          sel.appendChild(o);
        });
        var exists = options.some(function (o) { return o.value === keep; });
        sel.value = exists ? keep : (options.length ? options[0].value : "");
      }
      function templateOptions(noneLabel) {
        var opts = noneLabel ? [{ value: "", label: noneLabel }] : [];
        state.templates.forEach(function (tpl) {
          opts.push({ value: tpl.id,
            label: tpl.title + (tpl.version ? " (v" + tpl.version + ")" : "") });
        });
        return opts;
      }
      function profileOptions() {
        var opts = [{ value: "", label: t("(no profile)", "(بدون ملف)") }];
        state.profiles.forEach(function (p) {
          opts.push({ value: p.id, label: p.name +
            (p.target_tool ? " — " + p.target_tool : "") });
        });
        return opts;
      }
      function parseJsonObj(text, label) {
        if (!text || !text.trim()) return {};
        try {
          var value = JSON.parse(text);
          if (!value || typeof value !== "object" || Array.isArray(value)) {
            PTOS.toast(label + " must be a JSON object.", "error");
            return null;
          }
          return value;
        } catch (e) {
          PTOS.toast(label + " is not valid JSON: " + e.message, "error");
          return null;
        }
      }
      function diffView(diffText) {
        var boxEl = pre("");
        boxEl.textContent = "";
        if (!diffText) {
          boxEl.appendChild(h("div", {}, t("(identical)", "(متطابق)")));
          return boxEl;
        }
        diffText.split("\n").forEach(function (line) {
          var row = h("div", {}, line || " ");
          if (line.charAt(0) === "+" && line.indexOf("+++") !== 0) {
            row.style.background = "rgba(60,180,90,.16)";
          } else if (line.charAt(0) === "-" && line.indexOf("---") !== 0) {
            row.style.background = "rgba(220,60,60,.16)";
          } else if (line.indexOf("@@") === 0) {
            row.style.opacity = "0.7";
          }
          boxEl.appendChild(row);
        });
        return boxEl;
      }
      function checkField(labelText, checked) {
        var wrap = h("label", {});
        wrap.style.display = "block";
        wrap.style.marginBottom = "10px";
        var cb = h("input", {});
        cb.type = "checkbox";
        cb.checked = !!checked;
        cb.style.marginInlineEnd = "8px";
        wrap.appendChild(cb);
        wrap.appendChild(h("span", {}, labelText));
        wrap.checkbox = cb;
        return wrap;
      }
      function refreshTemplateSelects() {
        if (typeof versionTemplateSel === "undefined" || !versionTemplateSel) return;
        fillSelect(versionTemplateSel, templateOptions(null));
        if (state.selectedId) versionTemplateSel.value = state.selectedId;
        fillSelect(composerTemplateSel,
          templateOptions(t("(no template)", "(بدون قالب)")));
        fillSelect(expTemplateSel,
          templateOptions(t("(no template)", "(بدون قالب)")));
        fillSelect(expFilterTemplateSel,
          templateOptions(t("(all templates)", "(كل القوالب)")));
        drawChainSteps();  // step template selects follow the template list
      }
      function refreshProfileSelects() {
        [renderProfileSel, auditProfileSel, composerProfileSel,
         expProfileSel].forEach(function (sel) {
          if (sel) fillSelect(sel, profileOptions());
        });
      }
      function loadLab() {
        Promise.all([
          api.get("/api/prompt/blocks"),
          api.get("/api/prompt/profiles"),
          api.get("/api/prompt/chains"),
          api.get("/api/prompt/experiments")
        ]).then(function (results) {
          state.blocks = results[0].blocks;
          state.profiles = results[1].profiles;
          state.chains = results[2].chains;
          state.experiments = results[3].experiments;
          refreshProfileSelects();
          drawBlocks();
          drawComposerOrder();
          drawProfiles();
          drawChains();
          drawExperiments();
        }).catch(fail);
      }

      /* ---------------- Versions & Audit ---------------- */
      var vaSec = sections["Versions & Audit"];
      var versionTemplateSel = h("select", {});
      var versionsBox = box();
      var versionViewBox = h("div", {});
      var compareFromSel = h("select", {});
      var compareToSel = h("select", {});
      var compareOut = h("div", {});
      var versionsCard = box();
      versionsCard.appendChild(heading(t("Version history", "سجل الإصدارات")));
      versionsCard.appendChild(note(t(
        "Every save snapshots a version. Restoring creates a new version; " +
        "history is never rewritten.",
        "كل حفظ ينشئ لقطة إصدار. الاستعادة تنشئ إصداراً جديداً ولا تعيد كتابة السجل.")));
      versionsCard.appendChild(field(t("Template", "القالب"), versionTemplateSel));
      versionsCard.appendChild(btn(t("Load versions", "تحميل الإصدارات"),
        function () { loadVersions(); }, true));
      versionsCard.appendChild(versionsBox);
      versionsCard.appendChild(versionViewBox);
      versionsCard.appendChild(heading(t("Compare versions", "مقارنة الإصدارات"), "h4"));
      versionsCard.appendChild(field(t("From version", "من إصدار"), compareFromSel));
      versionsCard.appendChild(field(t("To version", "إلى إصدار"), compareToSel));
      versionsCard.appendChild(btn(t("Compare", "قارن"), function () {
        var tid = versionTemplateSel.value;
        if (!tid) { PTOS.toast("Select a template first.", "error"); return; }
        api.post("/api/prompt/templates/" + tid + "/versions/compare", {
          from_version: Number(compareFromSel.value),
          to_version: Number(compareToSel.value)
        }).then(function (r) {
          compareOut.textContent = "";
          compareOut.appendChild(note(
            "+" + r.added_lines + " / −" + r.removed_lines + " " +
            t("lines", "سطر") +
            (r.title_changed ? " · " + t("title changed", "تغيّر العنوان") : "") +
            (r.variables_added.length
              ? " · +" + r.variables_added.join(", ") : "") +
            (r.variables_removed.length
              ? " · −" + r.variables_removed.join(", ") : "")));
          compareOut.appendChild(diffView(r.diff));
        }).catch(fail);
      }, true));
      versionsCard.appendChild(compareOut);
      vaSec.appendChild(versionsCard);

      function loadVersions() {
        if (!versionTemplateSel) return;
        var tid = versionTemplateSel.value || state.selectedId;
        if (!tid) {
          versionsBox.textContent = "";
          versionsBox.appendChild(note(t(
            "Save or select a template first.",
            "احفظ قالباً أو اختره أولاً.")));
          return;
        }
        versionTemplateSel.value = tid;
        versionsBox.textContent = "";
        versionsBox.appendChild(note(t("Loading versions…", "جارٍ تحميل الإصدارات…")));
        api.get("/api/prompt/templates/" + tid + "/versions")
          .then(function (data) {
            var opts = data.versions.map(function (v) {
              return { value: String(v.version), label: "v" + v.version };
            });
            fillSelect(compareFromSel, opts.slice().reverse());
            fillSelect(compareToSel, opts);
            versionsBox.textContent = "";
            versionsBox.appendChild(heading(
              t("Versions", "الإصدارات") + " (" + data.count + ")", "h4"));
            data.versions.forEach(function (v) {
              var row = h("div", {});
              row.style.padding = "6px 0";
              row.style.borderBottom = "1px solid rgba(128,128,128,.2)";
              row.appendChild(h("strong", {}, "v" + v.version + " "));
              row.appendChild(h("span", {},
                (v.created_at || "") + " · " + v.char_count + " " +
                t("chars", "حرف") +
                (v.change_note ? " · " + v.change_note : "")));
              row.appendChild(btn(t("View", "عرض"), function () {
                api.get("/api/prompt/templates/" + tid + "/versions/" +
                        v.version).then(function (full) {
                  versionViewBox.textContent = "";
                  versionViewBox.appendChild(heading(
                    "v" + full.version + " — " + full.title, "h4"));
                  versionViewBox.appendChild(pre(full.body));
                  versionViewBox.appendChild(btn(
                    t("Copy body", "نسخ النص"),
                    function () { copyText(full.body, "Version body"); }));
                }).catch(fail);
              }));
              row.appendChild(btn(t("Restore", "استعادة"), function () {
                if (!window.confirm(t(
                    "Restore v" + v.version + "? This creates a new version; " +
                    "history is kept.",
                    "استعادة الإصدار " + v.version + "؟ سيُنشأ إصدار جديد ويبقى السجل."))) return;
                api.post("/api/prompt/templates/" + tid + "/versions/" +
                         v.version + "/restore", {}).then(function (r) {
                  PTOS.toast(t("Restored as version ", "تمت الاستعادة كإصدار ") +
                    r.new_version + ".", "ok");
                  if (r.id === state.selectedId) {
                    titleIn.value = r.title;
                    bodyIn.value = r.body;
                    tagsIn.value = r.tags.join(", ");
                    buildVarInputs();
                  }
                  loadTemplates();
                  loadVersions();
                }).catch(fail);
              }));
              versionsBox.appendChild(row);
            });
          })
          .catch(function (err) {
            versionsBox.textContent = "";
            versionsBox.appendChild(note(
              "Could not load versions: " + err.message, "error"));
          });
      }
      versionTemplateSel.onchange = function () { loadVersions(); };

      var auditBody = textarea("", 8, t(
        "Paste a prompt to audit, or load the editor body.",
        "الصق أمراً لتدقيقه أو حمّل نص المحرر."));
      var auditVars = textarea("", 3, '{"topic": "ECG"}');
      var auditProfileSel = h("select", {});
      var auditOut = h("div", {});
      var auditCard = box();
      auditCard.appendChild(heading(t("Prompt Auditor", "مدقق الأوامر")));
      auditCard.appendChild(note(t(
        "Rule-based heuristic only: it can miss real problems and flag " +
        "harmless wording. The score is a rough guide, not a quality guarantee.",
        "قواعد إرشادية فقط: قد يفوتها مشاكل حقيقية وقد تنبّه على صياغة سليمة. " +
        "الدرجة دليل تقريبي وليست ضمان جودة."), "warn"));
      auditCard.appendChild(field(t("Prompt", "الأمر"), auditBody));
      auditCard.appendChild(field(t(
        "Variables JSON (optional — checks undefined/unused)",
        "متغيرات JSON (اختياري — لفحص غير المعرّفة وغير المستخدمة)"), auditVars));
      auditCard.appendChild(field(t("Model profile (length guidance)",
        "ملف النموذج (إرشاد الطول)"), auditProfileSel));
      auditCard.appendChild(btn(t("Use editor body", "استخدم نص المحرر"),
        function () { auditBody.value = bodyIn.value; }));
      auditCard.appendChild(btn(t("Audit", "دقّق"), function () {
        if (!auditBody.value.trim()) {
          PTOS.toast("Paste a prompt first.", "error");
          return;
        }
        var payload = { body: auditBody.value };
        if (auditVars.value.trim()) {
          var vars = parseJsonObj(auditVars.value, "Variables");
          if (vars === null) return;
          payload.variables = vars;
        }
        if (auditProfileSel.value) {
          payload.model_profile_id = auditProfileSel.value;
        }
        auditOut.textContent = "";
        auditOut.appendChild(note(t("Auditing…", "جارٍ التدقيق…")));
        api.post("/api/prompt/audit", payload).then(function (r) {
          auditOut.textContent = "";
          auditOut.appendChild(note(
            t("Heuristic score", "الدرجة الإرشادية") + ": " + r.score +
            "/100 · " + r.counts.error + " " + t("errors", "أخطاء") +
            " · " + r.counts.warning + " " + t("warnings", "تنبيهات") +
            " · " + r.counts.info + " info · " + r.char_count + " " +
            t("chars", "حرف"),
            r.counts.error ? "error" : r.counts.warning ? "warn" : "ok"));
          if (!r.findings.length) {
            auditOut.appendChild(note(t(
              "No rule triggered. That does not guarantee the prompt is good.",
              "لم تُفعَّل أي قاعدة. هذا لا يضمن جودة الأمر."), "ok"));
          }
          r.findings.forEach(function (f) {
            var kind = f.severity === "error" ? "error"
              : f.severity === "warning" ? "warn" : "";
            auditOut.appendChild(note(
              "[" + f.severity + "] " + f.message + " → " + f.suggestion,
              kind));
          });
        }).catch(function (err) {
          auditOut.textContent = "";
          auditOut.appendChild(note("Audit failed: " + err.message, "error"));
        });
      }, true));
      auditCard.appendChild(auditOut);
      vaSec.appendChild(auditCard);

      /* ---------------- Blocks & Composer ---------------- */
      var bcSec = sections["Blocks & Composer"];
      var blockNameIn = input("", t("Block name", "اسم الكتلة"));
      var blockCategoryIn = input("general", t("Category", "الفئة"));
      var blockBodyIn = textarea("", 5, t(
        "Reusable instruction, e.g. 'Do not include drug doses.'",
        "تعليمة قابلة لإعادة الاستخدام"));
      var blocksBox = box();
      var blockCard = box();
      blockCard.appendChild(heading(t("Instruction blocks", "كتل التعليمات")));
      blockCard.appendChild(blocksBox);
      blockCard.appendChild(field(t("Name", "الاسم"), blockNameIn));
      blockCard.appendChild(field(t("Category", "الفئة"), blockCategoryIn));
      blockCard.appendChild(field(t("Body", "النص"), blockBodyIn));
      blockCard.appendChild(btn(t("Save block", "حفظ الكتلة"), function () {
        var payload = { name: blockNameIn.value.trim(),
          category: blockCategoryIn.value.trim() || "general",
          body: blockBodyIn.value };
        if (!payload.name || !payload.body.trim()) {
          PTOS.toast("Block name and body are required.", "error");
          return;
        }
        var req = state.selectedBlockId
          ? api.post("/api/prompt/blocks/" + state.selectedBlockId + "/update",
                     payload)
          : api.post("/api/prompt/blocks", payload);
        req.then(function (b) {
          state.selectedBlockId = b.id;
          PTOS.toast(t("Block saved.", "تم حفظ الكتلة."), "ok");
          loadLab();
        }).catch(fail);
      }, true));
      blockCard.appendChild(btn(t("New", "جديد"), function () {
        state.selectedBlockId = null;
        blockNameIn.value = "";
        blockCategoryIn.value = "general";
        blockBodyIn.value = "";
        drawBlocks();
      }));
      blockCard.appendChild(btn(t("Delete", "حذف"), function () {
        if (!state.selectedBlockId) {
          PTOS.toast("Select a block first.", "error");
          return;
        }
        if (!window.confirm(t("Delete this block?", "حذف هذه الكتلة؟"))) return;
        api.del("/api/prompt/blocks/" + state.selectedBlockId).then(function () {
          state.composerOrder = state.composerOrder.filter(function (id) {
            return id !== state.selectedBlockId;
          });
          state.selectedBlockId = null;
          PTOS.toast(t("Block deleted.", "تم حذف الكتلة."), "ok");
          loadLab();
        }).catch(fail);
      }));
      var insertPositionSel = h("select", {});
      fillSelect(insertPositionSel, [
        { value: "end", label: t("at end of template", "في نهاية القالب") },
        { value: "start", label: t("at start of template", "في بداية القالب") }
      ]);
      blockCard.appendChild(field(t("Insert selected block into the " +
        "selected template (Templates tab)", "إدراج الكتلة المختارة في القالب المختار"),
        insertPositionSel));
      blockCard.appendChild(btn(t("Insert into template", "إدراج في القالب"),
        function () {
          if (!state.selectedBlockId || !state.selectedId) {
            PTOS.toast("Select a block and a template first.", "error");
            return;
          }
          api.post("/api/prompt/blocks/" + state.selectedBlockId + "/insert", {
            template_id: state.selectedId,
            position: insertPositionSel.value
          }).then(function (r) {
            PTOS.toast(t("Inserted; template is now version ",
              "تم الإدراج؛ القالب الآن إصدار ") + r.new_version + ".", "ok");
            bodyIn.value = r.body;
            buildVarInputs();
            loadTemplates();
          }).catch(fail);
        }));
      bcSec.appendChild(blockCard);

      function drawBlocks() {
        blocksBox.textContent = "";
        blocksBox.appendChild(heading(
          t("Blocks", "الكتل") + " (" + state.blocks.length + ")", "h4"));
        if (!state.blocks.length) {
          blocksBox.appendChild(note(t(
            "No blocks yet. Save reusable instructions below.",
            "لا كتل بعد. احفظ تعليمات قابلة لإعادة الاستخدام بالأسفل.")));
          return;
        }
        state.blocks.forEach(function (b) {
          var row = h("div", {});
          row.style.padding = "5px 0";
          row.style.borderBottom = "1px solid rgba(128,128,128,.2)";
          var link = btn(b.name, function () {
            state.selectedBlockId = b.id;
            blockNameIn.value = b.name;
            blockCategoryIn.value = b.category;
            blockBodyIn.value = b.body;
            drawBlocks();
          });
          if (b.id === state.selectedBlockId) link.style.fontWeight = "700";
          row.appendChild(link);
          row.appendChild(h("span", {}, " [" + b.category + "] "));
          row.appendChild(btn(t("Add to composer", "أضف للمؤلّف"), function () {
            state.composerOrder.push(b.id);
            drawComposerOrder();
          }));
          blocksBox.appendChild(row);
        });
      }

      var composerOrderBox = box();
      var composerTemplateSel = h("select", {});
      var composerPositionSel = h("select", {});
      fillSelect(composerPositionSel, [
        { value: "end", label: t("template after blocks", "القالب بعد الكتل") },
        { value: "start", label: t("template before blocks", "القالب قبل الكتل") }
      ]);
      var composerVars = textarea("", 3, '{"topic": "ECG"}');
      var composerProfileSel = h("select", {});
      var composerSaveTitle = input("", t(
        "Title if saving as a new template", "العنوان عند الحفظ كقالب جديد"));
      var composerOut = h("div", {});
      var composerCard = box();
      composerCard.appendChild(heading(t("Master Composer", "المؤلّف الرئيسي")));
      composerCard.appendChild(note(t(
        "Ordered blocks + a template + variables. Preview renders the " +
        "variables; saving keeps the {{placeholders}} for reuse.",
        "كتل مرتبة + قالب + متغيرات. المعاينة تعرض القيم؛ الحفظ يبقي العناصر النائبة لإعادة الاستخدام.")));
      composerCard.appendChild(composerOrderBox);
      composerCard.appendChild(field(t("Template", "القالب"), composerTemplateSel));
      composerCard.appendChild(field(t("Template position", "موضع القالب"),
        composerPositionSel));
      composerCard.appendChild(field(t("Variables JSON", "متغيرات JSON"),
        composerVars));
      composerCard.appendChild(field(t("Model profile (optional)",
        "ملف النموذج (اختياري)"), composerProfileSel));
      composerCard.appendChild(field(t("Save as title", "الحفظ بعنوان"),
        composerSaveTitle));
      composerCard.appendChild(btn(t("Preview", "معاينة"), function () {
        doCompose(false);
      }, true));
      composerCard.appendChild(btn(t("Save as new template", "حفظ كقالب جديد"),
        function () { doCompose(true); }));
      composerCard.appendChild(composerOut);
      bcSec.appendChild(composerCard);

      function drawComposerOrder() {
        composerOrderBox.textContent = "";
        composerOrderBox.appendChild(heading(
          t("Block order", "ترتيب الكتل"), "h4"));
        if (!state.composerOrder.length) {
          composerOrderBox.appendChild(note(t(
            "No blocks in the composition yet — use 'Add to composer'.",
            "لا كتل في التركيب بعد — استخدم «أضف للمؤلّف».")));
          return;
        }
        state.composerOrder.forEach(function (id, idx) {
          var block = state.blocks.filter(function (b) {
            return b.id === id;
          })[0];
          var row = h("div", {});
          row.style.padding = "4px 0";
          row.appendChild(h("span", {},
            (idx + 1) + ". " + (block ? block.name : "(deleted block)")));
          row.appendChild(btn("↑", function () {
            if (idx === 0) return;
            var tmp = state.composerOrder[idx - 1];
            state.composerOrder[idx - 1] = id;
            state.composerOrder[idx] = tmp;
            drawComposerOrder();
          }));
          row.appendChild(btn("↓", function () {
            if (idx >= state.composerOrder.length - 1) return;
            var tmp = state.composerOrder[idx + 1];
            state.composerOrder[idx + 1] = id;
            state.composerOrder[idx] = tmp;
            drawComposerOrder();
          }));
          row.appendChild(btn(t("Remove", "إزالة"), function () {
            state.composerOrder.splice(idx, 1);
            drawComposerOrder();
          }));
          composerOrderBox.appendChild(row);
        });
      }
      function doCompose(save) {
        var vars = parseJsonObj(composerVars.value, "Variables");
        if (vars === null) return;
        var payload = {
          block_ids: state.composerOrder.slice(),
          template_position: composerPositionSel.value,
          variables: vars
        };
        if (composerTemplateSel.value) {
          payload.template_id = composerTemplateSel.value;
        }
        if (composerProfileSel.value) {
          payload.model_profile_id = composerProfileSel.value;
        }
        if (save) {
          if (!composerSaveTitle.value.trim()) {
            PTOS.toast("Give the new template a title first.", "error");
            return;
          }
          payload.save_as_title = composerSaveTitle.value.trim();
        }
        composerOut.textContent = "";
        composerOut.appendChild(note(t("Composing…", "جارٍ التأليف…")));
        api.post("/api/prompt/compose", payload).then(function (r) {
          composerOut.textContent = "";
          composerOut.appendChild(note(
            t("Order", "الترتيب") + ": " + r.order.join(" → ")));
          if (!r.complete) {
            composerOut.appendChild(note(t(
              "Missing variables (left as placeholders): ",
              "متغيرات ناقصة (بقيت عناصر نائبة): ") +
              r.missing_variables.join(", "), "warn"));
          }
          if (r.exceeds_profile_max_chars) {
            composerOut.appendChild(note("⚠ " + t(
              "Over the profile length guidance.",
              "تجاوز إرشاد طول الملف."), "warn"));
          }
          composerOut.appendChild(heading(t("Rendered preview", "معاينة معروضة"), "h4"));
          composerOut.appendChild(pre(r.rendered));
          composerOut.appendChild(btn(t("Copy rendered", "نسخ المعروض"),
            function () { copyText(r.rendered, "Composed prompt"); }));
          if (r.saved_template) {
            composerOut.appendChild(note(t(
              "Saved as template '", "تم الحفظ كقالب «") +
              r.saved_template.title + "' v" + r.saved_template.version + ".",
              "ok"));
            loadTemplates();
          }
        }).catch(function (err) {
          composerOut.textContent = "";
          composerOut.appendChild(note(
            "Compose failed: " + err.message, "error"));
        });
      }

      /* ---------------- Profiles ---------------- */
      var pSec = sections["Profiles"];
      var profileNameIn = input("", "Claude careful");
      var profileToolIn = input("", "ChatGPT / Claude / local Qwen");
      var profileMaxIn = input("", t("e.g. 8000 (blank = no guidance)",
        "مثال 8000 (فارغ = بدون إرشاد)"));
      profileMaxIn.type = "number";
      var profilePrefixIn = textarea("", 3, t(
        "Style instructions placed before the prompt",
        "تعليمات أسلوب توضع قبل الأمر"));
      var profileSuffixIn = textarea("", 3, t(
        "Style instructions placed after the prompt",
        "تعليمات أسلوب توضع بعد الأمر"));
      var profileNotesIn = textarea("", 2, "");
      var profilesBox = box();
      var profileApplyText = textarea("", 5, t(
        "Text to wrap with the selected profile", "نص لتغليفه بالملف المختار"));
      var profileApplyOut = h("div", {});
      var profileCard = box();
      profileCard.appendChild(heading(t("Model profiles", "ملفات النماذج")));
      profileCard.appendChild(note(t(
        "A profile wraps a rendered prompt with prefix/suffix style " +
        "instructions and warns when it exceeds the length guidance. " +
        "It never sends anything anywhere.",
        "الملف يغلّف الأمر المعروض بتعليمات قبلية/بعدية وينبّه عند تجاوز إرشاد الطول. لا يرسل شيئاً لأي مكان.")));
      profileCard.appendChild(profilesBox);
      profileCard.appendChild(field(t("Name", "الاسم"), profileNameIn));
      profileCard.appendChild(field(t("Target tool", "الأداة المستهدفة"),
        profileToolIn));
      profileCard.appendChild(field(t("Max chars guidance", "إرشاد أقصى أحرف"),
        profileMaxIn));
      profileCard.appendChild(field(t("Prefix", "قبل النص"), profilePrefixIn));
      profileCard.appendChild(field(t("Suffix", "بعد النص"), profileSuffixIn));
      profileCard.appendChild(field(t("Notes", "ملاحظات"), profileNotesIn));
      profileCard.appendChild(btn(t("Save profile", "حفظ الملف"), function () {
        var payload = {
          name: profileNameIn.value.trim(),
          target_tool: profileToolIn.value.trim(),
          prefix: profilePrefixIn.value,
          suffix: profileSuffixIn.value,
          notes: profileNotesIn.value
        };
        if (profileMaxIn.value.trim()) {
          payload.max_chars = Number(profileMaxIn.value);
        } else if (state.selectedProfileId) {
          payload.max_chars = null;
        }
        if (!payload.name) {
          PTOS.toast("Profile name is required.", "error");
          return;
        }
        var req = state.selectedProfileId
          ? api.post("/api/prompt/profiles/" + state.selectedProfileId +
                     "/update", payload)
          : api.post("/api/prompt/profiles", payload);
        req.then(function (p) {
          state.selectedProfileId = p.id;
          PTOS.toast(t("Profile saved.", "تم حفظ الملف."), "ok");
          loadLab();
        }).catch(fail);
      }, true));
      profileCard.appendChild(btn(t("New", "جديد"), function () {
        state.selectedProfileId = null;
        profileNameIn.value = "";
        profileToolIn.value = "";
        profileMaxIn.value = "";
        profilePrefixIn.value = "";
        profileSuffixIn.value = "";
        profileNotesIn.value = "";
        drawProfiles();
      }));
      profileCard.appendChild(btn(t("Delete", "حذف"), function () {
        if (!state.selectedProfileId) {
          PTOS.toast("Select a profile first.", "error");
          return;
        }
        if (!window.confirm(t("Delete this profile?", "حذف هذا الملف؟"))) return;
        api.del("/api/prompt/profiles/" + state.selectedProfileId)
          .then(function () {
            state.selectedProfileId = null;
            PTOS.toast(t("Profile deleted.", "تم حذف الملف."), "ok");
            loadLab();
          }).catch(fail);
      }));
      profileCard.appendChild(heading(t("Test wrap", "اختبار التغليف"), "h4"));
      profileCard.appendChild(field(t("Text", "النص"), profileApplyText));
      profileCard.appendChild(btn(t("Apply selected profile", "طبّق الملف المختار"),
        function () {
          if (!state.selectedProfileId) {
            PTOS.toast("Select a profile first.", "error");
            return;
          }
          api.post("/api/prompt/profiles/" + state.selectedProfileId +
                   "/apply", { text: profileApplyText.value })
            .then(function (r) {
              profileApplyOut.textContent = "";
              if (r.warning) {
                profileApplyOut.appendChild(note("⚠ " + r.warning, "warn"));
              }
              profileApplyOut.appendChild(pre(r.wrapped));
              profileApplyOut.appendChild(btn(t("Copy wrapped", "نسخ المغلّف"),
                function () { copyText(r.wrapped, "Wrapped prompt"); }));
            }).catch(fail);
        }, true));
      profileCard.appendChild(profileApplyOut);
      pSec.appendChild(profileCard);

      function drawProfiles() {
        profilesBox.textContent = "";
        profilesBox.appendChild(heading(
          t("Profiles", "الملفات") + " (" + state.profiles.length + ")", "h4"));
        if (!state.profiles.length) {
          profilesBox.appendChild(note(t(
            "No profiles yet.", "لا ملفات بعد.")));
          return;
        }
        state.profiles.forEach(function (p) {
          var row = h("div", {});
          row.style.padding = "5px 0";
          row.style.borderBottom = "1px solid rgba(128,128,128,.2)";
          var link = btn(p.name, function () {
            state.selectedProfileId = p.id;
            profileNameIn.value = p.name;
            profileToolIn.value = p.target_tool;
            profileMaxIn.value = p.max_chars == null ? "" : String(p.max_chars);
            profilePrefixIn.value = p.prefix;
            profileSuffixIn.value = p.suffix;
            profileNotesIn.value = p.notes;
            drawProfiles();
          });
          if (p.id === state.selectedProfileId) link.style.fontWeight = "700";
          row.appendChild(link);
          row.appendChild(h("span", {},
            (p.target_tool ? " — " + p.target_tool : "") +
            (p.max_chars ? " · ≤" + p.max_chars + " " + t("chars", "حرف") : "")));
          profilesBox.appendChild(row);
        });
      }

      /* ---------------- Chains ---------------- */
      var chSec = sections["Chains"];
      var chainNameIn = input("", t("Chain name", "اسم السلسلة"));
      var chainDescIn = textarea("", 2, "");
      var chainsBox = box();
      var chainStepsBox = h("div", {});
      var chainSteps = [blankStep(0)];
      function blankStep(i) {
        return { name: "Step " + (i + 1), source: "raw", template_id: "",
          raw_prompt: "", mode: "manual", require_approval: false,
          output_name: "step_" + (i + 1) + "_output", mapping_text: "" };
      }
      var chainCard = box();
      chainCard.appendChild(heading(t("Prompt chains", "سلاسل الأوامر")));
      chainCard.appendChild(note(t(
        "Steps run in order. Manual steps pause so you can copy the " +
        "rendered prompt out and paste the result back; local-AI steps " +
        "run on this machine if available and pause for manual paste if " +
        "not. Use {{prev_output}} or a step's output name to pass results " +
        "forward. Run state is saved after every step, so you can close " +
        "the app and resume.",
        "تعمل الخطوات بالترتيب. الخطوات اليدوية تتوقف لتنسخ الأمر وتلصق النتيجة؛ " +
        "خطوات الذكاء المحلي تعمل على هذا الجهاز إن توفرت وتتوقف للصق اليدوي إن لم تتوفر. " +
        "استخدم {{prev_output}} أو اسم مخرج الخطوة لتمرير النتائج. تُحفظ حالة التشغيل بعد كل خطوة.")));
      chainCard.appendChild(chainsBox);
      chainCard.appendChild(field(t("Name", "الاسم"), chainNameIn));
      chainCard.appendChild(field(t("Description", "الوصف"), chainDescIn));
      chainCard.appendChild(chainStepsBox);
      chainCard.appendChild(btn(t("Add step", "إضافة خطوة"), function () {
        chainSteps.push(blankStep(chainSteps.length));
        drawChainSteps();
      }));
      chainCard.appendChild(btn(t("Save chain", "حفظ السلسلة"), function () {
        var steps = collectSteps();
        if (steps === null) return;
        var payload = { name: chainNameIn.value.trim(),
          description: chainDescIn.value, steps: steps };
        if (!payload.name) {
          PTOS.toast("Chain name is required.", "error");
          return;
        }
        var req = state.selectedChainId
          ? api.post("/api/prompt/chains/" + state.selectedChainId + "/update",
                     payload)
          : api.post("/api/prompt/chains", payload);
        req.then(function (c) {
          state.selectedChainId = c.id;
          PTOS.toast(t("Chain saved.", "تم حفظ السلسلة."), "ok");
          loadLab();
          loadRuns();
        }).catch(fail);
      }, true));
      chainCard.appendChild(btn(t("New", "جديد"), function () {
        state.selectedChainId = null;
        chainNameIn.value = "";
        chainDescIn.value = "";
        chainSteps = [blankStep(0)];
        drawChainSteps();
        drawChains();
        runsBox.textContent = "";
        runDetail.textContent = "";
      }));
      chainCard.appendChild(btn(t("Delete", "حذف"), function () {
        if (!state.selectedChainId) {
          PTOS.toast("Select a chain first.", "error");
          return;
        }
        if (!window.confirm(t(
            "Delete this chain and its runs?",
            "حذف هذه السلسلة وتشغيلاتها؟"))) return;
        api.del("/api/prompt/chains/" + state.selectedChainId).then(function () {
          state.selectedChainId = null;
          PTOS.toast(t("Chain deleted.", "تم حذف السلسلة."), "ok");
          loadLab();
        }).catch(fail);
      }));
      chSec.appendChild(chainCard);

      function drawChainSteps() {
        if (!chainStepsBox) return;
        chainStepsBox.textContent = "";
        chainStepsBox.appendChild(heading(t("Steps", "الخطوات"), "h4"));
        chainSteps.forEach(function (step, idx) {
          var card = box();
          card.appendChild(heading(
            t("Step", "خطوة") + " " + (idx + 1), "h4"));
          var nameIn = input(step.name, "");
          nameIn.oninput = function () { step.name = nameIn.value; };
          card.appendChild(field(t("Step name", "اسم الخطوة"), nameIn));
          var sourceSel = h("select", {});
          fillSelect(sourceSel, [
            { value: "raw", label: t("Raw prompt", "أمر مباشر") },
            { value: "template", label: t("Saved template", "قالب محفوظ") }
          ]);
          sourceSel.value = step.source;
          var templateSel = h("select", {});
          fillSelect(templateSel, templateOptions(null));
          if (step.template_id) templateSel.value = step.template_id;
          step.template_id = templateSel.value;
          var rawIn = textarea(step.raw_prompt, 4,
            "Summarize {{prev_output}} …");
          rawIn.oninput = function () { step.raw_prompt = rawIn.value; };
          var templateField = field(t("Template", "القالب"), templateSel);
          var rawField = field(t("Raw prompt", "الأمر المباشر"), rawIn);
          function syncSource() {
            step.source = sourceSel.value;
            templateField.style.display =
              step.source === "template" ? "" : "none";
            rawField.style.display = step.source === "raw" ? "" : "none";
          }
          sourceSel.onchange = syncSource;
          templateSel.onchange = function () {
            step.template_id = templateSel.value;
          };
          card.appendChild(field(t("Source", "المصدر"), sourceSel));
          card.appendChild(templateField);
          card.appendChild(rawField);
          syncSource();
          var modeSel = h("select", {});
          fillSelect(modeSel, [
            { value: "manual", label: t(
              "Manual / external (pause & paste)",
              "يدوي / خارجي (توقف ولصق)") },
            { value: "local_ai", label: t(
              "Local AI if available", "الذكاء المحلي إن توفر") }
          ]);
          modeSel.value = step.mode;
          modeSel.onchange = function () { step.mode = modeSel.value; };
          card.appendChild(field(t("Execution mode", "وضع التنفيذ"), modeSel));
          var approvalField = checkField(t(
            "Human approval gate after this step",
            "بوابة موافقة بشرية بعد هذه الخطوة"), step.require_approval);
          approvalField.checkbox.onchange = function () {
            step.require_approval = approvalField.checkbox.checked;
          };
          card.appendChild(approvalField);
          var outputIn = input(step.output_name, "draft");
          outputIn.oninput = function () { step.output_name = outputIn.value; };
          card.appendChild(field(t("Output name (variable)",
            "اسم المخرج (متغير)"), outputIn));
          var mappingIn = input(step.mapping_text,
            '{"text": "prev_output"}');
          mappingIn.oninput = function () {
            step.mapping_text = mappingIn.value;
          };
          card.appendChild(field(t(
            "Input mapping JSON (optional)",
            "ربط المدخلات JSON (اختياري)"), mappingIn));
          if (chainSteps.length > 1) {
            card.appendChild(btn(t("Remove step", "إزالة الخطوة"), function () {
              chainSteps.splice(idx, 1);
              drawChainSteps();
            }));
          }
          chainStepsBox.appendChild(card);
        });
      }
      function collectSteps() {
        var out = [];
        for (var i = 0; i < chainSteps.length; i++) {
          var step = chainSteps[i];
          var mapping = parseJsonObj(step.mapping_text,
            "Step " + (i + 1) + " input mapping");
          if (mapping === null) return null;
          var item = {
            name: step.name || ("Step " + (i + 1)),
            mode: step.mode,
            require_approval: !!step.require_approval,
            output_name: step.output_name.trim() ||
              ("step_" + (i + 1) + "_output"),
            input_mapping: mapping
          };
          if (step.source === "template") {
            if (!step.template_id) {
              PTOS.toast("Step " + (i + 1) + ": select a template.", "error");
              return null;
            }
            item.template_id = step.template_id;
          } else {
            item.raw_prompt = step.raw_prompt;
          }
          out.push(item);
        }
        return out;
      }
      function drawChains() {
        chainsBox.textContent = "";
        chainsBox.appendChild(heading(
          t("Chains", "السلاسل") + " (" + state.chains.length + ")", "h4"));
        if (!state.chains.length) {
          chainsBox.appendChild(note(t("No chains yet.", "لا سلاسل بعد.")));
          return;
        }
        state.chains.forEach(function (c) {
          var row = h("div", {});
          row.style.padding = "5px 0";
          row.style.borderBottom = "1px solid rgba(128,128,128,.2)";
          var link = btn(c.name, function () {
            state.selectedChainId = c.id;
            chainNameIn.value = c.name;
            chainDescIn.value = c.description;
            chainSteps = c.steps.map(function (s, i) {
              return {
                name: s.name,
                source: s.template_id ? "template" : "raw",
                template_id: s.template_id || "",
                raw_prompt: s.raw_prompt || "",
                mode: s.mode,
                require_approval: s.require_approval,
                output_name: s.output_name,
                mapping_text: Object.keys(s.input_mapping || {}).length
                  ? JSON.stringify(s.input_mapping) : ""
              };
            });
            if (!chainSteps.length) chainSteps = [blankStep(0)];
            drawChainSteps();
            drawChains();
            loadRuns();
          });
          if (c.id === state.selectedChainId) link.style.fontWeight = "700";
          row.appendChild(link);
          row.appendChild(h("span", {},
            " · " + c.steps.length + " " + t("steps", "خطوات")));
          chainsBox.appendChild(row);
        });
      }

      var runInputs = textarea("", 3, '{"topic": "ECG"}');
      var runsBox = box();
      var runDetail = h("div", {});
      var runCard = box();
      runCard.appendChild(heading(t("Run selected chain", "تشغيل السلسلة المختارة")));
      runCard.appendChild(field(t("Run inputs JSON", "مدخلات التشغيل JSON"),
        runInputs));
      runCard.appendChild(btn(t("Start run", "بدء التشغيل"), function () {
        if (!state.selectedChainId) {
          PTOS.toast("Save or select a chain first.", "error");
          return;
        }
        var inputs = parseJsonObj(runInputs.value, "Run inputs");
        if (inputs === null) return;
        api.post("/api/prompt/chains/" + state.selectedChainId + "/runs",
                 { inputs: inputs }).then(function (run) {
          PTOS.toast(t("Run started: ", "بدأ التشغيل: ") + run.status, "ok");
          drawRun(run);
          loadRuns();
        }).catch(fail);
      }, true));
      runCard.appendChild(runsBox);
      runCard.appendChild(runDetail);
      chSec.appendChild(runCard);

      function loadRuns() {
        if (!state.selectedChainId) return;
        api.get("/api/prompt/chains/" + state.selectedChainId + "/runs")
          .then(function (data) {
            runsBox.textContent = "";
            runsBox.appendChild(heading(
              t("Runs", "التشغيلات") + " (" + data.count + ")", "h4"));
            if (!data.runs.length) {
              runsBox.appendChild(note(t("No runs yet.", "لا تشغيلات بعد.")));
              return;
            }
            data.runs.forEach(function (run) {
              var row = h("div", {});
              row.style.padding = "5px 0";
              row.appendChild(btn(
                run.status + " · " + (run.updated_at || ""), function () {
                  api.get("/api/prompt/runs/" + run.id)
                    .then(drawRun).catch(fail);
                }));
              row.appendChild(h("span", {},
                " " + t("step", "خطوة") + " " +
                Math.min(run.current_step + 1, run.steps.length) + "/" +
                run.steps.length));
              runsBox.appendChild(row);
            });
          }).catch(fail);
      }
      function runAction(run, action, payload) {
        api.post("/api/prompt/runs/" + run.id + "/" + action, payload || {})
          .then(function (updated) {
            PTOS.toast(t("Run: ", "التشغيل: ") + updated.status, "ok");
            drawRun(updated);
            loadRuns();
          }).catch(fail);
      }
      function drawRun(run) {
        state.currentRun = run;
        runDetail.textContent = "";
        var card = box();
        card.appendChild(heading(
          run.chain_name + " — " + run.status, "h4"));
        if (run.error) card.appendChild(note("⚠ " + run.error, "error"));
        run.steps.forEach(function (step, idx) {
          var sec = box();
          sec.appendChild(heading(
            (idx + 1) + ". " + step.name + " [" + step.mode + "] — " +
            step.status, "h4"));
          if (step.note) sec.appendChild(note(step.note,
            step.status === "awaiting_input" ? "warn" : ""));
          if (step.rendered_prompt) {
            sec.appendChild(heading(t("Rendered prompt", "الأمر المعروض"), "h4"));
            sec.appendChild(pre(step.rendered_prompt));
            sec.appendChild(btn(t("Copy prompt", "نسخ الأمر"), function () {
              copyText(step.rendered_prompt, "Step prompt");
            }));
          }
          if (step.output) {
            sec.appendChild(heading(
              t("Output", "المخرج") + " {{" + step.output_name + "}}", "h4"));
            sec.appendChild(pre(step.output));
          }
          card.appendChild(sec);
        });
        if (run.status === "done" && run.final_output) {
          card.appendChild(note(t("Chain finished.", "انتهت السلسلة."), "ok"));
          card.appendChild(btn(t("Copy final output", "نسخ المخرج النهائي"),
            function () { copyText(run.final_output, "Final output"); }, true));
        }
        var current = run.steps[run.current_step];
        if (run.status === "awaiting_input" && current) {
          var pasteIn = textarea("", 7, t(
            "Paste the external tool's result for this step",
            "الصق نتيجة الأداة الخارجية لهذه الخطوة"));
          card.appendChild(field(t("Step result", "نتيجة الخطوة"), pasteIn));
          card.appendChild(btn(t("Submit result", "إرسال النتيجة"), function () {
            if (!pasteIn.value.trim()) {
              PTOS.toast("Paste a result first.", "error");
              return;
            }
            runAction(run, "submit", { output: pasteIn.value });
          }, true));
          if (current.mode === "local_ai") {
            card.appendChild(btn(t("Retry local AI", "إعادة محاولة الذكاء المحلي"),
              function () { runAction(run, "retry-local", {}); }));
          }
        }
        if (run.status === "awaiting_approval" && current) {
          var editIn = textarea(current.output || "", 7, "");
          var reasonIn = input("", t("Rejection reason (optional)",
            "سبب الرفض (اختياري)"));
          card.appendChild(note(t(
            "Human approval gate: review (and optionally edit) the output " +
            "before the next step uses it.",
            "بوابة موافقة بشرية: راجع المخرج (وعدّله اختيارياً) قبل أن تستخدمه الخطوة التالية."),
            "warn"));
          card.appendChild(field(t("Output to approve", "المخرج للموافقة"),
            editIn));
          card.appendChild(btn(t("Approve & continue", "موافقة ومتابعة"),
            function () {
              runAction(run, "approve", { output: editIn.value });
            }, true));
          card.appendChild(field(t("Reason", "السبب"), reasonIn));
          card.appendChild(btn(t("Reject & redo step", "رفض وإعادة الخطوة"),
            function () {
              runAction(run, "reject", { reason: reasonIn.value });
            }));
        }
        if (run.status === "pending" || run.status === "failed") {
          card.appendChild(btn(t("Resume", "استئناف"), function () {
            runAction(run, "resume", {});
          }, true));
        }
        if (run.status !== "done" && run.status !== "cancelled") {
          card.appendChild(btn(t("Cancel run", "إلغاء التشغيل"), function () {
            if (!window.confirm(t("Cancel this run?", "إلغاء هذا التشغيل؟"))) return;
            runAction(run, "cancel", {});
          }));
        }
        runDetail.appendChild(card);
      }
      drawChainSteps();

      /* ---------------- Experiments ---------------- */
      var exSec = sections["Experiments"];
      var expTemplateSel = h("select", {});
      var expVersionIn = input("", t("blank = latest version",
        "فارغ = أحدث إصدار"));
      expVersionIn.type = "number";
      var expProfileSel = h("select", {});
      var expModelLabelIn = input("", "ChatGPT / Claude / local Qwen");
      var expVars = textarea("", 3, '{"topic": "ECG"}');
      var expOutput = textarea("", 7, t(
        "Paste the model's output", "الصق مخرج النموذج"));
      var expRatingSel = h("select", {});
      fillSelect(expRatingSel, [
        { value: "", label: t("(no rating)", "(بدون تقييم)") },
        { value: "1", label: "1" }, { value: "2", label: "2" },
        { value: "3", label: "3" }, { value: "4", label: "4" },
        { value: "5", label: "5" }
      ]);
      var expNotesIn = textarea("", 2, "");
      var expFilterTemplateSel = h("select", {});
      var expFilterRatingSel = h("select", {});
      fillSelect(expFilterRatingSel, [
        { value: "", label: t("(any rating)", "(أي تقييم)") },
        { value: "3", label: "≥3" }, { value: "4", label: "≥4" },
        { value: "5", label: "5" }
      ]);
      var experimentsBox = box();
      var expCompareASel = h("select", {});
      var expCompareBSel = h("select", {});
      var expCompareOut = h("div", {});
      var expCard = box();
      expCard.appendChild(heading(t("Experiment tracking", "تتبع التجارب")));
      expCard.appendChild(note(t(
        "Log what a template version + model actually produced, rate it, " +
        "and compare two outputs side by side (diff). Nothing is sent " +
        "anywhere; you paste outputs yourself.",
        "سجّل ما أنتجه إصدار قالب + نموذج فعلاً، قيّمه، وقارن مخرجين جنباً إلى جنب (فرق). " +
        "لا يُرسل شيء لأي مكان؛ تلصق المخرجات بنفسك.")));
      expCard.appendChild(field(t("Template", "القالب"), expTemplateSel));
      expCard.appendChild(field(t("Template version", "إصدار القالب"),
        expVersionIn));
      expCard.appendChild(field(t("Model profile", "ملف النموذج"),
        expProfileSel));
      expCard.appendChild(field(t("Model label", "اسم النموذج"),
        expModelLabelIn));
      expCard.appendChild(field(t("Input variables JSON", "متغيرات الإدخال JSON"),
        expVars));
      expCard.appendChild(field(t("Output", "المخرج"), expOutput));
      expCard.appendChild(field(t("Rating 1–5", "التقييم 1–5"), expRatingSel));
      expCard.appendChild(field(t("Notes", "ملاحظات"), expNotesIn));
      expCard.appendChild(btn(t("Log experiment", "تسجيل التجربة"), function () {
        if (!expOutput.value.trim()) {
          PTOS.toast("Paste the model output first.", "error");
          return;
        }
        var vars = parseJsonObj(expVars.value, "Input variables");
        if (vars === null) return;
        var payload = {
          output: expOutput.value,
          input_variables: vars,
          model_label: expModelLabelIn.value.trim(),
          notes: expNotesIn.value
        };
        if (expTemplateSel.value) payload.template_id = expTemplateSel.value;
        if (expVersionIn.value.trim()) {
          payload.version = Number(expVersionIn.value);
        }
        if (expProfileSel.value) {
          payload.model_profile_id = expProfileSel.value;
        }
        if (expRatingSel.value) payload.rating = Number(expRatingSel.value);
        api.post("/api/prompt/experiments", payload).then(function () {
          PTOS.toast(t("Experiment logged.", "تم تسجيل التجربة."), "ok");
          expOutput.value = "";
          loadLab();
        }).catch(fail);
      }, true));
      exSec.appendChild(expCard);

      var expListCard = box();
      expListCard.appendChild(heading(t("Logged experiments", "التجارب المسجلة")));
      expListCard.appendChild(field(t("Filter by template", "تصفية حسب القالب"),
        expFilterTemplateSel));
      expListCard.appendChild(field(t("Minimum rating", "أدنى تقييم"),
        expFilterRatingSel));
      expListCard.appendChild(btn(t("Apply filter", "تطبيق التصفية"),
        function () { loadExperimentsFiltered(); }));
      expListCard.appendChild(experimentsBox);
      expListCard.appendChild(heading(t("Compare outputs", "مقارنة المخرجات"),
        "h4"));
      expListCard.appendChild(field(t("Experiment A", "تجربة أ"),
        expCompareASel));
      expListCard.appendChild(field(t("Experiment B", "تجربة ب"),
        expCompareBSel));
      expListCard.appendChild(btn(t("Compare", "قارن"), function () {
        if (!expCompareASel.value || !expCompareBSel.value ||
            expCompareASel.value === expCompareBSel.value) {
          PTOS.toast("Pick two different experiments.", "error");
          return;
        }
        api.post("/api/prompt/experiments/compare", {
          a_id: expCompareASel.value, b_id: expCompareBSel.value
        }).then(function (r) {
          expCompareOut.textContent = "";
          expCompareOut.appendChild(note(
            "+" + r.added_lines + " / −" + r.removed_lines + " " +
            t("lines", "سطر") +
            (r.rating_delta != null
              ? " · " + t("rating delta", "فرق التقييم") + " " +
                (r.rating_delta > 0 ? "+" : "") + r.rating_delta
              : "") +
            (r.same_template ? " · " + t("same template", "نفس القالب") : "") +
            (r.same_version ? " · " + t("same version", "نفس الإصدار") : "")));
          var cols = h("div", {});
          cols.style.display = "grid";
          cols.style.gridTemplateColumns = "1fr 1fr";
          cols.style.gap = "12px";
          var left = h("div", {}), right = h("div", {});
          left.appendChild(heading("A — " + (r.a.model_label || "?") +
            (r.a.rating ? " ★" + r.a.rating : ""), "h4"));
          left.appendChild(pre(r.a.output));
          right.appendChild(heading("B — " + (r.b.model_label || "?") +
            (r.b.rating ? " ★" + r.b.rating : ""), "h4"));
          right.appendChild(pre(r.b.output));
          cols.appendChild(left);
          cols.appendChild(right);
          expCompareOut.appendChild(cols);
          expCompareOut.appendChild(heading(t("Diff", "الفرق"), "h4"));
          expCompareOut.appendChild(diffView(r.diff));
        }).catch(fail);
      }, true));
      expListCard.appendChild(expCompareOut);
      exSec.appendChild(expListCard);

      function experimentLabel(e) {
        return (e.template_title || t("(no template)", "(بدون قالب)")) +
          (e.version ? " v" + e.version : "") + " · " +
          (e.model_label || "?") +
          (e.rating ? " ★" + e.rating : "") + " · " +
          (e.created_at || "");
      }
      function drawExperiments() {
        var opts = state.experiments.map(function (e) {
          return { value: e.id, label: experimentLabel(e) };
        });
        fillSelect(expCompareASel, opts);
        fillSelect(expCompareBSel, opts);
        if (opts.length > 1) expCompareBSel.value = opts[1].value;
        experimentsBox.textContent = "";
        experimentsBox.appendChild(heading(
          t("Experiments", "التجارب") + " (" + state.experiments.length + ")",
          "h4"));
        if (!state.experiments.length) {
          experimentsBox.appendChild(note(t(
            "No experiments logged yet.", "لا تجارب مسجلة بعد.")));
          return;
        }
        state.experiments.forEach(function (e) {
          var row = h("div", {});
          row.style.padding = "6px 0";
          row.style.borderBottom = "1px solid rgba(128,128,128,.2)";
          row.appendChild(h("strong", {}, experimentLabel(e)));
          if (e.notes) row.appendChild(h("div", {}, e.notes));
          row.appendChild(pre(e.output));
          row.appendChild(btn(t("Delete", "حذف"), function () {
            if (!window.confirm(t("Delete this experiment?",
              "حذف هذه التجربة؟"))) return;
            api.del("/api/prompt/experiments/" + e.id).then(function () {
              PTOS.toast(t("Experiment deleted.", "تم حذف التجربة."), "ok");
              loadLab();
            }).catch(fail);
          }));
          experimentsBox.appendChild(row);
        });
      }
      function loadExperimentsFiltered() {
        var params = [];
        if (expFilterTemplateSel.value) {
          params.push("template_id=" +
            encodeURIComponent(expFilterTemplateSel.value));
        }
        if (expFilterRatingSel.value) {
          params.push("min_rating=" +
            encodeURIComponent(expFilterRatingSel.value));
        }
        api.get("/api/prompt/experiments" +
                (params.length ? "?" + params.join("&") : ""))
          .then(function (data) {
            state.experiments = data.experiments;
            drawExperiments();
          }).catch(fail);
      }

      loadLab();

      /* ---------------- Optimizer ---------------- */
      var oSec = sections["Optimizer"];
      var optIn = textarea("", 10, "Paste a messy prompt to clean up deterministically…");
      var optOut = h("div", {});
      var optBox = box();
      optBox.appendChild(heading("Deterministic optimizer"));
      optBox.appendChild(note(
        "Collapses blank lines and extra spacing and trims trailing whitespace. " +
        "URLs, quoted strings and code spans are preserved byte-identical. " +
        "No model is involved."));
      optBox.appendChild(field("Prompt text", optIn));
      optBox.appendChild(btn("Optimize", function () { doOptimize(); }, true));
      optBox.appendChild(optOut);
      oSec.appendChild(optBox);

      function doOptimize() {
        if (!optIn.value) { PTOS.toast("Paste some text first.", "error"); return; }
        optOut.textContent = "";
        optOut.appendChild(note("Optimizing…"));
        api.post("/api/prompts/optimize", { text: optIn.value }).then(function (r) {
          optOut.textContent = "";
          if (!r.changed) {
            optOut.appendChild(note("Already clean — no changes needed.", "ok"));
          } else {
            var list = h("ul", {});
            r.changes.forEach(function (c) {
              list.appendChild(h("li", {}, c.description + " (×" + c.count + ")"));
            });
            optOut.appendChild(heading("Changes", "h4"));
            optOut.appendChild(list);
          }
          optOut.appendChild(note(
            "Preserved byte-identical: " + r.preserved.urls.length + " URL(s), " +
            r.preserved.quoted_spans + " quoted span(s)."));
          var cols = h("div", {});
          cols.style.display = "grid";
          cols.style.gridTemplateColumns = "1fr 1fr";
          cols.style.gap = "12px";
          var left = h("div", {}), right = h("div", {});
          left.appendChild(heading("Before", "h4"));
          left.appendChild(pre(r.before));
          right.appendChild(heading("After", "h4"));
          right.appendChild(pre(r.after));
          cols.appendChild(left);
          cols.appendChild(right);
          optOut.appendChild(cols);

          var diff = lineDiff(r.before, r.after);
          if (diff && r.changed) {
            optOut.appendChild(heading("Line diff", "h4"));
            var diffBox = pre("");
            diffBox.textContent = "";
            diff.forEach(function (pair) {
              var line = h("div", {}, (pair[0] === " " ? "  " : pair[0] + " ") + pair[1]);
              if (pair[0] === "-") line.style.background = "rgba(220,60,60,.16)";
              if (pair[0] === "+") line.style.background = "rgba(60,180,90,.16)";
              diffBox.appendChild(line);
            });
            optOut.appendChild(diffBox);
          }
          optOut.appendChild(btn("Copy optimized", function () {
            copyText(r.after, "Optimized prompt");
          }));
          optOut.appendChild(btn("Use as template body", function () {
            bodyIn.value = r.after;
            buildVarInputs();
            sections["Templates"].style.display = "";
            sections["Optimizer"].style.display = "none";
            PTOS.toast("Optimized text placed in the template editor.", "ok");
          }));
        }).catch(function (err) {
          optOut.textContent = "";
          optOut.appendChild(note("Optimizer failed: " + err.message, "error"));
        });
      }

      /* ---------------- External-AI bridge ---------------- */
      var bSec = sections["External-AI Bridge"];
      var bTitle = input("", "Session title");
      var bInstruction = textarea("Explain the source text clearly and accurately.", 3);
      var bSource = textarea("", 8, "Paste the source text. The external AI must use ONLY this.");
      var prepareBox = box();
      prepareBox.appendChild(heading("1 · Prepare (copy out)"));
      prepareBox.appendChild(note(
        "The composed prompt embeds mandatory source-only rules. Paste it into " +
        "the external AI, then import its reply below. Nothing imported is " +
        "trusted until you approve it.", "warn"));
      prepareBox.appendChild(field("Title", bTitle));
      prepareBox.appendChild(field("Instruction", bInstruction));
      prepareBox.appendChild(field("Source text", bSource));
      prepareBox.appendChild(btn("Prepare session", function () { prepare(); }, true));
      bSec.appendChild(prepareBox);

      var sessionList = box();
      var detail = box();
      var artifactsBox = box();
      bSec.appendChild(sessionList);
      bSec.appendChild(detail);
      bSec.appendChild(artifactsBox);

      function prepare() {
        if (!bSource.value.trim()) { PTOS.toast("Source text is required.", "error"); return; }
        api.post("/api/bridge/sessions", {
          title: bTitle.value.trim() || "Untitled bridge session",
          instruction: bInstruction.value,
          source_text: bSource.value
        }).then(function (s) {
          PTOS.toast("Session prepared — copy the composed prompt out.", "ok");
          state.sessionId = s.id;
          loadSessions();
          drawDetail(s);
        }).catch(fail);
      }
      function loadSessions() {
        sessionList.textContent = "";
        sessionList.appendChild(note("Loading sessions…"));
        api.get("/api/bridge/sessions").then(function (data) {
          state.sessions = data.sessions;
          sessionList.textContent = "";
          sessionList.appendChild(heading("Sessions (" + data.count + ")"));
          if (!data.sessions.length) {
            sessionList.appendChild(note("No bridge sessions yet."));
            return;
          }
          data.sessions.forEach(function (s) {
            var row = h("div", {});
            row.style.padding = "5px 0";
            row.appendChild(btn(s.title, function () { openSession(s.id); }));
            row.appendChild(h("span", {}, "status: " + s.status));
            sessionList.appendChild(row);
          });
        }).catch(function (err) {
          sessionList.textContent = "";
          sessionList.appendChild(note("Could not load sessions: " + err.message, "error"));
        });
        loadArtifacts();
      }
      function loadArtifacts() {
        api.get("/api/bridge/artifacts").then(function (data) {
          artifactsBox.textContent = "";
          artifactsBox.appendChild(heading("Approved artifacts (" + data.count + ")"));
          if (!data.artifacts.length) {
            artifactsBox.appendChild(note(
              "None yet. An artifact appears here only after you explicitly " +
              "approve an imported reply."));
            return;
          }
          data.artifacts.forEach(function (a) {
            var item = box();
            item.appendChild(heading(a.title, "h4"));
            item.appendChild(note("Approved " + (a.approved_at || ""), "ok"));
            item.appendChild(pre(a.reply_text || ""));
            item.appendChild(btn("Copy artifact", function () {
              copyText(a.reply_text || "", "Artifact");
            }));
            artifactsBox.appendChild(item);
          });
        }).catch(function (err) {
          artifactsBox.textContent = "";
          artifactsBox.appendChild(note("Could not load artifacts: " + err.message, "error"));
        });
      }
      function openSession(id) {
        state.sessionId = id;
        detail.textContent = "";
        detail.appendChild(note("Loading session…"));
        api.get("/api/bridge/sessions/" + id).then(drawDetail).catch(function (err) {
          detail.textContent = "";
          detail.appendChild(note("Could not load session: " + err.message, "error"));
        });
      }
      function drawDetail(s) {
        detail.textContent = "";
        detail.appendChild(heading("2 · Copy out, import, validate, approve"));
        detail.appendChild(note(
          s.title + " — status: " + s.status +
          (s.status === "approved" ? " (locked artifact)" : "")));
        detail.appendChild(heading("Composed prompt (copy to external AI)", "h4"));
        detail.appendChild(pre(s.composed_prompt));
        detail.appendChild(btn("Copy composed prompt", function () {
          copyText(s.composed_prompt, "Composed prompt");
        }, true));

        if (s.status !== "approved") {
          var replyIn = textarea(s.reply_text || "", 8,
            "Paste the external AI reply here (plain text or JSON). " +
            "An allow_outside flag in pasted JSON is ignored.");
          detail.appendChild(field("Imported reply", replyIn));
          detail.appendChild(btn("Import & validate", function () {
            var text = replyIn.value.trim();
            if (!text) { PTOS.toast("Paste a reply first.", "error"); return; }
            var payload = text.charAt(0) === "{"
              ? { reply_json: text } : { reply_text: text };
            api.post("/api/bridge/sessions/" + s.id + "/import", payload)
              .then(function (updated) {
                PTOS.toast("Reply imported and validated. Review warnings " +
                  "before approving.", "ok");
                loadSessions();
                drawDetail(updated);
              }).catch(fail);
          }, true));
        }

        if (s.validation) {
          var v = s.validation;
          detail.appendChild(heading("Validation (source-only)", "h4"));
          if (v.warnings && v.warnings.length) {
            v.warnings.forEach(function (w) {
              detail.appendChild(note("⚠ " + w, "warn"));
            });
          } else {
            detail.appendChild(note("No validation warnings.", "ok"));
          }
          if (v.lexical_overlap) {
            detail.appendChild(note(
              "Lexical overlap: " + Math.round(v.lexical_overlap.score * 100) +
              "% of reply content words appear in the source (" +
              v.lexical_overlap.matched_words + "/" +
              v.lexical_overlap.reply_words + ")."));
          }
          detail.appendChild(note(
            "Imported replies are untrusted until you approve them. " +
            "Approval is an explicit human decision."));
        }
        if (s.reply_text && s.status !== "prepared") {
          detail.appendChild(heading("Reply", "h4"));
          detail.appendChild(pre(s.reply_text));
        }
        if (s.status === "imported") {
          var warnCount = s.validation && s.validation.warnings
            ? s.validation.warnings.length : 0;
          detail.appendChild(btn("Approve as artifact", function () {
            var msg = warnCount
              ? "This reply has " + warnCount + " validation warning(s). " +
                "Approve it as a trusted artifact anyway?"
              : "Approve this reply as a trusted artifact?";
            if (!window.confirm(msg)) return;
            api.post("/api/bridge/sessions/" + s.id + "/approve", {})
              .then(function (updated) {
                PTOS.toast("Approved. It is now a listed artifact.", "ok");
                loadSessions();
                drawDetail(updated);
              }).catch(fail);
          }, true));
          detail.appendChild(btn("Reject", function () {
            api.post("/api/bridge/sessions/" + s.id + "/reject", {})
              .then(function (updated) {
                PTOS.toast("Reply rejected.", "ok");
                loadSessions();
                drawDetail(updated);
              }).catch(fail);
          }));
        }
      }
      detail.appendChild(note("Prepare a session above, or pick an existing one."));
      loadSessions();
    }
  });
})();
