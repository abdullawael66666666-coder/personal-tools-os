// Settings screen: allowlisted preferences + honest resource report.
(function () {
  const h = PTOS.h;

  function btn(label, onClick) {
    const el = h("button", { type: "button",
      style: "padding:6px 12px;margin:2px;cursor:pointer" }, label);
    el.addEventListener("click", onClick);
    return el;
  }
  function field(labelText, input, hint) {
    return h("label", { style: "display:block;margin:10px 0" },
      h("span", { style: "display:block;font-size:13px;opacity:.8" }, labelText),
      input,
      hint ? h("span", { style: "display:block;font-size:12px;opacity:.7" }, hint) : null);
  }
  function fmtBytes(n) {
    if (n == null) return "not available on this platform";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KiB";
    if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MiB";
    return (n / (1024 * 1024 * 1024)).toFixed(2) + " GiB";
  }
  function select(options, value) {
    const el = h("select", { style: "padding:6px" },
      ...options.map(([v, label]) => h("option", { value: v }, label)));
    el.value = value;
    return el;
  }
  function textInput(value, type) {
    const el = h("input", { type: type || "text",
      style: "width:100%;max-width:420px;padding:6px" });
    el.value = value == null ? "" : String(value);
    return el;
  }

  PTOS.registerScreen({
    id: "settings",
    title: "Settings",
    titleAr: "الإعدادات",
    group: "system",
    render(el, api) {
      const root = h("div", null, h("p", null, "Loading settings…"));
      el.replaceChildren(root);

      async function load() {
        root.replaceChildren(h("p", null, "Loading settings…"));
        try {
          const [settingsData, resources] = await Promise.all([
            api.get("/api/settings"),
            api.get("/api/settings/resources"),
          ]);
          draw(settingsData.settings, resources);
        } catch (err) {
          root.replaceChildren(
            h("p", { role: "alert" }, "Could not load settings: " + err.message),
            btn("Retry", load));
        }
      }

      function draw(s, r) {
        const themeIn = select(
          [["system", "System"], ["light", "Light"], ["dark", "Dark"]], s.theme);
        const langIn = select([["en", "English"], ["ar", "العربية"]], s.language);
        const urlIn = textInput(s.llamacpp_url);
        const labelIn = textInput(s.model_label);
        const ramIn = textInput(s.model_ram_gb, "number");
        ramIn.step = "0.1"; ramIn.min = "0";
        const capIn = textInput(s.automation_hourly_cap, "number");
        capIn.step = "1"; capIn.min = "1"; capIn.max = "10000";

        const form = h("section", null,
          h("h3", null, "Preferences"),
          field("Theme", themeIn),
          field("Language", langIn),
          field("llama.cpp URL", urlIn,
            "Loopback only (127.0.0.1 / localhost / ::1). The model runs on " +
            "this machine and is never downloaded or bundled."),
          field("Model label", labelIn, "e.g. Qwen 3.5 2B (label only)."),
          field("Model RAM estimate (GB)", ramIn,
            "Used for honest memory admission before model work; leave blank if unknown."),
          field("Automation hourly run cap (per workflow)", capIn),
          btn("Save settings", async () => {
            const body = {
              theme: themeIn.value,
              language: langIn.value,
              llamacpp_url: urlIn.value.trim(),
              model_label: labelIn.value.trim(),
              model_ram_gb: ramIn.value === "" ? null : Number(ramIn.value),
              automation_hourly_cap: Number(capIn.value),
            };
            try {
              await api.post("/api/settings", body);
              PTOS.toast("Settings saved.", "ok");
              load();
            } catch (err) { PTOS.toast(err.message, "error"); }
          }));

        const dbRows = r.databases.length
          ? r.databases.map((d) => h("li", null, d.file + " — " + fmtBytes(d.bytes)))
          : [h("li", null, "No module databases yet.")];
        const resources = h("section", null,
          h("h3", null, "Resources"),
          h("p", null, "Platform: " + r.platform +
            " · RAM total: " + fmtBytes(r.ram_total_bytes) +
            " · RAM free/available: " + fmtBytes(r.ram_free_bytes) +
            (r.ram_source ? " (source: " + r.ram_source + ")" : "")),
          h("p", null, "Heavy job running: " + (r.heavy_job_running ? "yes" : "no") +
            " · Disk free: " + fmtBytes(r.disk.free_bytes) +
            " of " + fmtBytes(r.disk.total_bytes)),
          h("p", null, "Data directory: " + r.data_dir),
          h("p", null, "Databases (" + fmtBytes(r.total_db_bytes) + " total):"),
          h("ul", null, ...dbRows),
          h("p", null, "Backups: " + r.backups.count + " file(s), " +
            fmtBytes(r.backups.bytes)),
          btn("Refresh resources", load));

        root.replaceChildren(h("h2", null, "Settings"), form, resources);
      }

      load();
    },
  });
})();
