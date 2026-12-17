/* Local AI screen: llama.cpp status, config, honest unavailable state, chat.
   All user/model text goes through PTOS.h / textContent — never innerHTML. */
(function () {
  "use strict";
  var h = PTOS.h;

  function box() {
    var d = h("div", { "class": "card" });
    d.style.border = "1px solid rgba(128,128,128,.35)";
    d.style.borderRadius = "10px";
    d.style.padding = "14px";
    d.style.marginBottom = "14px";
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
  function note(text, kind) {
    var d = h("div", {}, text);
    d.style.padding = "9px 12px";
    d.style.borderRadius = "6px";
    d.style.marginBottom = "10px";
    d.style.whiteSpace = "pre-wrap";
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

  PTOS.registerScreen({
    id: "localai",
    title: "Local AI",
    titleAr: "الذكاء المحلي",
    group: "ai",
    render: function (el, api) {
      var state = { reachable: false, sending: false, messages: [] };

      el.appendChild(heading("Local AI (llama.cpp)", "h2"));
      el.appendChild(note(
        "Optional and loopback-only. No model is bundled with or downloaded " +
        "by this app — run llama-server yourself. Every deterministic " +
        "feature keeps working when the model is off."));

      var statusBox = box();
      var configBox = box();
      var chatBox = box();
      var historyBox = box();
      el.appendChild(statusBox);
      el.appendChild(configBox);
      el.appendChild(chatBox);
      el.appendChild(historyBox);

      /* ---- config form ---- */
      var urlIn = h("input", {});
      urlIn.type = "text";
      urlIn.placeholder = "http://127.0.0.1:8080";
      var ramIn = h("input", {});
      ramIn.type = "number";
      ramIn.step = "0.1";
      ramIn.min = "0.1";
      var labelSel = h("select", {});
      ["Qwen 2B (default)", "Qwen 4B (optional)"].forEach(function (label) {
        var opt = h("option", {}, label);
        opt.value = label;
        labelSel.appendChild(opt);
      });
      configBox.appendChild(heading("Configuration"));
      configBox.appendChild(field(
        "llama.cpp URL (loopback only — non-loopback is rejected)", urlIn));
      configBox.appendChild(field("Model label (configuration label only)", labelSel));
      configBox.appendChild(field(
        "Estimated model RAM (GB) — used for honest memory admission", ramIn));
      configBox.appendChild(btn("Save configuration", function () {
        api.post("/api/local-ai/config", {
          llamacpp_url: urlIn.value.trim(),
          model_ram_gb: parseFloat(ramIn.value),
          model_label: labelSel.value
        }).then(function () {
          PTOS.toast("Configuration saved.", "ok");
          loadStatus();
        }).catch(function (err) {
          PTOS.toast(err.message, "error");
        });
      }, true));

      /* ---- chat ---- */
      var transcript = h("div", {});
      var chatIn = h("textarea", {});
      chatIn.rows = 3;
      chatIn.placeholder = "Ask the local model…";
      var sendBtn = btn("Send", function () { send(); }, true);
      var clearChatBtn = btn("Clear conversation", function () {
        state.messages = [];
        drawTranscript();
      });
      chatBox.appendChild(heading("Chat"));
      chatBox.appendChild(transcript);
      chatBox.appendChild(field("Message", chatIn));
      chatBox.appendChild(sendBtn);
      chatBox.appendChild(clearChatBtn);

      function bubble(role, text, kind) {
        var d = note((role === "user" ? "You: " : role === "assistant"
          ? "Local model: " : "") + text,
          kind || (role === "user" ? "" : "ok"));
        return d;
      }
      function drawTranscript(extra) {
        transcript.textContent = "";
        if (!state.messages.length && !extra) {
          transcript.appendChild(note(
            state.reachable
              ? "No messages yet. The local model is reachable."
              : "Local AI is unavailable right now (see status above). " +
                "Deterministic features are unaffected.", 
            state.reachable ? "" : "warn"));
        }
        state.messages.forEach(function (m) {
          transcript.appendChild(bubble(m.role, m.content));
        });
        if (extra) transcript.appendChild(extra);
      }
      function refreshSendState() {
        sendBtn.disabled = state.sending || !state.reachable;
        sendBtn.style.opacity = sendBtn.disabled ? "0.5" : "1";
        chatIn.disabled = !state.reachable;
      }
      function send() {
        var text = chatIn.value.trim();
        if (!text || state.sending) return;
        state.messages.push({ role: "user", content: text });
        chatIn.value = "";
        state.sending = true;
        refreshSendState();
        drawTranscript(note("Waiting for the local model… (one heavy job at a time)"));
        api.post("/api/local-ai/chat", { messages: state.messages })
          .then(function (r) {
            state.messages.push({ role: "assistant", content: r.reply });
            drawTranscript();
            loadHistory();
          })
          .catch(function (err) {
            /* Keep the user message; show the honest failure, and re-check
               status (503 unavailable / 409 memory or busy). */
            drawTranscript(note("Chat failed: " + err.message, "error"));
            PTOS.toast(err.message, "error");
            loadStatus();
          })
          .then(function () {
            state.sending = false;
            refreshSendState();
          });
      }

      /* ---- status ---- */
      function loadStatus() {
        statusBox.textContent = "";
        statusBox.appendChild(heading("Status"));
        statusBox.appendChild(note("Probing llama.cpp on loopback…"));
        api.get("/api/local-ai/status").then(function (s) {
          state.reachable = !!s.reachable;
          urlIn.value = s.config.llamacpp_url || "";
          ramIn.value = s.config.model_ram_gb;
          labelSel.value = s.config.model_label;
          statusBox.textContent = "";
          statusBox.appendChild(heading("Status"));
          if (!s.configured) {
            statusBox.appendChild(note(
              "Configuration rejected: " + s.reason, "error"));
          } else if (s.reachable) {
            statusBox.appendChild(note(
              "Reachable at " + s.url + " — " + s.reason, "ok"));
          } else {
            statusBox.appendChild(note(
              "Unavailable. " + s.reason +
              " Deterministic features of the app are unaffected.", "warn"));
          }
          if (s.memory) {
            /* The memory admission message is always shown, never hidden. */
            statusBox.appendChild(note(
              s.memory.message,
              s.memory.ok === true ? "ok" : "warn"));
          }
          if (s.heavy_job_running) {
            statusBox.appendChild(note(
              "A heavy job is currently running; chat will be refused " +
              "(409) until it finishes.", "warn"));
          }
          statusBox.appendChild(note(s.model_note));
          statusBox.appendChild(btn("Refresh status", function () { loadStatus(); }));
          refreshSendState();
          drawTranscript();
        }).catch(function (err) {
          state.reachable = false;
          statusBox.textContent = "";
          statusBox.appendChild(heading("Status"));
          statusBox.appendChild(note(
            "Could not load Local AI status: " + err.message, "error"));
          statusBox.appendChild(btn("Retry", function () { loadStatus(); }));
          refreshSendState();
          drawTranscript();
        });
      }

      /* ---- history ---- */
      function loadHistory() {
        historyBox.textContent = "";
        historyBox.appendChild(heading("Saved chat history (local only)"));
        historyBox.appendChild(note("Loading history…"));
        api.get("/api/local-ai/history?limit=10").then(function (data) {
          historyBox.textContent = "";
          historyBox.appendChild(heading(
            "Saved chat history (local only, " + data.count + " shown)"));
          if (!data.history.length) {
            historyBox.appendChild(note("No saved exchanges yet."));
            return;
          }
          data.history.forEach(function (entry) {
            var lastUser = "";
            entry.messages.forEach(function (m) {
              if (m.role === "user") lastUser = m.content;
            });
            var item = box();
            item.appendChild(note(
              (entry.created_at || "") + " · " + (entry.model_label || "")));
            if (lastUser) item.appendChild(bubble("user", lastUser));
            item.appendChild(bubble("assistant", entry.reply));
            historyBox.appendChild(item);
          });
          historyBox.appendChild(btn("Clear history", function () {
            if (!window.confirm("Delete all saved local chat history?")) return;
            api.post("/api/local-ai/history/clear", {}).then(function () {
              PTOS.toast("History cleared.", "ok");
              loadHistory();
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
        }).catch(function (err) {
          historyBox.textContent = "";
          historyBox.appendChild(heading("Saved chat history (local only)"));
          historyBox.appendChild(note(
            "Could not load history: " + err.message, "error"));
        });
      }

      refreshSendState();
      drawTranscript();
      loadStatus();
      loadHistory();
    }
  });
})();
