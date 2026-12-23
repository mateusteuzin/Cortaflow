(() => {
  'use strict';
  const apple = /iPhone|iPad|iPod/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const embedded = /Instagram|FBAN|FBAV|Line\/|; wv\)/i.test(navigator.userAgent);
  const dialog = document.querySelector('#pwa-install-dialog');
  const buttons = [...document.querySelectorAll('[data-install-app]')];
  let deferred = null;
  let installed = standalone();
  function refresh() {
    buttons.forEach(button => {
      button.classList.toggle('install-ready', !!deferred);
      button.classList.toggle('is-installed', installed);
      button.querySelector('span').textContent = installed ? 'Aplicativo instalado' : 'Instalar CortaFlow';
      button.disabled = installed;
    });
  }
  function instructions() {
    const ios = dialog.querySelector('[data-install-ios]');
    const browser = dialog.querySelector('[data-install-browser]');
    ios.classList.toggle('hidden', !apple);
    browser.classList.toggle('hidden', apple);
    dialog.querySelector('[data-install-external]').hidden = !embedded;
    if (!dialog.open) dialog.showModal();
  }
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    deferred = event;
    refresh();
  });
  window.addEventListener('appinstalled', () => {
    installed = true;
    deferred = null;
    refresh();
    if (dialog.open) dialog.close();
    toast('CortaFlow instalado. Abra pelo ícone na tela inicial.');
  });
  for (const button of buttons) button.addEventListener('click', async () => {
    if (installed) return;
    if (!deferred || embedded || apple) return instructions();
    const promptEvent = deferred;
    deferred = null;
    refresh();
    try {
      await promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      if (choice.outcome === 'accepted' && !installed) toast('Instalação iniciada.');
    } catch { instructions(); }
  });
  refresh();
  const share = document.querySelector('[data-share-pwa]');
  if (share) share.addEventListener('click', async () => {
    const url = new URL('/#aplicativo', location.origin).href;
    try {
      if (navigator.share) await navigator.share({title:'CortaFlow',text:'Instale o CortaFlow no celular',url});
      else {
        await navigator.clipboard.writeText(url);
        toast('Link de instalação copiado.');
      }
    } catch (error) {
      if (error.name !== 'AbortError') window.prompt('Copie o link de instalação', url);
    }
  });
  const status = document.createElement('div');
  status.className = 'cf-network';
  status.setAttribute('role','status');
  status.textContent = 'Sem conexão. Reconecte para consultar ou salvar dados.';
  document.body.append(status);
  function updateConnection() { status.hidden = navigator.onLine; }
  window.addEventListener('online',updateConnection);
  window.addEventListener('offline',updateConnection);
  updateConnection();
  window.CFInstall = {apple, standalone};
})();
