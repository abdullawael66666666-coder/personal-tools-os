/* Local AI screen: llama.cpp status, auto-start (discovery + start/stop),
   config, honest unavailable state, streaming chat with cancel and a
   non-streaming fallback. All user/model text goes through PTOS.h /
   textContent — never innerHTML. The streaming POST uses fetch (not
   EventSource) so it can send the X-PTOS-CSRF header. */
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
  function fmtSize(bytes) {
    if (bytes === null || bytes === undefined) return "size unknown";
    if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(2) + " GB";
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + " MB";
    if (bytes >= 1024) return (bytes / 1024).toFixed(1) + " KB";
    return bytes + " B";
  }

  PTOS.registerScreen({
    id: "localai",
    title: "Local AI",
    titleAr: "الذكاء المحلي",
    group: "ai",
    render: function (el, api) {
      var state = {
        reachable: false, sending: false, messages: [],
        abort: null, csrf: null, pollTimer: null, pollCount: 0,
        serverProcess: null
      };

      el.appendChild(heading("Local AI (llama.cpp)", "h2"));
      el.appendChild(note(
        "Optional and loopback-only. No model is bundled with or downloaded " +
        "by this app — point it at your own llama-server and .gguf model " +
        "below and it can start them for you. Every deterministic " +
        "feature keeps working when the model is off."));

      var statusBox = box();
      var serverBox = box();
      var configBox = box();
      var chatBox = box();
      var historyBox = box();
      el.appendChild(statusBox);
      el.appendChild(serverBox);
      el.appendChild(configBox);
      el.appendChild(chatBox);
      el.appendChild(historyBox);

      /* ---- auto-start: paths, discovery, start/stop ---- */
      var exeIn = h("input", {});
      exeIn.type = "text";
      exeIn.placeholder = "D:\\Tools\\DPersonal-Tools-OS\\...\\llama-server.exe";
      var modelIn = h("input", {});
      modelIn.type = "text";
      modelIn.placeholder = "D:\\Tools\\DPersonal-Tools-OS\\...\\model.gguf";
      var ctxIn = h("input", {});
      ctxIn.type = "number";
      ctxIn.min = "512";
      ctxIn.max = "32768";
      ctxIn.step = "512";
      var threadsIn = h("input", {});
      threadsIn.type = "number";
      threadsIn.min = "1";
      threadsIn.max = "16";
      var portIn = h("input", {});
      portIn.type = "number";
      portIn.min = "1";
      portIn.max = "65535";
      var serverStatus = h("div", {});
      var discoveryBox = h("div", {});
      var startBtn = btn("Start server / تشغيل الخادم", function () {
        startServer();
      }, true);
      var stopBtn = btn("Stop server / إيقاف الخادم", function () {
        stopServer();
      });
      var discoverBtn = btn("Discover / بحث تلقائي", function () {
        discover();
      });
      var savePathsBtn = btn("Save paths & settings / حفظ", function () {
        saveServerSettings().then(function () {
          PTOS.toast("Server settings saved.", "ok");
          loadStatus();
        }).catch(function (err) { PTOS.toast(err.message, "error"); });
      }, true);

      serverBox.appendChild(heading("Auto-start llama-server / التشغيل التلقائي"));
      serverBox.appendChild(note(
        "Manual path entry is always available. Discover runs a bounded " +
        "scan (nearby models folders and, on Windows, " +
        "D:\\Tools\\DPersonal-Tools-OS) and offers one-click select. " +
        "Nothing is ever downloaded, and Stop only stops a server this " +
        "app started — never one you started yourself."));
      serverBox.appendChild(field(
        "llama-server executable path / مسار llama-server", exeIn));
      serverBox.appendChild(field(
        "Model .gguf path / مسار نموذج .gguf", modelIn));
      serverBox.appendChild(field(
        "Context size (512–32768, default 4096) / حجم السياق", ctxIn));
      serverBox.appendChild(field(
        "Threads (1–16, default 2) / عدد الخيوط", threadsIn));
      serverBox.appendChild(field(
        "Port (default 8080, loopback only) / المنفذ", portIn));
      serverBox.appendChild(savePathsBtn);
      serverBox.appendChild(discoverBtn);
      serverBox.appendChild(startBtn);
      serverBox.appendChild(stopBtn);
      serverBox.appendChild(serverStatus);
      serverBox.appendChild(discoveryBox);

      function serverSettingsBody() {
        return {
          llama_server_path: exeIn.value.trim(),
          llama_model_path: modelIn.value.trim(),
          llama_context_size: parseInt(ctxIn.value, 10),
          llama_threads: parseInt(threadsIn.value, 10),
          llama_port: parseInt(portIn.value, 10)
        };
      }
      function saveServerSettings() {
        return api.post("/api/local-ai/config", serverSettingsBody());
      }
      function renderServerProcess(sp) {
        state.serverProcess = sp || null;
        serverStatus.textContent = "";
        if (!sp) return;
        var kind = sp.state === "ready" ? "ok"
          : sp.state === "failed" ? "error"
          : sp.state === "starting" || sp.state === "external" ? "warn" : "";
        var text = "Server: " + sp.state +
          (sp.pid ? " (PID " + sp.pid + ")" : "") +
          (sp.port ? " · port " + sp.port : "") + " — " + sp.reason;
        serverStatus.appendChild(note(text, kind));
        if (sp.stderr_tail) {
          var tail = note("llama-server log tail:\n" + sp.stderr_tail, "error");
          tail.style.fontFamily = "monospace";
          tail.style.fontSize = "12px";
          serverStatus.appendChild(tail);
        }
        var ours = sp.state === "starting" || sp.state === "ready";
        startBtn.disabled = ours;
        startBtn.style.opacity = ours ? "0.5" : "1";
        stopBtn.disabled = !ours;
        stopBtn.style.opacity = ours ? "1" : "0.5";
      }
      function pollServer() {
        if (state.pollTimer) return;
        state.pollCount = 0;
        state.pollTimer = window.setInterval(function () {
          state.pollCount += 1;
          api.get("/api/local-ai/server/status").then(function (r) {
            renderServerProcess(r.server_process);
            if (r.server_process.state !== "starting" ||
                state.pollCount > 75) {
              window.clearInterval(state.pollTimer);
              state.pollTimer = null;
              loadStatus();
            }
          }).catch(function () {
            window.clearInterval(state.pollTimer);
            state.pollTimer = null;
          });
        }, 1000);
      }
      function startServer() {
        /* Save first so Start uses exactly what is on screen. */
        saveServerSettings().then(function () {
          return api.post("/api/local-ai/server/start", {});
        }).then(function (r) {
          renderServerProcess(r.server_process);
          if (r.external) {
            PTOS.toast("A llama.cpp server is already running; using it.", "ok");
            loadStatus();
          } else {
            PTOS.toast("Starting llama-server…", "ok");
            pollServer();
          }
        }).catch(function (err) {
          /* Includes honest memory-refusal numbers from the server. */
          PTOS.toast(err.message, "error");
          serverStatus.textContent = "";
          serverStatus.appendChild(note("Start refused: " + err.message, "error"));
          loadStatus();
        });
      }
      function stopServer() {
        api.post("/api/local-ai/server/stop", {}).then(function (r) {
          renderServerProcess(r.server_process);
          PTOS.toast(r.stopped ? "llama-server stopped."
            : r.server_process.reason, r.stopped ? "ok" : "warn");
          loadStatus();
        }).catch(function (err) { PTOS.toast(err.message, "error"); });
      }
      function discoveryRow(item, kind) {
        var row = box();
        row.style.padding = "8px 10px";
        row.appendChild(note(item.path + "  (" + fmtSize(item.size_bytes) + ")"));
        row.appendChild(btn("Select / اختيار", function () {
          var body = {};
          if (kind === "exe") {
            exeIn.value = item.path;
            body.llama_server_path = item.path;
          } else {
            modelIn.value = item.path;
            body.llama_model_path = item.path;
          }
          api.post("/api/local-ai/config", body).then(function () {
            PTOS.toast("Selected and saved: " + item.path, "ok");
            loadStatus();
          }).catch(function (err) { PTOS.toast(err.message, "error"); });
        }, true));
        return row;
      }
      function discover() {
        discoveryBox.textContent = "";
        discoveryBox.appendChild(note("Scanning (bounded) for llama-server " +
          "and .gguf files…"));
        api.post("/api/local-ai/discover", {}).then(function (r) {
          discoveryBox.textContent = "";
          discoveryBox.appendChild(heading("Discovery results / نتائج البحث"));
          discoveryBox.appendChild(note(
            "Scanned " + r.entries_scanned + " entries in " +
            r.roots_scanned.length + " folder(s)" +
            (r.truncated ? " — scan stopped at its safety cap, so " +
              "results may be incomplete; manual entry still works." : ".") +
            " " + r.note));
          if (!r.executables.length && !r.models.length) {
            discoveryBox.appendChild(note(
              "Nothing found. Type the paths manually above — discovery " +
              "is only a convenience and nothing is downloaded.", "warn"));
          }
          if (r.executables.length) {
            discoveryBox.appendChild(heading("llama-server executables"));
            r.executables.forEach(function (item) {
              discoveryBox.appendChild(discoveryRow(item, "exe"));
            });
          }
          if (r.models.length) {
            discoveryBox.appendChild(heading("Models (.gguf)"));
            r.models.forEach(function (item) {
              discoveryBox.appendChild(discoveryRow(item, "model"));
            });
          }
        }).catch(function (err) {
          discoveryBox.textContent = "";
          discoveryBox.appendChild(note(
            "Discovery failed: " + err.message +
            " Manual path entry above still works.", "error"));
        });
      }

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
      var cancelBtn = btn("Cancel / إلغاء", function () {
        if (state.abort) state.abort.abort();
      });
      cancelBtn.style.display = "none";
      var streamToggle = h("input", {});
      streamToggle.type = "checkbox";
      streamToggle.checked = true;
      var streamLabel = h("label", {}, streamToggle,
        " Stream reply / بث الرد (falls back to non-streaming if " +
        "streaming fails before any text arrives)");
      streamLabel.style.display = "block";
      streamLabel.style.marginBottom = "10px";
      var clearChatBtn = btn("Clear conversation", function () {
        state.messages = [];
        drawTranscript();
      });
      chatBox.appendChild(heading("Chat"));
      chatBox.appendChild(transcript);
      chatBox.appendChild(field("Message", chatIn));
      chatBox.appendChild(streamLabel);
      chatBox.appendChild(sendBtn);
      chatBox.appendChild(cancelBtn);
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
        cancelBtn.style.display = state.sending && state.abort ? "" : "none";
      }
      function fetchCsrf(force) {
        if (state.csrf && !force) return Promise.resolve(state.csrf);
        return fetch("/api/session", { headers: { "Accept": "application/json" } })
          .then(function (res) { return res.json(); })
          .then(function (data) {
            state.csrf = data && data.csrf_token ? data.csrf_token : null;
            return state.csrf;
          });
      }
      /* Streaming via fetch + ReadableStream (EventSource cannot send the
         CSRF header or POST). Tokens are appended with textContent only.
         Resolves with the full reply; rejects with err.partial set when
         some text already arrived, err.cancelled when the user aborted. */
      function streamChat(liveText) {
        var partial = "";
        function attempt(retried) {
          return fetchCsrf(retried).then(function (token) {
            state.abort = window.AbortController ? new AbortController() : null;
            refreshSendState();
            return fetch("/api/local-ai/chat/stream", {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "X-PTOS-CSRF": token || ""
              },
              body: JSON.stringify({ messages: state.messages }),
              signal: state.abort ? state.abort.signal : undefined
            });
          }).then(function (res) {
            if (res.status === 403 && !retried) {
              state.csrf = null;
              return attempt(true);
            }
            if (!res.ok || !res.body || !res.body.getReader) {
              return res.text().then(function (text) {
                var message = "Streaming failed (HTTP " + res.status + ").";
                try {
                  var data = JSON.parse(text);
                  if (data && data.error) message = data.error;
                } catch (e) { /* keep the HTTP message */ }
                throw new Error(message);
              });
            }
            var reader = res.body.getReader();
            var decoder = new TextDecoder();
            var buffer = "";
            function handleFrame(frameText) {
              frameText.split("\n").forEach(function (line) {
                if (line.indexOf("data:") !== 0) return;
                var payload = line.slice(5).trim();
                if (!payload || payload === "[DONE]") return;
                var data;
                try { data = JSON.parse(payload); } catch (e) { return; }
                if (typeof data === "string") {
                  partial += data;
                  liveText.textContent += data;
                } else if (data && data.error) {
                  var err = new Error(data.error);
                  err.partial = partial;
                  throw err;
                } else if (data && typeof data.token === "string") {
                  partial += data.token;
                  liveText.textContent += data.token;
                }
              });
            }
            function pump() {
              return reader.read().then(function (chunk) {
                if (chunk.done) {
                  if (buffer.trim()) handleFrame(buffer);
                  return partial;
                }
                buffer += decoder.decode(chunk.value, { stream: true });
                var idx;
                while ((idx = buffer.indexOf("\n\n")) >= 0) {
                  handleFrame(buffer.slice(0, idx));
                  buffer = buffer.slice(idx + 2);
                }
                return pump();
              });
            }
            return pump();
          }).catch(function (err) {
            if (err && err.name === "AbortError") {
              var cancelled = new Error("Cancelled.");
              cancelled.cancelled = true;
              cancelled.partial = partial;
              throw cancelled;
            }
            if (err && err.partial === undefined) err.partial = partial;
            throw err;
          });
        }
        return attempt(false);
      }
      function classicChat() {
        return api.post("/api/local-ai/chat", { messages: state.messages })
          .then(function (r) { return r.reply; });
      }
      function send() {
        var text = chatIn.value.trim();
        if (!text || state.sending) return;
        state.messages.push({ role: "user", content: text });
        chatIn.value = "";
        state.sending = true;
        refreshSendState();
        var useStream = streamToggle.checked &&
          typeof window.fetch === "function" && !!window.TextDecoder;
        var liveText = null;
        if (useStream) {
          var live = note("", "ok");
          live.appendChild(h("span", {}, "Local model: "));
          liveText = h("span", {});
          live.appendChild(liveText);
          drawTranscript(live);
        } else {
          drawTranscript(note(
            "Waiting for the local model… (one heavy job at a time)"));
        }
        var work = useStream ? streamChat(liveText) : classicChat();
        work.catch(function (err) {
          /* Automatic fallback: streaming failed before any text arrived
             and the user did not cancel -> retry non-streaming once. */
          if (useStream && !err.cancelled && !err.partial) {
            drawTranscript(note(
              "Streaming failed (" + err.message + "); retrying " +
              "non-streaming…", "warn"));
            return classicChat();
          }
          throw err;
        }).then(function (reply) {
          state.messages.push({ role: "assistant", content: reply });
          drawTranscript();
          loadHistory();
        }).catch(function (err) {
          if (err.cancelled) {
            if (err.partial) {
              state.messages.push({ role: "assistant", content: err.partial });
            }
            drawTranscript(note(
              "Cancelled. " + (err.partial
                ? "The partial reply above was kept in this conversation " +
                  "but not saved to history."
                : "No reply text had arrived."), "warn"));
            return;
          }
          /* Keep the user message; show the honest failure, and re-check
             status (503 unavailable / 409 memory or busy). */
          if (err.partial) {
            state.messages.push({ role: "assistant", content: err.partial });
          }
          drawTranscript(note("Chat failed: " + err.message, "error"));
          PTOS.toast(err.message, "error");
          loadStatus();
        }).then(function () {
          state.sending = false;
          state.abort = null;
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
          [[exeIn, s.config.llama_server_path || ""],
           [modelIn, s.config.llama_model_path || ""],
           [ctxIn, s.config.llama_context_size],
           [threadsIn, s.config.llama_threads],
           [portIn, s.config.llama_port]].forEach(function (pair) {
            if (document.activeElement !== pair[0]) pair[0].value = pair[1];
          });
          renderServerProcess(s.server_process);
          if (s.server_process && s.server_process.state === "starting") {
            pollServer();
          }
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

      renderServerProcess({
        state: "stopped", pid: null, port: null, external: false,
        reason: "Loading server state…", stderr_tail: null
      });
      refreshSendState();
      drawTranscript();
      loadStatus();
      loadHistory();
    }
  });
})();
