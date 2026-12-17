/* Personal Tools OS — frontend shell.
   Vanilla, offline, no external resources. Screens register via
   PTOS.registerScreen({id, title, titleAr, group, render(el, api)}).
   render receives `api` = {get, post, put, del, h, toast, loading, empty,
   errorBox, fmtBytes, fmtDate, navigate, lang}. Same helpers live on PTOS.
   Build DOM with PTOS.h() (textContent only) — never innerHTML user data. */
(function () {
  "use strict";

  var SCREENS = {};        // id -> registered screen definition
  var currentId = null;
  var started = false;

  /* Fixed shell navigation: order, groups, fallback labels/icons.
     A registered screen's title/titleAr override the fallback labels. */
  var GROUPS = [
    { id: "study",   title: "Study",   titleAr: "الدراسة" },
    { id: "life",    title: "Life",    titleAr: "الحياة" },
    { id: "library", title: "Library", titleAr: "المكتبة" },
    { id: "ai",      title: "AI",      titleAr: "الذكاء الاصطناعي" },
    { id: "system",  title: "System",  titleAr: "النظام" }
  ];
  var NAV = [
    { id: "dashboard", group: "study",   icon: "⌂", title: "Dashboard",            titleAr: "لوحة التحكم" },
    { id: "medical",   group: "study",   icon: "✚", title: "Medical Study Studio", titleAr: "استوديو الدراسة الطبية" },
    { id: "life",      group: "life",    icon: "❀", title: "Personal Life OS",     titleAr: "نظام الحياة الشخصي" },
    { id: "documents", group: "library", icon: "▤", title: "Documents",            titleAr: "المستندات" },
    { id: "pdf",       group: "library", icon: "▦", title: "PDF Studio",           titleAr: "استوديو PDF" },
    { id: "knowledge", group: "library", icon: "◈", title: "Knowledge",            titleAr: "المعرفة" },
    { id: "data",      group: "library", icon: "▦", title: "Data",                 titleAr: "البيانات" },
    { id: "privacy",   group: "library", icon: "⛨", title: "Privacy Vault (Sitr)", titleAr: "خزنة الخصوصية (ستر)" },
    { id: "prompt",    group: "ai",      icon: "✎", title: "Prompt Studio",        titleAr: "استوديو الأوامر" },
    { id: "localai",   group: "ai",      icon: "⬢", title: "Local AI",             titleAr: "الذكاء المحلي" },
    { id: "automation", group: "system", icon: "⚙", title: "Automation",           titleAr: "الأتمتة" },
    { id: "backup",    group: "system",  icon: "⛨", title: "Backup",               titleAr: "النسخ الاحتياطي" },
    { id: "settings",  group: "system",  icon: "☰", title: "Settings",             titleAr: "الإعدادات" },
    { id: "about",     group: "system",  icon: "◎", title: "About / Vision",       titleAr: "حول المشروع / الرؤية" }
  ];
  var STRINGS = {
    en: {
      skip: "Skip to main content", brandSub: "Offline workstation",
      sidebarFoot: "Local only. Your data stays on this device.",
      footer: "Offline-first · loopback only · no account, no cloud",
      loading: "Loading…", dismiss: "Dismiss", retry: "Retry",
      unknownRoute: "That screen does not exist, so the dashboard was opened instead.",
      notLoaded: "This screen did not load. Its script may be missing; the rest of the app still works.",
      langButton: "العربية", screensLabel: "Screens",
      toggleSidebar: "Toggle sidebar", toggleTheme: "Theme"
    },
    ar: {
      skip: "تخطَّ إلى المحتوى الرئيسي", brandSub: "محطة عمل دون اتصال",
      sidebarFoot: "محلي فقط. بياناتك تبقى على هذا الجهاز.",
      footer: "يعمل دون اتصال أولًا · محلي فقط · بلا حساب وبلا سحابة",
      loading: "جارٍ التحميل…", dismiss: "إغلاق", retry: "إعادة المحاولة",
      unknownRoute: "هذه الشاشة غير موجودة، فتم فتح لوحة التحكم بدلًا منها.",
      notLoaded: "لم تُحمَّل هذه الشاشة. قد يكون ملفها مفقودًا؛ وبقية التطبيق يعمل.",
      langButton: "English", screensLabel: "الشاشات",
      toggleSidebar: "إظهار / إخفاء الشريط الجانبي", toggleTheme: "المظهر"
    }
  };

  function storageGet(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function storageSet(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) { /* private mode */ }
  }

  var lang = storageGet("ptos-lang") === "ar" ? "ar" : "en";
  var THEMES = [
    ["light", "Light", "فاتح"], ["dark", "Dark", "داكن"],
    ["midnight", "Midnight", "منتصف الليل"], ["ocean", "Ocean", "محيط"],
    ["forest", "Forest", "غابة"], ["sunset", "Sunset", "غروب"],
    ["lavender", "Lavender", "لافندر"], ["rose", "Rose", "وردي"],
    ["sand", "Sand", "رملي"], ["mono", "Mono", "أحادي"]
  ];
  var theme = storageGet("ptos-theme");
  if (!THEMES.some(function (entry) { return entry[0] === theme; })) {
    theme = (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches)
      ? "dark" : "light";
  }
  function t(key) { return (STRINGS[lang] && STRINGS[lang][key]) || STRINGS.en[key] || key; }

  /* ---------- DOM builder ---------- */
  function h(tag, attrs) {
    var el = document.createElement(tag);
    var children = Array.prototype.slice.call(arguments, 2);
    if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) {
      children.unshift(attrs);
      attrs = null;
    }
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var value = attrs[key];
        if (value === null || value === undefined || value === false) return;
        if (key === "class" || key === "className") { el.className = String(value); }
        else if (key === "text") { el.textContent = String(value); }
        else if (key === "dataset" && typeof value === "object") {
          Object.keys(value).forEach(function (k) { el.dataset[k] = String(value[k]); });
        } else if (key === "style" && typeof value === "object") {
          Object.keys(value).forEach(function (k) { el.style[k] = value[k]; });
        } else if (/^on/.test(key) && typeof value === "function") {
          el.addEventListener(key.slice(2).toLowerCase(), value);
        } else if (key === "value" || key === "checked" || key === "selected") {
          el[key] = value;
          if (key === "value") el.setAttribute("value", String(value));
        } else if (value === true) { el.setAttribute(key, ""); el[key] = true; }
        else { el.setAttribute(key, String(value)); }
      });
    }
    appendChildren(el, children);
    return el;
  }
  function appendChildren(el, children) {
    children.forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      if (Array.isArray(child)) { appendChildren(el, child); return; }
      if (child instanceof Node) { el.appendChild(child); return; }
      el.appendChild(document.createTextNode(String(child)));
    });
  }
  function clear(el) { while (el && el.firstChild) el.removeChild(el.firstChild); }

  /* ---------- formatting ---------- */
  function fmtBytes(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n < 0) return "—";
    var units = ["B", "KB", "MB", "GB", "TB"];
    var i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    return (i === 0 ? String(Math.round(n)) : n.toFixed(n >= 100 ? 0 : 1)) + " " + units[i];
  }
  function fmtDate(value) {
    if (value === null || value === undefined || value === "") return "—";
    var d = value instanceof Date ? value : new Date(value);
    if (isNaN(d.getTime())) return String(value);
    try {
      return d.toLocaleString(lang === "ar" ? "ar-EG" : undefined,
        { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch (e) { return d.toISOString(); }
  }

  /* ---------- state helpers ---------- */
  function loading(el, msg) {
    if (!el) return;
    clear(el);
    el.appendChild(h("div", { class: "loading", role: "status" },
      h("span", { class: "spinner", "aria-hidden": "true" }),
      h("span", null, msg || t("loading"))));
  }
  function empty(el, msg) {
    if (!el) return;
    clear(el);
    el.appendChild(h("div", { class: "empty", role: "status" }, msg || "—"));
  }
  function errorBox(el, err, onRetry) {
    if (!el) return;
    clear(el);
    var message = err && err.message ? err.message : String(err || "Something went wrong.");
    var box = h("div", { class: "error", role: "alert" }, h("span", null, message));
    if (typeof onRetry === "function") {
      box.appendChild(h("button", { type: "button", class: "btn btn-sm", onclick: onRetry }, t("retry")));
    }
    el.appendChild(box);
  }
  function toast(msg, kind) {
    var wrap = document.getElementById("toast-wrap");
    if (!wrap) return;
    var cls = "toast" + (kind === "ok" || kind === "error" || kind === "warn" ? " toast-" + kind : "");
    var node = h("div", { class: cls, role: kind === "error" ? "alert" : "status" }, String(msg));
    wrap.appendChild(node);
    window.setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); },
      kind === "error" ? 7000 : 4200);
  }
  function notice(msg, kind) {
    var region = document.getElementById("notice-region");
    if (!region) return;
    clear(region);
    if (!msg) return;
    var cls = "notice" + (kind ? " notice-" + kind : "");
    region.appendChild(h("div", { class: cls, role: "status" },
      h("span", { class: "notice-text" }, msg),
      h("button", {
        type: "button", class: "btn btn-ghost btn-sm", "aria-label": t("dismiss"),
        onclick: function () { clear(region); }
      }, "×")));
  }

  /* ---------- API client (JSON + CSRF) ---------- */
  var csrfToken = null;
  var csrfPromise = null;
  function fetchCsrf() {
    if (csrfPromise) return csrfPromise;
    csrfPromise = fetch("/api/session", { headers: { "Accept": "application/json" } })
      .then(function (res) {
        if (!res.ok) throw new Error("Could not start a local session (HTTP " + res.status + ").");
        return res.json();
      })
      .then(function (data) {
        csrfToken = data && data.csrf_token ? data.csrf_token : null;
        csrfPromise = null;
        return csrfToken;
      })
      .catch(function (err) { csrfPromise = null; throw err; });
    return csrfPromise;
  }
  function request(method, path, body, retried) {
    var mutating = method !== "GET";
    var send = function () {
      var headers = { "Accept": "application/json" };
      var options = { method: method, headers: headers };
      if (mutating && csrfToken) headers["X-PTOS-CSRF"] = csrfToken;
      if (body !== undefined && body !== null) {
        headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(body);
      }
      return fetch(path, options);
    };
    var start = (mutating && !csrfToken) ? fetchCsrf().then(send) : send();
    return start.then(function (res) {
      if (res.status === 403 && mutating && !retried) {
        csrfToken = null;
        return fetchCsrf().then(function () { return request(method, path, body, true); });
      }
      return res.text().then(function (text) {
        var data = null;
        if (text) {
          try { data = JSON.parse(text); } catch (e) { data = null; }
        }
        if (!res.ok) {
          var message = (data && data.error) ? data.error
            : ("Request failed (HTTP " + res.status + ").");
          var err = new Error(message);
          err.status = res.status;
          throw err;
        }
        return data;
      });
    });
  }
  var api = {
    get: function (path) { return request("GET", path); },
    post: function (path, body) { return request("POST", path, body === undefined ? {} : body); },
    put: function (path, body) { return request("PUT", path, body === undefined ? {} : body); },
    del: function (path) { return request("DELETE", path); },
    h: h, toast: toast, loading: loading, empty: empty, errorBox: errorBox,
    fmtBytes: fmtBytes, fmtDate: fmtDate,
    navigate: function (id) { navigate(id); },
    lang: function () { return lang; }
  };

  /* ---------- screen registry ---------- */
  function registerScreen(def) {
    if (!def || !def.id || typeof def.render !== "function") return;
    SCREENS[def.id] = def;
    if (started) { buildNav(); if (def.id === currentId) renderCurrent(false); }
  }
  function navItem(id) {
    for (var i = 0; i < NAV.length; i += 1) if (NAV[i].id === id) return NAV[i];
    return null;
  }
  function screenTitle(id) {
    var def = SCREENS[id];
    var fallback = navItem(id);
    if (lang === "ar") {
      return (def && def.titleAr) || (fallback && fallback.titleAr) ||
             (def && def.title) || (fallback && fallback.title) || id;
    }
    return (def && def.title) || (fallback && fallback.title) || id;
  }
  function navigate(id) {
    var target = "#/" + id;
    if (window.location.hash === target) { renderCurrent(true); }
    else { window.location.hash = target; }
  }

  /* ---------- nav ---------- */
  var groupOpen = {};
  function buildNav() {
    var nav = document.getElementById("nav");
    if (!nav) return;
    clear(nav);
    nav.setAttribute("aria-label", t("screensLabel"));
    GROUPS.forEach(function (group) {
      if (groupOpen[group.id] === undefined) groupOpen[group.id] = true;
      var listId = "nav-list-" + group.id;
      var head = h("button", {
        type: "button", class: "nav-group-head",
        "aria-expanded": groupOpen[group.id] ? "true" : "false",
        "aria-controls": listId,
        onclick: function () {
          groupOpen[group.id] = !groupOpen[group.id];
          buildNav();
        }
      },
        h("span", { class: "group-label" }, lang === "ar" ? group.titleAr : group.title),
        h("span", { class: "chev", "aria-hidden": "true" }, "▾"));
      var list = h("ul", { class: "nav-list", id: listId });
      NAV.filter(function (item) { return item.group === group.id; }).forEach(function (item) {
        var link = h("a", {
          class: "nav-link" + (item.id === currentId ? " active" : ""),
          href: "#/" + item.id,
          title: screenTitle(item.id),
          "aria-current": item.id === currentId ? "page" : null
        },
          h("span", { class: "nav-icon", "aria-hidden": "true" }, item.icon),
          h("span", { class: "nav-label" }, screenTitle(item.id)));
        list.appendChild(h("li", null, link));
      });
      /* Registered screens outside the fixed map still get a nav entry. */
      Object.keys(SCREENS).forEach(function (id) {
        var def = SCREENS[id];
        if (!navItem(id) && (def.group || "system") === group.id) {
          var link = h("a", {
            class: "nav-link" + (id === currentId ? " active" : ""),
            href: "#/" + id, title: screenTitle(id),
            "aria-current": id === currentId ? "page" : null
          },
            h("span", { class: "nav-icon", "aria-hidden": "true" }, "•"),
            h("span", { class: "nav-label" }, screenTitle(id)));
          list.appendChild(h("li", null, link));
        }
      });
      nav.appendChild(h("div", {
        class: "nav-group", "data-open": groupOpen[group.id] ? "true" : "false"
      }, head, list));
    });
  }

  /* ---------- routing / rendering ---------- */
  function routeId() {
    var raw = (window.location.hash || "").replace(/^#\/?/, "");
    var id = raw.split(/[/?]/)[0];
    try { id = decodeURIComponent(id); } catch (e) { /* keep raw */ }
    return id;
  }
  function renderCurrent(moveFocus) {
    var screenEl = document.getElementById("screen");
    var titleEl = document.getElementById("topbar-title");
    if (!screenEl) return;
    var id = routeId() || "dashboard";
    var known = !!navItem(id) || !!SCREENS[id];
    if (!known) {
      id = "dashboard";
      notice(t("unknownRoute"), "warn");
    } else if (moveFocus) {
      notice(null);
    }
    currentId = id;
    buildNav();
    closeMobileSidebar();
    if (titleEl) titleEl.textContent = screenTitle(id);
    document.title = screenTitle(id) + " · Personal Tools OS";
    var def = SCREENS[id];
    clear(screenEl);
    if (!def) {
      empty(screenEl, t("notLoaded"));
      return;
    }
    var result;
    try {
      result = def.render(screenEl, api);
    } catch (err) {
      errorBox(screenEl, err, function () { renderCurrent(false); });
      return;
    }
    if (result && typeof result.catch === "function") {
      result.catch(function (err) {
        if (currentId === id) {
          errorBox(screenEl, err, function () { renderCurrent(false); });
        }
      });
    }
    if (moveFocus) {
      var heading = screenEl.querySelector("h1, h2, [tabindex]");
      var main = document.getElementById("main");
      var target = heading || main;
      if (target) {
        if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
        target.focus({ preventScroll: true });
      }
    }
  }

  /* ---------- theme / language / sidebar ---------- */
  function applyTheme() {
    document.documentElement.setAttribute("data-theme", theme);
    var select = document.getElementById("theme-select");
    if (select) {
      if (!select.options.length) {
        THEMES.forEach(function (entry) {
          var option = document.createElement("option");
          option.value = entry[0];
          select.appendChild(option);
        });
      }
      Array.prototype.forEach.call(select.options, function (option, index) {
        option.textContent = THEMES[index][lang === "ar" ? 2 : 1];
      });
      select.value = theme;
      select.setAttribute("aria-label", t("toggleTheme"));
    }
  }
  function applyLanguage() {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
    document.querySelectorAll("[data-i18n]").forEach(function (node) {
      node.textContent = t(node.getAttribute("data-i18n"));
    });
    var langBtn = document.getElementById("lang-toggle");
    if (langBtn) langBtn.textContent = t("langButton");
    var toggle = document.getElementById("sidebar-toggle");
    if (toggle) toggle.setAttribute("aria-label", t("toggleSidebar"));
    applyTheme();
    buildNav();
  }
  function isMobile() { return window.matchMedia("(max-width: 760px)").matches; }
  function syncSidebarToggle() {
    var btn = document.getElementById("sidebar-toggle");
    if (!btn) return;
    var expanded = isMobile()
      ? document.body.classList.contains("sidebar-open")
      : !document.body.classList.contains("sidebar-collapsed");
    btn.setAttribute("aria-expanded", expanded ? "true" : "false");
  }
  function closeMobileSidebar() {
    document.body.classList.remove("sidebar-open");
    var scrim = document.getElementById("scrim");
    if (scrim) scrim.hidden = true;
    syncSidebarToggle();
  }
  function toggleSidebar() {
    if (isMobile()) {
      var open = document.body.classList.toggle("sidebar-open");
      var scrim = document.getElementById("scrim");
      if (scrim) scrim.hidden = !open;
    } else {
      document.body.classList.toggle("sidebar-collapsed");
    }
    syncSidebarToggle();
  }

  function init() {
    if (started) return;
    started = true;
    applyTheme();
    applyLanguage();

    var themeSelect = document.getElementById("theme-select");
    if (themeSelect) themeSelect.addEventListener("change", function () {
      theme = themeSelect.value;
      storageSet("ptos-theme", theme);
      applyTheme();
    });
    var langBtn = document.getElementById("lang-toggle");
    if (langBtn) langBtn.addEventListener("click", function () {
      lang = lang === "ar" ? "en" : "ar";
      storageSet("ptos-lang", lang);
      applyLanguage();
      renderCurrent(false);
    });
    var sidebarBtn = document.getElementById("sidebar-toggle");
    if (sidebarBtn) sidebarBtn.addEventListener("click", toggleSidebar);
    var scrim = document.getElementById("scrim");
    if (scrim) scrim.addEventListener("click", closeMobileSidebar);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeMobileSidebar();
    });
    window.addEventListener("hashchange", function () { renderCurrent(true); });
    window.addEventListener("resize", syncSidebarToggle);
    syncSidebarToggle();
    renderCurrent(false);
  }

  window.PTOS = {
    registerScreen: registerScreen,
    api: api,
    h: h,
    toast: toast,
    notice: notice,
    loading: loading,
    empty: empty,
    errorBox: errorBox,
    fmtBytes: fmtBytes,
    fmtDate: fmtDate,
    navigate: navigate,
    screenTitle: screenTitle,
    lang: function () { return lang; },
    theme: function () { return theme; },
    screens: function () { return Object.assign({}, SCREENS); },
    navItems: NAV.slice()
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    /* Scripts are deferred, so screens may not have registered yet;
       wait a tick so registration order does not matter. */
    window.setTimeout(init, 0);
  }
})();
