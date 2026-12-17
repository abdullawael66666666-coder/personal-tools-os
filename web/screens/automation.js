// Automation screen: workflow CRUD, run/approve/reject, history, export.
// Actions are allowlisted server-side; there is no shell action to offer here.
(function () {
  const h = PTOS.h;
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
      let editingId = null;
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
          formTitle.textContent = wf ? "Edit workflow: " + wf.name : "New workflow";
          nameIn.value = wf ? wf.name : "";
          triggerIn.value = wf && wf.trigger_event ? wf.trigger_event : "";
          approval.box.checked = wf ? wf.requires_approval : false;
          enabled.box.checked = wf ? wf.enabled : true;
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
          h("h2", null, "Automation"), form, emitBox, list, history);
      }

      load();
    },
  });
})();
