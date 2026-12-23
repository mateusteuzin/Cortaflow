const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => document.querySelectorAll(selector);
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
const money = (value) => Number(value || 0).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
const localDate = () => {
  const now = new Date();
  const offset = now.getTimezoneOffset() * 60000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
};
const escapeHTML = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[char]));
const statusLabel = { agendado: 'Agendado', confirmado: 'Confirmado', em_andamento: 'Em andamento', concluido: 'Concluído', realizado: 'Concluído', cancelado: 'Cancelado', nao_compareceu: 'Não compareceu' };
const paymentMethods = { pix: 'Pix', dinheiro: 'Dinheiro', cartao: 'Cartão', sem_registro: 'Sem registro' };
const recordedPaymentMethods = ['pix', 'dinheiro', 'cartao'];
const shopTimeZone = 'America/Fortaleza';

let token = localStorage.getItem('token');
// Only remember a fixed action in this tab. Stripe sessions are created after owner authentication.
const cardIntentKey = 'cf-trial-card-until';
if (new URLSearchParams(location.search).get('acao') === 'cadastrar-cartao') {
  sessionStorage.setItem(cardIntentKey, String(Date.now() + 15 * 60 * 1000));
  history.replaceState({}, '', '/painel');
}
const wantsTrialCard = () => Number(sessionStorage.getItem(cardIntentKey)) > Date.now();
let barbers = [];
let products = [];
let services = [];
let shopProfile = null;
let businessHours = [];
let subscription = null;
let trialTimer;
let trialCheck = 0;
let customerClients = [];
let financeExpenses = [];
let sessionContext = null;
let toastTimer;
let agendaMode = 'day';
const agendaDesktop = window.matchMedia('(min-width: 1024px)');
let agendaWeekRequest = 0;
let agendaWeekDays = [];
let agendaWeekAppointments = [];
let appointmentCache = new Map();
let cashAppointments = new Map();
let cashRequest = 0;
function setTheme(theme) {
  const dark = theme === 'dark';
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  localStorage.setItem('cortaflow-theme', dark ? 'dark' : 'light');
  const button = $('#theme-toggle');
  if (!button) return;
  button.setAttribute('aria-pressed', String(dark));
  button.setAttribute('aria-label', dark ? 'Ativar modo claro' : 'Ativar modo escuro');
  button.querySelector('b').textContent = dark ? 'Claro' : 'Escuro';
}

function bindTheme() {
  const saved = localStorage.getItem('cortaflow-theme');
  const preferred = window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  setTheme(saved || preferred);
  $('#theme-toggle').onclick = () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
}

async function api(path, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch('/api' + path, {
      ...options,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(options.headers || {}) }
    });
    const contentType = response.headers.get('content-type') || '';
    const data = contentType.includes('application/json') ? await response.json() : null;
    if (response.status === 401 && path !== '/auth/login') {
      logout({ revoke: false });
      throw new Error('Sessão expirada. Entre novamente.');
    }
    if (!response.ok) {
      const detail = Array.isArray(data?.detail)
        ? String(data.detail[0]?.msg || '').replace(/^Value error,\s*/i, '')
        : data?.detail;
      throw Object.assign(new Error(detail || 'Não foi possível concluir a operação.'), { status: response.status });
    }
    if (data?.two_factor_required) return window.CFAccess.verify(data.challenge, api);
    return data;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('A conexão demorou demais. Tente novamente.');
    if (error instanceof SyntaxError) throw new Error('A resposta do servidor não pôde ser lida.');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

async function uploadImage(file) {
  if (!(file instanceof File) || !file.size) return '';
  const body = new FormData();
  body.append('arquivo', file);
  const response = await fetch('/api/uploads/imagem', {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body
  });
  const data = await response.json().catch(() => null);
  if (response.status === 401) logout();
  if (!response.ok) throw new Error(data?.detail || 'Não foi possível enviar a imagem.');
  return data.url;
}

function imageUploadField(name, current = '', label = 'Foto') {
  const preview = current ? `<img src="${escapeHTML(current)}" alt="Prévia da imagem">` : '<span>Escolher imagem</span>';
  return `<div class="upload-field">
    <span class="upload-label">${escapeHTML(label)}</span>
    <label class="upload-picker">
      <span class="upload-preview">${preview}</span>
      <span class="upload-copy"><b>Carregar da galeria</b><small>JPG, PNG ou WebP · máximo 5 MB</small></span>
      <input name="${name}_arquivo" type="file" accept="image/jpeg,image/png,image/webp">
    </label>
    <input name="${name}" type="hidden" value="${escapeHTML(current)}">
  </div>`;
}

function bindImagePreview() {
  const input = $('#modal-fields input[type="file"]');
  if (!input) return;
  input.onchange = () => {
    const file = input.files?.[0];
    if (!file) return;
    const preview = input.closest('.upload-picker').querySelector('.upload-preview');
    preview.innerHTML = `<img src="${URL.createObjectURL(file)}" alt="Prévia da imagem selecionada">`;
  };
}

function toast(message) {
  const element = $('#toast');
  element.textContent = message;
  element.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove('show'), 2800);
}

async function logout({ revoke = true } = {}) {
  const accessToken = token;
  localStorage.removeItem('token');
  localStorage.removeItem('name');
  token = null;
  if (revoke && accessToken) {
    try {
      await fetch('/api/auth/logout', {
        method: 'POST',
        headers: { Authorization: `Bearer ${accessToken}` },
        keepalive: true
      });
    } catch (_) {
      // A sessão local ainda é encerrada se a rede estiver indisponível.
    }
  }
  location.replace((wantsTrialCard() || window.CFInstall?.standalone()) ? '/?access=login' : '/');
}

function createAppearanceEditor() {
  const { palettes, apply, custom, system } = BookingAppearance;
  const field = $('#theme-fields');
  const save = $('#save-appearance');
  const undo = $('#undo-appearance');
  const picker = $('#custom-color');
  const message = $('#theme-message');
  let saved, theme, mode, saving = false;
  $('#palettes').innerHTML = Object.entries(palettes).map(([key, [name, base, accent]]) =>
    `<button type="button" data-palette="${key}"><i style="--base:${base};--tone:${accent}"></i>${name}</button>`
  ).join('');

  function paint() {
    if (!saved) return;
    apply($('#theme-sample'), theme, mode);
    $$('[data-palette]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.palette === theme)));
    $$('#aparencia [data-mode]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === mode)));
    picker.value = custom(theme) ? theme : palettes[theme][1];
    $('#color-value').textContent = picker.value.toUpperCase();
    $('#mode-help').textContent = mode === 'auto'
      ? 'A página acompanha o modo claro ou escuro do aparelho do cliente.'
      : 'O cliente pode alternar o modo no próprio aparelho.';
    const changed = theme !== saved.theme || mode !== saved.mode;
    save.disabled = undo.disabled = saving || !changed;
    message.textContent = changed ? 'Alterações ainda não salvas.' : '';
  }
  function reset() {
    ({ theme, mode } = saved);
    paint();
  }
  field.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || !saved) return;
    if (button.dataset.palette) theme = button.dataset.palette;
    if (button.dataset.mode) mode = button.dataset.mode;
    paint();
  });
  picker.oninput = () => { theme = picker.value; paint(); };
  undo.onclick = reset;
  system.addEventListener('change', () => { if (mode === 'auto') paint(); });
  save.onclick = async () => {
    if (!saved || saving) return;
    saving = field.disabled = save.disabled = undo.disabled = true;
    message.textContent = 'Salvando…';
    try {
      const result = await api('/barbearia/aparencia', { method: 'PUT', body: JSON.stringify({
        booking_theme: theme, booking_mode: mode
      }) });
      saved = {theme: result.booking_theme, mode: result.booking_mode};
      if (shopProfile) Object.assign(shopProfile, result);
      reset();
      message.textContent = 'Tema salvo. O novo visual já está disponível no link de agendamento.';
    } catch (error) {
      message.textContent = error.message || 'Não foi possível salvar o tema.';
      save.disabled = undo.disabled = false;
    } finally {
      saving = field.disabled = false;
    }
  };
  return async function openAppearance() {
    if (sessionContext?.perfil === 'barbeiro') return;
    if (!shopProfile) {
      message.textContent = 'Carregando…';
      try { await loadProfile(); }
      catch (error) { message.textContent = error.message; return; }
    }
    setShopLogo($('#sample-logo'), shopProfile);
    $('#sample-shop').textContent = shopProfile.nome;
    $('#theme-public-link').href = $('#public-booking-link').href;
    if (saved) return;
    saved = {theme: shopProfile.booking_theme || 'fluxo', mode: shopProfile.booking_mode || 'light'};
    field.disabled = false;
    reset();
  };
}

const openAppearance = createAppearanceEditor();

function show(view) {
  $$('.view').forEach((element) => element.classList.toggle('hidden', element.id !== view));
  $$('nav button[data-view]').forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  const label = { dashboard: 'Resumo do dia', agenda: 'Agenda', clientes: 'Clientes', barbeiros: 'Barbeiros', servicos: 'Serviços', produtos: 'Produtos', caixa: 'Caixa', financeiro: 'Financeiro', relatorios: sessionContext?.perfil === 'barbeiro' ? 'Meus insights' : 'Insights', assinatura: 'Minha assinatura', aparencia: 'Tema da agenda', conta: 'Minha conta' }[view] || 'Painel';
  $('#title').textContent = label;
  closeSidebar();
  const loaders = { dashboard: loadDashboard, agenda: loadAppointments, clientes: loadClients, servicos: loadServices, produtos: loadProducts, caixa: loadCash, financeiro: loadFinance, relatorios: loadReports, assinatura: loadSubscription, aparencia: openAppearance, conta: loadProfile };
  window.scrollTo({top: 0, behavior: 'instant'});
  if (loaders[view]) loaders[view]().catch((error) => toast(error.message));
}

function closeSidebar() {
  $('.sidebar').classList.remove('open');
  $('#overlay').classList.remove('open');
  $('#menu').setAttribute('aria-expanded', 'false');
  document.body.classList.remove('sidebar-open');
}

function openSidebar() {
  $('.sidebar').classList.add('open');
  $('#overlay').classList.add('open');
  $('#menu').setAttribute('aria-expanded', 'true');
  document.body.classList.add('sidebar-open');
}

function bindAuth() {
  const confirmation = new URLSearchParams(location.search).get('email_confirmado');
  if (confirmation) {
    const notice = $('#verification-notice');
    notice.classList.remove('hidden');
    notice.textContent = confirmation === 'sucesso'
      ? 'E-mail confirmado! Agora você já pode entrar no painel.'
      : 'Este link é inválido ou expirou. Informe seu e-mail e solicite um novo link.';
    if (confirmation !== 'sucesso') $('#resend-verification').classList.remove('hidden');
    history.replaceState({}, '', '/');
  }
  $('#toggle-password').onclick = () => {
    const password = $('#password');
    const showing = password.type === 'text';
    password.type = showing ? 'password' : 'text';
    $('#toggle-password').textContent = showing ? 'Mostrar' : 'Ocultar';
    $('#toggle-password').setAttribute('aria-label', showing ? 'Mostrar senha' : 'Ocultar senha');
  };
  $('#forgot-password').onclick = () => toast('A recuperação por e-mail será ativada com o Resend.');
  $('#show-register').onclick = (event) => { event.preventDefault(); location.href = '/#planos'; };
  $('#show-login').onclick = (event) => { event.preventDefault(); $('#register-form').classList.add('hidden'); $('#login-form').classList.remove('hidden'); };
  $$('[data-google-login]').forEach((button) => {
    button.onclick = () => toast(button.dataset.googleMode === 'register'
      ? 'Cadastro com Google será conectado em breve.'
      : 'Login com Google será conectado em breve.');
  });
  $('#logout').onclick = logout;
  $('#login-form').onsubmit = async (event) => {
    event.preventDefault();
    const button = event.target.querySelector('button[type="submit"]');
    button.disabled = true;
    $('#login-error').textContent = '';
    try {
      const result = await api('/auth/login', { method: 'POST', body: JSON.stringify({ email: $('#email').value.trim(), senha: $('#password').value }) });
      token = result.access_token;
      localStorage.setItem('token', token);
      localStorage.setItem('name', result.nome || 'gestor');
      await start();
    } catch (error) {
      $('#login-error').textContent = error.message;
      if (/Confirme seu e-mail/i.test(error.message)) $('#resend-verification').classList.remove('hidden');
    } finally {
      button.disabled = false;
    }
  };
  $('#register-form').onsubmit = async (event) => {
    event.preventDefault();
    if (!event.target.checkValidity()) {
      event.target.reportValidity();
      return;
    }
    const button = event.target.querySelector('button[type="submit"]');
    const data = Object.fromEntries(new FormData(event.target));
    button.disabled = true;
    try {
      const result = await api('/auth/register', { method: 'POST', body: JSON.stringify(data) });
      event.target.reset();
      $('#register-notice').textContent = result.message;
      $('#register-notice').classList.remove('hidden');
      $('#login-form').classList.remove('hidden');
      $('#register-form').classList.add('hidden');
      $('#email').value = data.email;
      $('#verification-notice').textContent = result.message;
      $('#verification-notice').classList.remove('hidden');
      $('#resend-verification').classList.remove('hidden');
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  };
  $('#resend-verification').onclick = async () => {
    const email = $('#email').value.trim();
    if (!email) { $('#login-error').textContent = 'Informe seu Gmail acima para reenviar o link.'; return; }
    const button = $('#resend-verification');
    button.disabled = true;
    try {
      const result = await api('/auth/reenviar-confirmacao', { method: 'POST', body: JSON.stringify({ email }) });
      $('#verification-notice').textContent = result.message;
      $('#verification-notice').classList.remove('hidden');
    } catch (error) { $('#login-error').textContent = error.message; }
    finally { button.disabled = false; }
  };
}

function bindNavigation() {
  $$('nav button[data-view]').forEach((button) => { button.onclick = () => show(button.dataset.view); });
  $$('[data-go]').forEach((button) => { button.onclick = () => show(button.dataset.go); });
  $('#cash-refresh').onclick = () => loadCash();
  $('#cash-filter-date').onchange = () => loadCash();
  $('#cash-today').onclick = () => {
    $('#cash-filter-date').value = '';
    loadCash();
  };
  $('#cash-outstanding-count').onclick = (event) => {
    event.preventDefault();
    $('#cash-pending-title').focus();
  };
  $('#menu').onclick = () => $('.sidebar').classList.contains('open') ? closeSidebar() : openSidebar();
  $('#menu-close').onclick = closeSidebar;
  $('#overlay').onclick = closeSidebar;
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closeSidebar(); });
  const refreshWeek = () => loadAppointments().catch((error) => toast(error.message));
  const moveWeek = (offset) => {
    const date = $('#agenda-date');
    date.value = isoDate(addDays(new Date((date.value || localDate()) + 'T12:00:00'), offset));
    refreshWeek();
  };
  $('#agenda-date').onchange = () => { agendaMode = 'day'; refreshWeek(); };
  $('#agenda-retry').onclick = refreshWeek;
  $('#agenda-calendar').onclick = event => {
    const button = event.target.closest('[data-day]');
    if (button) selectAgendaDay(button.dataset.day);
  };
  $('#agenda-one').onclick = () => { agendaMode = 'day'; renderAgendaCalendar(); };
  $('#agenda-all').onclick = () => { agendaMode = 'week'; renderAgendaCalendar(); };
  $('#agenda-columns').onclick = () => { agendaMode = 'columns'; renderAgendaCalendar(); };
  agendaDesktop.addEventListener('change', () => {
    if (!agendaDesktop.matches && agendaMode === 'columns') {
      agendaMode = 'week';
      renderAgendaCalendar();
    }
  });
  $('#agenda-jump').onclick = () => {
    const target = $('#agenda-week .op-day:not([hidden]) .is-next');
    if (!target) return;
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'center', inline:'nearest'});
  };
  bindAgendaSwipe(refreshWeek);
  window.setInterval(highlightNextAppointment, 15000);
  document.addEventListener('visibilitychange', highlightNextAppointment);
  const searchWeek = () => {
    if (agendaMode !== 'columns') agendaMode = $('#agenda-search').value.trim() || $('#agenda-status').value ? 'week' : 'day';
    renderAgendaCalendar();
  };
  $('#agenda-search').oninput = searchWeek;
  $('#agenda-status').onchange = searchWeek;
  $('#agenda-clear-search').onclick = () => {
    $('#agenda-search').value = '';
    $('#agenda-status').value = '';
    searchWeek();
    $('#agenda-search').focus();
  };
  $('#agenda-professional-filter').onclick = (event) => {
    const button = event.target.closest('[data-agenda-professional]');
    if (!button) return;
    $('#agenda-barber').value = button.dataset.agendaProfessional;
    localStorage.setItem('agendaProfessional', button.dataset.agendaProfessional);
    $('#agenda-professional-filter').querySelectorAll('button[data-agenda-professional]').forEach((item) => {
      item.setAttribute('aria-pressed', String(item === button));
    });
    renderAgendaCalendar();
  };
  $('#agenda-prev').onclick = () => moveWeek(-7);
  $('#agenda-next').onclick = () => moveWeek(7);
  $('#agenda-today').onclick = () => { agendaMode = 'day'; $('#agenda-date').value = shopDateTime().slice(0,10); refreshWeek(); };
  $('#account-logo-file').onchange = (event) => {
    const file = event.target.files?.[0];
    if (file) $('#account-logo-preview').src = URL.createObjectURL(file);
  };
  $$('.lunch-open').forEach(button => button.onclick = () => openLunch(
    button.closest('#agenda') ? $('#agenda-barber').value : ''
  ));
  $('#account-form').onsubmit = saveProfile;
  $('#barber-account-form').onsubmit = saveBarberSelf;
  $('#barber-account-photo-file').onchange = (event) => {
    const file = event.target.files?.[0];
    if (file) $('#barber-account-photo-preview').src = URL.createObjectURL(file);
  };
  $('#copy-booking-link').onclick = copyBookingLink;
  $('#manage-subscription').onclick = (event) => openBillingPortal(event.currentTarget);
  $('#trial-add-card').onclick = (event) => openBillingPortal(event.currentTarget);
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) {
      $('#manage-subscription').disabled = $('#trial-add-card').disabled = false;
      refreshTrialReminder(subscription);
    }
  });
  $('#cancel-subscription').onclick = cancelSubscription;
  $('#finance-export-xlsx').onclick = () => downloadFinancial('xlsx').catch((error) => toast(error.message));
  $('#finance-export-pdf').onclick = () => downloadFinancial('pdf').catch((error) => toast(error.message));
  $$('[data-subscription-plan]').forEach((button) => {
    button.onclick = () => chooseSubscription(button.dataset.subscriptionPlan, button);
  });
  document.addEventListener('click', (event) => {
    const actionButton = event.target.closest('[data-action]');
    if (!actionButton) return;
    const action = actionButton.dataset.action;
    const id = Number(actionButton.dataset.id);
    if (action === 'add-barber') openBarber();
    if (action === 'add-service') openService();
    if (action === 'add-product') openProduct();
    if (action === 'add-expense') openExpense();
    if (action === 'past-cut') {
      openAppointment(null, { date: actionButton.dataset.date || $('#agenda-date').value, completed: true });
    }
    if (action === 'add-appointment') {
      const client = customerClients.find((item) => Number(item.id) === Number(actionButton.dataset.clientId));
      openAppointment(null, client ? {
        cliente_nome: client.nome || '',
        cliente_telefone: client.telefone || '',
        cliente_email: client.email || ''
      } : { date: actionButton.dataset.date });
    }
    if (action === 'add-customer') openCustomer();
    if (action === 'edit-appointment') openAppointment(id);
    if (action === 'appointment-payment') openPayment(id, Boolean(actionButton.closest('#caixa')));
    const appointmentHandlers = {
      confirm: confirmAppointment, complete: concludeAppointment, 'no-show': markNoShow,
      cancel: cancelAppointment, 'remove-appointment': removeAppointment
    };
    if (Object.hasOwn(appointmentHandlers, action)) runAppointmentAction(id, appointmentHandlers[action]);
    if (action === 'remove-client') removeClient(id);
    if (action === 'edit-barber') openBarber(id);
    if (action === 'remove-barber') removeBarber(id);
    if (action === 'edit-service') openService(id);
    if (action === 'remove-service') removeService(id);
    if (action === 'edit-product') openProduct(id);
    if (action === 'remove-product') removeProduct(id);
    if (action === 'edit-expense') openExpense(id);
    if (action === 'remove-expense') removeExpense(id);
  });
}

function bindPricing() {
  $$('[data-plan]').forEach((button) => {
    button.onclick = async () => {
      button.disabled = true;
      const original = button.textContent;
      button.textContent = 'Abrindo checkout...';
      try {
        const result = await fetch('/api/billing/checkout', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ plan: button.dataset.plan })
        });
        const data = await result.json().catch(() => null);
        if (!result.ok) throw new Error(data?.detail || 'Não foi possível abrir o checkout.');
        window.location.href = data.url;
      } catch (error) {
        alert(error.message);
        button.disabled = false;
        button.textContent = original;
      }
    };
  });
}

async function start() {
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  const ownerName = (localStorage.getItem('name') || 'gestor').split(' ')[0];
  $('#owner-name').textContent = ownerName;
  const avatar = $('#topbar-avatar');
  if (avatar) avatar.textContent = ownerName.slice(0, 1).toUpperCase();
  $('#today').textContent = new Date().toLocaleDateString('pt-BR', { weekday: 'long', day: '2-digit', month: 'long' });
  $('#agenda-date').value = shopDateTime().slice(0,10);
  try {
    sessionContext = await api('/painel/contexto');
    window.CFAccess.bind(sessionContext, api, value => {
      token = value;
      localStorage.setItem('token', value);
    });
    const fromTrialEmail = wantsTrialCard();
    sessionStorage.removeItem(cardIntentKey);
    localStorage.setItem('name', sessionContext.nome || 'gestor');
    const currentName = sessionContext.nome?.trim().split(/\s+/)[0] || ownerName;
    $('#owner-name').textContent = currentName;
    if (avatar) avatar.textContent = currentName.slice(0, 1).toUpperCase();
    applyAccessMode();
    if (sessionContext.perfil === 'barbeiro') {
      const profile = await loadBarberSelf();
      barbers = [profile];
      services = await api('/servicos');
      $('#agenda-barber').innerHTML = `<option value="${profile.id}">${escapeHTML(profile.nome)}</option>`;
      $('#agenda-barber').value = String(profile.id);
      await loadDashboard();
      window.ClipUI?.enable();
      return;
    }
    const confirmedCheckout = await confirmCheckout();
    if (confirmedCheckout === 'pending') {
      document.body.classList.add('subscription-locked');
      show('assinatura');
      return;
    }
    subscription = confirmedCheckout ? await api('/billing/subscription') : sessionContext.assinatura;
    if (fromTrialEmail && sessionContext.perfil === 'administrador' && subscription.active &&
        subscription.managed_by_stripe && subscription.status === 'trialing' &&
        !subscription.cancel_at_period_end && Date.parse(subscription.current_period_end) > Date.now()) {
      if (await openBillingPortal($('#trial-add-card'))) return;
    }
    applyPlanAccess(subscription);
    if (!subscription.active) {
      document.body.classList.add('subscription-locked');
      show('assinatura');
      return;
    }
    document.body.classList.remove('subscription-locked');
    await Promise.all([loadDashboard(), loadBarbers(), loadServices(), loadProfile()]);
    window.ClipUI?.enable();
    if (location.hash === '#agenda') show('agenda');
  } catch (error) {
    if (/Sessão expirada|Autenticação|Token inválido/i.test(error.message)) {
      logout();
      return;
    }
    toast(error.message);
  } finally {
    if (sessionContext && token) {
      void refreshPushStatus().catch(() => {
        setPushButton('Indisponível agora', 'Não foi possível consultar as notificações neste momento.', { disabled: true });
      });
    }
  }
}

async function confirmCheckout() {
  const params = new URLSearchParams(location.search);
  const checkout = params.get('checkout');
  const sessionId = params.get('session_id');
  if (checkout === 'sucesso' && sessionId) {
    try {
      await api('/billing/confirm', {
        method: 'POST',
        body: JSON.stringify({ session_id: sessionId })
      });
    } catch (error) {
      if (error.status !== 409) throw error;
      return 'pending';
    }
    localStorage.removeItem('selectedPlan');
    toast('Assinatura confirmada. Seu painel está liberado.');
  } else if (checkout === 'cancelado') {
    toast('Checkout cancelado. Nenhuma cobrança foi feita.');
  }
  if (checkout) history.replaceState({}, '', '/painel');
  return checkout === 'sucesso' && Boolean(sessionId);
}

function subscriptionState(data) {
  const ended = !data.active && ['canceled', 'incomplete_expired'].includes(data.status);
  const trial = data.active && data.status === 'trialing';
  const ending = data.active && data.cancel_at_period_end;
  const pending = !data.active && data.managed_by_stripe && !ended;
  let label = 'PRÓXIMA RENOVAÇÃO';
  let badge = 'ASSINATURA ATIVA';
  let note = data.current_period_end ? 'Renovação automática mensal' :
    (data.managed_by_stripe ? 'Aguardando a data do próximo ciclo.' : 'Plano administrativo sem cobrança');
  if (!data.active) {
    badge = ended ? 'ASSINATURA ENCERRADA' : pending ? 'VERIFIQUE SUA COBRANÇA' : 'SEM ASSINATURA';
    label = 'RENOVAÇÃO';
    note = ended ? 'Escolha o plano mensal para voltar. A reativação não inclui outro teste grátis.' :
      pending ? 'Confira o pagamento da assinatura existente na Stripe.' : 'Escolha um plano para começar.';
  } else if (ending) {
    badge = 'CANCELAMENTO AGENDADO';
    label = 'ACESSO ATÉ';
    note = 'A assinatura não será renovada depois desta data.';
  } else if (trial) {
    badge = 'TESTE GRÁTIS';
    label = 'FIM DO TESTE';
    note = 'Sem uma forma de pagamento, o teste termina nesta data e o acesso é encerrado.';
  }
  return { badge, label, note, ended, trial, ending, pending };
}

async function loadSubscription() {
  const loading = $('#subscription-loading');
  loading.classList.remove('hidden');
  $('#subscription-content').classList.add('hidden');
  const params = new URLSearchParams(location.search);
  if (params.get('checkout') === 'sucesso' && params.has('session_id')) {
    loading.textContent = 'Aguardando a confirmação da Stripe. Não faça outro pagamento. ';
    const retry = document.createElement('button');
    retry.className = 'button button-outline';
    retry.textContent = 'Verificar novamente';
    retry.onclick = () => location.reload();
    loading.append(retry);
    return;
  }
  subscription = await api('/billing/subscription');
  applyPlanAccess(subscription);
  renderAccountSubscription(subscription);
  const names = { essencial: 'Essencial', profissional: 'Profissional', premium: 'Premium' };
  const descriptions = {
    essencial: 'Agenda e gestão essenciais para um profissional.',
    profissional: 'Operação completa para equipes com até dois profissionais.',
    premium: 'Equipe ilimitada e visão avançada do negócio.'
  };
  const active = subscription.active;
  $('#subscription-plan-name').textContent = names[subscription.plan] || (active ? 'Acesso atual' : 'Sem assinatura');
  $('#subscription-description').textContent = descriptions[subscription.plan] || (active
    ? 'Sua conta existente continua com acesso liberado.'
    : 'Escolha um plano abaixo para liberar todos os recursos do painel.');
  const state = subscriptionState(subscription);
  const badge = $('#subscription-status-badge');
  badge.textContent = state.badge;
  badge.classList.toggle('inactive', !active || subscription.cancel_at_period_end);
  $('#subscription-renewal-label').textContent = state.label;
  $('#subscription-renewal-date').textContent = active && subscription.current_period_end
    ? new Date(subscription.current_period_end).toLocaleDateString('pt-BR') : '—';
  $('#subscription-renewal-note').textContent = state.note;
  $('#manage-subscription').textContent = state.trial && !state.ending
    ? 'Gerenciar forma de pagamento' : 'Gerenciar cobrança na Stripe';
  $('#manage-subscription').classList.toggle('hidden', !subscription.managed_by_stripe);
  const cancelButton = $('#cancel-subscription');
  cancelButton.classList.toggle('hidden', subscription.cancel_at_period_end || !active);
  cancelButton.textContent = subscription.managed_by_stripe ? 'Cancelar assinatura' : 'Cancelar plano Premium';
  $$('[data-subscription-card]').forEach((card) => {
    const current = active && card.dataset.subscriptionCard === subscription.plan;
    card.classList.toggle('current', current);
    const button = card.querySelector('[data-subscription-plan]');
    button.disabled = current || state.pending;
    button.textContent = current ? 'Plano atual' : state.ended ? 'Reativar na Stripe' :
      state.pending ? 'Pagamento pendente' : subscription.managed_by_stripe ? 'Alterar plano' : 'Escolher plano';
  });
  $('#subscription-loading').classList.add('hidden');
  $('#subscription-content').classList.remove('hidden');
}

function subscriptionDate(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString('pt-BR', { day: '2-digit', month: 'long', year: 'numeric' });
}

function renderAccountSubscription(data) {
  const state = subscriptionState(data || {});
  const names = { essencial: 'Plano Essencial', profissional: 'Plano Profissional', premium: 'Plano Premium' };
  const planName = names[data?.plan] || data?.plan_name || (data?.active ? 'Acesso ativo sem plano vinculado' : 'Sem assinatura ativa');
  const renewal = subscriptionDate(data?.current_period_end);
  const started = subscriptionDate(data?.started_at);
  const badge = $('#account-subscription-badge');
  $('#account-subscription-title').textContent = planName;
  $('#account-subscription-description').textContent = data?.plan
    ? `Sua assinatura ${names[data.plan] || data.plan_name || data.plan} está vinculada a esta conta.`
    : (data?.active
      ? `Seu acesso está liberado${started ? ` desde ${started}` : ''}, mas o plano de cobrança ainda não foi vinculado.`
      : 'Escolha um plano para ativar todos os recursos do CortaFlow.');
  badge.textContent = state.badge;
  badge.classList.toggle('inactive', !data?.active || Boolean(data?.cancel_at_period_end));
  $('#account-subscription-date-label').textContent = state.label;
  $('#account-subscription-date').textContent = data?.active && renewal ? renewal : '—';
  $('#account-subscription-note').textContent = state.note;
}

async function chooseSubscription(plan, button) {
  const state = subscriptionState(subscription);
  if (state.pending) return;
  if (subscription.managed_by_stripe && !state.ended) {
    const original = button.textContent;
    button.disabled = true;
    button.textContent = 'Alterando plano...';
    try {
      await api('/billing/change-plan', { method: 'POST', body: JSON.stringify({ plan }) });
      toast('Plano alterado com sucesso.');
      await loadSubscription();
    } catch (error) {
      button.disabled = false;
      button.textContent = original;
      toast(error.message);
    }
    return;
  }
  const original = button.textContent;
  button.disabled = true;
  button.textContent = 'Abrindo checkout...';
  try {
    localStorage.setItem('selectedPlan', plan);
    const result = await api('/billing/checkout', {
      method: 'POST',
      body: JSON.stringify(state.ended ? { plan, reactivate: true } : { plan })
    });
    location.href = result.url;
  } catch (error) {
    button.disabled = false;
    button.textContent = original;
    toast(error.message);
  }
}

async function refreshTrialReminder(data) {
  const notice = $('#trial-reminder');
  const check = ++trialCheck;
  clearTimeout(trialTimer);
  notice.classList.add('hidden');
  if (!token || sessionContext?.perfil !== 'administrador' || !data?.active ||
      data.status !== 'trialing' || !data.managed_by_stripe || data.cancel_at_period_end) return;
  const day = 86400000;
  const end = Date.parse(data.current_period_end);
  const remaining = end - Date.now();
  if (!(remaining > 0)) return;
  if (remaining > 3 * day) {
    trialTimer = setTimeout(() => refreshTrialReminder(data), Math.min(remaining - 3 * day, day));
    return;
  }
  let confirmed = false;
  try {
    const result = await api('/billing/trial-reminder', { cache: 'no-store' });
    if (!result.show) return;
    confirmed = true;
  } catch (error) {
    // A slow or unavailable Stripe lookup must not block the dashboard.
    if (error.status && error.status < 500) return;
  }
  if (check !== trialCheck || !token) return;
  const deadline = new Date(end).toLocaleString('pt-BR', {
    timeZone: shopTimeZone, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'
  });
  function updateCountdown() {
    const left = end - Date.now();
    if (left <= 0) {
      notice.classList.add('hidden');
      return;
    }
    const unit = left <= day ? 3600000 : day;
    const count = Math.ceil(left / unit);
    const label = unit === day ? 'dias' : count === 1 ? 'hora' : 'horas';
    const duration = left < 3600000 ? 'menos de 1 hora' : `${count} ${label}`;
    $('#trial-title').textContent = `Teste grátis termina em ${duration}`;
    $('#trial-detail').textContent = confirmed
      ? `Cadastre o cartão na Stripe até ${deadline} para continuar. A cobrança mensal começa após o teste.`
      : `O teste termina em ${deadline}. Se ainda não cadastrou um cartão, adicione um na Stripe para continuar.`;
    notice.classList.remove('hidden');
    trialTimer = setTimeout(updateCountdown, left - (count - 1) * unit + 1);
  }
  updateCountdown();
}

function applyPlanAccess(data) {
  void refreshTrialReminder(data);
  const features = new Set(data?.features || []);
  const reportsNav = document.querySelector('[data-view="relatorios"]');
  if (reportsNav) reportsNav.classList.toggle('hidden', !features.has('relatorios'));
  const exportButtons = ['#finance-export-xlsx', '#finance-export-pdf'];
  exportButtons.forEach((selector) => {
    const button = $(selector);
    if (!button) return;
    button.disabled = !features.has('exportacoes');
    button.title = features.has('exportacoes') ? '' : 'Disponível a partir do plano Profissional';
  });
  const annualReport = $('#report-period')?.querySelector('option[value="anual"]');
  if (annualReport) {
    annualReport.disabled = !features.has('anual');
    annualReport.textContent = features.has('anual') ? 'Anual' : 'Anual (Premium)';
  }
}

async function cancelSubscription() {
  const message = subscription?.managed_by_stripe
    ? 'Cancelar a renovação da assinatura? Seu acesso continua até a próxima renovação.'
    : 'Cancelar o plano Premium administrativo desta conta?';
  if (!window.confirm(message)) return;
  const button = $('#cancel-subscription');
  button.disabled = true;
  try {
    await api('/billing/cancel', { method: 'POST' });
    toast(subscription?.managed_by_stripe
      ? 'Cancelamento agendado. Seu acesso continua até o fim do período.'
      : 'Plano Premium cancelado.');
    await loadSubscription();
  } catch (error) {
    button.disabled = false;
    toast(error.message);
  }
}

async function openBillingPortal(button) {
  const updateCard = button.id === 'trial-add-card';
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  try {
    const result = await api(updateCard ? '/billing/portal?update_card=true' : '/billing/portal', { method: 'POST' });
    location.href = result.url;
    return true;
  } catch (error) {
    button.disabled = false;
    toast(error.message);
  } finally {
    button.removeAttribute('aria-busy');
  }
}

function setShopLogo(image, profile) {
  const fallback = profile.slug === 'blackbarber'
    ? '/assets/blackbarber-mark.webp'
    : '/icons/icon-192.png';
  const source = profile.logo_url || fallback;
  image.onerror = source === fallback ? null : () => {
    image.onerror = null;
    image.src = fallback;
  };
  image.src = source;
}

function applyShopBrand(profile) {
  if (!profile) return;
  $('#admin-shop-name').textContent = profile.nome;
  setShopLogo($('#admin-shop-logo'), profile);
  setShopLogo($('#account-logo-preview'), profile);
  const bookingPath = `/agendar/${encodeURIComponent(profile.slug)}`;
  const bookingUrl = new URL(bookingPath, location.origin).href;
  $('#public-booking-link').href = bookingPath;
  $('#booking-link-value').value = bookingUrl;
  $('#open-booking-link').href = bookingPath;
}

async function copyBookingLink() {
  const value = $('#booking-link-value').value;
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(value);
    else {
      $('#booking-link-value').select();
      document.execCommand('copy');
      window.getSelection()?.removeAllRanges();
    }
    toast('Link copiado com sucesso.');
  } catch (error) {
    toast('Não foi possível copiar. Selecione o link manualmente.');
  }
}

async function loadProfile() {
  if (sessionContext?.perfil === 'barbeiro') return loadBarberSelf();
  [shopProfile, businessHours] = await Promise.all([
    api('/barbearia/perfil'),
    api('/barbearia/horarios-funcionamento')
  ]);
  renderAccountSubscription(subscription);
  applyShopBrand(shopProfile);
  const form = $('#account-form');
  ['nome', 'telefone', 'endereco', 'cnpj', 'logo_url'].forEach((name) => {
    form.elements[name].value = shopProfile[name] || '';
  });
  form.elements.email_notificacoes.value = shopProfile.email_notificacoes || '';
  form.elements.notificar_novos_agendamentos.checked = shopProfile.notificar_novos_agendamentos !== false;
  form.elements.public_booking_enabled.checked = shopProfile.public_booking_enabled !== false;
  renderBusinessHours();
}

const lunchDays = ['Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb', 'Dom'];

function openLunch(selected = '') {
  const active = barbers.filter(item => item.ativo);
  const workdays = businessHours.filter(day => day.ativo);
  if (!active.length || !workdays.length) return toast('Cadastre a equipe e salve os horários de atendimento primeiro.');
  const people = active.map(item => `<option value="${item.id}">${escapeHTML(item.nome)}</option>`).join('');
  const days = lunchDays.map((name, day) => {
    const open = workdays.some(item => item.dia_semana === day);
    return `<button type="button" data-lunch-day="${day}" aria-pressed="false" ${open ? '' : 'disabled aria-label="' + name + ', fechado"'}>${name}</button>`;
  }).join('');
  const teamOption = active.length > 1 ? '<option value="">Toda a equipe</option>' : '';
  fields(`<div class="lunch-editor">
    <label>Aplicar a<select id="lunch-person">${teamOption}${people}</select></label>
    <div id="lunch-saved"></div>
    <div class="lunch-days-head"><strong id="lunch-days-label">Repetir toda semana</strong>
      <button id="lunch-all" type="button">Todos os dias abertos</button></div>
    <div class="lunch-days" role="group" aria-labelledby="lunch-days-label">${days}</div>
    <div id="lunch-hours">
      <div class="lunch-times">
        <label>Saída<input type="time" id="lunch-start" required></label>
        <label>Retorno<input type="time" id="lunch-end" required></label>
      </div>
      <div class="lunch-presets" role="group" aria-label="Duração do almoço">
        <button type="button" data-minutes="40">40 min</button>
        <button type="button" data-minutes="60">1 hora</button>
        <span>Ou ajuste o retorno</span>
      </div>
    </div>
    <p id="lunch-summary" role="status"></p>
    <button type="button" id="lunch-remove" hidden>Remover pausa dos dias selecionados</button>
  </div>`, 'Pausa de almoço', async () => {
    const chosen = selectedDays();
    if (!chosen.length) throw new Error('Selecione pelo menos um dia.');
    if (!removing) {
      if (!start.value || end.value <= start.value) throw new Error('O retorno precisa ser depois da saída.');
      const invalid = workdays.find(day => chosen.includes(day.dia_semana)
        && (start.value < day.hora_inicio.slice(0,5) || end.value > day.hora_fim.slice(0,5)));
      if (invalid) throw new Error(`${lunchDays[invalid.dia_semana]} · Escolha um intervalo entre ${invalid.hora_inicio.slice(0,5)} e ${invalid.hora_fim.slice(0,5)}.`);
    }
    const body = { barbeiro_ids: professionals().map(item => item.id), dias: chosen,
      inicio: removing ? null : start.value, fim: removing ? null : end.value };
    const result = await api('/barbearia/pausas-almoco', {method: 'PUT', body: JSON.stringify(body)});
    result.profissionais.forEach(item => {
      const barber = barbers.find(b => b.id === item.id);
      if (barber) barber.pausas_almoco = item.pausas_almoco;
    });
    const warning = $('#lunch-conflicts');
    warning.hidden = !result.reservas_existentes;
    warning.textContent = warning.hidden ? '' : `Reservas já marcadas nesse intervalo: ${result.reservas_existentes}. Elas foram mantidas. Confira a agenda antes do almoço.`;
    renderAgendaCalendar();
    return removing ? 'Pausa removida nos dias selecionados' : 'Pausa de almoço salva';
  }, 'Salvar pausa');

  const person = $('#lunch-person');
  const start = $('#lunch-start');
  const end = $('#lunch-end');
  const remove = $('#lunch-remove');
  const buttons = Array.from($$('[data-lunch-day]'));
  const professionals = () => active.filter(b => !person.value || String(b.id) === person.value);
  const selectedDays = () => buttons.filter(b => b.getAttribute('aria-pressed') === 'true').map(b => Number(b.dataset.lunchDay));
  const minutes = time => Number(time.slice(0,2)) * 60 + Number(time.slice(3));
  let removing = false;
  let duration = 60;

  function refresh() {
    $('#modal-error').textContent = '';
    const chosen = selectedDays();
    const hasLunch = professionals().some(b => chosen.some(d => b.pausas_almoco?.[d]));
    if (!hasLunch) removing = false;
    remove.hidden = !hasLunch;
    remove.textContent = removing ? 'Voltar a editar horários' : 'Remover pausa dos dias selecionados';
    $('#lunch-hours').hidden = removing;
    start.disabled = end.disabled = removing;
    $('#modal-submit').textContent = removing ? 'Confirmar remoção' : 'Salvar pausa';
    $$('[data-minutes]').forEach(b => b.setAttribute('aria-pressed', String(Number(b.dataset.minutes) === minutes(end.value) - minutes(start.value))));
    const group = person.selectedOptions[0].textContent;
    let note = 'Selecione pelo menos um dia de atendimento.';
    if (chosen.length) {
      const when = chosen.map(d => lunchDays[d]).join(', ');
      note = removing ? `${group} · Remover o almoço de ${when}?`
        : !start.value || !end.value || end.value <= start.value ? 'Escolha uma saída e um retorno válido.'
        : `${group} · ${start.value} às ${end.value} · ${when}. Reservas já marcadas serão mantidas.`;
    }
    $('#lunch-summary').textContent = note;
  }
  function selectDays(selected) {
    buttons.forEach(b => b.setAttribute('aria-pressed', String(!b.disabled && selected.includes(Number(b.dataset.lunchDay)))));
    refresh();
  }
  function loadPerson() {
    removing = false;
    const groups = professionals().flatMap(b => {
      const intervals = new Map();
      for (const d of workdays) {
        const pause = b.pausas_almoco?.[d.dia_semana];
        if (!pause) continue;
        const key = pause.inicio + pause.fim;
        if (!intervals.has(key)) intervals.set(key, {...pause, days: [], name: b.nome});
        intervals.get(key).days.push(d.dia_semana);
      }
      return [...intervals.values()];
    });
    $('#lunch-saved').textContent = groups.map(g => `${g.name} · ${g.inicio}–${g.fim} · ${g.days.map(d => lunchDays[d]).join(', ')}`).join('\n');
    const preset = groups[0];
    start.value = preset?.inicio || '12:00';
    end.value = preset?.fim || '13:00';
    duration = minutes(end.value) - minutes(start.value);
    const mixed = groups.length && (groups.length !== professionals().length || groups.some(g =>
      g.inicio !== preset.inicio || g.fim !== preset.fim || g.days.join() !== preset.days.join()));
    selectDays(mixed && !person.value ? [] : preset?.days || workdays.map(d => d.dia_semana));
  }
  function recalculate() {
    const total = minutes(start.value) + duration;
    end.value = start.value && total < 1440 ? [Math.floor(total / 60), total % 60].map(n => String(n).padStart(2, '0')).join(':') : '';
    refresh();
  }
  buttons.forEach(b => b.onclick = () => {
    b.setAttribute('aria-pressed', String(b.getAttribute('aria-pressed') !== 'true'));
    refresh();
  });
  $('#lunch-all').onclick = () => selectDays(workdays.map(day => day.dia_semana));
  $$('[data-minutes]').forEach(b => b.onclick = () => { duration = Number(b.dataset.minutes); recalculate(); });
  start.onchange = recalculate;
  end.onchange = () => {
    if (start.value && end.value > start.value) duration = minutes(end.value) - minutes(start.value);
    refresh();
  };
  remove.onclick = () => { removing = !removing; refresh(); };
  person.onchange = loadPerson;
  person.value = active.length === 1 ? String(active[0].id) : selected;
  loadPerson();
}

function lunchForDay(day, barber) {
  const weekday = (day.getDay() + 6) % 7;
  if (businessHours.length && !businessHours.some(d => d.ativo && d.dia_semana === weekday)) return '';
  const team = barbers.filter(b => b.ativo && (!barber || String(b.id) === barber));
  const windows = new Map();
  team.forEach(b => {
    const pause = b.pausas_almoco?.[weekday];
    if (!pause) return;
    const key = `${pause.inicio}–${pause.fim}`;
    if (!windows.has(key)) windows.set(key, []);
    windows.get(key).push(b.nome);
  });
  return [...windows].map(([time, names]) => `<div class="lunch-line">Almoço${names.length === team.length ? '' : ' · ' + escapeHTML(names.join(', '))} <b>${escapeHTML(time)}</b></div>`).join('');
}

function renderBusinessHours() {
  const dayNames = ['Segunda-feira', 'Terça-feira', 'Quarta-feira', 'Quinta-feira', 'Sexta-feira', 'Sábado', 'Domingo'];
  $('#business-hours-list').innerHTML = businessHours.map((item) => {
    const start = String(item.hora_inicio || '09:00').slice(0, 5);
    const end = String(item.hora_fim || '19:00').slice(0, 5);
    return `<div class="business-hour-row" data-day="${item.dia_semana}">
      <label class="business-day-toggle"><input type="checkbox" ${item.ativo ? 'checked' : ''}><span>${dayNames[item.dia_semana]}</span></label>
      <div class="business-time-fields ${item.ativo ? '' : 'is-closed'}">
        <label><span>Abre</span><input class="business-start" type="time" value="${start}" ${item.ativo ? '' : 'disabled'}></label>
        <i>até</i>
        <label><span>Fecha</span><input class="business-end" type="time" value="${end}" ${item.ativo ? '' : 'disabled'}></label>
      </div><strong class="business-closed">${item.ativo ? '' : 'Fechado'}</strong>
    </div>`;
  }).join('');
  $$('.business-day-toggle input').forEach((input) => {
    input.onchange = () => {
      const row = input.closest('.business-hour-row');
      row.querySelectorAll('input[type="time"]').forEach((field) => { field.disabled = !input.checked; });
      row.querySelector('.business-time-fields').classList.toggle('is-closed', !input.checked);
      row.querySelector('.business-closed').textContent = input.checked ? '' : 'Fechado';
    };
  });
}

function collectBusinessHours() {
  return Array.from($$('.business-hour-row')).map((row) => {
    const active = row.querySelector('.business-day-toggle input').checked;
    return { dia_semana: Number(row.dataset.day), ativo: active,
      hora_inicio: active ? row.querySelector('.business-start').value : null,
      hora_fim: active ? row.querySelector('.business-end').value : null };
  });
}

async function saveProfile(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('button[type="submit"]');
  const data = Object.fromEntries(new FormData(form));
  data.email_notificacoes = data.email_notificacoes.trim() || null;
  data.notificar_novos_agendamentos = form.elements.notificar_novos_agendamentos.checked;
  data.public_booking_enabled = form.elements.public_booking_enabled.checked;
  submit.disabled = true;
  $('#account-error').textContent = '';
  try {
    const file = $('#account-logo-file').files?.[0];
    if (file) data.logo_url = await uploadImage(file);
    shopProfile = await api('/barbearia/atualizar', { method: 'POST', body: JSON.stringify(data) });
    const hoursResult = await api('/barbearia/horarios-funcionamento', { method: 'PUT', body: JSON.stringify(collectBusinessHours()) });
    businessHours = hoursResult.horarios;
    renderBusinessHours();
    applyShopBrand(shopProfile);
    $('#account-logo-url').value = shopProfile.logo_url || '';
    $('#account-logo-file').value = '';
    toast('Dados e horários da barbearia atualizados');
  } catch (error) {
    $('#account-error').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

async function loadBarbers() {
  barbers = await api('/barbearia/barbeiros');
  const active = barbers.filter((barber) => barber.ativo);
  $('#team-count').textContent = active.length;
  $('#agenda-barber').innerHTML = '<option value="">Todos os barbeiros</option>' + active.map((barber) => `<option value="${barber.id}">${escapeHTML(barber.nome)}</option>`).join('');
  const savedProfessional = localStorage.getItem('agendaProfessional') || '';
  $('#agenda-barber').value = active.some((barber) => String(barber.id) === savedProfessional) ? savedProfessional : '';
  renderAgendaProfessionalFilter([]);
  $('#barber-grid').innerHTML = barbers.map((barber) => {
    const emailReady = Boolean(barber.notification_email);
    const contact = barber.whatsapp || barber.telefone || 'Telefone não informado';
    return `<article class="media-card professional-card${barber.ativo ? '' : ' is-inactive'}"><div class="admin-card-photo professional-admin-photo">${barber.foto_url ? `<img src="${escapeHTML(barber.foto_url)}" alt="Foto de ${escapeHTML(barber.nome)}" loading="lazy">` : `<span>${escapeHTML(barber.nome.slice(0, 2).toUpperCase())}</span>`}<i class="photo-status"></i></div><div class="admin-card-body"><div class="professional-badges"><span class="badge">${barber.ativo ? 'Ativo' : 'Inativo'}</span><span class="notification-badge ${emailReady ? 'is-ready' : 'is-missing'}">${emailReady ? 'E-mail configurado' : 'E-mail não configurado'}</span></div><h3>${escapeHTML(barber.nome)}</h3><p>${escapeHTML(barber.cargo || 'Barbeiro')}</p><div class="professional-contacts"><span>${escapeHTML(barber.notification_email || 'Sem e-mail para avisos')}</span><span>${escapeHTML(contact)}</span></div><footer><b>${Number(barber.comissao_percentual)}% comissão</b><button class="link" type="button" data-action="edit-barber" data-id="${barber.id}">Editar</button>${barber.ativo ? `<button class="danger" type="button" data-action="remove-barber" data-id="${barber.id}">Desativar</button>` : ''}</footer></div></article>`;
  }).join('') || '<p class="empty">Adicione o primeiro profissional.</p>';
}

function urlBase64ToUint8Array(value) {
  const padding = '='.repeat((4 - value.length % 4) % 4);
  const base64 = (value + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(base64);
  return Uint8Array.from([...raw].map((character) => character.charCodeAt(0)));
}

function setPushButton(label, status, { disabled = false, active = false } = {}) {
  const button = $('#push-notifications');
  if (!button) return;
  button.querySelector('span').textContent = label;
  button.disabled = disabled;
  button.classList.toggle('is-active', active);
  const testButton = $('#push-test');
  if (testButton) testButton.hidden = !active;
  $('#push-notification-status').textContent = status;
}

async function refreshPushStatus() {
  if (!$('#push-notifications')) return;
  if (window.CFInstall?.apple && !window.CFInstall.standalone()) {
    setPushButton('Abra pela tela inicial', 'Adicione o CortaFlow à Tela de Início e abra pelo ícone para ativar os avisos.', { disabled: true });
    return;
  }
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    setPushButton('Não compatível', 'Este aparelho ou navegador não oferece notificações para PWA.', { disabled: true });
    return;
  }
  const config = await api('/push/config');
  if (!config.enabled) {
    setPushButton('Aguardando configuração', 'As chaves de notificação ainda precisam ser configuradas no servidor.', { disabled: true });
    return;
  }
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.getSubscription();
  if (subscription && Notification.permission === 'granted') {
    await api('/push/subscriptions', { method: 'POST', body: JSON.stringify(subscription.toJSON()) });
    if (!config.subscribed) {
      await api('/push/test', { method: 'POST' });
      toast('Inscrição recuperada e notificação de teste enviada');
    }
    setPushButton('Notificações ativadas', 'Este aparelho receberá avisos de novos horários.', { active: true });
  } else if (Notification.permission === 'denied') {
    setPushButton('Permissão bloqueada', 'Libere as notificações nas configurações do navegador ou do aparelho.', { disabled: true });
  } else {
    setPushButton('Ativar notificações', 'Toque para permitir avisos mesmo com o aplicativo fechado.');
  }
}

async function togglePushNotifications() {
  const button = $('#push-notifications');
  if (!button || button.disabled) return;
  button.disabled = true;
  try {
    // iOS requires the permission request to start during the tap.
    const permission = Notification.permission === 'default'
      ? await Notification.requestPermission() : Notification.permission;
    if (permission !== 'granted') throw new Error('Permissão de notificação não concedida.');
    const config = await api('/push/config');
    if (!config.enabled) throw new Error('Notificações ainda não foram configuradas no servidor.');
    const registration = await navigator.serviceWorker.ready;
    let subscription = await registration.pushManager.getSubscription();
    if (subscription) {
      await api('/push/subscriptions', { method: 'DELETE', body: JSON.stringify(subscription.toJSON()) });
      await subscription.unsubscribe();
      setPushButton('Ativar notificações', 'Notificações desativadas neste aparelho.');
      return;
    }
    subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(config.public_key)
    });
    await api('/push/subscriptions', { method: 'POST', body: JSON.stringify(subscription.toJSON()) });
    await api('/push/test', { method: 'POST' });
    setPushButton('Notificações ativadas', 'Este aparelho receberá avisos de novos horários.', { active: true });
    toast('Notificações ativadas. Enviamos um teste para este aparelho.');
  } catch (error) {
    toast(error.message);
    await refreshPushStatus().catch(() => {});
  } finally {
    if (Notification.permission !== 'denied') button.disabled = false;
  }
}

async function sendPushTest() {
  const button = $('#push-test');
  button.disabled = true;
  try {
    const result = await api('/push/test', { method: 'POST' });
    toast(`Teste enviado para ${result.sent} aparelho${result.sent === 1 ? '' : 's'}`);
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

function rememberAppointments(items) {
  items.forEach((item) => appointmentCache.set(Number(item.id), item));
}

const pendingAppointmentActions = new Set();

const appointmentIcons = {
  check: 'M5 12l4 4L19 6',
  edit: 'M4 16 16 4a2.8 2.8 0 0 1 4 4L8 20l-5 1zM14 6l4 4',
  reschedule: 'M3 4v6h6M4 10a8.5 8.5 0 1 1 1 7M12 8v5l3 2',
  absent: 'M12 8v5m0 3v.2M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18',
  cancel: 'M6 6l12 12M18 6 6 18',
  trash: 'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'
};

function appointmentActionButton(action, id, icon, label, tone = '') {
  const disabled = pendingAppointmentActions.has(Number(id)) ? ' disabled' : '';
  const mark = icon ? `<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="${appointmentIcons[icon]}"/></svg>` : '';
  return `<button class="appointment-action ${tone}" type="button" data-action="${action}" data-id="${Number(id)}"${disabled}>${mark}<b>${escapeHTML(label)}</b></button>`;
}

function appointmentActions(appointment) {
  const status = appointment.status || 'agendado';
  const id = appointment.id;
  if (status === 'cancelado' || status === 'nao_compareceu') {
    return appointmentActionButton('remove-appointment', id, 'trash', 'Apagar', 'danger');
  }
  if (['concluido', 'realizado'].includes(status)) {
    const payment = appointmentActionButton('appointment-payment', id, '', appointment.pagamento_pendente ? 'Registrar pagamento' : 'Pagamento');
    return `${payment}<details class="appointment-more"><summary>Mais ações</summary><div class="appointment-more-list">
      ${appointmentActionButton('edit-appointment', id, 'edit', 'Editar')}
      ${appointmentActionButton('remove-appointment', id, 'trash', 'Apagar', 'danger')}
    </div></details>`;
  }
  const primary = status === 'agendado'
    ? appointmentActionButton('confirm', id, 'check', 'Confirmar', 'success')
    : appointmentActionButton('complete', id, 'check', 'Concluir', 'success');
  return `${primary}<details class="appointment-more"><summary>Mais ações</summary><div class="appointment-more-list">
    ${appointmentActionButton('edit-appointment', id, 'reschedule', 'Reagendar')}
    ${appointmentActionButton('no-show', id, 'absent', 'Não compareceu', 'warning')}
    ${appointmentActionButton('cancel', id, 'cancel', 'Cancelar horário', 'danger')}
  </div></details>`;
}

function appointmentHTML(appointment) {
  const status = appointment.status || 'agendado';
  const actions = appointmentActions(appointment);
  return `<div class="appointment"><div class="appointment-time">${new Date(appointment.data_hora).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}</div><div class="appointment-info"><b>${escapeHTML(appointment.cliente_nome)}</b><small>${escapeHTML(appointment.barbeiro_nome || 'Equipe')} · ${escapeHTML(appointment.servico)} · ${money(appointment.preco)}</small>${appointmentPaymentTag(appointment)}</div><span class="badge status-${escapeHTML(status)}">${escapeHTML(statusLabel[status] || status)}</span><div class="appointment-actions">${actions}</div></div>`;
}

function appointmentPaymentTag(appointment) {
  if (!['concluido', 'realizado'].includes(appointment.status)) return '';
  const label = appointment.pagamento_pendente ? 'Pagamento pendente' : paymentMethods[appointment.forma_pagamento] || 'Pagamento sem registro';
  return `<small class="appointment-payment-tag${appointment.pagamento_pendente ? ' is-pending' : ''}">${label}</small>`;
}

async function loadDashboard() {
  const today = localDate();
  const barberMode = sessionContext?.perfil === 'barbeiro';
  let summary;
  let appointments;
  let dashboardProducts = [];
  let dashboardClients = [];
  let commission;
  if (barberMode) {
    const [individual, agenda] = await Promise.all([
      api('/barbeiro/resumo?data=' + today),
      api('/agendamentos?data=' + today)
    ]);
    summary = { total: individual.faturamento, cortes: individual.cortes };
    appointments = agenda;
    commission = individual.comissao;
  } else {
    summary = await api('/painel/resumo?data=' + today);
    appointments = summary.agendamentos;
    dashboardProducts = summary.estoque;
    dashboardClients = summary.fidelidade;
  }
  rememberAppointments(appointments);
  $('#revenue').textContent = money(summary.total);
  $('#cuts').textContent = summary.cortes;
  if (barberMode) $('#team-count').textContent = money(commission);
  const upcoming = appointments.filter((appointment) => new Date(appointment.data_hora) > new Date() && !['cancelado', 'concluido', 'realizado', 'nao_compareceu'].includes(appointment.status));
  $('#upcoming-count').textContent = upcoming.length;
  $('#upcoming').innerHTML = upcoming.slice(0, 6).map(appointmentHTML).join('') || `<div class="list-empty">
    <span class="list-empty-icon"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/></svg></span>
    <b>Agenda livre por hoje</b>
    <small>Os próximos horários de hoje aparecerão aqui.</small>
  </div>`;
  const nextAppointment = upcoming[0];
  if (nextAppointment) {
    const time = new Date(nextAppointment.data_hora).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    $('#shift-summary').textContent = `Próximo às ${time} · ${nextAppointment.cliente_nome} · ${nextAppointment.servico}`;
  } else {
    $('#shift-summary').textContent = 'Nenhum horário marcado para o restante do dia.';
  }

  const forecast = upcoming.reduce((sum, item) => sum + Math.round(Number(item.preco || 0) * 100), 0);
  $('#clip-forecast').textContent = upcoming.length
    ? `${upcoming.length} ${upcoming.length === 1 ? 'horário pela frente' : 'horários pela frente'} · ${money(forecast / 100)} em serviços previstos, ainda não realizados.`
    : 'Sem novos horários hoje. Aproveite para conferir quem ainda não voltou.';
  $('#clip-return').hidden = barberMode;
  $('#clip-return').onclick = () => {
    $('#client-search').value = '';
    setReturnFilter(30);
    show('clientes');
    window.scrollTo({top: 0, behavior: 'instant'});
  };
  const pending = upcoming.filter((appointment) => appointment.status === 'agendado');
  const lowStock = dashboardProducts.filter((product) => Number(product.quantidade_estoque) <= 3);
  const nearReward = dashboardClients.filter((client) => Number(client.cortes_para_premio) <= 2);
  const attention = [
    ...pending.slice(0, 2).map((appointment) => ({
      tone: 'warning',
      eyebrow: 'CONFIRMAÇÃO',
      title: appointment.cliente_nome,
      detail: `${new Date(appointment.data_hora).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })} · aguardando confirmação`,
      view: 'agenda'
    })),
    ...lowStock.slice(0, 2).map((product) => ({
      tone: 'stock',
      eyebrow: 'ESTOQUE BAIXO',
      title: product.nome,
      detail: `${Number(product.quantidade_estoque)} unidade${Number(product.quantidade_estoque) === 1 ? '' : 's'} restante${Number(product.quantidade_estoque) === 1 ? '' : 's'}`,
      view: 'produtos'
    })),
    ...nearReward.slice(0, 2).map((client) => ({
      tone: 'loyalty',
      eyebrow: 'FIDELIDADE',
      title: client.cliente_nome || client.cliente_telefone,
      detail: `falta${Number(client.cortes_para_premio) === 1 ? '' : 'm'} ${Number(client.cortes_para_premio)} corte${Number(client.cortes_para_premio) === 1 ? '' : 's'} para o prêmio`,
      view: 'clientes'
    }))
  ];
  $('#attention-count').textContent = attention.length;
  $('#attention-list').innerHTML = attention.slice(0, 5).map((item) => `
    <button class="attention-item ${item.tone}" type="button" data-attention-view="${item.view}">
      <i aria-hidden="true"></i>
      <span><small>${escapeHTML(item.eyebrow)}</small><b>${escapeHTML(item.title)}</b><em>${escapeHTML(item.detail)}</em></span>
      <strong aria-hidden="true">→</strong>
    </button>`).join('') || '<div class="attention-empty"><span>✓</span><b>Operação em dia</b><small>Nenhuma pendência encontrada agora.</small></div>';
  $$('[data-attention-view]').forEach((button) => { button.onclick = () => show(button.dataset.attentionView); });
}

async function loadAppointmentsLegacy() {
  let query = '?data=' + $('#agenda-date').value;
  if ($('#agenda-barber').value) query += '&barbeiro_id=' + $('#agenda-barber').value;
  const appointments = await api('/agendamentos' + query);
  $('#appointments').innerHTML = appointments.map(appointmentHTML).join('') || `<div class="list-empty">
    <span class="list-empty-icon"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/></svg></span>
    <b>Agenda livre nesta data</b>
    <small>Não há atendimentos marcados para o dia selecionado.</small>
    <button class="button button-primary" type="button" data-action="add-appointment">+ Novo agendamento</button>
  </div>`;
}

const isoDate = (date) => { const d = new Date(date); const offset = d.getTimezoneOffset() * 60000; return new Date(d.getTime() - offset).toISOString().slice(0, 10); };
const addDays = (date, days) => { const next = new Date(date); next.setDate(next.getDate() + days); return next; };
const startOfWeek = (date) => { const d = new Date(date); d.setHours(12, 0, 0, 0); const day = d.getDay(); d.setDate(d.getDate() - (day === 0 ? 6 : day - 1)); return d; };
const normalizeSearch = (value) => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
function renderAgendaProfessionalFilter(appointments) {
  const active = barbers.filter((barber) => barber.ativo);
  const selected = $('#agenda-barber').value;
  const option = (id, name, photo, count) => {
    const value = String(id);
    const isActive = selected === value;
    const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
    const avatar = photo ? `<img src="${escapeHTML(photo)}" alt="">` : `<span>${escapeHTML(initials)}</span>`;
    return `<button type="button" data-agenda-professional="${escapeHTML(value)}" aria-pressed="${isActive}" aria-label="${escapeHTML(name)}, ${count} ${count === 1 ? 'horário' : 'horários'} na semana">
      <i aria-hidden="true">${value ? avatar : '<svg class="op-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M15 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M17 4a4 4 0 0 1 0 7M17 15a5 5 0 0 1 4 5"/></svg>'}</i>
      <b>${escapeHTML(name)}</b><small>${count}</small>
    </button>`;
  };
  const all = option('', 'Equipe', '', appointments.length);
  const professionals = active.map((barber) => option(
    barber.id,
    barber.nome,
    barber.foto_url,
    appointments.filter((item) => Number(item.barbeiro_id) === Number(barber.id)).length
  )).join('');
  $('#agenda-professional-filter').innerHTML = all + professionals;
}
async function loadAppointments() {
  const request = ++agendaWeekRequest;
  const input = $('#agenda-date');
  if (!input.value) input.value = localDate();
  const weekStart = startOfWeek(new Date(input.value + 'T12:00:00'));
  const days = Array.from({ length: 7 }, (_, index) => addDays(weekStart, index));
  const calendar = $('#agenda-calendar');
  calendar.setAttribute('aria-busy', 'true');
  calendar.hidden = true;
  $('#agenda-retry').hidden = true;
  $('#agenda-clear-search').hidden = true;
  $('#agenda-range').textContent = 'Carregando…';
  $('#agenda-results').textContent = 'Carregando a semana…';
  try {
    const appointments = await api(`/agendamentos/semana?inicio=${isoDate(days[0])}&fim=${isoDate(days[6])}`);
    if (request !== agendaWeekRequest) return;
    agendaWeekDays = days;
    agendaWeekAppointments = appointments.slice().sort((a,b) => new Date(a.data_hora) - new Date(b.data_hora));
    rememberAppointments(appointments);
    renderAgendaProfessionalFilter(appointments);
    calendar.hidden = false;
    renderAgendaCalendar();
  } catch (error) {
    if (request !== agendaWeekRequest) return;
    $('#agenda-results').textContent = 'Não foi possível atualizar a semana.';
    $('#agenda-retry').hidden = false;
    $('#agenda-range').textContent = 'Escolher data';
    throw error;
  } finally {
    if (request === agendaWeekRequest) calendar.removeAttribute('aria-busy');
  }
}

function bindAgendaSwipe(refreshWeek) {
  const area = $('#agenda-calendar');
  let start = null;
  const cancel = () => { start = null; };
  area.addEventListener('touchstart', event => {
    cancel();
    if (event.touches.length !== 1 || event.target.closest('.op-tools, .op-switch, .op-day-end, details')) return;
    const touch = event.touches[0];
    start = { x:touch.clientX, y:touch.clientY, id:touch.identifier };
  }, {passive:true});
  area.addEventListener('touchmove', event => {
    if (!start) return;
    const touch = event.touches[0];
    const dy = Math.abs(touch.clientY - start.y);
    if (event.touches.length !== 1 || (dy > 12 && dy > Math.abs(touch.clientX - start.x))) cancel();
  }, {passive:true});
  area.addEventListener('touchcancel', cancel, {passive:true});
  area.addEventListener('touchend', event => {
    const origin = start;
    cancel();
    const touch = event.changedTouches[0];
    if (!origin || area.hidden || event.touches.length || touch.identifier !== origin.id) return;
    const dx = touch.clientX - origin.x;
    if (Math.abs(dx) < 50 || Math.abs(dx) < 1.6 * Math.abs(touch.clientY - origin.y)) return;
    // Avoid a synthetic tap on a date button after a swipe.
    if (event.cancelable) event.preventDefault();
    const input = $('#agenda-date');
    const next = isoDate(addDays(new Date(input.value + 'T12:00:00'), dx < 0 ? 1 : -1));
    if (agendaWeekDays.some(day => isoDate(day) === next)) {
      selectAgendaDay(next, false);
    } else {
      input.value = next;
      agendaMode = 'day';
      refreshWeek();
    }
  }, {passive:false});
}

// The API stores local shop timestamps. Keep simultaneous bookings highlighted together.
function highlightNextAppointment() {
  if (document.hidden || $('#agenda').classList.contains('hidden') || $('#agenda-calendar').hidden) return;
  const now = shopDateTime();
  const barber = $('#agenda-barber').value;
  const upcoming = agendaWeekAppointments.find(item =>
    (!barber || String(item.barbeiro_id) === barber)
    && ['agendado','confirmado'].includes(item.status || 'agendado')
    && item.data_hora.slice(0,10) === now.slice(0,10)
    && item.data_hora.slice(0,16) >= now
  );
  const next = upcoming?.data_hora.slice(0,16);
  for (const card of $$('#agenda-week .agenda-card[data-upcoming]')) {
    const active = card.dataset.upcoming === next;
    card.classList.toggle('is-next', active);
    card.querySelector('.op-next').hidden = !active;
  }
  const visible = $$('#agenda-week .op-day:not([hidden]) .is-next');
  const jump = $('#agenda-jump');
  jump.hidden = !visible.length;
  if (visible.length) {
    jump.querySelector('time').textContent = next.slice(11);
    jump.querySelector('b').textContent = Array.from(visible, card => card.querySelector('.op-person strong').textContent).join(' · ');
  }
}

function agendaRow(item) {
  const status = item.status || 'agendado';
  const time = new Date(item.data_hora).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
  const barber = item.barbeiro_nome || 'Equipe';
  const eligible = status === 'agendado' || status === 'confirmado';
  const stamp = eligible ? `data-upcoming="${escapeHTML(item.data_hora.slice(0,16))}"` : '';
  return `<article class="agenda-card status-${escapeHTML(status)}" tabindex="-1" ${stamp}>
    <div class="op-time"><time datetime="${escapeHTML(item.data_hora)}">${time}</time><small>${Number(item.duracao_minutos || 30)} min</small></div>
    <div class="op-person"><span class="op-next" hidden>Próximo</span><strong>${escapeHTML(item.cliente_nome)}</strong><small>${escapeHTML(item.servico || 'Atendimento')}<span>${escapeHTML(barber)}</span></small></div>
    <div class="op-staff">${escapeHTML(barber)}</div>
    <div class="op-price">${money(item.preco)}${appointmentPaymentTag(item)}</div>
    <span class="op-state">${escapeHTML(statusLabel[status] || status)}</span>
    <div class="op-tools">${appointmentActions(item)}</div>
  </article>`;
}

function selectAgendaDay(value, focus = true) {
  $('#agenda-date').value = value;
  agendaMode = 'day';
  renderAgendaCalendar();
  if (focus) $(`#agenda-strip [data-day="${value}"]`)?.focus({preventScroll:true});
}

function renderAgendaCalendar() {
  const days = agendaWeekDays;
  if (!days.length || $('#agenda-calendar').hidden) return;
  const barber = $('#agenda-barber').value;
  const query = normalizeSearch($('#agenda-search').value.trim());
  const statusFilter = $('#agenda-status').value;
  const filtered = Boolean(query || statusFilter);
  const appointments = agendaWeekAppointments.filter((item) => {
    const status = item.status === 'realizado' ? 'concluido' : item.status || 'agendado';
    return (!barber || Number(item.barbeiro_id) === Number(barber))
      && (!statusFilter || status === statusFilter)
      && (!query || normalizeSearch(`${item.cliente_nome || ''} ${item.servico || ''}`).includes(query));
  });
  const selected = $('#agenda-date').value;
  const today = shopDateTime().slice(0,10);
  const agendaWeekly = agendaMode !== 'day';
  const columns = agendaMode === 'columns';
  $('#agenda-calendar').classList.toggle('op-columns', columns);
  $('#agenda-strip').hidden = columns;
  const format = (day, opts) => day.toLocaleDateString('pt-BR', opts).replaceAll('.', '');
  const prettyDay = day => format(day, {weekday:'long', day:'numeric', month:'short'});
  const title = format(days[0], {month:'long', year:'numeric'});
  $('#agenda-range').textContent = days[0].getMonth() === days[6].getMonth() ? title
    : format(days[0], {day:'numeric', month:'short'}) + ' – ' + format(days[6], {day:'numeric', month:'short', year:'numeric'});
  $('#agenda-clear-search').hidden = !filtered;
  $('#agenda-results').textContent = !filtered ? '' : appointments.length
    ? `${appointments.length} ${appointments.length === 1 ? 'resultado' : 'resultados'} na semana`
    : 'Nenhum atendimento encontrado. Altere ou limpe os filtros.';
  $('#agenda-one').setAttribute('aria-pressed', String(!agendaWeekly));
  $('#agenda-all').setAttribute('aria-pressed', String(agendaMode === 'week'));
  $('#agenda-columns').setAttribute('aria-pressed', String(columns));
  const entries = days.map(day => {
    const key = isoDate(day);
    const list = appointments.filter(item => isoDate(new Date(item.data_hora)) === key);
    return { day, key, list };
  });
  $('#agenda-strip').innerHTML = entries.map(({day, key, list}) => {
    const count = list.length;
    const summary = count === 1 ? '1 atendimento' : count + ' atendimentos';
    return `<button type="button" data-day="${key}" aria-pressed="${!agendaWeekly && key === selected}"
      aria-label="${prettyDay(day)}, ${summary}" ${key === today ? 'aria-current="date"' : ''}>
      <span>${format(day, {weekday:'short'})}</span><b>${day.getDate()}</b>
      <small class="${count ? 'has-hours' : ''}">${count}<span> ${count === 1 ? 'horário' : 'horários'}</span></small></button>`;
  }).join('');
  const chosenDay = entries.find(entry => entry.key === selected);
  const heading = agendaWeekly || !chosenDay ? 'Semana completa' : prettyDay(chosenDay.day);
  $('#agenda-day-title').textContent = heading;
  $('#agenda-week').innerHTML = entries.map(({day, key, list}) => {
    const visible = agendaWeekly ? (columns || !filtered || list.length) : key === selected;
    const empty = filtered ? 'Sem resultados neste dia' : 'Nenhum horário marcado';
    const add = key < today
      ? `<button type="button" class="op-btn" data-action="past-cut" data-date="${key}">Lançar corte feito</button>`
      : `<button class="op-btn agenda-add-day" type="button" data-action="add-appointment" data-date="${key}" aria-label="Agendar para ${prettyDay(day)}">+ Agendar</button>`;
    const dayTitle = columns
      ? `<button class="op-column-date" type="button" data-day="${key}" aria-label="Ver ${prettyDay(day)}" ${key === today ? 'aria-current="date"' : ''}>
          <span>${format(day,{weekday:'short'})}</span><b>${day.getDate()}</b><small>${list.length} ${list.length === 1 ? 'horário' : 'horários'}</small>
        </button>`
      : agendaWeekly ? `<h3>${prettyDay(day)}</h3>` : '';
    return `<section class="op-day" ${visible ? '' : 'hidden'}>
      ${dayTitle}
      ${filtered ? '' : lunchForDay(day, barber)}
      ${list.map(agendaRow).join('')}
      <div class="op-day-end">${list.length ? '' : `<span>${empty}</span>`}${add}</div>
    </section>`;
  }).join('');
  highlightNextAppointment();
}

let returnFilter = 0;
function setReturnFilter(days) {
  returnFilter = days;
  $$('[data-away]').forEach(button => button.setAttribute('aria-pressed', String(Number(button.dataset.away) === days)));
}
const visitDate = new Intl.DateTimeFormat('sv-SE', { timeZone: shopTimeZone });
function daysAway(client, today) {
  if (!client.ultima_visita || client.proximo_agendamento) return null;
  const last = new Date(client.ultima_visita);
  if (!Number.isFinite(last.getTime())) return null;
  return (today - Date.parse(visitDate.format(last))) / 86400000;
}
function renderClients(query = '') {
  const today = Date.parse(shopDateTime().slice(0, 10));
  const normalized = query.trim().toLocaleLowerCase('pt-BR');
  const filtered = customerClients.filter((client) => {
    const searchable = `${client.nome || ''} ${client.telefone || ''} ${client.email || ''}`.toLocaleLowerCase('pt-BR');
    return searchable.includes(normalized) && (!returnFilter || daysAway(client, today) >= returnFilter);
  });
  if (returnFilter) filtered.sort((a,b) => Date.parse(a.ultima_visita) - Date.parse(b.ultima_visita));
  $('#return-count').textContent = filtered.length + (filtered.length === 1 ? ' cliente' : ' clientes') +
    (returnFilter ? ' sem próxima reserva · mais antigos primeiro' : '');
  $('#client-grid').innerHTML = filtered.map((client) => {
    const name = client.nome || client.telefone || 'Cliente';
    const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
    const visits = Number(client.total_visitas || 0);
    const spent = Number(client.total_gasto || 0);
    const next = client.proximo_agendamento ? new Date(client.proximo_agendamento) : null;
    const last = client.ultima_visita ? new Date(client.ultima_visita) : null;
    const daysSince = daysAway(client, today);
    const needsReturn = !next && daysSince !== null && daysSince >= (returnFilter || 30);
    const digits = String(client.telefone || '').replace(/\D/g, '');
    const destination = /^55\d{10,11}$/.test(digits) ? digits : `55${digits}`;
    const message = encodeURIComponent(`Olá, ${name.split(' ')[0]}! Tudo bem? Aqui é da ${shopProfile?.nome || 'barbearia'}. Quer que eu confira um horário para você esta semana?`);
    const whatsappStatus = {
      ENVIADO: 'Mensagem enviada', ENTREGUE: 'Mensagem entregue', LIDO: 'Mensagem lida',
      PENDENTE: 'Envio pendente', ENVIANDO: 'Enviando confirmação', FALHOU: 'Falha no WhatsApp'
    }[client.whatsapp_status] || '';
    const tag = next ? '<span class="client-tag scheduled">Agendado</span>'
      : needsReturn ? `<span class="client-tag return">${daysSince} dias sem voltar</span>`
      : visits === 0 ? '<span class="client-tag new">Novo cliente</span>' : '<span class="client-tag">Ativo</span>';
    return `<article class="client-card">
      <div class="client-card-head">
        <span class="client-avatar">${escapeHTML(initials)}</span>
        <div><h3>${escapeHTML(name)}</h3><p>${escapeHTML(client.telefone || 'Telefone não informado')}</p></div>
        ${tag}
      </div>
      <div class="client-facts">
        <span><small>Visitas</small><b>${visits}</b></span>
        <span><small>Total gasto</small><b>${money(spent)}</b></span>
        <span><small>Última visita</small><b>${last ? last.toLocaleDateString('pt-BR') : 'Ainda não veio'}</b></span>
        <span><small>Serviço habitual</small><b>${escapeHTML(client.ultimo_servico || client.proximo_servico || 'A descobrir')}</b></span>
      </div>
      ${next ? `<div class="client-next"><small>PRÓXIMO HORÁRIO</small><b>${next.toLocaleDateString('pt-BR')} às ${next.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}</b><span>${escapeHTML(client.proximo_servico || '')} · ${escapeHTML(client.barbeiro_nome || 'Equipe')}</span>${whatsappStatus ? `<em class="whatsapp-status status-${escapeHTML(String(client.whatsapp_status || '').toLowerCase())}">${escapeHTML(whatsappStatus)}</em>` : ''}</div>` : ''}
      <footer>${/^55\d{10,11}$/.test(destination) && (!returnFilter || client.whatsapp_autorizado === true) ? `<a class="client-whatsapp" href="https://wa.me/${destination}?text=${message}" target="_blank" rel="noopener">Chamar no WhatsApp <span>↗</span></a>` : '<small>WhatsApp indisponível ou sem autorização</small>'}<button type="button" data-action="add-appointment" data-client-id="${client.id}">Novo horário</button><button class="client-delete" type="button" data-action="remove-client" data-id="${client.id}">Apagar</button></footer>
    </article>`;
  }).join('') || `<div class="client-empty"><b>${returnFilter ? 'Nenhum cliente neste filtro' : normalized ? 'Nenhum cliente encontrado' : 'Sua base de clientes aparecerá aqui'}</b><span>${returnFilter ? 'Altere o período ou a busca.' : normalized ? 'Tente buscar por outro nome ou telefone.' : 'Os clientes entram automaticamente depois do primeiro agendamento.'}</span></div>`;
}

async function loadClients() {
  customerClients = await api('/clientes');
  const today = Date.parse(shopDateTime().slice(0, 10));
  const scheduled = customerClients.filter(client => client.proximo_agendamento).length;
  const returnDue = customerClients.filter(client => daysAway(client, today) >= 30).length;
  $$('[data-away]').forEach(button => {
    button.onclick = () => {
      setReturnFilter(Number(button.dataset.away));
      renderClients($('#client-search').value);
    };
  });
  const sent = customerClients.filter((client) => ['ENVIADO', 'ENTREGUE', 'LIDO'].includes(client.whatsapp_status)).length;
  $('#client-total').textContent = customerClients.length;
  $('#client-scheduled').textContent = scheduled;
  $('#client-return').textContent = returnDue;
  $('#client-whatsapp').textContent = sent;
  const search = $('#client-search');
  search.oninput = () => renderClients(search.value);
  renderClients(search.value);
}

async function removeClient(id) {
  const client = customerClients.find((item) => Number(item.id) === Number(id));
  const name = client?.nome || 'este cliente';
  if (!await confirmAction({
    title: 'Apagar cliente?',
    message: `${name} será removido da lista de clientes. Os agendamentos já registrados continuarão na agenda.`,
    confirmLabel: 'Apagar cliente',
    cancelLabel: 'Voltar',
    tone: 'danger'
  })) return;
  await api('/clientes/' + id, { method: 'DELETE' });
  toast('Cliente apagado');
  await loadClients();
}

function fields(html, title, handler, submitLabel = 'Salvar alterações') {
  const modal = $('#modal');
  $('#modal-form').classList.remove('cut-editor', 'payment-editor', 'is-completed');
  $('#modal-title').textContent = title;
  $('#modal-fields').innerHTML = html;
  $('#modal-fields').scrollTop = 0;
  $('#modal-error').textContent = '';
  $('#modal-submit').textContent = submitLabel;
  bindImagePreview();
  const methods = modal.querySelector('.payment-methods');
  if (methods) {
    // Os rádios usam ícones. Mostre o grupo inteiro quando faltar a escolha.
    const warning = 'Escolha uma opção de pagamento.';
    methods.addEventListener('invalid', event => {
      event.preventDefault();
      if (event.target !== methods.querySelector('input')) return;
      $('#modal-error').textContent = warning;
      methods.scrollIntoView({ block: 'center' });
      event.target.focus({ preventScroll: true });
    }, true);
    methods.addEventListener('change', () => {
      if ($('#modal-error').textContent === warning) $('#modal-error').textContent = '';
    });
  }
  $('#modal-form').onsubmit = async (event) => {
    event.preventDefault();
    const submit = $('#modal-submit');
    submit.disabled = true;
    try {
      const message = await handler(Object.fromEntries(new FormData(event.target)));
      modal.close();
      toast(typeof message === 'string' ? message : 'Salvo com sucesso');
    } catch (error) {
      $('#modal-error').textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  };
  modal.showModal();
}

function openBarber(id = null) {
  const barber = id ? barbers.find((item) => item.id === id) : null;
  if (id && !barber) return toast('Profissional não encontrado.');
  const value = (key, fallback = '') => escapeHTML(barber?.[key] ?? fallback);
  fields(`<div class="grid2"><label>Nome<input name="nome" value="${value('nome')}" required></label><label>Cargo<input name="cargo" maxlength="80" value="${value('cargo', 'Barbeiro')}"></label><label>E-mail para notificações<input name="notification_email" type="email" autocomplete="email" value="${value('notification_email')}" placeholder="profissional@email.com"><small>Receberá somente os agendamentos deste profissional.</small></label><label>Telefone<input name="telefone" type="tel" inputmode="tel" value="${value('telefone')}" placeholder="(00) 00000-0000"></label><label>WhatsApp<input name="whatsapp" type="tel" inputmode="tel" value="${value('whatsapp')}" placeholder="Deixe vazio para usar o telefone"></label><label>Comissão (%)<input name="comissao_percentual" type="number" min="0" max="100" step="0.01" value="${value('comissao_percentual', 40)}" required><small>Percentual recebido por serviço concluído.</small></label></div>${imageUploadField('foto_url', barber?.foto_url || '', 'Foto do profissional')}<label class="notification-toggle compact"><input name="ativo" type="checkbox"${barber?.ativo !== false ? ' checked' : ''}><span><b>Profissional ativo</b><small>Profissionais inativos não aparecem no agendamento.</small></span></label><label class="notification-toggle compact"><input name="enviar_convite" type="checkbox"><span><b>${barber?.usuario_id ? 'Reenviar acesso ao painel' : 'Convidar para acessar o painel'}</b><small>Envia um link para criar a senha e acessar somente o próprio resumo, agenda, insights e perfil.</small></span></label>`, barber ? 'Editar profissional' : 'Novo barbeiro', async (data) => {
    const file = data.foto_url_arquivo;
    delete data.foto_url_arquivo;
    if (file?.size) data.foto_url = await uploadImage(file);
    data.comissao_percentual = Number(data.comissao_percentual);
    data.notification_email = data.notification_email.trim() || null;
    data.ativo = $('#modal-form').elements.ativo.checked;
    data.enviar_convite = $('#modal-form').elements.enviar_convite.checked;
    await api(barber ? '/barbearia/barbeiros/' + barber.id : '/barbearia/barbeiros', { method: barber ? 'PUT' : 'POST', body: JSON.stringify(data) });
    await loadBarbers();
  });
}

async function removeBarber(id) {
  if (!confirm('Desativar este profissional?')) return;
  await api('/barbearia/barbeiros/' + id, { method: 'DELETE' });
  await loadBarbers();
  toast('Profissional desativado');
}

function customerFields(preset = {}, appointment = false, lookup = false) {
  const name = `<label>Nome do cliente<input name="cliente_nome" ${lookup ? 'id="appointment-customer-search" placeholder="Nome ou telefone para buscar" autocomplete="off"' : 'autocomplete="name"'} minlength="2" maxlength="160" value="${escapeHTML(preset.cliente_nome || '')}" required></label>`;
  const contacts = `<label>WhatsApp com DDD${appointment ? '<small id="appointment-phone-optional" class="hidden">Opcional</small>' : ''}<input name="cliente_telefone" type="tel" inputmode="tel" autocomplete="tel-national" maxlength="24" value="${escapeHTML(preset.cliente_telefone || '')}" placeholder="(00) 00000-0000" required></label><label>E-mail <small>Opcional</small><input name="cliente_email" type="email" autocomplete="email" value="${escapeHTML(preset.cliente_email || '')}" placeholder="cliente@email.com"></label>`;
  if (!appointment) return `<div class="grid2">${name}${contacts}</div>`;
  return `${name}${lookup ? '<div id="appointment-customer-results" class="appointment-options" aria-live="polite"></div>' : ''}
    <details class="cut-contact" open><summary hidden>Adicionar WhatsApp ou e-mail</summary><div class="grid2">${contacts}</div></details>`;
}

function customerPhone(value) {
  const digits = String(value || '').replace(/\D/g, '');
  return /^55\d{10,11}$/.test(digits) ? digits.slice(2) : digits;
}

function openCustomer() {
  fields(`${customerFields()}<p class="appointment-form-hint">O cadastro salva o contato para quando você quiser agendar.</p>`, 'Novo cliente', async (data) => {
    const customer = await api('/clientes', { method: 'POST', body: JSON.stringify({
      nome: data.cliente_nome,
      telefone: customerPhone(data.cliente_telefone),
      email: data.cliente_email.trim() || null
    }) });
    customerClients = [customer, ...customerClients];
    if (!$('#clientes').classList.contains('hidden')) {
      loadClients().catch(() => toast('Cliente salvo. Atualize a lista para conferir.'));
    }
  }, 'Cadastrar cliente');
}

function bindAppointmentSuggestions({ barberMode, searchClients }) {
  const form = $('#modal-form');
  const date = form.elements.appointment_date;
  const time = form.elements.appointment_time;
  const availability = $('#appointment-availability');
  let requestId = 0;
  const loadSlots = async () => {
    const current = ++requestId;
    if (form.elements.appointment_mode.value === 'realizado') return;
    if (date.value && date.value < shopDateTime().slice(0, 10)) {
      availability.innerHTML = '<button type="button" data-log-cut>Dia passado · Lançar corte feito</button>';
      return;
    }
    const selectedBarber = barberMode ? sessionContext.barbeiro_id : form.elements.barbeiro_id.value;
    const service = form.elements.servico_id.value;
    if (!date.value || !selectedBarber || !service) {
      availability.textContent = 'Escolha o dia, o profissional e o serviço para ver sugestões.';
      return;
    }
    availability.textContent = 'Consultando horários…';
    try {
      const params = new URLSearchParams({ data: date.value, barbeiro_id: selectedBarber, servico_id: service });
      const result = await api('/agendamentos/horarios-disponiveis?' + params);
      if (current !== requestId || !availability.isConnected) return;
      availability.innerHTML = result.horarios.map((hour) => `<button type="button" data-time="${escapeHTML(hour)}" aria-pressed="${hour === time.value}">${escapeHTML(hour)}</button>`).join('')
        || 'Nenhum horário sugerido. Escolha outro dia ou informe a hora manualmente.';
    } catch {
      if (current === requestId && availability.isConnected) {
        availability.textContent = 'Não foi possível consultar os horários. Você pode informar a hora manualmente.';
      }
    }
  };
  const syncTime = () => availability.querySelectorAll('button[data-time]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.time === time.value));
  });
  availability.onclick = (event) => {
    if (event.target.closest('[data-log-cut]')) {
      form.querySelector('[name="appointment_mode"][value="realizado"]').click();
      time.focus();
      return;
    }
    const button = event.target.closest('button[data-time]');
    if (!button) return;
    time.value = button.dataset.time;
    syncTime();
  };
  time.onchange = syncTime;
  [date, form.elements.servico_id, form.querySelector('select[name="barbeiro_id"]')]
    .forEach((control) => { control.onchange = loadSlots; });
  if (form.elements.appointment_mode.value !== 'realizado') loadSlots();
  if (!searchClients) return loadSlots;

  const search = $('#appointment-customer-search');
  const results = $('#appointment-customer-results');
  let clients;
  const render = () => {
    const query = normalizeSearch(search.value.trim());
    if (query.length < 2) { results.textContent = ''; return; }
    if (!clients) { results.textContent = 'Buscando clientes…'; return; }
    const match = clients.filter((client) => normalizeSearch(client.nome).includes(query)
      || (/\d/.test(query) && customerPhone(client.telefone).includes(customerPhone(query))));
    results.innerHTML = match.slice(0, 5).map((client) =>
      `<button type="button" data-customer="${Number(client.id)}"><b>${escapeHTML(client.nome)}</b><small>${escapeHTML(client.telefone || '')}</small></button>`
    ).join('') || 'Cliente novo. Confira o nome antes de salvar.';
  };
  let selectedContact = false;
  search.oninput = () => {
    if (selectedContact) {
      form.elements.cliente_telefone.value = '';
      form.elements.cliente_email.value = '';
      selectedContact = false;
    }
    render();
  };
  results.onclick = (event) => {
    const button = event.target.closest('button[data-customer]');
    if (!button) return;
    const client = clients.find((item) => Number(item.id) === Number(button.dataset.customer));
    form.elements.cliente_nome.value = client.nome || '';
    form.elements.cliente_telefone.value = client.telefone || '';
    form.elements.cliente_email.value = client.email || '';
    selectedContact = true;
    results.textContent = '';
    form.querySelector('.cut-contact').open = true;
    form.elements.cliente_nome.focus();
  };
  search.addEventListener('focus', async () => {
    try { clients = await api('/clientes'); render(); }
    catch { results.textContent = 'Busca indisponível. Digite o nome para continuar.'; }
  }, { once: true });
  return loadSlots;
}

function shopDateTime() {
  return new Date().toLocaleString('sv-SE', { timeZone: shopTimeZone }).replace(' ', 'T').slice(0, 16);
}

function finalPriceField() {
  return `<div class="final-price">
    <div class="price-heading"><label for="valor-final">Valor final</label>
      <button type="button" class="price-reset" hidden>Restaurar</button></div>
    <div class="price-box"><span aria-hidden="true">R$</span>
      <input id="valor-final" name="valor_final" aria-label="Valor final em reais" aria-describedby="price-feedback" type="text" inputmode="decimal" autocomplete="off" maxlength="16" required>
    </div>
    <small class="price-feedback" id="price-feedback" aria-live="polite"></small>
  </div>`;
}

// Compara em centavos e envia uma string decimal apenas se o total foi alterado.
function bindFinalPrice(base, onChange) {
  const input = $('#valor-final');
  const reset = $('.final-price .price-reset');
  const feedback = $('#price-feedback');
  let original;
  const format = cents => (cents / 100).toFixed(2).replace('.', ',');
  function read() {
    const raw = input.value.trim().replace(/^R\$\s*/i, '');
    const match = /^(\d{1,8})(?:[,.](\d{1,2}))?$/.exec(raw);
    return match ? Number(match[1]) * 100 + Number((match[2] || '').padEnd(2, '0')) : null;
  }
  function sync() {
    const cents = read();
    const error = 'Informe o valor em reais, por exemplo 30,00.';
    input.setCustomValidity(cents === null ? error : '');
    input.setAttribute('aria-invalid', String(cents === null && !!input.value));
    reset.hidden = cents === original || original === null;
    reset.textContent = original === null ? '' : `Restaurar ${money(original / 100)}`;
    const diff = original - cents;
    feedback.textContent = original === null ? 'Escolha um serviço.' : cents === null ? error :
      diff > 0 ? `Desconto de ${money(diff / 100)} · só neste atendimento.` :
      diff < 0 ? `Acréscimo de ${money(-diff / 100)} só neste atendimento.` :
      'Edite se o valor combinado foi diferente.';
    onChange?.(cents === null ? null : cents / 100, cents !== null && cents !== original);
  }
  function setPrice(price) {
    original = price == null ? null : Math.round(Number(price) * 100);
    input.value = original === null ? '' : format(original);
    sync();
  }
  input.addEventListener('focus', () => input.select());
  input.addEventListener('input', sync);
  input.addEventListener('blur', () => {
    const cents = read();
    if (cents !== null) input.value = format(cents);
  });
  reset.onclick = () => setPrice(original / 100);
  setPrice(base);
  return {
    setPrice, sync,
    apply(data) {
      const cents = read();
      if (cents === null) throw new Error('Confira o valor final do atendimento.');
      if (cents === original) delete data.valor_final;
      else data.valor_final = (cents / 100).toFixed(2);
    }
  };
}

function bindAppointmentMode(reloadSuggestions, initialDate, preset) {
  const form = $('#modal-form');
  form.classList.add('cut-editor');
  const date = form.elements.appointment_date;
  const time = form.elements.appointment_time;
  const payment = $('#past-appointment-payment');
  const receipt = form.elements.recebido_hoje;
  const shortcuts = form.querySelector('.cut-shortcuts');
  const servicePrice = () => services.find(service => String(service.id) === form.elements.servico_id.value)?.preco;
  const values = { agendado: [initialDate, ''] };
  let previous = 'agendado';
  const today = () => shopDateTime().slice(0, 10);
  const yesterday = () => isoDate(addDays(new Date(today() + 'T12:00:00'), -1));
  function syncDay() {
    const completed = form.elements.appointment_mode.value === 'realizado';
    const shopDay = today();
    const day = date.value === shopDay ? 'today' : date.value === yesterday() ? 'yesterday' : 'custom';
    shortcuts.querySelectorAll('button').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.day === day)));
    const pending = form.elements.forma_pagamento.value === 'pendente';
    const past = date.value && date.value < shopDay;
    receipt.disabled = !completed || !past || pending;
    receipt.closest('.cut-receipt').hidden = receipt.disabled;
    const stamp = date.value ? date.value.split('-').reverse().join('/') : '';
    receipt.options[0].textContent = `No dia do corte · ${stamp}`;
    const note = payment.querySelector('.payment-note');
    note.textContent = pending ? 'Fica em A receber até registrar o pagamento.' :
      past && receipt.value !== 'true' ? `Entra no Caixa de ${stamp}.` : 'Entra no Caixa de hoje.';
    $('#appointment-past-time-hint').hidden = !completed || !date.value || date.value <= shopDay;
  }
  const price = bindFinalPrice(servicePrice());
  form.elements.servico_id.addEventListener('change', () => price.setPrice(servicePrice()));
  shortcuts.onclick = event => {
    const button = event.target.closest('[data-day]');
    if (!button) return;
    if (button.dataset.day === 'custom') {
      date.focus();
      try { date.showPicker?.(); } catch { /* A edição nativa permanece disponível. */ }
      return;
    }
    date.value = button.dataset.day === 'today' ? today() : yesterday();
    date.dispatchEvent(new Event('change'));
  };
  date.addEventListener('change', () => {
    receipt.value = 'false';
    syncDay();
  });
  receipt.addEventListener('change', syncDay);
  payment.querySelectorAll('[name="forma_pagamento"]').forEach(radio => radio.addEventListener('change', syncDay));
  function changeMode() {
    values[previous] = [date.value, time.value];
    previous = form.elements.appointment_mode.value;
    const completed = previous === 'realizado';
    form.classList.toggle('is-completed', completed);
    const shopDay = today();
    if (completed) date.max = shopDay;
    else date.removeAttribute('max');
    if (completed && date.value && date.value < shopDay) values.realizado = [date.value, time.value];
    [date.value, time.value] = values[previous] || [initialDate <= shopDay ? initialDate : shopDay, ''];
    if (!completed && date.value < shopDay) { date.value = shopDay; time.value = ''; }
    shortcuts.hidden = !completed;
    $('#appointment-suggestions').classList.toggle('hidden', completed);
    $('#appointment-phone-optional').classList.toggle('hidden', !completed);
    form.elements.cliente_telefone.required = !completed;
    const contacts = form.querySelector('.cut-contact');
    contacts.open = !completed || Boolean(form.elements.cliente_telefone.value || form.elements.cliente_email.value);
    contacts.querySelector('summary').hidden = !completed;
    payment.classList.toggle('hidden', !completed);
    payment.disabled = !completed;
    $('#appointment-customer-hint').hidden = completed;
    $('#modal-submit').textContent = completed ? 'Lançar corte' : 'Salvar agendamento';
    $('#modal-title').textContent = completed ? (preset.clip ? 'Revisar corte com o Clip' : 'Lançar corte') : 'Novo agendamento';
    $('#modal-error').textContent = '';
    syncDay();
    reloadSuggestions();
  }
  form.querySelectorAll('[name="appointment_mode"]').forEach(option => option.addEventListener('change', changeMode));
  if (preset.completed) changeMode();
  return { syncDay, price, servicePrice };
}


function openAppointment(id = null, preset = {}) {
  const barberMode = sessionContext?.perfil === 'barbeiro';
  const active = barbers.filter((barber) => barber.ativo);
  if (!active.length) return toast('Cadastre um barbeiro primeiro.');
  if (!services.length) return toast('Cadastre um serviço primeiro.');
  const appointment = id ? appointmentCache.get(Number(id)) : null;
  if (id && !appointment) return toast('Agendamento não encontrado. Atualize a agenda e tente novamente.');
  const selectedBarber = barberMode ? sessionContext.barbeiro_id : appointment?.barbeiro_id || $('#agenda-barber').value;
  const barberOptions = active.map((item) => `<option value="${item.id}"${Number(item.id) === Number(selectedBarber) ? ' selected' : ''}>${escapeHTML(item.nome)}</option>`).join('');
  const serviceOptions = services.map((service) => `<option value="${service.id}"${Number(service.id) === Number(appointment?.servico_id) ? ' selected' : ''}>${escapeHTML(service.nome)} · ${money(service.preco)}</option>`).join('');
  const barberField = `<label>Profissional<select name="barbeiro_id" required${barberMode ? ' disabled' : ''}>${barberOptions}</select>${barberMode ? `<input name="barbeiro_id" type="hidden" value="${sessionContext.barbeiro_id}"><small>O atendimento fica no seu nome.</small>` : ''}</label>`;
  if (appointment) {
    const dateValue = new Date(appointment.data_hora).toLocaleString('sv-SE').slice(0, 16).replace(' ', 'T');
    const ownerFields = `<div class="appointment-edit-notice"><b>Editar agendamento #${String(appointment.id).padStart(4, '0')}</b><span>${escapeHTML(appointment.cliente_nome)} · ${escapeHTML(appointment.servico)}</span><small>Alterações de horário ou profissional geram um novo aviso.</small></div><div class="grid2"><label>Cliente<input name="cliente_nome" value="${escapeHTML(appointment.cliente_nome || '')}" required></label><label>Telefone<input name="cliente_telefone" type="tel" value="${escapeHTML(appointment.cliente_telefone || '')}"></label><label>E-mail do cliente<input name="cliente_email" type="email" value="${escapeHTML(appointment.cliente_email || '')}" placeholder="cliente@email.com"></label>${barberField}<label>Data e hora<input name="data_hora" type="datetime-local" value="${dateValue}" required></label><label>Serviço<select name="servico_id" required>${serviceOptions}</select></label></div><label>Observações<textarea name="observacoes" maxlength="500" rows="3" placeholder="Preferências ou informações importantes">${escapeHTML(appointment.observacoes || '')}</textarea></label>`;
    const barberFields = `<div class="appointment-edit-notice"><b>Reagendar #${String(appointment.id).padStart(4, '0')}</b><span>${escapeHTML(appointment.cliente_nome)} · ${escapeHTML(appointment.servico)}</span><small>Você pode alterar somente o horário e as observações deste atendimento.</small></div><div class="grid2">${barberField}<label>Nova data e hora<input name="data_hora" type="datetime-local" value="${dateValue}" required></label></div><label>Observações<textarea name="observacoes" maxlength="500" rows="3" placeholder="Preferências ou informações importantes">${escapeHTML(appointment.observacoes || '')}</textarea></label>`;
    fields(barberMode ? barberFields : ownerFields, barberMode ? 'Reagendar atendimento' : 'Editar agendamento', async (data) => {
      data.barbeiro_id = Number(data.barbeiro_id);
      if (!barberMode) {
        data.servico_id = Number(data.servico_id);
        data.cliente_email = data.cliente_email.trim() || null;
      }
      await api('/agendamentos/' + appointment.id, { method: 'PUT', body: JSON.stringify(data) });
      if (!$('#agenda').classList.contains('hidden')) $('#agenda-date').value = data.data_hora.slice(0, 10);
      refreshAfterAppointment('Agendamento atualizado');
    });
    return;
  }
  const agendaDate = $('#agenda').classList.contains('hidden') ? '' : $('#agenda-date').value;
  const today = shopDateTime().slice(0, 10);
  const date = preset.date || agendaDate || today;
  if (date < today) preset = { ...preset, completed: true };
  let editor;
  const searchClients = !barberMode && !preset.cliente_nome;
  fields(`<fieldset class="appointment-mode"><legend>O que você quer fazer?</legend>
      <div class="appointment-mode-options">
        <label><input type="radio" name="appointment_mode" value="agendado" checked><span>Agendar horário</span></label>
        <label><input type="radio" name="appointment_mode" value="realizado"><span>Lançar corte feito</span></label>
      </div>
    </fieldset>
    <div class="grid2 cut-service">${barberField}<label>Serviço<select name="servico_id" required>${serviceOptions}</select></label></div>
    <div class="cut-when">
      <div class="cut-shortcuts" role="group" aria-label="Dia do atendimento" hidden>
        <button type="button" data-day="today">Hoje</button>
        <button type="button" data-day="yesterday">Ontem</button>
        <button type="button" data-day="custom">Outra data</button>
      </div>
      <div class="grid2 cut-datetime"><label>Dia<input name="appointment_date" type="date" value="${escapeHTML(date)}" required></label><label>Hora<input name="appointment_time" type="time" required></label></div>
    </div>
    <div id="appointment-suggestions" class="appointment-form-hint">Horários sugeridos<div id="appointment-availability" class="appointment-options" role="status"></div></div>
    <p id="appointment-past-time-hint" class="appointment-form-hint" hidden>Escolha hoje ou um dia anterior.</p>
    <fieldset class="appointment-customer"><legend>Cliente</legend>
      ${customerFields(preset, true, searchClients)}<p id="appointment-customer-hint" class="appointment-form-hint">Salvaremos o contato. Se houver e-mail, enviaremos a confirmação.</p>
    </fieldset>
    <fieldset id="past-appointment-payment" class="hidden" disabled>
      ${finalPriceField()}
      ${paymentOptions({ allowPending: true })}
      <div class="cut-receipt" hidden><label>Quando recebeu?<select name="recebido_hoje" disabled><option value="false">No dia do corte</option><option value="true">Hoje</option></select></label></div>
      <p class="payment-note" aria-live="polite"></p>
    </fieldset>
    <details class="appointment-notes"><summary>Adicionar observações</summary><label>Observações<textarea name="observacoes" maxlength="500" rows="2"></textarea></label></details>`, 'Novo agendamento', async (data) => {
    const completed = data.appointment_mode === 'realizado';
    if (!completed && data.appointment_date < shopDateTime().slice(0, 10)) {
      $('#appointment-availability').scrollIntoView({ block: 'center' });
      throw new Error('Para um dia passado, escolha “Lançar corte feito”.');
    }
    data.cliente_nome = data.cliente_nome.trim();
    delete data.appointment_mode;
    if (data.cliente_nome.length < 2 || /^[\d\s()+.-]+$/.test(data.cliente_nome)) throw new Error('Selecione um cliente ou informe o nome.');
    if (completed) {
      editor.price.apply(data);
      if ('recebido_hoje' in data) data.recebido_hoje = data.recebido_hoje === 'true';
    }
    data.barbeiro_id = Number(data.barbeiro_id);
    data.servico_id = Number(data.servico_id);
    data.cliente_email = data.cliente_email.trim() || null;
    data.data_hora = data.appointment_date + 'T' + data.appointment_time;
    delete data.appointment_date;
    delete data.appointment_time;
    if ((!completed || data.cliente_telefone.trim()) && !/^\d{10,11}$/.test(customerPhone(data.cliente_telefone))) {
      throw new Error('Informe um telefone com DDD e 10 ou 11 dígitos.');
    }
    if (completed && data.data_hora > shopDateTime()) throw new Error('Informe a data e a hora em que o corte já aconteceu.');
    await api(completed ? '/agendamentos/realizados' : '/agendamentos', { method: 'POST', body: JSON.stringify(data) });
    if (preset.clip && completed) {
      window.ClipUI?.saved(data.cliente_nome);
      if (!$('#financeiro').classList.contains('hidden')) void loadFinance().catch(() => toast('Atualize o Financeiro.'));
      if (!$('#caixa').classList.contains('hidden')) void loadCash().catch(() => toast('Atualize o Caixa.'));
    }
    const agendaVisible = !$('#agenda').classList.contains('hidden');
    if (agendaVisible) $('#agenda-date').value = data.data_hora.slice(0, 10);
    return refreshAfterAppointment(completed ? 'Corte lançado como concluído' : 'Agendamento salvo');
  }, 'Salvar agendamento');
  const completed = $('#modal-form [name="appointment_mode"][value="realizado"]');
  if (preset.completed) completed.checked = true;
  editor = bindAppointmentMode(bindAppointmentSuggestions({ barberMode, searchClients }), date, preset);
  if (preset.clip) {
    const form = $('#modal-form');
    $('#modal-title').textContent = 'Revisar corte com o Clip';
    for (const [key, value] of [['servico_id', preset.service], ['barbeiro_id', preset.barber]]) {
      if (barberMode && key === 'barbeiro_id') continue;
      const select = form.querySelector('select[name="' + key + '"]');
      select.add(new Option('Selecione', ''), 0);
      select.value = value ? String(value) : '';
    }
    form.elements.appointment_time.value = preset.hour || '';
    form.elements.forma_pagamento.value = preset.payment || '';
    editor.price.setPrice(editor.servicePrice());
    editor.syncDay();
  }
}

async function updateAppointmentStatus(id, status, successMessage) {
  await api('/agendamentos/' + id, { method: 'PUT', body: JSON.stringify({ status }) });
  await refreshAfterAppointment(successMessage);
}

async function refreshAfterAppointment(successMessage) {
  const updates = [loadDashboard()];
  if (!$('#agenda').classList.contains('hidden')) updates.push(loadAppointments());
  const results = await Promise.allSettled(updates);
  const message = results.some((result) => result.status === 'rejected')
    ? `${successMessage}. Atualize a página se a agenda ainda mostrar o estado anterior.`
    : successMessage;
  toast(message);
  return message;
}

async function runAppointmentAction(id, handler) {
  if (!Number.isInteger(id) || id < 1 || pendingAppointmentActions.has(id) || $('#confirm-modal[open]')) return;
  const origin = document.activeElement;
  const buttons = () => $$(`.appointment-action[data-id="${id}"]`);
  pendingAppointmentActions.add(id);
  buttons().forEach((button) => { button.disabled = true; });
  try {
    await handler(id);
  } catch (error) {
    toast(error.message || 'Não foi possível atualizar o agendamento. Tente novamente.');
  } finally {
    pendingAppointmentActions.delete(id);
    buttons().forEach((button) => { button.disabled = false; });
    if (origin?.isConnected && document.activeElement === document.body) origin.focus({ preventScroll: true });
  }
}

async function confirmAppointment(id) {
  if (!await confirmAction({
    title: 'Confirmar este horário?',
    message: 'O horário ficará marcado como confirmado. Isso ainda não conclui o atendimento.',
    confirmLabel: 'Confirmar horário',
    cancelLabel: 'Voltar',
    tone: 'success'
  })) return;
  await updateAppointmentStatus(id, 'confirmado', 'Horário confirmado');
}

async function markNoShow(id) {
  if (!await confirmAction({
    title: 'Cliente não compareceu?',
    message: 'O horário será encerrado sem contar visita ou faturamento. Depois você poderá apagá-lo da agenda.',
    confirmLabel: 'Marcar que não veio',
    cancelLabel: 'Voltar',
    tone: 'danger'
  })) return;
  await updateAppointmentStatus(id, 'nao_compareceu', 'Marcado como não compareceu');
}

function confirmAction({ title = 'Confirmar ação', message = '', confirmLabel = 'Confirmar', cancelLabel = 'Cancelar', tone = 'danger' } = {}) {
  if ($('#confirm-modal')) return Promise.resolve(false);
  const dialog = document.createElement('dialog');
  dialog.id = 'confirm-modal';
  dialog.setAttribute('aria-labelledby', 'confirm-modal-title');
  dialog.setAttribute('aria-describedby', 'confirm-modal-message');
  dialog.innerHTML = `<form method="dialog" class="confirm-modal-form">
    <div class="confirm-modal-icon" aria-hidden="true">!</div>
    <div class="confirm-modal-copy"><h2 id="confirm-modal-title"></h2><p id="confirm-modal-message"></p></div>
    <div class="confirm-modal-actions"><button type="submit" value="back" class="button button-ghost" data-confirm-cancel autofocus></button><button type="submit" value="yes" class="button button-primary" data-confirm-ok></button></div>
  </form>`;
  document.body.appendChild(dialog);
  const ok = dialog.querySelector('[data-confirm-ok]');
  const cancel = dialog.querySelector('[data-confirm-cancel]');
  const icon = dialog.querySelector('.confirm-modal-icon');
  dialog.querySelector('#confirm-modal-title').textContent = title;
  dialog.querySelector('#confirm-modal-message').textContent = message;
  ok.textContent = confirmLabel;
  cancel.textContent = cancelLabel;
  icon.className = `confirm-modal-icon ${tone}`;
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => {
      const confirmed = dialog.returnValue === 'yes';
      dialog.remove();
      resolve(confirmed);
    }, { once: true });
    dialog.showModal();
  });
}

function paymentIcon(method) {
  return `<span class="payment-icon payment-icon--${method}"><img src="/assets/payments/${method}.svg" alt="" width="24" height="24"></span>`;
}

function paymentOptions({ allowPending = false, current } = {}) {
  const options = recordedPaymentMethods.map((method) => `
    <label class="payment-option">
      <input type="radio" name="forma_pagamento" value="${method}"${method === current ? ' checked' : ''} required>
      <span class="payment-tile">
        ${paymentIcon(method)}
        <strong>${paymentMethods[method]}</strong>
        <span class="payment-check" aria-hidden="true"></span>
      </span>
    </label>`).join('');
  const pending = allowPending ? `
    <label class="payment-option payment-option-pending">
      <input type="radio" name="forma_pagamento" value="pendente" required>
      <span class="payment-tile">
        <span class="payment-icon" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/></svg></span>
        <span><strong>Ainda não pagou</strong><small>Manter em A receber</small></span>
        <span class="payment-check" aria-hidden="true"></span>
      </span>
    </label>` : '';
  return `<fieldset class="payment-methods"><legend>${allowPending ? 'Como o cliente pagou?' : 'Forma de pagamento'}</legend><div class="payment-options">${options}${pending}</div></fieldset>`;
}

function paymentSummary(appointment) {
  const initials = (appointment.cliente_nome || '').trim().split(/\s+/).slice(0, 2)
    .map(part => Array.from(part)[0]).join('').toUpperCase();
  return `<div class="payment-summary" data-initials="${escapeHTML(initials)}">
    <div class="payment-summary-client"><span>Atendimento</span><strong>${escapeHTML(appointment.cliente_nome)}</strong><small>${escapeHTML(appointment.servico)}</small></div>
    <div class="payment-summary-amount"><span>Valor atual</span><strong>${money(appointment.preco)}</strong></div>
  </div>`;
}

async function concludeAppointment(id) {
  const appointment = appointmentCache.get(id);
  if (!appointment) return toast('Agendamento não encontrado. Atualize a agenda.');
  let price;
  fields(`${paymentSummary(appointment)}
    ${finalPriceField()}
    ${paymentOptions({ allowPending: true })}
    <p class="payment-note" id="payment-destination" aria-live="polite">Escolha uma opção para concluir.</p>`,
  'Concluir atendimento', async (data) => {
    price.apply(data);
    const result = await api('/agendamentos/' + id + '/concluir', { method: 'PATCH', body: JSON.stringify(data) });
    const saved = result.agendamento;
    const status = saved.pagamento_pendente ? 'Pagamento pendente' : paymentMethods[saved.forma_pagamento];
    return refreshAfterAppointment(`Atendimento concluído · ${status}`);
  }, 'Registrar e concluir');
  const form = $('#modal-form');
  form.classList.add('payment-editor');
  price = bindFinalPrice(appointment.preco, amount => {
    const method = form.elements.forma_pagamento.value;
    const pending = method === 'pendente';
    $('#modal-submit').textContent = pending ? 'Concluir com pagamento pendente' : 'Registrar e concluir';
    $('#payment-destination').textContent = amount === null ? 'Confira o valor final.' : pending
      ? `${money(amount)} em A receber. Nada entra no Caixa agora.`
      : method ? `${paymentMethods[method]} · ${money(amount)} no Caixa de hoje.` : 'Escolha uma opção para concluir.';
  });
  form.querySelectorAll('[name="forma_pagamento"]').forEach(option => option.addEventListener('change', price.sync));
}

function openPayment(id, fromCash) {
  const appointment = (fromCash ? cashAppointments : appointmentCache).get(id);
  if (!appointment) return toast('Atendimento não encontrado. Atualize a lista.');
  if ($('#modal').open) return;
  const current = recordedPaymentMethods.includes(appointment.forma_pagamento) ? appointment.forma_pagamento : null;
  let price;
  const title = current ? 'Corrigir pagamento' : 'Registrar pagamento';
  const status = appointment.pagamento_pendente ? 'Pagamento pendente' : paymentMethods[current] || 'Pagamento sem registro';
  fields(`${paymentSummary(appointment)}
    <p class="payment-current">Situação atual <strong>${status}</strong></p>
    ${finalPriceField()}
    ${paymentOptions({ current })}
    ${current ? '<div id="payment-reason" hidden><label>Motivo da correção<textarea name="motivo" rows="2" maxlength="240" disabled></textarea></label></div>' : ''}
    <details class="payment-history">
      <summary>Histórico de pagamento</summary>
      <div class="payment-history-content" aria-live="polite"></div>
    </details>`, title, async (data) => {
    price.apply(data);
    if (current === data.forma_pagamento && !data.valor_final) throw new Error('Altere o valor ou a forma de pagamento.');
    if (current && !data.motivo?.trim()) throw new Error('Informe o motivo da correção.');
    await api('/agendamentos/' + id + '/pagamento', { method: 'PATCH', body: JSON.stringify(data) });
    if (fromCash) {
      await loadCash();
      requestAnimationFrame(() => {
        const rowAction = $('#caixa [data-action="appointment-payment"][data-id="' + id + '"]');
        if (!$('#caixa').classList.contains('hidden')) (rowAction || $('#cash-received-title')).focus({ preventScroll: Boolean(current) });
      });
      return current ? 'Pagamento corrigido' : 'Pagamento registrado';
    }
    return refreshAfterAppointment(current ? 'Pagamento corrigido' : 'Pagamento registrado');
  }, current ? 'Salvar correção' : 'Registrar pagamento');
  const form = $('#modal-form');
  form.classList.add('payment-editor');
  price = bindFinalPrice(appointment.preco, (_, changedValue) => {
    if (!current) return;
    const reason = $('#payment-reason');
    const input = reason.querySelector('textarea');
    const changed = changedValue || form.elements.forma_pagamento.value !== current;
    reason.hidden = !changed;
    input.disabled = !changed;
    input.required = changed;
  });
  form.querySelectorAll('[name="forma_pagamento"]').forEach(option => option.addEventListener('change', price.sync));
  const history = form.querySelector('.payment-history');
  history.addEventListener('toggle', () => {
    if (history.open && !history.dataset.loaded) loadPaymentHistory(id, history);
  });
}

async function loadPaymentHistory(id, history) {
  const content = history.querySelector('.payment-history-content');
  history.dataset.loaded = 'true';
  content.textContent = 'Carregando histórico…';
  try {
    const result = await api('/agendamentos/' + id + '/pagamento/historico');
    const events = result.historico || [];
    if (!events.length) {
      content.textContent = 'Nenhuma atualização registrada.';
      return;
    }
    content.innerHTML = `<ol>${events.map((event) => {
      const previous = paymentMethods[event.forma_anterior] || 'Sem registro';
      const next = paymentMethods[event.forma_nova] || 'Pagamento pendente';
      const description = event.acao === 'corrigido' && previous !== next ? `${previous} → ${next}` : next;
      const adjustment = event.valor_anterior != null && event.valor_novo != null && Number(event.valor_anterior) !== Number(event.valor_novo)
        ? `<small>${money(event.valor_anterior)} → ${money(event.valor_novo)}</small>` : '';
      const stamp = new Date(event.criado_em).toLocaleString('pt-BR', {
        timeZone: shopTimeZone, dateStyle: 'short', timeStyle: 'short'
      });
      return `<li><strong>${description}</strong>${adjustment}<small>${escapeHTML(event.usuario_nome || 'Usuário')} · ${stamp}</small>${event.motivo ? `<p>${escapeHTML(event.motivo)}</p>` : ''}</li>`;
    }).join('')}</ol>`;
  } catch {
    delete history.dataset.loaded;
    content.innerHTML = '<p>Não foi possível carregar o histórico.</p><button type="button" class="button button-outline">Tentar novamente</button>';
    content.querySelector('button').onclick = () => loadPaymentHistory(id, history);
  }
}

async function cancelAppointment(id) {
  const appointment = appointmentCache.get(id);
  const time = appointment && new Date(appointment.data_hora).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
  if (!await confirmAction({
    title: 'Cancelar este horário?',
    message: appointment ? `${appointment.cliente_nome} · ${time}. O horário voltará a ficar disponível.` : 'O horário voltará a ficar disponível.',
    confirmLabel: 'Cancelar horário',
    cancelLabel: 'Manter horário'
  })) return;
  await api('/agendamentos/' + id, { method: 'DELETE' });
  await refreshAfterAppointment('Agendamento cancelado');
}

async function removeAppointment(id) {
  const appointment = appointmentCache.get(Number(id));
  const completed = ['concluido', 'realizado'].includes(appointment?.status);
  const message = completed
    ? 'O atendimento será removido definitivamente da agenda e deixará de contar nos relatórios financeiros. O histórico de visitas do cliente não será alterado.'
    : 'O agendamento será removido definitivamente da agenda.';
  if (!await confirmAction({ title: completed ? 'Apagar atendimento concluído?' : 'Apagar agendamento?', message, confirmLabel: 'Apagar', cancelLabel: 'Voltar' })) return;
  await api('/agendamentos/' + id + '/remover', { method: 'DELETE' });
  await refreshAfterAppointment('Agendamento apagado');
}

async function loadProducts() {
  products = await api('/produtos');
  $('#product-grid').innerHTML = products.map((product) => `<article><span class="badge">${product.quantidade_estoque} em estoque</span><h3>${escapeHTML(product.nome)}</h3><strong>${money(product.preco)}</strong><p>Custo: ${money(product.custo_unitario)}</p><footer><button class="link" type="button" data-action="edit-product" data-id="${product.id}">Editar</button><button class="danger" type="button" data-action="remove-product" data-id="${product.id}">Excluir</button></footer></article>`).join('') || '<p class="empty">Nenhum produto cadastrado.</p>';
}

$('#service-grid').addEventListener('error', (event) => {
  if (event.target.matches('.service-admin-photo img')) event.target.remove();
}, true);

async function loadServices() {
  services = await api('/servicos');
  $('#service-grid').innerHTML = services.map((service) => `<article class="media-card"><div class="admin-card-photo service-admin-photo">${service.imagem_url && service.imagem_url !== '/assets/cortaflow-icon-default.png' ? `<img src="${escapeHTML(service.imagem_url)}" alt="${escapeHTML(service.nome)}" loading="lazy">` : ''}</div><div class="admin-card-body"><span class="badge">${service.duracao_minutos} minutos</span><h3>${escapeHTML(service.nome)}</h3>${service.descricao ? `<p>${escapeHTML(service.descricao)}</p>` : ''}<strong>${money(service.preco)}</strong><footer><button class="link" type="button" data-action="edit-service" data-id="${service.id}">Editar</button><button class="danger" type="button" data-action="remove-service" data-id="${service.id}">Desativar</button></footer></div></article>`).join('') || '<p class="empty">Cadastre o primeiro serviço oferecido pela barbearia.</p>';
}

function openService(id) {
  const service = id ? services.find((item) => item.id === id) : null;
  if (id && !service) return toast('Serviço não encontrado.');
  const value = (key, fallback = '') => escapeHTML(service?.[key] ?? fallback);
  fields(`<label>Nome do serviço<input name="nome" value="${value('nome')}" required></label><label>Descrição<input name="descricao" value="${value('descricao')}" placeholder="Ex.: corte com acabamento"></label>${imageUploadField('imagem_url', service?.imagem_url || '', 'Foto do corte ou serviço')}<div class="grid2"><label>Duração (minutos)<input name="duracao_minutos" type="number" min="10" max="480" value="${value('duracao_minutos', 30)}" required></label><label>Preço<input name="preco" type="number" min="0" step=".01" value="${value('preco', 45)}" required></label></div>`, service ? 'Editar serviço' : 'Novo serviço', async (data) => {
    const file = data.imagem_url_arquivo;
    delete data.imagem_url_arquivo;
    if (file?.size) data.imagem_url = await uploadImage(file);
    data.duracao_minutos = Number(data.duracao_minutos);
    data.preco = Number(data.preco);
    await api(service ? '/servicos/' + service.id : '/servicos', { method: service ? 'PUT' : 'POST', body: JSON.stringify(data) });
    await loadServices();
  });
}

async function removeService(id) {
  if (!confirm('Desativar este serviço? Ele deixará de aparecer para novos clientes.')) return;
  await api('/servicos/' + id, { method: 'DELETE' });
  await loadServices();
  toast('Serviço desativado');
}

function openProduct(id = null) {
  const product = id ? products.find((item) => item.id === id) : null;
  if (id && !product) return toast('Produto não encontrado.');
  const value = (key, fallback = '') => escapeHTML(product?.[key] ?? fallback);
  fields(`<label>Produto<input name="nome" value="${value('nome')}" required></label><div class="grid2"><label>Preço de venda<input name="preco" type="number" min="0" step=".01" value="${value('preco')}" required><small>Valor cobrado do cliente.</small></label><label>Custo unitário<input name="custo_unitario" type="number" min="0" step=".01" value="${value('custo_unitario', 0)}" required><small>Quanto a barbearia paga pelo item.</small></label><label>Estoque<input name="quantidade_estoque" type="number" min="0" value="${value('quantidade_estoque', 0)}" required></label></div>`, product ? 'Editar produto' : 'Novo produto', async (data) => {
    data.preco = Number(data.preco);
    data.custo_unitario = Number(data.custo_unitario);
    data.quantidade_estoque = Number(data.quantidade_estoque);
    await api(product ? '/produtos/' + product.id : '/produtos', { method: product ? 'PUT' : 'POST', body: JSON.stringify(data) });
    await loadProducts();
  });
}

function applyAccessMode() {
  const barberMode = sessionContext?.perfil === 'barbeiro';
  document.body.classList.toggle('barber-session', barberMode);
  $$('.owner-only').forEach((element) => element.classList.toggle('hidden', barberMode));
  $$('.nav-label, #public-booking-link, .quick-actions, .professional-filter-wrap').forEach((element) => element.classList.toggle('hidden', barberMode));
  $('#barber-account-form').classList.toggle('hidden', !barberMode);
  $$('nav button[data-view]').forEach((button) => {
    button.classList.toggle('hidden', barberMode && !['dashboard', 'agenda', 'caixa', 'relatorios', 'conta'].includes(button.dataset.view));
  });
  if (barberMode) {
    $('#cash-description').textContent = 'Seus recebimentos do dia e suas pendências de todas as datas.';
    $('#metric-revenue-label').textContent = 'MEU FATURAMENTO HOJE';
    $('#metric-revenue-note').textContent = 'somente meus serviços realizados';
    $('#metric-team-label').textContent = 'MINHA COMISSÃO HOJE';
    $('#metric-team-note').textContent = 'calculada somente nos meus serviços';
    $('#report-total-label').textContent = 'Meu faturamento bruto';
    $('#report-ticket-label').textContent = 'Minha comissão';
    $('#report-details').classList.add('hidden');
  }
}

async function loadBarberSelf() {
  const profile = await api('/barbeiro/me');
  const form = $('#barber-account-form');
  ['nome', 'cargo', 'notification_email', 'telefone', 'whatsapp', 'foto_url'].forEach((name) => {
    form.elements[name].value = profile[name] || '';
  });
  $('#barber-account-photo-preview').src = profile.foto_url || '/assets/favicon-cortaflow-transparent.png';
  return profile;
}

async function saveBarberSelf(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('button[type="submit"]');
  const data = Object.fromEntries(new FormData(form));
  data.notification_email = data.notification_email.trim() || null;
  submit.disabled = true;
  $('#barber-account-error').textContent = '';
  try {
    const file = $('#barber-account-photo-file').files?.[0];
    if (file) data.foto_url = await uploadImage(file);
    const profile = await api('/barbeiro/me', { method: 'PUT', body: JSON.stringify(data) });
    form.elements.foto_url.value = profile.foto_url || '';
    $('#barber-account-photo-preview').src = profile.foto_url || '/assets/favicon-cortaflow-transparent.png';
    $('#barber-account-photo-file').value = '';
    toast('Seus dados foram atualizados');
  } catch (error) {
    $('#barber-account-error').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

Object.assign(window, { openBarber, openService, openProduct });

async function removeProduct(id) {
  if (!confirm('Excluir produto?')) return;
  await api('/produtos/' + id, { method: 'DELETE' });
  await loadProducts();
  toast('Produto excluído');
}

const reportMonths = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho', 'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'];
const expenseCategories = {
  aluguel: 'Aluguel', agua: 'Água', energia: 'Energia', internet: 'Internet',
  materiais: 'Materiais', marketing: 'Marketing', manutencao: 'Manutenção',
  impostos: 'Impostos', outros: 'Outros'
};

function setupFinanceFilters() {
  const now = new Date(shopDateTime().slice(0, 10) + 'T12:00:00');
  const period = $('#finance-period').value;
  const range = period === 'personalizado' || period === 'semana';
  const initializing = !$('#finance-month').options.length;
  if (period === 'semana' || initializing) {
    const monday = addDays(startOfWeek(now), -7);
    $('#finance-start').value = isoDate(monday);
    $('#finance-end').value = isoDate(addDays(monday, 5));
  }
  if (initializing) {
    $('#finance-month').innerHTML = reportMonths.map((name, index) => `<option value="${index + 1}">${name}</option>`).join('');
    $('#finance-year').innerHTML = Array.from({ length: 7 }, (_, index) => now.getFullYear() - index).map((year) => `<option value="${year}">${year}</option>`).join('');
    $('#finance-month').value = String(now.getMonth() + 1);
    $('#finance-year').value = String(now.getFullYear());
    const refresh = () => loadFinance().catch((error) => toast(error.message));
    for (const id of ['finance-period', 'finance-month', 'finance-year', 'finance-barber']) {
      $('#' + id).onchange = refresh;
    }
    for (const id of ['finance-start', 'finance-end']) {
      $('#' + id).oninput = () => {
        $('#finance-period').value = 'personalizado';
        refresh();
      };
    }
  }
  const barberSelect = $('#finance-barber');
  const selectedBarber = barberSelect.value;
  const activeBarbers = barbers.filter((barber) => barber.ativo);
  barberSelect.innerHTML = '<option value="">Toda a equipe</option>' + activeBarbers
    .map((barber) => `<option value="${barber.id}">${escapeHTML(barber.nome)}</option>`).join('');
  barberSelect.value = activeBarbers.some((barber) => String(barber.id) === selectedBarber) ? selectedBarber : '';
  $('#finance-month-wrap').classList.toggle('hidden', period !== 'mensal');
  $('#finance-year-wrap').classList.toggle('hidden', range);
  $('#finance-start-wrap').classList.toggle('hidden', !range);
  $('#finance-end-wrap').classList.toggle('hidden', !range);
}

// The API uses an exclusive end date. Sum the rows in cents before drawing either series.
function financialSeries(result) {
  if (!result.inicio || !result.fim) return [];
  const start = new Date(result.inicio.slice(0, 10) + 'T12:00:00');
  const end = new Date(result.fim.slice(0, 10) + 'T12:00:00');
  const monthly = result.periodo === 'anual' || addDays(start, 62) < end;
  const key = date => date.slice(0, monthly ? 7 : 10);
  const totals = new Map();
  const add = (date, field, amount) => {
    if (!date) return;
    const bucket = key(date);
    const point = totals.get(bucket) || {sales:0, spend:0};
    point[field] += Math.round(Number(amount || 0) * 100);
    totals.set(bucket, point);
  };
  for (const row of result.atendimentos_detalhes || []) add(row.data_hora, 'sales', row.preco);
  for (const row of result.vendas_detalhes || []) add(row.data_hora || row.criado_em, 'sales', row.total_venda);
  for (const row of result.despesas || []) add(row.data, 'spend', row.valor);
  const points = [];
  const today = key(shopDateTime());
  const multipleYears = start.getFullYear() !== addDays(end,-1).getFullYear();
  for (const date = new Date(start); date < end;) {
    const stamp = isoDate(date);
    const bucket = key(stamp);
    const row = totals.get(bucket);
    if (bucket <= today || row) {
      const month = reportMonths[date.getMonth()].slice(0,3);
      const year = stamp.slice(2,4);
      const label = monthly ? month + (multipleYears ? '/' + year : '')
        : result.periodo === 'mensal' ? stamp.slice(8) : stamp.slice(8) + '/' + stamp.slice(5,7);
      points.push({label, date: monthly ? month + ' ' + stamp.slice(0,4) : date.toLocaleDateString('pt-BR'),
        sales: (row?.sales || 0) / 100, spend: (row?.spend || 0) / 100});
    }
    if (monthly) date.setMonth(date.getMonth()+1, 1);
    else date.setDate(date.getDate()+1);
  }
  return points;
}

function renderFinanceCharts(result) {
  const points = financialSeries(result);
  function draw(spend) {
    $('#finance-income').setAttribute('aria-pressed', String(!spend));
    $('#finance-spend').setAttribute('aria-pressed', String(spend));
    $('#finance-chart-label').textContent = spend ? 'Despesas cadastradas' : 'Faturamento';
    $('#finance-revenue').textContent = money(spend ? result.despesas_total : result.faturamento_total);
    $('.op-flow .op-split').hidden = spend;
    $('#finance-spend-note').hidden = !spend;
    renderInsightPlot(points, spend ? 'spend' : 'sales', $('#finance-breakdown'));
  }
  $('#finance-income').onclick = () => draw(false);
  $('#finance-spend').onclick = () => draw(true);
  draw(false);

  const groups = new Map();
  for (const item of result.despesas || []) {
    const name = item.categoria_label || expenseCategories[item.categoria] || 'Outros';
    if (!groups.has(name)) groups.set(name, {sum:0, items:[]});
    const group = groups.get(name);
    group.sum += Math.round(Number(item.valor) * 100);
    group.items.push(item);
  }
  $('#expense-list').innerHTML = [...groups].sort((a,b) => b[1].sum - a[1].sum).map(([name,group]) =>
    `<details><summary>${escapeHTML(name)}<b>${money(group.sum/100)}</b></summary>
      ${group.items.map(item => `<div class="op-item">
        <div>${escapeHTML(item.descricao)}<small>${new Date(item.data + 'T12:00:00').toLocaleDateString('pt-BR')} · ${money(item.valor)}</small></div>
        <button type="button" class="op-btn" data-action="edit-expense" data-id="${Number(item.id)}">Editar</button>
        <button type="button" class="op-btn" data-action="remove-expense" data-id="${Number(item.id)}">Excluir</button>
      </div>`).join('')}
    </details>`
  ).join('') || `<p class="ins-empty">${result.profissional ? 'Selecione toda a equipe para consultar as despesas da barbearia.' : 'Nenhuma despesa cadastrada neste período.'}</p>`;
}

function renderFinancePayments(payments) {
  const amounts = recordedPaymentMethods.map(method => Math.round(Number(payments[method] || 0) * 100));
  const sum = amounts.reduce((a,b) => a + b, 0);
  $('#finance-recorded').textContent = money(sum / 100);
  $('#finance-methods').innerHTML = recordedPaymentMethods.map((method,i) => {
    const ratio = sum ? amounts[i] * 100 / sum : 0;
    return `<div><dt>${paymentIcon(method)}${paymentMethods[method]}</dt>
      <dd><span class="op-meter"><i style="width:${ratio}%"></i></span>
      <small>${ratio.toLocaleString('pt-BR',{maximumFractionDigits:1})}%</small>
      <strong id="finance-payment-${method}">${money(amounts[i]/100)}</strong></dd></div>`;
  }).join('');
  $('#finance-payment-sem_registro').textContent = money(payments.sem_registro);
  $('#finance-payment-pending-value').textContent = money(payments.pendente);
  $('#finance-payment-pending').hidden = !Number(payments.pendente);
  $('#finance-payment-legacy').hidden = !Number(payments.sem_registro);
}

function cashRow(item, pending) {
  const id = Number(item.id);
  const method = recordedPaymentMethods.includes(item.forma_pagamento) ? item.forma_pagamento : null;
  const timestamp = pending ? item.data_hora : item.pago_em;
  const stamp = timestamp ? new Date(timestamp).toLocaleString('pt-BR', {
    ...(pending ? {} : { timeZone: shopTimeZone }),
    ...(pending ? { day: '2-digit', month: 'short' } : {}),
    hour: '2-digit',
    minute: '2-digit'
  }) : '';
  const action = pending ? 'Registrar pagamento' : 'Corrigir / histórico';
  const client = escapeHTML(item.cliente_nome || 'Cliente');
  return `<li class="cash-row">
    <div class="cash-client"><strong>${client}</strong><small>${escapeHTML(item.servico || 'Atendimento')}${item.barbeiro_nome ? ` · ${escapeHTML(item.barbeiro_nome)}` : ''}</small></div>
    <div class="cash-row-method">${method ? `${paymentIcon(method)}<span>${paymentMethods[method]}</span>` : '<span class="cash-due">Em aberto</span>'}${stamp ? `<time datetime="${escapeHTML(timestamp)}">${stamp}</time>` : ''}</div>
    <strong class="cash-row-value">${money(item.preco)}</strong>
    <button type="button" class="button button-outline cash-row-button" data-action="appointment-payment" data-id="${id}" aria-label="${action} de ${client}">${action}</button>
  </li>`;
}

async function loadCash() {
  const request = ++cashRequest;
  const section = $('#caixa');
  const content = $('#cash-content');
  const status = $('#cash-status');
  const refresh = $('#cash-refresh');
  const filter = $('#cash-filter-date');
  const selectedDay = filter.value;
  content.hidden = true;
  status.textContent = 'Carregando caixa…';
  section.setAttribute('aria-busy', 'true');
  refresh.disabled = true;
  try {
    const result = await api('/financeiro/caixa-hoje' + (selectedDay ? '?data=' + encodeURIComponent(selectedDay) : ''));
    if (request !== cashRequest) return;
    filter.value = result.data;
    const received = result.recebimentos || [];
    const pending = result.pendencias || [];
    cashAppointments = new Map(received.map((item) => [Number(item.id), item]));
    pending.forEach((item) => cashAppointments.set(Number(item.id), { ...item, pagamento_pendente: true }));
    const date = $('#cash-date');
    date.dateTime = result.data;
    const formattedDate = new Date(result.data + 'T12:00:00').toLocaleDateString('pt-BR', {
      weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'
    });
    date.textContent = formattedDate[0].toLocaleUpperCase('pt-BR') + formattedDate.slice(1);
    $('#cash-received').textContent = money(result.recebido);
    $('#cash-received-count').textContent = received.length === 1 ? '1 pagamento' : `${received.length} pagamentos`;
    $('#cash-outstanding').textContent = money(result.a_receber);
    $('#cash-outstanding-count').textContent = pending.length === 1 ? 'Ver 1 pendência' : pending.length ? `Ver ${pending.length} pendências` : 'Nenhuma pendência';
    $('#cash-outstanding-count').hidden = !pending.length;
    $('#cash-method-totals').innerHTML = recordedPaymentMethods.map((method) => `<div><dt>${paymentIcon(method)}${paymentMethods[method]}</dt><dd>${money(result.por_forma?.[method])}</dd></div>`).join('');
    $('#cash-pending').innerHTML = pending.map((item) => cashRow(item, true)).join('');
    $('#cash-movements').innerHTML = received.map((item) => cashRow(item, false)).join('');
    $('#cash-pending-empty').hidden = Boolean(pending.length);
    $('#cash-received-empty').hidden = Boolean(received.length);
    content.hidden = false;
    status.textContent = '';
  } catch (error) {
    if (request !== cashRequest) return;
    content.hidden = true;
    status.textContent = `Não foi possível carregar o caixa. ${error.message} Use Atualizar para tentar novamente.`;
  } finally {
    if (request === cashRequest) {
      refresh.disabled = false;
      section.removeAttribute('aria-busy');
    }
  }
}

function financeQuery() {
  const period = $('#finance-period').value;
  const params = new URLSearchParams();
  if (period === 'personalizado' || period === 'semana') {
    const start = $('#finance-start');
    const end = $('#finance-end');
    if (!start.value || !end.value) throw new Error('Escolha as duas datas do período.');
    if (!start.validity.valid || !end.validity.valid) throw new Error('Escolha datas entre 2020 e 2100.');
    if (start.value > end.value) throw new Error('A data final deve ser igual ou posterior à inicial.');
    params.set('periodo', 'personalizado');
    params.set('data_inicio', start.value);
    params.set('data_fim', end.value);
  } else {
    params.set('periodo', period);
    params.set('mes', $('#finance-month').value);
    params.set('ano', $('#finance-year').value);
  }
  if ($('#finance-barber').value) params.set('barbeiro_id', $('#finance-barber').value);
  return params;
}

let financeRequest = 0;
async function loadFinance() {
  const request = ++financeRequest;
  setupFinanceFilters();
  const status = $('#finance-status');
  status.hidden = false;
  $('#finance-content').hidden = true;
  status.textContent = 'Calculando o resultado…';
  let result, params;
  try {
    params = financeQuery();
    result = await api('/financeiro/resumo?' + params);
  } catch (error) {
    if (request === financeRequest) {
      status.textContent = error.message + ' ';
      const retry = document.createElement('button');
      retry.className = 'op-btn';
      retry.type = 'button';
      retry.textContent = 'Tentar novamente';
      retry.onclick = loadFinance;
      status.append(retry);
    }
    return;
  }
  if (request !== financeRequest) return;
  const barberId = params.get('barbeiro_id');
  const custom = params.get('periodo') === 'personalizado';
  $('#finance-settlement').classList.toggle('hidden', !barberId && !custom);
  $('#finance-settlement-title').textContent = barberId
    ? 'Comissão de ' + result.profissional : 'Comissões da equipe';
  const count = result.atendimentos;
  const services = count === 1 ? '1 atendimento concluído' : count + ' atendimentos concluídos';
  $('#finance-settlement-detail').textContent = [result.periodo_label, services,
    Number(result.recebimentos_servicos?.pendente) > 0 ? 'Inclui serviços com pagamento pendente' : ''
  ].filter(Boolean).join(' · ');
  $('#finance-commission-total').textContent = money(result.comissoes);
  financeExpenses = result.despesas || [];
  const commissions = Number(result.comissoes);
  const productCosts = Number(result.custos_produtos);
  const expenses = Number(result.despesas_total);
  const outflows = commissions + productCosts + expenses;
  $('#finance-gross').textContent = money(result.faturamento_total);
  $('#finance-services').textContent = money(result.faturamento_servicos);
  $('#finance-products').textContent = money(result.faturamento_produtos);
  $('#finance-ratio i').style.width = Math.max(0, Math.min(100, Number(result.margem_liquida))) + '%';
  $('#finance-ratio').hidden = Number(result.faturamento_total) <= 0;
  $('#finance-outflows').textContent = money(outflows);
  $('#finance-outflow-commissions').textContent = money(commissions);
  $('#finance-outflow-products').textContent = money(productCosts);
  $('#finance-outflow-expenses').textContent = money(expenses);
  $('#finance-outflow-scope').hidden = !barberId;
  $('#finance-profit').textContent = money(result.lucro_liquido);
  $('#finance-margin').textContent = `${Number(result.margem_liquida).toLocaleString('pt-BR', { maximumFractionDigits: 1 })}%`;
  $('#expense-total').textContent = money(result.despesas_total);
  renderFinancePayments(result.recebimentos_servicos || {});
  $('.finance-profit-card').classList.toggle('is-negative', Number(result.lucro_liquido) < 0);
  renderFinanceCharts(result);
  $('#finance-content').hidden = false;
  status.hidden = true;
}

function openExpense(id = null) {
  const expense = id ? financeExpenses.find((item) => item.id === id) : null;
  if (id && !expense) return toast('Despesa não encontrada.');
  const value = (key, fallback = '') => escapeHTML(expense?.[key] ?? fallback);
  const options = Object.entries(expenseCategories).map(([key, label]) => `<option value="${key}"${expense?.categoria === key ? ' selected' : ''}>${label}</option>`).join('');
    fields(`<label>Descrição<input name="descricao" value="${value('descricao')}" placeholder="Ex.: Conta de energia" required></label><div class="grid2"><label>Categoria<select name="categoria" required>${options}</select></label><label>Valor<input name="valor" type="number" min=".01" step=".01" value="${value('valor')}" required></label><label>Data<input name="data" type="date" value="${value('data', localDate())}" required></label></div><label class="notification-toggle compact"><input name="recorrente" type="checkbox"${expense?.recorrente ? ' checked' : ''}><span><b>Despesa recorrente</b><small>Identifica contas mensais; cada mês deve ser lançado separadamente.</small></span></label><label>Observação<textarea name="observacao" rows="3" maxlength="500" placeholder="Informação opcional">${value('observacao')}</textarea></label>`, expense ? 'Editar despesa' : 'Nova despesa', async (data) => {
    data.valor = Number(data.valor);
    data.recorrente = data.recorrente === 'on';
    await api(expense ? '/despesas/' + expense.id : '/despesas', { method: expense ? 'PUT' : 'POST', body: JSON.stringify(data) });
    await loadFinance();
  });
}

async function removeExpense(id) {
  if (!await confirmAction({ title: 'Excluir despesa?', message: 'A despesa será removida do cálculo de lucro deste mês.', confirmLabel: 'Excluir despesa' })) return;
  await api('/despesas/' + id, { method: 'DELETE' });
  await loadFinance();
  toast('Despesa excluída');
}

async function downloadFinancial(format) {
  const params = financeQuery();
  const response = await fetch(`/api/financeiro/exportar.${format}?${params}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail || 'Não foi possível gerar o arquivo.');
  }
  const blob = await response.blob();
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1] || `financeiro.${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
  toast(format === 'xlsx' ? 'Excel gerado com sucesso' : 'PDF gerado com sucesso');
}

let reportRequest = 0;

function setupReportFilters() {
  const now = new Date(shopDateTime().slice(0, 10) + 'T12:00:00');
  const month = $('#report-month');
  const year = $('#report-year');
  const annual = $('#report-period').value === 'anual';
  if (!month.options.length) {
    month.innerHTML = reportMonths.map((name, i) => `<option value="${i + 1}">${name}</option>`).join('');
    month.value = String(now.getMonth() + 1);
    year.innerHTML = Array.from({length: 7}, (_, i) => `<option>${now.getFullYear() - i}</option>`).join('');
    $$('.ins-controls select').forEach(select => { select.onchange = loadReports; });
    $('#ins-toggle').onclick = () => {
      const table = $('#ins-table');
      table.hidden = !table.hidden;
      $('#ins-toggle').setAttribute('aria-expanded', String(!table.hidden));
      $('#ins-toggle span').textContent = table.hidden ? 'Ver tabela' : 'Fechar tabela';
    };
  }
  for (const direction of [-1, 1]) {
    const button = $(direction < 0 ? '#ins-prev' : '#ins-next');
    const target = new Date(Number(year.value) + (annual ? direction : 0),
      Number(month.value) - 1 + (annual ? 0 : direction), 1);
    button.disabled = !Array.from(year.options).some(opt => Number(opt.value) === target.getFullYear());
    button.onclick = () => {
      year.value = String(target.getFullYear());
      month.value = String(target.getMonth() + 1);
      loadReports();
    };
  }
  const select = $('#report-barber');
  const selected = select.value;
  const team = barbers.filter(b => b.ativo);
  select.innerHTML = '<option value="">Toda a equipe</option>' + team
    .map(b => `<option value="${b.id}">${escapeHTML(b.nome)}</option>`).join('');
  select.value = team.some(b => String(b.id) === selected) ? selected : '';
  $('#report-month-wrap').classList.toggle('hidden', annual);
  $('#report-barber-wrap').classList.toggle('hidden', sessionContext?.perfil === 'barbeiro');
}

// Fill gaps only through the current local day/month. Keep money in cents while accumulating.
function completeReportPoints(report, month, year) {
  const annual = report.periodo === 'anual';
  const lookup = new Map(report.pontos.map(row => [String(row.periodo).slice(0, 10), row]));
  const today = shopDateTime().slice(0, 10);
  let running = 0;
  const points = [];
  const count = annual ? 12 : new Date(year, month, 0).getDate();
  for (let i = 1; i <= count; i++) {
    const m = annual ? i : month;
    const day = annual ? 1 : i;
    const key = `${year}-${String(m).padStart(2,'0')}-${String(day).padStart(2,'0')}`;
    if (key > today && !lookup.has(key)) continue;
    const row = lookup.get(key);
    const cents = Math.round(Number(row?.faturamento || 0) * 100);
    running += cents;
    const shortMonth = reportMonths[m - 1].slice(0, 3).toLowerCase();
    points.push({
      label: annual ? reportMonths[m - 1].slice(0, 3) : String(day).padStart(2, '0'),
      date: annual ? reportMonths[m - 1] : `${day} ${shortMonth}`,
      count: Number(row?.atendimentos || 0), sales: cents / 100, cumulative: running / 100,
      commission: Number(row?.comissao || 0)
    });
  }
  return points;
}

function chartScale(maximum) {
  const step = Math.max(1, maximum / 4);
  const power = 10 ** Math.floor(Math.log10(step));
  return Math.ceil(step / power * 2) / 2 * power * 4;
}

function renderInsightPlot(points, type, target) {
  const bars = type === 'count';
  const host = target || $(bars ? '#attendance-chart' : '#revenue-chart');
  const ink = host.id + '-ink';
  const max = Math.max(0, ...points.map(p => p[type]));
  if (!max) {
    host.innerHTML = `<p class="ins-empty">${bars ? 'Nenhum atendimento concluído neste período.' : type === 'spend' ? 'Nenhuma despesa neste período.' : 'Sem faturamento neste período.'}</p>`;
    return;
  }
  const ceiling = bars ? Math.ceil(max / 4) * 4 : chartScale(max);
  const x = index => bars || points.length === 1 ? (index + .5) / points.length * 1000 : index * 1000 / (points.length - 1);
  const y = value => 200 * (1 - value / ceiling);
  const ticks = Array.from({length: 5}, (_, i) => {
    const val = ceiling * (4 - i) / 4;
    const number = val >= 1000 ? (val / 1000).toLocaleString('pt-BR', {maximumFractionDigits: 2}) + ' mil' : val.toLocaleString('pt-BR');
    return `<span class="ins-gridline" style="top:${i * 25}%"><i>${number}</i></span>`;
  }).join('');
  const tickCount = Math.min(points.length, points.some(p => p.label.length > 3) ? 4 : 6);
  const labels = Array.from({length: tickCount}, (_, i) => {
    const index = Math.round(i * (points.length - 1) / Math.max(1, tickCount - 1));
    return `<span class="ins-tick" style="left:${x(index)/10}%">${points[index].label}</span>`;
  }).join('');
  let art;
  if (bars) {
    const bw = Math.min(85, 650 / points.length);
    art = points.map((p, i) => `<rect x="${x(i) - bw / 2}" y="${y(p.count)}" width="${bw}" height="${200-y(p.count)}"
      rx="6" ry="3" class="${p.count === max ? 'is-peak' : ''}"/>`).join('');
  } else {
    const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(i)} ${y(p[type])}`).join(' ');
    art = `<defs><linearGradient id="${ink}" x1="0" x2="0" y1="0" y2="1">
      <stop stop-color="currentColor" stop-opacity=".23"/><stop offset="1" stop-color="currentColor" stop-opacity=".01"/>
      </linearGradient></defs>
      <path d="${path} L${x(points.length-1)} 200 L${x(0)} 200 Z" fill="url(#${ink})"/>
      <path d="${path}" stroke="currentColor" stroke-width="2.6" vector-effect="non-scaling-stroke" fill="none" stroke-linejoin="round"/>`;
  }
  const end = points.length - 1;
  const name = bars ? 'Atendimentos' : type === 'spend' ? 'Despesas cadastradas' : type === 'sales' ? 'Faturamento' : 'Faturamento acumulado';
  host.innerHTML = `<div class="ins-plot" tabindex="0" role="slider" aria-label="${name}" aria-valuemin="1" aria-valuemax="${points.length}">
    ${ticks}${labels}<svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">${art}</svg>
    <div class="ins-marker" aria-hidden="true"><i></i></div><div class="ins-pop" aria-hidden="true"></div></div>`;
  const plot = host.querySelector('.ins-plot');
  const tip = plot.querySelector('.ins-pop');
  let current = bars ? points.findIndex(p => p.count === max) : end;
  const initial = current;
  function inspect(index, active = true) {
    current = Math.max(0, Math.min(index, end));
    const point = points[current];
    const pos = x(current) / 10;
    plot.style.setProperty('--cursor', pos + '%');
    plot.style.setProperty('--level', y(point[type]) / 2 + '%');
    plot.classList.toggle('inspecting', active);
    const amount = bars ? `${point.count} atendimento${point.count === 1 ? '' : 's'}` : money(point[type]);
    tip.innerHTML = `<span>${point.date}</span><b>${amount}</b>`;
    tip.style.left = `clamp(0px, calc(${pos}% - 66px), 100% - 132px)`;
    tip.classList.toggle('below', point[type] > ceiling * .55);
    plot.setAttribute('aria-valuenow', String(current + 1));
    plot.setAttribute('aria-valuetext', `${point.date}, ${amount}`);
  }
  const locate = event => {
    const rect = plot.getBoundingClientRect();
    const ratio = (event.clientX - rect.left) / rect.width;
    inspect(bars ? Math.floor(ratio * points.length) : Math.round(ratio * end));
  };
  plot.onpointerdown = plot.onpointermove = locate;
  plot.onpointerleave = event => { if (event.pointerType === 'mouse') inspect(initial, false); };
  plot.onfocus = () => inspect(current);
  plot.onblur = () => inspect(initial, false);
  plot.onkeydown = event => {
    const next = {ArrowRight: current+1, ArrowUp: current+1, ArrowLeft: current-1, ArrowDown: current-1, Home: 0, End: end};
    if (event.key === 'Escape') inspect(initial, false);
    if (!Object.hasOwn(next, event.key)) return;
    event.preventDefault();
    inspect(next[event.key]);
  };
  inspect(initial, false);
}

function renderInsightDetails(report, loyalty) {
  const total = Number(report.total.faturamento);
  $('#barber-report').innerHTML = report.por_barbeiro.map(item => {
    const share = total > 0 ? Number(item.faturamento) * 100 / total : 0;
    const person = barbers.filter(b => b.nome === item.nome);
    const photo = person.length === 1 && person[0].foto_url;
    const mark = photo ? `<img src="${escapeHTML(photo)}" alt="" loading="lazy">` : escapeHTML(item.nome.slice(0,1));
    return `<div class="ins-person">
      <span class="ins-avatar" aria-hidden="true">${mark}</span>
      <div><b>${escapeHTML(item.nome)}</b><small>${Number(item.cortes)} atendimento${Number(item.cortes) === 1 ? '' : 's'}</small></div>
      <div class="ins-share"><i style="width:${Math.min(100,share)}%"></i></div>
      <div><b>${money(item.faturamento)}</b><small>${share.toLocaleString('pt-BR',{maximumFractionDigits:1})}% do total</small></div>
    </div>`;
  }).join('') || '<p class="ins-empty">Sem profissionais neste período.</p>';
  $('#loyalty-report').innerHTML = loyalty === null ? '<p class="ins-empty">Não foi possível consultar a fidelidade.</p>'
    : loyalty.slice(0,10).map((item,i) => {
      const left = Number(item.cortes_para_premio);
      return `<div class="ins-client"><span>${String(i+1).padStart(2,'0')}</span>
        <div><b>${escapeHTML(item.cliente_nome || item.cliente_telefone)}</b><small>${left === 1 ? 'Falta 1 corte' : 'Faltam ' + left + ' cortes'} para o prêmio</small></div>
        <b>${Number(item.total_cortes)} corte${Number(item.total_cortes) === 1 ? '' : 's'}</b></div>`;
    }).join('') || '<p class="ins-empty">Nenhum cliente no programa de fidelidade.</p>';
}

async function loadReports() {
  setupReportFilters();
  const request = ++reportRequest;
  const barberMode = sessionContext?.perfil === 'barbeiro';
  const period = $('#report-period').value;
  const annual = period === 'anual';
  const month = Number($('#report-month').value);
  const year = Number($('#report-year').value);
  const barberId = $('#report-barber').value;
  const path = barberMode ? '/barbeiro/insights' : '/relatorios/periodo';
  const filter = !barberMode && barberId ? `&barbeiro_id=${encodeURIComponent(barberId)}` : '';
  const status = $('#ins-status');
  status.hidden = false;
  status.textContent = 'Atualizando indicadores…';
  $('#ins-body').hidden = true;
  $('#ins-toggle').disabled = true;
  try {
    const [report, loyalty] = await Promise.all([
      api(`${path}?periodo=${period}&mes=${month}&ano=${year}${filter}`),
      barberMode ? [] : api('/relatorios/fidelidade').catch(() => null)
    ]);
    if (request !== reportRequest) return;
    const points = completeReportPoints(report, month, year);
    const total = Number(report.total.atendimentos);
    const active = points.filter(p => p.count > 0).length;
    const peak = points.reduce((best, p) => p.count > best.count ? p : best, {count:0});
    const top = points.reduce((best, p) => p.sales > best.sales ? p : best, {sales:0});
    $('#report-total').textContent = money(report.total.faturamento);
    $('#report-cuts').textContent = total;
    $('#report-ticket').textContent = money(barberMode ? report.total.comissao : report.total.ticket_medio);
    $('#ins-top-label').textContent = annual ? 'Melhor mês em receita' : 'Melhor dia em receita';
    $('#ins-top').innerHTML = top.sales ? `${money(top.sales)} <small>${top.date}</small>` : '—';
    $('#ins-avg-label').textContent = annual ? 'Média por mês' : 'Média por dia';
    $('#chart-average').textContent = points.length ? (total / points.length).toLocaleString('pt-BR', {maximumFractionDigits:1}) : '—';
    const unit = annual ? (points.length === 1 ? 'mês' : 'meses') : (points.length === 1 ? 'dia' : 'dias');
    $('#chart-active-periods').textContent = points.length ? `${active} de ${points.length} ${unit} com movimento` : 'Período futuro';
    $('#ins-best-label').textContent = annual ? 'Mês mais cheio' : 'Dia mais cheio';
    $('#report-best').textContent = peak.count ? peak.date : '—';
    $('#report-best-detail').textContent = peak.count ? `${peak.count} corte${peak.count === 1 ? '' : 's'}` : '';
    $('#ins-single').textContent = annual ? 'Por mês' : 'Por dia';
    function draw(cumulative) {
      $('#ins-cumulative').setAttribute('aria-pressed',String(cumulative));
      $('#ins-single').setAttribute('aria-pressed',String(!cumulative));
      renderInsightPlot(points, cumulative ? 'cumulative' : 'sales');
    }
    $('#ins-cumulative').onclick = () => draw(true);
    $('#ins-single').onclick = () => draw(false);
    draw($('#ins-cumulative').getAttribute('aria-pressed') === 'true');
    renderInsightPlot(points, 'count');
    if (!barberMode) renderInsightDetails(report, loyalty);
    $('#ins-table').innerHTML = points.length ? `<table><caption>${annual ? year : reportMonths[month-1] + ' de ' + year}</caption>
      <thead><tr><th>${annual ? 'Mês' : 'Dia'}</th><th>Atend.</th><th>Faturamento</th><th>${barberMode ? 'Comissão' : 'Acumulado'}</th></tr></thead>
      <tbody>${points.map(p => `<tr><th scope="row">${p.date}</th><td>${p.count}</td><td>${money(p.sales)}</td><td>${money(barberMode ? p.commission : p.cumulative)}</td></tr>`).join('')}</tbody></table>`
      : '<p class="ins-empty">O período selecionado ainda não começou.</p>';
    status.hidden = true;
    $('#ins-body').hidden = false;
    $('#ins-toggle').disabled = false;
  } catch (error) {
    if (request !== reportRequest) return;
    status.textContent = error.message + ' ';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = 'Tentar novamente';
    retry.onclick = loadReports;
    status.append(retry);
  }
}

const modal = $('#modal');
const modalClose = $('#modal-close');
if (modal && modalClose) {
  modalClose.addEventListener('click', () => modal.close());
  modal.addEventListener('cancel', (event) => {
    event.preventDefault();
    modal.close();
  });
}

bindAuth();
bindNavigation();
bindMobileShortcuts();
bindTheme();
bindPricing();
$('#push-notifications').onclick = togglePushNotifications;
$('#push-test').onclick = sendPushTest;
if (token) start();
else location.replace((wantsTrialCard() || window.CFInstall?.standalone()) ? '/?access=login' : '/');

// Atalhos no celular usam as mesmas ações e permissões do menu principal.
function bindMobileShortcuts() {
  const shortcuts = document.createElement('div');
  shortcuts.id = 'shortcuts';
  shortcuts.setAttribute('role', 'navigation');
  shortcuts.setAttribute('aria-label', 'Atalhos do painel');
  const links = new Map();
  const options = { dashboard: 'Início', agenda: 'Agenda', clientes: 'Clientes', caixa: 'Caixa', clip: 'Clip' };
  for (const [id, name] of Object.entries(options)) {
    const source = id === 'clip' ? $('#clip-launch') : $(`nav [data-view="${id}"]`);
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.shortcut = id;
    const icon = document.createElement('span');
    icon.setAttribute('aria-hidden', 'true');
    if (id === 'clip') icon.className = 'clip-face';
    else icon.append(source.querySelector('svg').cloneNode(true));
    button.append(icon, document.createTextNode(name));
    button.addEventListener('click', () => {
      if (!sessionContext || document.body.classList.contains('subscription-locked')) return;
      if (!source.hidden && !source.classList.contains('hidden')) source.click();
    });
    shortcuts.append(button);
    links.set(button, source);
  }
  $('#app').append(shortcuts);
  function refreshShortcuts() {
    for (const [button, source] of links) {
      button.hidden = source.hidden || source.classList.contains('hidden');
      if (source.classList.contains('active')) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
    shortcuts.hidden = !token || !sessionContext || (sessionContext.perfil !== 'barbeiro' && !subscription?.active);
  }
  const sync = new MutationObserver(refreshShortcuts);
  for (const source of links.values()) {
    sync.observe(source, { attributes: true, attributeFilter: ['hidden', 'class'] });
  }
  sync.observe(document.body, { attributes: true, attributeFilter: ['class'] });
  refreshShortcuts();
}
