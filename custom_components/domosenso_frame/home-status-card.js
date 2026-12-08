const title = {
  pl: 'Status domu',
  en: 'Home status',
  de: 'Status des Zuhauses',
};
const labels = {
  pl: {
    unavailable: 'Dane chwilowo niedostępne', ventilating: 'Okno jest uchylone lub otwarte',
    deferred: 'Sugestia odłożona', monitoring: 'Obserwuję jakość powietrza',
    analysis: 'Analiza w toku', suggestion: 'Warto przewietrzyć',
    trend: 'w 20 min', returns: 'Planowany powrót za', memory: 'Zaobserwowana zmiana po wietrzeniu',
  },
  en: {
    unavailable: 'Data temporarily unavailable', ventilating: 'The window is open or tilted',
    deferred: 'Suggestion deferred', monitoring: 'Monitoring air quality',
    analysis: 'Analysis in progress', suggestion: 'Consider airing the room',
    trend: 'over 20 min', returns: 'Planned return in', memory: 'Observed change after airing',
  },
  de: {
    unavailable: 'Daten vorübergehend nicht verfügbar', ventilating: 'Das Fenster ist offen oder gekippt',
    deferred: 'Vorschlag verschoben', monitoring: 'Die Luftqualität wird beobachtet',
    analysis: 'Analyse läuft', suggestion: 'Lüften empfohlen',
    trend: 'in 20 Min.', returns: 'Geplante Rückkehr in', memory: 'Beobachtete Änderung nach dem Lüften',
  },
};

class HomeStatusCard extends HTMLElement {
  constructor() {
    super();
    const style = document.createElement('style');
    style.textContent = 'ha-card{padding:16px}h2{margin:0;font-size:1.15rem}p{margin:6px 0 0;overflow-wrap:anywhere}';
    const card = document.createElement('ha-card');
    this.heading = document.createElement('h2');
    this.status = document.createElement('p');
    this.detail = document.createElement('p');
    this.memory = document.createElement('p');
    card.append(this.heading, this.status, this.detail, this.memory);
    this.attachShadow({mode: 'open'}).append(style, card);
    this.onLost = () => this.reset();
    this.onReady = () => this.sync();
  }

  setConfig({endpoint} = {}) {
    if (typeof endpoint !== 'string' || !/^[a-z][a-z0-9_-]{0,39}$/u.test(endpoint)) {
      throw new Error('A valid Frame endpoint is required');
    }
    this.endpoint = endpoint;
    this.sync();
  }

  set hass(hass) {
    this._hass = hass;
    this.sync();
    this.render();
  }

  connectedCallback() { this.sync(); }
  disconnectedCallback() { this.sync(); }
  getCardSize() { return 2; }

  reset() {
    clearInterval(this.session?.timer);
    this.session = null;
    this.snapshot = null;
    this.render();
  }

  sync() {
    const connection = this.isConnected ? this._hass?.connection : undefined;
    if (connection !== this.connection) {
      this.connection?.removeEventListener('ready', this.onReady);
      this.connection?.removeEventListener('disconnected', this.onLost);
      this.reset();
      this.connection = connection;
      connection?.addEventListener('ready', this.onReady);
      connection?.addEventListener('disconnected', this.onLost);
    }
    const user = this._hass?.user?.id;
    if (!connection?.connected || !user || !this.endpoint) {
      this.reset();
      return;
    }
    if (this.session?.user === user && this.session.endpoint === this.endpoint) return;
    this.reset();
    const session = {user, endpoint: this.endpoint, pending: false};
    this.session = session;
    session.timer = setInterval(() => this.refresh(session), 5000);
    void this.refresh(session);
  }

  async refresh(session) {
    if (session.pending) return;
    session.pending = true;
    let snapshot = null;
    try {
      snapshot = await this._hass.callWS({
        type: 'domosenso_frame/home_status_snapshot', version: 1, endpoint: session.endpoint,
      });
    } catch { /* Clear the previous observation when a fresh read fails. */ }
    session.pending = false;
    if (this.session !== session || !this.connection.connected) return;
    this.snapshot = snapshot?.version === 1 ? snapshot : null;
    this.render();
  }

  render() {
    const language = (this._hass?.locale?.language ?? this._hass?.language ?? 'en').split('-')[0];
    const copy = Object.hasOwn(labels, language) ? labels[language] : labels.en;
    const row = this.snapshot;
    this.heading.textContent = Object.hasOwn(title, language) ? title[language] : title.en;
    this.status.textContent = (Object.hasOwn(copy, row?.state) ? copy[row.state] : copy.unavailable);
    const facts = row?.facts;
    const detail = [];
    if (typeof row?.label === 'string') detail.push(row.label);
    if (Number.isInteger(facts?.ppm)) detail.push(`CO₂ ${facts.ppm} ppm`);
    if (Number.isInteger(facts?.change20mPpm)) detail.push(`${facts.change20mPpm > 0 ? '+' : ''}${facts.change20mPpm} ppm ${copy.trend}`);
    if (Number.isInteger(facts?.minutesToReturn)) detail.push(`${copy.returns} ${facts.minutesToReturn} min`);
    this.detail.textContent = detail.join(' · ');
    const memory = row?.lastVentilation;
    this.memory.textContent = Number.isInteger(memory?.dropPpm) && Number.isInteger(memory?.minutes)
      ? `${copy.memory} · ${-memory.dropPpm} ppm / ${memory.minutes} min` : '';
  }
}

if (!customElements.get('domosenso-home-status')) customElements.define('domosenso-home-status', HomeStatusCard);
