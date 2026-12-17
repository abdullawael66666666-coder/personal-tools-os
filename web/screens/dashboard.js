/* Dashboard — landing screen. Health/version, local data footprint,
   module cards, honest offline / local-AI note. */
(function () {
  "use strict";

  var MODULES = [
    { id: "medical", en: "Lectures, flashcards, exams, analytics and mind maps for medical study.",
      ar: "محاضرات وبطاقات وامتحانات وتحليلات وخرائط ذهنية للدراسة الطبية." },
    { id: "life", en: "Tasks, habits with streaks, journal and goals.",
      ar: "مهام وعادات بسلاسل متصلة ويوميات وأهداف." },
    { id: "documents", en: "Extract and convert text from your local documents.",
      ar: "استخراج النصوص وتحويلها من مستنداتك المحلية." },
    { id: "pdf", en: "Merge, split, reorder, rotate, encrypt and batch-process PDFs locally.",
      ar: "دمج ملفات PDF وتقسيمها وإعادة ترتيبها وتدويرها وتشفيرها ومعالجتها جماعيًا محليًا." },
    { id: "knowledge", en: "Notes and sources you keep, searchable on this device.",
      ar: "ملاحظات ومصادر تحتفظ بها، قابلة للبحث على هذا الجهاز." },
    { id: "data", en: "Inspect and work with your local datasets and tables.",
      ar: "فحص مجموعات البيانات والجداول المحلية والعمل عليها." },
    { id: "privacy", en: "Sanitize sensitive text locally before sharing it anywhere.",
      ar: "تنقية النصوص الحساسة محليًا قبل مشاركتها في أي مكان." },
    { id: "prompt", en: "Draft prompts locally; nothing is sent anywhere for you.",
      ar: "صياغة الأوامر محليًا؛ لا يُرسَل أي شيء نيابةً عنك." },
    { id: "localai", en: "Optional local model over loopback. No model is bundled or downloaded.",
      ar: "نموذج محلي اختياري عبر الاتصال المحلي. لا يُرفَق أي نموذج ولا يُنزَّل." },
    { id: "automation", en: "Local automations with caps and no shell access.",
      ar: "أتمتة محلية بحدود واضحة ودون وصول إلى الطرفية." },
    { id: "backup", en: "Export and restore your local databases safely.",
      ar: "تصدير قواعد بياناتك المحلية واستعادتها بأمان." },
    { id: "settings", en: "Preferences for this workstation.",
      ar: "تفضيلات محطة العمل هذه." },
    { id: "about", en: "The vision: seven principles, the ecosystem, and what this project is not.",
      ar: "الرؤية: المبادئ السبعة، والمنظومة، وما ليس عليه هذا المشروع." }
  ];

  var STR = {
    en: {
      title: "Dashboard",
      sub: "Everything here runs on this device. No account, no cloud, no tracking.",
      health: "Server", healthy: "Running locally", healthUnknown: "Health check failed",
      version: "Version", footprint: "Local data footprint",
      databases: "Databases", total: "Total data", heavyJob: "Heavy job",
      heavyRunning: "Running", heavyIdle: "Idle",
      dbName: "Database", dbSize: "Size", dbShare: "Share",
      noDbs: "No database files yet. They are created as you use each module.",
      modules: "Modules", open: "Open",
      offlineTitle: "Offline, honestly",
      offlineBody: "This app is served from your own machine and works without an internet " +
        "connection. Deterministic tools never need a model. Local AI is optional: if you " +
        "point the Local AI screen at your own llama.cpp install, it can start it and talk to it " +
        "over loopback — the model is never bundled, downloaded, or sent your data by default.",
      loadError: "Could not load the dashboard summary."
    },
    ar: {
      title: "لوحة التحكم",
      sub: "كل شيء هنا يعمل على هذا الجهاز. بلا حساب وبلا سحابة وبلا تتبُّع.",
      health: "الخادم", healthy: "يعمل محليًا", healthUnknown: "فشل فحص الحالة",
      version: "الإصدار", footprint: "حجم البيانات المحلية",
      databases: "قواعد البيانات", total: "إجمالي البيانات", heavyJob: "مهمة ثقيلة",
      heavyRunning: "قيد التشغيل", heavyIdle: "خاملة",
      dbName: "قاعدة البيانات", dbSize: "الحجم", dbShare: "النسبة",
      noDbs: "لا توجد ملفات قواعد بيانات بعد. تُنشَأ أثناء استخدام كل وحدة.",
      modules: "الوحدات", open: "فتح",
      offlineTitle: "دون اتصال، بصدق",
      offlineBody: "يُقدَّم هذا التطبيق من جهازك ويعمل دون اتصال بالإنترنت. الأدوات الحتمية " +
        "لا تحتاج نموذجًا أبدًا. الذكاء المحلي اختياري: إذا شغّلت خادم llama.cpp بنفسك على " +
        "هذا الجهاز، تستطيع شاشة الذكاء المحلي مخاطبته محليًا — النموذج لا يُرفَق ولا " +
        "يُنزَّل ولا تُرسَل إليه بياناتك افتراضيًا.",
      loadError: "تعذَّر تحميل ملخص لوحة التحكم."
    }
  };

  function render(el, api) {
    var h = api.h;
    var lang = (window.PTOS && window.PTOS.lang && window.PTOS.lang()) || "en";
    var s = STR[lang] || STR.en;

    var body = h("div", { class: "stack" });
    el.appendChild(h("div", { class: "page-head" },
      h("h2", { class: "page-title" }, s.title),
      h("p", { class: "page-sub" }, s.sub)));
    el.appendChild(body);
    api.loading(body);

    function statCard(label, valueNode, extra) {
      return h("div", { class: "card stat" },
        h("span", { class: "stat-label" }, label),
        h("span", { class: "stat-value" }, valueNode),
        extra || null);
    }

    function moduleCards() {
      var grid = h("div", { class: "card-grid" });
      MODULES.forEach(function (mod) {
        var title = (window.PTOS && window.PTOS.screenTitle)
          ? window.PTOS.screenTitle(mod.id) : mod.id;
        grid.appendChild(h("a", { class: "card module-card", href: "#/" + mod.id },
          h("h3", null, title),
          h("p", null, lang === "ar" ? mod.ar : mod.en),
          h("span", { class: "badge badge-info" }, s.open)));
      });
      return h("section", { "aria-label": s.modules },
        h("h3", { class: "section-title" }, s.modules), grid);
    }

    function offlineNote() {
      return h("section", { class: "card", "aria-label": s.offlineTitle },
        h("h3", { class: "section-title", style: { marginTop: "0" } }, s.offlineTitle),
        h("p", { class: "muted", style: { margin: "0" } }, s.offlineBody));
    }

    function draw(health, dash) {
      while (body.firstChild) body.removeChild(body.firstChild);
      var databases = (dash && Array.isArray(dash.databases)) ? dash.databases : [];
      var total = dash && typeof dash.total_data_bytes === "number"
        ? dash.total_data_bytes
        : databases.reduce(function (sum, db) { return sum + (Number(db.bytes) || 0); }, 0);
      var version = (dash && dash.version) || (health && health.version) || "—";
      var healthy = !!(health && health.ok);

      body.appendChild(h("div", { class: "card-grid" },
        statCard(s.health, h("span", {
          class: "badge " + (healthy ? "badge-ok" : "badge-warn"),
          style: { fontSize: ".95rem", padding: ".3rem .8rem" }
        }, healthy ? s.healthy : s.healthUnknown)),
        statCard(s.version, String(version)),
        statCard(s.total, api.fmtBytes(total)),
        statCard(s.databases, String(databases.length)),
        statCard(s.heavyJob, h("span", {
          class: "badge " + (dash && dash.heavy_job_running ? "badge-warn" : "badge-ok"),
          style: { fontSize: ".95rem", padding: ".3rem .8rem" }
        }, dash && dash.heavy_job_running ? s.heavyRunning : s.heavyIdle))));

      var footprint = h("section", { "aria-label": s.footprint },
        h("h3", { class: "section-title" }, s.footprint));
      if (!databases.length) {
        footprint.appendChild(h("div", { class: "empty", role: "status" }, s.noDbs));
      } else {
        var rows = databases.slice()
          .sort(function (a, b) { return (Number(b.bytes) || 0) - (Number(a.bytes) || 0); })
          .map(function (db) {
            var bytes = Number(db.bytes) || 0;
            var share = total > 0 ? Math.round((bytes / total) * 100) : 0;
            return h("tr", null,
              h("td", { class: "mono" }, String(db.name || "—")),
              h("td", null, api.fmtBytes(bytes)),
              h("td", null,
                h("div", { class: "row", style: { flexWrap: "nowrap" } },
                  h("div", { class: "progress", style: { flex: "1 1 90px" },
                             role: "img", "aria-label": share + "%" },
                    h("span", { style: { width: share + "%" } })),
                  h("span", { class: "muted small" }, share + "%"))));
          });
        footprint.appendChild(h("div", { class: "table-wrap" },
          h("table", { class: "table" },
            h("thead", null, h("tr", null,
              h("th", { scope: "col" }, s.dbName),
              h("th", { scope: "col" }, s.dbSize),
              h("th", { scope: "col" }, s.dbShare))),
            h("tbody", null, rows))));
      }
      body.appendChild(footprint);
      body.appendChild(moduleCards());
      body.appendChild(offlineNote());
    }

    return Promise.allSettled([
      api.get("/api/health"),
      api.get("/api/dashboard")
    ]).then(function (results) {
      var health = results[0].status === "fulfilled" ? results[0].value : null;
      if (results[1].status !== "fulfilled") {
        var reason = results[1].reason;
        var message = (reason && reason.message) ? reason.message : s.loadError;
        api.errorBox(body, new Error(message), function () {
          while (el.firstChild) el.removeChild(el.firstChild);
          render(el, api);
        });
        /* Module cards + offline note stay reachable even if the summary fails. */
        body.appendChild(moduleCards());
        body.appendChild(offlineNote());
        return;
      }
      draw(health, results[1].value);
    });
  }

  window.PTOS.registerScreen({
    id: "dashboard",
    title: "Dashboard",
    titleAr: "لوحة التحكم",
    group: "study",
    render: render
  });
})();
