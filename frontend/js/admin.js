// Administrator-Bereich des Expertentests (nur mit Token): DEV-Aufzeichnungen und FINAL-Zusammenstellung (DEV)
// bzw. Sessions, Fortschritt und Export (FINAL). Das Token bleibt nur im Speicher (api.js), nie in URL oder Browser-Speicher.
import { api } from "./api.js";
import { h } from "./dom.js";

const DEV = "/api/expert/dev";
const STEP_LABELS = {
  research_question: "1 · Forschungsfrage",
  requirements_derivation: "2 · Ableitung der Datenanforderungen",
  requirements_confirmation: "3 · Konkretisierung der Anforderungen",
  dataset_search: "4 · Datensatzsuche",
  combination: "5 · Kombination",
  result_output: "6 · Ergebnis",
};
const APPROVAL = { draft: "Entwurf", approved: "Freigegeben", discarded: "Verworfen" };
const STATUS = { in_progress: "unvollständig", completed: "abgeschlossen", failed: "fehlgeschlagen" };
const SESSION_STATUS = { active: "läuft", completed: "abgeschlossen", reset: "zurückgesetzt" };

export function newAdminState() {
  return {
    authed: false, tab: "runs", cases: null, run: null, overview: null, selection: null, preview: null,
    label: "", sessions: null, busy: false, error: "", notice: "",
  };
}

const fmt = (t) => (t ? String(t).slice(0, 19).replace("T", " ") : "–");
const badge = (text, kind = "") => h("span", { class: `adm-badge ${kind}`.trim(), text });
const approvalKind = (a) => (a === "approved" ? "is-ok" : a === "discarded" ? "is-off" : "");

// Führt eine Admin-Aktion aus (eine zur Zeit); Fehler erscheinen als Hinweis, 403 führt zur Anmeldung zurück.
async function act(ctx, fn) {
  const a = ctx.state.admin;
  if (a.busy) return;
  a.busy = true; a.error = ""; a.notice = "";
  ctx.rerender();
  try {
    await fn(a);
  } catch (err) {
    a.error = err.message;
    if (err.status === 403) { a.authed = false; api.setAdminToken(null); }
  } finally {
    a.busy = false;
    ctx.rerender();
  }
}

const loadCases = async (a) => { a.cases = (await api.adminGet(`${DEV}/cases`)).cases; };
const loadSessions = async (a) => { a.sessions = await api.adminGet("/api/expert/admin/sessions"); };

async function loadCompose(a) {
  a.overview = await api.adminGet(`${DEV}/final/overview`);
  if (!a.selection) {
    a.selection = a.overview.cases.map((c) => {
      const runs = c.approved_runs;
      return { case_id: c.case_id, order: c.order, question: c.question, runs,
        include: runs.length > 0, recording_id: runs.length ? runs[runs.length - 1].recording_id : null };
    });
  }
}

async function reload(ctx) {
  const a = ctx.state.admin;
  if (ctx.state.mode === "final") return loadSessions(a);
  await loadCases(a);
  if (a.tab === "final") {
    a.selection = null; // Auswahl aus den aktuell freigegebenen Durchläufen neu aufbauen
    a.preview = null;
    await loadCompose(a);
  }
  return null;
}

export const reloadAdmin = (ctx) => act(ctx, () => reload(ctx));

function login(ctx, token) {
  return act(ctx, async (a) => {
    api.setAdminToken(token);
    try {
      await (ctx.state.mode === "final" ? loadSessions(a) : loadCases(a));
      a.authed = true;
    } catch (err) {
      api.setAdminToken(null);
      throw err;
    }
  });
}

// ---------------------------------------------------------------- gemeinsame Teile
function banners(a) {
  return [
    a.error ? h("p", { class: "banner banner--error", role: "alert", text: a.error }) : null,
    a.notice ? h("p", { class: "banner banner--info", role: "status", text: a.notice }) : null,
  ];
}

function loginView(ctx) {
  const a = ctx.state.admin;
  const input = h("input", { type: "password", id: "admin-token", autocomplete: "off", class: "adm-input", required: "required" });
  return h("section", { class: "hero" },
    h("h1", { text: "Administrator-Bereich" }),
    h("p", { class: "hero__lead", text: ctx.state.mode === "dev"
      ? "DEV-Modus: Aufzeichnung der Workflow-Durchläufe, Freigabe und FINAL-Zusammenstellung."
      : "Sessions, Fortschritt, Bewertungen und Export der Expertensessions." }),
    banners(a),
    h("form", { class: "adm-form", onsubmit: (e) => { e.preventDefault(); login(ctx, input.value.trim()); } },
      h("label", { class: "field-label", for: "admin-token", text: "Administrator-Token" }), input,
      h("button", { class: "btn btn--primary", type: "submit", disabled: a.busy, text: "Anmelden" })));
}

function tabs(ctx) {
  const a = ctx.state.admin;
  const tab = (id, label) => h("button", { type: "button", class: `adm-tab ${a.tab === id ? "is-current" : ""}`.trim(),
    text: label, disabled: a.busy, onclick: () => act(ctx, async () => { a.tab = id; a.run = null; await reload(ctx); }) });
  return h("div", { class: "adm-tabs" }, tab("runs", "Aufzeichnungen (Ground-Truth-Fälle)"), tab("final", "FINAL-Zusammenstellung"),
    h("span", { class: "adm-tabs__right" },
      h("button", { type: "button", class: "btn btn--ghost", text: "Gesamtexport (JSON)", disabled: a.busy,
        onclick: () => act(ctx, () => api.adminDownload(`${DEV}/export`, "expert_dev_export.json")) })));
}

// ---------------------------------------------------------------- DEV: Fälle und Durchläufe
function runRow(ctx, r) {
  const a = ctx.state.admin;
  const open = r.approval === "draft" && r.status !== "completed";
  return h("li", { class: "adm-run" },
    h("b", { text: r.run_id }), badge(APPROVAL[r.approval], approvalKind(r.approval)), badge(STATUS[r.status]),
    h("span", { class: "adm-run__meta", text: `${r.steps_done.length} von 6 Schritten · ${fmt(r.updated_at)}${r.steps_failed ? ` · ${r.steps_failed} fehlgeschlagene Versuche` : ""}` }),
    h("span", { class: "adm-run__actions" },
      h("button", { type: "button", class: "btn btn--ghost", disabled: a.busy, text: "Details",
        onclick: () => act(ctx, async () => { a.run = await api.adminGet(`${DEV}/runs/${r.recording_id}`); }) }),
      open ? h("button", { type: "button", class: "btn", disabled: a.busy, text: "Fortsetzen",
        onclick: () => ctx.devOpen(r.recording_id) }) : null));
}

function casesView(ctx) {
  const a = ctx.state.admin;
  return h("ol", { class: "adm-cases" }, (a.cases || []).map((c) => h("li", { class: "adm-case" },
    h("div", { class: "adm-case__head" }, h("b", { text: `Fall ${c.order}` }), h("code", { text: c.case_id }),
      h("button", { type: "button", class: "btn btn--primary", disabled: a.busy, text: "Neuen Durchlauf aufzeichnen",
        onclick: () => startRun(ctx, c.case_id) })),
    h("p", { class: "adm-case__q", text: c.question }),
    c.runs.length ? h("ul", { class: "adm-runs" }, c.runs.map((r) => runRow(ctx, r))) : h("p", { class: "adm-muted", text: "Noch keine Durchläufe." }))));
}

async function startRun(ctx, caseId) {
  let id = null;
  await act(ctx, async () => { id = (await api.adminPost(`${DEV}/runs`, { case_id: caseId })).recording_id; });
  if (id) await ctx.devOpen(id);
}

// ---------------------------------------------------------------- DEV: Detailansicht eines Durchlaufs
function stepDetails(step) {
  const pre = h("pre", { class: "adm-json" });
  const box = h("details", { class: "adm-step" },
    h("summary", {}, h("b", { text: STEP_LABELS[step.step_id] || step.step_id }), " ",
      badge(step.status === "ok" ? "ok" : step.status === "pending" ? "offen" : "Fehler", step.status === "ok" ? "is-ok" : ""),
      h("span", { class: "adm-muted", text: ` ${fmt(step.started_at)} → ${fmt(step.completed_at)} · ${step.events.length} Ereignisse` })), pre);
  box.addEventListener("toggle", () => { // große Ausgaben erst beim Öffnen aufbauen
    if (box.open && !pre.textContent) pre.textContent = JSON.stringify({ input: step.input, output: step.output, events: step.events }, null, 2);
  });
  return box;
}

function runDetailView(ctx) {
  const a = ctx.state.admin;
  const d = a.run;
  const done = d.status === "completed";
  const refresh = async () => { a.run = await api.adminGet(`${DEV}/runs/${d.recording_id}`); await loadCases(a); };
  const decide = (kind, question) => {
    if (window.confirm(question)) act(ctx, async () => { await api.adminPost(`${DEV}/runs/${d.recording_id}/${kind}`); await refresh(); });
  };
  return h("div", { class: "stack" },
    h("button", { class: "btn btn--ghost back", type: "button", text: "← Zur Übersicht", onclick: () => { a.run = null; ctx.rerender(); } }),
    h("div", { class: "section-head" }, h("div", {},
      h("h2", { text: `Durchlauf ${d.run_id}` }),
      h("p", {}, h("code", { text: d.gt_case_id }), " ", badge(APPROVAL[d.approval], approvalKind(d.approval)), " ", badge(STATUS[d.status])))),
    banners(a),
    h("p", { class: "adm-q", text: d.research_question }),
    h("p", { class: "adm-muted", text: `Angelegt ${fmt(d.created_at)} · Workflow ${d.workflow_version} · Prüfsumme ${d.content_hash.slice(0, 12)}` }),
    h("div", { class: "adm-actions" },
      h("button", { type: "button", class: "btn", disabled: a.busy, text: "JSON herunterladen",
        onclick: () => act(ctx, () => api.adminDownload(`${DEV}/runs/${d.recording_id}/download`, `${d.gt_case_id}_${d.run_id}.json`)) }),
      d.approval === "draft" && d.status !== "completed" ? h("button", { type: "button", class: "btn", disabled: a.busy,
        text: "Aufzeichnung fortsetzen", onclick: () => ctx.devOpen(d.recording_id) }) : null,
      d.approval === "draft" ? h("button", { type: "button", class: "btn btn--primary", disabled: a.busy || !done,
        title: done ? "" : "Nur vollständig abgeschlossene Durchläufe sind freigebbar",
        text: "Für FINAL-Modus freigeben", onclick: () => decide("approve", "Durchlauf freigeben? Freigegebene Durchläufe sind danach unveränderlich.") }) : null,
      d.approval !== "approved" && d.approval !== "discarded" ? h("button", { type: "button", class: "btn btn--ghost", disabled: a.busy,
        text: "Verwerfen", onclick: () => decide("discard", "Durchlauf verwerfen? Er bleibt gespeichert, ist aber nicht mehr auswählbar.") }) : null),
    d.failed_attempts.length ? h("p", { class: "adm-muted", text: `${d.failed_attempts.length} fehlgeschlagene Versuche (siehe Gesamtexport).` }) : null,
    h("div", { class: "adm-steps" }, d.steps.map(stepDetails)));
}

// ---------------------------------------------------------------- DEV: FINAL-Zusammenstellung
const selectedItems = (a) => a.selection.filter((r) => r.include && r.recording_id)
  .map((r) => ({ case_id: r.case_id, recording_id: r.recording_id }));

function changed(ctx) { ctx.state.admin.preview = null; ctx.rerender(); }

function move(ctx, i, delta) {
  const list = ctx.state.admin.selection;
  const j = i + delta;
  if (j < 0 || j >= list.length) return;
  [list[i], list[j]] = [list[j], list[i]];
  changed(ctx);
}

function composeRow(ctx, r, i) {
  const a = ctx.state.admin;
  const box = h("input", { type: "checkbox", checked: r.include, disabled: !r.runs.length || a.busy, "aria-label": `Fall ${r.order} aufnehmen` });
  box.addEventListener("change", () => { r.include = box.checked; changed(ctx); });
  const sel = h("select", { class: "adm-input", disabled: !r.runs.length || a.busy, "aria-label": `Durchlauf für Fall ${r.order}` },
    r.runs.map((x) => h("option", { value: x.recording_id, text: `${x.run_id} · ${fmt(x.completed_at)}` })));
  if (r.recording_id) sel.value = r.recording_id;
  sel.addEventListener("change", () => { r.recording_id = sel.value; changed(ctx); });
  return h("li", { class: `adm-pick ${r.include ? "" : "is-off"}`.trim() },
    box, h("b", { text: `Fall ${r.order}` }), h("code", { text: r.case_id }), sel,
    h("span", { class: "adm-pick__move" },
      h("button", { type: "button", class: "btn btn--ghost", text: "▲", "aria-label": "Nach oben", onclick: () => move(ctx, i, -1) }),
      h("button", { type: "button", class: "btn btn--ghost", text: "▼", "aria-label": "Nach unten", onclick: () => move(ctx, i, 1) })),
    h("p", { class: "adm-case__q", text: r.runs.length ? r.question : `${r.question} (kein freigegebener Durchlauf)` }));
}

function composeView(ctx) {
  const a = ctx.state.admin;
  if (!a.overview) return h("p", { class: "adm-muted", text: "Wird geladen …" });
  const pv = a.preview;
  const label = h("input", { type: "text", class: "adm-input", maxlength: "120", placeholder: "Bezeichnung der Version (optional)" });
  label.value = a.label;
  label.addEventListener("input", () => { a.label = label.value; });
  return h("div", { class: "stack" },
    h("p", { class: "adm-muted", text: "Je Fall einen freigegebenen Durchlauf wählen, Reihenfolge festlegen, nicht benötigte Fälle abwählen. Nur freigegebene, abgeschlossene Durchläufe sind zulässig." }),
    h("ol", { class: "adm-picks" }, a.selection.map((r, i) => composeRow(ctx, r, i))),
    h("div", { class: "adm-actions" },
      h("button", { type: "button", class: "btn", disabled: a.busy, text: "Auswahl prüfen",
        onclick: () => act(ctx, async () => { a.preview = await api.adminPost(`${DEV}/final/preview`, { selection: selectedItems(a) }); }) })),
    pv ? h("div", { class: `adm-preview ${pv.valid ? "is-ok" : "is-bad"}` },
      h("b", { text: pv.valid ? `Auswahl gültig: ${pv.case_count} Fälle · Prüfsumme ${pv.content_hash.slice(0, 12)}` : "Auswahl nicht veröffentlichbar" }),
      pv.errors.length ? h("ul", {}, pv.errors.map((e) => h("li", { text: e }))) : null,
      h("ol", {}, pv.cases.map((c) => h("li", { text: `${c.case_id} (${c.run_id}): ${c.question}` })))) : null,
    h("div", { class: "adm-actions" }, label,
      h("button", { type: "button", class: "btn btn--primary", disabled: a.busy || !(pv && pv.valid), text: "FINAL-Evaluationsversion veröffentlichen",
        onclick: () => {
          if (!window.confirm("Neue FINAL-Version veröffentlichen? Sie ist danach unveränderlich; laufende Expertensessions bleiben auf ihrer Version.")) return;
          act(ctx, async () => {
            const v = await api.adminPost(`${DEV}/final/publish`, { selection: selectedItems(a), label: a.label });
            a.notice = `FINAL-Version ${v.version} veröffentlicht (${v.case_count} Fälle).`;
            a.preview = null; a.label = "";
            await loadCompose(a);
          });
        } })),
    versionsView(ctx, a.overview.versions));
}

function versionsView(ctx, versions) {
  const a = ctx.state.admin;
  return h("div", {}, h("h3", { text: "Veröffentlichte FINAL-Versionen" }),
    versions.length ? h("ul", { class: "adm-runs" }, versions.map((v) => h("li", { class: "adm-run" },
      h("b", { text: `Version ${v.version}` }), h("span", { text: v.label }),
      h("span", { class: "adm-run__meta", text: `${v.case_count} Fälle · ${fmt(v.created_at)} · Prüfsumme ${v.content_hash.slice(0, 12)}` }),
      ctx.state.mode === "dev" ? h("button", { type: "button", class: "btn btn--ghost", disabled: a.busy, text: "JSON herunterladen",
        onclick: () => act(ctx, () => api.adminDownload(`${DEV}/final/versions/${v.version}/download`, `final_v${String(v.version).padStart(3, "0")}.json`)) }) : null)))
      : h("p", { class: "adm-muted", text: "Noch keine Version veröffentlicht." }));
}

function devAdminView(ctx) {
  const a = ctx.state.admin;
  return h("div", { class: "stack" },
    h("div", { class: "section-head" }, h("div", {}, h("h2", { text: "DEV-Modus · Aufzeichnung" }),
      h("p", { text: "Der echte Workflow läuft und wird Schritt für Schritt aufgezeichnet. Freigegebene Durchläufe bilden die FINAL-Simulation." }))),
    banners(a), tabs(ctx),
    a.run ? runDetailView(ctx) : a.tab === "final" ? composeView(ctx) : casesView(ctx));
}

// ---------------------------------------------------------------- FINAL: Sessions und Export
function finalAdminView(ctx) {
  const a = ctx.state.admin;
  const data = a.sessions || { sessions: [], versions: [] };
  const exp = (fmtName, file) => h("button", { type: "button", class: "btn", disabled: a.busy, text: `Export (${fmtName.toUpperCase()})`,
    onclick: () => act(ctx, () => api.adminDownload(`/api/expert/admin/export?format=${fmtName}`, file)) });
  return h("div", { class: "stack" },
    h("div", { class: "section-head" }, h("div", {}, h("h2", { text: "FINAL-Modus · Sessions" }),
      h("p", { text: "Fortschritt und Bewertungen der Expertensessions (pseudonymisierte Teilnehmer-IDs)." }))),
    banners(a),
    h("div", { class: "adm-actions" },
      h("button", { type: "button", class: "btn btn--ghost", disabled: a.busy, text: "Aktualisieren", onclick: () => act(ctx, () => reload(ctx)) }),
      exp("json", "expert_test_export.json"), exp("csv", "expert_test_export.csv")),
    data.sessions.length ? h("table", { class: "adm-table" },
      h("thead", {}, h("tr", {}, ["Teilnehmer", "Status", "Version", "Fortschritt", "Gestartet", "Zuletzt", "Gesamteignung je Fall"]
        .map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, data.sessions.map((s) => h("tr", {},
        h("td", { text: s.participant_id }), h("td", { text: SESSION_STATUS[s.status] || s.status }),
        h("td", { text: s.final_version === null ? "–" : String(s.final_version) }),
        h("td", { text: `${s.completed_cases} von ${s.total_cases}` }),
        h("td", { text: fmt(s.started_at) }), h("td", { text: fmt(s.updated_at) }),
        h("td", { text: s.cases.map((c) => `${c.case_index}: ${c.q2_overall || "–"}`).join(" · ") }))))) :
      h("p", { class: "adm-muted", text: "Noch keine Sessions." }),
    versionsView(ctx, data.versions.map((v) => ({ ...v, content_hash: v.content_hash || "" }))));
}

// ---------------------------------------------------------------- Einstieg
export function adminView(ctx) {
  const a = ctx.state.admin;
  if (!a.authed) return loginView(ctx);
  return ctx.state.mode === "final" ? finalAdminView(ctx) : devAdminView(ctx);
}

// Kopfleiste des aufgezeichneten Workflows (DEV): zeigt den Durchlauf und führt zurück in den Administrator-Bereich.
export function devBar(ctx) {
  const run = ctx.state.devRun;
  if (!run) return null;
  const finished = run.status === "completed";
  return h("div", { class: "expert-bar" },
    h("div", { class: "expert-bar__row" },
      h("b", { text: `DEV-Aufzeichnung · Durchlauf ${run.run_id}` }),
      h("span", { class: "expert-bar__right" }, badge(STATUS[run.status]),
        h("button", { class: "btn btn--ghost", type: "button", text: "← Zum Administrator-Bereich", onclick: () => ctx.devClose() }))),
    h("p", { text: finished
      ? "Der Durchlauf ist vollständig aufgezeichnet. Prüfen und freigeben Sie ihn im Administrator-Bereich."
      : "Der echte Workflow läuft. Jeder Schritt wird unmittelbar nach Abschluss gespeichert; der Durchlauf kann jederzeit fortgesetzt werden." }));
}
