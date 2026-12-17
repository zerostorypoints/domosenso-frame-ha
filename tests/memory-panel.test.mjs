import test from 'node:test';
import assert from 'node:assert/strict';
import {Window} from 'happy-dom';
const window=new Window();
Object.assign(globalThis,{window,document:window.document,HTMLElement:window.HTMLElement,customElements:window.customElements});
await import('../custom_components/domosenso_frame/memory-panel.js');

test('administrator clears results across identity changes and disconnect',async()=>{
 const el=document.createElement('domosenso-frame-memory');
 document.body.append(el);
 const calls=[];
 const hass={user:{id:'admin',is_admin:true},connection:{},callWS:async msg=>{
  calls.push(msg);
  if(msg.type.endsWith('/profile'))return {endpoints:[{id:'kiosk'}]};
  return {state:'ready',size:4096,sources:[{key:'fixture',count:2,revision:1}]};
 }};
 el.hass=hass;
 await el.refresh();
 assert.match(el.textContent,/fixture/);
 assert.equal(calls.some(x=>x.type.endsWith('_job')),false);
 let finish;
 el.hass={...hass,connection:{},callWS:()=>new Promise(resolve=>{finish=resolve})};
 const stale=el.refresh();
 const count=calls.length;
 el.hass={...hass,user:{id:'other',is_admin:false}};
 finish({endpoints:[{id:'old'}]});
 await stale;
 assert.equal(el.textContent,'');
 assert.equal(calls.length,count);
 el.hass=hass;
 await el.refresh();
 el.remove();
 assert.equal(el.textContent,'');
});

test('same websocket clears on disconnection and refetches on ready',async()=>{
 const el=document.createElement('domosenso-frame-memory');
 document.body.append(el);
 const connection=new window.EventTarget();
 const h={connection,user:{id:'operator',is_admin:true},callWS:async msg=>
  msg.type.endsWith('profile')?{endpoints:[{id:'hall'}]}:{state:'ready',sources:[{key:'remembered'}]}};
 el.hass=h;
 await el.refresh();
 assert.match(el.textContent,/remembered/);
 connection.dispatchEvent(new window.Event('disconnected'));
 assert.equal(el.textContent,'');
 connection.dispatchEvent(new window.Event('ready'));
 await new Promise(resolve=>setTimeout(resolve,0));
 assert.match(el.textContent,/remembered/);
 el.remove();
});
