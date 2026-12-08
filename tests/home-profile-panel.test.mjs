import test from 'node:test';
import assert from 'node:assert/strict';
import {Window} from 'happy-dom';

const window=new Window();
Object.assign(globalThis,{window,document:window.document,HTMLElement:window.HTMLElement,customElements:window.customElements});
await import('../custom_components/domosenso_frame/panel.js');
const request={type:'domosenso_home_profile/admin_get',version:1};
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));

function frame(profile){
 const calls=[];
 const panel=document.createElement('domosenso-frame-panel');
 document.body.append(panel);
 const hass={connection:{},callWS:async message=>{
  if(message.type==='domosenso_frame/devices')return [];
  if(message.type==='domosenso_frame/profile')return {endpoints:[]};
  if(message.type==='domosenso_home_profile/admin_get'){calls.push(message);return profile();}
  return {};
 }};
 panel.hass=hass;
 const button=(label,container=panel)=>Array.from(container.querySelectorAll('button')).find(item=>item.textContent===label);
 return {panel,hass,calls,button};
}

test('Get started offers an optional Profile setup while existing tabs remain available', async()=>{
 const {panel,calls,button}=frame(async()=>{throw {code:'unknown_command'};});
 try{
  assert.equal(calls.length,0);
  const welcome=panel.querySelector('section');
  button('Set up Home Profile',welcome).click();
  await tick();
  assert.deepEqual(calls,[request]);
  assert.match(panel.textContent,/optional/);
  assert.ok(panel.querySelector('a[href="/config/integrations/dashboard"]'));
  assert.equal(panel.querySelector('domosenso-home-profile-editor'),null);
  button('Template Studio').click();
  assert.equal(panel.querySelector('domosenso-frame-studio').hidden,false);
 }finally{panel.remove();}
});

test('Home Profile opens the shared editor and retains it across Studio navigation', async()=>{
 customElements.define('domosenso-home-profile-editor',class extends HTMLElement{});
 const {panel,hass,calls,button}=frame(async()=>({revision:1}));
 try{
  button('Home Profile').click();
  await tick();
  assert.deepEqual(calls,[request]);
  const editor=panel.querySelector('domosenso-home-profile-editor');
  assert.ok(editor);
  assert.equal(editor.hass,hass);
  button('Get started').click();
  button('Set up Home Profile',panel.querySelector('section')).click();
  assert.equal(panel.querySelector('domosenso-home-profile-editor'),editor);
  const updated={...hass,language:'de'};
  panel.hass=updated;
  assert.equal(editor.hass,updated);
 }finally{panel.remove();}
});

test('A previous HA connection cannot mount its editor after the account changes', async()=>{
 let finish;
 const {panel,button}=frame(()=>new Promise(resolve=>{finish=resolve;}));
 try{
  button('Home Profile').click();
  panel.hass={connection:{},callWS:async message=>{
   if(message.type==='domosenso_home_profile/admin_get')throw {code:'unauthorized'};
   if(message.type==='domosenso_frame/devices')return [];
   return {endpoints:[]};
  }};
  finish({revision:1});
  await tick();
  assert.equal(panel.querySelector('domosenso-home-profile-editor'),null);
  assert.match(panel.textContent,/could not open Home Profile/i);
  assert.equal(panel.querySelector('a[href="/config/integrations/dashboard"]'),null);
 }finally{panel.remove();}
});
