/* Signal Desk front-end. All dynamic text goes through esc() before touching innerHTML. */
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (x) => Math.round(x * 100);
const ORDER = ["ingest", "sanitize", "analysts", "debate", "judge", "forecast", "explain"];

const state = { ticker: "RELIANCE.NS", universe: [], cache: {}, lang: "en", running: false, watchRan: false, es: null };
let citeNo = {};

function toast(msg, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}
function announce(msg) {
  const el = $("#sr-announcer");
  el.textContent = "";
  setTimeout(() => { el.textContent = msg; }, 40);
}
async function api(path, opts) {
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
const post = (p, body) => api(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

/* ---------- init ---------- */
async function init() {
  const u = await api("/api/universe");
  state.universe = u.universe;
  $("#foot-disc").textContent = u.disclosure;
  $("#foot-models").textContent = `fast: ${u.models.fast[0]} · judge/explainer: ${u.models.smart[0]}`;
  setLLM(u.gemini);
  setUsage(u.usage);
  $("#f-ticker").innerHTML = `<option value="MARKET">Whole market (macro / policy)</option>` +
    u.universe.map((x) => `<option value="${esc(x.ticker)}">${esc(x.name)}</option>`).join("");
  renderWatch();
  renderSearch();
  pickTicker(state.ticker);
  refreshPortfolio();
}
function setLLM(ok) {
  const p = $("#pill-llm");
  p.textContent = ok ? "Gemini connected" : "Gemini key missing";
  p.className = "pill " + (ok ? "ok" : "err");
}
function setUsage(u) {
  if (!u) return;
  $("#pill-cost").textContent = `$${u.usd.toFixed(3)} est.`;
  $("#pill-calls").textContent = `${u.calls} calls · ${u.cache_hits} cached`;
}

/* ---------- search and quick picks ---------- */
function renderSearch() {
  $("#stock-list").innerHTML = state.universe.map((x) => `<option value="${esc(x.name)}">${esc(x.ticker.replace(".NS", ""))} · ${esc(x.sector)}</option>`).join("");
  $("#quick").innerHTML = state.universe.slice(0, 6).map((x) => `<button type="button" data-t="${esc(x.ticker)}">${esc(x.name)}</button>`).join("");
  $$("#quick button").forEach((b) => (b.onclick = () => openStock(b.dataset.t)));
  $("#search-form").onsubmit = (e) => {
    e.preventDefault();
    const q = $("#stock-search").value.trim().toLowerCase().replace(".ns", "");
    if (!q) return;
    const sym = (x) => x.ticker.toLowerCase().replace(".ns", "");
    const hit = state.universe.find((x) => x.name.toLowerCase() === q || sym(x) === q)
      || state.universe.find((x) => x.name.toLowerCase().includes(q) || x.sector.toLowerCase().includes(q));
    if (hit) { openStock(hit.ticker); $("#stock-search").value = ""; }
    else { toast("No match. Try a name like HDFC Bank or a symbol like TCS."); announce("No stock matched your search."); }
  };
}
function openStock(t) {
  pickTicker(t);
  $("#c-forecast").scrollIntoView({ behavior: "smooth", block: "start" });
}

/* ---------- watchlist ---------- */
function renderWatch() {
  $("#watchlist").innerHTML = state.universe.map((x) => {
    const cls = x.direction === "outperform" ? "up" : x.direction === "underperform" ? "dn" : "nu";
    const on = x.ticker === state.ticker;
    const verdict = x.direction ? `<span class="sr-only"> chance of beating the Nifty, ${esc(x.direction)}</span>` : "";
    return `<li><button type="button" class="w ${on ? "on" : ""}" data-t="${esc(x.ticker)}" aria-pressed="${on}">
      <span><b>${esc(x.name)}</b><small>${esc(x.sector)}</small></span>
      <span class="pp ${cls}">${x.p == null ? "–" : pct(x.p) + "%"}${verdict}</span></button></li>`;
  }).join("");
  $$("#watchlist .w").forEach((el) => (el.onclick = () => pickTicker(el.dataset.t)));
}
function setWatchP(ticker, p, direction) {
  const x = state.universe.find((v) => v.ticker === ticker);
  if (x) { x.p = p; x.direction = direction; }
  renderWatch();
}
function pickTicker(t) {
  if (state.running) return;
  state.ticker = t;
  const x = state.universe.find((v) => v.ticker === t);
  $("#h-name").textContent = x.name;
  $("#h-sector").textContent = `${x.sector} · ${t}`;
  $("#f-ticker").value = "MARKET";
  renderWatch();
  resetTimeline();
  const r = state.cache[t];
  if (r) renderAll(r); else clearPanels();
  loadFeedSecurity();
}
function clearPanels() {
  $("#h-metrics").innerHTML = "";
  $("#h-secs").textContent = "";
  $("#forecast").innerHTML = `<div class="empty">Run the desk to see a forecast.</div>`;
  $("#debate").innerHTML = `<div class="empty">The Bull, Bear and Skeptic agents will argue here, then the Judge decides.</div>`;
  $("#claims").innerHTML = `<div class="empty">Every claim will be listed with a source. Claims that fail the check are shown struck through.</div>`;
  $("#explain").innerHTML = `<div class="empty">A first-time-investor explanation will appear here.</div>`;
  $("#c-diff").classList.add("hidden");
  $("#errors").innerHTML = "";
}
async function loadFeedSecurity() {
  try {
    const f = await api("/api/feed?ticker=" + encodeURIComponent(state.ticker));
    const bad = f.docs.filter((d) => d.status === "quarantined" || d.status === "held");
    if (!state.cache[state.ticker]) renderSecurity(bad);
  } catch (e) { /* ignore */ }
}

/* ---------- timeline ---------- */
function resetTimeline() {
  $$("#timeline li").forEach((li) => { li.className = ""; li.removeAttribute("aria-current"); });
  $("#stage-msg").textContent = "";
}
function activate(step) {
  const i = ORDER.indexOf(step);
  $$("#timeline li").forEach((li) => {
    const j = ORDER.indexOf(li.dataset.s);
    li.className = j < i ? "done" : j === i ? "active" : "";
    if (j === i) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
  });
}
function finishTimeline() { $$("#timeline li").forEach((li) => { li.className = "done"; li.removeAttribute("aria-current"); }); }

/* ---------- running the desk ---------- */
function runAnalysis(trigger = "") {
  if (state.running) return;
  state.running = true;
  $("#btn-run").disabled = true; $("#btn-rerun").disabled = true;
  resetTimeline();
  $("#errors").innerHTML = "";
  const url = `/api/analyze?ticker=${encodeURIComponent(state.ticker)}&mode=full&trigger=${encodeURIComponent(trigger)}`;
  const es = new EventSource(url);
  state.es = es;
  let finished = false;
  const end = () => { finished = true; es.close(); state.running = false; $("#btn-run").disabled = false; $("#btn-rerun").disabled = false; };
  const on = (name, fn) => es.addEventListener(name, (e) => { try { fn(JSON.parse(e.data)); } catch (err) { console.error(err); } });
  on("ingest", (d) => { activate("ingest"); $("#stage-msg").textContent = d.msg; announce("Analysis started. " + d.msg); });
  on("ingest_done", (d) => renderMetrics(d.metrics));
  on("sanitize", (d) => { activate("sanitize"); $("#stage-msg").textContent = d.msg; });
  on("sanitize_done", (d) => {
    const q = d.decisions.filter((x) => x.status !== "clean");
    if (q.length) toast(`Security: ${q.length} item(s) kept out of the evidence`);
  });
  on("evidence", (d) => ($("#stage-msg").textContent = `${d.count} verified-clean documents go to the analysts`));
  on("analysts", (d) => { activate("analysts"); $("#stage-msg").textContent = d.msg; });
  on("analysts_done", (d) => renderClaims({ analysts: d.analysts }));
  on("debate", (d) => { activate("debate"); $("#stage-msg").textContent = d.msg; });
  on("debate_done", (d) => renderDebate({ debate: d.debate, judge: null }));
  on("judge", (d) => { activate("judge"); $("#stage-msg").textContent = d.msg; });
  on("forecast", (d) => { activate("forecast"); renderForecast({ forecast: d.forecast, citations: null }); });
  on("explain", (d) => { activate("explain"); $("#stage-msg").textContent = d.msg; });
  on("error", (d) => { $("#errors").innerHTML += `<div class="err">${esc(d.msg)}</div>`; if (/unavailable|Error/.test(d.msg)) end(); });
  on("done", (d) => {
    finishTimeline();
    $("#stage-msg").textContent = "";
    const r = d.result;
    state.cache[r.ticker] = r;
    setWatchP(r.ticker, r.forecast.p, r.forecast.direction);
    renderAll(r);
    setUsage(r.usage);
    refreshPortfolio();
    announce(`Analysis complete for ${r.name}: ${pct(r.forecast.p)} percent chance of beating the Nifty 50, ${r.forecast.direction}. ${r.security.length} item(s) kept out of the evidence.`);
    end();
  });
  es.onerror = () => { if (!finished) { $("#errors").innerHTML += `<div class="err">Connection to the desk was lost.</div>`; end(); } };
}

/* ---------- renderers ---------- */
function renderAll(r) {
  citeNo = {};
  renderMetrics(r.metrics);
  renderForecast(r);
  renderDiff(r);
  renderDebate(r);
  renderClaims(r);
  renderSecurity(r.security);
  renderExplain(r);
  $("#h-secs").textContent = `${r.seconds}s · ${r.usage.calls} LLM calls`;
  $("#errors").innerHTML = (r.errors || []).map((e) => `<div class="err">${esc(e)}</div>`).join("");
}
function renderMetrics(m) {
  if (!m) return;
  const rel = (m.ret_1m - m.nifty_1m).toFixed(1);
  $("#h-metrics").innerHTML = [
    `Price <b>₹${m.price}</b>`, `1M <b>${m.ret_1m}%</b> <span style="color:${rel >= 0 ? "var(--good)" : "var(--bad)"}">(${rel >= 0 ? "+" : ""}${rel} vs Nifty)</span>`,
    `3M <b>${m.ret_3m}%</b>`, `RSI <b>${m.rsi14}</b>`, `Volatility <b>${m.vol_ann}%</b>`, `Beta <b>${m.beta}</b>`, `as of <b>${esc(m.as_of)}</b>`,
  ].map((x) => `<span class="chip">${x}</span>`).join("");
}
function renderForecast(r) {
  const f = r.forecast;
  const p = pct(f.p), base = pct(f.base_rate);
  const c = r.citations;
  $("#forecast").className = "";
  $("#forecast").innerHTML = `
    <div class="fc">
      <div><div class="big">${p}<small>%</small></div><span class="dirtag ${esc(f.direction)}">${esc(f.direction)} the Nifty 50</span></div>
      <div>
        <div class="gauge" role="img" aria-label="Forecast ${p} percent; historical base rate ${base} percent"><span class="bs" style="left:${base}%" title="historical base rate"></span><span class="mk" style="left:${p}%"></span></div>
        <div class="legend"><span>0% underperform</span><span style="color:var(--warn)">| base rate ${base}%</span><span>100% outperform</span></div>
      </div>
    </div>
    <div class="fc-note">${esc(f.note)}. Benchmark: ${esc(f.benchmark)} · Horizon: ${esc(f.horizon)}.</div>
    ${eventsHTML(r)}
    ${c ? `<div class="acc">
      <div class="stat"><b>${c.pct == null ? "–" : c.pct + "%"}</b><span>citation accuracy (${c.verified}/${c.total} claims verified)</span></div>
      <div class="stat"><b>${c.dropped}</b><span>claims dropped as unsourced</span></div>
      <div class="stat"><b>${(r.security || []).length}</b><span>items quarantined / held</span></div>
      <div class="stat"><b>${(r.evidence || []).length}</b><span>clean documents used</span></div>
    </div>` : ""}`;
}
function eventsHTML(r) {
  const ev = (r.judge && r.judge.events) || [];
  if (!ev.length) return "";
  return `<div class="sub" style="margin-top:12px">Live-feed events and why they moved the forecast</div>` + ev.map((e) => `
    <div class="ev ${e.applied ? "on" : "off"}"><b class="${e.pp > 0 ? "up" : e.pp < 0 ? "dn" : "nu"}">${e.applied ? (e.pp > 0 ? "+" : "") + e.pp + " pp" : "not applied"}</b>
    <div><b>${esc(e.event)}</b> ${cb(e)}<div class="why2">${esc(e.why)}</div>${e.applied ? "" : `<small style="color:var(--warn)">${esc(e.reason)}</small>`}</div></div>`).join("");
}
function renderDiff(r) {
  const el = $("#c-diff");
  if (!r.diff) { el.classList.add("hidden"); return; }
  const d = r.diff;
  const delta = d.delta_pp;
  const cls = delta > 0 ? "up" : delta < 0 ? "dn" : "nu";
  el.classList.remove("hidden");
  el.innerHTML = `<h2 class="card-title">What changed <small>before → after the last event</small></h2>
    <div class="diff">
      <div><small>Before</small><div class="big" style="font-size:30px">${pct(d.prev_p)}%</div></div>
      <div class="arrow ${cls}">→</div>
      <div><small>After</small><div class="big" style="font-size:30px">${pct(d.new_p)}%</div></div>
      <div class="arrow ${cls}">${delta > 0 ? "+" : ""}${delta} pp</div>
      <div class="why">${d.trigger ? "Trigger: " + esc(d.trigger) + ". " : ""}Direction: ${esc(d.prev_direction)} → ${esc(d.new_direction)}. Security log: ${d.prev_secured} → ${d.now_secured} item(s) kept out.</div>
    </div>`;
}
function cb(c) {
  if (!c.cite) return "";
  if (!(c.cite in citeNo)) citeNo[c.cite] = Object.keys(citeNo).length + 1;
  return `<button type="button" class="cite" data-cite="${esc(c.cite)}" data-quote="${esc(c.quote || "")}" aria-label="Open source ${citeNo[c.cite]}">[${citeNo[c.cite]}]</button>`;
}
function pointsHTML(points) {
  const ok = (points || []).filter((p) => p.verified);
  const bad = (points || []).filter((p) => !p.verified);
  return `<ul>${ok.map((p) => `<li>${esc(p.text)} ${cb(p)}</li>`).join("")}</ul>` +
    (bad.length ? `<small style="color:var(--bad)">${bad.length} point(s) dropped: failed the citation check</small>` : "");
}
function renderDebate(r) {
  const out = [];
  const label = { bull: "Bull case", bear: "Bear case", skeptic: "Skeptic" };
  (r.debate || []).forEach((d) => out.push(`<div class="ag ${esc(d.agent)}"><h3>${label[d.agent] || esc(d.agent)}<span class="tr">${d.confidence ?? "–"}% sure</span></h3><p>${esc(d.argument)}</p>${pointsHTML(d.points)}</div>`));
  let html = out.length ? `<div class="debate">${out.join("")}</div>` : "";
  const j = r.judge;
  if (j && j.thesis) {
    html += `<div class="judge"><h3>Judge's verdict <span class="tr">confidence: ${esc(j.confidence || "–")}</span></h3>
      <div>${esc(j.thesis)}</div>
      <div class="two"><div><div class="sub">Drivers</div>${pointsHTML(j.drivers)}</div><div><div class="sub">Risks</div>${pointsHTML(j.risks)}</div></div>
      <div class="mind"><b>What would change my mind:</b> ${esc(j.what_would_change_my_mind || "–")}<br><b>Data gaps:</b> ${esc(j.data_gaps || "–")}</div></div>`;
  }
  $("#debate").className = "";
  $("#debate").innerHTML = html || `<div class="empty">No debate was produced (quick mode or an AI stage failed).</div>`;
  bindCites();
}
function renderClaims(r) {
  const roles = { fundamental: "Fundamental analyst", technical: "Price & momentum analyst", news: "News & sentiment analyst" };
  let html = "", rejected = [];
  Object.entries(r.analysts || {}).forEach(([k, a]) => {
    const ok = (a.claims || []).filter((c) => c.verified);
    rejected = rejected.concat((a.claims || []).filter((c) => !c.verified));
    html += `<div class="role">${roles[k] || esc(k)}</div><div class="muted">${esc(a.summary)}</div>` +
      ok.map((c) => `<div class="cl"><span class="ok">✓</span><div>${esc(c.text)} ${cb(c)}<small style="color:var(--mute)">${esc(c.doc_source || "")}</small></div></div>`).join("");
  });
  if (rejected.length) {
    html += `<div class="role" style="color:var(--bad)">Rejected by the citation check (${rejected.length})</div>` +
      rejected.map((c) => `<div class="cl rej"><span class="no">✗</span><div><span class="t">${esc(c.text)}</span><small>${esc(c.reason)}</small></div></div>`).join("");
  }
  $("#claims").className = "claims";
  $("#claims").innerHTML = html || `<div class="empty">No claims yet.</div>`;
  bindCites();
}
function renderSecurity(items) {
  const el = $("#security");
  if (!items || !items.length) { el.className = "empty"; el.innerHTML = "Nothing quarantined or held for this stock yet. Try a Market Shock."; return; }
  el.className = "";
  el.innerHTML = items.map((s) => `<div class="sec ${esc(s.status)}">
    <h3><span class="badge ${esc(s.status)}">${esc(s.status === "held" ? "held: verify first" : s.status)}</span>
    ${s.simulated ? '<span class="badge sim">drill</span>' : ""}<span>${esc(s.title)}</span></h3>
    <div style="font-size:12px;color:var(--mute)">Source: ${esc(s.source)} <span class="tr ${esc(s.trust)}">trust: ${esc(s.trust)}</span></div>
    <ul>${(s.reasons || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`).join("");
}
function renderExplain(r) {
  const e = r.explain || {};
  const txt = e[state.lang];
  $("#explain").className = txt ? "" : "empty";
  $("#explain").innerHTML = txt ? `<p lang="${state.lang}">${esc(txt)}</p><div class="note">${esc(r.disclosure || "")}</div>` : `Select “Explain this” to generate it.`;
}

/* ---------- citation drawer ---------- */
function bindCites() { $$(".cite").forEach((b) => (b.onclick = () => openCite(b.dataset.cite, b.dataset.quote))); }
async function openCite(cite, quote) {
  const id = cite.split("#")[0];
  try {
    const d = await api("/api/doc/" + encodeURIComponent(id));
    $("#d-title").textContent = d.title;
    $("#d-meta").innerHTML = `<span class="tr ${esc(d.trust)}">trust: ${esc(d.trust)}</span> <span class="tr">${esc(d.source)}</span> ${d.simulated ? '<span class="badge sim">drill</span>' : ""} <span class="badge ${esc(d.status)}">${esc(d.status)}</span>`;
    $("#d-body").innerHTML = d.passages.map((p) => {
      const hit = p.id === cite;
      let t = esc(p.text);
      if (hit && quote) {
        const i = p.text.toLowerCase().indexOf(quote.toLowerCase());
        if (i >= 0) t = esc(p.text.slice(0, i)) + "<mark>" + esc(p.text.slice(i, i + quote.length)) + "</mark>" + esc(p.text.slice(i + quote.length));
      }
      return `<p class="${hit ? "hit" : ""}"><small style="color:var(--mute)">${esc(p.id)}</small><br>${t}</p>`;
    }).join("");
    const a = $("#d-link");
    if (d.url && /^https?:/.test(d.url)) { a.href = d.url; a.textContent = d.url; a.style.display = ""; } else a.style.display = "none";
    drawerOpener = document.activeElement;
    $("#drawer").classList.remove("hidden");
    $("#drawer-x").focus();
  } catch (e) { toast("Could not load the source: " + e.message); }
}
let drawerOpener = null;
function closeDrawer() {
  $("#drawer").classList.add("hidden");
  if (drawerOpener && document.contains(drawerOpener)) drawerOpener.focus();
  drawerOpener = null;
}
$("#drawer-x").onclick = closeDrawer;
$("#drawer").onclick = (e) => { if (e.target.id === "drawer") closeDrawer(); };
document.addEventListener("keydown", (e) => {
  if ($("#drawer").classList.contains("hidden")) return;
  if (e.key === "Escape") { e.preventDefault(); closeDrawer(); return; }
  if (e.key === "Tab") {  // keep focus inside the dialog
    const f = $$("#drawer button, #drawer a[href]").filter((x) => x.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
});

/* ---------- shock + feed ---------- */
function verdictHTML(dec, title) {
  if (!dec) return "";
  const label = dec.status === "clean" ? "ACCEPTED" : dec.status === "held" ? "HELD: VERIFY FIRST" : "QUARANTINED";
  return `<div class="verdict ${esc(dec.status)}"><span class="badge ${esc(dec.status)}">${label}</span> <b>${esc(title || dec.title)}</b>
    <div style="font-size:12px;color:var(--mute);margin-top:4px">Source: ${esc(dec.source)} · <span class="tr ${esc(dec.trust)}">trust: ${esc(dec.trust)}</span></div>
    <ul>${dec.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`;
}
$$("[data-preset]").forEach((b) => (b.onclick = async () => {
  if (state.running) return;
  b.disabled = true;
  $("#shock-result").innerHTML = `<div class="empty">Checking the item…</div>`;
  try {
    const r = await post("/api/shock", { preset: b.dataset.preset, ticker: state.ticker });
    $("#shock-result").innerHTML = verdictHTML(r.decision, r.title);
    toast(`Injected: ${r.title}. Re-running the desk…`);
    delete state.cache[state.ticker];
    b.disabled = false;
    runAnalysis(r.title);
    if (b.dataset.preset === "real" && state.watchRan) setTimeout(() => runWatchlist(true, r.title), 800);
  } catch (e) { toast(e.message); b.disabled = false; }
}));
$("#btn-add").onclick = async () => {
  const text = $("#f-text").value.trim();
  if (!text) return toast("Paste some text first");
  $("#btn-add").disabled = true;
  try {
    const r = await post("/api/feed", { ticker: $("#f-ticker").value, source: $("#f-source").value, url: $("#f-url").value, text });
    $("#shock-result").innerHTML = verdictHTML(r.decision);
    toast("Added. Press “Re-run analysis” to see the effect.");
  } catch (e) { toast(e.message); }
  $("#btn-add").disabled = false;
};
$("#btn-rerun").onclick = () => runAnalysis("item added to the live feed");
$("#btn-reset").onclick = async () => {
  await post("/api/reset");
  state.cache = {}; state.universe.forEach((x) => { x.p = null; x.direction = null; });
  renderWatch(); clearPanels(); renderSecurity([]); $("#shock-result").innerHTML = ""; $("#portfolio").innerHTML = `<div class="empty">Run the watchlist to build a risk-managed paper portfolio.</div>`;
  toast("Drill and user-added items removed");
};
$("#btn-run").onclick = () => runAnalysis("");

/* ---------- watchlist run + portfolio ---------- */
function runWatchlist(force = false, trigger = "") {
  if (state.running) return;
  state.running = true;
  $("#btn-watch").disabled = true; $("#btn-run").disabled = true;
  $("#watch-progress").classList.remove("hidden");
  $("#watch-bar").style.width = "3%";
  const es = new EventSource(`/api/watchlist?force=${force ? 1 : 0}&trigger=${encodeURIComponent(trigger)}`);
  const end = () => { es.close(); state.running = false; $("#btn-watch").disabled = false; $("#btn-run").disabled = false; setTimeout(() => $("#watch-progress").classList.add("hidden"), 1500); };
  es.addEventListener("ticker_done", (e) => {
    const d = JSON.parse(e.data);
    setWatchP(d.ticker, d.p, d.direction);
    const done = Math.round((d.done / d.total) * 100);
    $("#watch-bar").style.width = done + "%";
    $("#watch-pb").setAttribute("aria-valuenow", done);
    $("#watch-text").textContent = `${d.done}/${d.total} analysed`;
  });
  es.addEventListener("ticker_error", (e) => { const d = JSON.parse(e.data); $("#watch-text").textContent = `${d.ticker}: ${d.msg}`; });
  es.addEventListener("portfolio", (e) => { renderPortfolio(JSON.parse(e.data).portfolio); state.watchRan = true; });
  es.addEventListener("done", () => { api("/api/stats").then((s) => setUsage(s.usage)); end(); });
  es.addEventListener("error", (e) => { if (e.data) toast(JSON.parse(e.data).msg); });
  es.onerror = () => end();
}
$("#btn-watch").onclick = () => runWatchlist(false);

async function refreshPortfolio() {
  try { const r = await api("/api/portfolio"); renderPortfolio(r.portfolio); } catch (e) { /* ignore */ }
}
function renderPortfolio(p) {
  const el = $("#portfolio");
  if (!p) { el.className = "empty"; return; }
  el.className = "";
  const L = p.limits;
  const lim = (label, val, max, unit = "%") => `<div class="lim"><div class="lbl"><span>${label}</span><span>${val}${unit} / ${max}${unit}</span></div><div class="track" role="meter" aria-label="${label}" aria-valuemin="0" aria-valuemax="${max}" aria-valuenow="${val}"><i class="${val / max > 0.9 ? "hot" : ""}" style="width:${Math.min(100, (val / max) * 100)}%"></i></div></div>`;
  const maxSec = Math.max(0, ...Object.values(p.sector_weights));
  const maxPos = Math.max(0, ...p.holdings.map((h) => h.weight));
  const held = p.holdings.filter((h) => h.weight > 0);
  el.innerHTML = `
    <table><caption class="sr-only">Paper portfolio holdings</caption><thead><tr><th scope="col">Stock</th><th scope="col">Probability</th><th scope="col" class="r">Weight</th></tr></thead><tbody>
    ${p.holdings.map((h) => `<tr><td>${esc(h.name)}<br><small style="color:var(--mute)">${esc(h.sector)}${h.shares ? ` · ${h.shares} sh` : ""}</small></td>
      <td class="${h.direction === "outperform" ? "up" : h.direction === "underperform" ? "dn" : "nu"}">${pct(h.p)}%</td>
      <td class="r">${h.weight}%<div class="wbar"><i style="width:${Math.min(100, h.weight * 10)}%"></i></div></td></tr>`).join("")}
    </tbody></table>
    <div class="lim"><div class="lbl"><span>Invested / Cash</span><span>${p.invested_pct}% / ${p.cash_pct}%</span></div></div>
    ${lim("Largest position", maxPos.toFixed(1), L.max_position)}
    ${lim("Largest sector", maxSec.toFixed(1), L.max_sector)}
    ${lim("Historical max drawdown", p.max_drawdown_pct, L.max_drawdown)}
    <div class="sub">Stress tests (loss as % of portfolio; budget ${L.stress_budget}%)</div>
    <div class="stress">${Object.entries(p.stress).map(([k, v]) => `<div class="${v.pass ? "pass" : "fail"}"><b>−${v.loss_pct}%</b><span>${esc(k.replace(/_/g, " "))}</span></div>`).join("")}</div>
    ${p.rule_log.length ? `<div class="sub">Risk rules that fired</div><ul class="rl">${p.rule_log.map((x) => `<li>${esc(x.msg)}</li>`).join("")}</ul>` : ""}
    <div class="note">${held.length} paper position(s). ${esc(p.assumptions)}</div>`;
}

/* ---------- explain + speech ---------- */
$$(".seg button").forEach((b) => (b.onclick = () => {
  state.lang = b.dataset.lang;
  $$(".seg button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
  const r = state.cache[state.ticker]; if (r) renderExplain(r);
}));
$("#btn-explain").onclick = async () => {
  try {
    $("#btn-explain").disabled = true;
    const r = await post("/api/explain", { ticker: state.ticker });
    if (state.cache[state.ticker]) { state.cache[state.ticker].explain = r.explain; renderExplain(state.cache[state.ticker]); }
  } catch (e) { toast(e.message); }
  $("#btn-explain").disabled = false;
};
$("#btn-speak").onclick = () => {
  const r = state.cache[state.ticker];
  const t = r && r.explain && r.explain[state.lang];
  if (!t) return toast("Nothing to read yet");
  if (!("speechSynthesis" in window)) return toast("Speech is not supported in this browser");
  const btn = $("#btn-speak");
  if (btn.getAttribute("aria-pressed") === "true") { speechSynthesis.cancel(); btn.setAttribute("aria-pressed", "false"); btn.textContent = "Listen"; return; }
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(t);
  u.lang = state.lang === "hi" ? "hi-IN" : "en-IN";
  const reset = () => { btn.setAttribute("aria-pressed", "false"); btn.textContent = "Listen"; };
  u.onend = reset; u.onerror = reset;
  btn.setAttribute("aria-pressed", "true"); btn.textContent = "Stop";
  speechSynthesis.speak(u);
};

init().catch((e) => toast("Failed to start: " + e.message));
