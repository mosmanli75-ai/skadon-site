(() => {
  const endpoint = '/api/project-file';
  const available = fetch(endpoint, {cache: 'no-store', signal: AbortSignal.timeout(5000)})
    .then(async response => response.ok && (await response.json()).applications === true)
    .catch(() => false);
  const goals = {lead: 'lead_submit', job: 'job_submit', calc: 'lead_submit', project: 'project_upload_ok'};

  function bind(form, prepare = () => ({})) {
    available.then(ready => {
      if (!ready) return;
      form.hidden = false;
      for (const fallback of document.querySelectorAll(`[data-lead-fallback="${form.dataset.siteLead}"]`)) {
        fallback.hidden = true;
      }
    });
    const status = form.querySelector('[role="status"]');
    const button = form.querySelector('button[type="submit"]');
    let pending;
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      status.textContent = 'Отправляем…';
      try {
        const kind = form.dataset.siteLead;
        const values = Object.fromEntries(new FormData(form));
        delete values.project_file;
        const details = prepare();
        const fields = JSON.stringify({...values, ...details.fields, kind});
        const metadata = new TextEncoder().encode(fields);
        const signature = fields + (details.signature || '');
        if (pending?.signature !== signature || pending.sourceFile !== details.file) {
          const blob = details.file || details.makeFile?.();
          pending = {
            signature,
            sourceFile: details.file,
            receipt: crypto.randomUUID().replaceAll('-', ''),
            body: new Blob(blob ? [metadata, blob] : [metadata]),
          };
        }
        const response = await fetch(endpoint, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/octet-stream',
            'X-Project-Extension': details.extension || 'none',
            'X-Project-Receipt': pending.receipt,
            'X-Project-Metadata-Length': String(metadata.length),
          },
          body: pending.body,
          signal: AbortSignal.timeout(65000),
        });
        if (response.status === 202 && (await response.json()).receipt === pending.receipt) {
          const number = pending.receipt.slice(0, 12);
          pending = undefined;
          form.reset();
          status.textContent = kind === 'job' ? `Отклик принят. Номер ${number}.` : `Заявка принята. Номер ${number}.`;
          window.siteAnalytics?.goal(goals[kind]);
        } else if (response.status === 400) {
          status.textContent = 'Проверьте имя, телефон, регион и отметку о согласии.';
        } else if (response.status === 413 || response.status === 415) {
          status.textContent = 'Проверьте формат и размер файла. Максимум 25 МБ.';
        } else if (response.status === 429) {
          status.textContent = 'Слишком много отправок. Подождите немного и повторите.';
        } else {
          throw new Error();
        }
      } catch (error) {
        status.textContent = error instanceof RangeError ? error.message :
          'Не удалось подтвердить отправку. Повторите попытку или напишите на info@skadon.ru.';
      } finally {
        button.disabled = false;
      }
    });
  }

  window.siteIntake = {available, bind};
  for (const form of document.querySelectorAll('[data-site-lead="lead"], [data-site-lead="job"]')) bind(form);
})();
