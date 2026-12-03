  // ===================================================================== accounts and admin
  // Inlined into page.html's main script by build.py, so it shares that scope ($, store, src, result,
  // settings, renderSlip, drawTrace, renderTable, setStatus, fmt, ms). Everything here is inert unless
  // the build supplied a Supabase URL and anon key. Admin status comes from the database (is_admin
  // checks the confirmed email against a server-side list); this file only decides what to draw.

  const CFG = window.TG_CONFIG || {};
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const when = t => t ? new Date(t).toLocaleString("en-GB", { day: "numeric", month: "short", ...(new Date(t).getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}), hour: "2-digit", minute: "2-digit" }) : "–";
  const ago = t => {
    if (!t) return "Never";
    const s = (Date.now() - new Date(t)) / 1000;
    if (s < 90) return "Just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    if (s < 86400 * 30) return `${Math.round(s / 86400)} days ago`;
    return when(t);
  };
  const r3 = v => Math.round(v * 1000) / 1000;
  const friendly = e => {
    const m = (e && (e.message || e.msg)) || String(e || "");
    if (/failed to fetch|networkerror|load failed/i.test(m)) return "Can't reach the account server. Check your connection and try again.";
    if (/invalid login credentials/i.test(m)) return "That email and password don't match an account.";
    if (/email not confirmed/i.test(m)) return "Confirm your email first. The link is in the message we sent when you signed up.";
    if (/banned/i.test(m)) return "This account has been disabled. Contact the site owner if you think that's a mistake.";
    if (/already registered/i.test(m)) return "An account with that email already exists. Sign in instead.";
    if (/jwt|token/i.test(m)) return "Your session has expired. Sign in again.";
    return m || "Something went wrong. Try again.";
  };

  const ACC = {
    on: false, sb: null, user: null, me: null, view: "tool", pendingSave: false,
    admin: { days: 30, search: "", offset: 0, limit: 25 },

    start() {
      $("year").textContent = new Date().getFullYear();
      if (CFG.repoUrl) { const a = $("repoLink"); a.href = CFG.repoUrl; a.hidden = false; }
      if (!CFG.supabaseUrl || !CFG.supabaseAnonKey || !window.supabase) return;
      this.on = true;
      document.documentElement.classList.add("accounts");
      $("acct").hidden = false;
      const hashError = /error_description=([^&]+)/.exec(location.hash);
      this.lastHash = location.hash;
      this.sb = window.supabase.createClient(CFG.supabaseUrl, CFG.supabaseAnonKey, {
        auth: { flowType: "implicit", persistSession: true, autoRefreshToken: true, detectSessionInUrl: true, storageKey: "tg-auth" },
      });
      // Never await Supabase calls inside this callback (it holds the auth lock); hand off instead.
      this.sb.auth.onAuthStateChange((event, session) => setTimeout(() => this.onAuth(event, session), 0));
      if (hashError) {
        history.replaceState(null, "", location.pathname + location.search);
        openAuth("signin", "That email link has expired or was already used. Sign in, or ask for a new reset link.");
      }
      bindAccountUi();
    },

    async rpc(fn, args) {
      const { data, error } = await this.sb.rpc(fn, args || {});
      if (error) throw new Error(friendly(error));
      return data;
    },

    async onAuth(event, session) {
      const user = session ? session.user : null;
      if (event === "PASSWORD_RECOVERY") openAuth("newpw");
      if (/type=(signup|recovery|magiclink)/.test(location.hash)) history.replaceState(null, "", location.pathname + location.search);
      if (event === "TOKEN_REFRESHED" && user && this.user && user.id === this.user.id) return;
      if (!user) {
        const was = this.user;
        this.user = null; this.me = null;
        if (this.view === "admin") showTool();
        renderAccount();
        if (was && event === "SIGNED_OUT") setStatus("You're signed out.");
        return;
      }
      const sameUser = this.user && this.user.id === user.id;
      this.user = user;
      try { this.me = await this.rpc("me"); }
      catch (e) { this.me = null; setStatus(e.message, true); }
      if (this.me && this.me.disabled) {
        await this.sb.auth.signOut();
        openAuth("signin", "This account has been disabled. Contact the site owner if you think that's a mistake.");
        return;
      }
      renderAccount();
      loadSaved();
      if (!sameUser && /type=signup/.test(location.hash + (this.lastHash || ""))) { this.lastHash = ""; setStatus("Email confirmed. You're signed in."); }
      if (this.me && this.me.isAdmin && !sameUser) showAdmin();
      if (this.pendingSave && !(this.me && this.me.isAdmin)) { this.pendingSave = false; saveReport(); }
    },

    logMeasurement() {
      if (!this.on || !src || !result) return;
      let v = store.get("tg-visitor");
      if (typeof v !== "string" || !/^[A-Za-z0-9-]{8,64}$/.test(v)) {
        v = crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2) + Date.now().toString(36);
        store.set("tg-visitor", v);
      }
      const st = result.stats;
      this.sb.rpc("log_measurement", { p: {
        visitor: v, source: src.truth ? "sample" : src.kind, durationS: result.duration,
        turns: st.turns, medianMs: st.medianMs, verdict: result.verdict.label,
      } }).then(() => {}, () => {});
    },

    syncSave() {
      const b = $("saveBtn"), note = $("saveNote");
      if (!this.on || !src) { b.hidden = true; note.hidden = true; return; }
      if (src.truth) { b.hidden = true; note.hidden = false; note.textContent = "The sample call can't be saved. Measure your own recording to keep a report."; return; }
      note.hidden = true;
      b.hidden = !!src.stored;
      b.disabled = !!src.savedId;
      b.textContent = src.savedId ? "Saved" : "Save report";
    },
  };

  // ------------------------------------------------------------------- header + menu
  function renderAccount() {
    const signed = !!ACC.user;
    $("signInBtn").hidden = signed;
    $("userMenu").hidden = !signed;
    $("menu").open = false;
    $("userEmail").textContent = signed ? ACC.user.email : "";
    const isAdmin = !!(ACC.me && ACC.me.isAdmin);
    $("viewBtn").hidden = !isAdmin;
    $("viewBtn").textContent = ACC.view === "admin" ? "Open the tool" : "Admin console";
    $("saved").hidden = !signed || isAdmin && ACC.view === "admin";
    document.querySelectorAll("[data-auth]").forEach(a => { a.hidden = signed; });
    $("myReportsLink").hidden = false;
    ACC.syncSave();
  }

  // ------------------------------------------------------------------- auth dialog
  const PANELS = {
    signin: { title: "Sign in", lead: "Save measurements and come back to them later.", submit: "Sign in", pw: true, pwLabel: "Password", pwAuto: "current-password", tabs: true, forgot: true },
    signup: { title: "Create an account", lead: "Free. Your recordings still never leave your device; only the results you save are stored.", submit: "Create account", pw: true, pwLabel: "Password (at least 8 characters)", pwAuto: "new-password", tabs: true },
    forgot: { title: "Reset your password", lead: "We'll email you a link to set a new password.", submit: "Send reset link", pw: false, back: true },
    newpw: { title: "Set a new password", lead: "Choose a new password for your account.", submit: "Save new password", pw: true, pw2: true, email: false, pwLabel: "New password (at least 8 characters)", pwAuto: "new-password" },
    sent: { title: "Check your email", lead: "", submit: null, pw: false, email: false, back: true },
  };
  let panel = "signin";

  function openAuth(name, message) {
    if (!ACC.on) return;
    showPanel(name);
    if (message) authMsg(message, /disabled|expired|failed|can't/i.test(message));
    const d = $("authDlg");
    if (!d.open) d.showModal();
    const first = name === "newpw" ? $("authPw") : $("authEmail");
    if (!first.closest("[hidden]")) first.focus();
  }

  function showPanel(name, lead) {
    panel = name;
    const p = PANELS[name];
    $("authTitle").textContent = p.title;
    $("authLead").textContent = lead || p.lead;
    $("authTabs").hidden = !p.tabs;
    document.querySelectorAll("#authTabs [data-tab]").forEach(t => t.setAttribute("aria-selected", String(t.dataset.tab === name)));
    $("emailRow").hidden = p.email === false;
    $("pwRow").hidden = !p.pw;
    $("pw2Row").hidden = !p.pw2;
    $("pwLabel").textContent = p.pwLabel || "Password";
    $("authPw").autocomplete = p.pwAuto || "current-password";
    $("authPw").value = ""; $("authPw2").value = "";
    $("authSubmit").hidden = !p.submit;
    $("authSubmit").textContent = p.submit || "";
    $("authSubmit").disabled = false;
    $("authLinks").innerHTML = p.forgot ? `<a href="#" data-panel="forgot">Forgot your password?</a>` : p.back ? `<a href="#" data-panel="signin">Back to sign in</a>` : "";
    authMsg("");
  }

  function authMsg(text, err) { const m = $("authMsg"); m.textContent = text || ""; m.className = "status" + (err ? " err" : ""); }

  async function submitAuth(e) {
    e.preventDefault();
    const email = $("authEmail").value.trim(), pw = $("authPw").value, p = PANELS[panel];
    if (p.email !== false && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return authMsg("Enter your email address, like name@company.com.", true);
    if (p.pw && panel !== "signin" && pw.length < 8) return authMsg("Use at least 8 characters for the password.", true);
    if (p.pw && !pw) return authMsg("Enter your password.", true);
    if (p.pw2 && pw !== $("authPw2").value) return authMsg("The two passwords don't match.", true);
    const btn = $("authSubmit"), label = btn.textContent;
    btn.disabled = true; btn.textContent = "One moment…"; authMsg("");
    const here = location.origin + location.pathname;
    try {
      if (panel === "signin") {
        const { error } = await ACC.sb.auth.signInWithPassword({ email, password: pw });
        if (error) throw error;
        $("authDlg").close();
      } else if (panel === "signup") {
        const { data, error } = await ACC.sb.auth.signUp({ email, password: pw, options: { emailRedirectTo: here } });
        if (error) throw error;
        if (data.session) { $("authDlg").close(); setStatus("Account created. You're signed in."); }
        else showPanel("sent", `We sent a confirmation link to ${email}. Open it on this device to finish creating your account.`);
      } else if (panel === "forgot") {
        const { error } = await ACC.sb.auth.resetPasswordForEmail(email, { redirectTo: here });
        if (error) throw error;
        showPanel("sent", `If there's an account for ${email}, a reset link is on its way. It works once.`);
      } else if (panel === "newpw") {
        const { error } = await ACC.sb.auth.updateUser({ password: pw });
        if (error) throw error;
        $("authDlg").close();
        setStatus("Password updated. You're signed in.");
      }
    } catch (err) {
      authMsg(friendly(err), true);
    } finally {
      if (btn.textContent === "One moment…") { btn.disabled = false; btn.textContent = label; }
    }
  }

  // ------------------------------------------------------------------- confirm dialog
  function confirmBox(title, text, okLabel, action) {
    const d = $("confirmDlg");
    $("confirmTitle").textContent = title;
    $("confirmText").textContent = text;
    $("confirmMsg").textContent = "";
    const ok = $("confirmOk");
    ok.textContent = okLabel; ok.disabled = false;
    ok.onclick = async () => {
      ok.disabled = true; ok.textContent = "Working…";
      try { await action(); d.close(); }
      catch (e) { $("confirmMsg").textContent = friendly(e); $("confirmMsg").className = "status err"; ok.disabled = false; ok.textContent = okLabel; }
    };
    d.showModal();
  }

  // ------------------------------------------------------------------- saved reports
  function compactResult() {
    const seg = list => list.map(g => ({ start: r3(g.start), end: r3(g.end) }));
    return { ...result, callerSegments: seg(result.callerSegments), agentSegments: seg(result.agentSegments) };
  }

  async function saveReport() {
    if (!src || src.truth || src.stored || src.savedId) return;
    if (!ACC.user) { ACC.pendingSave = true; openAuth("signin", "Sign in or create an account to save this report. It saves as soon as you're in."); return; }
    const b = $("saveBtn");
    b.disabled = true; b.textContent = "Saving…";
    const target = src;
    try {
      const r = await ACC.rpc("save_report", { p: { fileName: src.name, source: src.kind, settings: { ...settings }, result: compactResult() } });
      target.savedId = r.id;
      if (src === target) { b.textContent = "Saved"; setStatus("Saved to your reports."); }
      loadSaved();
    } catch (e) {
      b.disabled = false; b.textContent = "Save report"; setStatus(e.message, true);
    }
  }

  async function loadSaved() {
    if (!ACC.user || ACC.me && ACC.me.isAdmin && ACC.view === "admin") return;
    const body = $("savedTable").querySelector("tbody");
    try {
      const rows = await ACC.rpc("list_reports", { p_limit: 200 });
      $("savedNote").textContent = rows.length ? `${rows.length} ${rows.length === 1 ? "report" : "reports"}` : "";
      body.innerHTML = rows.length ? rows.map(r => `<tr>
        <td>${esc(when(r.createdAt))}</td>
        <td class="file">${esc(r.fileName)}</td>
        <td class="n">${esc(ms(r.medianMs))}</td><td class="n">${esc(ms(r.p90Ms))}</td><td class="n">${esc(r.turns)}</td>
        <td>${esc(r.verdict)}</td>
        <td class="acts"><button type="button" data-open="${esc(r.id)}">Open</button><button type="button" data-del="${esc(r.id)}" data-name="${esc(r.fileName)}">Delete</button></td></tr>`).join("")
        : `<tr><td colspan="7" class="empty">No saved reports yet. Measure a recording, then press Save report on the slip.</td></tr>`;
    } catch (e) {
      body.innerHTML = `<tr><td colspan="7" class="status err">${esc(e.message)}</td></tr>`;
    }
  }

  async function openSaved(id) {
    try {
      const r = await ACC.rpc("get_report", { p_id: id });
      src = { name: r.fileName, kind: r.source, stored: true, savedId: r.id, savedAt: r.createdAt, truth: null };
      result = r.result;
      $("swap").hidden = true;
      renderSlip(true); drawTrace(); renderTable();
      setStatus(`Showing your saved report for ${r.fileName}.`);
      document.getElementById("top").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    } catch (e) { setStatus(e.message, true); }
  }

  // ------------------------------------------------------------------- views
  function showAdmin() {
    ACC.view = "admin";
    $("top").hidden = true; $("nav").hidden = true; $("saved").hidden = true;
    $("admin").hidden = false;
    document.title = "turngap admin";
    renderAccount();
    window.scrollTo(0, 0);
    loadAdmin();
  }

  function showTool() {
    ACC.view = "tool";
    $("admin").hidden = true;
    $("top").hidden = false; $("nav").hidden = false;
    document.title = "turngap";
    renderAccount();
    loadSaved();
    requestAnimationFrame(drawTrace);
  }

  // ------------------------------------------------------------------- admin console
  async function loadAdmin() {
    const a = ACC.admin;
    $("adminStatus").textContent = "Loading…"; $("adminStatus").className = "status";
    try {
      const [o, users, recent] = await Promise.all([
        ACC.rpc("admin_overview", { p_days: a.days }),
        ACC.rpc("admin_users", { p_search: a.search || null, p_limit: a.limit, p_offset: a.offset }),
        ACC.rpc("admin_recent_reports", { p_limit: 10 }),
      ]);
      ACC.admin.data = o;
      $("adminStatus").textContent = "";
      $("adminLead").textContent = `Signed in as ${ACC.user.email}. Figures cover the last ${o.days} days unless they say otherwise. Updated ${new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}.`;
      renderReadout(o);
      drawAdminCharts();
      renderVerdicts(o);
      renderUsers(users);
      renderRecent(recent);
    } catch (e) {
      $("adminStatus").textContent = e.message; $("adminStatus").className = "status err";
    }
  }

  function renderReadout(o) {
    const pct = (n, d) => d ? `${Math.round((n / d) * 100)}%` : "–";
    const v = o.medianOfMedians == null ? null : TG.verdict(o.medianOfMedians).label;
    const cells = [
      [fmt(o.users), "Accounts", `${fmt(o.newUsers)} new in ${o.days} days`],
      [fmt(o.activeUsers7d), "Active accounts", "Seen in the last 7 days"],
      [fmt(o.callsMeasured), "Calls measured", `${pct(o.guestCalls, o.callsMeasured)} by guests`],
      [fmt(o.visitors), "Visitors who measured", "Counted per browser"],
      [o.medianOfMedians == null ? "–" : `${fmt(o.medianOfMedians)}<i>ms</i>`, "Typical silence", v ? `Median of measured calls, ${v.toLowerCase()}` : "No calls measured yet"],
      [fmt(o.sampleRuns), "Sample-call runs", "People trying the demo"],
      [fmt(o.reportsInPeriod), "Reports saved", `${fmt(o.reports)} saved in total`],
      [fmt(o.disabledUsers), "Disabled accounts", "Blocked from signing in"],
    ];
    $("readout").innerHTML = cells.map(([n, label, sub]) => `<div><b>${n}</b><span>${esc(label)}</span><small>${esc(sub)}</small></div>`).join("");
  }

  const dayLabel = d => new Date(d + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  const niceMax = m => { if (m <= 4) return 4; const p = 10 ** Math.floor(Math.log10(m)), f = m / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p; };

  // Columns sharing one baseline; stacked when given several series. 2px surface gap, 4px rounded tops.
  function columns(el, labels, series, opts = {}) {
    const W = el.clientWidth, H = el.clientHeight; if (!W || !H) return;
    const totals = labels.map((_, i) => series.reduce((s, x) => s + x.values[i], 0));
    const max = niceMax(Math.max(1, ...totals)), ticks = opts.ticks ?? 4;
    const L = 34, R = 4, T = 8, B = opts.groups ? 34 : opts.xLabels === false ? 8 : 26, ph = H - T - B, pw = W - L - R;
    const band = pw / labels.length, bw = Math.max(2, Math.min(24, band * 0.62));
    const y = v => T + ph - (v / max) * ph;
    let out = "";
    for (let k = 0; k <= ticks; k++) {
      const v = (max / ticks) * k, yy = y(v);
      if (!Number.isInteger(v)) continue;
      out += `<line x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}" stroke="var(--grid)"/><text x="${L - 8}" y="${yy + 4}" text-anchor="end">${v.toLocaleString("en-US")}</text>`;
    }
    labels.forEach((lab, i) => {
      const cx = L + band * i + band / 2, x0 = cx - bw / 2;
      let base = T + ph;
      const parts = series.map(s => ({ s, v: s.values[i] })).filter(p => p.v > 0);
      parts.forEach((p, j) => {
        const h = (p.v / max) * ph, top = base - h, gap = j > 0 ? 2 : 0, hh = Math.max(1, h - gap), yTop = base - gap - hh;
        if (j === parts.length - 1 && hh > 4) {
          const r = 4;
          out += `<path d="M${x0},${base - gap} V${yTop + r} Q${x0},${yTop} ${x0 + r},${yTop} H${x0 + bw - r} Q${x0 + bw},${yTop} ${x0 + bw},${yTop + r} V${base - gap} Z" fill="${p.s.color}"/>`;
        } else out += `<rect x="${x0}" y="${yTop}" width="${bw}" height="${hh}" fill="${p.s.color}"/>`;
        base = top;
      });
      out += `<rect class="hit" data-i="${i}" x="${L + band * i}" y="${T}" width="${band}" height="${ph}"/>`;
    });
    out += `<line x1="${L}" x2="${W - R}" y1="${T + ph}" y2="${T + ph}" stroke="var(--rule)"/>`;
    if (opts.xLabels !== false) {
      const every = Math.ceil(labels.length / Math.max(2, Math.floor(pw / 70)));
      labels.forEach((lab, i) => {
        if (i % every && i !== labels.length - 1) return;
        if (i !== labels.length - 1 && labels.length - 1 - i < every) return;
        out += `<text x="${L + band * i + band / 2}" y="${H - 6}" text-anchor="middle">${esc(opts.xFmt ? opts.xFmt(lab) : lab)}</text>`;
      });
    }
    if (opts.groups) opts.groups.forEach(g => {
      const xa = L + band * g.from, xb = L + band * g.to;
      out += `<line x1="${xa + 3}" x2="${xb - 3}" y1="${H - 22}" y2="${H - 22}" stroke="var(--rule)" stroke-width="2"/><text x="${(xa + xb) / 2}" y="${H - 6}" text-anchor="middle">${esc(g.label)}</text>`;
    });
    el.innerHTML = `<svg role="img" aria-label="${esc(opts.label || "")}">${out}</svg><div class="tip" hidden></div>`;
    const tip = el.querySelector(".tip");
    el.querySelectorAll(".hit").forEach(h => {
      const i = +h.dataset.i;
      const show = () => {
        tip.innerHTML = `<b>${esc(opts.tipTitle ? opts.tipTitle(labels[i]) : labels[i])}</b>` + series.map(s => `<br><i style="background:${s.color}"></i>${esc(s.name)}: ${s.values[i].toLocaleString("en-US")}`).join("");
        tip.hidden = false;
        const cx = L + band * i + band / 2;
        tip.style.left = `${Math.min(Math.max(cx, 80), W - 80)}px`;
        tip.style.top = `${Math.max(y(totals[i]), T + 30)}px`;
      };
      h.addEventListener("mouseenter", show);
      h.addEventListener("mouseleave", () => { tip.hidden = true; });
    });
  }

  function table(id, head, rows) {
    $(id).innerHTML = `<thead><tr>${head.map((h, i) => `<th${i ? ' class="n"' : ""}>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, i) => `<td${i ? ' class="n"' : ""}>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody>`;
  }

  const HIST_LABELS = ["Under 400 ms", "400–700 ms", "700–1,000 ms", "1,000–1,200 ms", "1,200–1,600 ms", "1,600–2,000 ms", "2,000–3,000 ms", "Over 3,000 ms"];

  function drawAdminCharts() {
    const o = ACC.admin.data; if (!o || $("admin").hidden) return;
    const days = o.daily.map(d => d.day);
    columns($("chDaily"), days, [
      { name: "Signed in", color: "var(--s1)", values: o.daily.map(d => d.signedIn) },
      { name: "Guest", color: "var(--s2)", values: o.daily.map(d => d.guest) },
    ], { xFmt: dayLabel, tipTitle: dayLabel, label: "Calls measured per day, signed in and guest" });
    columns($("chSignups"), days, [{ name: "New accounts", color: "var(--s1)", values: o.daily.map(d => d.signups) }],
      { xLabels: false, ticks: 2, tipTitle: dayLabel, label: "New accounts per day" });
    table("tbDaily", ["Day", "Signed in", "Guest", "Sample runs", "New accounts"], o.daily.map(d => [dayLabel(d.day), d.signedIn, d.guest, d.samples, d.signups]));
    const h = o.histogram.map(b => b.count);
    columns($("chHist"), HIST_LABELS, [{ name: "Calls", color: "var(--s1)", values: h }], {
      xLabels: false, label: "Measured calls by median silence",
      groups: [{ from: 0, to: 2, label: "Snappy" }, { from: 2, to: 4, label: "Noticeable" }, { from: 4, to: 6, label: "Slow" }, { from: 6, to: 8, label: "Broken" }],
    });
    table("tbHist", ["Median silence", "Calls"], HIST_LABELS.map((l, i) => [l, h[i]]));
  }

  function renderVerdicts(o) {
    const order = ["Snappy", "Noticeable", "Slow", "Broken", "No turns"], total = order.reduce((s, k) => s + (o.verdicts[k] || 0), 0);
    const max = Math.max(1, ...order.map(k => o.verdicts[k] || 0));
    $("chVerdicts").innerHTML = total ? order.map(k => {
      const n = o.verdicts[k] || 0;
      return `<div class="bar"><span>${k}</span><div class="track"><div class="fill" style="width:${n ? Math.max(1, (n / max) * 82) : 0}%"></div><em>${n.toLocaleString("en-US")}<small>${Math.round((n / total) * 100)}%</small></em></div></div>`;
    }).join("") : `<p class="empty">No calls measured in this period yet.</p>`;
  }

  function renderUsers(u) {
    const a = ACC.admin, me = ACC.user.id;
    $("usersTable").querySelector("tbody").innerHTML = u.rows.length ? u.rows.map(r => {
      const status = r.isAdmin ? `<span class="tag adm">Admin</span>` : r.disabled ? `<span class="tag off">Disabled</span>` : r.confirmed ? `<span class="tag">Active</span>` : `<span class="tag">Unconfirmed</span>`;
      const acts = r.isAdmin || r.id === me ? "" :
        `<button type="button" data-toggle="${esc(r.id)}" data-off="${r.disabled ? "1" : "0"}" data-mail="${esc(r.email)}">${r.disabled ? "Enable" : "Disable"}</button><button type="button" class="danger" data-remove="${esc(r.id)}" data-mail="${esc(r.email)}" data-n="${esc(r.reports)}">Delete</button>`;
      return `<tr><td class="mail">${esc(r.email)}</td><td>${esc(when(r.createdAt))}</td><td>${esc(ago(r.lastSeenAt))}</td><td class="n">${esc(r.reports)}</td><td class="n">${esc(r.measurements)}</td><td>${status}</td><td class="acts">${acts}</td></tr>`;
    }).join("") : `<tr><td colspan="7" class="empty">${a.search ? "No accounts match that search." : "No accounts yet."}</td></tr>`;
    const from = u.total ? a.offset + 1 : 0, to = Math.min(a.offset + a.limit, u.total);
    $("usersCount").textContent = `${from}–${to} of ${u.total.toLocaleString("en-US")} ${u.total === 1 ? "account" : "accounts"}`;
    $("usersPrev").disabled = a.offset === 0;
    $("usersNext").disabled = a.offset + a.limit >= u.total;
  }

  function renderRecent(rows) {
    $("recentTable").querySelector("tbody").innerHTML = rows.length ? rows.map(r =>
      `<tr><td>${esc(when(r.createdAt))}</td><td class="mail">${esc(r.email)}</td><td class="file">${esc(r.fileName)}</td><td class="n">${esc(r.turns)}</td><td class="n">${esc(ms(r.medianMs))}</td><td>${esc(r.verdict)}</td></tr>`).join("")
      : `<tr><td colspan="6" class="empty">Nobody has saved a report yet.</td></tr>`;
  }

  // ------------------------------------------------------------------- wiring
  function bindAccountUi() {
    $("signInBtn").addEventListener("click", () => openAuth("signin"));
    document.querySelectorAll("[data-auth]").forEach(a => a.addEventListener("click", e => { e.preventDefault(); openAuth(a.dataset.auth); }));
    $("authTabs").addEventListener("click", e => { const t = e.target.closest("[data-tab]"); if (t) showPanel(t.dataset.tab); });
    $("authLinks").addEventListener("click", e => { const t = e.target.closest("[data-panel]"); if (t) { e.preventDefault(); showPanel(t.dataset.panel); } });
    $("authForm").addEventListener("submit", submitAuth);
    document.querySelectorAll("dialog [data-close]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
    document.querySelectorAll("dialog.panel").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));
    $("authDlg").addEventListener("close", () => { if (!ACC.user) ACC.pendingSave = false; });
    document.addEventListener("click", e => { const m = $("menu"); if (m.open && !m.contains(e.target)) m.open = false; });
    $("myReportsLink").addEventListener("click", () => { $("menu").open = false; if (ACC.view === "admin") showTool(); });
    $("signOutBtn").addEventListener("click", async () => { $("menu").open = false; await ACC.sb.auth.signOut(); });
    $("deleteAcctBtn").addEventListener("click", () => {
      $("menu").open = false;
      const n = ACC.me ? ACC.me.reports : 0;
      confirmBox("Delete your account?", `This deletes ${ACC.user.email} and ${n === 1 ? "its 1 saved report" : `all ${n} saved reports`}. It can't be undone.`, "Delete my account", async () => {
        await ACC.rpc("delete_my_account");
        await ACC.sb.auth.signOut({ scope: "local" });
        setStatus("Your account and saved reports have been deleted.");
      });
    });
    $("viewBtn").addEventListener("click", () => (ACC.view === "admin" ? showTool() : showAdmin()));
    $("saveBtn").addEventListener("click", saveReport);
    $("savedTable").addEventListener("click", e => {
      const o = e.target.closest("[data-open]"), d = e.target.closest("[data-del]");
      if (o) openSaved(o.dataset.open);
      if (d) confirmBox("Delete this report?", `The saved report for ${d.dataset.name} will be removed from your account.`, "Delete report", async () => {
        await ACC.rpc("delete_report", { p_id: d.dataset.del });
        if (src && src.savedId === d.dataset.del) { src.savedId = null; if (src.stored) src.stored = false; ACC.syncSave(); }
        loadSaved();
      });
    });
    // admin
    document.querySelectorAll("input[name=period]").forEach(r => r.addEventListener("change", e => { ACC.admin.days = +e.target.value; loadAdmin(); }));
    $("adminRefresh").addEventListener("click", loadAdmin);
    let searchTimer;
    $("userSearch").addEventListener("input", e => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { ACC.admin.search = e.target.value.trim(); ACC.admin.offset = 0; loadAdmin(); }, 300); });
    $("usersPrev").addEventListener("click", () => { ACC.admin.offset = Math.max(0, ACC.admin.offset - ACC.admin.limit); loadAdmin(); });
    $("usersNext").addEventListener("click", () => { ACC.admin.offset += ACC.admin.limit; loadAdmin(); });
    $("usersTable").addEventListener("click", e => {
      const t = e.target.closest("[data-toggle]"), r = e.target.closest("[data-remove]");
      if (t) {
        const disabling = t.dataset.off !== "1";
        if (!disabling) { ACC.rpc("admin_set_disabled", { p_user: t.dataset.toggle, p_disabled: false }).then(loadAdmin, err => { $("adminStatus").textContent = err.message; $("adminStatus").className = "status err"; }); return; }
        confirmBox("Disable this account?", `${t.dataset.mail} won't be able to sign in or save reports until you enable it again. Their saved reports are kept.`, "Disable account",
          async () => { await ACC.rpc("admin_set_disabled", { p_user: t.dataset.toggle, p_disabled: true }); loadAdmin(); });
      }
      if (r) confirmBox("Delete this account?", `This permanently deletes ${r.dataset.mail} and their ${r.dataset.n} saved ${r.dataset.n === "1" ? "report" : "reports"}. Their anonymous measurement counts stay in the totals. It can't be undone.`, "Delete account",
        async () => { await ACC.rpc("admin_delete_user", { p_user: r.dataset.remove }); loadAdmin(); });
    });
    new ResizeObserver(() => drawAdminCharts()).observe($("chDaily"));
  }
