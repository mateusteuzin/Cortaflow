// Run with node --test tests/sw-privacy.test.cjs. Synthetic requests only.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const origin = 'https://example.test';

function worker() {
  const handlers = {}, saved = [], removed = [], opened = [];
  const scope = {
    URL, self: {location: {origin}, addEventListener: (name, fn) => { handlers[name] = fn; }},
    clients: {claim: async () => {}, matchAll: async () => [], openWindow: url => opened.push(url)},
    caches: {
      keys: async () => ['cortaflow-shell-fluxo-2', 'other'],
      delete: async key => removed.push(key),
      open: async () => ({put: async request => saved.push(request.url)}),
      match: async request => saved.includes(request.url) ? new Response('offline') : undefined
    },
    fetch: async () => new Response('public')
  };
  scope.self.clients = scope.clients;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../app/static/sw.js'), 'utf8'), scope);
  async function dispatch(name, fields = {}) {
    const waits = [];
    let result;
    handlers[name]({...fields, waitUntil: task => waits.push(task), respondWith: task => { result = task; }});
    await Promise.all(waits);
    return result;
  }
  const read = (url, options) => dispatch('fetch', {request: new Request(origin + url, options)});
  return {scope, dispatch, read, saved, removed, opened};
}

test('personal links, API, uploads and authenticated requests skip the worker', async () => {
  const {read, saved} = worker();
  for (const url of ['/?code=example','/?reset_password=example','/painel?session_id=example',
    '/painel?appointment=100','/api/clientes','/uploads/profile.png','/app.js?token=example']) {
    assert.equal(await read(url), undefined);
  }
  assert.equal(await read('/painel', {headers:{Authorization:'Bearer synthetic'}}), undefined);
  assert.deepEqual(saved, []);
});

test('private responses never enter storage and public resources still work offline', async () => {
  const {read, saved, scope} = worker();
  for (const policy of ['private, max-age=0', 'no-store', 'no-cache']) {
    scope.fetch = async () => new Response('online', {headers:{'Cache-Control':policy}});
    assert.equal(await (await read('/')).text(), 'online');
  }
  assert.deepEqual(saved, []);
  scope.fetch = async () => new Response('online');
  await read('/app.js?v=brief-1');
  scope.fetch = async () => { throw new Error('offline'); };
  assert.equal(await (await read('/app.js?v=brief-1')).text(), 'offline');
});

test('activation cleans only previous app caches and notifications open the agenda', async () => {
  const {dispatch, removed, opened} = worker();
  await dispatch('activate');
  assert.deepEqual(removed, ['cortaflow-shell-fluxo-2']);
  await dispatch('notificationclick', {notification:{close(){},data:{url:'/other'}}});
  assert.deepEqual(opened, [origin + '/painel#agenda']);
});
