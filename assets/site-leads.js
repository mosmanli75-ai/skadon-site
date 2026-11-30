const siteLeadForms = document.querySelectorAll('[data-site-lead]');
fetch('/api/health', {cache: 'no-store', signal: AbortSignal.timeout(5000)})
  .then(response => response.ok ? response.json() : null)
  .then(health => {
    if (health?.forms !== true) return;
    for (const form of siteLeadForms) form.hidden = false;
    for (const fallback of document.querySelectorAll('[data-lead-fallback]')) fallback.hidden = true;
  })
  .catch(() => {});

for (const form of siteLeadForms) {
  const status = form.querySelector('[role="status"]');
  const submit = form.querySelector('button[type="submit"]');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    status.textContent = 'Отправляем заявку…';
    try {
      const response = await fetch('/api/lead', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          ...Object.fromEntries(new FormData(form)),
          kind: form.dataset.siteLead,
          page: location.pathname,
        }),
        signal: AbortSignal.timeout(15000),
      });
      if (response.status === 400) {
        status.textContent = 'Проверьте имя и номер телефона.';
      } else if (response.status === 202 && (await response.json()).ok) {
        form.reset();
        status.textContent = 'Заявка получена.';
        window.siteAnalytics?.goal(form.dataset.siteLead === 'job' ? 'job_submit' : 'lead_submit');
      } else {
        throw new Error('The site did not accept the lead');
      }
    } catch {
      status.textContent = 'Не удалось подтвердить отправку. Повторите попытку или напишите на info@skadon.ru.';
    } finally {
      submit.disabled = false;
    }
  });
}
