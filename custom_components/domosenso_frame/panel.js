import './memory-panel.js';
import './ui/0.2.7/studio.js';
import './assistant-panel.js';
import './timer-panel.js';
import './hifisync-panel.js';

const PROFILE_EDITOR='domosenso-home-profile-editor';
const PROFILE_UNAVAILABLE=['unknown_command','frame_unavailable','home_profile_unavailable'];
const AGENT_REFRESH_MS=15_000;
const AGENT_ROWS=50;
const AGENT_REPORT_ROWS=288;
const RETURN_WINDOW_MINUTES=45;
const agentArms=['withProfile','withoutProfile'];
const agentWords={
 en:{
  title:'Agent mode',frame:'Frame',loading:'Loading decision history…',
  noFrames:'Agent mode is unavailable on these frames.',disabled:'Agent mode is disabled for this frame.',
  empty:'No decisions have been recorded yet.',unavailable:'This bridge does not provide agent history.',
  error:'Could not load decision history.',time:'Time',co2:'CO₂',trigger:'Trigger',window:'Window',screen:'Screen',
  withProfile:'With home profile',withoutProfile:'Without home profile',rejected:'No valid decision',
  interval:'Scheduled check',co2_change:'CO₂ change',window_change:'Window change',routine_change:'Routine change',
  closed:'Closed',open:'Open',tilted:'Tilted',on:'On',off:'Off',show:'Suggest airing',wait:'Wait',skip:'Skip',
  rising:'Rising CO₂',near_threshold:'Near the threshold',return_soon:'Return expected soon',
  ventilation_memory:'Previous airing helped',
  baseline:'Threshold rule',weather:'Outdoor weather',missing:'No data',returnTime:'Until return',
  studyTitle:'45 minutes before a scheduled return',studyRule:'The threshold rule suggests airing when the window is closed and CO₂ is at or above the configured threshold.',
  fullChecks:'Complete checks',withWeather:'With weather data',agentOnly:'Agent suggests before the threshold',
  ruleOnly:'Threshold rule suggests, agent waits or skips',same:'Both suggest or both hold',
  returnFilter:'Show only checks before a scheduled return',noReturnRows:'No checks before a scheduled return.',
 },
 pl:{
  title:'Tryb agenta',frame:'Ramka',loading:'Wczytywanie historii decyzji…',
  noFrames:'Tryb agenta jest niedostępny na tych ramkach.',disabled:'Tryb agenta jest wyłączony dla tej ramki.',
  empty:'Nie zapisano jeszcze decyzji.',unavailable:'Ten mostek nie udostępnia historii agenta.',
  error:'Nie udało się wczytać historii decyzji.',time:'Czas',co2:'CO₂',trigger:'Powód sprawdzenia',window:'Okno',screen:'Ekran',
  withProfile:'Z profilem domu',withoutProfile:'Bez profilu domu',rejected:'Brak poprawnej decyzji',
  interval:'Sprawdzenie okresowe',co2_change:'Zmiana CO₂',window_change:'Zmiana stanu okna',routine_change:'Zmiana rutyny',
  closed:'Zamknięte',open:'Otwarte',tilted:'Uchylone',on:'Włączony',off:'Wygaszony',show:'Zaproponuj wietrzenie',wait:'Poczekaj',skip:'Pomiń',
  rising:'Rosnące CO₂',near_threshold:'Blisko progu',return_soon:'Zbliża się powrót',
  ventilation_memory:'Poprzednie wietrzenie pomogło',
  baseline:'Reguła progowa',weather:'Pogoda na zewnątrz',missing:'Brak danych',returnTime:'Do powrotu',
  studyTitle:'45 minut przed powrotem z kalendarza',studyRule:'Reguła progowa sugeruje wietrzenie, gdy okno jest zamknięte, a poziom CO₂ osiąga ustawiony próg lub go przekracza.',
  fullChecks:'Kompletne oceny',withWeather:'Z danymi o pogodzie',agentOnly:'Agent sugeruje przed osiągnięciem progu',
  ruleOnly:'Reguła sugeruje, agent czeka lub pomija',same:'Obie strony sugerują lub wstrzymują sugestię',
  returnFilter:'Pokaż tylko oceny przed zaplanowanym powrotem',noReturnRows:'Brak ocen przed zaplanowanym powrotem.',
 },
 de:{
  title:'Agentenmodus',frame:'Rahmen',loading:'Entscheidungsverlauf wird geladen…',
  noFrames:'Der Agentenmodus ist auf diesen Rahmen nicht verfügbar.',disabled:'Der Agentenmodus ist für diesen Rahmen deaktiviert.',
  empty:'Es wurden noch keine Entscheidungen gespeichert.',unavailable:'Diese Bridge stellt keinen Agentenverlauf bereit.',
  error:'Der Entscheidungsverlauf konnte nicht geladen werden.',time:'Zeit',co2:'CO₂',trigger:'Auslöser',window:'Fenster',screen:'Bildschirm',
  withProfile:'Mit Haushaltsprofil',withoutProfile:'Ohne Haushaltsprofil',rejected:'Keine gültige Entscheidung',
  interval:'Regelmässige Prüfung',co2_change:'CO₂-Änderung',window_change:'Fensteränderung',routine_change:'Routineänderung',
  closed:'Geschlossen',open:'Offen',tilted:'Gekippt',on:'An',off:'Aus',show:'Lüften vorschlagen',wait:'Warten',skip:'Überspringen',
  rising:'Steigendes CO₂',near_threshold:'Nahe am Grenzwert',return_soon:'Rückkehr steht bevor',
  ventilation_memory:'Früheres Lüften hat geholfen',
  baseline:'Grenzwertregel',weather:'Wetter draussen',missing:'Keine Daten',returnTime:'Bis zur Rückkehr',
  studyTitle:'45 Minuten vor der geplanten Rückkehr',studyRule:'Die Grenzwertregel empfiehlt Lüften bei geschlossenem Fenster, sobald der eingestellte CO₂-Grenzwert erreicht oder überschritten ist.',
  fullChecks:'Vollständige Prüfungen',withWeather:'Mit Wetterdaten',agentOnly:'Agent empfiehlt Lüften vor Erreichen des Grenzwerts',
  ruleOnly:'Regel empfiehlt Lüften, Agent wartet oder überspringt',same:'Beide empfehlen oder beide warten',
  returnFilter:'Nur Prüfungen vor einer geplanten Rückkehr anzeigen',noReturnRows:'Keine Prüfungen vor einer geplanten Rückkehr.',
 },
};
const agentLanguage=hass=>(hass?.locale?.language??hass?.language??'en').toLowerCase().split('-')[0];
const agentText=(tag,value)=>{const node=document.createElement(tag);node.textContent=value;return node;};

const weatherLabels=new Map([
 ['clear-night',['Clear night','Bezchmurna noc','Klare Nacht']],
 ['cloudy',['Cloudy','Pochmurno','Bewölkt']],
 ['exceptional',['Exceptional conditions','Wyjątkowe warunki','Aussergewöhnlich']],
 ['fog',['Fog','Mgła','Nebel']],
 ['hail',['Hail','Grad','Hagel']],
 ['lightning',['Thunderstorm','Burza','Gewitter']],
 ['lightning-rainy',['Thunderstorm with rain','Burza z deszczem','Gewitter mit Regen']],
 ['partlycloudy',['Partly cloudy','Częściowe zachmurzenie','Teilweise bewölkt']],
 ['pouring',['Heavy rain','Ulewa','Starkregen']],
 ['rainy',['Rain','Deszcz','Regen']],
 ['snowy',['Snow','Śnieg','Schnee']],
 ['snowy-rainy',['Sleet','Deszcz ze śniegiem','Schneeregen']],
 ['sunny',['Sunny','Słonecznie','Sonnig']],
 ['windy',['Windy','Wietrznie','Windig']],
 ['windy-variant',['Windy and cloudy','Wietrznie i pochmurno','Windig und bewölkt']],
]);
function weatherObservation(weather){
 if(typeof weather?.observedAt!=='string'||!Number.isFinite(Date.parse(weather.observedAt)))return null;
 const {temperatureC,humidityPercent}=weather;
 const temperature=Number.isFinite(temperatureC)?temperatureC:null;
 const humidity=Number.isFinite(humidityPercent)&&humidityPercent>=0&&humidityPercent<=100?humidityPercent:null;
 const conditions=weatherLabels.get(weather.condition);
 return temperature!==null||humidity!==null||conditions?{temperature,humidity,conditions,at:weather.observedAt}:null;
}
function baselineDecision(row){
 const {ppm,thresholdPpm}=row.facts??{};
 if(!Number.isFinite(ppm)||ppm<0||!Number.isFinite(thresholdPpm)||thresholdPpm<=0||
  !['closed','open','tilted'].includes(row.window))return null;
 const baseline=row.window==='closed'&&ppm>=thresholdPpm?'show':'skip';
 return !Object.hasOwn(row,'baselineDecision')||row.baselineDecision===baseline?baseline:null;
}
function isBeforeReturn(row){
 const minutes=row.facts?.minutesToReturn;
 return Number.isInteger(minutes)&&minutes>=0&&minutes<=RETURN_WINDOW_MINUTES;
}
function validStudyDecision(arm,window){
 return ['show','wait','skip'].includes(arm?.decision)&&Array.isArray(arm.reasons)&&
  (arm.decision!=='show'||(window==='closed'&&arm.reasons.length>0));
}

class HomeStatusAgentPanel extends HTMLElement {
 constructor(){
  super();
  this.visibilityChanged=()=>this.sync();
 }
 get words(){return agentWords[agentLanguage(this._hass)]??agentWords.en;}
 set hass(value){
  const previous=this._hass;
  const changed=previous?.connection!==value?.connection||previous?.user?.id!==value?.user?.id||
   previous?.user?.is_admin!==value?.user?.is_admin;
  this._hass=value;
  if(changed){
   this.stop();
   this.endpoints=null;
   this.endpoint=null;
   this.timezone=null;
   this.report=null;
   this.notice=null;
   this.onlyBeforeReturn=false;
  }
  if(changed||agentLanguage(previous)!==agentLanguage(value))this.render();
  this.sync();
 }
 set active(value){
  if(this._active===value)return;
  this._active=value;
  this.sync();
 }
 connectedCallback(){
  document.addEventListener('visibilitychange',this.visibilityChanged);
  this.sync();
 }
 disconnectedCallback(){
  document.removeEventListener('visibilitychange',this.visibilityChanged);
  this.stop();
 }
 canRead(){return this.isConnected&&this._active&&this._hass?.user?.is_admin===true&&!document.hidden;}
 sync(){
  if(!this.canRead()){this.stop();return;}
  if(this.timer==null&&!this.request)void this.refresh();
 }
 stop(){
  if(this.timer!=null)clearTimeout(this.timer);
  this.timer=null;
  this.request=null;
 }
 async refresh(){
  if(!this.canRead()||this.request)return;
  const request=this.request={};
  const hass=this._hass;
  let redraw=false;
  try{
   if(!this.endpoints?.length){
    const profile=await hass.callWS({type:'domosenso_frame/profile'});
    if(this.request!==request)return;
    this.endpoints=(profile.endpoints??[]).filter(frame=>frame.homeStatusAgentVersion===1);
    this.endpoint=this.endpoints[0]?.id??null;
    this.timezone=profile.timezone;
    redraw=true;
   }
   if(this.endpoint){
    const result=await hass.callWS({type:'domosenso_frame/home_status_agent_report',version:1,endpoint:this.endpoint});
    if(this.request!==request)return;
    if(typeof result.enabled!=='boolean'||!Array.isArray(result.rows))throw Error('Invalid agent report');
    const report={enabled:result.enabled,rows:result.rows.slice(0,AGENT_REPORT_ROWS).filter(row=>row&&typeof row==='object')};
    redraw=redraw||JSON.stringify(report)!==JSON.stringify(this.report);
    this.report=report;
   }
   redraw=redraw||!!this.notice;
   this.notice=null;
  }catch(error){
   if(this.request!==request)return;
   const notice=error?.code==='unknown_command'?'unavailable':'error';
   redraw=redraw||this.notice!==notice||!!this.report;
   this.notice=notice;
   this.report=null;
  }finally{
   if(this.request===request){
    this.request=null;
    if(redraw)this.render();
    this.timer=setTimeout(()=>{this.timer=null;this.sync();},AGENT_REFRESH_MS);
   }
  }
 }
 decision(value){
  const t=this.words;
  const cell=agentText('td',t[value?.decision]??t.rejected);
  const reasons=Array.isArray(value?.reasons)?value.reasons.map(reason=>t[reason]).filter(Boolean):[];
  if(reasons.length)cell.append(agentText('small',reasons.join(' · ')));
  return cell;
 }
 study(rows){
  const t=this.words;
  const section=document.createElement('section');
  section.dataset.agentStudySummary='';
  section.append(agentText('h2',t.studyTitle),agentText('p',t.studyRule));
  const outcomes=Object.fromEntries(agentArms.map(arm=>[arm,{agentOnly:0,ruleOnly:0,same:0}]));
  let complete=0,weather=0;
  for(const row of rows){
   const baseline=baselineDecision(row);
   if(!baseline||typeof row.at!=='string'||!Number.isFinite(Date.parse(row.at))||
    !agentArms.every(arm=>validStudyDecision(row[arm],row.window)))continue;
   complete++;
   if(weatherObservation(row.weather))weather++;
   for(const arm of agentArms){
    const suggests=row[arm].decision==='show';
    const key=suggests===(baseline==='show')?'same':suggests?'agentOnly':'ruleOnly';
    outcomes[arm][key]++;
   }
  }
  section.append(agentText('p',`${t.fullChecks} · ${complete}. ${t.withWeather} · ${weather}.`));
  if(complete){
   const grid=document.createElement('div');
   grid.className='agent-study-results';
   for(const arm of agentArms){
    const panel=document.createElement('div');
    const stats=document.createElement('dl');
    for(const [result,count] of Object.entries(outcomes[arm]))stats.append(agentText('dt',t[result]),agentText('dd',String(count)));
    panel.append(agentText('h3',t[arm]),stats);
    grid.append(panel);
   }
   section.append(grid);
  }
  const toggle=agentText('label',t.returnFilter);
  const checkbox=document.createElement('input');
  checkbox.type='checkbox';
  checkbox.dataset.agentReturnFilter='';
  checkbox.checked=this.onlyBeforeReturn;
  checkbox.onchange=()=>{
   this.onlyBeforeReturn=checkbox.checked;
   this.render();
   this.querySelector('[data-agent-return-filter]')?.focus();
  };
  toggle.prepend(checkbox);
  section.append(toggle);
  return section;
 }
 table(rows){
  const t=this.words;
  const wrapper=document.createElement('div');
  wrapper.className='agent-table-scroll';
  wrapper.tabIndex=0;
  wrapper.setAttribute('role','region');
  wrapper.setAttribute('aria-label',t.title);
  const table=document.createElement('table');
  table.setAttribute('aria-label',t.title);
  const header=table.createTHead().insertRow();
  for(const key of ['time','co2','returnTime','weather','trigger','window','screen','baseline','withProfile','withoutProfile']){
   const cell=agentText('th',t[key]);
   cell.scope='col';
   header.append(cell);
  }
  const body=table.createTBody();
  const locales=['en','pl','de'];
  const conditionLocale=Math.max(0,locales.indexOf(agentLanguage(this._hass)));
  const lang=locales[conditionLocale];
  const number=new Intl.NumberFormat(lang,{maximumFractionDigits:1});
  let date;
  try{date=new Intl.DateTimeFormat(lang,{dateStyle:'short',timeStyle:'short',timeZone:this.timezone});}
  catch{date=new Intl.DateTimeFormat('en',{dateStyle:'short',timeStyle:'short'});}
  for(const row of rows){
   const line=body.insertRow();
   const timestamp=Date.parse(row.at);
   const when=agentText('td','');
   if(Number.isFinite(timestamp)){
    const time=agentText('time',date.format(timestamp));
    time.dateTime=row.at;
    when.append(time);
   }else when.textContent='—';
   const ppm=Number.isFinite(row.facts?.ppm)?row.facts.ppm+' ppm':'—';
   const screen=typeof row.screenOn==='boolean'?t[row.screenOn?'on':'off']:'—';
   const returnTime=isBeforeReturn(row)?row.facts.minutesToReturn+' min':'—';
   const weather=weatherObservation(row.weather);
   const weatherCell=agentText('td',t.missing);
   if(weather){
    const details=[];
    if(weather.temperature!==null)details.push(number.format(weather.temperature)+' °C');
    if(weather.humidity!==null)details.push(number.format(weather.humidity)+'%');
    if(weather.conditions)details.push(weather.conditions[conditionLocale]);
    weatherCell.textContent=details.join(' · ');
    weatherCell.title=date.format(Date.parse(weather.at));
   }
   const baseline=baselineDecision(row);
   line.append(when,agentText('td',ppm),agentText('td',returnTime),weatherCell,
    agentText('td',t[row.trigger]??'—'),agentText('td',t[row.window]??'—'),agentText('td',screen),
    agentText('td',baseline?t[baseline]:t.missing),this.decision(row.withProfile),this.decision(row.withoutProfile));
  }
  wrapper.append(table);
  return wrapper;
 }
 render(){
  if(this._hass?.user?.is_admin!==true){this.replaceChildren();return;}
  const t=this.words;
  this.style.cssText='padding:24px;font:16px system-ui;color:var(--primary-text-color);';
  const style=agentText('style',`
   domosenso-frame-agent[hidden]{display:none}
   domosenso-frame-agent:not([hidden]){display:block}
   domosenso-frame-agent .agent-table-scroll{overflow:auto;margin-top:16px}
   domosenso-frame-agent .agent-study-results{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr))}
   domosenso-frame-agent .agent-study-results dl{display:grid;grid-template-columns:1fr auto;gap:8px;margin-inline-end:24px}
   domosenso-frame-agent label input{margin-inline-end:8px}
   domosenso-frame-agent table{width:100%;border-collapse:collapse}
   domosenso-frame-agent th,domosenso-frame-agent td{padding:10px 12px;text-align:start;vertical-align:top;border-bottom:1px solid var(--divider-color,#ccc)}
   domosenso-frame-agent small{display:block;margin-top:4px;color:var(--secondary-text-color,#565656)}
   domosenso-frame-agent select{font:inherit;min-height:44px;margin-inline-start:8px;max-width:100%;color:inherit;background:var(--card-background-color,#fff)}
  `);
  const main=document.createElement('main');
  main.append(agentText('h1',t.title));
  if(this.endpoints?.length>1){
   const label=agentText('label',t.frame);
   const select=document.createElement('select');
   select.setAttribute('aria-label',t.frame);
   for(const frame of this.endpoints){
    const option=agentText('option',frame.name);
    option.value=frame.id;
    select.append(option);
   }
   select.value=this.endpoint;
   select.onchange=()=>{
    this.stop();
    this.endpoint=select.value;
    this.report=null;
    this.notice=null;
    this.render();
    this.sync();
   };
   label.append(select);
   main.append(label);
  }
  const message=this.notice??(!this.endpoints?'loading':!this.endpoint?'noFrames':
   !this.report?'loading':!this.report.enabled?'disabled':!this.report.rows.length?'empty':null);
  if(message){
   const status=agentText('p',t[message]);
   status.setAttribute('role','status');
   main.append(status);
  }
  if(this.report?.rows.length){
   const beforeReturn=this.report.rows.filter(isBeforeReturn);
   main.append(this.study(beforeReturn));
   const visible=(this.onlyBeforeReturn?beforeReturn:this.report.rows).slice(0,AGENT_ROWS);
   main.append(visible.length?this.table(visible):agentText('p',t.noReturnRows));
  }
  this.replaceChildren(style,main);
 }
}
customElements.define('domosenso-frame-agent',HomeStatusAgentPanel);

class DomoSensoFramePanel extends HTMLElement {
 set hass(value){
  const changed=this._hass?.connection!==value?.connection||this._hass?.user?.id!==value?.user?.id;
  this._hass=value;this.mount();
  this.editor.hass=value;this.assistant.hass=value;this.timers.hass=value;this.hifisync.hass=value;
  this.memory.hass=value;
  this.memoryTab.hidden=value?.user?.is_admin!==true;
  this.agent.hass=value;
  this.agentTab.textContent=this.agent.words.title;
  this.agentTab.hidden=value?.user?.is_admin!==true;
  if(changed){
   this.profileLoad=null;
   this.homeProfile.replaceChildren();
   if(!this.homeProfile.hidden)this.loadHomeProfile();
  }
  const profileEditor=this.homeProfile.querySelector(PROFILE_EDITOR);
  if(profileEditor)profileEditor.hass=value;
  if(!this.started){this.started=true;this.refresh();}
 }
 mount(){
  if(this.editor)return;
  this.hifisync=document.createElement('domosenso-frame-hifisync');this.timers=document.createElement('domosenso-frame-timers');this.assistant=document.createElement('domosenso-frame-assistant');this.grants=document.createElement('div');this.editor=document.createElement('domosenso-frame-studio');this.welcome=document.createElement('section');
  this.homeProfile=document.createElement('section');
  this.memory=document.createElement('domosenso-frame-memory');
  this.agent=document.createElement('domosenso-frame-agent');
  this.homeProfile.style.cssText='padding:24px;font-family:sans-serif';
  this.welcome.style.cssText='padding:24px;max-width:760px;font-family:sans-serif;line-height:1.6';
  const title=document.createElement('h1');title.textContent='Get started with DomoSenso Frame';this.welcome.append(title);
  for(const text of ['1. Choose sources for this frame. In Template Studio, Map sources shows eligible sensors and entities; Suggested is a hint, not automatic permission. Empty mappings are allowed. Air measurements have no inferred quality thresholds.', '2. Open the Android app, enter this Home Assistant address and sign in. Select your frame. The app includes its display; a custom HA dashboard is not required.', '3. Open Devices and pairing here. Compare the six-digit code shown on the tablet before approving. Approval is specific to the device, HA user and frame.', '4. Use Template Studio to arrange widgets and apply a template after the tablet connects. Sources, templates and device grants are managed separately.']){const p=document.createElement('p');p.textContent=text;this.welcome.append(p);}
  const show=view=>{this.hifisync.hidden=view!=='hifisync';this.hifisync.style.display=view==='hifisync'?'block':'none';if(view==='hifisync')this.hifisync.load();this.timers.hidden=view!=='timers';this.timers.style.display=view==='timers'?'block':'none';this.assistant.hidden=view!=='assistant';this.assistant.style.display=view==='assistant'?'block':'none';this.editor.hidden=view!=='studio';this.editor.style.display=view==='studio'?'block':'none';this.grants.hidden=view!=='devices';this.welcome.hidden=view!=='welcome';this.homeProfile.hidden=view!=='profile';
   if(view==='profile')this.loadHomeProfile();
   this.memory.hidden=view!=='memory';
   if(view==='memory')this.memory.refresh();else this.memory.clear();
   this.agent.hidden=view!=='agent';
   this.agent.active=view==='agent';
  };
  const makeButton=(label,fn)=>{const b=document.createElement('button');b.type='button';b.textContent=label;b.style.cssText='padding:10px 18px;border:1px solid #b4c6d4;border-radius:8px;cursor:pointer';b.onclick=fn;return b;};
  const tabs=document.createElement('nav');tabs.style.cssText='display:flex;flex-wrap:wrap;gap:8px;padding:12px 24px;background:#e6edf2';
  for(const [label,view] of [['Get started','welcome'],['Template Studio','studio'],['Devices and pairing','devices'],['Assistant sources','assistant'],['Timers / Timer / Minutniki','timers'],['HiFiSync','hifisync'],['Home Profile','profile']])tabs.append(makeButton(label,()=>show(view)));
  this.agentTab=makeButton(this.agent.words.title,()=>show('agent'));
  this.agentTab.hidden=true;
  this.memoryTab=makeButton('Home Memory',()=>show('memory'));
  this.memoryTab.hidden=true;
  tabs.append(this.agentTab,this.memoryTab);
  const links=document.createElement('div');links.style.cssText='display:flex;flex-wrap:wrap;gap:8px';
  for(const [label,group] of [['Map radar','radar'],['Map temperature','rooms'],['Map air','air'],['Map weather','weather'],['Map calendars','calendars'],['Map media','media']])links.append(makeButton(label,async()=>{show('studio');if(!this.editor.mapping)await this.editor.loadMappings();if(this.editor.mapping)this.editor.openMapping(group);}));
  this.assistant.addEventListener('open-manual-assistant',async event=>{
   const endpoint=event.detail?.endpoint,editor=this.editor;
   if(!endpoint)return;
   if(!editor.library)await editor.load();
   if(!editor.library||editor.loading||editor.busy){this.assistant.notice='error';this.assistant.render();return;}
   editor.retain();editor.epoch++;editor.endpoint=endpoint;editor.mapping=null;editor.mappingGroup=null;editor.draft=null;
   editor.selectTemplate(editor.library.applied[endpoint]?.templateId||'classic');
   await editor.loadMappings();
   if(editor.endpoint===endpoint&&editor.mapping?.endpoint===endpoint){editor.openMapping('assistant');show('studio');}
   else{this.assistant.notice='error';this.assistant.render();}
  });
  const optional=document.createElement('p');
  optional.textContent='Optional. Set up household routines and comfort preferences for Home Status.';
  this.welcome.append(links,optional,makeButton('Set up Home Profile',()=>show('profile')));
  this.replaceChildren(tabs,this.welcome,this.editor,this.grants,this.assistant,this.timers,this.hifisync,this.homeProfile,this.agent,this.memory);
  show('welcome');
 }
 async loadHomeProfile(){
  if(!this._hass||this.profileLoad||this.homeProfile.querySelector(PROFILE_EDITOR))return;
  const load=this.profileLoad={};
  this.showHomeProfileMessage('Loading Home Profile…');
  let available=false;
  try{
   await this._hass.callWS({type:'domosenso_home_profile/admin_get',version:1});
   if(this.profileLoad!==load)return;
   available=true;
   if(!customElements.get(PROFILE_EDITOR))await import('/domosenso_home_profile/editor.js');
   if(this.profileLoad!==load)return;
   const editor=document.createElement(PROFILE_EDITOR);
   this.homeProfile.replaceChildren(editor);
   editor.hass=this._hass;
  }catch(error){
   if(this.profileLoad!==load)return;
   if(!available&&PROFILE_UNAVAILABLE.includes(error?.code)){
    this.showHomeProfileMessage(
     'Home Profile is optional. Add the component in DomoSenso onboarding, then set up DomoSenso Home Profile in Home Assistant.',
     {setup:true,retry:true}
    );
   }else{
    this.showHomeProfileMessage('Could not open Home Profile.',{retry:true});
   }
  }finally{
   if(this.profileLoad===load)this.profileLoad=null;
  }
 }
 showHomeProfileMessage(message,{setup=false,retry=false}={}){
  const title=document.createElement('h1');
  title.textContent='Home Profile';
  const text=document.createElement('p');
  text.setAttribute('role','status');
  text.textContent=message;
  this.homeProfile.replaceChildren(title,text);
  if(setup){
   const integrations=document.createElement('a');
   integrations.href='/config/integrations/dashboard';
   integrations.textContent='Open Home Assistant integrations';
   this.homeProfile.append(integrations,document.createTextNode(' '));
  }
  if(retry){
   const reload=document.createElement('button');
   reload.type='button';
   reload.textContent=setup?'Check setup':'Try again';
   reload.onclick=()=>this.loadHomeProfile();
   this.homeProfile.append(reload);
  }
 }
 connectedCallback(){this.timer=setInterval(()=>this.refresh(),5000);}
 disconnectedCallback(){clearInterval(this.timer);}
 async refresh(){
  if(!this._hass||this.loading)return;this.loading=true;
  try{
   const devices=await this._hass.callWS({type:'domosenso_frame/devices'});
   const root=document.createElement('main');root.style.cssText='padding:32px;font-family:sans-serif';
   const title=document.createElement('h1');title.textContent='DomoSenso Frame';root.append(title);
   const help=document.createElement('p');help.textContent='Approve only when the six-digit code matches the code shown on your tablet. Grants bind this device, HA user and endpoint.';root.append(help);
   if(!devices.length){const p=document.createElement('p');p.textContent='No pairing requests. Open the Android app to begin.';root.append(p);}
   for(const d of devices){const row=document.createElement('section');row.style.cssText='padding:16px;margin:12px 0;border:1px solid #888;border-radius:8px';
    const text=document.createElement('p');text.textContent=`${d.name} · ${d.endpoint} · ${d.state} · ${d.deviceId.slice(0,12)}${d.code?' · Code: '+d.code:''}`;row.append(text);
    if(d.state==='pending'||d.state==='approved'){const button=document.createElement('button');button.textContent=d.state==='pending'?'Approve matching code':'Revoke access';button.onclick=async()=>{button.disabled=true;try{await this._hass.callWS({type:'domosenso_frame/'+(d.state==='pending'?'approve':'revoke'),deviceId:d.deviceId,...(d.code?{code:d.code}:{})});await this.refresh();}catch(e){button.textContent=String(e.message||e.code);}};row.append(button);}
    if(d.state==='revoked'){const button=document.createElement('button');button.textContent='Remove revoked registration';button.onclick=async()=>{if(!window.confirm('Remove this revoked registration? The tablet must pair again and receive a new matching-code approval.'))return;button.disabled=true;try{await this._hass.callWS({type:'domosenso_frame/remove_device',deviceId:d.deviceId});await this.refresh();}catch(e){button.textContent=String(e.message||e.code);}};row.append(button);}root.append(row);
   }this.grants.replaceChildren(root);
  }catch(e){this.grants.textContent='Could not load device grants: '+String(e.message||e.code);}finally{this.loading=false;}
 }
}
customElements.define('domosenso-frame-panel',DomoSensoFramePanel);
