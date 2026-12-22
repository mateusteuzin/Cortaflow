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
let barbers = [];
let products = [];
let services = [];
let shopProfile = null;
let businessHours = [];
let subscription = null;
let customerClients = [];
let financeExpenses = [];
let sessionContext = null;
let toastTimer;
let agendaWeekRequest = 0;
let agendaWeekDays = [];
let agendaWeekAppointments = [];
let appointmentCache = new Map();
let cashAppointments = new Map();
let cashRequest = 0;
let deferredInstallPrompt = null;

window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  deferredInstallPrompt = event;
  $$('[data-install-app]').forEach((button) => button.classList.add('install-ready'));
});

window.addEventListener('appinstalled', () => {
  deferredInstallPrompt = null;
  $$('[data-install-app]').forEach((button) => {
    button.classList.remove('install-ready');
    button.classList.add('is-installed');
    button.querySelector('span').textContent = 'Aplicativo instalado';
  });
  toast('CortaFlow instalado com sucesso.');
});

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
  location.replace('/');
}

function show(view) {
  $$('.view').forEach((element) => element.classList.toggle('hidden', element.id !== view));
  $$('nav button[data-view]').forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  const label = { dashboard: 'Resumo do dia', agenda: 'Agenda', clientes: 'Clientes', barbeiros: 'Barbeiros', servicos: 'Serviços', produtos: 'Produtos', caixa: 'Caixa', financeiro: 'Financeiro', relatorios: sessionContext?.perfil === 'barbeiro' ? 'Meus insights' : 'Insights', assinatura: 'Minha assinatura', conta: 'Minha conta' }[view] || 'Painel';
  $('#title').textContent = label;
  closeSidebar();
  const loaders = { dashboard: loadDashboard, agenda: loadAppointments, clientes: loadClients, servicos: loadServices, produtos: loadProducts, caixa: loadCash, financeiro: loadFinance, relatorios: loadReports, assinatura: loadSubscription, conta: loadProfile };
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
  $('#agenda-date').onchange = refreshWeek;
  $('#agenda-search').oninput = renderAgendaCalendar;
  $('#agenda-status').onchange = renderAgendaCalendar;
  $('#agenda-clear-search').onclick = () => {
    $('#agenda-search').value = '';
    $('#agenda-status').value = '';
    renderAgendaCalendar();
    $('#agenda-search').focus();
  };
  $('#agenda-professional-filter').onclick = (event) => {
    const button = event.target.closest('[data-agenda-professional]');
    if (!button) return;
    $('#agenda-barber').value = button.dataset.agendaProfessional;
    localStorage.setItem('agendaProfessional', button.dataset.agendaProfessional);
    $('#agenda-professional-filter').querySelectorAll('button[data-agenda-professional]').forEach((item) => {
      item.classList.toggle('is-active', item === button);
      item.setAttribute('aria-pressed', String(item === button));
    });
    renderAgendaCalendar();
  };
  $('#agenda-prev').onclick = () => moveWeek(-7);
  $('#agenda-next').onclick = () => moveWeek(7);
  $('#agenda-today').onclick = () => { $('#agenda-date').value = localDate(); refreshWeek(); };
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
  $('#manage-subscription').onclick = openBillingPortal;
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
  $('#agenda-date').value = localDate();
  try {
    sessionContext = await api('/painel/contexto');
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
      return;
    }
    const confirmedCheckout = await confirmCheckout();
    if (confirmedCheckout === 'pending') {
      document.body.classList.add('subscription-locked');
      show('assinatura');
      return;
    }
    subscription = confirmedCheckout ? await api('/billing/subscription') : sessionContext.assinatura;
    applyPlanAccess(subscription);
    if (!subscription.active) {
      document.body.classList.add('subscription-locked');
      show('assinatura');
      return;
    }
    document.body.classList.remove('subscription-locked');
    await Promise.all([loadDashboard(), loadBarbers(), loadServices(), loadProfile()]);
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

function applyPlanAccess(data) {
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

async function openBillingPortal() {
  const button = $('#manage-subscription');
  button.disabled = true;
  try {
    const result = await api('/billing/portal', { method: 'POST' });
    location.href = result.url;
  } catch (error) {
    button.disabled = false;
    toast(error.message);
  }
}

function setShopLogo(image, profile) {
  const fallback = profile.slug === 'blackbarber'
    ? '/assets/blackbarber-mark.webp'
    : '/assets/cortaflow-icon-default.png';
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

function isPwaInstalled() {
  return window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
}

function isAppleMobile() {
  return /iPhone|iPad|iPod/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

function openInstallInstructions() {
  const dialog = $('#pwa-install-dialog');
  const appleMobile = isAppleMobile();
  dialog.querySelector('[data-install-ios]').classList.toggle('hidden', !appleMobile);
  dialog.querySelector('[data-install-browser]').classList.toggle('hidden', appleMobile);
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.setAttribute('open', '');
}

function bindPwaInstall() {
  const buttons = $$('[data-install-app]');
  if (!buttons.length) return;
  if (isPwaInstalled()) {
    buttons.forEach((button) => {
      button.classList.add('is-installed');
      button.querySelector('span').textContent = 'Aplicativo instalado';
    });
  }
  buttons.forEach((button) => {
    button.addEventListener('click', async () => {
      if (isPwaInstalled()) {
        toast('O CortaFlow já está instalado neste aparelho.');
        return;
      }
      if (!deferredInstallPrompt) {
        openInstallInstructions();
        return;
      }
      const promptEvent = deferredInstallPrompt;
      deferredInstallPrompt = null;
      button.classList.remove('install-ready');
      await promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      if (choice.outcome === 'accepted') toast('Instalação iniciada.');
    });
  });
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
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') throw new Error('Permissão de notificação não concedida.');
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
    button.disabled = false;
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

function appointmentActionButton(action, id, icon, label, tone = '') {
  const disabled = pendingAppointmentActions.has(Number(id)) ? ' disabled' : '';
  return `<button class="appointment-action ${tone}" type="button" data-action="${action}" data-id="${Number(id)}"${disabled}>${icon ? `<span aria-hidden="true">${icon}</span>` : ''}<b>${escapeHTML(label)}</b></button>`;
}

function appointmentActions(appointment) {
  const status = appointment.status || 'agendado';
  const id = appointment.id;
  if (status === 'cancelado' || status === 'nao_compareceu') {
    return appointmentActionButton('remove-appointment', id, '⌫', 'Apagar', 'danger');
  }
  if (['concluido', 'realizado'].includes(status)) {
    const payment = appointmentActionButton('appointment-payment', id, '', appointment.pagamento_pendente ? 'Registrar pagamento' : 'Pagamento');
    return `${payment}<details class="appointment-more"><summary>Mais ações</summary><div class="appointment-more-list">
      ${appointmentActionButton('edit-appointment', id, '✎', 'Editar')}
      ${appointmentActionButton('remove-appointment', id, '⌫', 'Apagar', 'danger')}
    </div></details>`;
  }
  const primary = status === 'agendado'
    ? appointmentActionButton('confirm', id, '✓', 'Confirmar', 'success')
    : appointmentActionButton('complete', id, '✓', 'Concluir', 'success');
  return `${primary}<details class="appointment-more"><summary>Mais ações</summary><div class="appointment-more-list">
    ${appointmentActionButton('edit-appointment', id, '↻', 'Reagendar')}
    ${appointmentActionButton('no-show', id, '!', 'Não compareceu', 'warning')}
    ${appointmentActionButton('cancel', id, '×', 'Cancelar horário', 'danger')}
  </div></details>`;
}

function appointmentHTML(appointment) {
  const status = appointment.status || 'agendado';
  const actions = appointmentActions(appointment);
  return `<div class="appointment"><div class="appointment-time">${new Date(appointment.data_hora).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}</div><div class="appointment-info"><b>${escapeHTML(appointment.cliente_nome)}</b><small><strong>Responsável:</strong> ${escapeHTML(appointment.barbeiro_nome || 'Equipe')} · ${escapeHTML(appointment.servico)} · ${money(appointment.preco)}</small>${appointmentPaymentTag(appointment)}</div><span class="badge status-${escapeHTML(status)}">${escapeHTML(statusLabel[status] || status)}</span><div class="appointment-actions">${actions}</div></div>`;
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
    return `<button class="professional-filter-button ${isActive ? 'is-active' : ''}" type="button" data-agenda-professional="${escapeHTML(value)}" aria-pressed="${isActive}">
      <i class="professional-filter-avatar">${avatar}</i>
      <b>${escapeHTML(name)}</b>
      <small>${count} ${count === 1 ? 'horário' : 'horários'}</small>
      <em aria-hidden="true">✓</em>
    </button>`;
  };
  const all = option('', 'Toda a equipe', '', appointments.length);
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
  $('#agenda-results').textContent = 'Carregando a semana…';
  try {
    const appointments = await api(`/agendamentos/semana?inicio=${isoDate(days[0])}&fim=${isoDate(days[6])}`);
    if (request !== agendaWeekRequest) return;
    agendaWeekDays = days;
    agendaWeekAppointments = appointments;
    rememberAppointments(appointments);
    renderAgendaProfessionalFilter(appointments);
    calendar.removeAttribute('aria-busy');
    renderAgendaCalendar();
  } catch (error) {
    if (request !== agendaWeekRequest) return;
    $('#agenda-results').textContent = 'Não foi possível atualizar a semana. Tente novamente.';
    throw error;
  } finally {
    if (request === agendaWeekRequest) calendar.removeAttribute('aria-busy');
  }
}

function renderAgendaCalendar() {
  const days = agendaWeekDays;
  if (!days.length) return;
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
  $('#agenda-clear-search').hidden = !filtered;
  if (!$('#agenda-calendar').hasAttribute('aria-busy')) {
    $('#agenda-results').textContent = filtered
      ? (appointments.length ? `${appointments.length} ${appointments.length === 1 ? 'resultado' : 'resultados'} na semana` : 'Nenhum atendimento encontrado. Altere ou limpe os filtros.')
      : '';
  }
  $('#agenda-range').textContent = `${days[0].toLocaleDateString('pt-BR', { day: '2-digit', month: 'short' })} – ${days[6].toLocaleDateString('pt-BR', { day: '2-digit', month: 'short', year: 'numeric' })}`;
  const today = localDate();
  const byDay = (day) => appointments.filter((item) => isoDate(new Date(item.data_hora)) === isoDate(day));
  const emptyDay = filtered ? 'Sem resultados' : 'Sem agendamentos';
  const card = (item) => { const status = item.status || 'agendado'; return `<article class="agenda-card status-${escapeHTML(status)}"><div class="agenda-card-time">${new Date(item.data_hora).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}</div><div class="agenda-card-body"><strong>${escapeHTML(item.cliente_nome)}</strong><span>${escapeHTML(item.servico || 'Atendimento')}</span><small><b>Responsável:</b> ${escapeHTML(item.barbeiro_nome || 'Equipe')} · ${Number(item.duracao_minutos || 30)} min · ${money(item.preco)}</small>${appointmentPaymentTag(item)}</div><span class="agenda-card-status">${escapeHTML(statusLabel[status] || status)}</span><div class="agenda-card-actions">${appointmentActions(item)}</div></article>`; };
  const addForDay = (day) => {
    const key = isoDate(day);
    if (key < today) return '';
    const label = day.toLocaleDateString('pt-BR', { day: 'numeric', month: 'long' });
    return `<button class="agenda-add-day" type="button" data-action="add-appointment" data-date="${key}" aria-label="Agendar para ${label}">+ Agendar</button>`;
  };
  $('#agenda-week').innerHTML = days.map((day) => { const list = byDay(day); const key = isoDate(day); return `<div class="agenda-day ${key === today ? 'is-today' : ''}"><header><span>${day.toLocaleDateString('pt-BR', { weekday: 'short' }).replace('.', '')}</span><b>${day.getDate()}</b><small>${list.length} ${list.length === 1 ? 'atendimento' : 'atendimentos'}</small></header><div class="agenda-day-list">${filtered ? '' : lunchForDay(day, barber)}${list.map(card).join('') || `<div class="agenda-empty">${emptyDay}</div>`}${addForDay(day)}</div></div>`; }).join('');
  const mobileDays = filtered ? days.filter((day) => byDay(day).length) : days;
  $('#agenda-mobile-list').innerHTML = mobileDays.map((day) => { const list = byDay(day); const key = isoDate(day); return `<section class="agenda-mobile-day ${key === today ? 'is-today' : ''}"><h3>${day.toLocaleDateString('pt-BR', { weekday: 'long', day: '2-digit', month: 'long' })}</h3>${filtered ? '' : lunchForDay(day, barber)}${list.map(card).join('') || `<p class="agenda-empty">${emptyDay}</p>`}${addForDay(day)}</section>`; }).join('');
}

function renderClients(query = '') {
  const normalized = query.trim().toLocaleLowerCase('pt-BR');
  const filtered = customerClients.filter((client) => {
    const searchable = `${client.nome || ''} ${client.telefone || ''} ${client.email || ''}`.toLocaleLowerCase('pt-BR');
    return searchable.includes(normalized);
  });
  $('#client-grid').innerHTML = filtered.map((client) => {
    const name = client.nome || client.telefone || 'Cliente';
    const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
    const visits = Number(client.total_visitas || 0);
    const spent = Number(client.total_gasto || 0);
    const next = client.proximo_agendamento ? new Date(client.proximo_agendamento) : null;
    const last = client.ultima_visita ? new Date(client.ultima_visita) : null;
    const daysSince = last ? Math.floor((Date.now() - last.getTime()) / 86400000) : null;
    const needsReturn = !next && daysSince !== null && daysSince >= 30;
    const digits = String(client.telefone || '').replace(/\D/g, '');
    const destination = digits.startsWith('55') ? digits : `55${digits}`;
    const message = encodeURIComponent(`Olá, ${name.split(' ')[0]}! Tudo bem? Aqui é da barbearia. Gostaria de agendar seu próximo horário?`);
    const whatsappStatus = {
      ENVIADO: 'Mensagem enviada', ENTREGUE: 'Mensagem entregue', LIDO: 'Mensagem lida',
      PENDENTE: 'Envio pendente', ENVIANDO: 'Enviando confirmação', FALHOU: 'Falha no WhatsApp'
    }[client.whatsapp_status] || '';
    const tag = next ? '<span class="client-tag scheduled">Agendado</span>'
      : needsReturn ? '<span class="client-tag return">Hora de retornar</span>'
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
      <footer><a class="client-whatsapp" href="https://wa.me/${destination}?text=${message}" target="_blank" rel="noopener">Chamar no WhatsApp <span>↗</span></a><button type="button" data-action="add-appointment" data-client-id="${client.id}">Novo horário</button><button class="client-delete" type="button" data-action="remove-client" data-id="${client.id}">Apagar</button></footer>
    </article>`;
  }).join('') || `<div class="client-empty"><b>${normalized ? 'Nenhum cliente encontrado' : 'Sua base de clientes aparecerá aqui'}</b><span>${normalized ? 'Tente buscar por outro nome ou telefone.' : 'Os clientes entram automaticamente depois do primeiro agendamento.'}</span></div>`;
}

async function loadClients() {
  customerClients = await api('/clientes');
  const now = Date.now();
  const scheduled = customerClients.filter((client) => client.proximo_agendamento).length;
  const returnDue = customerClients.filter((client) => !client.proximo_agendamento && client.ultima_visita && (now - new Date(client.ultima_visita).getTime()) >= 30 * 86400000).length;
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
  $('#modal-title').textContent = title;
  $('#modal-fields').innerHTML = html;
  $('#modal-error').textContent = '';
  $('#modal-submit').textContent = submitLabel;
  bindImagePreview();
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

function nextAppointmentDateTime() {
  const next = new Date(Date.now() + 30 * 60000);
  next.setMinutes(Math.ceil(next.getMinutes() / 30) * 30, 0, 0);
  const offset = next.getTimezoneOffset() * 60000;
  return new Date(next.getTime() - offset).toISOString().slice(0, 16);
}

function customerFields(preset = {}, appointment = false) {
  return `<div class="grid2"><label>Nome do cliente<input name="cliente_nome" autocomplete="name" minlength="2" maxlength="160" value="${escapeHTML(preset.cliente_nome || '')}" required></label><label>WhatsApp com DDD${appointment ? '<small id="appointment-phone-optional" class="hidden">Opcional</small>' : ''}<input name="cliente_telefone" type="tel" inputmode="tel" autocomplete="tel-national" maxlength="24" value="${escapeHTML(preset.cliente_telefone || '')}" placeholder="(00) 00000-0000" required></label><label>E-mail <small>Opcional</small><input name="cliente_email" type="email" autocomplete="email" value="${escapeHTML(preset.cliente_email || '')}" placeholder="cliente@email.com"></label></div>`;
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
    const button = event.target.closest('button[data-time]');
    if (!button) return;
    time.value = button.dataset.time;
    syncTime();
  };
  time.onchange = syncTime;
  [date, form.elements.servico_id, form.querySelector('select[name="barbeiro_id"]')]
    .forEach((control) => { control.onchange = loadSlots; });
  loadSlots();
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
    ).join('') || 'Nenhum cliente encontrado. Preencha os dados abaixo para cadastrar um novo.';
  };
  search.oninput = render;
  results.onclick = (event) => {
    const button = event.target.closest('button[data-customer]');
    if (!button) return;
    const client = clients.find((item) => Number(item.id) === Number(button.dataset.customer));
    form.elements.cliente_nome.value = client.nome || '';
    form.elements.cliente_telefone.value = client.telefone || '';
    form.elements.cliente_email.value = client.email || '';
    search.value = '';
    render();
    form.elements.cliente_nome.focus();
  };
  search.addEventListener('focus', async () => {
    try { clients = await api('/clientes'); render(); }
    catch { results.textContent = 'Busca indisponível. Você pode preencher os dados manualmente.'; }
  }, { once: true });
  return loadSlots;
}

function shopDateTime() {
  return new Date().toLocaleString('sv-SE', { timeZone: shopTimeZone }).replace(' ', 'T').slice(0, 16);
}

function bindAppointmentMode(reloadSuggestions, initialDate) {
  const form = $('#modal-form');
  const date = form.elements.appointment_date;
  const time = form.elements.appointment_time;
  const payment = $('#past-appointment-payment');
  const values = { agendado: [initialDate, ''] };
  let previous = 'agendado';
  form.querySelectorAll('[name="appointment_mode"]').forEach((option) => {
    option.addEventListener('change', () => {
      values[previous] = [date.value, time.value];
      previous = option.value;
      const completed = previous === 'realizado';
      const today = shopDateTime().slice(0, 10);
      if (completed) date.max = today;
      else date.removeAttribute('max');
      [date.value, time.value] = values[previous] || [initialDate <= today ? initialDate : today, ''];
      $('#appointment-suggestions').classList.toggle('hidden', completed);
      $('#appointment-past-time-hint').classList.toggle('hidden', !completed);
      $('#appointment-phone-optional').classList.toggle('hidden', !completed);
      form.elements.cliente_telefone.required = !completed;
      payment.classList.toggle('hidden', !completed);
      payment.disabled = !completed;
      $('#appointment-customer-hint').textContent = completed
        ? 'Se informar o WhatsApp, o contato fica no cadastro do cliente.'
        : 'Salvaremos o contato. Se houver e-mail, enviaremos a confirmação.';
      $('#modal-submit').textContent = completed ? 'Lançar corte' : 'Salvar agendamento';
      $('#modal-error').textContent = '';
      reloadSuggestions();
    });
  });
}

function openAppointment(id = null, preset = {}) {
  const barberMode = sessionContext?.perfil === 'barbeiro';
  const active = barbers.filter((barber) => barber.ativo);
  if (!active.length) return toast('Cadastre um barbeiro primeiro.');
  if (!services.length) return toast('Cadastre um serviço primeiro.');
  const appointment = id ? appointmentCache.get(Number(id)) : null;
  if (id && !appointment) return toast('Agendamento não encontrado. Atualize a agenda e tente novamente.');
  const dateValue = appointment
    ? new Date(appointment.data_hora).toLocaleString('sv-SE').slice(0, 16).replace(' ', 'T')
    : nextAppointmentDateTime();
  const selectedBarber = barberMode ? sessionContext.barbeiro_id : appointment?.barbeiro_id || $('#agenda-barber').value;
  const barberOptions = active.map((item) => `<option value="${item.id}"${Number(item.id) === Number(selectedBarber) ? ' selected' : ''}>${escapeHTML(item.nome)}</option>`).join('');
  const serviceOptions = services.map((service) => `<option value="${service.id}"${Number(service.id) === Number(appointment?.servico_id) ? ' selected' : ''}>${escapeHTML(service.nome)} · ${money(service.preco)}</option>`).join('');
  const barberField = `<label>Responsável pelo atendimento<select name="barbeiro_id" required${barberMode ? ' disabled' : ''}>${barberOptions}</select>${barberMode ? `<input name="barbeiro_id" type="hidden" value="${sessionContext.barbeiro_id}"><small>O atendimento fica no seu nome.</small>` : ''}</label>`;
  if (appointment) {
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
  const date = preset.date || (agendaDate >= localDate() ? agendaDate : dateValue.slice(0, 10));
  const searchClients = !barberMode && !preset.cliente_nome;
  fields(`<fieldset class="appointment-mode"><legend>O que você quer fazer?</legend>
      <div class="appointment-mode-options">
        <label><input type="radio" name="appointment_mode" value="agendado" checked><span>Agendar horário</span></label>
        <label><input type="radio" name="appointment_mode" value="realizado"><span>Lançar corte feito</span></label>
      </div>
    </fieldset>
    <div class="grid2">${barberField}<label>Serviço<select name="servico_id" required>${serviceOptions}</select></label><label>Dia<input name="appointment_date" type="date" value="${escapeHTML(date)}" required></label><label>Hora<input name="appointment_time" type="time" required></label></div>
    <div id="appointment-suggestions" class="appointment-form-hint">Horários sugeridos<div id="appointment-availability" class="appointment-options" role="status"></div></div>
    <p id="appointment-past-time-hint" class="appointment-form-hint hidden">Digite a hora em que o corte aconteceu.</p>
    <fieldset class="appointment-customer"><legend>Cliente</legend>
      ${searchClients ? '<label>Buscar cliente pelo nome ou telefone<input id="appointment-customer-search" type="search" autocomplete="off"></label><div id="appointment-customer-results" class="appointment-options" aria-live="polite"></div>' : ''}
      ${customerFields(preset, true)}<p id="appointment-customer-hint" class="appointment-form-hint">Salvaremos o contato. Se houver e-mail, enviaremos a confirmação.</p>
    </fieldset>
    <fieldset id="past-appointment-payment" class="hidden" disabled>
      ${paymentOptions({ allowPending: true })}
      <p class="payment-note">Pagamentos registrados aqui entram no Caixa de hoje.</p>
    </fieldset>
    <details class="appointment-notes"><summary>Adicionar observações</summary><label>Observações<textarea name="observacoes" maxlength="500" rows="2"></textarea></label></details>`, 'Novo agendamento', async (data) => {
    const completed = data.appointment_mode === 'realizado';
    delete data.appointment_mode;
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
    const agendaVisible = !$('#agenda').classList.contains('hidden');
    if (agendaVisible) $('#agenda-date').value = data.data_hora.slice(0, 10);
    return refreshAfterAppointment(completed ? 'Corte lançado como concluído' : 'Agendamento salvo');
  }, 'Salvar agendamento');
  bindAppointmentMode(bindAppointmentSuggestions({ barberMode, searchClients }), date);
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
        <span><strong>Ainda não pagou</strong><small>O valor fica em A receber.</small></span>
        <span class="payment-check" aria-hidden="true"></span>
      </span>
    </label>` : '';
  return `<fieldset class="payment-methods"><legend>${allowPending ? 'Como o cliente pagou?' : 'Forma de pagamento'}</legend><div class="payment-options">${options}${pending}</div></fieldset>`;
}

function paymentSummary(appointment) {
  return `<div class="payment-summary">
    <div class="payment-summary-client"><span>Atendimento</span><strong>${escapeHTML(appointment.cliente_nome)}</strong><small>${escapeHTML(appointment.servico)}</small></div>
    <div class="payment-summary-amount"><span>Valor do serviço</span><strong>${money(appointment.preco)}</strong></div>
  </div>`;
}

async function concludeAppointment(id) {
  const appointment = appointmentCache.get(id);
  if (!appointment) return toast('Agendamento não encontrado. Atualize a agenda.');
  fields(`${paymentSummary(appointment)}
    ${paymentOptions({ allowPending: true })}
    <p class="payment-note" id="payment-destination" aria-live="polite">Os pagamentos recebidos aparecem no Caixa de hoje.</p>`,
  'Concluir atendimento', async (data) => {
    const result = await api('/agendamentos/' + id + '/concluir', { method: 'PATCH', body: JSON.stringify(data) });
    const saved = result.agendamento;
    const status = saved.pagamento_pendente ? 'Pagamento pendente' : paymentMethods[saved.forma_pagamento];
    return refreshAfterAppointment(`Atendimento concluído · ${status}`);
  }, 'Registrar e concluir');
  const form = $('#modal-form');
  form.querySelectorAll('[name="forma_pagamento"]').forEach((option) => option.addEventListener('change', () => {
    const pending = option.value === 'pendente';
    $('#modal-submit').textContent = pending ? 'Concluir com pagamento pendente' : 'Registrar e concluir';
    $('#payment-destination').textContent = pending
      ? 'Registre o pagamento na Agenda ou no Caixa quando o cliente pagar.'
      : 'Os pagamentos recebidos aparecem no Caixa de hoje.';
  }));
}

function openPayment(id, fromCash) {
  const appointment = (fromCash ? cashAppointments : appointmentCache).get(id);
  if (!appointment) return toast('Atendimento não encontrado. Atualize a lista.');
  if ($('#modal').open) return;
  const current = recordedPaymentMethods.includes(appointment.forma_pagamento) ? appointment.forma_pagamento : null;
  const title = current ? 'Corrigir forma de pagamento' : 'Registrar pagamento';
  const status = appointment.pagamento_pendente ? 'Pagamento pendente' : paymentMethods[current] || 'Pagamento sem registro';
  fields(`${paymentSummary(appointment)}
    <p class="payment-current">Situação atual <strong>${status}</strong></p>
    ${paymentOptions({ current })}
    ${current ? '<div id="payment-reason" hidden><label>Motivo da correção<textarea name="motivo" rows="2" maxlength="240" disabled></textarea></label></div>' : ''}
    <details class="payment-history">
      <summary>Histórico de pagamento</summary>
      <div class="payment-history-content" aria-live="polite"></div>
    </details>`, title, async (data) => {
    if (current === data.forma_pagamento) throw new Error('Escolha a forma correta para salvar a alteração.');
    if (current && !data.motivo?.trim()) throw new Error('Informe o motivo da correção.');
    await api('/agendamentos/' + id + '/pagamento', { method: 'PATCH', body: JSON.stringify(data) });
    if (fromCash) {
      await loadCash();
      requestAnimationFrame(() => {
        const rowAction = $('#caixa [data-action="appointment-payment"][data-id="' + id + '"]');
        if (!$('#caixa').classList.contains('hidden')) (rowAction || $('#cash-received-title')).focus({ preventScroll: Boolean(current) });
      });
      return current ? 'Forma de pagamento corrigida' : 'Pagamento registrado';
    }
    return refreshAfterAppointment(current ? 'Forma de pagamento corrigida' : 'Pagamento registrado');
  }, current ? 'Salvar correção' : 'Registrar pagamento');
  const form = $('#modal-form');
  if (current) {
    const reason = $('#payment-reason');
    const input = reason.querySelector('textarea');
    form.querySelectorAll('[name="forma_pagamento"]').forEach((option) => option.addEventListener('change', () => {
      const changed = option.value !== current;
      reason.hidden = !changed;
      input.disabled = !changed;
      input.required = changed;
    }));
  }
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
      const description = event.acao === 'corrigido' ? `${previous} → ${next}` : next;
      const stamp = new Date(event.criado_em).toLocaleString('pt-BR', {
        timeZone: shopTimeZone, dateStyle: 'short', timeStyle: 'short'
      });
      return `<li><strong>${description}</strong><small>${escapeHTML(event.usuario_nome || 'Usuário')} · ${stamp}</small>${event.motivo ? `<p>${escapeHTML(event.motivo)}</p>` : ''}</li>`;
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

async function loadServices() {
  services = await api('/servicos');
  $('#service-grid').innerHTML = services.map((service) => `<article class="media-card"><div class="admin-card-photo service-admin-photo">${service.imagem_url ? `<img src="${escapeHTML(service.imagem_url)}" alt="${escapeHTML(service.nome)}" loading="lazy">` : '<img src="/assets/cortaflow-icon-default.png" alt="CortaFlow">'}</div><div class="admin-card-body"><span class="badge">${service.duracao_minutos} minutos</span><h3>${escapeHTML(service.nome)}</h3><p>${escapeHTML(service.descricao || 'Sem descrição')}</p><strong>${money(service.preco)}</strong><footer><button class="link" type="button" data-action="edit-service" data-id="${service.id}">Editar</button><button class="danger" type="button" data-action="remove-service" data-id="${service.id}">Desativar</button></footer></div></article>`).join('') || '<p class="empty">Cadastre o primeiro serviço oferecido pela barbearia.</p>';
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
    $('#cash-description').textContent = 'Acompanhe os pagamentos e as pendências dos seus atendimentos.';
    $('#metric-revenue-label').textContent = 'MEU FATURAMENTO HOJE';
    $('#metric-revenue-note').textContent = 'somente meus serviços realizados';
    $('#metric-team-label').textContent = 'MINHA COMISSÃO HOJE';
    $('#metric-team-note').textContent = 'calculada somente nos meus serviços';
    $('#agenda-heading').textContent = 'Minha agenda';
    $('#agenda-description').textContent = 'Consulte e atualize somente os seus horários.';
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

function renderFinanceCharts(result) {
  const days = new Map();
  const annual = result.periodo === 'anual';
  const add = (rawDate, key, amount) => {
    const date = String(rawDate || '').slice(0, annual ? 7 : 10);
    if (!date) return;
    const item = days.get(date) || { income: 0, outflow: 0 };
    item[key] += Number(amount || 0);
    days.set(date, item);
  };
  (result.atendimentos_detalhes || []).forEach((item) => add(item.data_hora, 'income', item.preco));
  (result.vendas_detalhes || []).forEach((item) => add(item.data_hora || item.criado_em, 'income', item.total_venda));
  (result.despesas || []).forEach((item) => add(item.data, 'outflow', item.valor));
  let points = annual
    ? Array.from({ length: 12 }, (_, index) => {
      const date = `${result.ano}-${String(index + 1).padStart(2, '0')}`;
      return [date, days.get(date) || { income: 0, outflow: 0 }];
    })
    : [...days.entries()].sort(([a], [b]) => a.localeCompare(b));
  if (result.periodo === 'mensal') points = points.slice(-7);
  const series = points.length ? points : [['', { income: 0, outflow: 0 }]];
  const max = Math.max(1, ...series.flatMap(([, item]) => [item.income, item.outflow]));
  const width = 680, height = 210, left = 38, right = 12, top = 18, bottom = 30, chartWidth = width - left - right, chartHeight = height - top - bottom;
  const xy = (index, value) => [left + (series.length === 1 ? chartWidth / 2 : index * chartWidth / (series.length - 1)), top + chartHeight - value / max * chartHeight];
  const path = (key) => series.map(([, item], index) => { const [x, y] = xy(index, item[key]); return `${index ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`; }).join(' ');
  const grid = [0, .25, .5, .75, 1].map((step) => { const y = top + chartHeight * step; return `<line x1="${left}" y1="${y}" x2="${width-right}" y2="${y}"/><text x="4" y="${y+4}">${money(max * (1-step)).replace(',00','')}</text>`; }).join('');
  const labels = series.map(([date], index) => {
    if (!annual && index % Math.ceil(series.length / 7) !== 0) return '';
    const [x] = xy(index, 0);
    const label = annual
      ? new Date(`${date}-01T12:00:00`).toLocaleDateString('pt-BR', { month: 'short' }).replace('.', '')
      : new Date(`${date}T12:00:00`).toLocaleDateString('pt-BR', { day: '2-digit', month: 'short' });
    return `<text x="${x}" y="${height-5}" text-anchor="middle">${date ? label : '—'}</text>`;
  }).join('');
  $('#finance-breakdown').innerHTML = `<div class="finance-line-chart"><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Faturamento e despesas cadastradas ao longo do período"><g class="chart-grid">${grid}${labels}</g><path class="finance-income-line" d="${path('income')}"/><path class="finance-outflow-line" d="${path('outflow')}"/></svg></div>`;
  const groups = Object.values((result.despesas || []).reduce((all, item) => { const label = item.categoria_label || expenseCategories[item.categoria] || 'Outros'; all[label] = (all[label] || 0) + Number(item.valor || 0); return all; }, {}));
  const entries = Object.entries((result.despesas || []).reduce((all, item) => { const label = item.categoria_label || expenseCategories[item.categoria] || 'Outros'; all[label] = (all[label] || 0) + Number(item.valor || 0); return all; }, {}));
  const total = Number(result.despesas_total || 0);
  let cursor = 0;
  const stops = entries.map(([, value], index) => { const end = cursor + (total ? value / total * 100 : 0); const tone = ['#111216','#585a60','#a9abb0','#dedfe2'][index % 4]; const stop = `${tone} ${cursor}% ${end}%`; cursor = end; return stop; }).join(',') || '#ececef 0 100%';
  const legend = entries.map(([label, value], index) => `<li><i class="expense-dot dot-${index % 4}"></i><span>${escapeHTML(label)}</span><b>${money(value)}</b><small>${total ? (value / total * 100).toLocaleString('pt-BR',{maximumFractionDigits:1}) : 0}%</small></li>`).join('') || '<li><span>Nenhuma despesa cadastrada</span></li>';
  $('#expense-list').innerHTML = `<div class="expense-visual"><div class="expense-donut" style="background:conic-gradient(${stops})"><span><b>${money(total)}</b><small>Total</small></span></div><ul class="expense-legend-list">${legend}</ul></div>`;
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
    <div class="cash-row-method">${method ? `${paymentIcon(method)}<span>${paymentMethods[method]}</span>` : '<span>Em aberto</span>'}${stamp ? `<time datetime="${escapeHTML(timestamp)}">${stamp}</time>` : ''}</div>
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
    $('#cash-received-count').textContent = received.length === 1 ? '1 pagamento recebido' : `${received.length} pagamentos recebidos`;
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
  status.textContent = 'Calculando o resultado…';
  let result, params;
  try {
    params = financeQuery();
    result = await api('/financeiro/resumo?' + params);
  } catch (error) {
    if (request === financeRequest) status.textContent = error.message;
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
  $('#finance-revenue').textContent = money(result.faturamento_total);
  $('#finance-outflows').textContent = money(outflows);
  $('#finance-outflow-commissions').textContent = money(commissions);
  $('#finance-outflow-products').textContent = money(productCosts);
  $('#finance-outflow-expenses').textContent = money(expenses);
  $('#finance-outflow-scope').hidden = !barberId;
  $('#finance-profit').textContent = money(result.lucro_liquido);
  $('#finance-margin').textContent = `${Number(result.margem_liquida).toLocaleString('pt-BR', { maximumFractionDigits: 1 })}%`;
  $('#expense-total').textContent = money(result.despesas_total);
  const payments = result.recebimentos_servicos || {};
  for (const method of Object.keys(paymentMethods)) {
    $('#finance-payment-' + method).textContent = money(payments[method] || 0);
  }
  $('#finance-payment-pending-value').textContent = money(payments.pendente);
  $('#finance-payment-pending').hidden = !Number(payments.pendente);
  $('#finance-payment-legacy').hidden = !Number(payments.sem_registro);
  $('.finance-profit-card').classList.toggle('is-negative', Number(result.lucro_liquido) < 0);
  renderFinanceCharts(result);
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

function renderInsightPlot(points, type) {
  const bars = type === 'count';
  const host = $(bars ? '#attendance-chart' : '#revenue-chart');
  const max = Math.max(0, ...points.map(p => p[type]));
  if (!max) {
    host.innerHTML = `<p class="ins-empty">${bars ? 'Nenhum atendimento concluído neste período.' : 'Sem faturamento neste período.'}</p>`;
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
  const labels = Array.from({length: Math.min(6, points.length)}, (_, i) => {
    const index = Math.round(i * (points.length - 1) / Math.max(1, Math.min(5, points.length - 1)));
    return `<span class="ins-tick" style="left:${x(index)/10}%">${points[index].label}</span>`;
  }).join('');
  let art;
  if (bars) {
    const bw = Math.min(85, 650 / points.length);
    art = points.map((p, i) => `<rect x="${x(i) - bw / 2}" y="${y(p.count)}" width="${bw}" height="${200-y(p.count)}"
      rx="6" ry="3" class="${p.count === max ? 'is-peak' : ''}"/>`).join('');
  } else {
    const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(i)} ${y(p[type])}`).join(' ');
    art = `<defs><linearGradient id="ins-ink" x1="0" x2="0" y1="0" y2="1">
      <stop stop-color="currentColor" stop-opacity=".23"/><stop offset="1" stop-color="currentColor" stop-opacity=".01"/>
      </linearGradient></defs>
      <path d="${path} L${x(points.length-1)} 200 L${x(0)} 200 Z" fill="url(#ins-ink)"/>
      <path d="${path}" stroke="currentColor" stroke-width="2.6" vector-effect="non-scaling-stroke" fill="none" stroke-linejoin="round"/>`;
  }
  const end = points.length - 1;
  const name = bars ? 'Atendimentos' : type === 'sales' ? 'Faturamento' : 'Faturamento acumulado';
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
bindTheme();
bindPricing();
bindPwaInstall();
$('#push-notifications').onclick = togglePushNotifications;
$('#push-test').onclick = sendPushTest;
if (token) start();
else location.replace('/');
