"""Music bar runtime: drives one ESPHome bar through its API actions and handles its esphome.bar_input events.
Pure controller over injected service, state, timer and clock hooks so it runs without Home Assistant in tests."""
import logging
import math
from .bar_model import build_model, build_values, encode, update_last_played
from .hifisync_bridge import sanitize
from .sensor import entity_id as listeners_entity

_LOGGER=logging.getLogger(__name__)
MIN_INTERVAL=0.5
PERIOD=5
LANGS=('en','de','pl')
TAPS={'play':'media_play_pause','next':'media_next_track','prev':'media_previous_track'}

async def call_logged(services,domain,service,data):
    """Run a service call as a task body; a missing service (node not connected yet) must not escape the task."""
    # blocking: a call to a disconnected node fails here, at debug, not in Home Assistant's own task as an error.
    try:await services.async_call(domain,service,data,blocking=True)
    except Exception:
        (_LOGGER.debug if domain=='esphome' else _LOGGER.warning)('Service %s.%s failed',domain,service,exc_info=True)

PLAYING=('playing','buffering')  # buffering between tracks must not blink the screen

def screen_mode(player_state,listeners_count,absent_since,now,off_hold_s):
    if player_state in PLAYING:return 'on'
    if listeners_count:return 'dim'
    if absent_since is not None and now-absent_since<off_hold_s:return 'dim'
    return 'off'

def guard_volume(requested,current,ceiling,max_gesture):
    """Absolute 0-100 target: raising stops at the ceiling and at max_gesture; lowering is limited to max_gesture."""
    if requested<=current:result=max(requested,current-max_gesture)
    else:result=max(current,min(requested,ceiling,current+max_gesture))
    return max(0,min(100,result))

def number(value):
    """An event's value as a finite float: ESPHome events carry strings ("42"), tests and other senders numbers."""
    if type(value) in (int,float):result=float(value)
    elif isinstance(value,str):
        try:result=float(value)
        except ValueError:return None
    else:return None
    return result if math.isfinite(result) else None

def registry_precision(options):
    """An entity's display precision from its registry options: the user's, else the integration's suggestion."""
    sensor=(options or {}).get('sensor') or {}
    for key in ('display_precision','suggested_display_precision'):
        value=sensor.get(key)
        if type(value) is int and 0<=value<=6:return value
    return None

def watched(config):
    entities={config['player'],*(config.get(k) for k in ('quality','source')),*config.get('details',[])}
    entities.update(e['entity'] if isinstance(e,dict) else e for ids in config.get('readings',{}).values() for e in ids)
    if 'listeners' in config:entities.add(listeners_entity(config))
    entities.discard(None)
    return entities

class BarRuntime:
    def __init__(self,config,call_service,states,later,clock,provider,now,language='en',precision=None):
        self.config,self.call_service,self.states,self.later,self.clock,self.provider,self.now=config,call_service,states,later,clock,provider,now
        self.precision=precision  # entity -> display precision from the entity registry, or None
        self.lang=config.get('lang') or (language if language in LANGS else 'en')
        self.watched=watched(config);self.node=config['node'].replace('-','_')
        self.closed=False;self.periodic=self.pending=self.wake_timer=None
        self.last_values=self.last_model=self.last_screen=None;self.last_push=None
        self.last_played=None;self.count=None;self.absent_since=None
        self.wake_until=None;self.screen_off=False

    def send(self,action,key,data):
        try:self.call_service('esphome',self.node+'_bar_set_'+action,{key:data})
        except Exception:_LOGGER.debug('Bar %s action %s failed',self.config['id'],action,exc_info=True)

    def listeners(self):
        if 'listeners' not in self.config:return None
        s=self.states.get(listeners_entity(self.config))
        if s is None or s.state in ('unavailable','unknown'):return None
        try:count=int(s.state)
        except (TypeError,ValueError):return None
        attrs=s.attributes or {}
        return {'count':count,'in_spot':attrs.get('in_spot'),'people':attrs.get('people')}

    def track_listeners(self):
        data=self.listeners();count=data['count'] if data else None
        if count:self.absent_since=None
        elif self.count and self.absent_since is None:self.absent_since=self.clock()
        self.count=count

    def projection(self):
        try:
            value=self.provider(self.config['player']) if self.provider else None
            return sanitize(value,self.now(),drawing_urls=True) if value is not None else None
        except Exception:
            return None

    def model(self):
        return encode(build_model(self.config,self.projection(),self.lang))

    def values(self):
        values=build_values(self.config,self.states,self.listeners(),self.last_played,self.precision)
        self.last_played=update_last_played(self.last_played,values['player'])
        values['last_played']=self.last_played
        return encode(values)

    def settings(self):
        c=self.config
        return encode({'v':1,'dim_level':c['screen']['dim_level'],'wake_s':c['screen']['wake_s'],'off_hold_s':c['screen']['off_hold_s'],
            'volume_step':c['volume']['step'],'max_gesture':c['volume']['max_gesture'],'ceiling':c['volume']['ceiling'],
            'component_s':c['dwell']['component_s'],'overview_s':c['dwell']['overview_s']})

    def push(self,force=False):
        if self.closed:return
        text=self.values()
        if not force and text==self.last_values:return
        self.last_values=text;self.last_push=self.clock()
        self.send('values','values',text)

    def push_soon(self):
        """At most one push per MIN_INTERVAL; a trailing push rebuilds from the latest states."""
        if self.closed or self.screen_off or self.pending:return
        wait=MIN_INTERVAL if self.last_push is None else self.last_push+MIN_INTERVAL-self.clock()
        if self.last_push is None or wait<=0:self.push();return
        def fire():
            self.pending=None
            if not self.closed and not self.screen_off:self.push()
        self.pending=self.later(wait,fire)

    def check_model(self,force=False):
        text=self.model()
        if force or text!=self.last_model:
            self.last_model=text;self.send('model','model',text)

    def mode(self):
        now=self.clock()
        if self.wake_until is not None and now<self.wake_until:return 'on'
        s=self.states.get(self.config['player'])
        return screen_mode(s.state if s is not None else 'unavailable',self.count,self.absent_since,now,self.config['screen']['off_hold_s'])

    def evaluate(self,force=False):
        if self.closed:return
        mode=self.mode()
        if force or mode!=self.last_screen:
            self.last_screen=mode;self.send('screen','mode',mode)
            if mode!='off' and self.screen_off:self.screen_off=False;self.push(True)

    def entity_changed(self,entity):
        if self.closed or entity not in self.watched:return
        self.track_listeners()
        self.evaluate();self.push_soon()

    def hello(self):
        self.screen_off=False;self.track_listeners()
        self.check_model(True);self.send('settings','settings',self.settings())
        self.push(True);self.evaluate(True)

    def wake(self):
        wake_s=self.config['screen']['wake_s']
        self.wake_until=self.clock()+wake_s
        if self.wake_timer:self.wake_timer()
        self.wake_timer=self.later(wake_s,self.evaluate)
        self.evaluate()
        if self.screen_off:self.screen_off=False;self.push(True)

    def volume(self,value):
        if type(value) not in (int,float) or not math.isfinite(value):return
        s=self.states.get(self.config['player'])
        level=(s.attributes or {}).get('volume_level') if s is not None else None
        current=round(level*100) if isinstance(level,(int,float)) else 0
        v=self.config['volume']
        target=guard_volume(round(value),current,v['ceiling'],v['max_gesture'])
        self.act('volume_set',{'volume_level':target/100})

    def act(self,service,data=None):
        try:self.call_service('media_player',service,{'entity_id':self.config['player'],**(data or {})})
        except Exception:_LOGGER.warning('Bar %s: media_player.%s failed',self.config['id'],service,exc_info=True)

    def on_event(self,data):
        if self.closed or data.get('bar')!=self.config['id']:return
        kind,target=data.get('kind'),data.get('target')
        if kind=='hello':self.hello()
        elif kind=='tap' and target in TAPS:self.act(TAPS[target])
        elif kind=='volume':
            value=number(data.get('value'))
            if value is not None:self.volume(value)
        elif kind=='wake':self.wake()
        elif kind=='screen' and target=='off':
            self.screen_off=True;self.last_screen='off'
        elif kind=='screen' and target=='on':
            self.screen_off=False;self.last_screen='on';self.push(True)

    def start(self):
        self.closed=False;self.track_listeners()
        def tick():
            if self.closed:return
            try:self.check_model();self.evaluate()
            except Exception:_LOGGER.warning('Bar %s tick failed',self.config['id'],exc_info=True)
            self.periodic=self.later(PERIOD,tick)
        self.periodic=self.later(PERIOD,tick)

    def stop(self):
        self.closed=True
        for cancel in (self.periodic,self.pending,self.wake_timer):
            if cancel:cancel()
        self.periodic=self.pending=self.wake_timer=None
