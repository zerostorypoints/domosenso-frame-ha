import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Window } from 'happy-dom';

const window = new Window();
Object.assign(globalThis, {document: window.document, HTMLElement: window.HTMLElement, customElements: window.customElements});
const turn = () => new Promise(resolve => setImmediate(resolve));

test('renders the authorized recommendation as text and removes it when disconnected', async t => {
  await import('../custom_components/domosenso_frame/home-status-card.js');
  const connection = Object.assign(new window.EventTarget(), {connected: true});
  const card = document.createElement('domosenso-home-status');
  const requests = [];
  card.setConfig({endpoint: 'demo'});
  card.hass = {connection, user: {id: 'viewer'}, language: 'pl', callWS: async msg => {
    requests.push(msg);
    return {version: 1, state: 'suggestion', label: '<b>Example room</b>', window: 'closed',
      facts: {ppm: 940, change20mPpm: 130, minutesToReturn: 26}, recommendation: {reasons: ['rising']}};
  }};
  document.body.append(card);
  t.after(() => card.remove());
  await turn();
  assert.deepEqual(requests, [{type: 'domosenso_frame/home_status_snapshot', endpoint: 'demo', version: 1}]);
  assert.match(card.shadowRoot.textContent, /Warto przewietrzyć/);
  assert.match(card.shadowRoot.textContent, /940 ppm/);
  assert.equal(card.shadowRoot.querySelector('b'), null);
  connection.connected = false;
  connection.dispatchEvent(new window.Event('disconnected'));
  assert.doesNotMatch(card.shadowRoot.textContent, /940 ppm|Warto przewietrzyć/);
});
