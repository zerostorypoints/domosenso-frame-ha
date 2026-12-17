const strings={
 en:['Refresh','Sources','No observations','Last maintenance','Gaps','History','More','Unavailable','Loading…','Incomplete','Import','Skipped','Status'],
 pl:['Odśwież','Źródła','Brak obserwacji','Ostatnie porządki','Luki','Historia','Więcej','Niedostępne','Wczytywanie…','Niepełne','Import','Pominięto','Stan'],
 de:['Aktualisieren','Quellen','Keine Beobachtungen','Letzte Wartung','Lücken','Verlauf','Mehr','Nicht verfügbar','Wird geladen…','Unvollständig','Import','Übersprungen','Status']
};
function node(tag,text){
 const el=document.createElement(tag);
 el.textContent=text;
 return el;
}
function button(text,fn){
 const b=node('button',text);
 b.type='button';
 b.onclick=fn;
 b.style.cssText='border:1px solid var(--divider-color,#999);padding:10px 16px;min-height:44px;background:var(--card-background-color);color:inherit;border-radius:12px';
 return b;
}
function date(ms){return ms?new Date(ms).toLocaleString():'—';}

class MemoryPanel extends HTMLElement {
 epoch=0;
 lost=()=>{this.offline=true;this.clear();};
 ready=()=>{this.offline=false;this.refresh();};
 bind(connection){
  if(this.connection===connection)return;
  for(const [name,handler] of [['disconnected',this.lost],['ready',this.ready]]){
   this.connection?.removeEventListener?.(name,handler);
   connection?.addEventListener?.(name,handler);
  }
  this.connection=connection;
  this.offline=connection?.connected===false;
 }
 set hass(value){
  this.bind(value?.connection);
  const changed=this.session?.connection!==value?.connection||this.session?.user?.id!==value?.user?.id||
   this.session?.user?.is_admin!==value?.user?.is_admin||this.session?.language!==value?.language;
  this.session=value;
  if(changed||!value?.user?.is_admin){
   this.clear();
   if(!this.hidden&&this.isConnected&&value?.user?.is_admin)this.refresh();
  }
 }
 clear(){this.epoch++;this.replaceChildren();}
 disconnectedCallback(){this.bind(null);this.clear();this.session=null;}
 async refresh(){
  this.clear();
  const epoch=this.epoch,h=this.session;
  if(this.offline||!h?.user?.is_admin||!this.isConnected||this.hidden)return;
  const words=strings[h.language]||strings.en;
  const active=()=>this.isConnected&&this.epoch===epoch&&this.session?.user?.is_admin&&!this.hidden;
  const page=node('section','');
  page.style.cssText='padding:20px;max-width:800px;overflow-wrap:anywhere;color:var(--primary-text-color);font:16px/1.5 system-ui';
  page.setAttribute('aria-live','polite');
  const loading=node('p',words[8]);
  page.append(node('h2','Home Memory'),button(words[0],()=>this.refresh()),loading);
  this.append(page);
  let count=0;
  try{
   const profile=await h.callWS({type:'domosenso_frame/profile'});
   for(const {id:endpoint,name} of profile.endpoints){
    if(!active())return;
    let info;
    try{info=await h.callWS({type:'domosenso_frame/home_memory_health',version:1,endpoint});}
    catch{continue;}
    if(!active())return;
    count++;
    page.append(node('h3',name||endpoint),node('p',[words[12],info.state,info.capacity,
     info.size==null?'':(info.size/1048576).toFixed(2)+' MiB',info.schema?'v'+info.schema:''].filter(Boolean).join(' · ')));
    page.append(node('p',words[3]+' '+date(info.maintenance)+' · '+words[4]+' '+(info.gaps??'—')));
    page.append(node('h4',words[1]));
    if(!info.sources.length)page.append(node('p',words[2]));
    for(const s of info.sources){
     const details=node('div','');
     const fetchPage=async cursor=>{
      const request=++details.request;
      details.replaceChildren(node('p',words[8]));
      try{
       const data=await h.callWS({type:'domosenso_frame/home_memory_evidence',version:1,endpoint,source:s.key,...(cursor?{cursor}:{})});
       if(!active()||details.request!==request)return;
       details.replaceChildren();
       if(!data.rows.length)details.append(node('p',words[2]));
       for(const row of data.rows)details.append(node('p',date(row.endUtc)+' · 15 min · '+
        (row.quality==='complete'?row.before+' → '+row.after+' ppm ('+row.delta+')':words[9]+' · '+row.reason)));
       if(data.cursor)details.append(button(words[6],()=>fetchPage(data.cursor)));
      }catch{if(active()&&details.request===request)details.replaceChildren(node('p',words[7]));}
     };
     details.request=0;
     page.append(node('strong',s.key+' · r'+s.revision+' · '+s.count),
      node('p',date(s.oldest)+' – '+date(s.newest)+' · '+words[9]+' '+(s.incomplete??0)),
      button(words[5],()=>fetchPage(null)),details);
    }
   }
  }catch{count=0;}
  if(active()){
   if(count)loading.remove();
   else loading.textContent=words[7];
  }
 }
}
customElements.define('domosenso-frame-memory',MemoryPanel);
