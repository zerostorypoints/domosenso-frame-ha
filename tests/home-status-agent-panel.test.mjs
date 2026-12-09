import test from 'node:test';
import assert from 'node:assert/strict';
import {Window} from 'happy-dom';

const window=new Window();
Object.assign(globalThis,{window,document:window.document,HTMLElement:window.HTMLElement,customElements:window.customElements});
await import('../custom_components/domosenso_frame/panel.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const profile={timezone:'Europe/Zurich',endpoints:[
 {id:'frame',name:'Test Frame',displayVersion:1,homeStatusAgentVersion:1},
 {id:'spare',name:'Spare Frame',displayVersion:1,homeStatusAgentVersion:1},
 {id:'legacy',name:'Legacy Frame',displayVersion:1},
]};
const response=(ppm=820)=>({enabled:true,rows:[{
 id:'abc',at:'2026-06-07T13:12:00+00:00',trigger:'window_change',
 facts:{ppm,thresholdPpm:1000,change20mPpm:22,minutesToReturn:12,lastVentilationDropPpm:null,lastVentilationMinutes:null},
 window:'tilted',withProfile:{decision:'wait',reasons:['rising']},withoutProfile:null,screenOn:false,
}]});

function panelFixture({language='pl',report=async()=>response(),admin=true}={}){
 const calls=[];
 const makeHass=(options={})=>({connection:{},user:{id:'admin',is_admin:admin},language,callWS:async message=>{
  if(message.type==='domosenso_frame/devices')return [];
  if(message.type==='domosenso_frame/profile')return profile;
  if(message.type==='domosenso_frame/home_status_agent_report'){
   calls.push(message);return report(message);
  }
  return {};
 },...options});
 const panel=document.createElement('domosenso-frame-panel');
 document.body.append(panel);
 panel.hass=makeHass();
 const button=label=>Array.from(panel.querySelectorAll('button')).find(item=>item.textContent===label);
 return {panel,calls,button,makeHass};
}

test('the administrator tab compares both decisions and identifies an assessment with the screen off',async()=>{
 const {panel,button,calls}=panelFixture();
 try {
  assert.equal(calls.length,0);
  button('Tryb agenta').click();
  await tick();
  assert.deepEqual(calls,[{type:'domosenso_frame/home_status_agent_report',version:1,endpoint:'frame'}]);
  const table=panel.querySelector('table');
  assert.match(table.textContent,/Z profilem domu.*Bez profilu domu/);
  assert.match(table.textContent,/820 ppm.*Zmiana stanu okna.*Uchylone.*Wygaszony/);
  assert.match(table.textContent,/Poczekaj.*Rosnące CO₂.*Brak poprawnej decyzji/);
  assert.equal(table.querySelector('time').dateTime,'2026-06-07T13:12:00+00:00');
  assert.deepEqual(Array.from(panel.querySelector('domosenso-frame-agent select').options,({value})=>value),['frame','spare']);
 }finally{panel.remove();}
});

test('visible refresh is bounded and stops after leaving the tab',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 let count=0;
 const {panel,button,calls}=panelFixture({language:'en',report:async()=>response(800+count++)});
 try {
  button('Agent mode').click();
  await tick();
  assert.equal(calls.length,1);
  t.mock.timers.tick(15_000);
  await tick();
  assert.equal(calls.length,2);
  assert.match(panel.querySelector('table').textContent,/801 ppm/);
  button('Get started').click();
  t.mock.timers.tick(60_000);
  await tick();
  assert.equal(calls.length,2);
 }finally{panel.remove();}
});

test('changes of account invalidate an in-flight report and restrict history to administrators',async()=>{
 let finish;
 const {panel,button,calls,makeHass}=panelFixture({report:()=>new Promise(resolve=>{finish=resolve;})});
 try {
  button('Tryb agenta').click();
  await tick();
  assert.equal(calls.length,1);
  panel.hass=makeHass({user:{id:'viewer',is_admin:false}});
  finish(response(999));
  await tick();
  assert.equal(button('Tryb agenta').hidden,true);
  assert.equal(panel.querySelector('table'),null);
  assert.equal(calls.length,1);
 }finally{panel.remove();}
});

test('selecting another frame discards an in-flight result for the previous frame',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 let previousRefresh;
 const {panel,button,calls}=panelFixture({language:'de',report:({endpoint})=>{
  if(endpoint==='spare')return response(725);
  if(calls.length===1)return response(800);
  return new Promise(resolve=>{previousRefresh=resolve;});
 }});
 try {
  button('Agentenmodus').click();
  await tick();
  t.mock.timers.tick(15_000);
  await tick();
  const picker=panel.querySelector('domosenso-frame-agent select');
  picker.value='spare';
  picker.dispatchEvent(new window.Event('change'));
  await tick();
  assert.equal(calls.at(-1).endpoint,'spare');
  assert.match(panel.querySelector('table').textContent,/725 ppm/);
  previousRefresh(response(999));
  await tick();
  assert.match(panel.querySelector('table').textContent,/725 ppm/);
 }finally{panel.remove();}
});

test('unknown and empty histories give user-facing status without exposing errors',async()=>{
 for(const [report,expected] of [
  [async()=>({enabled:true,rows:[]}),/Nie zapisano jeszcze decyzji/],
  [async()=>({enabled:false,rows:[]}),/Tryb agenta jest wyłączony dla tej ramki/],
  [async()=>{throw {code:'unknown_command',message:'internal source'};},/Ten mostek nie udostępnia historii agenta/],
 ]){
  const {panel,button}=panelFixture({report});
  try {
   button('Tryb agenta').click();
   await tick();
   assert.match(panel.textContent,expected);
   assert.doesNotMatch(panel.textContent,/internal source/);
  }finally{panel.remove();}
 }
});

test('the pre-return study counts complete checks and compares each agent decision to the same threshold rule',async()=>{
 const studyRow=(id,minutesToReturn,ppm,withProfile,withoutProfile,extra={})=>({
  ...response(ppm).rows[0],id,window:'closed',facts:{...response(ppm).rows[0].facts,minutesToReturn},
  withProfile:{decision:withProfile,reasons:['near_threshold']},
  withoutProfile:{decision:withoutProfile,reasons:[]},...extra,
 });
 const rows=[
  studyRow('before',45,850,'show','wait',{
   baselineDecision:'skip',
   weather:{temperatureC:-2.5,humidityPercent:84,condition:'cloudy',observedAt:'2026-06-07T13:10:00+00:00'},
  }),
  studyRow('threshold',0,1000,'wait','skip'),
  studyRow('open',10,1234,'skip','wait',{window:'tilted',weather:{temperatureC:9,observedAt:'invalid'}}),
  studyRow('outside',46,1300,'show','show'),
  studyRow('incomplete',12,1150,'wait','skip',{withoutProfile:null}),
  studyRow('no-calendar',null,890,'wait','skip'),
  studyRow('invalid-rule',2,1100,'wait','skip',{baselineDecision:null}),
 ];
 const {panel,button}=panelFixture({report:async()=>({enabled:true,rows})});
 try {
  button('Tryb agenta').click();
  await tick();
  const view=panel.querySelector('domosenso-frame-agent');
  const summary=view.querySelector('[data-agent-study-summary]');
  assert.match(summary.textContent,/45 minut przed powrotem/);
  assert.match(summary.textContent,/Kompletne oceny.*3.*Z danymi o pogodzie.*1/);
  const comparisons=Array.from(summary.querySelectorAll('dd'),node=>node.textContent);
  assert.deepEqual(comparisons,['1','1','1','0','1','2']);
  const table=view.querySelector('table');
  const headers=Array.from(table.querySelectorAll('th'),node=>node.textContent);
  const comparison=headers.indexOf('Reguła progowa');
  const weather=headers.indexOf('Pogoda na zewnątrz');
  assert.ok(comparison>=0&&weather>=0);
  const cells=Array.from(table.querySelectorAll('tbody tr'),row=>Array.from(row.cells,cell=>cell.textContent));
  assert.match(cells[0][weather],/-2,5 °C.*84%.*Pochmurno/);
  assert.equal(cells[1][weather],'Brak danych');
  assert.equal(cells[2][weather],'Brak danych');
  assert.equal(cells[0][comparison],'Pomiń');
  assert.equal(cells[1][comparison],'Zaproponuj wietrzenie');
  assert.equal(cells[2][comparison],'Pomiń');
  assert.equal(cells[6][comparison],'Brak danych');
  const filter=view.querySelector('[data-agent-return-filter]');
  filter.click();
  assert.equal(view.querySelectorAll('tbody tr').length,5);
  assert.match(view.querySelector('tbody tr').textContent,/45 min/);
 }finally{panel.remove();}
});

test('the pre-return filter can show a check older than the 50 rows in the regular view',async()=>{
 const recent={...response(790).rows[0],facts:{...response(790).rows[0].facts,minutesToReturn:null}};
 const earlier={...response(760).rows[0],window:'closed',withoutProfile:{decision:'skip',reasons:[]}};
 const rows=[...Array.from({length:50},(_,index)=>({...recent,id:String(index)})),earlier];
 const {panel,button}=panelFixture({language:'en',report:async()=>({enabled:true,rows})});
 try {
  button('Agent mode').click();
  await tick();
  const view=panel.querySelector('domosenso-frame-agent');
  assert.equal(view.querySelectorAll('tbody tr').length,50);
  assert.doesNotMatch(view.querySelector('table').textContent,/760 ppm/);
  assert.match(view.querySelector('[data-agent-study-summary]').textContent,/Complete checks.*1/);
  view.querySelector('[data-agent-return-filter]').click();
  assert.equal(view.querySelectorAll('tbody tr').length,1);
  assert.match(view.querySelector('table').textContent,/760 ppm/);
 }finally{panel.remove();}
});
