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

function photoUrl(card, position, preview = false) {
  const number = String(position + 1).padStart(2, '0');
  return `assets/objects/${card.dataset.project}/${number}${preview ? '-preview' : ''}.webp`;
}

let openCard;
let galleryPosition = 0;

function showPhoto(position) {
  const count = Number(openCard.dataset.photoCount);
  galleryPosition = (position + count) % count;
  const number = galleryPosition + 1;
  const coverDescription = galleryPosition === 0 && openCard.dataset.coverAlt;
  photo.alt = coverDescription || `${title.textContent} — фото ${number}`;
  photo.src = photoUrl(openCard, galleryPosition);
  counter.textContent = `${number} из ${count}`;
}

for (const card of projectCards) {
  card.addEventListener('click', event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || !gallery.showModal) return;
    event.preventDefault();
    openCard = card;
    title.textContent = card.querySelector('h3').textContent;
    previous.hidden = next.hidden = Number(card.dataset.photoCount) === 1;
    showPhoto(0);
    gallery.showModal();
  });
}

function stepBy(amount) {
  if (Number(openCard.dataset.photoCount) > 1) showPhoto(galleryPosition + amount);
}

previous.addEventListener('click', () => stepBy(-1));
next.addEventListener('click', () => stepBy(1));
close.addEventListener('click', () => gallery.close());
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
const coverObserver = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (entry.isIntersecting) visibleCovers.add(entry.target);
    else visibleCovers.delete(entry.target);
  }
}, {threshold: 0.2});

projectCards.filter(card => Number(card.dataset.slideCount) > 1).forEach((card, index) => {
  const cover = card.querySelector('.ph');
  const count = Number(card.dataset.slideCount);
  let position = 0;
  let current = cover.querySelector('img');
  let changing = false;
  let failures = 0;
  coverObserver.observe(cover);

  function canPlay() {
    return visibleCovers.has(cover) && !document.hidden && !gallery.open && !paused;
  }

  setInterval(async () => {
    if (changing || !canPlay() || failures >= count) return;
    changing = true;
    const nextPosition = (position + 1 + failures) % count;
    const incoming = new Image();
    incoming.alt = '';
    incoming.src = photoUrl(card, nextPosition, true);
    try {
      await incoming.decode();
      if (!canPlay()) return;
      cover.append(incoming);
      if (!reducedMotion.matches) {
        await incoming.animate([
          {transform: 'translateX(100%)'},
          {transform: 'translateX(0)'}
        ], {duration: 720, easing: 'ease-in-out'}).finished;
      }
      current.remove();
      current = incoming;
      position = nextPosition;
      failures = 0;
    } catch {
      incoming.remove();
      failures++;
    } finally {
      changing = false;
    }
  }, 5900 + (index % 5) * 530);
});
