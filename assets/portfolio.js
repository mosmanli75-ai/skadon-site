const projectCards = [...document.querySelectorAll('[data-photo-count]')];
const gallery = document.querySelector('.project-gallery');
const photo = gallery.querySelector('.project-gallery-photo');
const title = gallery.querySelector('.project-gallery-title');
const counter = gallery.querySelector('.project-gallery-counter');
const previous = gallery.querySelector('[data-step="-1"]');
const next = gallery.querySelector('[data-step="1"]');
const close = gallery.querySelector('.project-gallery-close');
const slideshow = document.querySelector('.portfolio-playback');
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');

function renderLabel() {
  const label = document.createElement('span');
  label.className = 'render-label';
  label.textContent = 'Визуализация проекта';
  label.hidden = true;
  return label;
}

const galleryLabel = renderLabel();
photo.parentElement.append(galleryLabel);

const photoOrders = new Map(projectCards.map(card => [card, card.dataset.photoOrder?.split(' ')]));

function frameAt(card, position) {
  return photoOrders.get(card)?.[position] ?? String(position + 1);
}

function isRender(card, position) {
  return card.dataset.renderFrames?.split(' ').includes(frameAt(card, position)) ?? false;
}

function photoUrl(card, position, preview = false) {
  const number = frameAt(card, position).padStart(2, '0');
  return `assets/objects/${card.dataset.project}/${number}${preview ? '-preview' : ''}.webp`;
}

let openCard;
let galleryPosition = 0;
const coverPositions = new WeakMap();
const swipeClicks = new WeakSet();

function showPhoto(position, direction = 0) {
  const count = Number(openCard.dataset.photoCount);
  galleryPosition = (position + count) % count;
  const number = galleryPosition + 1;
  const coverDescription = galleryPosition === 0 && openCard.dataset.coverAlt;
  const rendering = isRender(openCard, galleryPosition);
  galleryLabel.hidden = !rendering;
  photo.alt = rendering ? `${title.textContent} — визуализация проекта` : coverDescription || `${title.textContent} — фото ${number}`;
  photo.src = photoUrl(openCard, galleryPosition);
  counter.textContent = `${number} из ${count}`;
  if (direction && !reducedMotion.matches) {
    const source = photo.src;
    photo.decode().then(() => {
      if (!gallery.open || photo.src !== source) return;
      photo.getAnimations().forEach(animation => animation.cancel());
      photo.animate([
        {opacity: 0.35, transform: `translateX(${direction * 9}px)`},
        {opacity: 1, transform: 'translateX(0)'}
      ], {duration: 350, easing: 'ease-out'});
    }).catch(() => {});
  }
}

for (const card of projectCards) {
  card.setAttribute('aria-haspopup', 'dialog');
  card.addEventListener('pointerdown', () => swipeClicks.delete(card));
  card.addEventListener('click', event => {
    if (event.detail && swipeClicks.has(card)) {
      swipeClicks.delete(card);
      event.preventDefault();
      return;
    }
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || !gallery.showModal) return;
    event.preventDefault();
    openCard = card;
    title.textContent = card.querySelector('h3').textContent;
    previous.hidden = next.hidden = Number(card.dataset.photoCount) === 1;
    showPhoto(coverPositions.get(card) ?? 0);
    gallery.showModal();
  });
}

function stepBy(amount) {
  if (Number(openCard.dataset.photoCount) > 1) showPhoto(galleryPosition + amount, amount);
}

function trackSwipe(element, onDrag, onEnd) {
  let gesture;
  element.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    gesture = {id: event.pointerId, x: event.clientX, y: event.clientY, time: performance.now()};
  });
  element.addEventListener('pointermove', event => {
    if (gesture?.id !== event.pointerId) return;
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    if (!gesture.dragging) {
      if (Math.abs(dy) > 9 && Math.abs(dy) > Math.abs(dx)) {
        gesture = undefined;
        return;
      }
      if (Math.abs(dx) < 9 || Math.abs(dx) <= Math.abs(dy) * 1.15) return;
      gesture.dragging = true;
      element.setPointerCapture(event.pointerId);
    }
    onDrag(dx);
  });
  function finish(event) {
    if (gesture?.id !== event.pointerId) return;
    const {dragging, x, time} = gesture;
    gesture = undefined;
    if (!dragging) return;
    const dx = event.clientX - x;
    const threshold = performance.now() - time < 300 ? 32 : 48;
    const step = event.type === 'pointerup' && Math.abs(dx) >= threshold ? -Math.sign(dx) : 0;
    onEnd(step);
  }
  element.addEventListener('pointerup', finish);
  element.addEventListener('pointercancel', finish);
  element.addEventListener('pointerleave', event => {
    if (gesture?.id === event.pointerId && !gesture.dragging) gesture = undefined;
  });
}

previous.addEventListener('click', () => stepBy(-1));
next.addEventListener('click', () => stepBy(1));
close.addEventListener('click', () => gallery.close());
trackSwipe(photo.parentElement, () => {}, step => {
  if (step) stepBy(step);
});
gallery.addEventListener('click', event => {
  if (event.target === gallery) gallery.close();
});
gallery.addEventListener('keydown', event => {
  const amount = {ArrowLeft: -1, ArrowRight: 1}[event.key];
  if (!amount) return;
  event.preventDefault();
  stepBy(amount);
});
gallery.addEventListener('close', () => {
  photo.removeAttribute('src');
  openCard.focus({preventScroll: true});
});

let paused = reducedMotion.matches;
function updatePlayback() {
  slideshow.textContent = paused ? 'Включить смену фото' : 'Приостановить смену фото';
}

slideshow.hidden = false;
updatePlayback();
slideshow.addEventListener('click', () => {
  paused = !paused;
  updatePlayback();
});
reducedMotion.addEventListener('change', event => {
  paused = event.matches;
  updatePlayback();
});

const visibleCovers = new Set();
let nextAutomaticTransition = 0;
const coverObserver = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (entry.isIntersecting) visibleCovers.add(entry.target);
    else visibleCovers.delete(entry.target);
  }
}, {threshold: 0.2});

projectCards.filter(card => Number(card.dataset.slideCount) > 1).forEach(card => {
  const cover = card.querySelector('.ph');
  const count = Number(card.dataset.slideCount);
  const label = card.dataset.renderFrames ? renderLabel() : null;
  if (label) {
    label.hidden = !isRender(card, 0);
    cover.append(label);
  }
  const progress = document.createElement('span');
  progress.className = 'cover-progress';
  progress.setAttribute('aria-hidden', 'true');
  const dots = Array.from({length: count}, () => document.createElement('i'));
  progress.append(...dots);
  cover.append(progress);
  dots[0].classList.add('active');
  cover.classList.add('is-carousel');
  card.setAttribute('aria-keyshortcuts', 'ArrowLeft ArrowRight');
  card.addEventListener('dragstart', event => {
    if (cover.contains(event.target) || event.target === card) event.preventDefault();
  });

  let position = 0;
  let current = cover.querySelector('img');
  let changing = false;
  let failures = 0;
  let dragOffset = 0;
  let manualUntil = 0;
  let pendingStep = 0;
  coverObserver.observe(cover);

  function canPlay() {
    return visibleCovers.has(cover) && !document.hidden && !gallery.open && !paused && performance.now() >= manualUntil;
  }

  function resetDrag() {
    if (!dragOffset) return;
    const transform = current.style.transform;
    current.style.transform = '';
    dragOffset = 0;
    if (!reducedMotion.matches) {
      current.animate([{transform}, {transform: 'none'}], {
        duration: 270, easing: 'cubic-bezier(.22,.68,.25,1)'
      });
    }
  }

  async function moveCover(step, automatic = false) {
    if (changing) {
      if (!automatic) pendingStep = step;
      return;
    }
    changing = true;
    const nextPosition = (position + step + count) % count;
    const incoming = new Image();
    incoming.alt = '';
    incoming.src = photoUrl(card, nextPosition, true);
    try {
      await incoming.decode();
      if (automatic) {
        const now = performance.now();
        if (!canPlay() || now < nextAutomaticTransition) return;
        nextAutomaticTransition = now + 1450;
      }
      cover.insertBefore(incoming, progress);
      if (label) label.hidden = !(isRender(card, position) || isRender(card, nextPosition));
      if (!reducedMotion.matches && incoming.animate) {
        const direction = Math.sign(step);
        await incoming.animate([
          {opacity: 0, transform: `translateX(${direction * 3.5}%) scale(1.08)`},
          {opacity: 1, transform: 'none'}
        ], {duration: 880, easing: 'cubic-bezier(.24,.62,.25,1)'}).finished;
      }
      current.remove();
      current = incoming;
      dots[position].classList.remove('active');
      position = nextPosition;
      dots[position].classList.add('active');
      coverPositions.set(card, position);
      failures = 0;
    } catch {
      incoming.remove();
      failures++;
    } finally {
      if (label) label.hidden = !isRender(card, position);
      changing = false;
      if (pendingStep) {
        const step = pendingStep;
        pendingStep = 0;
        moveCover(step);
      }
    }
  }

  trackSwipe(cover, distance => {
    manualUntil = performance.now() + 12000;
    swipeClicks.add(card);
    if (changing || reducedMotion.matches) return;
    dragOffset = Math.max(-4, Math.min(4, distance / cover.clientWidth * 15));
    current.style.transform = `translateX(${dragOffset}%) scale(${1 + Math.abs(dragOffset) * 0.025})`;
  }, step => {
    resetDrag();
    if (step) moveCover(step);
  });
  card.addEventListener('keydown', event => {
    const step = {ArrowLeft: -1, ArrowRight: 1}[event.key];
    if (!step) return;
    event.preventDefault();
    manualUntil = performance.now() + 12000;
    moveCover(step);
  });
  function scheduleAutomatic(delay) {
    setTimeout(() => {
      if (!changing && canPlay() && failures < count) {
        const wait = nextAutomaticTransition - performance.now();
        if (wait > 0) {
          scheduleAutomatic(wait + 140 + Math.random() * 320);
          return;
        }
        moveCover(1 + failures, true);
      }
      scheduleAutomatic(5700 + Math.random() * 3400);
    }, delay);
  }

  scheduleAutomatic(3800 + Math.random() * 4400);
});
