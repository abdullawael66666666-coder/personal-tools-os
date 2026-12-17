/* Medical Study Studio: lectures+sources+marks, flashcards, exam tutor,
   analytics, mind map. Source-only explanations; honest empty/error states.
   DOM built only via PTOS.h (textContent) — never innerHTML with user data. */
(function () {
  "use strict";
  var h = PTOS.h;

  function btn(label, cls, onClick) {
    var b = h("button", { "class": cls || "btn", type: "button" }, label);
    b.addEventListener("click", onClick);
    return b;
  }
  function input(placeholder, type) {
    var i = h("input", { "class": "input", type: type || "text", placeholder: placeholder || "" });
    i.type = type || "text"; i.placeholder = placeholder || "";
    return i;
  }
  function area(placeholder, rows) {
    var t = h("textarea", { "class": "input textarea", rows: String(rows || 4), placeholder: placeholder || "" });
    t.rows = rows || 4; t.placeholder = placeholder || "";
    t.style.cssText = "width:100%;box-sizing:border-box";
    return t;
  }
  function field(labelText, control) {
    var wrap = h("label", { "class": "field" });
    wrap.style.cssText = "display:flex;flex-direction:column;gap:4px;flex:1;min-width:160px";
    wrap.appendChild(h("span", null, labelText));
    wrap.appendChild(control);
    return wrap;
  }
  function row() {
    var r = h("div", { "class": "row" });
    r.style.cssText = "display:flex;gap:.6rem;flex-wrap:wrap;align-items:flex-end;margin:.5rem 0";
    Array.prototype.slice.call(arguments).forEach(function (c) { if (c) r.appendChild(c); });
    return r;
  }
  function card(title) {
    var c = h("section", { "class": "card" });
    c.style.cssText = "margin:0 0 1rem;padding:1rem";
    if (title) c.appendChild(h("h3", { "class": "section-title" }, title));
    return c;
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function pct(v) { return v === null || v === undefined ? "—" : Math.round(v * 100) + "%"; }
  function enc(id) { return encodeURIComponent(id); }

  PTOS.registerScreen({
    id: "medical",
    title: "Medical Study Studio",
    titleAr: "استوديو الدراسة الطبية",
    group: "study",
    render: function (el, api) {
      clear(el);
      var state = { lectures: [], lectureId: null, tab: "lectures", attempt: null };

      el.appendChild(h("h2", { "class": "page-title" }, "Medical Study Studio"));
      el.appendChild(h("p", { "class": "muted page-sub" },
        "Lectures with immediately-attached sources, spaced-repetition flashcards, " +
        "a snapshotted exam tutor, measured analytics, and mind maps. " +
        "Explanations are extractive and source-only — never invented."));

      var tabsBar = h("div", { "class": "tabs", role: "tablist" });
      var panel = h("div", { "class": "tab-panel" });
      el.appendChild(tabsBar);
      el.appendChild(panel);

      var TABS = [
        ["lectures", "Lectures"], ["flashcards", "Flashcards"],
        ["exam", "Exam tutor"], ["mistakes", "Mistakes"],
        ["cram", "Cram"], ["glossary", "Glossary"],
        ["feynman", "Feynman"], ["analytics", "Analytics"],
        ["mindmap", "Mind map"]
      ];
      function showTab(name) {
        state.tab = name;
        clear(tabsBar);
        TABS.forEach(function (t) {
          var b = h("button", {
            "class": "tab" + (t[0] === name ? " active" : ""), type: "button",
            role: "tab", "aria-selected": t[0] === name ? "true" : "false"
          }, t[1]);
          b.addEventListener("click", function () { showTab(t[0]); });
          tabsBar.appendChild(b);
        });
        clear(panel);
        ({ lectures: lecturesTab, flashcards: flashcardsTab, exam: examTab,
           mistakes: mistakesTab, cram: cramTab, glossary: glossaryTab,
           feynman: feynmanTab, analytics: analyticsTab,
           mindmap: mindmapTab })[name]();
      }

      function loadLectures() {
        return api.get("/api/medical/lectures").then(function (data) {
          state.lectures = data.lectures || [];
          if (!state.lectureId && state.lectures.length) {
            state.lectureId = state.lectures[0].id;
          }
          return state.lectures;
        });
      }
      function lectureSelect(allowNone) {
        var sel = h("select", { "class": "input" });
        if (allowNone) sel.appendChild(h("option", { value: "" }, "(no lecture)"));
        state.lectures.forEach(function (lec) {
          var o = h("option", { value: lec.id }, lec.title);
          if (lec.id === state.lectureId) o.selected = true;
          sel.appendChild(o);
        });
        sel.value = state.lectureId || "";
        return sel;
      }

      /* ---------------- Lectures ---------------- */
      function lecturesTab() {
        var createCard = card("New lecture");
        var titleIn = input("Lecture title (required)");
        var subjectIn = input("Subject / module");
        var createMsg = h("p", { "class": "muted", role: "status" });
        createCard.appendChild(row(field("Title", titleIn), field("Subject", subjectIn),
          btn("Create lecture", "btn btn-primary", function () {
            if (!titleIn.value.trim()) { createMsg.textContent = "A title is required."; return; }
            api.post("/api/medical/lectures",
              { title: titleIn.value.trim(), subject: subjectIn.value.trim() })
              .then(function (data) {
                state.lectureId = data.lecture.id;
                PTOS.toast("Lecture created.", "ok");
          /* ---------------- Mistakes / teach-me ---------------- */
      function mistakesTab() {
        var teachCard = card("Teach me my mistakes · علّمني أخطائي");
        teachCard.appendChild(h("p", { "class": "muted small" },
          "Unresolved mistakes, most repeats first. Explanations come from " +
          "the question snapshot; excerpts are copied from attached lecture " +
          "sources when a match exists — nothing is invented."));
        var teachBox = h("div", null);
        teachCard.appendChild(teachBox);
        panel.appendChild(teachCard);

        var listCard = card("Mistake notebook · دفتر الأخطاء");
        var listBox = h("div", null);
        listCard.appendChild(listBox);
        panel.appendChild(listCard);

        var manualCard = card("Add a mistake manually");
        var mStem = area("Question", 2);
        var mYours = input("Your answer");
        var mCorrect = input("Correct answer (required)");
        var mTopic = input("Topic / lecture");
        var mExpl = input("Explanation (optional)");
        manualCard.appendChild(mStem);
        manualCard.appendChild(row(field("Your answer", mYours),
          field("Correct answer", mCorrect), field("Topic", mTopic),
          field("Explanation", mExpl),
          btn("Add mistake", "btn btn-primary", function () {
            if (!mStem.value.trim() || !mCorrect.value.trim()) {
              PTOS.toast("Question and correct answer are required.", "warn");
              return;
            }
            api.post("/api/medical/mistakes", {
              stem: mStem.value.trim(), your_answer: mYours.value.trim(),
              correct_answer: mCorrect.value.trim(), topic: mTopic.value.trim(),
              explanation: mExpl.value.trim()
            }).then(function (data) {
              PTOS.toast(data.deduplicated ?
                "Already in the notebook — repeat counted." : "Mistake added.", "ok");
              showTab("mistakes");
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          })));
        panel.appendChild(manualCard);

        function mistakeLine(m, teach) {
          var box = h("div", { "class": "card" });
          box.style.cssText = "margin:.6rem 0;padding:.8rem";
          box.appendChild(h("p", null, m.stem));
          box.appendChild(h("p", { "class": "muted small" },
            (m.topic || "(no topic)") + " · missed " + m.times_missed +
            " time(s)" + (m.last_missed_at ?
              " · last " + api.fmtDate(m.last_missed_at) : "") +
            (m.resolved ? " · resolved" : "") +
            (m.reviewed_at ? " · reviewed " + api.fmtDate(m.reviewed_at) : "")));
          if (m.your_answer) box.appendChild(h("p", null, "Your answer: " + m.your_answer));
          box.appendChild(h("p", null, "Correct answer: " + m.correct_answer));
          if (m.explanation) box.appendChild(h("p", { "class": "muted" },
            "Explanation: " + m.explanation));
          if (teach && m.source_excerpt) {
            var q = h("blockquote", null);
            q.style.cssText = "margin:.5rem 0;padding:.5rem .8rem;border-inline-start:3px solid var(--accent,#888)";
            q.appendChild(h("p", null, m.source_excerpt.text));
            q.appendChild(h("footer", { "class": "muted small" },
              "— " + m.source_excerpt.source_title +
              (m.source_excerpt.lecture_title ?
                " (" + m.source_excerpt.lecture_title + ")" : "")));
            box.appendChild(q);
          } else if (teach) {
            box.appendChild(h("p", { "class": "muted small" },
              "No matching excerpt in attached lecture sources."));
          }
          var actions = row();
          if (teach) actions.appendChild(btn("Mark reviewed", "btn btn-sm", function () {
            api.post("/api/medical/mistakes/" + enc(m.id) + "/reviewed", {})
              .then(function () { PTOS.toast("Marked reviewed (not resolved).", "ok"); showTab("mistakes"); })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          actions.appendChild(btn(m.resolved ? "Reopen" : "Resolve", "btn btn-sm", function () {
            api.post("/api/medical/mistakes/" + enc(m.id) +
              (m.resolved ? "/reopen" : "/resolve"), {})
              .then(function () { showTab("mistakes"); })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          actions.appendChild(btn("Delete", "btn btn-sm btn-danger", function () {
            api.del("/api/medical/mistakes/" + enc(m.id))
              .then(function () { showTab("mistakes"); })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          box.appendChild(actions);
          return box;
        }

        api.loading(teachBox, "Loading teach-me list…");
        api.get("/api/medical/mistakes/teach").then(function (data) {
          clear(teachBox);
          teachBox.appendChild(h("p", { "class": "muted small" }, data.note));
          if (!data.items.length) {
            api.empty(teachBox, "No unresolved mistakes. Wrong answers from submitted attempts land here automatically.");
            return;
          }
          data.items.forEach(function (m) { teachBox.appendChild(mistakeLine(m, true)); });
        }).catch(function (err) { api.errorBox(teachBox, err, mistakesTab); });

        api.loading(listBox, "Loading mistake notebook…");
        api.get("/api/medical/mistakes").then(function (data) {
          clear(listBox);
          listBox.appendChild(h("p", { "class": "muted small" }, data.note));
          if (data.by_topic.length) {
            listBox.appendChild(h("h4", null, "By topic"));
            data.by_topic.forEach(function (g) {
              listBox.appendChild(h("p", null,
                (g.topic || "(no topic)") + ": " + g.unresolved +
                " unresolved / " + g.total + " total · " +
                g.total_misses + " miss(es)"));
            });
          }
          if (!data.mistakes.length) {
            api.empty(listBox, "Notebook is empty.");
            return;
          }
          data.mistakes.forEach(function (m) { listBox.appendChild(mistakeLine(m, false)); });
        }).catch(function (err) { api.errorBox(listBox, err, mistakesTab); });
      }

      /* ---------------- Cram mode ---------------- */
      function cramTab() {
        var box = h("div", null);
        panel.appendChild(box);
        api.loading(box, "Building cram plan…");
        api.get("/api/medical/cram").then(function (data) {
          clear(box);
          var head = card("Cram mode · وضع المراجعة السريعة");
          head.appendChild(h("p", { "class": "notice notice-warn" },
            "This is a " + data.label + "."));
          head.appendChild(h("p", null,
            data.counts.unresolved_mistakes + " unresolved mistake(s) · " +
            data.counts.due_flashcards + " due flashcard(s) · " +
            data.counts.weak_topics + " weak topic(s) (measured accuracy < 70%)"));
          head.appendChild(h("p", { "class": "muted" },
            "Estimated items: " + data.estimated_items +
            " · estimated time ≈ " + data.estimated_minutes + " min (" +
            data.estimated_minutes_basis + ")"));
          box.appendChild(head);
          if (!data.plan.length) {
            api.empty(box, "Nothing to cram: no due cards, no unresolved mistakes, no measured weak topics yet.");
            return;
          }
          var planCard = card("Prioritized plan (mistakes → due cards → weak topics)");
          data.plan.forEach(function (p, i) {
            planCard.appendChild(h("p", null,
              (i + 1) + ". [" + p.kind.replace("_", " ") + "] " + p.title +
              (p.topic ? " · " + p.topic : "") + " — " + p.why));
          });
          box.appendChild(planCard);
          box.appendChild(row(
            btn("Review mistakes", "btn", function () { showTab("mistakes"); }),
            btn("Review flashcards", "btn", function () { showTab("flashcards"); }),
            btn("Interleaved practice", "btn btn-primary", function () { showTab("exam"); })));
        }).catch(function (err) { api.errorBox(box, err, cramTab); });
      }

      /* ---------------- Glossary ---------------- */
      function glossaryTab() {
        var box = h("div", null);
        panel.appendChild(box);
        api.loading(box, "Loading lectures…");
        loadLectures().then(function (lectures) {
          clear(box);
          var extractCard = card("Glossary · المسرد");
          extractCard.appendChild(h("p", { "class": "muted small" },
            "Candidates are extracted from attached source sentences and stay " +
            "pending until you approve/edit them. Definitions are copied from " +
            "the source excerpt or written by you — never invented."));
          var selBox = h("div", null);
          var extractMsg = h("p", { "class": "muted", role: "status" });
          if (lectures.length) {
            var sel = lectureSelect(false);
            sel.addEventListener("change", function () {
              state.lectureId = sel.value; showTab("glossary");
            });
            selBox.appendChild(field("Lecture", sel));
            extractCard.appendChild(row(selBox,
              btn("Extract candidates from sources", "btn btn-primary", function () {
                api.loading(extractMsg, "Extracting…");
                api.post("/api/medical/lectures/" + enc(state.lectureId) +
                  "/glossary/extract", {})
                  .then(function (data) {
                    extractMsg.textContent = data.candidates_found +
                      " candidate(s) found · " + data.created_pending +
                      " new pending · " + data.skipped_existing +
                      " already known. " + data.note;
                    loadPending(); loadApproved("");
                  })
                  .catch(function (err) { extractMsg.textContent = err.message; });
              })));
          } else {
            extractCard.appendChild(h("p", { "class": "muted" },
              "Create a lecture with sources first to extract terms."));
          }
          extractCard.appendChild(extractMsg);
          box.appendChild(extractCard);

          var pendingCard = card("Pending candidates (approve / edit / reject)");
          var pendingBox = h("div", null);
          pendingCard.appendChild(pendingBox);
          box.appendChild(pendingCard);

          var approvedCard = card("Approved glossary");
          var searchIn = input("Search term or definition…");
          var approvedBox = h("div", null);
          approvedCard.appendChild(row(field("Search", searchIn),
            btn("Search", "btn", function () { loadApproved(searchIn.value.trim()); })));
          var manTerm = input("Term");
          var manDef = input("Definition (your words)");
          approvedCard.appendChild(row(field("Add term manually", manTerm),
            field("Definition", manDef),
            btn("Add approved term", "btn", function () {
              if (!manTerm.value.trim()) { PTOS.toast("Term is required.", "warn"); return; }
              api.post("/api/medical/glossary", {
                term: manTerm.value.trim(), definition: manDef.value.trim(),
                lecture_id: state.lectureId || null
              }).then(function () {
                manTerm.value = ""; manDef.value = ""; loadApproved("");
              }).catch(function (err) { PTOS.toast(err.message, "error"); });
            })));
          approvedCard.appendChild(approvedBox);
          box.appendChild(approvedCard);

          function loadPending() {
            api.loading(pendingBox, "Loading pending candidates…");
            var url = "/api/medical/glossary?status=pending" +
              (state.lectureId ? "&lecture_id=" + enc(state.lectureId) : "");
            api.get(url).then(function (data) {
              clear(pendingBox);
              if (!data.terms.length) {
                api.empty(pendingBox, "No pending candidates. Extract from a lecture's sources above.");
                return;
              }
              data.terms.forEach(function (t) {
                var line = h("div", { "class": "card" });
                line.style.cssText = "margin:.6rem 0;padding:.8rem";
                line.appendChild(h("strong", null, t.term));
                if (t.excerpt) line.appendChild(h("p", { "class": "muted small" },
                  "Source: “" + t.excerpt + "”" +
                  (t.source_title ? " — " + t.source_title : "")));
                var defIn = area("Definition (from source, or write your own)", 2);
                defIn.value = t.definition || "";
                line.appendChild(defIn);
                line.appendChild(row(
                  btn("Approve", "btn btn-sm btn-primary", function () {
                    api.post("/api/medical/glossary/" + enc(t.id) + "/approve",
                      { definition: defIn.value.trim() })
                      .then(function () { loadPending(); loadApproved(""); })
                      .catch(function (err) { PTOS.toast(err.message, "error"); });
                  }),
                  btn("Reject", "btn btn-sm", function () {
                    api.post("/api/medical/glossary/" + enc(t.id),
                      { status: "rejected" })
                      .then(loadPending)
                      .catch(function (err) { PTOS.toast(err.message, "error"); });
                  })));
                pendingBox.appendChild(line);
              });
            }).catch(function (err) { api.errorBox(pendingBox, err, loadPending); });
          }
          function loadApproved(q) {
            api.loading(approvedBox, "Loading glossary…");
            api.get("/api/medical/glossary?status=approved" +
              (q ? "&search=" + encodeURIComponent(q) : ""))
              .then(function (data) {
                clear(approvedBox);
                if (!data.terms.length) {
                  api.empty(approvedBox, q ? "No approved terms match." :
                    "No approved terms yet.");
                  return;
                }
                data.terms.forEach(function (t) {
                  var line = h("div", null);
                  line.style.cssText = "display:flex;gap:.6rem;align-items:flex-start;flex-wrap:wrap;padding:.3rem 0";
                  line.appendChild(h("strong", null, t.term));
                  line.appendChild(h("span", null, t.definition || "(no definition yet)"));
                  if (t.source_title) line.appendChild(h("span",
                    { "class": "muted small" }, "— " + t.source_title));
                  line.appendChild(btn("Delete", "btn btn-sm", function () {
                    api.del("/api/medical/glossary/" + enc(t.id))
                      .then(function () { loadApproved(q); })
                      .catch(function (err) { PTOS.toast(err.message, "error"); });
                  }));
                  approvedBox.appendChild(line);
                });
              }).catch(function (err) { api.errorBox(approvedBox, err, function () { loadApproved(q); }); });
          }
          loadPending();
          loadApproved("");
        }).catch(function (err) { api.errorBox(box, err, glossaryTab); });
      }

      /* ---------------- Feynman explain ---------------- */
      function feynmanTab() {
        var box = h("div", null);
        panel.appendChild(box);
        api.loading(box, "Loading lectures…");
        loadLectures().then(function (lectures) {
          clear(box);
          if (!lectures.length) {
            api.empty(box, "Create a lecture with attached sources first — Feynman mode is source-only.");
            return;
          }
          var head = card("Feynman explain mode · اشرح بنفسك");
          head.appendChild(h("p", { "class": "muted small" },
            "Source-only scaffold: key points are copied from attached sources " +
            "with citations. The system generates no medical facts here — the " +
            "explanation you write is your own."));
          var sel = lectureSelect(false);
          sel.addEventListener("change", function () {
            state.lectureId = sel.value; showTab("feynman");
          });
          var topicIn = input("Topic (optional, blank = whole lecture)");
          var scaffoldBox = h("div", null);
          head.appendChild(row(field("Lecture", sel), field("Topic", topicIn),
            btn("Build scaffold", "btn btn-primary", function () {
              api.loading(scaffoldBox, "Extracting key points from sources…");
              api.post("/api/medical/lectures/" + enc(state.lectureId) + "/feynman",
                { topic: topicIn.value.trim() })
                .then(function (data) {
                  clear(scaffoldBox);
                  scaffoldBox.appendChild(h("p", { "class": "muted" }, data.message));
                  if (data.key_points.length) {
                    scaffoldBox.appendChild(h("h4", null, "Key points (from source)"));
                    data.key_points.forEach(function (p) {
                      var q = h("blockquote", null);
                      q.style.cssText = "margin:.5rem 0;padding:.5rem .8rem;border-inline-start:3px solid var(--accent,#888)";
                      q.appendChild(h("p", null, p.text));
                      q.appendChild(h("footer", { "class": "muted small" },
                        "— " + p.citation));
                      scaffoldBox.appendChild(q);
                    });
                  }
                  scaffoldBox.appendChild(h("h4", null, "Prompts"));
                  data.prompts.forEach(function (p) {
                    scaffoldBox.appendChild(h("p", null, "• " + p));
                  });
                  scaffoldBox.appendChild(h("h4", null, "Gaps checklist"));
                  data.gaps_checklist.forEach(function (g) {
                    scaffoldBox.appendChild(h("p", null, "☐ " + g));
                  });
                })
                .catch(function (err) { api.errorBox(scaffoldBox, err); });
            })));
          head.appendChild(scaffoldBox);
          box.appendChild(head);

          var writeCard = card("Your explanation");
          var explIn = area("Explain it simply, in your own words…", 6);
          var ratingSel = h("select", { "class": "input" });
          ratingSel.appendChild(h("option", { value: "" }, "(no self-rating)"));
          [1, 2, 3, 4, 5].forEach(function (r) {
            ratingSel.appendChild(h("option", { value: String(r) },
              r + " / 5"));
          });
          var savedBox = h("div", null);
          writeCard.appendChild(explIn);
          writeCard.appendChild(row(field("Self-rating", ratingSel),
            btn("Save explanation", "btn btn-primary", function () {
              if (!explIn.value.trim()) {
                PTOS.toast("Write your explanation first.", "warn"); return;
              }
              var body = { topic: topicIn.value.trim(),
                           explanation: explIn.value.trim() };
              if (ratingSel.value) body.self_rating = parseInt(ratingSel.value, 10);
              api.post("/api/medical/lectures/" + enc(state.lectureId) +
                "/feynman/explanations", body)
                .then(function () {
                  PTOS.toast("Explanation saved.", "ok");
                  explIn.value = ""; loadSaved();
                })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            })));
          writeCard.appendChild(savedBox);
          box.appendChild(writeCard);

          function loadSaved() {
            api.get("/api/medical/lectures/" + enc(state.lectureId) +
              "/feynman/explanations").then(function (data) {
              clear(savedBox);
              if (!data.explanations.length) {
                savedBox.appendChild(h("p", { "class": "muted small" },
                  "No saved explanations for this lecture yet."));
                return;
              }
              savedBox.appendChild(h("h4", null, "Saved explanations"));
              data.explanations.forEach(function (e) {
                savedBox.appendChild(h("p", null,
                  api.fmtDate(e.created_at) +
                  (e.topic ? " · " + e.topic : "") +
                  (e.self_rating ? " · self-rating " + e.self_rating + "/5" : "") +
                  " — " + e.explanation));
              });
            }).catch(function (err) { api.errorBox(savedBox, err, loadSaved); });
          }
          loadSaved();
        }).catch(function (err) { api.errorBox(box, err, feynmanTab); });
      }

      showTab("lectures");
              })
              .catch(function (err) { createMsg.textContent = err.message; });
          })));
        createCard.appendChild(createMsg);
        panel.appendChild(createCard);

        var listCard = card("Lectures");
        var listBox = h("div", null);
        listCard.appendChild(listBox);
        panel.appendChild(listCard);
        var detail = h("div", null);
        panel.appendChild(detail);

        api.loading(listBox, "Loading lectures…");
        loadLectures().then(function (lectures) {
          clear(listBox);
          if (!lectures.length) {
            api.empty(listBox, "No lectures yet. Create your first one above.");
            return;
          }
          lectures.forEach(function (lec) {
            var line = h("div", { "class": "row" });
            line.style.cssText = "display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;padding:.35rem 0";
            line.appendChild(h("strong", null, lec.title));
            if (lec.subject) line.appendChild(h("span", { "class": "badge" }, lec.subject));
            line.appendChild(h("span", { "class": "muted small" },
              lec.source_count + " source(s) · " + lec.mark_count + " mark(s) · " +
              lec.flashcard_count + " card(s) · " + lec.mind_node_count + " node(s)"));
            line.appendChild(btn(lec.id === state.lectureId ? "Selected" : "Open",
              "btn btn-sm", function () {
                state.lectureId = lec.id; showTab("lectures");
              }));
            line.appendChild(btn("Delete", "btn btn-sm btn-danger", function () {
              api.del("/api/medical/lectures/" + enc(lec.id)).then(function () {
                if (state.lectureId === lec.id) state.lectureId = null;
                PTOS.toast("Lecture deleted.", "ok"); showTab("lectures");
              }).catch(function (err) { PTOS.toast(err.message, "error"); });
            }));
            listBox.appendChild(line);
          });
          if (state.lectureId) lectureDetail(detail, state.lectureId);
        }).catch(function (err) { api.errorBox(listBox, err, lecturesTab); });
      }

      function lectureDetail(detail, lectureId) {
        clear(detail);
        var base = "/api/medical/lectures/" + enc(lectureId);

        /* sources */
        var srcCard = card("Sources (attached immediately — no separate Save step)");
        var srcTitle = input("Source title");
        var srcText = area("Paste source text here…", 5);
        var srcDoc = input("…or document_id from Document Intelligence");
        var srcMsg = h("p", { "class": "muted", role: "status" });
        var srcList = h("div", null);
        srcCard.appendChild(row(field("Title", srcTitle), field("Document ID", srcDoc)));
        srcCard.appendChild(srcText);
        srcCard.appendChild(row(btn("Attach source now", "btn btn-primary", function () {
          var body = { title: srcTitle.value.trim(), text: srcText.value,
                       document_id: srcDoc.value.trim() || null };
          if (!body.text.trim() && !body.document_id) {
            srcMsg.textContent = "Provide source text and/or a document ID.";
            return;
          }
          api.post(base + "/sources", body).then(function () {
            PTOS.toast("Source attached and saved.", "ok");
            srcText.value = ""; srcTitle.value = ""; srcDoc.value = "";
            loadSources();
          }).catch(function (err) { srcMsg.textContent = err.message; });
        })));
        srcCard.appendChild(srcMsg);
        srcCard.appendChild(srcList);
        detail.appendChild(srcCard);

        function loadSources() {
          api.loading(srcList, "Loading sources…");
          api.get(base + "/sources").then(function (data) {
            clear(srcList);
            if (!data.sources.length) {
              api.empty(srcList, "No sources attached yet.");
              return;
            }
            data.sources.forEach(function (s) {
              var line = h("div", null);
              line.style.cssText = "display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;padding:.3rem 0";
              line.appendChild(h("strong", null, s.title));
              line.appendChild(h("span", { "class": "muted small" },
                s.char_count + " chars" + (s.document_id ? " · doc " + s.document_id : "")));
              line.appendChild(btn("Detach", "btn btn-sm", function () {
                api.del(base + "/sources/" + enc(s.id)).then(loadSources)
                  .catch(function (err) { PTOS.toast(err.message, "error"); });
              }));
              srcList.appendChild(line);
              if (s.preview) srcList.appendChild(h("p", { "class": "muted small" }, s.preview));
            });
          }).catch(function (err) { api.errorBox(srcList, err, loadSources); });
        }
        loadSources();

        /* headings / marks */
        var markCard = card("Headings & marks");
        var markTitle = input("Heading / mark title");
        var markKind = h("select", { "class": "input" });
        ["heading", "mark", "note", "question", "exam_point"].forEach(function (k) {
          markKind.appendChild(h("option", { value: k }, k));
        });
        var markNote = input("Note (optional)");
        var markList = h("div", null);
        markCard.appendChild(row(field("Title", markTitle), field("Kind", markKind),
          field("Note", markNote),
          btn("Add", "btn", function () {
            if (!markTitle.value.trim()) { PTOS.toast("Mark title is required.", "warn"); return; }
            api.post(base + "/marks", { title: markTitle.value.trim(),
              kind: markKind.value, note: markNote.value.trim() })
              .then(function () { markTitle.value = ""; markNote.value = ""; loadMarks(); })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          })));
        markCard.appendChild(markList);
        detail.appendChild(markCard);

        function loadMarks() {
          api.loading(markList, "Loading marks…");
          api.get(base + "/marks").then(function (data) {
            clear(markList);
            if (!data.marks.length) { api.empty(markList, "No headings or marks yet."); return; }
            data.marks.forEach(function (m) {
              var line = h("div", null);
              line.style.cssText = "display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;padding:.3rem 0";
              line.appendChild(h("span", { "class": "badge" }, m.kind));
              line.appendChild(h("strong", null, m.title));
              if (m.note) line.appendChild(h("span", { "class": "muted" }, m.note));
              line.appendChild(btn("Delete", "btn btn-sm", function () {
                api.del(base + "/marks/" + enc(m.id)).then(loadMarks)
                  .catch(function (err) { PTOS.toast(err.message, "error"); });
              }));
              markList.appendChild(line);
            });
          }).catch(function (err) { api.errorBox(markList, err, loadMarks); });
        }
        loadMarks();

        /* source-only explain */
        var exCard = card("Explain from attached sources only");
        var queryIn = input("Ask about a term in the attached source text…");
        var exOut = h("div", null);
        exCard.appendChild(row(field("Query", queryIn),
          btn("Explain (source-only)", "btn btn-primary", function () {
            if (!queryIn.value.trim()) return;
            api.loading(exOut, "Searching attached sources…");
            api.post(base + "/explain", { query: queryIn.value.trim() })
              .then(function (data) {
                clear(exOut);
                exOut.appendChild(h("p", { "class": "muted" }, data.message));
                if (!data.found) {
                  exOut.appendChild(h("p", { "class": "notice notice-warn" },
                    "No matching passage in the attached source(s). " +
                    "Nothing was invented from outside knowledge."));
                  return;
                }
                data.extracts.forEach(function (ex) {
                  var q = h("blockquote", null);
                  q.style.cssText = "margin:.5rem 0;padding:.5rem .8rem;border-inline-start:3px solid var(--accent,#888)";
                  q.appendChild(h("p", null, ex.text));
                  q.appendChild(h("footer", { "class": "muted small" },
                    "— " + ex.source_title));
                  exOut.appendChild(q);
                });
              })
              .catch(function (err) { api.errorBox(exOut, err); });
          })));
        exCard.appendChild(exOut);
        detail.appendChild(exCard);
      }

      /* ---------------- Flashcards ---------------- */
      function flashcardsTab() {
        var statsBox = h("p", { "class": "muted", role: "status" }, "Loading card stats…");
        panel.appendChild(statsBox);
        api.get("/api/medical/flashcards/stats").then(function (data) {
          var s = data.stats;
          statsBox.textContent = s.total + " card(s) · " + s.due + " due · " +
            s.new + " new · " + s.mature + " mature · avg ease " +
            (s.avg_ease === null ? "—" : s.avg_ease);
        }).catch(function (err) { statsBox.textContent = err.message; });

        var createCard = card("New flashcard");
        var frontIn = area("Front (question)", 2);
        var backIn = area("Back (answer)", 2);
        var topicIn = input("Topic");
        var lecSelBox = h("div", null);
        createCard.appendChild(frontIn);
        createCard.appendChild(backIn);
        createCard.appendChild(row(field("Topic", topicIn), lecSelBox,
          btn("Add card", "btn btn-primary", function () {
            if (!frontIn.value.trim() || !backIn.value.trim()) {
              PTOS.toast("Front and back are both required.", "warn"); return;
            }
            var sel = lecSelBox.querySelector("select");
            api.post("/api/medical/flashcards", {
              front: frontIn.value.trim(), back: backIn.value.trim(),
              topic: topicIn.value.trim(),
              lecture_id: sel && sel.value ? sel.value : null
            }).then(function () {
              PTOS.toast("Card added; it is due now.", "ok"); showTab("flashcards");
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          })));
        panel.appendChild(createCard);
        loadLectures().then(function () {
          lecSelBox.appendChild(field("Lecture (optional)", lectureSelect(true)));
        }).catch(function () { /* lecture link is optional */ });

        var reviewCard = card("Review due cards");
        var reviewBox = h("div", null);
        reviewCard.appendChild(reviewBox);
        panel.appendChild(reviewCard);

        function loadDue() {
          api.loading(reviewBox, "Loading due cards…");
          api.get("/api/medical/flashcards/due").then(function (data) {
            clear(reviewBox);
            if (!data.due.length) {
              api.empty(reviewBox, "Nothing due. Come back when cards are scheduled.");
              return;
            }
            var cardNow = data.due[0];
            reviewBox.appendChild(h("p", { "class": "muted small" },
              data.count + " due · reps " + cardNow.reps +
              " · interval " + cardNow.interval_days + "d · ease " + cardNow.ease));
            reviewBox.appendChild(h("p", null, cardNow.front));
            var backBox = h("div", null);
            reviewBox.appendChild(backBox);
            reviewBox.appendChild(btn("Reveal answer", "btn", function () {
              clear(backBox);
              backBox.appendChild(h("p", null, cardNow.back));
              var grades = h("div", null);
              grades.style.cssText = "display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.5rem";
              ["again", "hard", "good", "easy"].forEach(function (g) {
                grades.appendChild(btn(g, "btn btn-sm", function () {
                  api.post("/api/medical/flashcards/" + enc(cardNow.id) + "/review",
                    { grade: g })
                    .then(function (res) {
                      PTOS.toast("Next review in " +
                        res.flashcard.interval_days + " day(s).", "ok");
                      loadDue();
                    })
                    .catch(function (err) { PTOS.toast(err.message, "error"); });
                }));
              });
              backBox.appendChild(grades);
            }));
          }).catch(function (err) { api.errorBox(reviewBox, err, loadDue); });
        }
        loadDue();

        var allCard = card("All cards");
        var allBox = h("div", null);
        allCard.appendChild(allBox);
        panel.appendChild(allCard);
        api.loading(allBox, "Loading cards…");
        api.get("/api/medical/flashcards").then(function (data) {
          clear(allBox);
          if (!data.flashcards.length) { api.empty(allBox, "No flashcards yet."); return; }
          data.flashcards.forEach(function (c) {
            var line = h("div", null);
            line.style.cssText = "display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;padding:.3rem 0";
            line.appendChild(h("strong", null, c.front));
            line.appendChild(h("span", { "class": "muted small" },
              "due " + api.fmtDate(c.due_at) + (c.topic ? " · " + c.topic : "")));
            line.appendChild(btn("Delete", "btn btn-sm", function () {
              api.del("/api/medical/flashcards/" + enc(c.id))
                .then(function () { showTab("flashcards"); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            }));
            allBox.appendChild(line);
          });
        }).catch(function (err) { api.errorBox(allBox, err, flashcardsTab); });
      }

      /* ---------------- Exam tutor ---------------- */
      function examTab() {
        var bankBox = h("p", { "class": "muted", role: "status" }, "Loading question bank…");
        panel.appendChild(bankBox);
        function refreshBank() {
          api.get("/api/medical/overview").then(function (data) {
            bankBox.textContent = data.overview.questions +
              " question(s) in bank · " + data.overview.attempts + " attempt(s) so far.";
          }).catch(function (err) { bankBox.textContent = err.message; });
        }
        refreshBank();

        var importCard = card("Import questions (JSON)");
        importCard.appendChild(h("p", { "class": "muted small" },
          "Paste a JSON array (or {\"questions\": [...]}) of " +
          "{stem, options, correct_index, explanation, topic}. Duplicates include " +
          "the correct answer; same stem/options with a different key is reported " +
          "as a conflict, blank options are rejected, and any truncation past " +
          "2000 is reported — nothing is silently dropped."));
        var importArea = area('[{"stem":"…","options":["a","b"],"correct_index":0}]', 6);
        var importOut = h("div", null);
        importCard.appendChild(importArea);
        importCard.appendChild(row(btn("Import", "btn btn-primary", function () {
          var parsed;
          try { parsed = JSON.parse(importArea.value); }
          catch (e) {
            clear(importOut);
            importOut.appendChild(h("p", { "class": "notice notice-error" },
              "Invalid JSON: " + e.message));
            return;
          }
          var questions = Array.isArray(parsed) ? parsed : parsed.questions;
          if (!Array.isArray(questions)) {
            clear(importOut);
            importOut.appendChild(h("p", { "class": "notice notice-error" },
              "Expected a JSON array or {\"questions\": [...]}."));
            return;
          }
          api.loading(importOut, "Importing…");
          api.post("/api/medical/questions/import", { questions: questions })
            .then(function (data) {
              clear(importOut);
              importOut.appendChild(h("p", null,
                "Received " + data.received + " · imported " + data.imported +
                " · duplicates " + data.duplicates +
                " · conflicts " + data.conflicts.length +
                " · rejected " + data.errors.length +
                " · truncated " + data.truncated + " (cap " + data.cap + ")"));
              data.conflicts.forEach(function (c) {
                importOut.appendChild(h("p", { "class": "notice notice-warn" },
                  "#" + c.index + " conflict: " + c.error + " — " + c.stem));
              });
              data.errors.forEach(function (e) {
                importOut.appendChild(h("p", { "class": "notice notice-error" },
                  "#" + e.index + " rejected: " + e.error));
              });
              refreshBank();
            })
            .catch(function (err) { api.errorBox(importOut, err); });
        })));
        importCard.appendChild(importOut);
        panel.appendChild(importCard);

        var attemptCard = card("Start an attempt");
        attemptCard.appendChild(h("p", { "class": "muted small" },
          "Options are shuffled and the attempt is snapshotted: later bank " +
          "edits never change its grading."));
        var topicIn = input("Topic (blank = all)");
        var countIn = input("How many questions (blank = all)", "number");
        var attemptBox = h("div", null);
        attemptCard.appendChild(row(field("Topic", topicIn), field("Count", countIn),
          btn("Start attempt", "btn btn-primary", function () {
            var body = { topic: topicIn.value.trim() };
            if (countIn.value) body.count = parseInt(countIn.value, 10);
            api.loading(attemptBox, "Preparing attempt…");
            api.post("/api/medical/attempts", body).then(function (data) {
              state.attempt = data.attempt;
              renderAttempt(attemptBox, data.attempt);
            }).catch(function (err) { api.errorBox(attemptBox, err); });
          })));
        var interleaveBox = h("div", null);
        attemptCard.appendChild(row(
          btn("Start interleaved practice (mixed topics)", "btn", function () {
            var body = {};
            if (countIn.value) body.count = parseInt(countIn.value, 10);
            api.loading(interleaveBox, "Mixing questions across topics…");
            api.post("/api/medical/practice/interleaved", body)
              .then(function (data) {
                clear(interleaveBox);
                var dist = Object.keys(data.topic_distribution).map(function (t) {
                  return (t || "(no topic)") + ": " + data.topic_distribution[t];
                }).join(" · ");
                interleaveBox.appendChild(h("p", { "class": "muted small" },
                  "Topic distribution — " + dist + ". " + data.note));
                state.attempt = data.attempt;
                renderAttempt(attemptBox, data.attempt);
              })
              .catch(function (err) { api.errorBox(interleaveBox, err); });
          })));
        attemptCard.appendChild(h("p", { "class": "muted small" },
          "Interleaved practice round-robins across topics so neighbouring " +
          "questions differ where the bank allows it; answers stay hidden " +
          "until you submit. Optionally rate your confidence per answer " +
          "(1 guessing · 2 unsure · 3 confident) for calibration analytics."));
        attemptCard.appendChild(interleaveBox);
        attemptCard.appendChild(attemptBox);
        panel.appendChild(attemptCard);

        var pastCard = card("Past attempts");
        var pastBox = h("div", null);
        pastCard.appendChild(pastBox);
        panel.appendChild(pastCard);
        api.loading(pastBox, "Loading attempts…");
        api.get("/api/medical/attempts").then(function (data) {
          clear(pastBox);
          if (!data.attempts.length) { api.empty(pastBox, "No attempts yet."); return; }
          data.attempts.forEach(function (a) {
            pastBox.appendChild(h("p", null,
              api.fmtDate(a.created_at) + " · " + a.status +
              (a.status === "submitted" ? " · score " + a.score + "/" + a.total : "") +
              (a.topic ? " · " + a.topic : "")));
          });
        }).catch(function (err) { api.errorBox(pastBox, err, examTab); });
      }

      function renderAttempt(box, attempt) {
        clear(box);
        var radios = {};
        var confidences = {};
        attempt.items.forEach(function (item, idx) {
          var q = h("fieldset", null);
          q.style.cssText = "margin:.8rem 0;padding:.8rem";
          q.appendChild(h("legend", null, "Q" + (idx + 1) +
            (item.topic ? " · " + item.topic : "")));
          q.appendChild(h("p", null, item.stem));
          radios[item.id] = [];
          item.options.forEach(function (opt, oi) {
            var label = h("label", { "class": "checkbox-row" });
            label.style.cssText = "display:flex;gap:.5rem;align-items:flex-start;padding:.25rem 0";
            var radio = h("input", { type: "radio", name: "att-" + item.id, value: String(oi) });
            radio.type = "radio"; radio.name = "att-" + item.id; radio.value = String(oi);
            radios[item.id].push(radio);
            label.appendChild(radio);
            label.appendChild(h("span", null, opt));
            q.appendChild(label);
          });
          var confSel = h("select", { "class": "input" });
          confSel.appendChild(h("option", { value: "" }, "confidence (optional)"));
          confSel.appendChild(h("option", { value: "1" }, "1 · guessing"));
          confSel.appendChild(h("option", { value: "2" }, "2 · unsure"));
          confSel.appendChild(h("option", { value: "3" }, "3 · confident"));
          confidences[item.id] = confSel;
          q.appendChild(row(field("Confidence", confSel)));
          box.appendChild(q);
        });
        box.appendChild(btn("Submit answers", "btn btn-primary", function () {
          var answers = attempt.items.map(function (item) {
            var picked = null;
            radios[item.id].forEach(function (r) {
              if (r.checked) picked = parseInt(r.value, 10);
            });
            var ans = { item_id: item.id, selected_index: picked };
            var conf = confidences[item.id];
            if (conf && conf.value) ans.confidence = parseInt(conf.value, 10);
            return ans;
          });
          api.loading(box, "Grading against the attempt snapshot…");
          api.post("/api/medical/attempts/" + enc(attempt.id) + "/submit",
            { answers: answers })
            .then(function (data) { renderResults(box, data.attempt); })
            .catch(function (err) { api.errorBox(box, err); });
        }));
      }

      function renderResults(box, attempt) {
        clear(box);
        box.appendChild(h("h4", null, "Score: " + attempt.score + " / " + attempt.total +
          " (" + pct(attempt.accuracy) + ")"));
        attempt.items.forEach(function (item, idx) {
          var q = h("div", { "class": "card" });
          q.style.cssText = "margin:.6rem 0;padding:.8rem";
          q.appendChild(h("p", null,
            (item.is_correct ? "✓ " : "✗ ") + "Q" + (idx + 1) + ". " + item.stem));
          item.options.forEach(function (opt, oi) {
            var mark = oi === item.correct_index ? " (correct answer)" :
              (oi === item.selected_index ? " (your answer)" : "");
            q.appendChild(h("p", { "class": oi === item.correct_index ? "" : "muted" },
              opt + mark));
          });
          if (item.selected_index === null) {
            q.appendChild(h("p", { "class": "muted small" }, "Left unanswered."));
          }
          if (item.explanation) {
            q.appendChild(h("p", { "class": "muted" }, "Explanation: " + item.explanation));
          }
          if (item.confidence) {
            q.appendChild(h("p", { "class": "muted small" },
              "Your confidence: " + item.confidence + " / 3" +
              (item.confidence === 3 && !item.is_correct ?
                " — confident but wrong; see the Mistakes tab." : "")));
          }
          box.appendChild(q);
        });
      }

      /* ---------------- Analytics ---------------- */
      function analyticsTab() {
        var box = h("div", null);
        panel.appendChild(box);
        api.loading(box, "Loading analytics…");
        api.get("/api/medical/analytics").then(function (data) {
          clear(box);
          var m = data.measured;
          var measured = card("Measured (counted from submitted attempts)");
          var table = h("table", { "class": "table" });
          var tbody = h("tbody", null);
          [["Questions in bank", m.bank_questions],
           ["Attempts submitted", m.attempts_submitted],
           ["Attempts in progress", m.attempts_in_progress],
           ["Items answered", m.items_answered],
           ["Items correct", m.items_correct],
           ["Measured accuracy", pct(m.accuracy)],
           ["Distinct items attempted", m.distinct_items_attempted],
           ["Bank coverage", pct(m.coverage)]].forEach(function (pair) {
            var tr = h("tr", null);
            tr.appendChild(h("th", null, pair[0]));
            tr.appendChild(h("td", null, String(pair[1])));
            tbody.appendChild(tr);
          });
          table.appendChild(tbody);
          measured.appendChild(table);
          if (m.by_topic.length) {
            measured.appendChild(h("h4", null, "By topic (measured)"));
            m.by_topic.forEach(function (t) {
              measured.appendChild(h("p", null,
                (t.topic || "(no topic)") + ": " + t.correct + "/" + t.answered +
                " (" + pct(t.accuracy) + "), " + t.distinct_items + " distinct"));
            });
          } else {
            measured.appendChild(h("p", { "class": "muted" },
              "No submitted answers yet — import questions and take an attempt."));
          }
          box.appendChild(measured);

          var inferred = card("Inferred (estimate — treat with caution)");
          if (data.readiness === null) {
            inferred.appendChild(h("p", { "class": "notice notice-warn" },
              "Readiness: not estimated yet. " + data.reason));
          } else {
            inferred.appendChild(h("p", null,
              "Readiness estimate: " + pct(data.readiness)));
            inferred.appendChild(h("p", { "class": "muted" }, data.reason));
          }
          box.appendChild(inferred);

          var cal = data.confidence_calibration;
          if (cal) {
            var calCard = card("Confidence calibration (measured)");
            calCard.appendChild(h("p", { "class": "muted small" }, cal.note));
            if (cal.by_level.length) {
              cal.by_level.forEach(function (b) {
                calCard.appendChild(h("p", null,
                  "Confidence " + b.confidence + " (" + b.label_text + "): " +
                  b.correct + "/" + b.answered + " (" + pct(b.accuracy) + ")"));
              });
            } else {
              calCard.appendChild(h("p", { "class": "muted" },
                "No answers with a confidence rating yet — rate confidence " +
                "in the exam tutor to build calibration."));
            }
            if (cal.overconfidence) {
              calCard.appendChild(h("p", {
                "class": cal.overconfidence.flag ? "notice notice-warn" : "muted"
              }, "Confident-but-wrong: " +
                cal.overconfidence.high_confidence_wrong + " of " +
                cal.overconfidence.high_confidence_answered +
                " confident answers. " + cal.overconfidence.note));
            }
            calCard.appendChild(h("p", { "class": "muted small" },
              cal.answers_with_confidence + " answer(s) with confidence · " +
              cal.excluded_without_confidence +
              " older answer(s) without confidence excluded (counted, not guessed)."));
            box.appendChild(calCard);
          }

          var covCard = card("Topic / past-paper coverage (measured counts)");
          var covBox = h("div", null);
          covCard.appendChild(covBox);
          box.appendChild(covCard);
          api.loading(covBox, "Loading coverage…");
          api.get("/api/medical/coverage").then(function (cov) {
            clear(covBox);
            covBox.appendChild(h("p", { "class": "muted small" },
              cov.label + ". " + cov.note));
            if (!cov.topics.length) {
              api.empty(covBox, "No questions in the bank yet.");
              return;
            }
            cov.topics.forEach(function (t) {
              covBox.appendChild(h("p", null,
                (t.topic || "(no topic)") + ": " + t.questions +
                " question(s) (" + pct(t.share_of_bank) + " of bank)" +
                " · answered " + t.answered +
                (t.accuracy === null ? "" : " · accuracy " + pct(t.accuracy)) +
                " · lecture: " + (t.covered_by_lecture ?
                  t.covering_lectures.map(function (l) { return l.title; }).join(", ") :
                  "none matching")));
            });
            if (cov.topics_without_lecture.length) {
              covBox.appendChild(h("p", { "class": "notice notice-warn" },
                "Topics without a matching lecture: " +
                cov.topics_without_lecture.join(", ")));
            }
            if (cov.lectures_without_questions.length) {
              covBox.appendChild(h("p", { "class": "muted" },
                "Lectures without matching questions: " +
                cov.lectures_without_questions.map(function (l) {
                  return l.title; }).join(", ")));
            }
          }).catch(function (err) { api.errorBox(covBox, err, analyticsTab); });
        }).catch(function (err) { api.errorBox(box, err, analyticsTab); });
      }

      /* ---------------- Mind map ---------------- */
      function mindmapTab() {
        var box = h("div", null);
        panel.appendChild(box);
        api.loading(box, "Loading lectures…");
        loadLectures().then(function (lectures) {
          clear(box);
          if (!lectures.length) {
            api.empty(box, "Create a lecture first — mind maps live per lecture.");
            return;
          }
          var sel = lectureSelect(false);
          sel.addEventListener("change", function () {
            state.lectureId = sel.value; showTab("mindmap");
          });
          box.appendChild(row(field("Lecture", sel)));
          var mapBox = h("div", null);
          box.appendChild(mapBox);
          renderMindmap(mapBox, state.lectureId);
        }).catch(function (err) { api.errorBox(box, err, mindmapTab); });
      }

      function renderMindmap(box, lectureId) {
        var base = "/api/medical/lectures/" + enc(lectureId) + "/mindmap";
        api.loading(box, "Loading mind map…");
        api.get(base).then(function (data) {
          clear(box);
          var nodes = data.nodes, edges = data.edges;
          var byId = {};
          nodes.forEach(function (n) { byId[n.id] = n; });

          if (!nodes.length) {
            api.empty(box, "No nodes yet. Add the central concept below.");
          } else {
            box.appendChild(mindmapSvg(nodes, edges));
            var listCard = card("Nodes & links");
            nodes.forEach(function (n) {
              var line = h("div", null);
              line.style.cssText = "display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;padding:.3rem 0";
              line.appendChild(h("strong", null, n.label));
              if (n.note) line.appendChild(h("span", { "class": "muted" }, n.note));
              line.appendChild(btn("Delete node", "btn btn-sm", function () {
                api.del(base + "/nodes/" + enc(n.id))
                  .then(function () { renderMindmap(box, lectureId); })
                  .catch(function (err) { PTOS.toast(err.message, "error"); });
              }));
              listCard.appendChild(line);
            });
            edges.forEach(function (e) {
              var line = h("div", null);
              line.style.cssText = "display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;padding:.3rem 0";
              line.appendChild(h("span", null,
                (byId[e.source_id] ? byId[e.source_id].label : "?") + " → " +
                (byId[e.target_id] ? byId[e.target_id].label : "?") +
                (e.label ? " (" + e.label + ")" : "")));
              line.appendChild(btn("Delete link", "btn btn-sm", function () {
                api.del(base + "/edges/" + enc(e.id))
                  .then(function () { renderMindmap(box, lectureId); })
                  .catch(function (err) { PTOS.toast(err.message, "error"); });
              }));
              listCard.appendChild(line);
            });
            box.appendChild(listCard);
          }

          var addCard = card("Add node / link");
          var labelIn = input("Node label");
          var noteIn = input("Note (optional)");
          addCard.appendChild(row(field("Label", labelIn), field("Note", noteIn),
            btn("Add node", "btn btn-primary", function () {
              if (!labelIn.value.trim()) { PTOS.toast("Node label is required.", "warn"); return; }
              api.post(base + "/nodes", { label: labelIn.value.trim(), note: noteIn.value.trim() })
                .then(function () { renderMindmap(box, lectureId); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            })));
          if (nodes.length >= 2) {
            function nodeSelect() {
              var sel = h("select", { "class": "input" });
              nodes.forEach(function (n) {
                sel.appendChild(h("option", { value: n.id }, n.label));
              });
              return sel;
            }
            var fromSel = nodeSelect(), toSel = nodeSelect(), edgeLabel = input("Link label");
            addCard.appendChild(row(field("From", fromSel), field("To", toSel),
              field("Label", edgeLabel),
              btn("Add link", "btn", function () {
                api.post(base + "/edges", { source_id: fromSel.value,
                  target_id: toSel.value, label: edgeLabel.value.trim() })
                  .then(function () { renderMindmap(box, lectureId); })
                  .catch(function (err) { PTOS.toast(err.message, "error"); });
              })));
          }
          box.appendChild(addCard);
        }).catch(function (err) { api.errorBox(box, err, function () {
          renderMindmap(box, lectureId);
        }); });
      }

      function mindmapSvg(nodes, edges) {
        var NS = "http://www.w3.org/2000/svg";
        var W = 720, H = Math.max(240, nodes.length * 46);
        var svg = document.createElementNS(NS, "svg");
        svg.setAttribute("viewBox", "0 0 " + W + " " + H);
        svg.setAttribute("role", "img");
        svg.setAttribute("aria-label", "Mind map diagram");
        svg.style.cssText = "width:100%;height:auto;display:block;margin:0 0 1rem";
        var pos = {};
        nodes.forEach(function (n, i) {
          if (i === 0) { pos[n.id] = { x: W / 2, y: H / 2 }; return; }
          var angle = (2 * Math.PI * (i - 1)) / Math.max(1, nodes.length - 1);
          pos[n.id] = { x: W / 2 + Math.cos(angle) * (W / 2 - 110),
                        y: H / 2 + Math.sin(angle) * (H / 2 - 40) };
        });
        edges.forEach(function (e) {
          if (!pos[e.source_id] || !pos[e.target_id]) return;
          var line = document.createElementNS(NS, "line");
          line.setAttribute("x1", pos[e.source_id].x);
          line.setAttribute("y1", pos[e.source_id].y);
          line.setAttribute("x2", pos[e.target_id].x);
          line.setAttribute("y2", pos[e.target_id].y);
          line.setAttribute("stroke", "currentColor");
          line.setAttribute("stroke-opacity", "0.45");
          svg.appendChild(line);
        });
        nodes.forEach(function (n) {
          var g = document.createElementNS(NS, "g");
          var circle = document.createElementNS(NS, "circle");
          circle.setAttribute("cx", pos[n.id].x);
          circle.setAttribute("cy", pos[n.id].y);
          circle.setAttribute("r", "34");
          circle.setAttribute("fill", "none");
          circle.setAttribute("stroke", "currentColor");
          g.appendChild(circle);
          var text = document.createElementNS(NS, "text");
          text.setAttribute("x", pos[n.id].x);
          text.setAttribute("y", pos[n.id].y);
          text.setAttribute("text-anchor", "middle");
          text.setAttribute("dominant-baseline", "middle");
          text.setAttribute("fill", "currentColor");
          text.setAttribute("font-size", "12");
          text.textContent = n.label.length > 18 ? n.label.slice(0, 17) + "…" : n.label;
          g.appendChild(text);
          svg.appendChild(g);
        });
        return svg;
      }

      showTab("lectures");
    }
  });
})();
