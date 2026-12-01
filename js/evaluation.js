(function (root) {
  "use strict";

  const matrix = typeof module === "object" && module.exports
    ? require("./matrix.js") : root.ModelLabMatrix;
  const statusLabels = Object.freeze({
    pending: "Pendiente", completed: "Completada",
    blocked: "Bloqueada", invalidated: "Invalidada",
  });
  const version = 1;
  const storageKey = "devlibrary:model-lab:v1";
  const text = (value, limit) => typeof value === "string" && value.length <= limit;
  const required = (value, limit) => text(value, limit) && value.trim().length > 0;
  const record = value => value && typeof value === "object" && !Array.isArray(value);
  const validId = value => text(value, 64) && /^[a-z0-9][a-z0-9-]*$/.test(value);
  const dateTime = value => text(value, 24) && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(value) &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString() === value;

  function readCohort(value) {
    if (!record(value) || value.version !== version || !validId(value.id) ||
        !["original", "provisional"].includes(value.origin) || !required(value.source, 2000) ||
        !Array.isArray(value.cases) || value.cases.length !== 5) {
      throw new Error("La cohorte debe indicar versión, origen, fuente y cinco casos.");
    }
    const cases = value.cases.map(item => {
      if (!record(item) || !validId(item.id) || !required(item.title, 120) ||
          !required(item.prompt, 12000) || !required(item.expectedBehavior, 4000) ||
          !Array.isArray(item.criteria) || item.criteria.length < 1 || item.criteria.length > 12 ||
          !item.criteria.every(criterion => required(criterion, 500))) {
        throw new Error("Cada caso requiere ID, título, consulta, conducta esperada y criterios.");
      }
      const { id, title, prompt, expectedBehavior, criteria } = item;
      return { id, title, prompt, expectedBehavior, criteria: [...criteria] };
    });
    if (new Set(cases.map(item => item.id)).size !== 5 ||
        new Set(cases.map(item => item.prompt.trim())).size !== 5) {
      throw new Error("Los cinco identificadores y consultas deben ser únicos.");
    }
    return { version, id: value.id, origin: value.origin, source: value.source, cases };
  }

  function emptyEvaluation(modelId, testCaseId, promptVersion) {
    return {
      modelId, testCaseId, promptVersion, status: "pending", response: "",
      latencyMs: null, qualityScore: null, observations: "", configuration: "",
      evidence: "", executedAt: null,
    };
  }

  function validateEvaluation(item) {
    if (!record(item) || !Object.hasOwn(statusLabels, item.status) ||
        !text(item.response, 60000) || !text(item.observations, 8000) ||
        !text(item.configuration, 4000) || !text(item.evidence, 2000) ||
        !(item.latencyMs === null || (Number.isSafeInteger(item.latencyMs) && item.latencyMs > 0)) ||
        !(item.qualityScore === null || matrix.validScore(item.qualityScore)) ||
        !(item.executedAt === null || dateTime(item.executedAt))) {
      throw new Error("Revisa las notas, latencia, fecha y longitud de los campos.");
    }
    if (item.status === "completed" && (!item.response.trim() || item.qualityScore === null ||
        !item.evidence.trim() || !item.configuration.trim() || !item.observations.trim() || !item.executedAt)) {
      throw new Error("Para completar, registra respuesta, nota, justificación, configuración, fecha y referencia de evidencia.");
    }
    if (["blocked", "invalidated"].includes(item.status) && !item.observations.trim()) {
      throw new Error("Describe el motivo del bloqueo o la invalidación.");
    }
    const { modelId, testCaseId, promptVersion, status, response, latencyMs, qualityScore,
      observations, configuration, evidence, executedAt } = item;
    return { modelId, testCaseId, promptVersion, status, response, latencyMs, qualityScore,
      observations, configuration, evidence, executedAt };
  }

  function newMatrix(models) {
    return {
      calculationVersion: 1,
      updatedAt: null,
      weights: { ...matrix.scenarios.educativo },
      entries: models.map(({ id }) => ({
        id,
        scores: Object.fromEntries(matrix.criteria.map(([key]) => [key, null])),
        reasons: Object.fromEntries(matrix.criteria.map(([key]) => [key, ""])),
      })),
    };
  }

  function newState(cohort, models, protocol, evaluations) {
    return {
      version, protocol: { ...protocol }, cohort,
      evaluations: evaluations ?? models.flatMap(model => cohort.cases.map(testCase =>
        emptyEvaluation(model.id, testCase.id, protocol.version))),
      matrix: newMatrix(models),
    };
  }

  function readState(value, models, protocol) {
    if (!record(value) || value.version !== version || value.protocol?.version !== protocol.version ||
        value.protocol?.prompt !== protocol.prompt) {
      throw new Error("La versión del archivo o el prompt son incompatibles.");
    }
    const cohort = readCohort(value.cohort);
    const expected = newState(cohort, models, protocol);
    if (!Array.isArray(value.evaluations) || value.evaluations.length !== expected.evaluations.length ||
        !record(value.matrix) || value.matrix.calculationVersion !== 1 ||
        !(value.matrix.updatedAt === null || dateTime(value.matrix.updatedAt)) ||
        !record(value.matrix.weights) ||
        !Array.isArray(value.matrix.entries) || value.matrix.entries.length !== models.length) {
      throw new Error("El archivo debe incluir la matriz y los quince registros.");
    }
    expected.evaluations = expected.evaluations.map(({ modelId, testCaseId, promptVersion }) => {
      const matches = value.evaluations.filter(item => item?.modelId === modelId && item?.testCaseId === testCaseId);
      if (matches.length !== 1 || matches[0].promptVersion !== promptVersion) {
        throw new Error("Cada combinación de candidato, caso y prompt debe aparecer una vez.");
      }
      return validateEvaluation(matches[0]);
    });
    expected.matrix.updatedAt = value.matrix.updatedAt;
    for (const [key] of matrix.criteria) {
      const weight = value.matrix.weights[key];
      if (weight !== null && !matrix.validWeight(weight)) throw new Error("Peso fuera de rango.");
      expected.matrix.weights[key] = weight;
    }
    for (const entry of expected.matrix.entries) {
      const matches = value.matrix.entries.filter(item => item?.id === entry.id);
      if (matches.length !== 1) throw new Error("Identificador de candidato inválido o repetido.");
      for (const [key] of matrix.criteria) {
        const value = matches[0].scores?.[key];
        const reason = matches[0].reasons?.[key];
        if ((value !== null && !matrix.validScore(value)) || !text(reason, 4000)) {
          throw new Error("Calificación o justificación inválida.");
        }
        entry.scores[key] = value;
        entry.reasons[key] = reason;
      }
    }
    return expected;
  }

  function summarize(evaluations) {
    const completed = evaluations.filter(item => item.status === "completed");
    const scored = completed.filter(item => matrix.validScore(item.qualityScore));
    const times = completed.map(item => item.latencyMs).filter(Number.isFinite).sort((a, b) => a - b);
    const median = times.length === 5 ? times[2] : null;
    const mean = scored.length === 5 ? scored.reduce((sum, item) => sum + item.qualityScore, 0) / 5 : null;
    const latencyScore = median === null ? null : 5 - [2000, 5000, 10000, 20000].filter(limit => median > limit).length;
    return { total: completed.length, mean, median, qualityScore: mean === null ? null : Math.round(mean), latencyScore };
  }

  function verifiedSelection(state, outcome) {
    return outcome.valid && state.cohort.origin === "original" &&
      state.evaluations.every(item => item.status === "completed" && item.latencyMs !== null) &&
      outcome.rows.every(row => row.score !== null) &&
      state.matrix.entries.every(entry => {
        const aggregate = summarize(state.evaluations.filter(item => item.modelId === entry.id));
        return entry.scores.quality === aggregate.qualityScore && entry.scores.latency === aggregate.latencyScore &&
          matrix.criteria.every(([key]) => required(entry.reasons[key], 4000));
      });
  }

  function csvCell(value) {
    const raw = String(value ?? "");
    const literal = /^[\t\r\n]|^[\s\uFEFF]*[=+\-@＝＋－＠]/u.test(raw) ? "'" + raw : raw;
    return '"' + literal.replaceAll('"', '""') + '"';
  }

  const api = Object.freeze({ statusLabels, storageKey, readCohort, newState, readState,
    validateEvaluation, summarize, verifiedSelection, csvCell });
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.ModelLabEvaluation = api;
})(globalThis);
