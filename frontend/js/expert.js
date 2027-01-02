// Expertentest: Kopfleiste, Einführung, Startseite mit vorgegebener Frage, Fachliche Bewertung (Schritt 07), Abschluss.
// Die Fragebogen-Definition kommt vom Backend (`GET /api/expert/state`); hier wird sie nur dargestellt.
import { h } from "./dom.js";

const EXPERT_INTRO = [
  "Sie erhalten nacheinander zehn vorgegebene Forschungsfragen.",
  "Je Frage durchlaufen Sie den Workflow: Datenbedarf prüfen, Datensätze und Kombinationen ansehen, Empfehlung lesen.",
  "Anschließend bewerten Sie die Empfehlung mit einem kurzen Fragebogen. Danach startet automatisch die nächste Frage.",
  "Ihre Eingaben und Bewertungen werden gespeichert. Die Fragen können nicht geändert werden.",
];

const SIMULATION_NOTE = "Dieser Test läuft als standardisierte Simulation: Alle Teilnehmenden sehen dieselben, vorab aufgezeichneten Ergebnisse. "
  + "Die Forschungsfrage und alle Ergebnisse sind festgelegt; nur der Fragebogen ist auszufüllen.";

const RESET_CONFIRM = "Alle Eingaben und Ergebnisse dieses Durchlaufs verwerfen und wieder bei Frage 1 beginnen?";

// ---------------------------------------------------------------- Kopfleiste
export function expertBar(ctx) {
  const ex = ctx.state.expert;
  if (!ex || !ex.session) return null;
  const done = ex.session.status === "completed";
  const current = ex.current ? ex.current.case_index : ex.total;
  const segs = [];
  for (let i = 1; i <= ex.total; i += 1) {
    const cls = done || i < current ? "is-done" : i === current ? "is-current" : "";
    segs.push(h("span", { class: `expert-progress__seg ${cls}`.trim() }));
  }
  return h("div", { class: "expert-bar" },
    h("div", { class: "expert-bar__row" },
      h("b", { text: done ? "Expertentest abgeschlossen" : `Expertentest · Fall ${current} von ${ex.total}` }),
      h("span", { class: "expert-bar__right" },
        h("span", { class: "expert-bar__id", text: `Teilnehmer ${ex.session.participant_id}` }),
        done ? null : h("button", { class: "btn btn--ghost", type: "button", text: "↺ Zurücksetzen",
          title: "Alle Eingaben dieses Durchlaufs verwerfen und wieder bei Frage 1 beginnen",
          onclick: () => { if (window.confirm(RESET_CONFIRM)) ctx.expertReset(); } }))),
    done ? null : h("p", { text: "Die Forschungsfrage ist vorgegeben. Bitte durchlaufen Sie den Workflow bis zur Empfehlung und bewerten Sie diese anschließend." }),
    h("p", { class: "expert-bar__note", text: SIMULATION_NOTE }),
    h("div", { class: "expert-progress", "aria-hidden": "true" }, segs));
}

// ---------------------------------------------------------------- Einführung
export function expertIntroView(ctx) {
  return h("section", { class: "hero" },
    h("h1", { text: "Expertentest" }),
    h("p", { class: "hero__lead", text: "Vielen Dank für Ihre Mitwirkung. Der Test bewertet, wie gut der Workflow aus einer Forschungsfrage eine geeignete Datengrundlage ableitet." }),
    ctx.state.error ? h("p", { class: "banner banner--error", role: "alert", text: ctx.state.error }) : null,
    h("ul", { class: "why" }, EXPERT_INTRO.map((t) => h("li", { text: t }))),
    h("div", { class: "start-row" },
      h("button", { class: "btn btn--primary btn--lg", type: "button", text: "Expertentest starten", onclick: () => ctx.expertStart(false) })));
}

// ---------------------------------------------------------------- Schritt 1 mit vorgegebener Frage
export function expertStartView(ctx) {
  const question = ctx.state.question;
  const ta = h("textarea", { id: "question", rows: "4", readonly: "readonly", class: "ask--readonly", "aria-readonly": "true" });
  ta.value = question;
  return h("section", { class: "hero" },
    h("h1", { text: "Vorgegebene Forschungsfrage" }),
    h("p", { class: "hero__lead", text: "Diese Frage ist für den Test vorgegeben und kann nicht geändert werden. Starten Sie die Analyse des Datenbedarfs." }),
    ctx.state.error ? h("p", { class: "banner banner--error", role: "alert", text: ctx.state.error }) : null,
    h("label", { class: "field-label", for: "question", text: "Forschungsfrage" }),
    h("div", { class: "ask" }, ta),
    h("div", { class: "start-row" },
      h("button", { class: "btn btn--primary btn--lg", type: "button", text: "Datenbedarf analysieren", dataset: { focus: "go" },
        onclick: () => ctx.analyze(question) })));
}

// ---------------------------------------------------------------- Schritt 07: Fachliche Bewertung
function optionLabel(group, o, onPick, checked) {
  const input = h("input", { type: "radio", name: group, value: o.value, checked });
  input.addEventListener("change", () => onPick(o.value));
  return h("label", { class: "pick" }, input,
    h("span", { class: "pick__body" }, h("b", { text: o.label }), o.hint ? h("small", { text: o.hint }) : null));
}

function errorLine(ctx, key) {
  return ctx.state.expertErrors[key] ? h("p", { class: "rate-err", role: "alert", text: ctx.state.expertErrors[key] }) : null;
}

function singleQuestion(ctx, q, no) {
  const answers = ctx.state.expertAnswers;
  const err = h("div", {}, errorLine(ctx, q.id));
  const pick = (value) => { answers[q.id] = value; delete ctx.state.expertErrors[q.id]; err.replaceChildren(); ctx.saveDraft(); };
  return h("fieldset", { class: `rate-q ${q.primary ? "rate-q--primary" : ""}`.trim() },
    h("legend", { class: "rate-q__title" }, h("span", { class: "rate-q__no", text: `${no}.` }), q.title),
    h("p", { class: "rate-q__text", text: q.text }),
    h("div", { class: "rate-opts" }, q.options.map((o) => optionLabel(q.id, o, pick, answers[q.id] === o.value))), err);
}

function matrixQuestion(ctx, q, no) {
  const answers = ctx.state.expertAnswers;
  return h("fieldset", { class: "rate-q" },
    h("legend", { class: "rate-q__title" }, h("span", { class: "rate-q__no", text: `${no}.` }), q.title),
    h("p", { class: "rate-q__text", text: q.text }),
    q.rows.map((row) => {
      const err = h("div", {}, errorLine(ctx, row.id));
      const pick = (value) => { answers[row.id] = value; delete ctx.state.expertErrors[row.id]; err.replaceChildren(); ctx.saveDraft(); };
      return h("fieldset", { class: "dim" }, h("legend", { text: row.label }),
        h("div", { class: "dim__opts" }, q.options.map((o) => optionLabel(row.id, o, pick, answers[row.id] === o.value))), err);
    }));
}

function textQuestion(ctx, q, no) {
  const answers = ctx.state.expertAnswers;
  const ta = h("textarea", { id: q.id, class: "rate-text", rows: "4", maxlength: String(q.max_length || 4000) });
  ta.value = answers[q.id] || "";
  ta.addEventListener("input", () => { answers[q.id] = ta.value; ctx.saveDraft(); });
  return h("div", { class: "rate-q" },
    h("label", { class: "rate-q__title", for: q.id }, h("span", { class: "rate-q__no", text: `${no}.` }), q.title),
    h("p", { class: "rate-q__text", text: q.text }), ta);
}

// Pflichtfelder der Fragebogen-Definition: je Einzelfrage die Frage selbst, bei der Matrix jede Zeile.
function requiredKeys(questionnaire) {
  return questionnaire.questions.filter((q) => q.required)
    .flatMap((q) => (q.type === "matrix" ? q.rows.map((r) => r.id) : [q.id]));
}

function submitRating(ctx) {
  const st = ctx.state;
  const keys = requiredKeys(st.expert.questionnaire);
  const missing = keys.filter((k) => !st.expertAnswers[k]);
  st.expertErrors = Object.fromEntries(missing.map((k) => [k, "Bitte wählen Sie eine Antwort."]));
  if (missing.length) {
    ctx.rerender();
    const first = document.querySelector(".rate-err");
    if (first) first.scrollIntoView({ block: "center", behavior: "smooth" });
    return;
  }
  const payload = { case_index: st.expert.current.case_index };
  for (const k of keys) payload[k] = st.expertAnswers[k];
  const comment = (st.expertAnswers.q7_comment || "").trim();
  if (comment) payload.q7_comment = comment;
  ctx.expertRate(payload);
}

export function ratingView(ctx) {
  const st = ctx.state;
  const cur = st.expert.current;
  const primary = st.result && st.result.primary_recommendation;
  let no = 0;
  const questions = st.expert.questionnaire.questions.map((q) => {
    no += 1;
    if (q.type === "matrix") return matrixQuestion(ctx, q, no);
    if (q.type === "text") return textQuestion(ctx, q, no);
    return singleQuestion(ctx, q, no);
  });
  const last = cur.case_index === cur.total;
  return h("div", { class: "stack" },
    h("button", { class: "btn btn--ghost back", type: "button", text: "← Zur Empfehlung", onclick: () => ctx.goto(5) }),
    h("div", { class: "section-head" }, h("div", {}, h("h2", { text: "07 – Fachliche Bewertung" }),
      h("p", { text: "Bitte bewerten Sie die Empfehlung dieses Falls. Ihre Antworten werden gespeichert." }))),
    h("div", { class: "rate-subject" },
      h("small", { text: "Forschungsfrage" }), h("p", { text: cur.question }),
      primary ? [h("small", { text: "Bewertete Datengrundlage" }), h("p", { text: primary.members.map((m) => m.abbreviation).join(" + ") })] : null),
    st.error ? h("p", { class: "banner banner--error", role: "alert", text: st.error }) : null,
    h("p", { id: "draft-status", class: "adm-muted", role: "status", "aria-live": "polite",
      text: st.expertAnswers && Object.keys(st.expertAnswers).length ? "Gespeicherter Entwurf wiederhergestellt." : "Ihre Antworten werden laufend als Entwurf gespeichert." }),
    h("form", { class: "rate", novalidate: "novalidate", onsubmit: (e) => { e.preventDefault(); submitRating(ctx); } },
      questions,
      h("div", { class: "actions__right" },
        h("button", { class: "btn btn--primary btn--lg", type: "submit",
          text: last ? "Bewertung abschließen" : "Bewertung speichern und nächsten Fall starten" }))));
}

// ---------------------------------------------------------------- Abschluss
export function expertFinishedView(ctx) {
  const ex = ctx.state.expert;
  return h("section", { class: "hero" },
    h("h1", { text: "Expertentest erfolgreich abgeschlossen." }),
    h("p", { class: "hero__lead", text: "Vielen Dank für Ihre Teilnahme." }),
    ctx.state.error ? h("p", { class: "banner banner--error", role: "alert", text: ctx.state.error }) : null,
    h("ul", { class: "done-list" }, ex.completed.map((c) => h("li", {},
      h("b", { text: `Fall ${c.case_index}` }), h("span", { class: "done-list__q", text: c.question }),
      h("span", { class: "done-list__r", text: `Gesamteignung: ${c.q2_label || "–"}` })))),
    h("button", { class: "btn btn--lg", type: "button", text: "Neuen Durchlauf für eine weitere Person starten",
      onclick: () => ctx.expertStart(true) }));
}
