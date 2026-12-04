"""sensor.<bar>_listeners: people near the listening position, from LD2450 radar targets.
Pure controller over injected state, timer and writer hooks so it runs without Home Assistant in tests."""
from .hifisync_bridge import sanitize
from .listeners import targets, compute

MIN_INTERVAL=0.5
PERIOD=60

def watched(bar):
    return {t[k] for t in bar.get('listeners',{}).get('targets',[]) for k in 'xy'}

def entity_id(bar):
    return 'sensor.'+bar['id']+'_listeners'

class Listeners:
    def __init__(self,bars,states,write,later,clock,provider,now):
        self.bars={b['id']:b for b in bars if 'listeners' in b}
        self.states,self.write,self.later,self.clock,self.provider,self.now=states,write,later,clock,provider,now
        self.last={};self.pending={};self.periodic=None;self.closed=False

    def room(self,bar):
        try:
            value=self.provider(bar['player']) if self.provider else None
            result=sanitize(value,self.now()) if value is not None else None
            return result['snapshot']['room'] if result else None
        except Exception:
            return None

    def available(self,config):
        for item in config['targets']:
            for key in 'xy':
                s=self.states.get(item[key])
                if s is not None and s.state not in ('unavailable','unknown'):return True
        return False

    def publish(self,bar_id):
        bar=self.bars[bar_id];config=bar['listeners'];self.last[bar_id]=self.clock()
        eid=entity_id(bar)
        if not self.available(config):
            self.write(eid,'unavailable',{});return
        result=compute(targets(self.states,config),config,self.room(bar))
        attrs={'in_spot':result['in_spot'],'updated':self.now().isoformat()}
        if result['people'] is not None:
            attrs['people']=[{k:round(v,3) for k,v in p.items()} for p in result['people']]
        self.write(eid,result['count'],attrs)

    def refresh(self,bar_id):
        """At most one write per MIN_INTERVAL; a trailing write recomputes from the latest states."""
        if self.closed or bar_id not in self.bars or bar_id in self.pending:return
        wait=self.last.get(bar_id,-MIN_INTERVAL)+MIN_INTERVAL-self.clock()
        if wait<=0:self.publish(bar_id);return
        def fire():
            self.pending.pop(bar_id,None)
            if not self.closed:self.publish(bar_id)
        self.pending[bar_id]=self.later(wait,fire)

    def refresh_for(self,entity):
        for bar_id,bar in self.bars.items():
            if entity in watched(bar):self.refresh(bar_id)

    def start_periodic(self):
        def tick():
            if self.closed:return
            for bar_id in self.bars:self.refresh(bar_id)
            self.periodic=self.later(PERIOD,tick)
        self.periodic=self.later(PERIOD,tick)

    def close(self):
        self.closed=True
        for cancel in [*self.pending.values(),self.periodic]:
            if cancel:cancel()
        self.pending.clear()
