// Automation screen: workflow CRUD, run/approve/reject, history, export,
// and import. Imported workflows land disabled + needs-review with all
// variable/secret values stripped; a human must approve the import before
// the normal enable path can turn one on. Name collisions get an
// " (imported)" suffix. Actions are allowlisted server-side; there is no
// shell action to offer here. All rendering via PTOS.h / textContent.
(function () {
  const h = PTOS.h;
  const STR = {
    en: {
      importTitle: "Import workflow",
      importHelp: "Paste an exported workflow JSON, or choose the exported " +
        "file (read locally in your browser, nothing is uploaded anywhere " +
        "else). The import lands disabled and marked needs-review: variable " +
        "and secret values are never imported (blanked for re-entry), and " +
        "it cannot run or be enabled until you approve the import. If the " +
        "name already exists, the import is renamed with an \" (imported)\" " +
        "suffix — nothing is overwritten.",
      importPaste: "Exported workflow JSON",
      importFile: "…or choose an exported .json file",
      importBtn: "Import (disabled, needs review)",
      importEmpty: "Paste exported workflow JSON or choose a file first.",
      importTooBig: "That file/text is over the 256 KB import cap.",
      fileLoaded: "File loaded into the box above — review it, then Import.",
      fileFailed: "Could not read that file: ",
      importProblems: "Import rejected — nothing was imported:",
      importOk: "Imported as needs-review (disabled).",
      stripped: "value(s) stripped/blanked",
      renamed: "Renamed on collision to",
      reentry: "Re-enter before use:",
      warnings: "Warnings:",
      needsReview: "needs review",
      disabledApproved: "approved import (still disabled)",
      approveImport: "Approve import",
      approveConfirm: "Approve this imported workflow? It stays disabled; " +
        "you enable it explicitly afterwards.",
      approveOk: "Import approved — still disabled until you enable it.",
      enable: "Enable",
      disable: "Disable",
      enabledOk: "Workflow enabled.",
      disabledOk: "Workflow disabled.",
      reviewHint: " (needs review — approve the import before enabling)",
    },
    ar: {
      importTitle: "استيراد سير عمل",
      importHelp: "الصق JSON لسير عمل مُصدَّر، أو اختر الملف المُصدَّر " +
        "(يُقرأ محليًا في متصفحك ولا يُرفع إلى أي مكان آخر). يصل الاستيراد " +
        "معطَّلًا وموسومًا «يحتاج مراجعة»: قيم المتغيرات والأسرار لا " +
        "تُستورَد أبدًا (تُفرَّغ لإعادة إدخالها)، ولا يمكن تشغيله أو تفعيله " +
        "قبل اعتمادك للاستيراد. إذا كان الاسم موجودًا يُعاد تسمية " +
        "المستورَد بلاحقة « (imported)» — لا يُستبدَل أي شيء.",
      importPaste: "JSON سير العمل المُصدَّر",
      importFile: "…أو اختر ملف .json مُصدَّرًا",
      importBtn: "استيراد (معطَّل، يحتاج مراجعة)",
      importEmpty: "الصق JSON سير العمل المُصدَّر أو اختر ملفًا أولًا.",
      importTooBig: "هذا الملف/النص يتجاوز حد الاستيراد 256 كيلوبايت.",
      fileLoaded: "حُمِّل الملف في المربع أعلاه — راجعه ثم اضغط استيراد.",
      fileFailed: "تعذَّرت قراءة الملف: ",
      importProblems: "رُفض الاستيراد — لم يُستورَد أي شيء:",
      importOk: "استُورِد كـ«يحتاج مراجعة» (معطَّل).",
      stripped: "قيمة حُذفت/فُرِّغت",
      renamed: "أُعيدت تسميته عند التعارض إلى",
      reentry: "أعد الإدخال قبل الاستخدام:",
      warnings: "تحذيرات:",
      needsReview: "يحتاج مراجعة",
      disabledApproved: "استيراد معتمَد (ما زال معطَّلًا)",
      approveImport: "اعتماد الاستيراد",
      approveConfirm: "اعتماد سير العمل المستورَد هذا؟ سيبقى معطَّلًا؛ " +
        "وتفعّله صراحةً بعد ذلك.",
      approveOk: "اعتُمد الاستيراد — ما زال معطَّلًا حتى تفعّله.",
      enable: "تفعيل",
      disable: "تعطيل",
      enabledOk: "فُعِّل سير العمل.",
      disabledOk: "عُطِّل سير العمل.",
      reviewHint: " (يحتاج مراجعة — اعتمد الاستيراد قبل التفعيل)",
    },
  };
  const STEP_TEMPLATE = JSON.stringify([
    { action: "log_message", params: { message: "Hello {{name}}" } },
    { action: "set_variable", params: { key: "last_run", value: "done" } },
  ], null, 2);

  function field(labelText, input) {
    return h("label", { style: "display:block;margin:8px 0" },
      h("span", { style: "display:block;font-size:13px;opacity:.8" }, labelText), input);
  }
  function textInput(value) {
    const el = h("input", { type: "text", style: "width:100%;padding:6px" });
    el.value = value || "";
    return el;
  }
  function checkInput(labelText, checked) {
    const box = h("input", { type: "checkbox" });
    box.checked = !!checked;
    return { wrap: h("label", { style: "display:flex;gap:6px;align-items:center;margin:8px 0" },
      box, h("span", null, labelText)), box };
  }
  function btn(label, onClick, danger) {
    const el = h("button", { type: "button",
      style: "padding:6px 12px;margin:2px;cursor:pointer" +
        (danger ? ";color:#c0392b" : "") }, label);
    el.addEventListener("click", onClick);
    return el;
  }
  function badge(text) {
    return h("span", { style: "border:1px solid currentColor;border-radius:10px;" +
      "padding:1px 8px;font-size:12px;margin-inline-start:6px" }, text);
  }

  PTOS.registerScreen({
    id: "automation",
    title: "Automation",
    titleAr: "الأتمتة",
    group: "system",
    render(el, api) {
      const s = STR[(api.lang && api.lang()) || "en"] || STR.en;
      let editingId = null;
      let importProblems = null;  // survives redraw after a failed import
      let importReport = null;    // survives the reload after a good import
      let importText = "";        // paste survives the error redraw, for fixing
      const root = h("div", null, h("p", null, "Loading workflows…"));
      el.replaceChildren(root);

      async function load() {
        root.replaceChildren(h("p", null, "Loading workflows…"));
        try {
          const [wfData, runData] = await Promise.all([
            api.get("/api/automation/workflows"),
            api.get("/api/automation/runs?limit=50"),
          ]);
          draw(wfData, runData.runs);
        } catch (err) {
          root.replaceChildren(
            h("p", { role: "alert" }, "Could not load automation: " + err.message),
            btn("Retry", load));
        }
      }

      function draw(wfData, runs) {
        // ---- create / edit form ----
        const nameIn = textInput("");
        const triggerIn = textInput("");
        const approval = checkInput("Requires human approval before running", false);
        const enabled = checkInput("Enabled", true);
        const stepsIn = h("textarea", { rows: "8",
          style: "width:100%;padding:6px;font-family:monospace" });
        stepsIn.value = STEP_TEMPLATE;
        const varsIn = h("textarea", { rows: "3",
          style: "width:100%;padding:6px;font-family:monospace" });
        varsIn.value = "{}";
        const formTitle = h("h3", null, "New workflow");

        function fillForm(wf) {
          editingId = wf ? wf.id : null;
          const needsReview = wf && wf.status === "needs-review";
          formTitle.textContent = wf
            ? "Edit workflow: " + wf.name + (needsReview ? s.reviewHint : "")
            : "New workflow";
          nameIn.value = wf ? wf.name : "";
          triggerIn.value = wf && wf.trigger_event ? wf.trigger_event : "";
          approval.box.checked = wf ? wf.requires_approval : false;
          // Server refuses enabling from needs-review; don't offer it here.
          enabled.box.checked = needsReview ? false : (wf ? wf.enabled : true);
          stepsIn.value = wf ? JSON.stringify(wf.steps, null, 2) : STEP_TEMPLATE;
          varsIn.value = wf ? JSON.stringify(wf.variables, null, 2) : "{}";
          form.scrollIntoView({ behavior: "smooth" });
        }

        async function save() {
          let steps, variables;
          try { steps = JSON.parse(stepsIn.value); }
          catch (e) { PTOS.toast("Steps must be valid JSON: " + e.message, "error"); return; }
          try { variables = JSON.parse(varsIn.value || "{}"); }
          catch (e) { PTOS.toast("Variables must be valid JSON: " + e.message, "error"); return; }
          const body = {
            name: nameIn.value.trim(), steps, variables,
            requires_approval: approval.box.checked,
            enabled: enabled.box.checked,
            trigger_event: triggerIn.value.trim() || null,
          };
          try {
            if (editingId) await api.post("/api/automation/workflows/" + editingId, body);
            else await api.post("/api/automation/workflows", body);
            PTOS.toast(editingId ? "Workflow updated." : "Workflow created.", "ok");
            editingId = null;
            load();
          } catch (err) { PTOS.toast(err.message, "error"); }
        }

        const form = h("section", null,
          formTitle,
          h("p", { style: "font-size:13px;opacity:.85" },
            "Allowed actions only: " + wfData.allowed_actions.join(", ") +
            ". wait_ms is capped at 5000. Trigger chains stop at depth " +
            wfData.max_depth + ", a workflow cannot trigger itself, and each " +
            "workflow is capped at " + wfData.hourly_cap + " runs/hour. " +
            "Use {{variable}} inside log_message. There is no shell action."),
          field("Name", nameIn),
          field("Trigger event (optional, e.g. daily.review)", triggerIn),
          approval.wrap, enabled.wrap,
          field("Steps (JSON list of {action, params})", stepsIn),
          field("Variables (JSON object; values are stripped on export)", varsIn),
          btn("Save workflow", save),
          btn("Clear form", () => fillForm(null)));

        // ---- emit event ----
        const eventIn = textInput("");
        const emitBox = h("section", null,
          h("h3", null, "Emit event"),
          field("Event name", eventIn),
          btn("Emit", async () => {
            try {
              const out = await api.post("/api/automation/events",
                { event: eventIn.value.trim() });
              PTOS.toast("Triggered " + out.triggered_runs.length + " workflow(s).",
                "ok");
              load();
            } catch (err) { PTOS.toast(err.message, "error"); }
          }));

        // ---- import panel ----
        const importIn = h("textarea", { rows: "6",
          style: "width:100%;padding:6px;font-family:monospace" });
        importIn.value = importText;
        const importFile = h("input", { type: "file",
          accept: ".json,application/json" });
        importFile.addEventListener("change", async () => {
          const file = importFile.files && importFile.files[0];
          if (!file) return;
          if (file.size > 256 * 1024) {
            PTOS.toast(s.importTooBig, "error"); return;
          }
          try {
            importText = await file.text();  // read locally only
            importIn.value = importText;
            PTOS.toast(s.fileLoaded, "ok");
          } catch (err) { PTOS.toast(s.fileFailed + err.message, "error"); }
        });
        const importBox = h("section", null,
          h("h3", null, s.importTitle),
          h("p", { style: "font-size:13px;opacity:.85" }, s.importHelp),
          field(s.importPaste, importIn),
          field(s.importFile, importFile),
          btn(s.importBtn, async () => {
            const text = importIn.value.trim();
            importText = importIn.value;
            if (!text) { PTOS.toast(s.importEmpty, "error"); return; }
            if (new Blob([text]).size > 256 * 1024) {
              PTOS.toast(s.importTooBig, "error"); return;
            }
            importProblems = null; importReport = null;
            try {
              // Raw text to the server: it parses + validates authoritatively
              // and returns every problem, not just the first.
              const out = await api.post(
                "/api/automation/workflows/import", { json: text });
              importReport = out.import_report;
              importText = "";
              PTOS.toast(s.importOk + " " +
                out.import_report.stripped_values + " " + s.stripped + ".",
                "ok");
              load();
            } catch (err) {
              // Server error lists problems as "- ..." lines.
              importProblems = String(err.message || err).split("\n")
                .filter((line) => line.startsWith("- "))
                .map((line) => line.slice(2));
              if (!importProblems.length) importProblems = [err.message];
              draw(wfData, runs);  // redraw to show the problem list
            }
          }));
        if (importProblems) {
          const ul = h("ul", { role: "alert" });
          for (const problem of importProblems) ul.append(h("li", null, problem));
          importBox.append(h("p", null, s.importProblems), ul);
        }
        if (importReport) {
          const lines = [s.importOk + " " + importReport.stripped_values +
            " " + s.stripped + "."];
          if (importReport.name_collision) {
            lines.push(s.renamed + " \"" + importReport.imported_name + "\".");
          }
          for (const item of importReport.stripped || []) lines.push("• " + item);
          if ((importReport.needs_reentry || []).length) {
            lines.push(s.reentry + " " + importReport.needs_reentry.join("; "));
          }
          if ((importReport.warnings || []).length) {
            lines.push(s.warnings + " " + importReport.warnings.join("; "));
          }
          const box = h("div", { role: "status" });
          for (const line of lines) {
            box.append(h("p", { style: "font-size:13px;margin:4px 0" }, line));
          }
          importBox.append(box);
        }

        // ---- workflow list ----
        const list = h("section", null, h("h3", null, "Workflows"));
        if (!wfData.workflows.length) {
          list.append(h("p", null, "No workflows yet. Create one above."));
        }
        for (const wf of wfData.workflows) {
          const card = h("article",
            { style: "border:1px solid #8884;border-radius:8px;padding:10px;margin:8px 0" },
            h("strong", null, wf.name),
            badge(wf.enabled ? "enabled" : "disabled"),
            wf.status === "needs-review" ? badge(s.needsReview) : null,
            wf.status === "disabled-approved" ? badge(s.disabledApproved) : null,
            wf.requires_approval ? badge("needs approval") : null,
            wf.trigger_event ? badge("on: " + wf.trigger_event) : null,
            h("p", { style: "font-size:13px;opacity:.85;margin:6px 0" },
              wf.steps.map((s) => s.action).join(" → ") +
              " · variables: " + (Object.keys(wf.variables).join(", ") || "none")),
            btn("Run", async () => {
              try {
                const run = await api.post(
                  "/api/automation/workflows/" + wf.id + "/run", {});
                PTOS.toast("Run " + run.status +
                  (run.reason ? ": " + run.reason : ""), 
                  run.status === "completed" ? "ok" : "error");
                load();
              } catch (err) { PTOS.toast(err.message, "error"); }
            }),
            wf.status === "needs-review" ? btn(s.approveImport, async () => {
              if (!confirm(s.approveConfirm)) return;
              try {
                await api.post("/api/automation/workflows/" + wf.id +
                  "/approve-import", {});
                PTOS.toast(s.approveOk, "ok");
                load();
              } catch (err) { PTOS.toast(err.message, "error"); }
            }) : null,
            wf.status !== "needs-review" ? btn(
              wf.enabled ? s.disable : s.enable, async () => {
                try {
                  // Existing enable path: update with enabled flag. Server
                  // refuses this from needs-review (button hidden there).
                  await api.post("/api/automation/workflows/" + wf.id,
                    { enabled: !wf.enabled });
                  PTOS.toast(wf.enabled ? s.disabledOk : s.enabledOk, "ok");
                  load();
                } catch (err) { PTOS.toast(err.message, "error"); }
              }) : null,
            btn("Edit", () => fillForm(wf)),
            btn("Export (values stripped)", async () => {
              try {
                const out = await api.get(
                  "/api/automation/workflows/" + wf.id + "/export");
                const blob = new Blob([JSON.stringify(out.workflow, null, 2)],
                  { type: "application/json" });
                const a = h("a", { href: URL.createObjectURL(blob),
                  download: wf.name.replace(/[^\w-]+/g, "_") + ".workflow.json" });
                document.body.append(a); a.click(); a.remove();
                PTOS.toast("Exported. Variable values were stripped (keys only).",
                  "ok");
              } catch (err) { PTOS.toast(err.message, "error"); }
            }),
            btn("Delete", async () => {
              if (!confirm("Delete workflow '" + wf.name + "'? Run history is kept.")) return;
              try {
                await api.del("/api/automation/workflows/" + wf.id);
                PTOS.toast("Workflow deleted.", "ok");
                load();
              } catch (err) { PTOS.toast(err.message, "error"); }
            }, true));
          list.append(card);
        }

        // ---- run history / approvals ----
        const history = h("section", null, h("h3", null, "Run history"));
        if (!runs.length) history.append(h("p", null, "No runs yet."));
        for (const run of runs) {
          const stepsText = run.step_results.map((s) =>
            "#" + (s.index + 1) + " " + s.action + ": " + s.status +
            (s.error ? " (" + s.error + ")" : "")).join(" · ");
          const row = h("article",
            { style: "border:1px solid #8884;border-radius:8px;padding:10px;margin:8px 0" },
            h("strong", null, run.workflow_name), badge(run.status),
            badge("depth " + run.depth), badge(run.origin),
            h("p", { style: "font-size:13px;opacity:.85;margin:6px 0" },
              run.created + (stepsText ? " — " + stepsText : "") +
              (run.reason ? " — " + run.reason : "") +
              (run.error && run.error !== run.reason ? " — " + run.error : "")));
          if (run.status === "pending_approval") {
            row.append(
              btn("Approve & run", async () => {
                try {
                  const out = await api.post(
                    "/api/automation/runs/" + run.id + "/approve", {});
                  PTOS.toast("Run " + out.status + ".",
                    out.status === "completed" ? "ok" : "error");
                  load();
                } catch (err) { PTOS.toast(err.message, "error"); }
              }),
              btn("Reject", async () => {
                try {
                  await api.post("/api/automation/runs/" + run.id + "/reject", {});
                  PTOS.toast("Run rejected; nothing executed.", "ok");
                  load();
                } catch (err) { PTOS.toast(err.message, "error"); }
              }, true));
          }
          history.append(row);
        }

        root.replaceChildren(
          h("h2", null, "Automation"), form, importBox, emitBox, list, history);
      }

      load();
    },
  });
})();
