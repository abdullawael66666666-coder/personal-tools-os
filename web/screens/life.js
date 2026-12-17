/* Personal Life OS screen: tasks, habits, journal, goals — local only. */
(function () {
  "use strict";
  var h = PTOS.h;
  var BASE = "/api/life-os";

  var STR = {
    en: {
      title: "Personal Life OS",
      sub: "Tasks, habits, journal and goals — stored only on this device.",
      openTasks: "Open tasks", overdue: "Overdue", habitsToday: "Habits today",
      bestStreak: "Best streak (days)", journalWeek: "Journal this week",
      activeGoals: "Active goals",
      tasks: "Tasks", habits: "Habits", journal: "Journal", goals: "Goals",
      loading: "Loading…", retry: "Retry", save: "Save", cancel: "Cancel",
      edit: "Edit", del: "Delete", add: "Add",
      taskTitle: "Task title", notes: "Notes (optional)", due: "Due date",
      priority: "Priority", low: "Low", normal: "Normal", high: "High",
      addTask: "Add task", all: "All", open: "Open", done: "Done",
      noTasks: "No tasks here yet.", overdueBadge: "Overdue", dueOn: "Due",
      habitName: "Habit name", targetWeek: "Target per week (1–7)",
      addHabit: "Add habit", noHabits: "No habits yet — add your first one.",
      streak: "Streak", days: "days", thisWeek: "this week",
      targetMet: "Target met", checkIn: "Check in today", undoToday: "Undo today",
      last7: "Last 7 days (tap a day to toggle)",
      journalTitle: "Title (optional)", journalBody: "Write your entry…",
      date: "Date", mood: "Mood (1–5, optional)", noMood: "No mood",
      addEntry: "Add entry", search: "Search journal…", searchBtn: "Search",
      noEntries: "No journal entries match.", untitled: "Untitled entry",
      goalTitle: "Goal title", description: "Description (optional)",
      targetDate: "Target date", progress: "Progress % (0–100)", status: "Status",
      active: "Active", paused: "Paused", addGoal: "Add goal",
      noGoals: "No goals yet.",
      confirmDelete: "Delete this item? This cannot be undone.",
      saved: "Saved", deleted: "Deleted", loadFailed: "Could not load: "
    },
    ar: {
      title: "نظام الحياة الشخصي",
      sub: "مهام وعادات ويوميات وأهداف — محفوظة على هذا الجهاز فقط.",
      openTasks: "مهام مفتوحة", overdue: "متأخرة", habitsToday: "عادات اليوم",
      bestStreak: "أفضل سلسلة (أيام)", journalWeek: "يوميات هذا الأسبوع",
      activeGoals: "أهداف نشطة",
      tasks: "المهام", habits: "العادات", journal: "اليوميات", goals: "الأهداف",
      loading: "جارٍ التحميل…", retry: "إعادة المحاولة", save: "حفظ", cancel: "إلغاء",
      edit: "تعديل", del: "حذف", add: "إضافة",
      taskTitle: "عنوان المهمة", notes: "ملاحظات (اختياري)", due: "تاريخ الاستحقاق",
      priority: "الأولوية", low: "منخفضة", normal: "عادية", high: "عالية",
      addTask: "إضافة مهمة", all: "الكل", open: "مفتوحة", done: "منجزة",
      noTasks: "لا مهام هنا بعد.", overdueBadge: "متأخرة", dueOn: "الاستحقاق",
      habitName: "اسم العادة", targetWeek: "الهدف أسبوعيًا (١–٧)",
      addHabit: "إضافة عادة", noHabits: "لا عادات بعد — أضف أول عادة.",
      streak: "السلسلة", days: "أيام", thisWeek: "هذا الأسبوع",
      targetMet: "تحقق الهدف", checkIn: "تسجيل اليوم", undoToday: "إلغاء اليوم",
      last7: "آخر ٧ أيام (اضغط يومًا للتبديل)",
      journalTitle: "العنوان (اختياري)", journalBody: "اكتب يوميتك…",
      date: "التاريخ", mood: "المزاج (١–٥، اختياري)", noMood: "بدون مزاج",
      addEntry: "إضافة يومية", search: "ابحث في اليوميات…", searchBtn: "بحث",
      noEntries: "لا يوميات مطابقة.", untitled: "يومية بلا عنوان",
      goalTitle: "عنوان الهدف", description: "الوصف (اختياري)",
      targetDate: "التاريخ المستهدف", progress: "التقدم ٪ (٠–١٠٠)", status: "الحالة",
      active: "نشط", paused: "متوقف", addGoal: "إضافة هدف",
      noGoals: "لا أهداف بعد.",
      confirmDelete: "حذف هذا العنصر؟ لا يمكن التراجع.",
      saved: "تم الحفظ", deleted: "تم الحذف", loadFailed: "تعذَّر التحميل: "
    }
  };

  function box(el, css) { el.style.cssText = css; return el; }
  function field(labelText, input) {
    var wrap = box(h("label", { "class": "field" }),
      "display:flex;flex-direction:column;gap:4px;flex:1;min-width:160px");
    wrap.appendChild(h("span", { "class": "label" }, labelText));
    wrap.appendChild(input);
    return wrap;
  }
  function input(type, placeholder) {
    var i = h("input", { "class": "input", type: type, placeholder: placeholder || "" });
    i.type = type; i.placeholder = placeholder || "";
    return i;
  }
  function textArea(placeholder, rows) {
    var t = h("textarea", { "class": "input textarea", placeholder: placeholder || "" });
    t.rows = rows || 4; t.placeholder = placeholder || "";
    box(t, "width:100%;box-sizing:border-box");
    return t;
  }
  function select(options) {
    var s = h("select", { "class": "input select" });
    options.forEach(function (opt) {
      var o = h("option", { value: opt.value }, opt.label);
      o.value = opt.value;
      s.appendChild(o);
    });
    return s;
  }
  function button(label, cls, onClick) {
    var b = h("button", { "class": cls || "btn", type: "button" }, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  function flexRow(children, align) {
    var row = box(h("div"),
      "display:flex;gap:10px;flex-wrap:wrap;align-items:" + (align || "end"));
    children.forEach(function (c) { if (c) row.appendChild(c); });
    return row;
  }
  function todayLocal() {
    var d = new Date();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    return d.getFullYear() + "-" + m + "-" + day;
  }

  PTOS.registerScreen({
    id: "life",
    title: "Personal Life OS",
    titleAr: "نظام الحياة الشخصي",
    group: "life",
    render: function (el, api) {
      el.textContent = "";
      var lang = (api.lang && api.lang()) || "en";
      var s = STR[lang] || STR.en;
      var state = { tab: "tasks" };

      function fail(err) { PTOS.toast(err.message, "error"); }
      function loadInto(boxEl, makePromise, renderFn) {
        boxEl.textContent = "";
        boxEl.appendChild(h("p", { "class": "muted" }, s.loading));
        return makePromise().then(renderFn).catch(function (err) {
          boxEl.textContent = "";
          boxEl.appendChild(h("p", { "class": "error" }, s.loadFailed + err.message));
          boxEl.appendChild(button(s.retry, "btn btn-sm", function () {
            loadInto(boxEl, makePromise, renderFn);
          }));
        });
      }

      el.appendChild(h("div", { "class": "page-head" },
        h("h2", { "class": "page-title" }, s.title),
        h("p", { "class": "page-sub" }, s.sub)));

      /* ---- summary header ---- */
      var summaryBox = h("div", { "class": "card-grid" });
      el.appendChild(summaryBox);
      function stat(label, value) {
        return h("div", { "class": "card stat" },
          h("span", { "class": "stat-label" }, label),
          h("span", { "class": "stat-value" }, String(value)));
      }
      function loadSummary() {
        return api.get(BASE + "/summary").then(function (sum) {
          summaryBox.textContent = "";
          summaryBox.appendChild(stat(s.openTasks, sum.open_tasks));
          summaryBox.appendChild(stat(s.overdue, sum.overdue_count));
          summaryBox.appendChild(stat(s.habitsToday,
            sum.habits_done_today + " / " + sum.habits_total));
          summaryBox.appendChild(stat(s.bestStreak, sum.best_streak));
          summaryBox.appendChild(stat(s.journalWeek, sum.journal_entries_this_week));
          summaryBox.appendChild(stat(s.activeGoals, sum.active_goals));
        }).catch(function (err) {
          summaryBox.textContent = "";
          summaryBox.appendChild(h("p", { "class": "error" }, s.loadFailed + err.message));
        });
      }

      /* ---- tabs ---- */
      var tabBar = h("div", { "class": "tabs", role: "tablist" });
      var panel = h("div", { "class": "tab-panel" });
      el.appendChild(tabBar);
      el.appendChild(panel);
      var TABS = [
        { id: "tasks", label: s.tasks, render: renderTasks },
        { id: "habits", label: s.habits, render: renderHabits },
        { id: "journal", label: s.journal, render: renderJournal },
        { id: "goals", label: s.goals, render: renderGoals }
      ];
      function renderTabs() {
        tabBar.textContent = "";
        TABS.forEach(function (tab) {
          var b = button(tab.label, "tab", function () {
            state.tab = tab.id;
            renderTabs();
            tab.render();
          });
          b.setAttribute("role", "tab");
          b.setAttribute("aria-selected", state.tab === tab.id ? "true" : "false");
          tabBar.appendChild(b);
        });
      }
      function refresh(reload) {
        loadSummary();
        return reload();
      }
      function deleteItem(path, reload) {
        if (!window.confirm(s.confirmDelete)) return;
        api.del(path).then(function () {
          PTOS.toast(s.deleted, "ok");
          return refresh(reload);
        }).catch(fail);
      }
      /* Shared add/edit form plumbing: submit label + cancel visibility. */
      function editControls(editing, addLabel, onSubmit, onCancel) {
        var submit = button(addLabel, "btn btn-primary", onSubmit);
        var cancel = button(s.cancel, "btn", onCancel);
        cancel.style.display = "none";
        return {
          row: flexRow([submit, cancel]),
          setEditing: function (isEditing) {
            submit.textContent = isEditing ? s.save : addLabel;
            cancel.style.display = isEditing ? "" : "none";
          }
        };
      }

      /* ================= Tasks ================= */
      function renderTasks() {
        panel.textContent = "";
        var editingId = null;
        var titleIn = input("text", s.taskTitle);
        var notesIn = textArea(s.notes, 2);
        var dueIn = input("date");
        var prioIn = select([
          { value: "low", label: s.low },
          { value: "normal", label: s.normal },
          { value: "high", label: s.high }
        ]);
        prioIn.value = "normal";
        var filterIn = select([
          { value: "", label: s.all },
          { value: "open", label: s.open },
          { value: "done", label: s.done }
        ]);
        var listBox = h("div", { "class": "stack" });

        function resetForm() {
          editingId = null;
          titleIn.value = ""; notesIn.value = ""; dueIn.value = "";
          prioIn.value = "normal";
          controls.setEditing(false);
        }
        var controls = editControls(false, s.addTask, function () {
          var payload = {
            title: titleIn.value.trim(),
            notes: notesIn.value.trim(),
            due_date: dueIn.value || null,
            priority: prioIn.value
          };
          var req = editingId
            ? api.put(BASE + "/tasks/" + encodeURIComponent(editingId), payload)
            : api.post(BASE + "/tasks", payload);
          req.then(function () {
            PTOS.toast(s.saved, "ok");
            resetForm();
            return refresh(load);
          }).catch(fail);
        }, resetForm);

        var card = h("section", { "class": "card stack" });
        card.appendChild(h("h3", { "class": "section-title" }, s.tasks));
        card.appendChild(flexRow([
          field(s.taskTitle, titleIn), field(s.due, dueIn), field(s.priority, prioIn)
        ]));
        card.appendChild(field(s.notes, notesIn));
        card.appendChild(controls.row);
        panel.appendChild(card);
        panel.appendChild(flexRow([field(s.status, filterIn)]));
        panel.appendChild(listBox);
        filterIn.addEventListener("change", load);

        function load() {
          var q = filterIn.value ? "?status=" + encodeURIComponent(filterIn.value) : "";
          return loadInto(listBox, function () { return api.get(BASE + "/tasks" + q); }, function (data) {
            listBox.textContent = "";
            if (!data.tasks.length) {
              listBox.appendChild(h("p", { "class": "empty" }, s.noTasks));
              return;
            }
            data.tasks.forEach(function (task) {
              var row = h("article", { "class": "card" });
              var check = input("checkbox");
              check.checked = task.status === "done";
              check.setAttribute("aria-label", task.title);
              check.addEventListener("change", function () {
                api.put(BASE + "/tasks/" + encodeURIComponent(task.id),
                  { status: check.checked ? "done" : "open" })
                  .then(function () { return refresh(load); })
                  .catch(function (err) { check.checked = !check.checked; fail(err); });
              });
              var title = h("strong", null, task.title);
              if (task.status === "done") title.style.textDecoration = "line-through";
              var head = flexRow([check, title], "center");
              head.appendChild(h("span",
                { "class": "badge" + (task.priority === "high" ? " badge-warn" : "") },
                s[task.priority] || task.priority));
              if (task.due_date) {
                head.appendChild(h("span", { "class": "badge" },
                  s.dueOn + ": " + task.due_date));
              }
              if (task.overdue) {
                head.appendChild(h("span", { "class": "badge badge-error" }, s.overdueBadge));
              }
              row.appendChild(head);
              if (task.notes) {
                var notes = h("p", { "class": "muted" }, task.notes);
                box(notes, "white-space:pre-wrap;word-break:break-word");
                row.appendChild(notes);
              }
              row.appendChild(flexRow([
                button(s.edit, "btn btn-sm", function () {
                  editingId = task.id;
                  titleIn.value = task.title;
                  notesIn.value = task.notes || "";
                  dueIn.value = task.due_date || "";
                  prioIn.value = task.priority;
                  controls.setEditing(true);
                  titleIn.focus();
                }),
                button(s.del, "btn btn-sm btn-danger", function () {
                  deleteItem(BASE + "/tasks/" + encodeURIComponent(task.id), load);
                })
              ], "center"));
              listBox.appendChild(row);
            });
          });
        }
        load();
      }

      /* ================= Habits ================= */
      function renderHabits() {
        panel.textContent = "";
        var editingId = null;
        var nameIn = input("text", s.habitName);
        var targetIn = input("number");
        targetIn.min = "1"; targetIn.max = "7"; targetIn.value = "7";
        var listBox = h("div", { "class": "stack" });

        function resetForm() {
          editingId = null;
          nameIn.value = ""; targetIn.value = "7";
          controls.setEditing(false);
        }
        var controls = editControls(false, s.addHabit, function () {
          var payload = {
            name: nameIn.value.trim(),
            target_per_week: Number(targetIn.value)
          };
          var req = editingId
            ? api.put(BASE + "/habits/" + encodeURIComponent(editingId), payload)
            : api.post(BASE + "/habits", payload);
          req.then(function () {
            PTOS.toast(s.saved, "ok");
            resetForm();
            return refresh(load);
          }).catch(fail);
        }, resetForm);

        var card = h("section", { "class": "card stack" });
        card.appendChild(h("h3", { "class": "section-title" }, s.habits));
        card.appendChild(flexRow([field(s.habitName, nameIn), field(s.targetWeek, targetIn)]));
        card.appendChild(controls.row);
        panel.appendChild(card);
        panel.appendChild(listBox);

        function toggleDay(habit, day) {
          var req = day.checked
            ? api.del(BASE + "/habits/" + encodeURIComponent(habit.id) +
                "/checkins/" + encodeURIComponent(day.date))
            : api.post(BASE + "/habits/" + encodeURIComponent(habit.id) + "/checkins",
                { date: day.date });
          req.then(function () { return refresh(load); }).catch(fail);
        }

        function load() {
          return loadInto(listBox, function () { return api.get(BASE + "/habits"); }, function (data) {
            listBox.textContent = "";
            if (!data.habits.length) {
              listBox.appendChild(h("p", { "class": "empty" }, s.noHabits));
              return;
            }
            data.habits.forEach(function (habit) {
              var row = h("article", { "class": "card stack" });
              var head = flexRow([h("strong", null, habit.name)], "center");
              head.appendChild(h("span",
                { "class": "badge" + (habit.streak > 0 ? " badge-ok" : "") },
                s.streak + ": " + habit.streak + " " + s.days));
              head.appendChild(h("span", { "class": "badge" },
                habit.week_count + " / " + habit.target_per_week + " " + s.thisWeek));
              if (habit.target_met) {
                head.appendChild(h("span", { "class": "badge badge-ok" }, s.targetMet));
              }
              row.appendChild(head);

              var daysRow = flexRow([], "center");
              daysRow.appendChild(h("span", { "class": "muted small" }, s.last7 + ":"));
              habit.last_7_days.forEach(function (day) {
                var label = day.date.slice(5) + (day.checked ? " ✓" : " ·");
                var b = button(label,
                  "btn btn-sm" + (day.checked ? " btn-primary" : ""),
                  function () { toggleDay(habit, day); });
                b.setAttribute("aria-pressed", day.checked ? "true" : "false");
                b.title = day.date;
                daysRow.appendChild(b);
              });
              row.appendChild(daysRow);

              row.appendChild(flexRow([
                button(habit.done_today ? s.undoToday : s.checkIn,
                  habit.done_today ? "btn" : "btn btn-primary",
                  function () {
                    toggleDay(habit, { date: todayLocal(), checked: habit.done_today });
                  }),
                button(s.edit, "btn btn-sm", function () {
                  editingId = habit.id;
                  nameIn.value = habit.name;
                  targetIn.value = String(habit.target_per_week);
                  controls.setEditing(true);
                  nameIn.focus();
                }),
                button(s.del, "btn btn-sm btn-danger", function () {
                  deleteItem(BASE + "/habits/" + encodeURIComponent(habit.id), load);
                })
              ], "center"));
              listBox.appendChild(row);
            });
          });
        }
        load();
      }

      /* ================= Journal ================= */
      function renderJournal() {
        panel.textContent = "";
        var editingId = null;
        var titleIn = input("text", s.journalTitle);
        var dateIn = input("date");
        dateIn.value = todayLocal();
        var moodIn = select([{ value: "", label: s.noMood }].concat(
          [1, 2, 3, 4, 5].map(function (n) {
            return { value: String(n), label: String(n) };
          })));
        var bodyIn = textArea(s.journalBody, 5);
        var searchIn = input("text", s.search);
        var listBox = h("div", { "class": "stack" });

        function resetForm() {
          editingId = null;
          titleIn.value = ""; bodyIn.value = "";
          dateIn.value = todayLocal(); moodIn.value = "";
          controls.setEditing(false);
        }
        var controls = editControls(false, s.addEntry, function () {
          var payload = {
            title: titleIn.value.trim(),
            body: bodyIn.value,
            date: dateIn.value || todayLocal(),
            mood: moodIn.value ? Number(moodIn.value) : null
          };
          var req = editingId
            ? api.put(BASE + "/journal/" + encodeURIComponent(editingId), payload)
            : api.post(BASE + "/journal", payload);
          req.then(function () {
            PTOS.toast(s.saved, "ok");
            resetForm();
            return refresh(load);
          }).catch(fail);
        }, resetForm);

        var card = h("section", { "class": "card stack" });
        card.appendChild(h("h3", { "class": "section-title" }, s.journal));
        card.appendChild(flexRow([
          field(s.journalTitle, titleIn), field(s.date, dateIn), field(s.mood, moodIn)
        ]));
        card.appendChild(field(s.journal, bodyIn));
        card.appendChild(controls.row);
        panel.appendChild(card);
        panel.appendChild(flexRow([
          field(s.searchBtn, searchIn),
          button(s.searchBtn, "btn", load)
        ]));
        searchIn.addEventListener("keydown", function (ev) {
          if (ev.key === "Enter") load();
        });
        panel.appendChild(listBox);

        function load() {
          var q = searchIn.value.trim()
            ? "?q=" + encodeURIComponent(searchIn.value.trim()) : "";
          return loadInto(listBox, function () { return api.get(BASE + "/journal" + q); }, function (data) {
            listBox.textContent = "";
            if (!data.entries.length) {
              listBox.appendChild(h("p", { "class": "empty" }, s.noEntries));
              return;
            }
            data.entries.forEach(function (entry) {
              var row = h("article", { "class": "card stack" });
              var head = flexRow(
                [h("strong", null, entry.title || s.untitled)], "center");
              head.appendChild(h("span", { "class": "badge" }, entry.date));
              if (entry.mood) {
                head.appendChild(h("span", { "class": "badge badge-info" },
                  s.mood.split(" ")[0] + ": " + entry.mood + "/5"));
              }
              row.appendChild(head);
              var body = h("p", null, entry.body);
              box(body, "white-space:pre-wrap;word-break:break-word;margin:0");
              row.appendChild(body);
              row.appendChild(flexRow([
                button(s.edit, "btn btn-sm", function () {
                  editingId = entry.id;
                  titleIn.value = entry.title || "";
                  bodyIn.value = entry.body;
                  dateIn.value = entry.date;
                  moodIn.value = entry.mood ? String(entry.mood) : "";
                  controls.setEditing(true);
                  bodyIn.focus();
                }),
                button(s.del, "btn btn-sm btn-danger", function () {
                  deleteItem(BASE + "/journal/" + encodeURIComponent(entry.id), load);
                })
              ], "center"));
              listBox.appendChild(row);
            });
          });
        }
        load();
      }

      /* ================= Goals ================= */
      function renderGoals() {
        panel.textContent = "";
        var editingId = null;
        var titleIn = input("text", s.goalTitle);
        var descIn = textArea(s.description, 2);
        var targetIn = input("date");
        var progressIn = input("number");
        progressIn.min = "0"; progressIn.max = "100"; progressIn.value = "0";
        var statusIn = select([
          { value: "active", label: s.active },
          { value: "paused", label: s.paused },
          { value: "done", label: s.done }
        ]);
        var listBox = h("div", { "class": "stack" });

        function resetForm() {
          editingId = null;
          titleIn.value = ""; descIn.value = ""; targetIn.value = "";
          progressIn.value = "0"; statusIn.value = "active";
          controls.setEditing(false);
        }
        var controls = editControls(false, s.addGoal, function () {
          var payload = {
            title: titleIn.value.trim(),
            description: descIn.value.trim(),
            target_date: targetIn.value || null,
            progress: Number(progressIn.value),
            status: statusIn.value
          };
          var req = editingId
            ? api.put(BASE + "/goals/" + encodeURIComponent(editingId), payload)
            : api.post(BASE + "/goals", payload);
          req.then(function () {
            PTOS.toast(s.saved, "ok");
            resetForm();
            return refresh(load);
          }).catch(fail);
        }, resetForm);

        var card = h("section", { "class": "card stack" });
        card.appendChild(h("h3", { "class": "section-title" }, s.goals));
        card.appendChild(flexRow([
          field(s.goalTitle, titleIn), field(s.targetDate, targetIn),
          field(s.progress, progressIn), field(s.status, statusIn)
        ]));
        card.appendChild(field(s.description, descIn));
        card.appendChild(controls.row);
        panel.appendChild(card);
        panel.appendChild(listBox);

        function load() {
          return loadInto(listBox, function () { return api.get(BASE + "/goals"); }, function (data) {
            listBox.textContent = "";
            if (!data.goals.length) {
              listBox.appendChild(h("p", { "class": "empty" }, s.noGoals));
              return;
            }
            data.goals.forEach(function (goal) {
              var row = h("article", { "class": "card stack" });
              var head = flexRow([h("strong", null, goal.title)], "center");
              head.appendChild(h("span",
                { "class": "badge" + (goal.status === "done" ? " badge-ok" : "") },
                s[goal.status] || goal.status));
              if (goal.target_date) {
                head.appendChild(h("span", { "class": "badge" },
                  s.targetDate + ": " + goal.target_date));
              }
              head.appendChild(h("span", { "class": "badge" }, goal.progress + "%"));
              row.appendChild(head);
              if (goal.description) {
                var desc = h("p", { "class": "muted" }, goal.description);
                box(desc, "white-space:pre-wrap;word-break:break-word;margin:0");
                row.appendChild(desc);
              }
              var bar = h("div", { "class": "progress", role: "progressbar",
                "aria-valuenow": String(goal.progress),
                "aria-valuemin": "0", "aria-valuemax": "100" });
              var fill = h("span");
              fill.style.width = goal.progress + "%";
              bar.appendChild(fill);
              row.appendChild(bar);
              row.appendChild(flexRow([
                button(s.edit, "btn btn-sm", function () {
                  editingId = goal.id;
                  titleIn.value = goal.title;
                  descIn.value = goal.description || "";
                  targetIn.value = goal.target_date || "";
                  progressIn.value = String(goal.progress);
                  statusIn.value = goal.status;
                  controls.setEditing(true);
                  titleIn.focus();
                }),
                button(s.del, "btn btn-sm btn-danger", function () {
                  deleteItem(BASE + "/goals/" + encodeURIComponent(goal.id), load);
                })
              ], "center"));
              listBox.appendChild(row);
            });
          });
        }
        load();
      }

      renderTabs();
      loadSummary();
      renderTasks();
    }
  });
})();
