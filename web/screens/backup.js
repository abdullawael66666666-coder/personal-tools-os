// Backup screen: create, list with validity, preview with quarantine
// warning, then restore only after an explicit confirmation checkbox.
(function () {
  const h = PTOS.h;

  function btn(label, onClick, danger) {
    const el = h("button", { type: "button",
      style: "padding:6px 12px;margin:2px;cursor:pointer" +
        (danger ? ";color:#c0392b" : "") }, label);
    el.addEventListener("click", onClick);
    return el;
  }
  function fmtBytes(n) {
    if (n == null) return "unknown";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KiB";
    return (n / (1024 * 1024)).toFixed(1) + " MiB";
  }

  PTOS.registerScreen({
    id: "backup",
    title: "Backup & Restore",
    titleAr: "النسخ الاحتياطي والاستعادة",
    group: "system",
    render(el, api) {
      const root = h("div", null, h("p", null, "Loading backups…"));
      el.replaceChildren(root);
      const previewBox = h("section", null);

      async function load() {
        root.replaceChildren(h("p", null, "Loading backups…"));
        try {
          draw(await api.get("/api/backup"));
        } catch (err) {
          root.replaceChildren(
            h("p", { role: "alert" }, "Could not load backups: " + err.message),
            btn("Retry", load));
        }
      }

      async function preview(backup) {
        previewBox.replaceChildren(h("p", null, "Validating archive…"));
        try {
          const out = await api.post("/api/backup/" + backup.id + "/preview", {});
          const q = out.quarantine;
          const confirmBox = h("input", { type: "checkbox" });
          const restoreBtn = btn("Restore this backup", async () => {
            restoreBtn.disabled = true;
            restoreBtn.textContent = "Restoring…";
            try {
              const report = await api.post(
                "/api/backup/" + backup.id + "/restore", { confirm: true });
              const rq = report.quarantine;
              previewBox.replaceChildren(
                h("h3", null, "Restore complete"),
                h("p", null, "Restored: " + report.files_restored.join(", ") +
                  ". Pre-restore copies kept in " + report.pre_restore_copies + "."),
                h("p", null, "Quarantine applied: " + rq.workflows_disabled +
                  " workflow(s) disabled, " + rq.runs_parked_needs_review +
                  " run(s) parked as needs_review, " +
                  rq.pending_approvals_cleared + " pending approval(s) cleared. " +
                  "Re-enable automations manually after reviewing them."));
              PTOS.toast("Restore complete; automations quarantined.", "ok");
              load();
            } catch (err) {
              PTOS.toast(err.message, "error");
              restoreBtn.disabled = false;
              restoreBtn.textContent = "Restore this backup";
            }
          }, true);
          restoreBtn.disabled = true;
          confirmBox.addEventListener("change", () => {
            restoreBtn.disabled = !confirmBox.checked;
          });
          previewBox.replaceChildren(
            h("h3", null, "Restore preview: " + backup.id),
            h("p", null, "Created " + (out.created || "unknown") +
              " · app version " + (out.app_version || "unknown") + " · databases: " +
              out.files.map((f) => f.name + " (" + fmtBytes(f.bytes) + ")").join(", ")),
            h("p", { role: "alert",
              style: "border:1px solid #c0392b;border-radius:8px;padding:10px" },
              "⚠ Quarantine warning: " + out.warning + " This archive would " +
              "disable " + q.workflows_to_disable + " workflow(s), park " +
              q.runs_to_park + " queued/pending run(s) as needs_review and clear " +
              q.pending_approvals_to_clear + " pending approval(s) " +
              "(counted from: " + q.source + ")."),
            h("label", { style: "display:flex;gap:6px;align-items:center;margin:8px 0" },
              confirmBox,
              h("span", null, "I understand current data is replaced and " +
                "automations stay disabled until I re-enable them.")),
            restoreBtn,
            btn("Cancel", () => previewBox.replaceChildren()));
          previewBox.scrollIntoView({ behavior: "smooth" });
        } catch (err) {
          // Invalid archive: reasons are also shown in the list entry.
          previewBox.replaceChildren(
            h("p", { role: "alert" }, "Restore refused: " + err.message +
              (backup.reasons && backup.reasons.length
                ? " Reasons: " + backup.reasons.join("; ") : "")));
        }
      }

      function draw(data) {
        const children = [
          h("h2", null, "Backup & Restore"),
          h("p", { style: "font-size:13px;opacity:.85" },
            "A backup is a zip of the module databases plus a checksum " +
            "manifest. WAL/journal sidecars are never archived, and restore " +
            "rejects any archive containing them or anything outside the " +
            "manifest allowlist."),
          btn("Create backup now", async () => {
            try {
              const created = await api.post("/api/backup", {});
              PTOS.toast("Backup created: " + created.id + " (" +
                created.files.length + " databases).", "ok");
              load();
            } catch (err) { PTOS.toast(err.message, "error"); }
          }),
        ];
        if (data.restore_journal) {
          children.push(h("p", { role: "alert",
            style: "border:1px solid #c0392b;border-radius:8px;padding:10px" },
            "⚠ An interrupted restore was detected (journal phase: " +
            (data.restore_journal.phase || "unknown") + "). New backups and " +
            "restores are blocked until it is resolved; pre-restore copies " +
            "are preserved."));
        } else if (data.last_restore_status) {
          children.push(h("p", { style: "font-size:13px;opacity:.85" },
            "Last restore status: " + data.last_restore_status.state +
            (data.last_restore_status.detail
              ? " — " + data.last_restore_status.detail : "")));
        }
        if (!data.backups.length) {
          children.push(h("p", null, "No backups yet."));
        }
        for (const backup of data.backups) {
          const card = h("article",
            { style: "border:1px solid #8884;border-radius:8px;padding:10px;margin:8px 0" },
            h("strong", null, backup.id),
            h("span", { style: "margin-inline-start:6px;font-size:12px" },
              backup.valid ? "✓ valid" : "✗ invalid"),
            h("p", { style: "font-size:13px;opacity:.85;margin:6px 0" },
              (backup.created || "unknown date") + " · " + fmtBytes(backup.bytes) +
              " · " + backup.files.map((f) => f.name).join(", ") +
              (backup.valid ? "" : " — " + backup.reasons.join("; "))),
            btn("Preview restore", () => preview(backup)),
            btn("Delete", async () => {
              if (!confirm("Delete backup " + backup.id + "?")) return;
              try {
                await api.del("/api/backup/" + backup.id);
                PTOS.toast("Backup deleted.", "ok");
                load();
              } catch (err) { PTOS.toast(err.message, "error"); }
            }, true));
          children.push(card);
        }
        children.push(previewBox);
        root.replaceChildren(...children);
      }

      load();
    },
  });
})();
