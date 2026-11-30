(() => {
  const counterId = 114786151;
  if (!['skadon.ru', 'www.skadon.ru'].includes(location.hostname)) return;

  const choiceKey = 'skadon-analytics-choice';
  const disableKey = `disableYaCounter${counterId}`;
  const attributionKeys = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id', 'yclid', 'gclid', 'ysclid'];
  let active = false;
  let pageViewed = false;
  let settingsOpened = false;

  function savedChoice() {
    try { return localStorage.getItem(choiceKey); } catch { return null; }
  }

  function pageUrl() {
    const current = new URL(location.href);
    const page = new URL(current.href);
    page.search = '';
    page.hash = '';
    for (const key of attributionKeys) {
      const value = current.searchParams.get(key);
      if (value) page.searchParams.set(key, value);
    }
    return page.href;
  }

  function referrerUrl() {
    if (!document.referrer) return '';
    const url = new URL(document.referrer);
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.origin + url.pathname : '';
  }

  function applyChoice(choice) {
    window[disableKey] = choice !== 'allow';
    if (choice !== 'allow') {
      if (active) window.ym(counterId, 'destruct');
      active = false;
      return;
    }
    if (active) return;

    if (!window.ym) {
      window.ym = function () { (window.ym.a ||= []).push(arguments); };
      window.ym.l = Date.now();
      const tag = document.createElement('script');
      tag.async = true;
      tag.src = `https://mc.yandex.ru/metrika/tag.js?id=${counterId}`;
      document.head.append(tag);
    }
    window.ym(counterId, 'init', {
      defer: true,
      accurateTrackBounce: true,
      trackLinks: false,
      clickmap: false,
      webvisor: false,
      disableYtm: true,
    });
    if (!pageViewed) {
      window.ym(counterId, 'hit', pageUrl(), {referer: referrerUrl()});
      pageViewed = true;
    }
    active = true;
  }

  function goal(name) {
    if (!active) return;
    try { window.ym(counterId, 'reachGoal', name); } catch {}
  }

  window.siteAnalytics = {goal};
  document.addEventListener('click', event => {
    const link = event.target.closest?.('a[href]');
    if (link?.protocol === 'tel:') goal('phone_click');
    if (link?.protocol === 'mailto:') goal('email_click');
  });

  const panel = document.createElement('section');
  panel.id = 'analytics-settings';
  panel.className = 'analytics-panel';
  panel.setAttribute('aria-label', 'Настройки статистики');
  panel.innerHTML = `
    <p>Разрешить Яндекс Метрике использовать <a href="https://yandex.ru/support/metrica/ru/general/cookie-usage.html" target="_blank" rel="noopener noreferrer">cookie</a> для статистики посещений и источников переходов?</p>
    <div class="analytics-actions">
      <button class="btn btn-ghost btn-sm" type="button" data-choice="deny">Без статистики</button>
      <button class="btn btn-solid btn-sm" type="button" data-choice="allow">Разрешить</button>
    </div>`;

  const settings = document.createElement('button');
  settings.type = 'button';
  settings.className = 'analytics-settings-button';
  settings.textContent = 'Настройки статистики';
  settings.setAttribute('aria-controls', panel.id);

  function showSettings(open) {
    panel.hidden = !open;
    settings.setAttribute('aria-expanded', String(open));
  }

  settings.addEventListener('click', () => {
    settingsOpened = panel.hidden;
    showSettings(settingsOpened);
    if (settingsOpened) panel.querySelector('button').focus();
  });

  for (const button of panel.querySelectorAll('button')) {
    button.addEventListener('click', () => {
      const choice = button.dataset.choice;
      try { localStorage.setItem(choiceKey, choice); } catch {}
      applyChoice(choice);
      showSettings(false);
      if (settingsOpened) settings.focus();
      settingsOpened = false;
    });
  }

  window.addEventListener('storage', event => {
    if (event.key === choiceKey || event.key === null) {
      const choice = savedChoice();
      applyChoice(choice);
      if (choice && !settingsOpened) showSettings(false);
    }
  });

  const choice = savedChoice();
  showSettings(choice === null);
  applyChoice(choice);
  document.querySelector('footer .wrap').append(settings);
  document.body.append(panel);
})();
