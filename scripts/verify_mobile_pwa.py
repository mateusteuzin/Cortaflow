"""Synthetic mobile install, push and navigation tests. No requests to production."""
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

STATIC = Path(__file__).resolve().parents[1] / 'app/static'
ART = STATIC.parents[1] / 'artifacts' / 'pwa'
HOST = 'https://cortaflow.example'
IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_3 like Mac OS X) AppleWebKit/605.1.15 Version/18.3 Mobile/15E148 Safari/604.1'
ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 Chrome/133.0.0.0 Mobile Safari/537.36'

def check(browser, iphone, panel, barber=False):
    width = 390 if iphone else 360
    page = browser.new_page(viewport={'width':width,'height':820},is_mobile=True,has_touch=True,
                            user_agent=IPHONE if iphone else ANDROID,service_workers='block',reduced_motion='reduce')
    page.set_default_timeout(5000)
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    def route(r):
        path=urlparse(r.request.url).path
        if not r.request.url.startswith(HOST+'/'):
            return r.abort()
        if path.startswith('/api/'):
            role='barbeiro' if barber else 'administrador'
            shop={'nome':'Barbearia Central','slug':'teste','telefone':'','email_notificacoes':'teste@example.com'}
            member={'id':1,'nome':'Mateus','ativo':True,'comissao_percentual':40}
            data={
                '/api/config/status':{},
                '/api/painel/contexto':{'perfil':role,'nome':'Mateus','barbeiro_id':1 if barber else None,
                    'assinatura':{'active':True,'plan':'premium','features':['relatorios','exportacoes']}},
                '/api/painel/resumo':{'total':215,'cortes':4,'estoque':[],'fidelidade':[],'agendamentos':[]},
                '/api/barbearia/perfil':shop,'/api/barbearia/barbeiros':[member],'/api/barbeiro/me':member,
                '/api/barbeiro/resumo':{'faturamento':215,'cortes':4,'comissao':86},
                '/api/financeiro/caixa-hoje':{'recebido':180,'a_receber':35,'recebimentos':[],'pendencias':[],'por_forma':{}},
                '/api/push/config':{'enabled':True,'public_key':'YWJj','subscribed':False}
            }.get(path,[])
            return r.fulfill(json=data)
        f=STATIC/({'/':'landing.html','/painel':'index.html'}.get(path,path.lstrip('/')))
        if f.is_file(): return r.fulfill(path=str(f))
        return r.abort()
    page.route('**/*',route)
    if panel:
        page.add_init_script("""localStorage.setItem('token','synthetic');
        Object.defineProperty(navigator,'standalone',{value:true});
        window.pushCalls=[];
        window.Notification={permission:'default',requestPermission:async()=>{
          window.pushCalls.push(navigator.userActivation.isActive);return 'granted'}};
        Object.defineProperty(navigator,'serviceWorker',{value:{register:async()=>{},ready:Promise.resolve({
         pushManager:{getSubscription:async()=>null,subscribe:async()=>({toJSON:()=>({})})}})}});""")
    page.goto(HOST+('/painel' if panel else '/'),wait_until='domcontentloaded')
    label='iphone' if iphone else 'android'
    if not panel:
        button=page.locator('.cf-quick-install')
        button.wait_for()
        page.evaluate('document.fonts.ready')
        assert button.bounding_box()['y']+button.bounding_box()['height'] < page.locator('.machine .phone').bounding_box()['y']
        page.screenshot(path=str(ART/(label+'-home.png')))
        button.click()
        page.wait_for_selector('[data-install-ios]:visible' if iphone else '[data-install-browser]:visible')
        page.screenshot(path=str(ART/(label+'-install.png')))
        page.click('#pwa-install-dialog .pwa-install-done')
        if not iphone:
            page.evaluate("""()=>{ const e=new Event('beforeinstallprompt',{cancelable:true});
                e.prompt=async()=>window.didPrompt=true;e.userChoice=Promise.resolve({outcome:'dismissed'});
                window.dispatchEvent(e); }""")
            button.click()
            assert page.evaluate('window.didPrompt')
        page.evaluate("window.dispatchEvent(new Event('appinstalled'))")
        assert button.is_disabled()
    else:
        page.wait_for_selector('#shortcuts:visible')
        page.wait_for_selector('[data-shortcut=clip]:visible')
        page.screenshot(path=str(ART/(label+'-'+('barber' if barber else 'owner')+'.png')))
        assert page.locator('[data-shortcut=clientes]').is_visible()!=barber
        for dest in ['agenda','caixa','dashboard']:
            page.click('[data-shortcut='+dest+']')
            page.wait_for_selector('#'+dest+':visible')
            assert page.locator('[data-shortcut='+dest+']').get_attribute('aria-current')=='page'
        page.click('[data-shortcut=clip]')
        page.wait_for_selector('#clip-window[open]')
        page.keyboard.press('Escape')
        if not barber:
            page.evaluate('''()=>{appointmentCache.set(100,{cliente_nome:"Rafael Lima",servico:"Degradê",preco:55});
                concludeAppointment(100)}''')
            options=page.locator('#modal .payment-option')
            assert page.locator('#modal .payment-summary').get_attribute('data-initials')=='RL'
            assert not page.locator('#modal input:checked').count()
            rows=[option.bounding_box() for option in options.all()]
            assert len(rows)==4 and all(a['y']+a['height']<=b['y'] for a,b in zip(rows,rows[1:]))
            options.filter(has_text='Dinheiro').click()
            assert 'Dinheiro' in page.inner_text('#payment-destination')
            assert page.locator('#modal .payment-check:visible').count()==1
            assert page.locator('#modal').evaluate('el=>el.scrollWidth<=el.clientWidth && el.scrollHeight<=el.clientHeight')
            page.screenshot(path=str(ART/(label+'-payment.png')))
            page.locator('#modal .payment-option-pending').click()
            assert 'pendente' in page.inner_text('#modal-submit')
            page.click('#modal-close')
            page.evaluate("show('conta')")
            page.click('#push-notifications')
            assert page.evaluate('pushCalls')==[True]
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    assert not errors,errors
    page.close()
    print('PASS',label,panel,barber)

if __name__=='__main__':
    ART.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as p:
        b=p.chromium.launch(channel='msedge')
        for ios in [True,False]:
            check(b,ios,False)
            check(b,ios,True)
            check(b,ios,True,True)
        b.close()
