(() => {
  const $ = (id) => document.getElementById(id);
  const MISS = { emoji: "🌊", name: "The currach drifted", km: 0 };

  const newPid = () => {
    const b = new Uint8Array(16);
    crypto.getRandomValues(b);
    return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  };
  let pid = localStorage.getItem("currach:pid") || newPid();
  localStorage.setItem("currach:pid", pid);
  let accountEmail = "";

  let day = null;       // payload from server
  let state = null;     // { answers: [..7], started: [..7] }
  let slot = 0;
  let timer = null;
  let slotDone = false;
  let busy = false;
  let playerName = localStorage.getItem("currach:name") || "";
  let pendingJoin = (new URLSearchParams(location.search).get("join") || "").toUpperCase();
  let openLeague = null;
  let leaguePeriod = "day";

  const keyFor = (n) => `currach:day:${n}`;
  const loadState = (n) => {
    try { return JSON.parse(localStorage.getItem(keyFor(n))) || null; } catch { return null; }
  };
  const saveState = () => localStorage.setItem(keyFor(day.day), JSON.stringify(state));
  const kmOf = (s) => (s.answers || []).reduce((t, a) => t + (a && a.km ? a.km : 0), 0);

  async function api(path, body) {
    const res = await fetch(path, body
      ? { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : { credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
    return data;
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), 2200);
  }

  function show(id) {
    for (const s of document.querySelectorAll(".screen")) s.classList.toggle("hidden", s.id !== id);
  }

  // ---------- Map ----------
  const path = $("route-path");
  const done = $("route-done");
  let pathLen = 0;

  function drawMap() {
    pathLen = path.getTotalLength();
    done.style.strokeDasharray = `${pathLen}`;
    const g = $("stops");
    g.innerHTML = "";
    const { stops, marks } = day.route;
    stops.forEach((name, i) => {
      const p = path.getPointAtLength((marks[i] / 700) * pathLen);
      const above = i % 2 === 1;
      const anchor = i === 0 ? "start" : i === stops.length - 1 ? "end" : "middle";
      const dx = i === 0 ? -10 : i === stops.length - 1 ? 10 : 0;
      const el = document.createElementNS("http://www.w3.org/2000/svg", "g");
      el.setAttribute("class", "stop");
      el.dataset.km = marks[i];
      el.innerHTML = `
        <circle cx="${p.x}" cy="${p.y}" r="8"></circle>
        <text x="${p.x + dx}" y="${p.y + (above ? -42 : 36)}" text-anchor="${anchor}">${escapeHtml(name)}</text>
        <text class="km-lbl" x="${p.x + dx}" y="${p.y + (above ? -22 : 56)}" text-anchor="${anchor}">${marks[i]} km</text>`;
      g.appendChild(el);
    });
    $("journey-no").textContent = `Voyage #${String(day.day).padStart(3, "0")}`;
    $("route-name").textContent = day.route.name;
    moveBoat(kmOf(state), false);
  }

  function moveBoat(km, animate = true) {
    const frac = Math.min(km, 700) / 700;
    const p = path.getPointAtLength(frac * pathLen);
    const boat = $("boat");
    if (!animate) { boat.style.transition = "none"; done.style.transition = "none"; }
    boat.style.transform = `translate(${p.x}px, ${p.y - 16}px)`;
    done.style.strokeDashoffset = `${pathLen * (1 - frac)}`;
    if (!animate) requestAnimationFrame(() => { boat.style.transition = ""; done.style.transition = ""; });
    for (const s of document.querySelectorAll(".stop")) s.classList.toggle("reached", km >= Number(s.dataset.km));
    $("km-total").textContent = `${km} km`;
  }

  function reachedStop(km) {
    const { stops, marks } = day.route;
    let i = 0;
    marks.forEach((m, j) => { if (km >= m) i = j; });
    return { name: stops[i], next: stops[i + 1], nextKm: marks[i + 1] };
  }

  // ---------- Tiers ----------
  function renderTiers() {
    const tiers = Object.values(day.tiers);
    $("tier-strip").innerHTML = tiers.map((t) =>
      `<div class="tier"><span class="e">${t.emoji}</span><span class="n">${t.name}</span><span class="k">${t.km} km</span></div>`).join("");
    $("help-tiers").innerHTML = tiers.map((t) =>
      `<div class="help-tier"><span class="e">${t.emoji}</span><span>${t.name}<small>${t.odds}</small></span><span class="k">${t.km} km</span></div>`).join("");
  }

  // ---------- Play ----------
  function firstOpenSlot() {
    return state.answers.findIndex((a) => !a);
  }

  async function start() {
    // A question left mid-way (reload or closed tab) counts as drifted.
    for (let i = 0; i < 7; i++) {
      if (state.started[i] && !state.answers[i]) await recordMiss(i);
    }
    next();
  }

  function next() {
    slot = firstOpenSlot();
    if (slot === -1) return finish();
    const q = day.questions[slot];
    state.started[slot] = true;
    saveState();
    slotDone = false;
    $("q-cat").textContent = q.category;
    $("q-count").textContent = `${slot + 1} of 7`;
    $("q-prompt").textContent = q.prompt;
    $("q-note").textContent = q.note;
    $("feedback").textContent = "";
    $("feedback").className = "feedback";
    $("reveal").classList.add("hidden");
    $("guess-form").classList.remove("hidden");
    $("timer-fill").parentElement.classList.remove("hidden");
    document.querySelector(".q-meta").classList.remove("hidden");
    $("guess").value = "";
    show("screen-play");
    setTimeout(() => $("guess").focus(), 30);
    runTimer(day.seconds);
  }

  function runTimer(seconds) {
    cancelAnimationFrame(timer);
    const end = performance.now() + seconds * 1000;
    const fill = $("timer-fill");
    const tick = () => {
      const left = Math.max(0, end - performance.now());
      fill.style.transform = `scaleX(${left / (seconds * 1000)})`;
      $("timer-num").textContent = Math.ceil(left / 1000);
      $("timer-fill").parentElement.classList.toggle("low", left < 6000);
      if (left <= 0) return timeUp();
      timer = requestAnimationFrame(tick);
    };
    tick();
  }

  async function timeUp() {
    if (slotDone) return;
    slotDone = true;
    await recordMiss(slot);
    reveal(state.answers[slot]);
  }

  async function recordMiss(i) {
    let result = { status: "miss" };
    try { result = await api("/api/miss", { day: day.day, slot: i, player: pid }); } catch {}
    state.answers[i] = toAnswer(result);
    saveState();
  }

  function toAnswer(r) {
    if (r.status === "correct") return { answer: r.answer, tier: r.tier, km: r.km };
    return { miss: true, km: 0 };
  }

  async function submit(text) {
    if (slotDone || busy) return;
    text = text.trim();
    if (!text) return;
    busy = true;
    $("btn-send").disabled = true;
    try {
      const asked = slot;
      const r = await api("/api/guess", { day: day.day, slot: asked, text, player: pid });
      if (slotDone || slot !== asked) return;
      if (r.status === "correct" || r.locked) {
        slotDone = true;
        cancelAnimationFrame(timer);
        state.answers[slot] = toAnswer(r);
        saveState();
        reveal(state.answers[slot]);
      } else if (r.status === "suggest") {
        suggest(r.options);
      } else if (r.status === "nearmiss" || r.status === "ambiguous") {
        feedback(r.reason, true);
      } else if (r.status === "wrong") {
        feedback(pick(["Not on the list. Keep rowing!", "Not that one. Try another.", "No luck. Have another go."]), true);
        $("guess").value = "";
      }
    } catch (e) {
      feedback("Couldn't reach the harbour. Check your connection.", true);
    } finally {
      busy = false;
      $("btn-send").disabled = false;
      if (!slotDone) $("guess").focus();
    }
  }

  const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];

  function feedback(msg, bad) {
    const f = $("feedback");
    f.className = "feedback" + (bad ? " bad" : "");
    f.textContent = msg;
    if (bad) {
      const g = $("guess");
      g.classList.remove("shake");
      void g.offsetWidth;
      g.classList.add("shake");
    }
  }

  function suggest(options) {
    const f = $("feedback");
    f.className = "feedback";
    f.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "suggest";
    wrap.append("Did you mean ");
    for (const o of options) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = o;
      b.onclick = () => submit(o);
      wrap.append(b);
    }
    const no = document.createElement("button");
    no.type = "button";
    no.className = "no";
    no.textContent = "No";
    no.onclick = () => { f.innerHTML = ""; $("guess").select(); };
    wrap.append(no);
    f.append(wrap);
  }

  function rarityNote(tier) {
    if (tier >= 6) return "Hardly anyone gives this answer.";
    if (tier >= 5) return "Very few players give this answer.";
    if (tier >= 4) return "Not many players give this answer.";
    if (tier >= 3) return "A fair few players give this answer.";
    if (tier >= 2) return "Plenty of players give this answer.";
    return "Lots of players give this answer.";
  }

  function reveal(a) {
    $("guess-form").classList.add("hidden");
    $("feedback").textContent = "";
    $("timer-fill").parentElement.classList.add("hidden");
    document.querySelector(".q-meta").classList.add("hidden");
    const t = a.miss ? MISS : day.tiers[a.tier];
    const km = kmOf(state);
    $("reveal").classList.remove("hidden");
    $("reveal").classList.toggle("miss", !!a.miss);
    $("reveal-kicker").textContent = `Question ${slot + 1} of 7`;
    $("reveal-emoji").textContent = t.emoji;
    $("reveal-rarity").textContent = a.miss ? "No distance" : `Rarity tier ${a.tier}`;
    $("reveal-creature").textContent = a.miss ? "The currach drifted" : t.name;
    $("reveal-km").textContent = a.miss ? "+0 km" : `+${t.km} km`;
    $("reveal-quote").textContent = a.miss
      ? "Time ran out, so the currach stayed where it was."
      : `“${a.answer}” ${rarityNote(a.tier)}`;
    $("reveal-answer").textContent = a.miss ? "Time's up" : a.answer;
    $("reveal-reached").textContent = `Reached ${km} km`;
    $("rarity-scale").innerHTML = Object.entries(day.tiers).map(([tier, info]) =>
      `<div class="${!a.miss && Number(tier) === a.tier ? "on" : ""}"><span class="e">${info.emoji}</span><span class="k">${info.km}</span></div>`
    ).join("");
    $("reveal-odds").textContent = a.miss ? "A missed question adds nothing." : `Given by ${t.odds}.`;
    $("btn-next").textContent = slot === 6 ? "See results" : `Next question (${slot + 2} of 7)`;
    moveBoat(km);
    $("btn-next").focus();
  }

  // ---------- Results ----------
  function recordStats() {
    if (day.day !== day.today) return;
    const s = JSON.parse(localStorage.getItem("currach:stats") || "{}");
    s[day.day] = kmOf(state);
    localStorage.setItem("currach:stats", JSON.stringify(s));
  }

  async function loadStats() {
    try {
      const data = await api(`/api/stats?player=${pid}`);
      localStorage.setItem("currach:stats", JSON.stringify(data.scores || {}));
    } catch {}
  }

  function renderStats() {
    const s = JSON.parse(localStorage.getItem("currach:stats") || "{}");
    const days = Object.keys(s).map(Number);
    let streak = 0;
    for (let n = day.today; s[n] !== undefined; n--) streak++;
    const best = days.length ? Math.max(...days.map((d) => s[d])) : 0;
    const avg = days.length ? Math.round(days.reduce((t, d) => t + s[d], 0) / days.length) : 0;
    $("stats").innerHTML = `
      <div><b>${days.length}</b><span>voyages</span></div>
      <div><b>${streak}</b><span>day streak</span></div>
      <div><b>${best}</b><span>best km</span></div>
      <div><b>${avg}</b><span>average km</span></div>`;
  }

  function trail() {
    return state.answers.map((a) => (a.miss ? MISS.emoji : day.tiers[a.tier].emoji)).join("");
  }

  async function finish() {
    cancelAnimationFrame(timer);
    recordStats();
    await loadStats();
    const km = kmOf(state);
    moveBoat(km, false);
    $("res-km").textContent = `${km} km`;
    $("res-eyebrow").textContent = `Voyage #${String(day.day).padStart(3, "0")} · ${day.route.name}`;
    const r = reachedStop(km);
    $("res-reached").textContent = km >= 700
      ? `A perfect voyage, all the way to ${r.name}!`
      : `You made it past ${r.name}.` + (r.next ? ` ${r.nextKm - km} km short of ${r.next}.` : "");
    $("res-trail").textContent = trail();
    renderStats();
    renderVoyageStats(null);
    countdown();
    show("screen-results");
    try {
      const res = await api(`/api/results/${day.day}?player=${pid}`);
      renderVoyageStats(res.spread);
      renderResults(res.results);
    } catch (e) {
      $("res-list").innerHTML = `<p class="fine">Couldn't load what everyone said: ${escapeHtml(e.message)}</p>`;
    }
  }

  function renderVoyageStats(spread) {
    const km = kmOf(state);
    const stops = day.route.stops.map((name) => `<span>${escapeHtml(name)}</span>`).join("");
    let better = "Finish today's voyage to compare with everyone else.";
    if (spread && spread.betterThan !== null && spread.players) {
      better = spread.players === 1
        ? "You're the first finished voyage so far."
        : `Better than ${spread.betterThan}% of players`;
    }
    $("voyage-stats").innerHTML = `
      <div class="spread">
        ${spreadCurve(spread && spread.scores ? spread.scores : [km], km)}
        <div class="spread-axis"><span>0</span><span>120</span><span>280</span><span>450</span><span>700</span></div>
        <div class="spread-stops">${stops}</div>
      </div>
      <p class="better">${escapeHtml(better)}</p>
      <div class="log-head"><h3>Voyage log</h3><span>Higher is rarer</span></div>
      <div class="journey-log">
        <div class="log-scale"><span>100</span><span>75</span><span>55</span><span>40</span><span>25</span><span>10</span></div>
        <div class="log-cols">${state.answers.map((a, i) => {
          const score = a && !a.miss ? a.km : 0;
          const beast = a && !a.miss ? day.tiers[a.tier].emoji : MISS.emoji;
          const h = Math.max(8, Math.round((score / 100) * 120));
          return `<div class="log-col"><span class="km">${score}</span><span class="beast">${beast}</span><span class="stem" style="height:${h}px"></span><span class="n">${i + 1}</span></div>`;
        }).join("")}</div>
      </div>
      <div class="animals">
        <div class="animals-head"><h3>The creatures</h3></div>
        ${Object.values(day.tiers).map((t) =>
          `<div class="animal-row"><span>${t.emoji}</span><span>${escapeHtml(t.name)}</span><span class="k">${t.km} km</span><span class="o">${escapeHtml(t.odds)}</span></div>`
        ).join("")}
      </div>`;
  }

  function spreadCurve(scores, mine) {
    const bins = Array(15).fill(0);
    for (const km of scores) bins[Math.min(14, Math.max(0, Math.round(km / 50)))] += 1;
    const peak = Math.max(...bins, 1);
    const w = 640, h = 120, pad = 8;
    const pts = bins.map((n, i) => {
      const x = pad + (i / 14) * (w - pad * 2);
      const y = h - pad - (n / peak) * (h - pad * 2);
      return [x, y];
    });
    const line = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
    const area = `${line} L${pts[pts.length - 1][0].toFixed(1)} ${h - pad} L${pts[0][0].toFixed(1)} ${h - pad} Z`;
    const youX = pad + (Math.min(700, Math.max(0, mine)) / 700) * (w - pad * 2);
    return `<svg viewBox="0 0 ${w} ${h + 18}" role="img" aria-label="Where your voyage sits among finished players">
      <path d="${area}" fill="rgba(242,193,78,.35)"></path>
      <path d="${line}" fill="none" stroke="#f2c14e" stroke-width="3"></path>
      <circle cx="${youX.toFixed(1)}" cy="16" r="5" fill="#e9f5f2"></circle>
      <text x="${youX.toFixed(1)}" y="12" text-anchor="middle" fill="#e9f5f2" font-size="11">YOU</text>
    </svg>`;
  }

  function renderResults(results) {
    $("res-list").innerHTML = "";
    for (const q of results) {
      const mine = state.answers[q.slot];
      const t = mine.miss ? MISS : day.tiers[mine.tier];
      const players = q.players || 1;
      const same = mine.miss ? q.missed : (q.answers.find((a) => a.name === mine.answer) || {}).count || 0;
      const pct = Math.round((same / players) * 100);
      const given = q.answers.filter((a) => a.count > 0);
      const unsaid = q.answers.filter((a) => a.count === 0);
      const card = document.createElement("div");
      card.className = "card res-q";
      card.innerHTML = `
        <h4>${slotLabel(q.slot)} ${escapeHtml(q.prompt)}</h4>
        <div class="mine"><span class="e">${t.emoji}</span>
          <span>${mine.miss ? "No answer" : `<b>${escapeHtml(mine.answer)}</b> · ${t.name}`}</span>
          <span class="km">${mine.km} km</span></div>
        <div class="sub">${pct}% of ${q.players} ${q.players === 1 ? "player" : "players"} ${mine.miss ? "ran out of time" : "said this"}</div>
        <details><summary>All ${q.answers.length} answers</summary>
          <ul class="ans-list">${[...given, ...unsaid].map((a) => {
            const p = Math.round((a.count / players) * 100);
            const you = !mine.miss && a.name === mine.answer ? " you" : "";
            return `<li class="${you}"><span>${day.tiers[a.tier].emoji}</span><span>${escapeHtml(a.name)}</span>
              <span class="pct">${a.count ? p + "%" : "nobody"}</span><span class="bar" style="width:${p}%"></span></li>`;
          }).join("")}</ul>
        </details>`;
      $("res-list").append(card);
    }
  }

  const slotLabel = (i) => `${i + 1}.`;

  function countdown() {
    const target = Date.now() + day.nextReset * 1000;
    const tick = () => {
      const s = Math.max(0, Math.floor((target - Date.now()) / 1000));
      const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
      $("res-next").textContent = day.day === day.today
        ? `Next voyage in ${h}h ${m}m`
        : `This was a past voyage. Today's is #${day.today}.`;
    };
    tick();
    clearInterval(countdown._i);
    countdown._i = setInterval(tick, 30000);
  }

  async function share() {
    const km = kmOf(state);
    const text = `Currach #${day.day} 🛶 ${km} km\n${day.route.name}\n${trail()}\n${location.origin}`;
    if (navigator.share && /Mobi|Android|iPhone/i.test(navigator.userAgent)) {
      try { await navigator.share({ text }); return; } catch {}
    }
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.append(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    toast("Copied! Paste it in the group chat.");
  }

  // ---------- Archive ----------
  async function openArchive() {
    const list = $("archive-list");
    list.innerHTML = "<li class='fine'>Loading…</li>";
    $("dlg-archive").showModal();
    try {
      const a = await api("/api/archive");
      list.innerHTML = a.days.map((d) => {
        const st = loadState(d.day);
        const finished = st && st.answers.every(Boolean);
        const label = finished ? `${kmOf(st)} km` : d.day === a.today ? "Today" : "Sail";
        const date = new Date(d.date + "T12:00:00").toLocaleDateString("en-IE", { weekday: "short", day: "numeric", month: "short" });
        return `<li><a href="/?day=${d.day}"><span>#${String(d.day).padStart(3, "0")} · ${escapeHtml(d.route)}<br><span class="d">${date}</span></span><span class="r">${label}</span></a></li>`;
      }).join("");
    } catch {
      list.innerHTML = "<li class='fine'>Couldn't load the log.</li>";
    }
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ---------- Name ----------
  function greet() {
    const hello = $("hello");
    if (!playerName) { hello.classList.add("hidden"); return; }
    hello.textContent = `Fáilte, ${playerName}`;
    hello.classList.remove("hidden");
  }

  function clearDayState() {
    const drop = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith("currach:day:")) drop.push(k);
    }
    drop.forEach((k) => localStorage.removeItem(k));
  }

  async function restoreProgress() {
    if (!day) return;
    try {
      const data = await api(`/api/progress/${day.day}?player=${pid}`);
      const next = accountEmail
        ? { answers: Array(7).fill(null), started: Array(7).fill(false) }
        : (state || { answers: Array(7).fill(null), started: Array(7).fill(false) });
      for (const play of data.plays) {
        next.started[play.slot] = true;
        next.answers[play.slot] = play.status === "correct"
          ? { answer: play.answer, tier: play.tier, km: play.km }
          : { miss: true, km: 0 };
      }
      if (accountEmail || data.plays.length) {
        state = next;
        saveState();
      }
    } catch {}
    await loadStats();
  }

  function rememberPlayer(id, name) {
    pid = id;
    localStorage.setItem("currach:pid", pid);
    if (name) {
      playerName = name;
      localStorage.setItem("currach:name", playerName);
    }
  }

  function showAccount() {
    $("account-err").textContent = "";
    $("account-user-err").textContent = "";
    $("account-guest").classList.toggle("hidden", !!accountEmail);
    $("account-user").classList.toggle("hidden", !accountEmail);
    $("account-email").textContent = accountEmail ? `Signed in as ${accountEmail}` : "";
    $("dlg-account").showModal();
  }

  async function refreshAccount() {
    try {
      const me = await api("/api/account");
      accountEmail = me.signedIn ? me.email : "";
      if (me.signedIn && me.player) rememberPlayer(me.player, me.name);
    } catch {
      accountEmail = "";
    }
  }

  async function useAccount(data) {
    accountEmail = data.email || "";
    rememberPlayer(data.player, data.name);
    clearDayState();
    $("dlg-account").close();
    if (!day) return location.reload();
    if (!playerName) return askName(false);
    await restoreProgress();
    greet();
    await afterName();
  }

  function askName(changing) {
    $("name-title").textContent = changing ? "Change your name" : "What should we call you?";
    $("name-note").textContent = changing
      ? "This is the name your leagues will see."
      : "Your name is saved on this device, so the game knows you when you come back. It shows on any league you join.";
    $("player-name").value = playerName;
    $("name-err").textContent = "";
    show("screen-name");
    setTimeout(() => $("player-name").focus(), 30);
  }

  async function saveName(name) {
    const r = await api("/api/me", { player: pid, name });
    playerName = r.name;
    localStorage.setItem("currach:name", playerName);
  }

  async function afterName() {
    greet();
    if (pendingJoin) {
      const code = pendingJoin;
      pendingJoin = "";
      history.replaceState({}, "", location.pathname);
      try {
        const joined = await api("/api/leagues/join", { player: pid, code });
        toast(joined.already ? `You're already in ${joined.name}` : `Joined ${joined.name}`);
        openLeagues(joined.code);
      } catch (e) {
        toast(e.message);
      }
    }
    continueBoot();
  }

  // ---------- Leagues ----------
  function inviteLink(code) {
    return `${location.origin}/?join=${code}`;
  }

  async function openLeagues(code) {
    $("league-err").textContent = "";
    $("dlg-leagues").showModal();
    if (code) return showLeague(code);
    $("league-view").classList.add("hidden");
    $("leagues-home").classList.remove("hidden");
    const list = $("league-list");
    list.innerHTML = "<li class='fine'>Loading…</li>";
    try {
      const data = await api(`/api/leagues?player=${pid}`);
      if (!data.leagues.length) {
        list.innerHTML = "<li class='fine left'>You're not in a league yet. Start one, or join with a code.</li>";
        return;
      }
      list.innerHTML = data.leagues.map((l) =>
        `<li><button type="button" data-code="${escapeHtml(l.code)}"><span>${escapeHtml(l.name)}<br><span class="meta">${l.members} ${l.members === 1 ? "member" : "members"} · ${escapeHtml(l.code)}</span></span><span>›</span></button></li>`
      ).join("");
      for (const b of list.querySelectorAll("button")) b.onclick = () => showLeague(b.dataset.code);
    } catch (e) {
      list.innerHTML = `<li class='fine'>${escapeHtml(e.message)}</li>`;
    }
  }

  function answerList(r) {
    if (!r.answers) return `<p class="fine left">Hasn't finished today's voyage.</p>`;
    return `<ol class="their-answers">${r.answers.map((a) => {
      const creature = a.answer ? day.tiers[a.tier] : null;
      return `<li><span class="q">${escapeHtml(a.prompt)}</span>
        <span class="a">${creature ? `${creature.emoji} ${escapeHtml(a.answer)} · ${a.km} km` : "No answer"}</span></li>`;
    }).join("")}</ol>`;
  }

  async function showLeague(code) {
    openLeague = code;
    $("leagues-home").classList.add("hidden");
    $("league-view").classList.remove("hidden");
    $("league-title").textContent = "Loading…";
    $("league-board").tBodies[0].innerHTML = "";
    try {
      const data = await api(`/api/league/${code}?player=${pid}&period=${leaguePeriod}`);
      $("league-title").textContent = data.name;
      $("league-code-show").textContent = data.code;
      $("league-note").textContent = data.todayHidden
        ? "Finish today's voyage to see today's scores. The week and month hide today until then too."
        : leaguePeriod === "day" ? "Today's voyage, once each person has finished."
        : leaguePeriod === "week" ? "Monday to today. A win is the furthest that day, when at least two of you played."
        : "This calendar month, Irish time.";
      for (const b of $("league-periods").querySelectorAll("button")) {
        b.classList.toggle("active", b.dataset.period === leaguePeriod);
      }
      $("league-board").tBodies[0].innerHTML = data.rows.map((r, i) => `
        <tr class="${r.you ? "you" : ""}">
          <td>${r.rank}</td>
          <td>${escapeHtml(r.name)}${r.you ? " · you" : ""}${data.todayHidden ? "" : ` <button type="button" class="peek" data-row="${i}" aria-expanded="false" aria-label="Show ${escapeHtml(r.name)}'s answers">▸</button>`}</td>
          <td class="km">${leaguePeriod === "day" ? (r.todayKm ?? "–") : r.km}</td>
          <td>${r.played}</td>
          <td>${r.wins}</td>
        </tr>
        <tr class="answers hidden" data-for="${i}"><td colspan="5">${answerList(r)}</td></tr>`).join("")
        || `<tr><td colspan="5">Nobody here yet.</td></tr>`;
      for (const b of $("league-board").querySelectorAll(".peek")) {
        b.onclick = () => {
          const open = b.getAttribute("aria-expanded") === "true";
          b.setAttribute("aria-expanded", open ? "false" : "true");
          b.textContent = open ? "▸" : "▾";
          $("league-board").querySelector(`tr.answers[data-for="${b.dataset.row}"]`).classList.toggle("hidden", open);
        };
      }
    } catch (e) {
      $("league-title").textContent = "League";
      $("league-note").textContent = e.message;
    }
  }

  // ---------- Boot ----------
  function continueBoot() {
    if (day.day !== day.today) {
      $("intro-title").textContent = `Voyage #${day.day}, from the log`;
      $("intro-fine").innerHTML = `A past voyage. <a href="/" style="color:var(--accent)">Today's is #${day.today}.</a>`;
    }
    if (state.answers.every(Boolean)) return finish();
    if (state.started.some(Boolean)) {
      $("btn-start").textContent = "Keep sailing";
      $("intro-title").textContent = "Back on board";
    }
    greet();
    show("screen-intro");
  }

  async function boot() {
    const want = Number(new URLSearchParams(location.search).get("day"));
    try {
      day = await api(want ? `/api/day/${want}` : "/api/today");
    } catch (e) {
      $("intro-title").textContent = "The harbour's closed";
      $("intro-fine").textContent = e.message || "Couldn't load today's voyage.";
      $("btn-start").disabled = true;
      show("screen-intro");
      return;
    }
    state = loadState(day.day) || { answers: Array(7).fill(null), started: Array(7).fill(false) };
    renderTiers();
    drawMap();
    await refreshAccount();
    try {
      const me = await api(`/api/me?player=${pid}`);
      if (me.name) {
        playerName = me.name;
        localStorage.setItem("currach:name", playerName);
      } else if (playerName && !accountEmail) {
        await saveName(playerName);
      }
    } catch {}
    await restoreProgress();
    if (!playerName) return askName(false);
    afterName();
  }

  $("name-form").onsubmit = async (e) => {
    e.preventDefault();
    $("name-err").textContent = "";
    try {
      await saveName($("player-name").value);
      afterName();
    } catch (err) {
      $("name-err").textContent = err.message;
    }
  };
  $("btn-start").onclick = () => { $("btn-start").disabled = true; start(); };
  $("btn-next").onclick = () => next();
  $("guess-form").onsubmit = (e) => { e.preventDefault(); submit($("guess").value); };
  $("btn-share").onclick = share;
  $("btn-suggest").onclick = () => {
    $("suggest-err").textContent = "";
    $("suggest-cat").innerHTML = `<option value="">Any category</option>` + day.questions.map((q) =>
      `<option value="${escapeHtml(q.cat)}">${escapeHtml(q.category)}</option>`).join("");
    $("dlg-suggest").showModal();
    setTimeout(() => $("suggest-text").focus(), 30);
  };
  $("suggest-form").onsubmit = async (e) => {
    e.preventDefault();
    $("suggest-err").textContent = "";
    try {
      await api("/api/suggest", {
        player: pid,
        day: day.day,
        category: $("suggest-cat").value,
        text: $("suggest-text").value,
      });
      $("suggest-text").value = "";
      $("dlg-suggest").close();
      toast("Suggestion sent");
    } catch (err) {
      $("suggest-err").textContent = err.message;
    }
  };
  $("btn-help").onclick = () => $("dlg-help").showModal();
  $("btn-archive").onclick = openArchive;
  $("btn-archive2").onclick = openArchive;
  $("btn-leagues").onclick = () => {
    if (!playerName) return askName(false);
    openLeagues();
  };
  $("btn-leagues2").onclick = () => openLeagues();
  $("btn-account").onclick = showAccount;
  $("btn-account-intro").onclick = showAccount;
  $("btn-signin-name").onclick = showAccount;
  $("account-login").onsubmit = async (e) => {
    e.preventDefault();
    $("account-err").textContent = "";
    try {
      const data = await api("/api/account/login", {
        email: $("login-email").value,
        password: $("login-password").value,
      });
      $("login-password").value = "";
      await useAccount(data);
      toast("Signed in");
    } catch (err) { $("account-err").textContent = err.message; }
  };
  $("account-register").onsubmit = async (e) => {
    e.preventDefault();
    $("account-err").textContent = "";
    if (!playerName) {
      $("dlg-account").close();
      return askName(false);
    }
    try {
      const data = await api("/api/account/register", {
        player: pid,
        email: $("register-email").value,
        password: $("register-password").value,
      });
      $("register-password").value = "";
      await useAccount(data);
      toast("Account created");
    } catch (err) { $("account-err").textContent = err.message; }
  };
  $("account-password").onsubmit = async (e) => {
    e.preventDefault();
    $("account-user-err").textContent = "";
    try {
      await api("/api/account/password", {
        current: $("account-current").value,
        password: $("account-new").value,
      });
      $("account-current").value = "";
      $("account-new").value = "";
      toast("Password changed");
    } catch (err) { $("account-user-err").textContent = err.message; }
  };
  $("account-logout").onclick = async () => {
    try { await api("/api/account/logout", {}); } catch {}
    accountEmail = "";
    playerName = "";
    localStorage.removeItem("currach:name");
    localStorage.removeItem("currach:stats");
    clearDayState();
    rememberPlayer(newPid(), "");
    $("dlg-account").close();
    askName(false);
  };
  $("hello").onclick = () => askName(true);
  $("hello").style.cursor = "pointer";
  $("hello").title = "Change your name";
  $("league-back").onclick = () => openLeagues();
  for (const b of $("league-periods").querySelectorAll("button")) {
    b.onclick = () => { leaguePeriod = b.dataset.period; if (openLeague) showLeague(openLeague); };
  }
  $("league-create").onsubmit = async (e) => {
    e.preventDefault();
    $("league-err").textContent = "";
    try {
      const made = await api("/api/leagues", { player: pid, name: $("league-name").value });
      $("league-name").value = "";
      showLeague(made.code);
    } catch (err) { $("league-err").textContent = err.message; }
  };
  $("league-join").onsubmit = async (e) => {
    e.preventDefault();
    $("league-err").textContent = "";
    try {
      const joined = await api("/api/leagues/join", { player: pid, code: $("league-code").value });
      $("league-code").value = "";
      showLeague(joined.code);
    } catch (err) { $("league-err").textContent = err.message; }
  };
  $("league-copy").onclick = async () => {
    const link = inviteLink(openLeague);
    try { await navigator.clipboard.writeText(link); toast("Invite link copied"); }
    catch { toast(link); }
  };
  $("league-leave").onclick = async () => {
    if (!confirm("Leave this league?")) return;
    try {
      await api("/api/leagues/leave", { player: pid, code: openLeague });
      openLeague = null;
      openLeagues();
    } catch (err) { toast(err.message); }
  };
  for (const d of document.querySelectorAll("dialog")) {
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
  }
  boot();
})();
