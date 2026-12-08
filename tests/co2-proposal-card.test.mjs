import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Window } from 'happy-dom';

const window = new Window();
Object.assign(globalThis, {window, document: window.document, HTMLElement: window.HTMLElement, customElements: window.customElements});
const modulePath = new URL('../custom_components/domosenso_frame/co2-proposal-card.js', import.meta.url);
const tag = 'domosenso-co2-proposal';
const offer = {
  id: 'fictional-offer', state: 'offered', label: '<b>Example room</b>', durationSeconds: 300,
  snoozeSeconds: 600, co2: 1250, threshold: 1100, heldSeconds: 480, canDecide: true, canStart: true,
};
const reply = proposal => ({version: 1, proposal});
const turn = () => new Promise(resolve => setImmediate(resolve));

function connection() {
  return Object.assign(new window.EventTarget(), {connected: true});
}

async function mount(t, hass = {}) {
  try {
    await import(modulePath);
  } catch (error) {
    if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
  }
  assert.ok(customElements.get(tag), 'the CO₂ proposal card is registered');
  const card = document.createElement(tag);
  card.setConfig({endpoint: 'demo-frame'});
  card.hass = {user: {id: 'ordinary'}, connection: connection(), language: 'en', ...hass};
  document.body.append(card);
  t.after(() => card.remove());
  return card;
}

const root = card => card.shadowRoot;
const choice = (card, action) => root(card).querySelector(`[data-choice=${action}]`);
const status = card => root(card).querySelector('[role=status]');

test('waits for an authoritative versioned snapshot and leaves the dashboard quiet without a proposal', async t => {
  const pending = Promise.withResolvers();
  const requests = [];
  const card = await mount(t);
  card.hass = {user: {id: 'ordinary'}, connection: connection(), callWS: request => {
    requests.push(request);
    return pending.promise;
  }};
  assert.equal(card.hidden, false, 'Lovelace must keep an idle card mounted');
  assert.equal(card.hasAttribute('data-dormant'), true);
  assert.deepEqual(requests, [{type: 'domosenso_frame/co2_snapshot', endpoint: 'demo-frame', version: 1}]);
  pending.resolve({version: '1', proposal: offer});
  await turn();
  assert.equal(card.hasAttribute('data-dormant'), true);

  card.hass = {user: {id: 'ordinary'}, connection: connection(), callWS: async () => reply(null)};
  await turn();
  assert.equal(card.hasAttribute('data-dormant'), true);
});

test('exposes the configured duration and localizes the offer while treating its label as text', async t => {
  for (const [language, heading, start] of [
    ['en', /ventilate/i, /Start timer.*5 min/i],
    ['de-DE', /lüften/i, /Timer starten.*5 Min/i],
    ['pl', /przewietrz/i, /Uruchom minutnik.*5 min/i],
  ]) {
    const card = await mount(t, {language, callWS: async () => reply(offer)});
    await turn();
    assert.equal(card.hasAttribute('data-dormant'), false);
    assert.match(root(card).querySelector('h2').textContent, heading);
    assert.match(choice(card, 'start').textContent, start);
    assert.match(root(card).querySelector('ha-card').textContent, /<b>Example room<\/b>/);
    assert.equal(root(card).querySelector('b'), null);
    card.remove();
  }
});

test('one click sends only the fixed proposal decision and uses the server timer state', async t => {
  const pending = Promise.withResolvers();
  const decisions = [];
  const card = await mount(t, {callWS: async request => {
    if (request.type.endsWith('/co2_snapshot')) return reply(offer);
    decisions.push(request);
    return pending.promise;
  }});
  await turn();
  choice(card, 'start').click();
  choice(card, 'start').click();
  choice(card, 'snooze').click();
  assert.deepEqual(decisions, [{type: 'domosenso_frame/co2_decide', endpoint: 'demo-frame', version: 1, proposalId: 'fictional-offer', choice: 'start'}]);
  assert.equal(choice(card, 'dismiss').disabled, true);
  pending.resolve(reply({id: offer.id, state: 'timing', label: offer.label, durationSeconds: 300, remainingSeconds: 61, before: 1250}));
  await turn();
  assert.equal(choice(card, 'start').parentElement.hidden, true);
  assert.match(root(card).querySelector('ha-card').textContent, /1:01/);
});

test('leaves write actions out for read-only users and blocks starts on a busy timer', async t => {
  const requests = [];
  const card = await mount(t, {callWS: async request => {
    requests.push(request);
    return reply({...offer, canDecide: false, canStart: false});
  }});
  await turn();
  assert.equal(choice(card, 'start').parentElement.hidden, true);
  choice(card, 'dismiss').click();
  assert.equal(requests.length, 1);

  card.hass = {user: {id: 'ordinary'}, connection: connection(), callWS: async request => {
    requests.push(request);
    return reply({...offer, canStart: false});
  }};
  await turn();
  assert.equal(choice(card, 'start').disabled, true);
  assert.equal(choice(card, 'snooze').disabled, false);
  choice(card, 'start').click();
  assert.equal(requests.length, 2);
});

test('leaves failure feedback on the card and checks Home Assistant again before offering a retry', async t => {
  const refreshed = Promise.withResolvers();
  let reads = 0;
  const card = await mount(t, {callWS: async request => {
    if (request.type.endsWith('/co2_snapshot')) return ++reads === 1 ? reply(offer) : refreshed.promise;
    throw new Error('Sensitive backend detail');
  }});
  await turn();
  choice(card, 'dismiss').click();
  await turn();
  assert.equal(reads, 2);
  assert.match(status(card).textContent, /could not confirm/i);
  assert.doesNotMatch(status(card).textContent, /Sensitive backend detail/);
  assert.equal(choice(card, 'dismiss').disabled, true);
  refreshed.resolve(reply(offer));
  await turn();
  assert.equal(choice(card, 'dismiss').disabled, false);
});

test('clears offers on disconnect and ignores an earlier request after an account change', async t => {
  const oldRead = Promise.withResolvers();
  const oldConnection = connection();
  let reads = 0;
  const card = await mount(t, {connection: oldConnection, callWS: async () => ++reads === 1 ? reply(offer) : oldRead.promise});
  await turn();
  assert.equal(card.hasAttribute('data-dormant'), false);
  oldConnection.connected = false;
  oldConnection.dispatchEvent(new window.Event('disconnected'));
  assert.equal(card.hasAttribute('data-dormant'), true);
  oldConnection.connected = true;
  oldConnection.dispatchEvent(new window.Event('ready'));
  assert.equal(reads, 2);
  assert.equal(card.hasAttribute('data-dormant'), true);

  card.hass = {connection: oldConnection, user: {id: 'new-user'}, callWS: async () => reply(null)};
  await turn();
  oldRead.resolve(reply(offer));
  await turn();
  assert.equal(card.hasAttribute('data-dormant'), true);
});

test('uses a bounded idle poll and discards an old read that resolves after snoozing', async t => {
  const intervals = t.mock.method(globalThis, 'setInterval', (callback, delay) => ({callback, delay}));
  t.mock.method(globalThis, 'clearInterval', () => {});
  const oldRead = Promise.withResolvers();
  const requests = [];
  const card = await mount(t, {callWS: async request => {
    requests.push(request);
    if (request.choice === 'snooze') return reply(null);
    return requests.length === 1 ? reply(offer) : oldRead.promise;
  }});
  await turn();
  const interval = intervals.mock.calls.at(-1).result;
  assert.ok(interval.delay >= 5000 && interval.delay <= 10000);
  interval.callback();
  interval.callback();
  assert.equal(requests.length, 2);
  choice(card, 'snooze').click();
  await turn();
  oldRead.resolve(reply(offer));
  await turn();
  assert.equal(card.hasAttribute('data-dormant'), true);
});

test('shows post-timer measurements only for an observed result', async t => {
  const result = {id: offer.id, state: 'result', label: offer.label, before: 1250, after: 982};
  const card = await mount(t, {callWS: async () => reply({...result, outcome: 'observed'})});
  await turn();
  assert.match(root(card).querySelector('ha-card').textContent, /after the timer.*Before.*1,250 ppm.*After.*982 ppm/s);

  card.hass = {user: {id: 'ordinary'}, connection: connection(), callWS: async () => reply({...result, outcome: 'unknown'})};
  await turn();
  const content = root(card).querySelector('ha-card').textContent;
  assert.match(content, /could not verify/i);
  assert.doesNotMatch(content, /982 ppm/);
});

test('shows when the authoritative timer is paused without inventing its remaining time', async t => {
  const card = await mount(t, {language: 'pl', callWS: async () => reply({
    id: offer.id, state: 'timing', label: offer.label, timerPaused: true, remainingSeconds: null,
  })});
  await turn();
  const content = root(card).querySelector('ha-card').textContent;
  assert.match(content, /wstrzymany/i);
  assert.doesNotMatch(content, /0:00/);
});
