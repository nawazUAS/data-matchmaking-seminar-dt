// Einstiegspunkt: Zustand, Navigation und Laden der Ansichten.
import { api } from "./api.js";
import { clear, h } from "./dom.js";
import { adminView, devBar, newAdminState, reloadAdmin } from "./admin.js";
import { expertBar, expertFinishedView, expertIntroView, expertStartView, ratingView } from "./expert.js";
import { combinationsView, profileView, recommendationView, resultsView, startView } from "./views.js";

const STEPS = ["Frage", "Datenbedarf", "Datensätze", "Kombinationen", "Empfehlung"];
const EXPERT_STEP = "Bewertung"; // 6. Schritt, nur im Expertentest (Überschrift der Seite: „07 – Fachliche Bewertung“)

const state = {
  step: 1,
  question: "",
  profile: null,
  result: null,
  error: "",
  loading: null,      // Text der (dezenten) Ladeanzeige bei der Suche
  analyzing: null,    // { preview } solange die Ableitung läuft (Streaming); nie ein Profil
  developer: false,   // Entwicklersicht (vom Backend per DEVELOPER_MODE gesteuert): Verfahren manuell wählbar
  method: "llm",      // Ableitung (nur Entwicklersicht wählbar): "llm" | "rules"
  searchMethod: "hybrid", // Suche (nur Entwicklersicht wählbar): "bm25" | "embedding" | "hybrid"
  health: null,
  mode: null,         // Expertentestmodus laut Backend: "dev" (Aufzeichnung) | "final" (Simulation) | null
  expertMode: false,  // FINAL-Simulation für Experten (mode === "final")
  locked: false,      // Workflow schreibgeschützt (FINAL-Simulation oder DEV-Aufzeichnung)
  devRun: null,       // aktuell aufgezeichneter DEV-Durchlauf (Kurzfassung) oder null
  admin: newAdminState(), // Zustand des Administrator-Bereichs (Token nur in api.js im Speicher)
  expert: null,       // Zustand des Expertentests laut Backend (Session, aktueller Fall, Fragebogen)
  expertAnswers: {},  // Entwurf der Fragebogenantworten des aktuellen Falls (nur im Speicher)
  expertErrors: {},   // Pflichtfeld-Hinweise je Frage
  filters: { apply_time_filter: true, periodicities: [], identifiers_any: [], categories: [], assume_open_end_ongoing: true },
};

const ctx = {
  state,
  catalog: null,
  rerender,
  goto,
  analyze,
  search,
  reset,
  expertStart,
  expertRate,
  expertReset,
  devOpen,
  devClose,
  saveDraft,
  isUnknown(field) {
    const p = state.profile;
    if (!p) return true;
    if (field === "time_period") return p.time_period.start === null;
    if (field === "frequency") return p.frequency.values.length === 0;
    return (p[field] || []).length === 0;
  },
};

const mainEl = document.getElementById("main");
const stepperEl = document.getElementById("stepper");

const busy = () => !!state.loading || !!state.analyzing;

// Administrator-Bereich: im DEV-Modus die Startseite (außerhalb einer Aufzeichnung), im FINAL-Modus unter #admin.
const adminRoute = () => (state.mode === "dev" ? !state.devRun : state.mode === "final" && location.hash === "#admin");

// Im Expertentest läuft der Workflow erst nach dem Start der Session (und nur bis zum Abschluss).
const expertShowsWorkflow = () => !state.expertMode || (state.expert?.session?.status === "active");

function maxStep() {
  if (state.result) return state.expertMode ? 6 : 5;
  if (state.profile || state.analyzing) return 2;
  return 1;
}

function renderStepper() {
  clear(stepperEl);
  if (adminRoute() || !expertShowsWorkflow()) return;
  (state.expertMode ? [...STEPS, EXPERT_STEP] : STEPS).forEach((label, i) => {
    const n = i + 1;
    const cls = n === state.step ? "step--current" : n < state.step ? "step--done" : "";
    stepperEl.append(h("button", {
      class: `step ${cls}`, type: "button", disabled: n > maxStep() || busy(),
      "aria-current": n === state.step ? "step" : null,
      onclick: () => goto(n),
    }, h("span", { class: "step__num", text: n }), h("span", { class: "step__label", text: label })));
  });
}

function loadingView() {
  return h("div", { class: "loading", role: "status", "aria-live": "polite" }, h("div", { class: "spinner" }), h("p", { text: state.loading }));
}

function render(focusKey) {
  renderStepper();
  clear(mainEl);
  let view;
  if (state.loading) view = loadingView();
  else if (adminRoute()) view = adminView(ctx);
  else if (!expertShowsWorkflow()) view = state.expert?.session ? expertFinishedView(ctx) : expertIntroView(ctx);
  else if (state.step === 2 && (state.analyzing || state.profile)) view = profileView(ctx);
  else if (state.step === 3 && state.result) view = resultsView(ctx);
  else if (state.step === 4 && state.result) view = combinationsView(ctx);
  else if (state.step === 5 && state.result) view = recommendationView(ctx);
  else if (state.step === 6 && state.expertMode && state.result) view = ratingView(ctx);
  else view = state.expertMode ? expertStartView(ctx) : startView(ctx);
  const bar = adminRoute() ? null : state.expertMode ? expertBar(ctx) : devBar(ctx);
  if (bar) mainEl.append(bar);
  mainEl.append(view);
  if (focusKey) {
    const el = mainEl.querySelector(`[data-focus="${focusKey}"]`);
    if (el) el.focus();
  }
}

function rerender(focusKey) { render(focusKey); }

function goto(step) {
  if (busy() || step > maxStep()) return;
  state.step = step;
  state.error = "";
  render();
  window.scrollTo({ top: 0, behavior: "smooth" });
  mainEl.focus({ preventScroll: true });
}

// Ableitung des Anforderungsprofils (gestreamt). Während des Streams werden nur abgeschlossene Teile als
// schreibgeschützte Vorschau gezeigt; das Profil (und damit jede Bearbeitung/Suche) entsteht erst mit `final`.
async function analyze(question) {
  const q = (question || "").trim();
  if (q.length < 3 || busy()) return;
  if (state.locked && state.profile) { goto(2); return; } // Profil liegt bereits vor (Neuladen/Zurück): nicht neu ableiten
  state.question = q;
  state.error = "";
  const hadProfile = !!state.profile;
  state.analyzing = { preview: null };
  state.step = 2;
  render();
  window.scrollTo({ top: 0 });
  try {
    state.profile = await api.analyzeStream(q, state.method, (preview) => {
      if (state.analyzing) { state.analyzing.preview = preview; render(); }
    });
    state.result = null;
  } catch (err) {
    state.error = err.message;
    state.step = hadProfile ? 2 : 1;
  } finally {
    state.analyzing = null;
    render();
    window.scrollTo({ top: 0 });
  }
}

async function search() {
  const tp = state.profile.time_period;
  if (tp.start !== null && tp.end !== null && tp.end < tp.start) {
    state.error = "Bitte korrigiere den Zeitraum: Das Endjahr darf nicht vor dem Startjahr liegen.";
    render();
    return;
  }
  state.error = "";
  state.loading = "Katalog wird durchsucht und Verknüpfungen werden geprüft …";
  render();
  try {
    state.result = await api.recommend(state.profile, state.filters,
      { top_datasets: 8, max_combinations: 6, max_set_size: 3, search_method: state.searchMethod });
    state.step = 3;
    await refreshDevRun();
  } catch (err) {
    state.error = err.message;
    state.step = 2;
  } finally {
    state.loading = null;
    render();
    window.scrollTo({ top: 0 });
  }
}

async function refreshDevRun() {
  if (!state.devRun) return;
  try {
    state.devRun = (await api.adminGet(`/api/expert/dev/runs/${state.devRun.recording_id}/state`)).recording;
  } catch { /* nur Statusanzeige */ }
}

// Öffnet einen DEV-Durchlauf im (schreibgeschützten) Workflow; der echte Workflow läuft und wird aufgezeichnet.
async function devOpen(id) {
  if (busy()) return;
  state.error = "";
  state.loading = "Durchlauf wird geladen …";
  render();
  try {
    api.setRun(id);
    const st = await api.adminGet(`/api/expert/dev/runs/${id}/state`);
    state.devRun = st.recording;
    state.locked = true;
    state.question = st.question;
    state.profile = st.profile;
    state.result = st.result;
    state.step = st.result ? 5 : st.profile ? 2 : 1;
  } catch (err) {
    api.setRun(null);
    state.admin.error = err.message;
  } finally {
    state.loading = null;
    render();
    window.scrollTo({ top: 0 });
  }
}

function devClose() {
  if (busy()) return;
  api.setRun(null);
  state.devRun = null;
  state.locked = false;
  state.question = "";
  state.profile = null;
  state.result = null;
  state.step = 1;
  state.error = "";
  state.admin.run = null;
  reloadAdmin(ctx);
  window.scrollTo({ top: 0 });
}

// Entwurf des Fragebogens (FINAL): kurz nach der letzten Eingabe speichern; Fehler blockieren nie das Ausfüllen.
let draftTimer = null;
const setDraftStatus = (text) => {
  const el = document.getElementById("draft-status");
  if (el) el.textContent = text;
};

function saveDraft() {
  if (!state.expertMode || !state.expert?.current) return;
  clearTimeout(draftTimer);
  const caseIndex = state.expert.current.case_index;
  const answers = { ...state.expertAnswers };
  setDraftStatus("Entwurf wird gespeichert …");
  draftTimer = setTimeout(async () => {
    try {
      await api.expertDraft(caseIndex, answers);
      setDraftStatus("Entwurf gespeichert – Sie können später hier fortfahren.");
    } catch {
      setDraftStatus("Der Entwurf konnte nicht gespeichert werden.");
    }
  }, 600);
}

// Übernimmt den Zustand des Expertentests vom Backend und setzt den Workflow auf den aktuellen Fall.
function applyExpert(ex) {
  const cur = ex.current;
  state.expert = ex;
  state.expertAnswers = cur && cur.draft ? { ...cur.draft } : {};
  state.expertErrors = {};
  state.error = "";
  state.question = cur ? cur.question : "";
  state.profile = cur ? cur.profile : null;
  state.result = cur ? cur.result : null;
  state.step = state.result ? (cur.draft ? 6 : 5) : state.profile ? 2 : 1;
}

async function expertCall(loadingText, call) {
  if (busy()) return;
  state.error = "";
  state.loading = loadingText;
  render();
  try {
    applyExpert(await call());
  } catch (err) {
    state.error = err.message;
  } finally {
    state.loading = null;
    render();
    window.scrollTo({ top: 0 });
  }
}

function expertStart(restart) { return expertCall("Expertentest wird gestartet …", () => api.expertStart(restart)); }
function expertReset() { return expertCall("Durchlauf wird zurückgesetzt …", () => api.expertReset()); }
function expertRate(answers) {
  clearTimeout(draftTimer);
  return expertCall("Bewertung wird gespeichert …", () => api.expertRate(answers));
}

function reset() {
  if (state.mode === "final" && location.hash === "#admin") { location.hash = ""; return; }
  if (busy() || state.mode) return;
  state.step = 1;
  state.question = "";
  state.profile = null;
  state.result = null;
  state.error = "";
  render();
  window.scrollTo({ top: 0 });
}

document.getElementById("brand").addEventListener("click", reset);

window.addEventListener("hashchange", () => render());

async function init() {
  render();
  try {
    [state.health, ctx.catalog] = await Promise.all([api.health(), api.catalogOptions()]);
    state.mode = state.health.expert_mode || null;
    state.expertMode = state.mode === "final";
    state.developer = !!state.health.developer_mode && !state.mode;
    if (state.expertMode) applyExpert(await api.expertState());
    // Ohne API-Key kann keine LLM-Ableitung laufen: die Auswahl startet ehrlich bei „regelbasiert“.
    if (state.developer && !state.health.llm_configured) state.method = "rules";
  } catch (err) {
    state.error = err.message;
  }
  render();
}

init();
