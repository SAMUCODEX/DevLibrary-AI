(function (root) {
  "use strict";

  const criteria = Object.freeze([
    ["quality", "Calidad"], ["cost", "Costo"],
    ["privacy", "Privacidad"], ["latency", "Latencia"],
  ].map(Object.freeze));

  const scenarios = Object.freeze({
    educativo: Object.freeze({ quality: 40, cost: 30, privacy: 15, latency: 15 }),
    economico: Object.freeze({ quality: 25, cost: 50, privacy: 15, latency: 10 }),
    privacidad: Object.freeze({ quality: 30, cost: 15, privacy: 45, latency: 10 }),
    rendimiento: Object.freeze({ quality: 35, cost: 15, privacy: 15, latency: 35 }),
  });

  function validWeight(value) {
    return Number.isInteger(value) && value >= 0 && value <= 100;
  }

  function weightTotal(weights) {
    if (!weights || !criteria.every(([key]) => validWeight(weights[key]))) return null;
    return criteria.reduce((sum, [key]) => sum + weights[key], 0);
  }

  function validScore(value) {
    return Number.isInteger(value) && value >= 1 && value <= 5;
  }

  function calculate(weights, candidates) {
    const total = weightTotal(weights);
    if (total !== 100) return { valid: false, total, rows: [], leaders: [] };

    const rows = candidates.map(({ id, scores }) => {
      const contributions = Object.fromEntries(criteria.map(([key]) => [
        key, validScore(scores?.[key]) ? scores[key] * weights[key] : null,
      ]));
      const values = Object.values(contributions);
      return {
        id,
        contributions,
        score: values.includes(null) ? null : values.reduce((sum, value) => sum + value, 0),
      };
    }).sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
    const leaders = rows[0]?.score == null ? [] :
      rows.filter(row => row.score === rows[0].score).map(row => row.id);
    return { valid: true, total, rows, leaders };
  }

  const api = Object.freeze({ criteria, scenarios, validWeight, validScore, weightTotal, calculate });
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.ModelLabMatrix = api;
})(globalThis);
