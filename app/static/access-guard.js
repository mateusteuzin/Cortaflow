window.CFAccess = (() => {
  const post = (api, path, body) => api('/auth/2fa/' + path, {method:'POST', body:JSON.stringify(body)});
  const password = '<label>Senha atual<input name="senha" type="password" autocomplete="current-password" required maxlength="72"></label>';
  const code = '<label>Código do aplicativo ou de recuperação<input name="code" autocomplete="one-time-code" autocapitalize="characters" required minlength="6" maxlength="30" placeholder="000000"></label>';

  function promptStep(title, text, fields, button, action, mustSave = false) {
    return new Promise((resolve, reject) => {
      const dialog = document.createElement('dialog');
      dialog.className = 'cf-guard';
      dialog.setAttribute('aria-labelledby', 'cf-guard-title');
      dialog.innerHTML = '<form><strong>CortaFlow · Segurança</strong><h2 id="cf-guard-title"></h2><p></p>' +
        fields + '<div role="alert"></div><button type="submit"></button>' +
        (mustSave ? '' : '<button type="button">Cancelar</button>') + '</form>';
      const form = dialog.querySelector('form');
      const submit = form.querySelector('[type=submit]');
      const cancel = form.querySelector('[type=button]');
      const alert = form.querySelector('[role=alert]');
      form.querySelector('h2').textContent = title;
      form.querySelector('p').textContent = text;
      submit.textContent = button;
      const finish = () => { dialog.close(); dialog.remove(); };
      const abort = () => {
        if (submit.disabled || mustSave) return;
        finish();
        reject(new Error('Verificação cancelada.'));
      };
      if (cancel) cancel.onclick = abort;
      dialog.oncancel = event => { event.preventDefault(); abort(); };
      dialog.onkeydown = event => event.stopPropagation();
      form.onsubmit = async event => {
        event.preventDefault();
        if (submit.disabled) return;
        submit.disabled = true;
        alert.textContent = '';
        try {
          const data = Object.fromEntries(new FormData(form));
          if (data.code) data.code = data.code.trim();
          const result = await action(data);
          finish();
          resolve(result);
        } catch (error) {
          alert.textContent = error.message || 'Tente de novo.';
          submit.disabled = false;
          const input = form.elements.code || form.elements.senha;
          input?.select();
        }
      };
      document.body.append(dialog);
      dialog.showModal();
      dialog.querySelector('input')?.focus({preventScroll:true});
    });
  }

  function verify(challenge, api) {
    return promptStep('Confirme seu acesso', 'Abra o autenticador e digite o código de 6 dígitos. Se perdeu o celular, use um dos códigos de recuperação. Esta etapa expira em 3 minutos.',
      code, 'Entrar no painel', data => post(api, 'verificar', {challenge, code:data.code}));
  }

  function bind(context, api, saveToken) {
    const manage = document.getElementById('cf-security-manage');
    const status = document.getElementById('cf-security-status');
    if (!manage || typeof context.two_factor_enabled !== 'boolean') return;
    manage.closest('.cf-security').hidden = false;
    const render = () => {
      manage.textContent = context.two_factor_enabled ? 'Desativar' : 'Ativar proteção';
      status.textContent = context.two_factor_enabled ? 'Ativa · Código exigido a cada nova entrada.' :
        'Use um aplicativo autenticador para proteger seu acesso mesmo se descobrirem a senha.';
    };
    render();
    manage.onclick = async () => {
      manage.disabled = true;
      try {
        if (context.two_factor_enabled) {
          const result = await promptStep('Desativar verificação?', 'Sua conta perderá esta proteção. Use um código novo. Os códigos de recuperação serão invalidados.',
            password + code, 'Confirmar desativação', data => post(api, 'desativar', data));
          saveToken(result.access_token);
          context.two_factor_enabled = false;
        } else {
          const setup = await promptStep('Proteja sua conta', 'Confirme sua senha do CortaFlow. Tenha em mãos o Google Authenticator, Microsoft Authenticator ou outro aplicativo compatível.',
            password, 'Continuar', data => post(api, 'preparar', data));
          const confirm = promptStep('Conecte seu autenticador', 'Escaneie o QR no aplicativo ou digite a chave manualmente. Confirme em até 5 minutos. As demais sessões serão encerradas.',
            '<img alt="QR de configuração"><details><summary>Ver chave para configuração manual</summary><code></code></details>' +
            '<label>Código de 6 dígitos<input name="code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" required maxlength="6" placeholder="000000"></label>',
            'Ativar verificação', data => post(api, 'ativar', {setup:setup.setup, code:data.code}));
          document.querySelector('.cf-guard img').src = setup.qr;
          document.querySelector('.cf-guard code').textContent = setup.secret;
          const result = await confirm;
          context.two_factor_enabled = true;
          saveToken(result.access_token);
          render();
          const saved = promptStep('Guarde seus códigos', 'A verificação está ativa. Guarde estes 8 códigos em local seguro, separado do celular. Cada um vale uma vez e esta lista não será exibida novamente.',
            '<pre tabindex="0"></pre><label class="cf-ack"><input type="checkbox" required> Guardei os códigos</label>',
            'Concluir', () => true, true);
          document.querySelector('.cf-guard pre').textContent = result.codes.join('\n');
          await saved;
        }
      } catch (error) {
        if (error.message !== 'Verificação cancelada.') toast(error.message);
      } finally {
        render();
        manage.disabled = false;
      }
    };
  }
  return {verify, bind};
})();
