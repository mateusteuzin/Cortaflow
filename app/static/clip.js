/* The interpreter can only suggest intents. All reads use scoped panel endpoints.
   The normal appointment dialog owns validation and the only write. */
window.ClipUI = (() => {
  const el = id => document.getElementById('clip-' + id);
  const dialog = el('window'), log = el('log'), input = el('text'), team = el('team');
  const mic = el('mic'), launch = el('launch');
  const norm = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const contains = (a,b) => Boolean(norm(b)) && (' ' + norm(a) + ' ').includes(' ' + norm(b) + ' ');
  const staff = () => sessionContext.perfil === 'barbeiro';
  const roster = () => barbers.filter(b => b.ativo);
  const shortDate = iso => iso.slice(0,10).split('-').reverse().slice(0,2).join('/');
  let busy = false, listening = null, timer, generation = 0;

  function say(text, user = false, action) {
    const p = document.createElement('p');
    p.textContent = text;
    if (user) p.className = 'clip-user';
    if (action) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = 'Revisar corte';
      b.onclick = () => {
        if (busy || listening) return;
        b.remove();
        dialog.close();
        action();
      };
      p.append(b);
    }
    log.append(p);
    while (log.children.length > 40) log.firstChild.remove();
    log.scrollTop = log.scrollHeight;
  }

  function state(label = 'Assistente do CortaFlow') {
    el('state').textContent = label;
    dialog.classList.toggle('thinking', busy);
    dialog.classList.toggle('listening', !!listening);
    mic.setAttribute('aria-pressed', String(!!listening));
    mic.setAttribute('aria-label', listening ? 'Parar de ouvir' : 'Ditar mensagem');
    mic.disabled = busy;
    for (const item of dialog.querySelectorAll('#clip-prompts button,#clip-send,#clip-team,#clip-log button')) {
      item.disabled = busy || !!listening;
    }
    input.readOnly = !!listening;
    input.placeholder = listening ? 'Ouvindo… toque para parar' : 'Pergunte ao Clip';
  }

  function syncPrivacy() {
    el('privacy').textContent = Boolean(sessionContext.clip_cloud)
      ? 'Perguntas simples ficam no CortaFlow. A Groq recebe o áudio e pedidos complexos. Evite dados sensíveis.'
      : 'Comandos locais. O ditado pode usar o serviço de voz do navegador.';
  }

  function enable() {
    launch.hidden = false;
    syncPrivacy();
  }

  function open() {
    const selected = team.value;
    team.replaceChildren();
    if (!staff()) team.add(new Option('Toda a equipe', ''));
    for (const b of roster()) team.add(new Option(b.nome, b.id));
    if (roster().some(b => String(b.id) === selected)) team.value = selected;
    if (!log.children.length) say('Oi! Sou o Clip. Posso consultar seus horários, conferir o caixa ou preparar um corte para você revisar.\n\nExperimente “Fiz um degradê no João às 10h, pago no Pix”.');
    dialog.showModal();
    log.scrollTop = log.scrollHeight;
    if (matchMedia('(pointer:fine)').matches) input.focus();
  }

  function matchService(text, detail) {
    const matches = services.filter(s => contains(text,s.nome) || contains(detail,s.nome));
    if (matches.length === 1) return matches[0];
    const words = norm(detail || text).split(' ').filter(w => w.length > 3 && !['corte','cabelo','cliente','hoje'].includes(w));
    const possible = services.filter(s => words.some(w => contains(s.nome,w)));
    return possible.length === 1 ? possible[0] : services.length === 1 ? services[0] : null;
  }

  function chooseBarber(intent,text) {
    if (staff()) return roster()[0];
    const specified = intent.action === 'registrar' ? intent.professional : intent.professional || text;
    const possible = roster().filter(b => contains(specified,b.nome) || contains(specified,b.nome.split(' ')[0]));
    if (possible.length === 1) return possible[0];
    if (intent.professional || possible.length > 1) throw Error('Escolha um profissional no topo e repita a pergunta sem o nome.');
    return roster().find(b => String(b.id) === team.value) || null;
  }

  function draft(intent, person, service) {
    if (!roster().length || !services.length) return say('Cadastre um profissional e um serviço antes de lançar o corte.');
    if (intent.period !== 'dia' || intent.day > shopDateTime().slice(0,10)) return say('Para lançar um corte já feito, informe o dia em que ele aconteceu.');
    const barber = person || (roster().length === 1 ? roster()[0] : null);
    const price = service ? service.nome + ' · ' + money(service.preco) : 'Selecione o serviço';
    const pay = paymentMethods[intent.payment] || 'Escolha o pagamento';
    const info = [intent.client || 'Informe o cliente',shortDate(intent.day),intent.hour].filter(Boolean).join(' · ');
    const message = info + '\n' + price + '\n' + (barber?.nome || 'Escolha o profissional') + ' · ' + pay;
    log.querySelectorAll('button').forEach(b => b.remove());
    say(message + '\n\nVale o preço do serviço cadastrado. Nada foi salvo.', false, () => {
      openAppointment(null, {clip:true, completed:true, date:intent.day, hour:intent.hour, cliente_nome:intent.client,
        payment:intent.payment, service:service?.id, barber:barber?.id});
    });
  }

  async function answer(intent,text) {
    const {action,day,start,end,period} = intent;
    if (action === 'ajuda') return say('Posso consultar agenda, horários livres, cortes, comissão, faturamento e caixa. Para registrar, diga “Lançar corte” e os detalhes.');
    const person = chooseBarber(intent,text);
    const title = (person?.nome || 'Toda a equipe') + ' · ' + (start === end ? shortDate(day) : shortDate(start) + ' a ' + shortDate(end));
    const service = matchService(text,intent.service);
    if (action === 'registrar') return draft(intent,person,service);
    if (action === 'livres') {
      if (period !== 'dia') return say('Qual dia você quer consultar? Por exemplo, “Horários livres amanhã para degradê”.');
      const people = person ? [person] : roster();
      if (!people.length) return say('Não há profissionais ativos.');
      if (people.length > 6) return say('Escolha um profissional no topo para consultar os horários.');
      const lines = await Promise.all(people.map(async b => {
        const params = new URLSearchParams({data:day,barbeiro_id:b.id});
        if (service) params.set('servico_id',service.id);
        const {horarios} = await api('/agendamentos/horarios-disponiveis?' + params);
        return b.nome + ' · ' + (horarios.join(', ') || 'Sem vagas');
      }));
      return say(shortDate(day) + ' · ' + (service ? service.nome + ' (' + service.duracao_minutos + ' min)' : 'Intervalos de 30 min') + '\n' + lines.join('\n'));
    }
    if (['agenda','proximo'].includes(action)) {
      if (period === 'mes') return say('Consigo listar a agenda de um dia ou de uma semana. Qual data você quer ver?');
      const path = period === 'semana' ? '/agendamentos/semana?inicio=' + start + '&fim=' + end : '/agendamentos?data=' + day;
      const now = shopDateTime();
      const items = (await api(path)).filter(a => (!person || a.barbeiro_id === person.id) &&
        ['agendado','confirmado','em_andamento'].includes(a.status) &&
        (action !== 'proximo' || a.data_hora.slice(0,16) >= now));
      const rows = items.slice(0,action === 'proximo' ? 1 : 10).map(a =>
        (start !== end ? shortDate(a.data_hora) + ' ' : '') + a.data_hora.slice(11,16) + ' · ' + a.cliente_nome + ' · ' + a.servico +
        (person ? '' : ' (' + a.barbeiro_nome + ')'));
      const more = action === 'agenda' && items.length > 10 ? '\nMais ' + (items.length - 10) + ' na Agenda.' : '';
      return say(title + '\n' + (rows.join('\n') || 'Nenhum horário marcado nesse período.') + more);
    }
    if (action === 'caixa') {
      if (period !== 'dia') return say('O caixa usa o dia do recebimento. Pergunte “Quanto entrou ontem?” ou consulte o faturamento do período.');
      const cash = await api('/financeiro/caixa-hoje?data=' + day);
      const rows = person ? cash.recebimentos.filter(r => r.barbeiro_id === person.id) : cash.recebimentos;
      const totals = recordedPaymentMethods.map(m => rows.filter(r => r.forma_pagamento === m)
        .reduce((sum,r) => sum + Math.round(Number(r.preco)*100),0) / 100);
      const pending = person ? cash.pendencias.filter(r => r.barbeiro_id === person.id)
        .reduce((sum,r) => sum + Number(r.preco),0) : cash.a_receber;
      return say(title + '\nRecebido no dia: ' + money(totals.reduce((a,b)=>a+b,0)) + '\n' +
        recordedPaymentMethods.map((m,i) => paymentMethods[m] + ' ' + money(totals[i])).join(' · ') +
        '\nEm aberto, incluindo outros dias: ' + money(pending));
    }
    if (staff()) {
      if (period === 'semana') {
        const items = await api('/agendamentos/semana?inicio=' + start + '&fim=' + end);
        const done = items.filter(a => ['realizado','concluido'].includes(a.status));
        const total = done.reduce((sum,a) => sum + Math.round(Number(a.preco)*100),0) / 100;
        return say(title + '\nAtendimentos concluídos: ' + done.length + '\nServiços: ' + money(total) +
          (action === 'comissao' ? '\nPara a comissão, consulte o dia ou o mês.' : ''));
      }
      const own = period === 'dia' ? await api('/barbeiro/resumo?data=' + day) :
        (await api('/barbeiro/insights?periodo=mensal&ano=' + start.slice(0,4) + '&mes=' + Number(start.slice(5,7)))).total;
      return say(title + '\nAtendimentos concluídos: ' + (own.cortes ?? own.atendimentos) +
        '\nServiços: ' + money(own.faturamento) + '\nSua comissão: ' + money(own.comissao));
    }
    const params = new URLSearchParams({periodo:'personalizado',data_inicio:start,data_fim:end});
    if (person) params.set('barbeiro_id',person.id);
    const report = await api('/financeiro/resumo?' + params);
    const count = 'Atendimentos concluídos: ' + report.atendimentos;
    const commission = 'Comissões: ' + money(report.comissoes);
    if (action === 'cortes' || action === 'comissao') {
      const perBarber = new Map();
      if (!person) for (const row of report.atendimentos_detalhes || []) {
        const sum = perBarber.get(row.barbeiro_nome) || 0;
        perBarber.set(row.barbeiro_nome, sum + (action === 'cortes' ? 1 : Math.round(Number(row.comissao)*100)));
      }
      const lines = Array.from(perBarber, ([name,n]) => name + ' · ' + (action === 'cortes' ? n : money(n/100)));
      const summary = action === 'cortes' ? count + '\nServiços: ' + money(report.faturamento_servicos) : commission + '\n' + count;
      return say([title, summary, ...lines].join('\n'));
    }
    return say(title + '\nFaturamento: ' + money(report.faturamento_total) + '\n' + commission +
      '\nCusto dos produtos: ' + money(report.custos_produtos) +
      (person ? '\nResultado antes das despesas gerais: ' : '\nDespesas: ' + money(report.despesas_total) + '\nLucro líquido: ') +
      money(report.lucro_liquido) + '\nConsulte o caixa para ver valores recebidos.');
  }

  async function ask(text) {
    text = text.trim();
    if (busy || listening || !text) return;
    busy = true;
    state('Consultando…');
    say(text,true);
    try {
      const intent = await api('/clip/interpretar',{method:'POST',body:JSON.stringify({text,cloud:Boolean(sessionContext.clip_cloud)})});
      if (intent.fallback) {
        const reason = {
          limit: 'A Groq atingiu o limite de uso. Tente novamente mais tarde.',
          access: 'A Groq não autorizou o acesso.',
          request: 'A Groq recusou o pedido.',
          timeout: 'A Groq demorou para responder.',
          connection: 'Não consegui me conectar à Groq.',
          provider: 'A Groq retornou um erro temporário.',
          format: 'Não consegui interpretar todos os detalhes da resposta.'
        }[intent.fallback_reason] || 'Não consegui interpretar o pedido completo.';
        say(reason + ' Vou usar o modo local. Confira os filtros e a data.');
      }
      await answer(intent,text);
    } catch (error) {
      say(error.message || 'Não consegui consultar. Tente de novo.');
    } finally {
      busy = false;
      state();
    }
  }

  const speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  function release() {
    clearTimeout(timer);
    listening = null;
    state();
  }

  function stop(cancel = false) {
    const active = listening;
    if (!active) return;
    if (cancel) { generation++; release(); }
    if (active.stop) active.stop(cancel);
  }

  async function dictate() {
    if (busy) return;
    if (listening) return stop();
    const id = ++generation;
    const original = input.value.trim();
    function transcript(value) {
      if (!dialog.open || id !== generation) return;
      input.value = [original,value].filter(Boolean).join(' ').slice(0,600);
      state('Confira o texto antes de enviar');
    }
    listening = {};
    state('Ouvindo…');
    try {
      if (!Boolean(sessionContext.clip_cloud)) {
        if (!speech) throw Error('Este navegador não oferece ditado. Use o microfone do teclado ou digite a mensagem.');
        const recognition = new speech();
        recognition.lang = 'pt-BR';
        recognition.interimResults = false;
        recognition.onresult = event => transcript(event.results[0][0].transcript);
        recognition.onerror = event => {
          if (id !== generation) return;
          say(event.error === 'not-allowed' ? 'Permita o microfone no navegador ou escreva seu pedido.' :
            'Não consegui ouvir. Tente de novo ou use o teclado.');
          release();
        };
        recognition.onend = () => { if (id === generation) release(); };
        listening.stop = cancel => cancel ? recognition.abort() : recognition.stop();
        recognition.start();
      } else {
        const type = ['audio/webm','audio/mp4','audio/ogg'].find(t => window.MediaRecorder?.isTypeSupported(t));
        if (!type || !navigator.mediaDevices?.getUserMedia) throw Error('Gravação indisponível. Use o microfone do teclado.');
        const stream = await navigator.mediaDevices.getUserMedia({audio:true});
        const cleanup = () => stream.getTracks().forEach(track => track.stop());
        if (id !== generation || !dialog.open) { cleanup(); return; }
        try {
          const recorder = new MediaRecorder(stream,{mimeType:type});
          const chunks = [];
          recorder.ondataavailable = event => chunks.push(event.data);
          recorder.onstop = async () => {
            cleanup();
            if (id !== generation || !dialog.open) return;
            busy = true;
            release();
            state('Transcrevendo…');
            try {
              const result = await api('/clip/transcrever',{method:'POST',headers:{'Content-Type':type},body:new Blob(chunks,{type})});
              transcript(result.text);
            } catch (error) { if (id === generation) say(error.message); }
            finally { busy = false; state(); }
          };
          listening.stop = () => {
            if (recorder.state !== 'inactive') recorder.stop();
            cleanup();
          };
          recorder.start();
        } catch (error) { cleanup(); throw error; }
      }
      timer = setTimeout(() => stop(),30000);
    } catch (error) {
      if (id !== generation) return;
      release();
      say(error.name === 'NotAllowedError' ? 'Permita o uso do microfone ou digite a mensagem.' :
        error.name === 'Error' ? error.message : 'Microfone indisponível. Você pode digitar a mensagem.');
    }
  }

  launch.onclick = open;
  function closeChat() {
    stop(true);
    dialog.close();
  }
  el('close').onclick = closeChat;
  dialog.addEventListener('cancel', () => stop(true));
  dialog.addEventListener('close', () => { generation++; stop(true); });
  dialog.addEventListener('click',event => {
    if (event.target === dialog) closeChat();
  });
  window.addEventListener('pagehide', () => stop(true));
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(true); });
  mic.onclick = dictate;
  el('form').onsubmit = event => {
    event.preventDefault();
    if (!busy && !listening && input.value.trim()) {
      ask(input.value);
      input.value = '';
    }
  };
  el('prompts').querySelectorAll('button').forEach(b => b.onclick = () => ask(b.dataset.ask));
  return { enable, saved: name => say('Corte de ' + name + ' registrado no painel.') };
})();
