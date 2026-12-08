const tag = 'domosenso-co2-proposal';
const pollMs = 6000;
const states = new Set(['offered', 'timing', 'checking', 'result']);
const text = {
  en: {
    offered: 'Time to ventilate', timing: 'Ventilation timer', checking: 'Waiting for a new CO₂ reading',
    observed: 'CO₂ after the timer', cancelled: 'Ventilation timer interrupted', unknown: 'Could not verify the result',
    start: 'Start timer', snooze: 'Snooze', dismiss: 'Dismiss',
    threshold: 'Threshold', before: 'Before', after: 'After', held: duration => `Above the threshold for ${duration}`,
    remaining: time => `${time} remaining`, paused: 'Timer paused', pending: 'Checking with Home Assistant…',
    actionError: 'Home Assistant could not confirm your choice.', readError: 'Home Assistant could not refresh the proposal.',
  },
  de: {
    offered: 'Zeit zum Lüften', timing: 'Lüftungstimer', checking: 'Warte auf einen neuen CO₂-Messwert',
    observed: 'CO₂ nach Ablauf des Timers', cancelled: 'Lüftungstimer unterbrochen', unknown: 'Ergebnis konnte nicht bestätigt werden',
    start: 'Timer starten', snooze: 'Später', dismiss: 'Verwerfen',
    threshold: 'Grenzwert', before: 'Vorher', after: 'Nachher', held: duration => `Seit ${duration} über dem Grenzwert`,
    remaining: time => `Noch ${time}`, paused: 'Timer pausiert', pending: 'Home Assistant wird abgefragt…',
    actionError: 'Home Assistant konnte deine Auswahl nicht bestätigen.', readError: 'Home Assistant konnte den Vorschlag nicht aktualisieren.',
  },
  pl: {
    offered: 'Czas przewietrzyć', timing: 'Minutnik wietrzenia', checking: 'Oczekiwanie na nowy odczyt CO₂',
    observed: 'CO₂ po zakończeniu minutnika', cancelled: 'Minutnik wietrzenia przerwany', unknown: 'Nie udało się potwierdzić wyniku',
    start: 'Uruchom minutnik', snooze: 'Odłóż', dismiss: 'Odrzuć',
    threshold: 'Próg', before: 'Przed', after: 'Po', held: duration => `Powyżej progu przez ${duration}`,
    remaining: time => `Pozostało ${time}`, paused: 'Minutnik wstrzymany', pending: 'Sprawdzanie w Home Assistant…',
    actionError: 'Home Assistant nie potwierdził wybranej opcji.', readError: 'Home Assistant nie odświeżył propozycji.',
  },
};

const css = `
  :host { display: block; }
  :host([data-dormant]), [hidden] { display: none !important; }
  ha-card { padding: 16px; }
  h2 { margin: 0; font-size: 1.125rem; line-height: 1.35; font-weight: 600; }
  p { margin: 4px 0 0; line-height: 1.4; overflow-wrap: anywhere; }
  .detail, .label { color: var(--secondary-text-color, inherit); }
  .actions { display: flex; flex-wrap: wrap; gap: 6px 8px; margin-top: 10px; }
  button {
    box-sizing: border-box;
    min-height: 44px;
    padding: 0 12px;
    border: 1px solid var(--divider-color, #808080);
    border-radius: 8px;
    color: var(--primary-text-color, inherit);
    background: transparent;
    font: inherit;
    cursor: pointer;
  }
  button[data-choice='start'] { font-weight: 600; border-color: currentColor; }
  button:focus-visible { outline: 2px solid var(--primary-color, currentColor); outline-offset: 2px; }
  button:disabled { opacity: .55; cursor: default; }
`;

function parseSnapshot(reply) {
  const proposal = reply?.proposal;
  if (reply?.version !== 1 || (proposal !== null && (
    typeof proposal?.id !== 'string' || proposal.id.length === 0 || proposal.id.length > 128 || !states.has(proposal.state)
  ))) throw new Error('Invalid CO₂ proposal snapshot');
  return proposal;
}

function durationText(seconds, locale) {
  if (!Number.isInteger(seconds) || seconds <= 0) return '';
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  const unit = name => new Intl.NumberFormat(locale, {style: 'unit', unit: name, unitDisplay: 'short'});
  return [minutes && unit('minute').format(minutes), remainder && unit('second').format(remainder)].filter(Boolean).join(' ');
}

class Co2ProposalCard extends HTMLElement {
  constructor() {
    super();
    const shadow = this.attachShadow({mode: 'open'});
    const style = document.createElement('style');
    style.textContent = css;
    const card = document.createElement('ha-card');
    this.heading = document.createElement('h2');
    this.label = document.createElement('p');
    this.label.className = 'label';
    this.reading = document.createElement('p');
    this.detail = document.createElement('p');
    this.detail.className = 'detail';
    this.actions = document.createElement('div');
    this.actions.className = 'actions';
    this.buttons = {};
    for (const choice of ['start', 'snooze', 'dismiss']) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.choice = choice;
      button.addEventListener('click', () => this.decide(choice));
      this.actions.append(button);
      this.buttons[choice] = button;
    }
    this.status = document.createElement('p');
    this.status.setAttribute('role', 'status');
    card.append(this.heading, this.label, this.reading, this.detail, this.actions, this.status);
    shadow.append(style, card);
    this.proposal = null;
    this.disconnected = () => this.resetSession();
    this.ready = () => this.syncSession();
  }

  setConfig({endpoint} = {}) {
    if (typeof endpoint !== 'string' || endpoint.match(/^[a-z][a-z0-9_-]{0,39}$/u)?.[0] !== endpoint) {
      throw new Error('A valid Frame endpoint is required');
    }
    this.endpoint = endpoint;
    this.syncSession();
  }

  set hass(hass) {
    const language = hass?.locale?.language ?? hass?.language;
    const previous = this.locale;
    this.locale = typeof language === 'string' && Object.hasOwn(text, language.toLowerCase().split('-')[0])
      ? language.toLowerCase().split('-')[0] : 'en';
    this._hass = hass;
    this.syncSession();
    if (previous !== this.locale) this.render();
  }

  connectedCallback() {
    // Classic Ramka leaves gestures marked data-own-tap with their owning card.
    this.setAttribute('data-own-tap', '');
    this.syncSession();
  }
  disconnectedCallback() { this.syncSession(); }
  getCardSize() { return 2; }
  getGridOptions() { return {columns: 'full', rows: 'auto'}; }

  syncSession() {
    const connection = this.isConnected ? this._hass?.connection : undefined;
    if (connection !== this.connection) {
      this.connection?.removeEventListener('disconnected', this.disconnected);
      this.connection?.removeEventListener('ready', this.ready);
      this.resetSession();
      this.connection = connection;
      connection?.addEventListener('disconnected', this.disconnected);
      connection?.addEventListener('ready', this.ready);
    }
    const userId = this._hass?.user?.id;
    if (!connection?.connected || !userId || !this.endpoint || typeof this._hass.callWS !== 'function') {
      this.resetSession();
      return;
    }
    if (this.session?.userId === userId && this.session.endpoint === this.endpoint) return;
    this.resetSession();
    const session = {userId, endpoint: this.endpoint, revision: 0, reading: false, deciding: false};
    this.session = session;
    session.poll = setInterval(() => this.refresh(session), pollMs);
    this.refresh(session);
  }

  resetSession() {
    if (this.session) clearInterval(this.session.poll);
    this.session = null;
    this.proposal = null;
    this.error = null;
    this.render();
  }

  current(session) {
    return session === this.session && this.isConnected && this.connection?.connected;
  }

  async refresh(session) {
    if (!this.current(session) || session.reading || session.deciding) return;
    session.reading = true;
    const revision = session.revision;
    try {
      const reply = await this._hass.callWS({type: 'domosenso_frame/co2_snapshot', endpoint: session.endpoint, version: 1});
      if (!this.current(session) || revision !== session.revision) return;
      this.proposal = parseSnapshot(reply);
      if (this.error !== 'action' || !this.proposal) this.error = null;
      this.render();
    } catch {
      if (!this.current(session) || revision !== session.revision) return;
      if (this.proposal) this.error = 'read';
      this.proposal = null;
      this.render();
    } finally {
      session.reading = false;
      if (this.current(session) && revision !== session.revision && this.error === 'action') this.refresh(session);
    }
  }

  async decide(choice) {
    const {session, proposal} = this;
    if (!session || !this.current(session) || session.deciding || proposal?.state !== 'offered' || proposal.canDecide !== true) return;
    if (choice === 'start' && proposal.canStart !== true) return;
    session.deciding = true;
    session.revision++;
    this.error = null;
    this.render();
    try {
      const reply = await this._hass.callWS({
        type: 'domosenso_frame/co2_decide', endpoint: session.endpoint, version: 1, proposalId: proposal.id, choice,
      });
      if (this.current(session)) this.proposal = parseSnapshot(reply);
    } catch {
      if (!this.current(session)) return;
      this.error = 'action';
      this.proposal = null;
    } finally {
      session.deciding = false;
      if (this.current(session)) {
        this.render();
        if (this.error === 'action') this.refresh(session);
      }
    }
  }

  render() {
    const {proposal, error} = this;
    const locale = this.locale ?? 'en';
    const strings = text[locale];
    const offered = proposal?.state === 'offered';
    const deciding = this.session?.deciding === true;
    const ppm = value => Number.isFinite(value) ? `${new Intl.NumberFormat(locale, {maximumFractionDigits: 2}).format(value)} ppm` : '';
    let heading = proposal ? strings[proposal.state] : '';
    let reading = '';
    let detail = '';
    if (offered) {
      const threshold = ppm(proposal.threshold);
      reading = [ppm(proposal.co2), threshold && `${strings.threshold} ${threshold}`].filter(Boolean).join(' · ');
      const heldFor = durationText(proposal.heldSeconds, locale);
      if (heldFor) detail = strings.held(heldFor);
    } else if (proposal?.state === 'timing') {
      if (proposal.timerPaused === true) detail = strings.paused;
      const remaining = proposal.remainingSeconds;
      if (Number.isInteger(remaining) && remaining >= 0) {
        const time = `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, '0')}`;
        reading = strings.remaining(time);
      }
    } else if (proposal?.state === 'result') {
      const before = ppm(proposal.before);
      const after = ppm(proposal.after);
      if (proposal.outcome === 'observed' && before && after) {
        heading = strings.observed;
        reading = `${strings.before} ${before} · ${strings.after} ${after}`;
      } else {
        heading = proposal.outcome === 'cancelled' ? strings.cancelled : strings.unknown;
      }
    }
    const start = durationText(proposal?.durationSeconds, locale);
    const snooze = durationText(proposal?.snoozeSeconds, locale);
    const label = typeof proposal?.label === 'string' ? proposal.label : '';
    this.heading.textContent = heading;
    this.heading.hidden = !heading;
    this.label.textContent = label;
    this.label.hidden = !label;
    this.reading.textContent = reading;
    this.reading.hidden = !reading;
    this.detail.textContent = detail;
    this.detail.hidden = !detail;
    this.status.textContent = deciding ? strings.pending : (error === 'action' ? strings.actionError : error === 'read' ? strings.readError : '');
    this.status.hidden = !this.status.textContent;
    const canDecide = offered && proposal.canDecide === true;
    this.actions.hidden = !canDecide;
    this.buttons.start.textContent = start ? `${strings.start} (${start})` : strings.start;
    this.buttons.start.disabled = !canDecide || deciding || proposal.canStart !== true;
    this.buttons.snooze.textContent = snooze ? `${strings.snooze} (${snooze})` : strings.snooze;
    this.buttons.snooze.disabled = !canDecide || deciding;
    this.buttons.dismiss.textContent = strings.dismiss;
    this.buttons.dismiss.disabled = !canDecide || deciding;
    // Lovelace unmounts cards with hidden=true. Keep polling while the host is visually dormant.
    this.toggleAttribute('data-dormant', !proposal && !error);
  }
}

if (!customElements.get(tag)) customElements.define(tag, Co2ProposalCard);
