const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => document.querySelectorAll(selector);
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
document.addEventListener('click', (event) => {
  if (event.target.closest('[data-reload-page]')) location.reload();
});
const bookingMatch = location.pathname.match(/^\/agendar\/([^/]+)\/?$/);
const bookingSlug = bookingMatch ? decodeURIComponent(bookingMatch[1]).toLowerCase() : '';
const blackBarberBrand = bookingSlug === 'blackbarber';
const mobileLayout = matchMedia('(max-width: 680px)');
const useMobileBooking = () => blackBarberBrand && mobileLayout.matches;
document.body.classList.toggle('blackbarber-booking', blackBarberBrand);
const bookingCover = $('#booking-cover');
bookingCover.classList.toggle('branded-cover', blackBarberBrand);
bookingCover.src = blackBarberBrand ? '/assets/blackbarber-cover.webp' : '/assets/barber-hero.webp';
const publicBase = () => `/public/barbearias/${encodeURIComponent(bookingSlug)}`;
const today = () => {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
};
const escapeHTML = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[char]));
const money = (value) => Number(value || 0).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });

let shop;
let service;
let availabilityRequest = 0;
let barber;
let slot;
let currentStep = 1;
const dateInput = $('#date');
dateInput.min = today();
dateInput.value = dateInput.min;

async function api(path, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch('/api' + path, { ...options, signal: controller.signal, headers: { 'Content-Type': 'application/json', ...(options.headers || {}) } });
    const contentType = response.headers.get('content-type') || '';
    const data = contentType.includes('application/json') ? await response.json() : null;
    if (!response.ok) {
      const message = typeof data?.detail === 'string' ? data.detail : 'Não foi possível concluir a operação. Confira os dados e tente novamente.';
      throw Object.assign(new Error(message), { status: response.status });
    }
    return data;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('A conexão demorou demais. Tente novamente.');
    if (error instanceof SyntaxError) throw new Error('A resposta do servidor não pôde ser lida.');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

function initials(name) {
  return String(name || 'CF').split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
}

function phone(value) {
  return value.replace(/\D/g, '').replace(/^(\d{2})(\d{5})(\d{0,4}).*/, (_, area, first, last) => `(${area}) ${first}${last ? '-' + last : ''}`).slice(0, 15);
}

function setStep(step) {
  currentStep = step;
  $$('.step').forEach((element) => element.classList.toggle('hidden', Number(element.dataset.step) !== step));
  $('#step-label').textContent = `Etapa ${step} de 3`;
  updateStepTitle();
  $('#progress-bar').style.width = `${step * 33.33}%`;
  $$('.progress-steps span').forEach((element, index) => {
    element.classList.toggle('active', index < step);
    if (index === step - 1) element.setAttribute('aria-current', 'step');
    else element.removeAttribute('aria-current');
  });
  $$('.step .error').forEach((element) => { element.textContent = ''; });
  $('#step-title').focus({ preventScroll: true });
  $('.booking-shell').scrollIntoView({ block: 'start' });
  if (step === 1 && barber) {
    const target = useMobileBooking() ? selectedDateButton : '.quick-date[aria-pressed="true"]';
    $('#date-block').scrollIntoView({ block: 'start' });
    ($(target) || $('#date')).focus({ preventScroll: true });
  }
}

function shopWhatsApp(message) {
  const number = String(shop?.telefone || '').replace(/\D/g, '');
  const destination = /^\d{10,11}$/.test(number) ? '55' + number : number;
  return /^55\d{10,11}$/.test(destination)
    ? 'https://wa.me/' + destination + '?text=' + encodeURIComponent(message)
    : '';
}

function shopLogoSource() {
  return blackBarberBrand ? '/assets/blackbarber-mark.webp' : shop.logo_url;
}

function setShopImage(image) {
  const source = shopLogoSource();
  if (!source) return;
  image.addEventListener('error', () => {
    image.src = '/assets/cortaflow-icon-default.png';
    image.alt = 'CortaFlow';
  }, { once: true });
  image.src = source;
  image.alt = `Logo da ${shop.nome}`;
}

function showShopMark(container) {
  const source = shopLogoSource();
  if (!source) return;
  const image = new Image();
  image.alt = `Logo da ${shop.nome}`;
  image.addEventListener('load', () => container.replaceChildren(image), { once: true });
  image.src = source;
}

function applyBookingAppearance() {
  const {system, apply} = BookingAppearance;
  const theme = shop.booking_theme || 'fluxo';
  const mode = shop.booking_mode || 'light';
  const toggle = $('#booking-mode');
  const key = 'cortaflow-booking-mode:' + bookingSlug;
  let override;
  try {
    const pref = JSON.parse(sessionStorage.getItem(key));
    if (pref?.theme === theme && pref?.mode === mode) override = pref.override;
  } catch (_) { /* Storage may be disabled in private windows. */ }
  function paint() {
    const {dark, brand} = apply(document.documentElement, theme, override || mode);
    document.querySelector('meta[name="theme-color"]').content = brand;
    toggle.title = dark ? 'Ativar modo claro' : 'Ativar modo escuro';
    toggle.setAttribute('aria-label', toggle.title);
    toggle.setAttribute('aria-pressed', String(dark));
    toggle.hidden = false;
  }
  toggle.onclick = () => {
    override = document.documentElement.dataset.appearance === 'dark' ? 'light' : 'dark';
    try { sessionStorage.setItem(key, JSON.stringify({theme, mode, override})); } catch (_) {}
    paint();
  };
  system.addEventListener('change', () => { if (!override && mode === 'auto') paint(); });
  paint();
}

async function init() {
  try {
    if (!bookingSlug) throw new Error('Barbearia não encontrada. Verifique se o link está correto.');
    [shop] = await Promise.all([api(publicBase()), loadServices(), loadBarbers()]);
    applyBookingAppearance();
    $('#shop-name').textContent = shop.nome;
    $('#shop-initials').textContent = initials(shop.nome);
    $('#shop-address').textContent = shop.endereco?.replace(/,?\s*\d{5}-?\d{3}$/, '') || 'Agendamento online';
    $$('.shop-brand-name').forEach((element) => { element.textContent = shop.nome; });
    $$('.shop-logo').forEach((image) => setShopImage(image));
    $('.booking-nav').hidden = !blackBarberBrand;
    if (shop.endereco) {
      $('#intro-address').textContent = shop.endereco;
      for (const map of $$('#shop-map, #mobile-map')) {
        map.href = mapsLink(shop.endereco);
        map.hidden = false;
      }
    }
    document.title = `Agende seu horário · ${shop.nome}`;
    updateStepTitle();
    $('#loading').classList.add('hidden');
    $('#flow').classList.remove('hidden');
  } catch (error) {
    $('#loading').classList.add('hidden');
    $('#fatal').classList.remove('hidden');
    $('#fatal-message').textContent = error.message;
  }
}

async function loadServices() {
  const list = await api(`${publicBase()}/servicos`);
  if (!list.length) throw new Error('Esta barbearia ainda não possui serviços disponíveis.');
  $('#services').innerHTML = list.map((item, index) => `<button class="service-option" type="button" role="radio" aria-checked="false" tabindex="${index === 0 ? 0 : -1}" aria-label="${escapeHTML(`${item.nome}, ${money(item.preco)}, ${item.duracao_minutos} minutos`)}" data-index="${index}"><span class="service-photo">${item.imagem_url ? `<img src="${escapeHTML(item.imagem_url)}" alt="" loading="lazy">` : '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6.5" cy="7" r="2.5"/><circle cx="6.5" cy="17" r="2.5"/><path d="m8.5 8.5 11 8M8.5 15.5l11-8"/></svg>'}</span><span class="service-copy"><span><b>${escapeHTML(item.nome)}</b><small>${escapeHTML(item.descricao || '')}</small></span><strong>${money(item.preco)}</strong><span class="duration">${item.duracao_minutos} minutos</span></span></button>`).join('');
  const options = [...$$('.service-option')];
  $('#services').onkeydown = (event) => {
    const directions = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };
    const direction = directions[event.key];
    const index = options.indexOf(event.target);
    if (!direction || index < 0) return;
    event.preventDefault();
    const next = options[(index + direction + options.length) % options.length];
    next.focus();
    next.click();
  };
  options.forEach((button) => {
    button.onclick = (event) => {
      service = list[Number(button.dataset.index)];
      $$('.service-option').forEach((element) => {
        const selected = element === button;
        element.classList.toggle('active', selected);
        element.setAttribute('aria-checked', String(selected));
        element.tabIndex = selected ? 0 : -1;
      });
      if ($('#barber-block').hidden) {
        $('#barber-block').hidden = false;
        if (event.detail) showSection('#barber-block', '.professional');
      }
      if (barber && blackBarberBrand) updateSelectionDetails();
      loadSlots();
    };
  });
}

async function loadBarbers() {
  const list = await api(`${publicBase()}/profissionais`);
  if (!list.length) throw new Error('Esta barbearia ainda não possui profissionais disponíveis.');
  $('#barbers').innerHTML = list.map((item, index) => `<button class="professional" type="button" aria-pressed="false" data-index="${index}"><span class="avatar">${item.foto_url ? `<img src="${escapeHTML(item.foto_url)}" alt="Foto de ${escapeHTML(item.nome)}" loading="lazy">` : escapeHTML(initials(item.nome))}</span><span><b>${escapeHTML(item.nome)}</b></span></button>`).join('');
  $$('.professional').forEach((button) => {
    button.onclick = () => {
      const item = list[Number(button.dataset.index)];
      barber = { id: item.id, name: item.nome, photo: item.foto_url || '' };
      $$('.professional').forEach((element) => {
        element.classList.toggle('active', element === button);
        element.setAttribute('aria-pressed', String(element === button));
      });
      if (blackBarberBrand) openMobileSchedule();
      if ($('#date-block').hidden) {
        $('#date-block').hidden = false;
        $('#time-block').hidden = false;
        $('#booking-actions').hidden = false;
        if (!useMobileBooking()) showSection('#date-block', '.quick-date[aria-pressed="true"]');
      }
      if (useMobileBooking()) showSection('#date-block', selectedDateButton);
      loadSlots();
    };
  });
}

function updateStepTitle() {
  const mobileTitle = document.body.dataset.mobileStage === 'schedule' ? 'Data e horário' : 'Serviço e profissional';
  $('#step-title').textContent = [useMobileBooking() ? mobileTitle : 'Escolha seu horário', 'Seus dados', 'Revise e confirme'][currentStep - 1];
}

function openMobileSchedule() {
  document.body.dataset.mobileStage = 'schedule';
  updateSelectionDetails();
  updateStepTitle();
}

function updateSelectionDetails() {
  $('#mobile-selection-details').textContent = `${service.nome} com ${barber.name} · ${service.duracao_minutos} min · ${money(service.preco)}`;
}

function updateRecap() {
  const recap = $('#booking-recap');
  recap.hidden = !service;
  if (!service) return;
  const rows = [['Serviço', service.nome], ['Duração', `${service.duracao_minutos} min`]];
  if (barber) rows.push(['Profissional', barber.name]);
  if (slot) {
    const when = `${formatDate(dateInput.value)} às ${slot}`;
    rows.push(['Horário', when]);
    $('#details-summary').textContent = `${service.nome} com ${barber.name} · ${when} · ${money(service.preco)}`;
  }
  rows.push(['Total', money(service.preco)]);
  recap.innerHTML = rows.map(([label, value]) =>
    `<div><dt>${label}</dt><dd>${escapeHTML(value)}</dd></div>`
  ).join('');
}

$('#change-booking-selection').onclick = () => {
  document.body.dataset.mobileStage = 'choices';
  updateStepTitle();
  showSection('#service-block', '.service-option[aria-checked="true"]');
};
mobileLayout.addEventListener('change', updateStepTitle);

const turns = [
  { label: 'Manhã', until: 12 },
  { label: 'Tarde', until: 18 },
  { label: 'Noite', until: 24 }
];

function renderSlots(hours) {
  if (!hours.length) {
    $('#slots').innerHTML = '<p class="helper">Nenhum horário livre neste dia.</p><button class="back" type="button">Consultar o dia seguinte →</button>';
    $('#slots button').onclick = () => {
      dateInput.stepUp();
      dateInput.dispatchEvent(new Event('change'));
      $('#time-block h3').focus({ preventScroll: true });
    };
    return;
  }
  const hourButton = (hour) => `<button class="slot" type="button" aria-pressed="false" data-hour="${escapeHTML(hour)}">${escapeHTML(hour)}</button>`;
  if (!blackBarberBrand) {
    $('#slots').innerHTML = hours.map(hourButton).join('');
    return;
  }
  const groups = turns.map(() => []);
  for (const hour of hours) {
    const turn = turns.findIndex(({ until }) => Number(hour.split(':')[0]) < until);
    if (turn >= 0) groups[turn].push(hour);
  }
  const first = groups.findIndex((group) => group.length);
  $('#slot-periods').innerHTML = turns.map(({ label }, index) => `<button type="button" data-turn="${index}" aria-controls="slot-group-${index}" aria-pressed="${index === first}" ${groups[index].length ? '' : 'disabled'}>${label}</button>`).join('');
  $('#slot-periods').hidden = false;
  $('#slots').innerHTML = groups.map((group, index) => `<div class="slot-group${index === first ? ' is-shown' : ''}" id="slot-group-${index}">${group.map(hourButton).join('')}</div>`).join('');
}

$('#slot-periods').onclick = (event) => {
  const chosen = event.target.closest('[data-turn]');
  if (!chosen || chosen.disabled) return;
  $$('#slot-periods button').forEach((button) => button.setAttribute('aria-pressed', String(button === chosen)));
  $$('.slot-group').forEach((group) => group.classList.toggle('is-shown', group.id === chosen.getAttribute('aria-controls')));
};

async function loadSlots() {
  const requestId = ++availabilityRequest;
  slot = null;
  updateRecap();
  $('#to-details').disabled = true;
  $('#booking-selection').hidden = true;
  $('#booking-actions').classList.remove('has-selection');
  $('#slot-count').textContent = '';
  $('#slot-periods').hidden = true;
  $('#selected-slot-date').textContent = dateInput.value ? formatDate(dateInput.value) : '';
  if (!service || !barber || !dateInput.value) {
    $('#slots').removeAttribute('aria-busy');
    $('#slots').innerHTML = '<p class="helper">Escolha um serviço, um profissional e uma data.</p>';
    return;
  }
  $('#slots').setAttribute('aria-busy', 'true');
  $('#slots').innerHTML = '<span class="spinner"></span>';
  try {
    const result = await api(`${publicBase()}/horarios?data=${dateInput.value}&barbeiro_id=${barber.id}&servico_id=${service.id}`);
    if (requestId !== availabilityRequest) return;
    const total = result.horarios.length;
    $('#slot-count').textContent = total ? `${total} ${total === 1 ? 'opção' : 'opções'}` : '';
    renderSlots(result.horarios);
    $$('.slot').forEach((button) => {
      button.onclick = () => {
        slot = button.dataset.hour;
        updateRecap();
        $$('.slot').forEach((element) => {
          element.classList.toggle('active', element === button);
          element.setAttribute('aria-pressed', String(element === button));
        });
        $('#to-details').disabled = false;
        $('#booking-selection').textContent = `${service.nome} · ${formatDate(dateInput.value)} às ${slot} · ${money(service.preco)}`;
        $('#booking-selection').hidden = false;
        const actions = $('#booking-actions');
        actions.classList.add('has-selection');
        if (useMobileBooking()) {
          const overlap = button.getBoundingClientRect().bottom - actions.getBoundingClientRect().top;
          if (overlap >= 0) window.scrollBy({ top: overlap + 8, behavior: 'instant' });
        } else if (actions.getBoundingClientRect().bottom > window.innerHeight) {
          actions.scrollIntoView({ block: 'nearest', behavior: 'instant' });
        }
      };
    });
  } catch (error) {
    if (requestId !== availabilityRequest) return;
    $('#slots').innerHTML = `<p class="helper">${escapeHTML(error.message)}</p><button class="back" type="button">Recarregar horários</button>`;
    $('#slots button').onclick = loadSlots;
  } finally {
    if (requestId === availabilityRequest) $('#slots').setAttribute('aria-busy', 'false');
  }
}

function showError(message, field) {
  $('.step:not(.hidden) .error').textContent = message;
  if (field) $(field).focus();
}
function formatDate(value) { return new Date(value + 'T12:00:00').toLocaleDateString('pt-BR', { weekday: 'long', day: '2-digit', month: 'long' }); }

function showSection(section, target) {
  const element = $(section);
  if (!mobileLayout.matches && element.getBoundingClientRect().bottom <= window.innerHeight) return;
  element.scrollIntoView({ block: mobileLayout.matches ? 'start' : 'nearest', behavior: 'instant' });
  $(target)?.focus({ preventScroll: true });
}

function mapsLink(address) {
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${shop.nome} ${address}`)}`;
}

const weekday = new Intl.DateTimeFormat('pt-BR', { weekday: 'short' });
const month = new Intl.DateTimeFormat('pt-BR', { month: 'short' });
const shortDate = (date) => [date.getFullYear(), date.getMonth() + 1, date.getDate()]
  .map((part) => String(part).padStart(2, '0')).join('-');

function renderQuickDates() {
  const todayDate = new Date(dateInput.min + 'T12:00:00');
  const selectedDate = new Date(dateInput.value + 'T12:00:00');
  const first = selectedDate - todayDate >= 7 * 86400000 ? selectedDate : todayDate;
  const selected = dateInput.value;
  const range = Array.from({ length: 7 }, (_, offset) => {
    const day = new Date(first);
    day.setDate(first.getDate() + offset);
    return day;
  });
  $('#quick-dates').innerHTML = range.map((day, index) => {
    const value = shortDate(day);
    const isToday = value === dateInput.min;
    return `<button class="quick-date" type="button" data-date="${value}" aria-label="${isToday ? 'Hoje, ' : ''}${formatDate(value)}" aria-pressed="${value === selected}"><span>${isToday ? 'Hoje' : weekday.format(day).replace('.', '')}</span><b>${day.getDate()}</b><small>${month.format(day).replace('.', '')}</small></button>`;
  }).join('');
}

const firstOfMonth = (value) => new Date(value.getFullYear(), value.getMonth(), 1, 12);
const currentMonth = firstOfMonth(new Date(dateInput.min + 'T12:00:00'));
const monthTitle = new Intl.DateTimeFormat('pt-BR', { month: 'long', year: 'numeric' });
const fullDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'full' });
let shownMonth = currentMonth;
const selectedDateButton = '#calendar-days [aria-pressed="true"]';

function renderCalendar() {
  const year = shownMonth.getFullYear();
  const number = shownMonth.getMonth();
  const offset = (shownMonth.getDay() + 6) % 7;
  const days = new Date(year, number + 1, 0, 12).getDate();
  const blanks = '<span class="calendar-spacer" aria-hidden="true"></span>';
  $('#calendar-month').textContent = monthTitle.format(shownMonth);
  document.body.classList.toggle('browsing-month', !dateInput.value.startsWith(shortDate(shownMonth).slice(0, 7)));
  $('#previous-month').disabled = shownMonth <= currentMonth;
  $('#calendar-days').innerHTML = blanks.repeat(offset) + Array.from({ length: days }, (_, index) => {
    const day = new Date(year, number, index + 1, 12);
    const value = shortDate(day);
    const isToday = value === dateInput.min;
    const disabled = value < dateInput.min;
    return `<button class="calendar-day" type="button" data-date="${value}" aria-label="${fullDate.format(day)}" ${isToday ? 'aria-current="date"' : ''} aria-pressed="${value === dateInput.value}" ${disabled ? 'disabled' : ''}>${index + 1}</button>`;
  }).join('') + blanks.repeat((7 - (offset + days) % 7) % 7);
}

function changeMonth(offset) {
  shownMonth = new Date(shownMonth.getFullYear(), shownMonth.getMonth() + offset, 1, 12);
  renderCalendar();
  if ($('#previous-month').disabled && document.activeElement === $('#previous-month')) {
    ($(selectedDateButton) || $('#calendar-days button:not(:disabled)'))?.focus();
  }
}

function pickDate(event) {
  const button = event.target.closest('[data-date]');
  if (!button || button.disabled || button.dataset.date === dateInput.value) return;
  dateInput.value = button.dataset.date;
  dateInput.dispatchEvent(new Event('change'));
  event.currentTarget.querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
}

$('#quick-dates').onclick = pickDate;
$('#calendar-days').onclick = pickDate;
$('#previous-month').onclick = () => changeMonth(-1);
$('#next-month').onclick = () => changeMonth(1);
dateInput.onchange = () => {
  if (!dateInput.value || !dateInput.validity.valid) dateInput.value = dateInput.min;
  $('.step:not(.hidden) .error').textContent = '';
  renderQuickDates();
  if (blackBarberBrand) {
    shownMonth = firstOfMonth(new Date(dateInput.value + 'T12:00:00'));
    renderCalendar();
  }
  loadSlots();
};
renderQuickDates();
if (blackBarberBrand) renderCalendar();
$('#to-details').onclick = () => setStep(2);
$$('[data-back]').forEach((button) => { button.onclick = () => setStep(Number(button.dataset.back)); });
$('#phone').oninput = (event) => { event.target.value = phone(event.target.value); };

$('#to-review').onclick = () => {
  if ($('#name').value.trim().length < 2) return showError('Informe seu nome completo.', '#name');
  if ($('#phone').value.replace(/\D/g, '').length < 10) return showError('Informe um WhatsApp válido.', '#phone');
  if (!$('#client-email').checkValidity()) return showError('Informe um e-mail válido.', '#client-email');
  const icons = {
    person: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3.2"/><path d="M5 20c.7-3.5 3.1-5.4 7-5.4s6.3 1.9 7 5.4"/></svg>',
    calendar: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="15" rx="1"/><path d="M8 3v4M16 3v4M4 9h16M8 13h3M8 16h5"/></svg>',
    scissors: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6.5" cy="7" r="2.5"/><circle cx="6.5" cy="17" r="2.5"/><path d="m8.5 8.5 11 8M8.5 15.5l11-8"/></svg>',
    mail: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="1"/><path d="m4 7 8 6 8-6"/></svg>'
  };
  const barberVisual = barber.photo
    ? `<span class="review-avatar"><img src="${escapeHTML(barber.photo)}" alt="Foto de ${escapeHTML(barber.name)}"></span>`
    : `<span class="review-icon">${icons.person}</span>`;
  $('#review').innerHTML = `
    <div class="review-brand">
      <span class="review-logo"><span aria-hidden="true">${escapeHTML(initials(shop.nome))}</span></span>
      <span class="review-brand-copy"><small>Seu atendimento em</small><b>${escapeHTML(shop.nome)}</b></span>

    </div>
    <div class="review-details">
      <div class="review-item review-date"><span class="review-icon">${icons.calendar}</span><span><small>Data e horário</small><b>${formatDate(dateInput.value)}</b><strong>${escapeHTML(slot)}</strong></span></div>
      <div class="review-item review-professional">${barberVisual}<span><small>Profissional</small><b>${escapeHTML(barber.name)}</b></span></div>
      <div class="review-item"><span class="review-icon">${icons.scissors}</span><span><small>Serviço escolhido</small><b>${escapeHTML(service.nome)}</b><em>${service.duracao_minutos} min · ${money(service.preco)}</em></span></div>
      <div class="review-item review-email"><span class="review-icon">${icons.mail}</span><span><small>Seus dados</small><b>${escapeHTML($('#name').value.trim())}</b><em>${escapeHTML($('#phone').value)}<br>${escapeHTML($('#client-email').value.trim())}</em></span></div>
    </div>`;
  showShopMark($('#review .review-logo'));
  setStep(3);
};

$('#confirm').onclick = async () => {
  const button = $('#confirm');
  if (button.disabled || !service || !barber || !slot) return;
  button.disabled = true;
  const backButtons = $$('.review-actions button');
  backButtons.forEach((back) => { back.disabled = true; });
  showError('');
  button.textContent = 'Confirmando...';
  try {
    const appointment = await api(`${publicBase()}/agendamentos`, { method: 'POST', body: JSON.stringify({ barbeiro_id: barber.id, servico_id: service.id, cliente_nome: $('#name').value.trim(), cliente_telefone: $('#phone').value, cliente_email: $('#client-email').value.trim(), data_hora: `${dateInput.value}T${slot}:00`, servico: service.nome, preco: Number(service.preco), duracao_minutos: service.duracao_minutos, observacoes: $('#observations').value.trim(), whatsapp_autorizado: $('#whatsapp-opt-in').checked }) });
    const reference = String(appointment.id).padStart(4, '0');
    const address = String(shop.endereco || '').trim();
    const mapsUrl = address ? mapsLink(address) : '';
    const mapsAnchor = mapsUrl
      ? `<a class="summary-maps" href="${escapeHTML(mapsUrl)}" target="_blank" rel="noopener">Ver no Maps <span aria-hidden="true">↗</span></a>`
      : '';
    $('#summary').innerHTML = `<div class="summary-highlight"><small>DATA E HORÁRIO</small><strong>${formatDate(dateInput.value)}</strong><b>${escapeHTML(slot)}</b></div><div class="summary-grid"><div><small>Serviço</small><b>${escapeHTML(service.nome)}</b></div><div><small>Profissional</small><b>${escapeHTML(barber.name)}</b></div><div><small>Duração</small><b>${service.duracao_minutos} minutos</b></div><div><small>Valor</small><b>${money(service.preco)}</b></div></div><div class="summary-location"><span class="summary-shop-logo"><span aria-hidden="true">${escapeHTML(initials(shop.nome))}</span></span><p><small>LOCAL DO ATENDIMENTO</small><b>${escapeHTML(shop.nome)}</b><em>${escapeHTML(address || 'Endereço informado pela barbearia')}</em>${mapsAnchor}</p></div><div class="summary-code"><span>NÚMERO DA RESERVA</span><b>#${escapeHTML(reference)}</b></div>`;
    showShopMark($('#summary .summary-shop-logo'));
    const whatsapp = $('#whatsapp');
    const contact = shopWhatsApp(`Olá! Minha reserva #${reference} está confirmada para ${formatDate(dateInput.value)} às ${slot}.`);
    if (contact) whatsapp.href = contact;
    whatsapp.classList.toggle('hidden', !contact);
    $$('body > header, body > main, body > nav, body > footer').forEach((element) => { element.inert = true; });
    document.body.classList.add('booking-confirmed');
    $('#success').classList.remove('hidden');
    $('#success-title').focus({ preventScroll: true });
  } catch (error) {
    if (error.status === 409) {
      setStep(1);
      loadSlots();
      if (useMobileBooking()) {
        showSection('#date-block', selectedDateButton);
      } else {
        $('#time-block').scrollIntoView({ block: 'start' });
        $('#date').focus({ preventScroll: true });
      }
    }
    showError(error.message);
  } finally {
    button.disabled = false;
    backButtons.forEach((back) => { back.disabled = false; });
    button.innerHTML = '<span>Confirmar meu agendamento</span><b>✓</b>';
  }
};

function openReservations() {
  const contact = shopWhatsApp('Olá! Gostaria de consultar uma reserva.');
  const link = $('#lookup-whatsapp');
  if (contact) link.href = contact;
  link.hidden = !contact;
  $('#lookup-unavailable').hidden = Boolean(contact);
  $('#lookup').showModal();
}

$('#find').onclick = openReservations;
$('#nav-reservations').onclick = openReservations;
$('#nav-book').onclick = () => {
  const target = currentStep === 1 && useMobileBooking() && document.body.dataset.mobileStage === 'schedule'
    ? '#date-block'
    : '.booking-shell';
  $(target).scrollIntoView({ block: 'start' });
  if (target === '#date-block') $(selectedDateButton)?.focus({ preventScroll: true });
  else $('#step-title').focus({ preventScroll: true });
};

init();
