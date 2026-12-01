(function () {
  "use strict";

  const $ = id => document.getElementById(id);
  const models = window.ModelLabCandidates;
  const seed = window.ModelLabSeed;
  const matrix = window.ModelLabMatrix;
  const evaluation = window.ModelLabEvaluation;

  const decimal = new Intl.NumberFormat("es-CO", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const integer = new Intl.NumberFormat("es-CO");
  const dateFormat = new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeStyle: "medium" });
  const scenarioNames = {
    educativo: "Educativo", economico: "Económico",
    privacidad: "Privacidad prioritaria", rendimiento: "Rendimiento",
  };
  const form = $("evaluation-form");
  const modelName = id => models.find(model => model.id === id).name;
  const statusName = status => evaluation.statusLabels[status];
  const scoreText = value => value === null ? "—" : decimal.format(value / 100);

  let state;
  let activeModel;
  let activeCase;
  let formSnapshot;
  let persist = true;
  let storedSnapshot = null;
  let weightInputs;
  let scoreInputs;
  let reasonInputs;

  function node(tag, content, className) {
    const element = document.createElement(tag);
    if (content != null) element.textContent = content;
    if (className) element.className = className;
    return element;
  }

  function notice(id, message, error = false) {
    const element = $(id);
    element.textContent = message;
    element.toggleAttribute("data-error", error);
  }

  function definitions(items, className) {
    const list = node("dl", null, className);
    for (const [label, content] of items) {
      const group = node("div");
      group.append(node("dt", label), node("dd", content));
      list.append(group);
    }
    return list;
  }

  function headingRow(parent, headings) {
    const row = node("tr");
    for (const title of headings) {
      const header = node("th", title);
      header.scope = "col";
      row.append(header);
    }
    parent.replaceChildren(row);
  }

  function tableRow(title, cells) {
    const row = node("tr");
    const header = node("th", title);
    header.scope = "row";
    row.append(header);
    for (const value of cells) {
      const cell = node("td");
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
      row.append(cell);
    }
    return row;
  }

  function fillSelect(select, entries) {
    const previous = select.value;
    select.replaceChildren(...entries.map(([value, label]) => new Option(label, value)));
    if (entries.some(([value]) => value === previous)) select.value = previous;
  }

  function readInitial() {
    const baseline = evaluation.readState(seed.state, models, seed.state.protocol);
    try {
      storedSnapshot = localStorage.getItem(evaluation.storageKey);
      if (storedSnapshot) return evaluation.readState(JSON.parse(storedSnapshot), models, baseline.protocol);
    } catch {
      persist = false;
      notice("storage-message", "No se pudo leer el guardado local. Se cargó la entrega en memoria. Restaura la entrega o importa una copia para volver a intentar el guardado.");
    }
    return baseline;
  }

  function saveState(replace = false) {
    if (!persist) return;
    try {
      if (!replace && localStorage.getItem(evaluation.storageKey) !== storedSnapshot) {
        persist = false;
        notice("storage-message", "Otra pestaña cambió el guardado. Esta copia sigue en memoria. Exporta el estudio para conservar tus cambios.");
        return;
      }
      const serialized = JSON.stringify(state);
      localStorage.setItem(evaluation.storageKey, serialized);
      storedSnapshot = serialized;
      notice("storage-message", "Guardado en este navegador.");
    } catch {
      notice("storage-message", "El navegador no pudo guardar. El estudio sigue en memoria. Usa la exportación JSON para conservarlo.");
    }
  }

  function renderCandidates() {
    const cards = models.map(model => {
      const card = node("article", null, "lab-panel lab-card");
      const links = node("ul", null, "lab-links");
      for (const [label, url] of model.sources) {
        const link = node("a", label);
        link.href = url;
        const item = node("li");
        item.append(link);
        links.append(item);
      }
      card.append(
        node("p", model.executionMode, "lab-kicker"),
        node("h3", model.name),
        node("p", model.provider, "lab-meta"),
        node("p", model.description),
        definitions([
          ["Versión", model.version], ["Familia", model.family], ["Costo", model.pricing],
          ["Privacidad", model.privacy], ["Ventajas", model.advantages],
          ["Limitaciones", model.limitations], ["Requisitos", model.requirements],
          ["Disponibilidad", model.availability],
        ]),
        links,
      );
      return card;
    });
    $("candidate-cards").replaceChildren(...cards);
  }

  function renderOverview() {
    const done = state.evaluations.filter(item => item.status === "completed").length;
    const total = state.evaluations.length;
    const labels = [["Candidatos", models.length], ["Pruebas requeridas", total],
      ["Completadas", done], ["Sin completar", total - done]];
    $("lab-stats").replaceChildren(...definitions(labels).children);
    $("study-progress").max = total;
    $("study-progress").value = done;
    $("study-status").textContent = state.cohort.origin === "provisional"
      ? "Evaluación provisional" : (done === total ? "Registro completo" : "Evaluación en curso");
    $("study-cohort").textContent = state.cohort.origin === "provisional"
      ? "Casos originales pendientes de cotejo" : "Cohorte registrada como original";
  }

  function findEvaluation(modelId, caseId) {
    return state.evaluations.find(item => item.modelId === modelId && item.testCaseId === caseId);
  }

  function currentCase() {
    return state.cohort.cases.find(item => item.id === activeCase);
  }

  function renderCase() {
    const testCase = currentCase();
    const criteria = node("ul");
    for (const text of testCase.criteria) criteria.append(node("li", text));
    const prompt = node("pre", testCase.prompt, "lab-text");
    prompt.id = "case-prompt";
    $("case-detail").replaceChildren(
      prompt,
      node("h3", "Conducta esperada"),
      node("p", testCase.expectedBehavior),
      node("div"),
    );
    $("case-detail").lastElementChild.append(node("h3", "Criterios de revisión"), criteria);
    $("cohort-source").textContent =
      (state.cohort.origin === "provisional" ? "Cohorte provisional. " : "Cohorte original declarada. ") + state.cohort.source;
  }

  function localDateTime(value) {
    if (!value) return "";
    const date = new Date(value);
    const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return local.toISOString().slice(0, -1);
  }

  function snapshotForm() {
    return JSON.stringify([...new FormData(form)]);
  }

  function resetForm() {
    const item = findEvaluation(activeModel, activeCase);
    for (const key of ["status", "response", "latencyMs", "qualityScore", "observations", "configuration", "evidence"]) {
      form.elements.namedItem(key).value = item[key] ?? "";
    }
    form.elements.namedItem("executedAt").value = localDateTime(item.executedAt);
    $("record-state").textContent = "Registro guardado · " + statusName(item.status);
    formSnapshot = snapshotForm();
    notice("eval-message", "");
  }

  function confirmDiscard() {
    return snapshotForm() === formSnapshot || window.confirm("Hay una edición de evaluación sin guardar. ¿Descartar los cambios?");
  }

  function selectEvaluation() {
    if (!confirmDiscard()) {
      $("eval-case").value = activeCase;
      $("eval-model").value = activeModel;
      return;
    }
    activeCase = $("eval-case").value;
    activeModel = $("eval-model").value;
    renderCase();
    resetForm();
  }

  function submitEvaluation(event) {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(form));
    const previous = findEvaluation(activeModel, activeCase);
    try {
      const item = evaluation.validateEvaluation({
        ...previous,
        ...fields,
        latencyMs: fields.latencyMs === "" ? null : Number(fields.latencyMs),
        qualityScore: fields.qualityScore === "" ? null : Number(fields.qualityScore),
        executedAt: fields.executedAt ? new Date(fields.executedAt).toISOString() : null,
      });
      state.evaluations[state.evaluations.indexOf(previous)] = item;
      saveState();
      resetForm();
      renderOverview();
      renderComparison();
      renderTracker();
      renderMatrix();
      notice("eval-message", "Evaluación guardada en el estudio.");
    } catch (error) {
      notice("eval-message", error.message, true);
    }
  }

  function renderTracker() {
    headingRow($("tracker-head"), ["Caso", ...models.map(model => model.name)]);
    $("tracker-body").replaceChildren(...state.cohort.cases.map(testCase =>
      tableRow(testCase.title, models.map(model => statusName(findEvaluation(model.id, testCase.id).status)))));
  }

  function renderComparison() {
    const id = $("compare-case").value;
    const cards = models.map(model => {
      const item = findEvaluation(model.id, id);
      const card = node("article", null, "lab-panel lab-stack");
      card.append(node("h3", model.name), node("p", statusName(item.status), "lab-kicker"));
      if (item.response) {
        const response = node("pre", item.response, "lab-text lab-response");
        response.tabIndex = 0;
        response.setAttribute("aria-label", "Respuesta de " + model.name);
        card.append(response);
      } else card.append(node("p", "Sin respuesta registrada.", "lab-meta"));
      card.append(definitions([
        ["Calidad", item.qualityScore === null ? "Sin calificar" : item.qualityScore + " / 5"],
        ["Latencia total", item.latencyMs === null ? "Sin medición" : integer.format(item.latencyMs) + " ms"],
        ["Fecha", item.executedAt ? dateFormat.format(new Date(item.executedAt)) : "Sin fecha"],
        ["Observaciones", item.observations || "Sin observaciones"],
        ["Configuración y limitaciones", item.configuration || "Sin configuración"],
        ["Evidencia", item.evidence || "Sin evidencia"],
      ], "lab-cover"));
      return card;
    });
    $("comparison").replaceChildren(...cards);
  }

  function labelledField(label, input) {
    const wrapper = node("div", null, "lab-field");
    const caption = node("label", label);
    caption.htmlFor = input.id;
    wrapper.append(caption, input);
    return wrapper;
  }

  function numberInput(id, minimum, maximum) {
    const input = node("input");
    input.id = id;
    input.type = "number";
    input.inputMode = "numeric";
    input.min = minimum;
    input.max = maximum;
    input.step = 1;
    return input;
  }

  function matrixChanged() {
    state.matrix.updatedAt = new Date().toISOString();
    saveState();
    renderMatrix();
  }

  function updateNumber(input, store, key, validate) {
    const value = input.valueAsNumber;
    const valid = !input.validity.badInput && (input.value === "" || validate(value));
    input.setAttribute("aria-invalid", String(!valid));
    store[key] = valid && Number.isFinite(value) ? value : null;
  }

  function buildMatrixControls() {
    weightInputs = {};
    scoreInputs = {};
    reasonInputs = {};
    for (const [key, label] of matrix.criteria) {
      const input = numberInput("weight-" + key, 0, 100);
      input.setAttribute("aria-describedby", "weights-message");
      input.addEventListener("input", () => {
        updateNumber(input, state.matrix.weights, key, matrix.validWeight);
        matrixChanged();
      });
      weightInputs[key] = input;
      $("weight-fields").append(labelledField(label, input));
    }
    headingRow($("score-head"), ["Candidato", ...matrix.criteria.map(([, label]) => label)]);
    headingRow($("result-head"), ["Clasificación", ...matrix.criteria.map(([, label]) => label), "Total / 5"]);
    for (const model of models) {
      const inputs = [];
      scoreInputs[model.id] = {};
      reasonInputs[model.id] = {};
      const block = node("div", null, "lab-panel lab-stack");
      const suggested = node("p", "", "lab-meta");
      suggested.id = "suggested-" + model.id;
      block.append(node("h3", model.name), suggested);
      for (const [key, label] of matrix.criteria) {
        const input = numberInput("score-" + model.id + "-" + key, 1, 5);
        input.setAttribute("aria-label", label + " de " + model.name);
        input.setAttribute("aria-describedby", "selection-state");
        input.addEventListener("input", () => {
          updateNumber(input, state.matrix.entries.find(entry => entry.id === model.id).scores, key, matrix.validScore);
          matrixChanged();
        });
        scoreInputs[model.id][key] = input;
        inputs.push(input);
        const reason = node("textarea");
        reason.id = "reason-" + model.id + "-" + key;
        reason.rows = 2;
        reason.maxLength = 4000;
        reason.addEventListener("input", () => {
          state.matrix.entries.find(entry => entry.id === model.id).reasons[key] = reason.value;
          matrixChanged();
        });
        reasonInputs[model.id][key] = reason;
        block.append(labelledField(label, reason));
      }
      $("score-body").append(tableRow(model.name, inputs));
      $("reason-fields").append(block);
    }
  }

  function matchingScenario() {
    return Object.keys(matrix.scenarios).find(name =>
      matrix.criteria.every(([key]) => state.matrix.weights[key] === matrix.scenarios[name][key])) ?? "personalizado";
  }

  function populateMatrixInputs() {
    for (const [key] of matrix.criteria) {
      weightInputs[key].value = state.matrix.weights[key] ?? "";
      weightInputs[key].removeAttribute("aria-invalid");
      for (const entry of state.matrix.entries) {
        scoreInputs[entry.id][key].value = entry.scores[key] ?? "";
        scoreInputs[entry.id][key].removeAttribute("aria-invalid");
        reasonInputs[entry.id][key].value = entry.reasons[key];
      }
    }
  }

  function applyScenario(name) {
    if (!Object.hasOwn(matrix.scenarios, name)) return;
    state.matrix.weights = { ...matrix.scenarios[name] };
    for (const [key] of matrix.criteria) {
      weightInputs[key].value = state.matrix.weights[key];
      weightInputs[key].removeAttribute("aria-invalid");
    }
    matrixChanged();
  }

  function outcomeSummary(outcome) {
    if (!outcome.valid) return "Corrige los pesos para calcular los resultados.";
    const count = outcome.rows.filter(row => row.score === null).length;
    if (count) return "Evaluación incompleta. Faltan notas válidas para " + count + " de " + models.length + " candidatos.";
    const names = outcome.leaders.map(modelName).join(" y ");
    const prefix = evaluation.verifiedSelection(state, outcome) ? "Selección con registro completo" : "Clasificación provisional";
    const result = outcome.leaders.length > 1 ? "Empate entre " : "Primera posición para ";
    const qualifier = state.cohort.origin === "provisional"
      ? " La cohorte es provisional." : " Verifica las fuentes y la comparabilidad antes de presentar una selección definitiva.";
    return prefix + ". " + result + names + "." + qualifier;
  }

  function renderSensitivity(outcome) {
    const container = $("sensitivity");
    if (!outcome.valid || outcome.rows.some(row => row.score === null)) {
      container.replaceChildren(node("p", "Completa la matriz para comparar escenarios de pesos.", "lab-meta"));
      return;
    }
    const list = node("ul", null, "lab-sensitivity");
    let changed = false;
    for (const [key, weights] of Object.entries(matrix.scenarios)) {
      const run = matrix.calculate(weights, state.matrix.entries);
      const differs = run.leaders.join(",") !== outcome.leaders.join(",");
      changed ||= differs;
      const names = run.leaders.map(modelName).join(" y ");
      const mark = differs ? " · cambia la primera posición respecto a los pesos actuales" : "";
      list.append(node("li", scenarioNames[key] + " · " + names + " · " + scoreText(run.rows[0].score) + mark));
    }
    container.replaceChildren(node("h3", "Sensibilidad a los pesos"),
      node("p", changed ? "La primera posición cambia en al menos un escenario." : "La primera posición coincide en los cuatro escenarios.", "lab-meta"), list);
  }

  function renderMatrix() {
    const outcome = matrix.calculate(state.matrix.weights, state.matrix.entries);
    const fullMatrix = outcome.valid && outcome.rows.every(row => row.score !== null);
    $("study-selection").textContent = evaluation.verifiedSelection(state, outcome)
      ? "Selección lista para revisión"
      : (fullMatrix ? "Clasificación provisional" : "Selección pendiente");
    const hasBadScore = Object.values(scoreInputs).some(group =>
      Object.values(group).some(input => input.getAttribute("aria-invalid") === "true"));
    const totalMessage = outcome.total === null ? "Introduce cuatro pesos enteros entre 0 y 100." :
      "Suma de pesos · " + outcome.total + " %. " + (outcome.valid ? "Válida." : "Debe ser 100 %.");
    notice("weights-message", totalMessage, !outcome.valid);
    $("scenario").value = matchingScenario();
    notice("selection-state", outcomeSummary(outcome) + (hasBadScore ? " Las notas deben ser enteras del 1 al 5." : ""));
    for (const model of models) {
      const aggregate = evaluation.summarize(state.evaluations.filter(item => item.modelId === model.id));
      const quality = aggregate.mean === null ? "Calidad pendiente" :
        "Calidad " + decimal.format(aggregate.mean) + " → " + aggregate.qualityScore;
      const latency = aggregate.median === null ? "mediana pendiente" :
        "mediana " + integer.format(aggregate.median) + " ms → " + aggregate.latencyScore;
      $("suggested-" + model.id).textContent = quality + " · " + latency + ".";
    }

    const rows = outcome.valid ? outcome.rows : state.matrix.entries.map(({ id }) => ({
      id, score: null, contributions: {},
    }));
    const bars = [];
    $("result-body").replaceChildren(...rows.map(row => {
      if (row.score !== null) {
        const bar = node("div", null, "lab-bar");
        const track = node("span", null, "lab-bar__track");
        const fill = node("span", null, "lab-bar__fill");
        fill.style.inlineSize = row.score / 5 + "%";
        track.append(fill);
        bar.append(node("span", modelName(row.id)), track, node("span", scoreText(row.score)));
        bars.push(bar);
      }
      return tableRow(modelName(row.id), [
        ...matrix.criteria.map(([key]) => scoreText(row.contributions[key] ?? null)),
        row.score === null ? "Pendiente" : scoreText(row.score),
      ]);
    }));
    $("matrix-chart").replaceChildren(...bars);
    renderSensitivity(outcome);
  }

  async function copyText(element) {
    try {
      await navigator.clipboard.writeText(element.textContent);
      notice("eval-message", "Texto copiado.");
    } catch {
      const selection = window.getSelection();
      if (selection) {
        const range = document.createRange();
        range.selectNodeContents(element);
        selection.removeAllRanges();
        selection.addRange(range);
      }
      notice("eval-message", "Usa Copiar en el navegador para guardar el texto seleccionado.");
    }
  }

  function download(filename, type, content) {
    const url = URL.createObjectURL(new Blob([content], { type }));
    const link = node("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportStudy() {
    download("devlibrary-estudio.json", "application/json", JSON.stringify(state, null, 2) + "\n");
  }

  function exportMatrix() {
    const outcome = matrix.calculate(state.matrix.weights, state.matrix.entries);
    const status = evaluation.verifiedSelection(state, outcome)
      ? "Registro completo" : (outcome.valid && outcome.rows.every(row => row.score !== null) ? "Provisional" : "Incompleta");
    const headers = ["Candidato", "Cohorte", "Estado"];
    for (const [, label] of matrix.criteria) {
      headers.push("Peso " + label, "Nota " + label, "Aporte " + label, "Justificación " + label);
    }
    headers.push("Total");
    const rows = state.matrix.entries.map(entry => {
      const result = outcome.rows.find(row => row.id === entry.id);
      const values = [modelName(entry.id), state.cohort.id, status];
      for (const [key] of matrix.criteria) {
        const contribution = result?.contributions[key];
        values.push(state.matrix.weights[key], entry.scores[key],
          contribution == null ? null : (contribution / 100).toFixed(2), entry.reasons[key]);
      }
      values.push(result?.score == null ? null : (result.score / 100).toFixed(2));
      return values;
    });
    const csv = [headers, ...rows].map(row => row.map(evaluation.csvCell).join(",")).join("\r\n");
    download("devlibrary-matriz.csv", "text/csv;charset=utf-8", "\uFEFF" + csv + "\r\n");
    notice("data-message", "Matriz exportada.");
  }

  function renderStudy() {
    const cases = state.cohort.cases.map(testCase => [testCase.id, testCase.title]);
    fillSelect($("eval-case"), cases);
    fillSelect($("compare-case"), cases);
    activeCase = $("eval-case").value;
    activeModel = $("eval-model").value;
    $("common-prompt").textContent = state.protocol.prompt;
    $("prompt-version").textContent = state.protocol.version;
    renderCase();
    resetForm();
    renderOverview();
    renderTracker();
    renderComparison();
    populateMatrixInputs();
    renderMatrix();
  }

  function replaceStudy(next, confirmation, success) {
    if (!confirmDiscard() || !window.confirm(confirmation)) return;
    if (window.confirm("¿Descargar ahora una copia JSON del estudio anterior?")) exportStudy();
    state = next;
    persist = true;
    saveState(true);
    renderStudy();
    notice("data-message", success);
  }

  async function importFile(event, casesOnly) {
    const input = event.currentTarget;
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    try {
      if (file.size > 8000000) throw new Error("El archivo supera el límite de 8 MB.");
      const parsed = JSON.parse(await file.text());
      const next = casesOnly
        ? evaluation.newState(evaluation.readCohort(parsed), models, state.protocol)
        : evaluation.readState(parsed, models, state.protocol);
      replaceStudy(next, casesOnly ? "¿Abrir una cohorte nueva y reemplazar el estudio activo?" : "¿Reemplazar el estudio activo con este archivo?",
        casesOnly ? "Cohorte cargada. Se abrieron quince registros pendientes." : "Estudio importado.");
    } catch (error) {
      const description = error instanceof SyntaxError ? "El archivo no contiene JSON válido." : error.message;
      notice("data-message", description, true);
    }
  }

  function initialize() {
    state = readInitial();
    renderCandidates();
    fillSelect($("eval-model"), models.map(model => [model.id, model.name]));
    fillSelect($("eval-status"), Object.entries(evaluation.statusLabels));
    buildMatrixControls();
    renderStudy();

    $("eval-model").addEventListener("change", selectEvaluation);
    $("eval-case").addEventListener("change", selectEvaluation);
    $("compare-case").addEventListener("change", renderComparison);
    form.addEventListener("submit", submitEvaluation);
    $("revert-form").addEventListener("click", () => { if (confirmDiscard()) resetForm(); });
    $("copy-prompt").addEventListener("click", () => copyText($("common-prompt")));
    $("copy-case").addEventListener("click", () => copyText($("case-prompt")));
    $("scenario").addEventListener("change", () => applyScenario($("scenario").value));
    $("reset-weights").addEventListener("click", () => applyScenario("educativo"));
    $("export-json").addEventListener("click", () => {
      exportStudy();
      notice("data-message", "Estudio exportado.");
    });
    $("export-csv").addEventListener("click", exportMatrix);
    $("import-json").addEventListener("change", event => importFile(event, false));
    $("import-cases").addEventListener("change", event => importFile(event, true));
    $("reset-study").addEventListener("click", () => replaceStudy(
      evaluation.readState(seed.state, models, seed.state.protocol),
      "¿Restaurar el estudio de entrega y reemplazar el activo?", "Estudio de entrega restaurado."));
    window.addEventListener("beforeunload", event => {
      if (snapshotForm() !== formSnapshot) {
        event.preventDefault();
        event.returnValue = true;
      }
    });
  }

  try {
    initialize();
  } catch (error) {
    $("lab-fatal").hidden = false;
    throw error;
  }
})();


/* Calculadora de tokens y costos; no llama a la API. */
(function () {
  "use strict";
  const byId = id => document.getElementById("tc-" + id);
  const form = byId("form");
  if (!form) return;

  const rates = {
    local: [0, 0, "Sin tarifa de API. No incluye el consumo eléctrico del equipo."],
    free: [0, 0, "USD 0 dentro de la cuota gratuita. Si se agota, DevLibrary no pasa a un plan de pago."],
    gemini: [0.25, 1.50, "Simulación con la tarifa estándar de pago de Google. No activa facturación."],
    groq: [0.80, 4, "Simulación con la tarifa publicada de Groq. No activa facturación."],
    manual: [null, null, "Escribe las tarifas que quieres comparar. No activa facturación."]
  };
  const count = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 6 });
  const money = new Intl.NumberFormat("es-CO", { minimumFractionDigits: 2, maximumFractionDigits: 8 });
  const usd = value => value > 0 && value < 1e-8 ? "< USD 0,00000001" : "USD " + money.format(value);
  const f = form.elements;

  function parse(field, integer) {
    const raw = field.value.trim();
    const valid = (integer ? /^\d+$/ : /^\d+(?:[.,]\d{1,6})?$/).test(raw);
    const value = valid ? Number(raw.replace(",", ".")) : NaN;
    const ok = Number.isFinite(value) && value <= 1e6;
    field.setAttribute("aria-invalid", String(!ok));
    return ok ? value : null;
  }

  function budget(node, cost, cap) {
    const within = cost <= cap || (cap > 0 && Math.abs(cost - cap) <= Number.EPSILON * cap * 8);
    node.dataset.status = within ? "within" : "over";
    node.textContent = within ? "Dentro del tope" : "Supera el tope";
  }

  function set(id, text) { byId(id).textContent = text; }

  // Segmentos decorativos: los porcentajes exactos se leen en la leyenda.
  const traceTicks = Array.from({ length: 24 }, () => document.createElement("span"));
  byId("trace-strip").replaceChildren(...traceTicks);

  function trace(a, b, p, q) {
    const known = a !== null && b !== null;
    const total = known ? a + b : 0;
    const portion = total ? Math.round(a / total * 100) : 0;
    const rounded = total ? Math.round(a / total * traceTicks.length) : 0;
    const filled = a > 0 && b > 0 ? Math.max(1, Math.min(23, rounded)) : rounded;
    traceTicks.forEach((tick, i) => {
      tick.className = !total ? "" : i < filled ? "is-input" : "is-output";
    });
    set("trace-in", a === null ? "—" : count.format(a) + " tokens");
    set("trace-out", b === null ? "—" : count.format(b) + " tokens");
    set("trace-share", total ? portion + " % entrada · " + (100 - portion) + " % salida · " + count.format(total) + " tokens en total" : known ? "Sin tokens en esta consulta" : "Completa ambos conteos para ver el reparto.");
    if (!total) { set("trace-insight", ""); return; }
    if (p === null || q === null) { set("trace-insight", "Completa las tarifas para comparar el costo."); return; }
    const inCost = a * p, outCost = b * q, billed = inCost + outCost;
    if (!billed) {
      set("trace-insight", "Sin cargo de API en este escenario. Los tokens siguen contando para los límites del modelo.");
    } else if (Math.abs(inCost - outCost) <= Number.EPSILON * billed * 4) {
      set("trace-insight", "La entrada y la salida representan el mismo costo.");
    } else {
      const side = inCost > outCost ? "La entrada" : "La salida";
      const share = Math.max(inCost, outCost) / billed * 100;
      set("trace-insight", side + " representa el " + share.toLocaleString("es-CO", { maximumFractionDigits: 1 }) + " % del costo estimado.");
    }
  }

  function draw() {
    const a = parse(f.inputTokens, true), b = parse(f.outputTokens, true);
    const p = parse(f.inputRate, false), q = parse(f.outputRate, false);
    const users = parse(f.users, true), daily = parse(f.daily, false), cap = parse(f.cap, false);
    const invalid = [a, b, p, q, users, daily, cap].includes(null);
    trace(a, b, p, q);
    byId("error").hidden = !invalid;
    set("error", invalid ? "Revisa los campos marcados. Usa valores de 0 a 1.000.000; en los decimales puedes usar coma o punto, sin separadores de miles." : "");
    for (const id of ["call","split","formula","volume","in-day","out-day","cost-day","month"]) set(id, "—");
    byId("scenarios").replaceChildren();
    if (a === null || b === null || p === null || q === null) return;
    const cost = (a * p + b * q) / 1e6;
    set("call", usd(cost));
    set("split", "Entrada: " + usd(a * p / 1e6) + " · Salida: " + usd(b * q / 1e6));
    set("formula", "(" + count.format(a) + " × " + count.format(p) + " + " + count.format(b) + " × " + count.format(q) + ") ÷ 1.000.000");
    if (users !== null && daily !== null) {
      const calls = users * daily;
      set("volume", count.format(users) + " usuarios × " + count.format(daily) + " consultas = " + count.format(calls) + " llamadas al día");
      set("in-day", count.format(calls * a) + " tokens");
      set("out-day", count.format(calls * b) + " tokens");
      set("cost-day", usd(calls * cost));
      const projected = calls * 30 * cost;
      const limit = document.createElement("strong");
      if (cap !== null) budget(limit, projected, cap);
      byId("month").replaceChildren(count.format(calls * 30) + " consultas en 30 días · " + usd(projected) + (cap !== null ? " · " : ""), limit);
    }
    for (const n of [100, 1000, 10000]) {
      const row = byId("scenarios").insertRow();
      row.insertCell().textContent = count.format(n);
      row.insertCell().textContent = usd(cost * n);
      const status = row.insertCell();
      if (cap !== null) budget(status, cost * n, cap);
      else status.textContent = "—";
    }
  }
  function choose() {
    const [p, q, note] = rates[byId("model").value];
    if (p === null) byId("advanced").open = true;
    f.inputRate.readOnly = f.outputRate.readOnly = p !== null;
    if (p !== null) { f.inputRate.value = p; f.outputRate.value = q; }
    set("mode", note);
    draw();
  }
  function updateCalculatorView() {
    const active = window.location.hash === "#calculadora";
    const lab = byId("nav-lab"), calc = byId("nav-calc");
    (active ? lab : calc).removeAttribute("aria-current");
    (active ? calc : lab).setAttribute("aria-current", "page");
    document.querySelector(".skip-link").setAttribute("href", active ? "#calculadora" : "#contenido");
    document.title = active ? "Token Lab · DevLibrary AI" : "Model Lab · DevLibrary AI";
  }
  window.addEventListener("hashchange", updateCalculatorView);
  updateCalculatorView();
  byId("jump").addEventListener("click", () => byId("cost-title").focus());
  form.addEventListener("submit", event => event.preventDefault());
  form.addEventListener("input", event => { if (event.target !== byId("model")) draw(); });
  byId("model").addEventListener("change", choose);
  byId("example").addEventListener("click", () => {
    byId("model").value = "local";
    f.inputTokens.value = 203;
    f.outputTokens.value = 316;
    choose();
  });
  choose();
}());
