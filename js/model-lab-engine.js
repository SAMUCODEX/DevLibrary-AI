(() => {
  const endpoint = '/api/lab';
  if (location.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)) return;

  const form = document.querySelector('#v3-lab-form');
  const caseSelect = document.querySelector('#v3-case');
  const modelSelect = document.querySelector('#v3-model');
  const consent = document.querySelector('#v3-consent');
  const consentLabel = document.querySelector('#v3-consent-label');
  const status = document.querySelector('#v3-status');
  const results = document.querySelector('#v3-results');
  const cancel = document.querySelector('#v3-cancel');
  const exportButton = document.querySelector('#v3-export');
  const run = form.querySelector('button[type="submit"]');
  const requestOptions = { credentials: 'omit', redirect: 'error', cache: 'no-store' };
  const records = [];
  let catalog;
  let active;
  const picker = document.querySelector('#v3-picker');
  const pickerModel = document.querySelector('#v3-picker-model');
  const providerLabels = {ollama: 'Ollama · local', gemini: 'Google Gemini', groq: 'Groq', openrouter: 'OpenRouter'};
  picker.addEventListener('keydown', event => {
    if (event.key === 'Escape' && picker.open) {
      event.preventDefault();
      picker.open = false;
      picker.querySelector('summary').focus();
    }
  });

  function element(tag, text, style) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (style) node.className = style;
    return node;
  }

  function selected() {
    return catalog?.models.find(model => model.id === modelSelect.value);
  }

  function updateSelection() {
    consent.checked = false;
    consentLabel.hidden = selected()?.local !== false;
    pickerModel.textContent = selected()?.model || 'Seleccionar modelo';
  }

  function renderResults() {
    results.replaceChildren();
    for (const record of records.filter(item => item.caseId === caseSelect.value).slice(-6).reverse()) {
      const card = element('article', '', 'lab-panel lab-stack');
      const metrics = record.metrics || {};
      const seconds = Number.isFinite(metrics.totalSeconds) ? metrics.totalSeconds.toFixed(2) + ' s' : 'Tiempo sin medir';
      const tokens = Number.isInteger(metrics.generatedTokens) ? String(metrics.generatedTokens) + ' tokens de salida' : 'Tokens sin medir';
      const terminal = record.truncated ? 'Truncada' : String(record.finishReason || record.error?.message || record.status);
      const channel = record.executionKind === 'simulated' ? 'Simulada' : 'Ejecución real';
      card.append(
        element('h3', record.model),
        element('p', channel + ' · ' + seconds + ' · ' + tokens + ' · ' + terminal, 'lab-meta'),
        element('pre', record.answer || 'Sin texto generado.', 'lab-response')
      );
      const label = element('label', 'Calidad (1–5)');
      const score = element('input');
      score.type = 'number';
      score.min = '1';
      score.max = '5';
      score.value = record.qualityScore ?? '';
      label.append(score);
      const notesLabel = element('label', 'Justificación según la rúbrica');
      const notes = element('textarea');
      notes.rows = 2;
      notes.maxLength = 1000;
      notes.value = record.qualityNotes || '';
      notesLabel.append(notes);
      const update = () => {
        const number = score.valueAsNumber;
        record.qualityScore = Number.isInteger(number) && number >= 1 && number <= 5 ? number : null;
        record.qualityNotes = notes.value.trim();
        record.reviewStatus = record.qualityScore && record.qualityNotes ? 'reviewed' : 'pending_review';
      };
      score.addEventListener('input', update);
      notes.addEventListener('input', update);
      if (record.status === 'complete' || record.truncated) card.append(label, notesLabel);
      results.append(card);
    }
  }

  async function load() {
    try {
      const response = await fetch(endpoint, { ...requestOptions, signal: AbortSignal.timeout(5000) });
      if (!response.ok) return;
      catalog = await response.json();
      for (const item of catalog.cases) caseSelect.add(new Option(item.title, item.id));
      for (const [provider, label] of Object.entries(providerLabels)) {
        const models = catalog.models.filter(model => model.provider === provider);
        if (!models.length) continue;
        const group = element('optgroup');
        group.label = label;
        for (const model of models) group.append(new Option(model.model, model.id));
        modelSelect.append(group);
      }
      if (!catalog.models.length) {
        status.textContent = 'El motor no tiene candidatos disponibles.';
        return;
      }
      updateSelection();
      form.hidden = false;
      status.textContent = 'Elige un caso y un candidato.';
    } catch {
      // The historical laboratory remains usable offline.
    }
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (active) return;
    const model = selected();
    const allowRemote = model?.local === false && consent.checked;
    if (model?.local === false && !allowRemote) {
      status.textContent = 'Confirma el permiso para ejecutar el caso con el proveedor externo.';
      consent.focus();
      return;
    }
    picker.open = false;
    const controller = new AbortController();
    active = controller;
    run.disabled = caseSelect.disabled = modelSelect.disabled = consent.disabled = true;
    consent.checked = false;
    cancel.hidden = false;
    status.textContent = 'Ejecutando diagnóstico…';
    try {
      const response = await fetch(endpoint + '/run', {
        ...requestOptions, method: 'POST', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ caseId: caseSelect.value, modelId: model.id, allowRemote }),
      });
      const record = await response.json();
      if (record.cohort === catalog.cohort) {
        records.push(record);
        if (records.length > 30) records.shift();
        renderResults();
        exportButton.disabled = false;
      }
      status.textContent = response.ok ? 'Corrida registrada. Revisa con la rúbrica antes de calificar.' :
        record.error?.message || 'No se completó el caso.';
    } catch {
      status.textContent = controller.signal.aborted ? 'Ejecución cancelada.' : 'El motor interrumpió la ejecución.';
    } finally {
      active = undefined;
      run.disabled = caseSelect.disabled = modelSelect.disabled = consent.disabled = false;
      cancel.hidden = true;
    }
  });
  cancel.addEventListener('click', () => active?.abort());
  modelSelect.addEventListener('change', updateSelection);
  caseSelect.addEventListener('change', renderResults);
  exportButton.addEventListener('click', () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify({
      version: 1, cohort: catalog.cohort, origin: catalog.origin, records,
    }, null, 2)], { type: 'application/json' }));
    const link = element('a');
    link.href = url;
    link.download = 'devlibrary-diagnosticos-v3.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  void load();
})();
