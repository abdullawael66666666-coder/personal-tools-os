/* Data Extraction screen: datasets, reviewed records, regex rules, CSV export. */
(function () {
  "use strict";
  var h = PTOS.h;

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
  function textArea(placeholder, rows) {
    var t = h("textarea", { "class": "input", placeholder: placeholder || "" });
    t.rows = rows || 5; t.placeholder = placeholder || "";
    box(t, "width:100%;box-sizing:border-box;font-family:monospace");
    return t;
  }
  function button(label, cls, onClick) {
    var b = h("button", { "class": cls || "btn", type: "button" }, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  function select(options) {
    var s = h("select", { "class": "input" });
    options.forEach(function (opt) {
      var o = h("option", { value: opt.value }, opt.label);
      o.value = opt.value;
      s.appendChild(o);
    });
    return s;
  }
  function download(payload) {
    var blob = new Blob([payload.content], { type: "text/plain;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url; a.download = payload.filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }
  function cellText(value) {
    if (value === null || value === undefined) return "";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  }

  PTOS.registerScreen({
    id: "data",
    title: "Data Extraction",
    titleAr: "استخراج البيانات",
    group: "library",
    render: function (el, api) {
      el.textContent = "";
      var state = { datasets: [], currentId: null, records: [] };

      el.appendChild(h("h2", null, "Data Extraction"));
      el.appendChild(h("p", { "class": "muted" },
        "Datasets of JSON records. Imports always land as pending — nothing is " +
        "auto-approved. Regex rules are bounded and unsafe patterns are rejected. " +
        "CSV export neutralises spreadsheet formulas."));

      /* ---- datasets ---- */
      var dsName = textInput("Dataset name");
      var dsDesc = textInput("Description (optional)");
      var dsList = h("div");
      var createDsBtn = button("Create dataset", "btn btn-primary", function () {
        if (!dsName.value.trim()) { PTOS.toast("Name the dataset first.", "error"); return; }
        api.post("/api/data/datasets", { name: dsName.value.trim(), description: dsDesc.value.trim() })
          .then(function (ds) {
            dsName.value = ""; dsDesc.value = "";
            state.currentId = ds.id;
            PTOS.toast("Dataset created", "ok");
            return loadDatasets();
          }).catch(function (err) { PTOS.toast(err.message, "error"); });
      });
      var dsCard = h("section", { "class": "card" });
      dsCard.appendChild(h("h3", null, "Datasets"));
      var dsRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap;align-items:end");
      dsRow.appendChild(field("Name", dsName));
      dsRow.appendChild(field("Description", dsDesc));
      dsRow.appendChild(createDsBtn);
      dsCard.appendChild(dsRow);
      dsCard.appendChild(dsList);
      el.appendChild(dsCard);

      function renderDatasets() {
        dsList.textContent = "";
        if (!state.datasets.length) {
          dsList.appendChild(h("p", { "class": "muted" }, "No datasets yet — create one above."));
          return;
        }
        state.datasets.forEach(function (ds) {
          var row = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:6px 0");
          row.appendChild(h("span", null,
            (ds.id === state.currentId ? "● " : "○ ") + ds.name +
            " (" + (ds.record_count || 0) + " records)" +
            (ds.description ? " — " + ds.description : "")));
          row.appendChild(button(ds.id === state.currentId ? "Selected" : "Select", "btn", function () {
            state.currentId = ds.id;
            renderDatasets();
            loadRecords();
          }));
          row.appendChild(button("Delete", "btn btn-danger", function () {
            if (!window.confirm("Delete dataset “" + ds.name + "” and all its records?")) return;
            api.del("/api/data/datasets/" + encodeURIComponent(ds.id)).then(function () {
              if (state.currentId === ds.id) state.currentId = null;
              PTOS.toast("Dataset deleted", "ok");
              return loadDatasets();
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          dsList.appendChild(row);
        });
      }

      function loadDatasets() {
        dsList.textContent = "";
        dsList.appendChild(h("p", { "class": "muted" }, "Loading datasets…"));
        return api.get("/api/data/datasets").then(function (data) {
          state.datasets = data.datasets || [];
          if (!state.currentId && state.datasets.length) state.currentId = state.datasets[0].id;
          renderDatasets();
          return loadRecords();
        }).catch(function (err) {
          dsList.textContent = "";
          dsList.appendChild(h("p", { "class": "error" }, "Could not load datasets: " + err.message));
          dsList.appendChild(button("Retry", "btn", loadDatasets));
        });
      }

      /* ---- import / add record ---- */
      var importFormat = select([
        { value: "json", label: "JSON list of objects" },
        { value: "csv", label: "CSV with header row" }
      ]);
      var importArea = textArea('[{"name": "…", "value": 1}]  — or CSV text with a header row', 6);
      var importMsg = h("p", { "class": "muted", role: "status" });
      var importBtn = button("Import records (pending)", "btn btn-primary", function () {
        if (!state.currentId) { PTOS.toast("Select a dataset first.", "error"); return; }
        if (!importArea.value.trim()) { PTOS.toast("Paste JSON or CSV first.", "error"); return; }
        var payload = importFormat.value === "csv"
          ? { csv_text: importArea.value }
          : { json_text: importArea.value };
        importBtn.disabled = true;
        api.post("/api/data/datasets/" + encodeURIComponent(state.currentId) + "/import", payload)
          .then(function (res) {
            importMsg.textContent = "Imported " + res.imported + " record(s) as pending" +
              (res.skipped ? "; skipped " + res.skipped + ": " +
                res.errors.map(function (e) { return "#" + e.index + " " + e.error; }).join("; ") : "") + ".";
            PTOS.toast("Import finished", res.skipped ? "error" : "ok");
            return loadDatasets();
          }).catch(function (err) {
            importMsg.textContent = "Import failed: " + err.message;
            PTOS.toast(err.message, "error");
          }).then(function () { importBtn.disabled = false; });
      });
      var importCard = h("section", { "class": "card" });
      importCard.appendChild(h("h3", null, "Import into selected dataset"));
      importCard.appendChild(field("Format", importFormat));
      importCard.appendChild(field("Data", importArea));
      importCard.appendChild(importBtn);
      importCard.appendChild(importMsg);
      el.appendChild(importCard);

      /* ---- regex extraction ---- */
      var extractText = textArea("Text to extract from…", 5);
      var extractFields = textArea("One rule per line:  name = regex   e.g.  email = [\\w.]+@[\\w.]+", 4);
      var extractBox = h("div");
      var extractBtn = button("Extract", "btn btn-primary", function () {
        var fields = [];
        extractFields.value.split("\n").forEach(function (line) {
          var i = line.indexOf("=");
          if (i > 0 && line.slice(0, i).trim()) {
            fields.push({ name: line.slice(0, i).trim(), pattern: line.slice(i + 1).trim() });
          }
        });
        if (!extractText.value) { PTOS.toast("Paste text to extract from.", "error"); return; }
        if (!fields.length) { PTOS.toast("Add at least one rule: name = regex", "error"); return; }
        extractBox.textContent = "";
        extractBox.appendChild(h("p", { "class": "muted" }, "Extracting…"));
        api.post("/api/data/extract", { text: extractText.value, fields: fields })
          .then(function (res) {
            extractBox.textContent = "";
            (res.results || []).forEach(function (r) {
              extractBox.appendChild(h("p", null,
                r.name + ": " + (r.found ? r.value : "(not found)")));
            });
            var saveBtn = button("Save extracted values as pending record", "btn", function () {
              if (!state.currentId) { PTOS.toast("Select a dataset first.", "error"); return; }
              api.post("/api/data/datasets/" + encodeURIComponent(state.currentId) + "/records",
                { data: res.values })
                .then(function () { PTOS.toast("Saved as pending record", "ok"); return loadDatasets(); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            });
            extractBox.appendChild(saveBtn);
          }).catch(function (err) {
            extractBox.textContent = "";
            extractBox.appendChild(h("p", { "class": "error" }, "Extraction rejected: " + err.message));
          });
      });
      var extractCard = h("section", { "class": "card" });
      extractCard.appendChild(h("h3", null, "Rules extraction (regex)"));
      extractCard.appendChild(field("Text", extractText));
      extractCard.appendChild(field("Rules — name = pattern, one per line", extractFields));
      extractCard.appendChild(extractBtn);
      extractCard.appendChild(extractBox);
      el.appendChild(extractCard);

      /* ---- records + export ---- */
      var statusSelect = select([
        { value: "", label: "All statuses" },
        { value: "pending", label: "Pending" },
        { value: "approved", label: "Approved" },
        { value: "rejected", label: "Rejected" }
      ]);
      var exportStatus = select([
        { value: "approved", label: "Approved only" },
        { value: "all", label: "All records" },
        { value: "pending", label: "Pending only" }
      ]);
      var recordsBox = h("div");
      statusSelect.addEventListener("change", loadRecords);
      var exportCsvBtn = button("Export CSV", "btn", function () { exportData("csv"); });
      var exportJsonBtn = button("Export JSON", "btn", function () { exportData("json"); });
      function exportData(fmt) {
        if (!state.currentId) { PTOS.toast("Select a dataset first.", "error"); return; }
        api.get("/api/data/datasets/" + encodeURIComponent(state.currentId) +
          "/export?format=" + fmt + "&status=" + encodeURIComponent(exportStatus.value))
          .then(function (payload) {
            if (!payload.count) PTOS.toast("Exported file is empty (no " + exportStatus.value + " records).", "error");
            download(payload);
          }).catch(function (err) { PTOS.toast(err.message, "error"); });
      }
      var recordsCard = h("section", { "class": "card" });
      recordsCard.appendChild(h("h3", null, "Records & review"));
      var filterRow = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap;align-items:end");
      filterRow.appendChild(field("Show", statusSelect));
      filterRow.appendChild(field("Export scope", exportStatus));
      filterRow.appendChild(exportCsvBtn);
      filterRow.appendChild(exportJsonBtn);
      recordsCard.appendChild(filterRow);
      recordsCard.appendChild(recordsBox);
      el.appendChild(recordsCard);

      function renderRecords() {
        recordsBox.textContent = "";
        if (!state.currentId) {
          recordsBox.appendChild(h("p", { "class": "muted" }, "Select a dataset to see its records."));
          return;
        }
        if (!state.records.length) {
          recordsBox.appendChild(h("p", { "class": "muted" },
            statusSelect.value ? "No " + statusSelect.value + " records." : "No records yet — import some above."));
          return;
        }
        var columns = [];
        state.records.forEach(function (rec) {
          Object.keys(rec.data || {}).forEach(function (k) {
            if (columns.indexOf(k) < 0) columns.push(k);
          });
        });
        var table = h("table", { "class": "table" });
        box(table, "border-collapse:collapse;width:100%");
        var headRow = h("tr");
        columns.concat(["status", "actions"]).forEach(function (c) {
          var th = h("th", null, c);
          box(th, "text-align:left;padding:6px;border-bottom:1px solid currentColor");
          headRow.appendChild(th);
        });
        table.appendChild(headRow);
        state.records.forEach(function (rec) {
          var tr = h("tr");
          columns.forEach(function (c) {
            var td = h("td", null, cellText(rec.data[c]));
            box(td, "padding:6px;vertical-align:top;word-break:break-word");
            tr.appendChild(td);
          });
          var statusTd = h("td", null, rec.status);
          box(statusTd, "padding:6px;vertical-align:top");
          tr.appendChild(statusTd);
          var actionsTd = h("td");
          box(actionsTd, "padding:6px;vertical-align:top;white-space:nowrap");
          if (rec.status !== "approved") {
            actionsTd.appendChild(button("Approve", "btn", function () {
              api.post("/api/data/records/" + encodeURIComponent(rec.id) + "/approve", {})
                .then(function () { PTOS.toast("Approved", "ok"); return loadRecords(); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            }));
          }
          if (rec.status !== "rejected") {
            actionsTd.appendChild(button("Reject", "btn", function () {
              api.post("/api/data/records/" + encodeURIComponent(rec.id) + "/reject", {})
                .then(function () { PTOS.toast("Rejected", "ok"); return loadRecords(); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            }));
          }
          actionsTd.appendChild(button("Delete", "btn btn-danger", function () {
            if (!window.confirm("Delete this record?")) return;
            api.del("/api/data/records/" + encodeURIComponent(rec.id))
              .then(function () { PTOS.toast("Deleted", "ok"); return loadDatasets(); })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          tr.appendChild(actionsTd);
          table.appendChild(tr);
        });
        var scroll = box(h("div"), "overflow-x:auto");
        scroll.appendChild(table);
        recordsBox.appendChild(scroll);
      }

      function loadRecords() {
        if (!state.currentId) { state.records = []; renderRecords(); return Promise.resolve(); }
        recordsBox.textContent = "";
        recordsBox.appendChild(h("p", { "class": "muted" }, "Loading records…"));
        var path = "/api/data/datasets/" + encodeURIComponent(state.currentId) + "/records" +
          (statusSelect.value ? "?status=" + encodeURIComponent(statusSelect.value) : "");
        return api.get(path).then(function (data) {
          state.records = data.records || [];
          renderRecords();
        }).catch(function (err) {
          recordsBox.textContent = "";
          recordsBox.appendChild(h("p", { "class": "error" }, "Could not load records: " + err.message));
          recordsBox.appendChild(button("Retry", "btn", loadRecords));
        });
      }

      loadDatasets();
    }
  });
})();
