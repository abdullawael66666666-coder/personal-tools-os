/* Prompt Studio screen: templates, optimizer, external-AI bridge.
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
      var state = { templates: [], selectedId: null, sessions: [], sessionId: null };

      el.appendChild(heading("Prompt Studio", "h2"));
      el.appendChild(note(
        "Templates with {{variables}}, a deterministic optimizer that never " +
        "rewrites URLs or quoted text, and a source-only bridge to external AI " +
        "with a human approve gate."));

      var tabBar = h("div", {});
      var sections = {};
      ["Templates", "Optimizer", "External-AI Bridge"].forEach(function (name) {
        var sec = h("div", {});
        sections[name] = sec;
        var b = btn(name, function () {
          Object.keys(sections).forEach(function (k) {
            sections[k].style.display = k === name ? "" : "none";
          });
        });
        tabBar.appendChild(b);
      });
      el.appendChild(tabBar);
      Object.keys(sections).forEach(function (k) { el.appendChild(sections[k]); });
      sections["Optimizer"].style.display = "none";
      sections["External-AI Bridge"].style.display = "none";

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
      var varBox = box();
      var renderOut = h("div", {});
      var formBox = box();
      formBox.appendChild(heading("Template"));
      formBox.appendChild(field("Title", titleIn));
      formBox.appendChild(field("Body", bodyIn));
      formBox.appendChild(field("Tags", tagsIn));
      var saveBtn = btn("Save template", function () { saveTemplate(); }, true);
      var newBtn = btn("New", function () { selectTemplate(null); });
      var delBtn = btn("Delete", function () { deleteTemplate(); });
      formBox.appendChild(saveBtn);
      formBox.appendChild(newBtn);
      formBox.appendChild(delBtn);

      var renderBox = box();
      renderBox.appendChild(heading("Render"));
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
            .filter(Boolean)
        };
        if (!payload.title || !payload.body.trim()) {
          PTOS.toast("Title and body are required.", "error");
          return;
        }
        var req = state.selectedId
          ? api.post("/api/prompts/" + state.selectedId + "/update", payload)
          : api.post("/api/prompts", payload);
        req.then(function (t) {
          PTOS.toast("Template saved.", "ok");
          state.selectedId = t.id;
          loadTemplates();
          buildVarInputs();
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
        var req = state.selectedId
          ? api.post("/api/prompts/" + state.selectedId + "/render", { variables: variables })
          : api.post("/api/prompts/render", { body: bodyIn.value, variables: variables });
        req.then(function (r) {
          renderOut.textContent = "";
          if (!r.complete) {
            renderOut.appendChild(note(
              "Missing variables (left as placeholders, never blanked): " +
              r.missing_variables.join(", "), "warn"));
          } else {
            renderOut.appendChild(note("All variables filled.", "ok"));
          }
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
