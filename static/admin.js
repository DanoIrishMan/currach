(() => {
  const $ = (id) => document.getElementById(id);
  const TIERS = {
    1: ["🐦", "Herring Gull", 10], 2: ["🦭", "Grey Seal", 25], 3: ["🐟", "Mackerel", 40],
    4: ["🐬", "Bottlenose Dolphin", 55], 5: ["🦈", "Basking Shark", 75], 6: ["🐋", "Humpback Whale", 100],
  };
  let questions = [];
  let categories = [];
  let editing = null;
  let selectedDay = null;

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDate = (iso) => new Date(iso + "T12:00:00").toLocaleDateString("en-IE", { weekday: "short", day: "numeric", month: "short" });

  async function api(path, body) {
    const res = await fetch(path, body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : {});
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && !path.endsWith("/login")) { showLogin(); throw new Error("Log in first."); }
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), 2400);
  }

  // ---------- Auth ----------
  function showLogin() {
    $("admin").classList.add("hidden");
    $("login").classList.remove("hidden");
    $("password").focus();
  }

  async function showAdmin() {
    $("login").classList.add("hidden");
    $("admin").classList.remove("hidden");
    await Promise.all([loadOverview(), loadQuestions()]);
  }

  $("login-form").onsubmit = async (e) => {
    e.preventDefault();
    $("login-err").textContent = "";
    try {
      const r = await api("/api/admin/login", { username: $("username").value, password: $("password").value });
      me = r.username || $("username").value.trim();
      $("password").value = "";
      showAdmin();
    } catch (err) {
      $("login-err").textContent = err.message;
    }
  };

  $("logout").onclick = async () => {
    await api("/api/admin/logout", {}).catch(() => {});
    showLogin();
  };

  // ---------- Tabs ----------
  for (const t of document.querySelectorAll(".tab[data-tab]")) {
    t.onclick = () => {
      for (const o of document.querySelectorAll(".tab[data-tab]")) o.classList.toggle("active", o === t);
      for (const p of document.querySelectorAll(".tab-panel")) p.classList.toggle("hidden", p.id !== `tab-${t.dataset.tab}`);
      if (t.dataset.tab === "overview") loadOverview();
      if (t.dataset.tab === "suggestions") loadSuggestions();
      if (t.dataset.tab === "users") loadUsers();
    };
  }

  // ---------- Overview ----------
  async function loadOverview() {
    const o = await api("/api/admin/overview");
    const today = o.days[0] || {};
    const finishedAll = o.days.reduce((t, d) => t + d.finished, 0);
    $("kpis").innerHTML = [
      [today.players ?? 0, "playing today"],
      [today.finished ?? 0, "finished today"],
      [today.avgKm ?? "–", "average km today"],
      [o.totalPlayers, "players all time"],
      [finishedAll, "voyages finished"],
    ].map(([v, l]) => `<div class="kpi"><b>${esc(v)}</b><span>${l}</span></div>`).join("");

    $("days-table").tBodies[0].innerHTML = o.days.map((d) => `
      <tr data-day="${d.day}" class="${d.day === selectedDay ? "sel" : ""}">
        <td>${d.day}${d.day === o.today ? ' <span class="tag next">today</span>' : ""}</td>
        <td>${fmtDate(d.date)}</td><td>${esc(d.route)}</td>
        <td>${d.players}</td><td>${d.finished}</td><td>${d.avgKm ?? "–"}</td></tr>`).join("");
    for (const tr of $("days-table").tBodies[0].rows) tr.onclick = () => loadDay(Number(tr.dataset.day));

    $("tomorrow").innerHTML = o.tomorrow.map((q) =>
      `<li>${esc(q.prompt)} <small>${esc(q.category)}</small></li>`).join("");
    $("stock").tBodies[0].innerHTML = o.categories.map((c) =>
      `<tr><td>${esc(c.name)}</td><td>${c.active}</td><td>${c.unused}${c.unused === 0 ? ' <span class="tag warn">repeats next</span>' : ""}</td></tr>`).join("");

    if (selectedDay === null) loadDay(o.today);
  }

  async function loadDay(n) {
    selectedDay = n;
    for (const tr of $("days-table").tBodies[0].rows) tr.classList.toggle("sel", Number(tr.dataset.day) === n);
    const d = await api(`/api/admin/day/${n}`);
    const el = $("day-detail");
    el.innerHTML = `<h2>Voyage #${d.day} · ${fmtDate(d.date)} · ${esc(d.route)}</h2><div class="slots"></div>`;
    const wrap = el.querySelector(".slots");
    for (const q of d.questions) {
      const total = q.players || 0;
      const card = document.createElement("div");
      card.className = "card slot-card";
      card.innerHTML = `
        <div class="card-head"><span class="chip">${q.slot + 1}. ${esc(q.category)}</span>
          <button class="link" data-edit="${esc(q.id)}">Edit question</button></div>
        <h4>${esc(q.prompt)}</h4>
        <div class="meta">${total} ${total === 1 ? "player" : "players"} · ${q.missed} ran out of time</div>
        <ul class="bars">${q.answers.map((a) => {
          const pct = total ? Math.round((a.count / total) * 100) : 0;
          return `<li class="${a.count ? "" : "zero"}"><span>${TIERS[a.tier][0]}</span><span>${esc(a.name)}</span>
            <span class="n">${a.count ? `${a.count} · ${pct}%` : "–"}</span><span class="bar" style="width:${pct}%"></span></li>`;
        }).join("")}</ul>
        ${q.guesses.length ? `<div class="guesses"><h5>Tried but not on the list (${q.guesses.length})</h5><div class="guess-list">${q.guesses.map((g, i) => `
          <div class="add-row"><span>${esc(g.text)}${g.nearMiss ? ' <span class="tag">near miss</span>' : ""}</span>
            <span class="n">×${g.count}</span>
            <select data-tier="${i}">${Object.entries(TIERS).map(([t, v]) => `<option value="${t}" ${t === "5" ? "selected" : ""}>${v[0]} ${t}</option>`).join("")}</select>
            <button data-add="${i}">Add</button></div>`).join("")}</div></div>` : `<div class="guesses"><h5>Tried but not on the list</h5><p class="muted">None yet.</p></div>`}`;
      card.querySelector("[data-edit]").onclick = () => openEditor(questions.find((x) => x.id === q.id));
      for (const b of card.querySelectorAll("[data-add]")) {
        b.onclick = async () => {
          const g = q.guesses[b.dataset.add];
          const tier = Number(card.querySelector(`[data-tier="${b.dataset.add}"]`).value);
          try {
            await api("/api/admin/add-answer", { id: q.id, text: g.text, tier });
            toast(`Added "${g.text}" as a ${TIERS[tier][1]}`);
            await loadQuestions();
            loadDay(n);
          } catch (err) { toast(err.message); }
        };
      }
      wrap.append(card);
    }
  }

  // ---------- Questions ----------
  async function loadQuestions() {
    const r = await api("/api/admin/questions");
    questions = r.questions;
    categories = r.categories;
    if (!$("q-cat").options.length) {
      $("q-cat").innerHTML = `<option value="">All categories</option>` +
        categories.map((c) => `<option value="${c.cat}">${esc(c.name)}</option>`).join("");
      $("ed-cat").innerHTML = categories.map((c) => `<option value="${c.cat}">${esc(c.name)}</option>`).join("");
    }
    renderQuestions();
  }

  function renderQuestions() {
    const cat = $("q-cat").value;
    const term = $("q-search").value.trim().toLowerCase();
    const showRetired = $("q-retired").checked;
    const list = $("q-list");
    list.innerHTML = "";
    for (const c of categories) {
      if (cat && c.cat !== cat) continue;
      const qs = questions.filter((q) => q.cat === c.cat && (showRetired || !q.retired) &&
        (!term || q.q.toLowerCase().includes(term) || q.a.some((a) => a.toLowerCase().includes(term))));
      if (!qs.length) continue;
      const h = document.createElement("div");
      h.className = "cat-title";
      h.textContent = `${c.name} (${qs.length})`;
      list.append(h);
      for (const q of qs) {
        const row = document.createElement("div");
        row.className = `card q-row${q.retired ? " retired" : ""}`;
        row.innerHTML = `
          <div><div class="p">${esc(q.q)}</div>
            <div class="s">${q.answerCount} answers · ${q.uses ? `used ${q.uses}× (last #${q.lastUsed})` : "not used yet"} · ${esc(q.id)}</div></div>
          <div>${q.tomorrow ? '<span class="tag next">tomorrow</span>' : ""}${q.retired ? '<span class="tag retired">retired</span>' : ""}${q.warnings.length ? `<span class="tag warn" title="${esc(q.warnings.join("\n"))}">${q.warnings.length} warning${q.warnings.length > 1 ? "s" : ""}</span>` : ""}</div>`;
        row.onclick = () => openEditor(q);
        list.append(row);
      }
    }
    if (!list.children.length) list.innerHTML = `<p class="muted">No questions match.</p>`;
  }

  $("q-cat").onchange = renderQuestions;
  $("q-search").oninput = renderQuestions;
  $("q-retired").onchange = renderQuestions;
  $("q-new").onclick = () => openEditor(null);

  // ---------- Editor ----------
  $("tier-key").innerHTML = Object.entries(TIERS).map(([t, v]) => `<span>${t} = ${v[0]} ${v[1]}, ${v[2]} km</span>`).join("");

  function openEditor(q) {
    editing = q;
    $("ed-err").textContent = "";
    $("ed-title").textContent = q ? "Edit question" : "New question";
    $("ed-cat").value = q ? q.cat : ($("q-cat").value || categories[0].cat);
    $("ed-cat").disabled = !!q;
    $("ed-id").textContent = q ? `${q.id}${q.uses ? ` · used ${q.uses}×` : ""}` : "";
    $("ed-q").value = q ? q.q : "Name ";
    $("ed-note").value = q?.note || "";
    $("ed-people").checked = !!q?.people;
    $("ed-opt").value = (q?.opt || []).join(", ");
    $("ed-a").value = (q?.a || []).join("\n");
    $("ed-miss").value = Object.entries(q?.miss || {}).map(([k, v]) => `${k} = ${v}`).join("\n");
    const btn = $("ed-retire");
    btn.classList.toggle("hidden", !q);
    btn.textContent = q?.retired ? "Restore" : q?.uses ? "Retire" : "Delete";
    $("editor").showModal();
    $("ed-q").focus();
  }

  const closeEditor = () => $("editor").close();
  $("ed-close").onclick = closeEditor;
  $("ed-cancel").onclick = closeEditor;

  $("editor-form").onsubmit = async (e) => {
    e.preventDefault();
    $("ed-err").textContent = "";
    const miss = {};
    for (const line of $("ed-miss").value.split("\n")) {
      const i = line.indexOf("=");
      if (i > 0) miss[line.slice(0, i).trim()] = line.slice(i + 1).trim();
      else if (line.trim()) { $("ed-err").textContent = `Near miss needs "guess = reason": ${line}`; return; }
    }
    const body = {
      id: editing?.id, cat: $("ed-cat").value, q: $("ed-q").value, note: $("ed-note").value,
      people: $("ed-people").checked,
      opt: $("ed-opt").value.split(",").map((s) => s.trim()).filter(Boolean),
      a: $("ed-a").value.split("\n").map((s) => s.trim()).filter(Boolean),
      miss,
    };
    try {
      const r = await api("/api/admin/question", body);
      closeEditor();
      toast(r.warnings.length ? `Saved, with ${r.warnings.length} warning(s): ${r.warnings[0]}` : "Saved");
      await loadQuestions();
      if (selectedDay) loadDay(selectedDay);
    } catch (err) {
      $("ed-err").textContent = err.message;
    }
  };

  $("ed-retire").onclick = async () => {
    const q = editing;
    const action = q.retired ? "restore" : q.uses ? "retire" : "delete";
    if (action === "delete" && !confirm("Delete this question for good?")) return;
    try {
      await api("/api/admin/question-status", { id: q.id, action });
      closeEditor();
      toast(action === "restore" ? "Restored" : action === "retire" ? "Retired. It won't be picked again." : "Deleted");
      await loadQuestions();
    } catch (err) {
      $("ed-err").textContent = err.message;
    }
  };

  $("editor").addEventListener("click", (e) => { if (e.target === $("editor")) closeEditor(); });

  // ---------- Suggestions ----------
  async function loadSuggestions() {
    const data = await api("/api/admin/suggestions");
    const open = data.suggestions.filter((s) => s.status === "open");
    const closed = data.suggestions.filter((s) => s.status !== "open");
    const row = (s) => `
      <article class="suggestion ${s.status === "open" ? "" : "done"}">
        <p>${esc(s.text)}</p>
        <div class="s">${esc(s.name || "Player")}${s.category ? " · " + esc(s.category) : ""} · ${new Date(s.created * 1000).toLocaleString("en-IE")}</div>
        <button type="button" data-id="${s.id}" data-action="${s.status === "open" ? "dismiss" : "restore"}">${s.status === "open" ? "Dismiss" : "Restore"}</button>
      </article>`;
    $("suggestion-list").innerHTML = (open.length || closed.length)
      ? `${open.map(row).join("") || "<p class='muted'>No open suggestions.</p>"}${closed.length ? `<h3>Dismissed</h3>${closed.map(row).join("")}` : ""}`
      : "<p class='muted'>No suggestions yet.</p>";
    for (const b of $("suggestion-list").querySelectorAll("button")) {
      b.onclick = async () => {
        await api("/api/admin/suggestion-status", { id: Number(b.dataset.id), action: b.dataset.action });
        loadSuggestions();
      };
    }
  }

  // ---------- Admin users ----------
  let me = "";

  async function loadUsers() {
    $("user-err").textContent = "";
    $("who").textContent = me ? `Signed in as ${me}` : "";
    const data = await api("/api/admin/users");
    $("user-list").innerHTML = data.users.map((u) => `
      <li><span>${esc(u.username)}${u.username === me ? ' <span class="tag next">you</span>' : ""}</span>
        ${u.username === me ? "" : `<button type="button" data-user="${esc(u.username)}">Remove</button>`}</li>`).join("");
    for (const b of $("user-list").querySelectorAll("button")) {
      b.onclick = async () => {
        if (!confirm(`Remove admin ${b.dataset.user}?`)) return;
        try {
          await api("/api/admin/users/remove", { username: b.dataset.user });
          toast(`Removed ${b.dataset.user}`);
          loadUsers();
        } catch (err) { $("user-err").textContent = err.message; }
      };
    }
  }

  $("user-add").onsubmit = async (e) => {
    e.preventDefault();
    $("user-err").textContent = "";
    try {
      await api("/api/admin/users", { username: $("new-user").value, password: $("new-pass").value });
      toast(`Added ${$("new-user").value.trim()}`);
      $("new-user").value = "";
      $("new-pass").value = "";
      loadUsers();
    } catch (err) { $("user-err").textContent = err.message; }
  };

  $("pass-form").onsubmit = async (e) => {
    e.preventDefault();
    $("pass-err").textContent = "";
    if ($("pass-new").value !== $("pass-again").value) {
      $("pass-err").textContent = "The new passwords don't match.";
      return;
    }
    try {
      await api("/api/admin/password", { current: $("pass-current").value, password: $("pass-new").value });
      $("pass-current").value = $("pass-new").value = $("pass-again").value = "";
      toast("Password changed");
    } catch (err) { $("pass-err").textContent = err.message; }
  };

  // ---------- Boot ----------
  api("/api/admin/me").then((r) => { me = r.username || ""; showAdmin(); }).catch(() => showLogin());
})();
