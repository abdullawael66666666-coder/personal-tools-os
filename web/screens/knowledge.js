/* Knowledge Engine screen: scoped collections, reviewed notes, source-only ask. */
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
    box(t, "width:100%;box-sizing:border-box");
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

  PTOS.registerScreen({
    id: "knowledge",
    title: "Knowledge Engine",
    titleAr: "محرك المعرفة",
    group: "library",
    render: function (el, api) {
      el.textContent = "";
      var state = { collections: [], currentId: null, notes: [] };

      el.appendChild(h("h2", null, "Knowledge Engine"));
      el.appendChild(h("p", { "class": "muted" },
        "Collections are isolated scopes. New notes start as pending and only " +
        "approved notes are used by Ask, which answers with sentences copied " +
        "from your notes plus citations — never invented text."));

      /* ---- collections ---- */
      var colName = textInput("Collection name");
      var colDesc = textInput("Description (optional)");
      var colList = h("div");
      var createColBtn = button("Create collection", "btn btn-primary", function () {
        if (!colName.value.trim()) { PTOS.toast("Name the collection first.", "error"); return; }
        api.post("/api/knowledge/collections", {
          name: colName.value.trim(), description: colDesc.value.trim()
        }).then(function (col) {
          colName.value = ""; colDesc.value = "";
          state.currentId = col.id;
          PTOS.toast("Collection created", "ok");
          return loadCollections();
        }).catch(function (err) { PTOS.toast(err.message, "error"); });
      });
      var colCard = h("section", { "class": "card" });
      colCard.appendChild(h("h3", null, "Collections (scopes)"));
      var colRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap;align-items:end");
      colRow.appendChild(field("Name", colName));
      colRow.appendChild(field("Description", colDesc));
      colRow.appendChild(createColBtn);
      colCard.appendChild(colRow);
      colCard.appendChild(colList);
      el.appendChild(colCard);

      function renderCollections() {
        colList.textContent = "";
        if (!state.collections.length) {
          colList.appendChild(h("p", { "class": "muted" }, "No collections yet — create one to start adding notes."));
          return;
        }
        state.collections.forEach(function (col) {
          var row = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:6px 0");
          var label = (col.id === state.currentId ? "● " : "○ ") + col.name +
            " (" + (col.note_count || 0) + " notes)" +
            (col.description ? " — " + col.description : "");
          row.appendChild(h("span", null, label));
          row.appendChild(button(col.id === state.currentId ? "Selected" : "Select", "btn", function () {
            state.currentId = col.id;
            renderCollections();
            loadNotes();
          }));
          row.appendChild(button("Delete", "btn btn-danger", function () {
            if (!window.confirm("Delete collection “" + col.name + "” and all its notes?")) return;
            api.del("/api/knowledge/collections/" + encodeURIComponent(col.id)).then(function () {
              if (state.currentId === col.id) state.currentId = null;
              PTOS.toast("Collection deleted", "ok");
              return loadCollections();
            }).catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          colList.appendChild(row);
        });
      }

      function loadCollections() {
        colList.textContent = "";
        colList.appendChild(h("p", { "class": "muted" }, "Loading collections…"));
        return api.get("/api/knowledge/collections").then(function (data) {
          state.collections = data.collections || [];
          if (!state.currentId && state.collections.length) state.currentId = state.collections[0].id;
          renderCollections();
          return loadNotes();
        }).catch(function (err) {
          colList.textContent = "";
          colList.appendChild(h("p", { "class": "error" }, "Could not load collections: " + err.message));
          colList.appendChild(button("Retry", "btn", loadCollections));
        });
      }

      /* ---- add / import note ---- */
      var noteTitle = textInput("Note title");
      var noteSource = textInput("Source (book, lecture, URL…)");
      var noteBody = textArea("Note text — the exact source wording Ask will quote.", 6);
      var noteMsg = h("p", { "class": "muted", role: "status" });
      var addNoteBtn = button("Add note (pending review)", "btn btn-primary", function () {
        if (!state.currentId) { PTOS.toast("Select a collection first.", "error"); return; }
        api.post("/api/knowledge/notes", {
          collection_id: state.currentId,
          title: noteTitle.value.trim(),
          body: noteBody.value,
          source: noteSource.value.trim()
        }).then(function () {
          noteTitle.value = ""; noteBody.value = ""; noteSource.value = "";
          noteMsg.textContent = "Note added as pending. Approve it below before Ask can use it.";
          PTOS.toast("Note added (pending)", "ok");
          return loadCollections();
        }).catch(function (err) { noteMsg.textContent = "Failed: " + err.message; PTOS.toast(err.message, "error"); });
      });
      var noteCard = h("section", { "class": "card" });
      noteCard.appendChild(h("h3", null, "Add note to selected collection"));
      var noteRow = box(h("div"), "display:flex;gap:12px;flex-wrap:wrap");
      noteRow.appendChild(field("Title", noteTitle));
      noteRow.appendChild(field("Source", noteSource));
      noteCard.appendChild(noteRow);
      noteCard.appendChild(field("Body", noteBody));
      noteCard.appendChild(addNoteBtn);
      noteCard.appendChild(noteMsg);
      el.appendChild(noteCard);

      /* ---- ask ---- */
      var askInput = textInput("Ask only from approved notes in the selected collection…");
      var askBox = h("div");
      var askBtn = button("Ask (source-only)", "btn btn-primary", function () {
        if (!state.currentId) { PTOS.toast("Select a collection first.", "error"); return; }
        if (!askInput.value.trim()) { PTOS.toast("Type a question first.", "error"); return; }
        askBox.textContent = "";
        askBox.appendChild(h("p", { "class": "muted" }, "Searching approved notes in this scope…"));
        api.post("/api/knowledge/ask", {
          collection_id: state.currentId, query: askInput.value.trim()
        }).then(function (res) {
          askBox.textContent = "";
          if (!res.found) {
            askBox.appendChild(h("p", { "class": "muted" }, res.message || "No matching approved note in this collection."));
            return;
          }
          (res.sentences || []).forEach(function (s) {
            var p = h("p", null, "“" + s.text + "” ");
            p.appendChild(h("span", { "class": "muted" },
              "— " + s.note_title + (s.source ? " (" + s.source + ")" : "")));
            askBox.appendChild(p);
          });
        }).catch(function (err) {
          askBox.textContent = "";
          askBox.appendChild(h("p", { "class": "error" }, "Ask failed: " + err.message));
        });
      });
      askInput.addEventListener("keydown", function (ev) { if (ev.key === "Enter") askBtn.click(); });
      var askCard = h("section", { "class": "card" });
      askCard.appendChild(h("h3", null, "Ask this collection"));
      var askRow = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap;align-items:end");
      askRow.appendChild(field("Question", askInput));
      askRow.appendChild(askBtn);
      askCard.appendChild(askRow);
      askCard.appendChild(askBox);
      el.appendChild(askCard);

      /* ---- notes list / review ---- */
      var searchInput = textInput("Search within selected collection…");
      var statusSelect = select([
        { value: "", label: "All statuses" },
        { value: "pending", label: "Pending" },
        { value: "approved", label: "Approved" },
        { value: "rejected", label: "Rejected" }
      ]);
      var notesBox = h("div");
      var searchBtn = button("Search", "btn", loadNotes);
      searchInput.addEventListener("keydown", function (ev) { if (ev.key === "Enter") loadNotes(); });
      statusSelect.addEventListener("change", loadNotes);
      var notesCard = h("section", { "class": "card" });
      notesCard.appendChild(h("h3", null, "Notes & review"));
      var filterRow = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap;align-items:end");
      filterRow.appendChild(field("Search (this scope only)", searchInput));
      filterRow.appendChild(field("Status", statusSelect));
      filterRow.appendChild(searchBtn);
      notesCard.appendChild(filterRow);
      notesCard.appendChild(notesBox);
      el.appendChild(notesCard);

      function renderNotes() {
        notesBox.textContent = "";
        if (!state.currentId) {
          notesBox.appendChild(h("p", { "class": "muted" }, "Select a collection to see its notes."));
          return;
        }
        if (!state.notes.length) {
          notesBox.appendChild(h("p", { "class": "muted" },
            searchInput.value.trim() || statusSelect.value
              ? "No notes match in this collection."
              : "No notes in this collection yet."));
          return;
        }
        state.notes.forEach(function (note) {
          var card = h("article", { "class": "card" });
          card.appendChild(h("h4", null, note.title + "  [" + note.status + "]"));
          if (note.source) card.appendChild(h("p", { "class": "muted" }, "Source: " + note.source));
          var body = h("p", null, note.body);
          box(body, "white-space:pre-wrap;word-break:break-word");
          card.appendChild(body);
          var actions = box(h("div"), "display:flex;gap:8px;flex-wrap:wrap");
          if (note.status !== "approved") {
            actions.appendChild(button("Approve", "btn btn-primary", function () {
              api.post("/api/knowledge/notes/" + encodeURIComponent(note.id) + "/approve", {})
                .then(function () { PTOS.toast("Approved", "ok"); return loadNotes(); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            }));
          }
          if (note.status !== "rejected") {
            actions.appendChild(button("Reject", "btn", function () {
              api.post("/api/knowledge/notes/" + encodeURIComponent(note.id) + "/reject", {})
                .then(function () { PTOS.toast("Rejected", "ok"); return loadNotes(); })
                .catch(function (err) { PTOS.toast(err.message, "error"); });
            }));
          }
          actions.appendChild(button("Delete", "btn btn-danger", function () {
            if (!window.confirm("Delete note “" + note.title + "”?")) return;
            api.del("/api/knowledge/notes/" + encodeURIComponent(note.id))
              .then(function () { PTOS.toast("Deleted", "ok"); return loadCollections(); })
              .catch(function (err) { PTOS.toast(err.message, "error"); });
          }));
          card.appendChild(actions);
          notesBox.appendChild(card);
        });
      }

      function loadNotes() {
        if (!state.currentId) { state.notes = []; renderNotes(); return Promise.resolve(); }
        notesBox.textContent = "";
        notesBox.appendChild(h("p", { "class": "muted" }, "Loading notes…"));
        var params = ["collection_id=" + encodeURIComponent(state.currentId)];
        if (searchInput.value.trim()) params.push("q=" + encodeURIComponent(searchInput.value.trim()));
        if (statusSelect.value) params.push("status=" + encodeURIComponent(statusSelect.value));
        return api.get("/api/knowledge/notes?" + params.join("&")).then(function (data) {
          state.notes = data.notes || [];
          renderNotes();
        }).catch(function (err) {
          notesBox.textContent = "";
          notesBox.appendChild(h("p", { "class": "error" }, "Could not load notes: " + err.message));
          notesBox.appendChild(button("Retry", "btn", loadNotes));
        });
      }

      loadCollections();
    }
  });
})();
