"""Schema for the YAML `bars:` key: one entry per music bar. Pure Python, no Home Assistant imports."""
import re
from .listeners import validate as validate_listeners

SLUG=re.compile(r'[a-z][a-z0-9_]{0,39}')
NODE=re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
PLAYER=re.compile(r'media_player\.[a-z0-9_]+')
SENSOR=re.compile(r'sensor\.[a-z0-9_]+')
COMPONENT=re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
KEYS={'id','node','player','quality','source','details','readings','listeners','volume','screen','dwell','lang'}
GROUPS={'volume':{'ceiling':(60,0,100),'max_gesture':(10,1,100),'step':(1,1,20)},
        'screen':{'dim_level':(40,0,100),'wake_s':(30,1,3600),'off_hold_s':(120,0,86400)},
        'dwell':{'component_s':(3,1,60),'overview_s':(4,1,60)}}

def _text(value,pattern,name):
    if not isinstance(value,str) or not pattern.fullmatch(value):raise ValueError('Invalid bar '+name)
    return value

def _entities(value,name,limit=16):
    if not isinstance(value,list) or len(value)>limit:raise ValueError('Invalid bar '+name)
    return [_text(v,SENSOR,name) for v in value]

def _reading(value):
    """A `readings:` entry: an entity id, or {entity, label?, precision?} for the screen's label and decimals."""
    if isinstance(value,str):return _text(value,SENSOR,'readings')
    if not isinstance(value,dict) or 'entity' not in value or set(value)-{'entity','label','precision'}:
        raise ValueError('Invalid bar readings entry')
    result={'entity':_text(value['entity'],SENSOR,'readings')}
    if 'label' in value:
        label=value['label']
        if not isinstance(label,str) or not 0<len(label.strip())<=40:raise ValueError('Invalid bar readings label')
        result['label']=label
    if 'precision' in value:
        p=value['precision']
        if type(p) is not int or not 0<=p<=6:raise ValueError('Invalid bar readings precision')
        result['precision']=p
    return result

def _group(value,name):
    spec=GROUPS[name]
    if not isinstance(value,dict) or set(value)-set(spec):raise ValueError('Invalid bar '+name)
    result={}
    for key,(default,low,high) in spec.items():
        v=value.get(key,default)
        if type(v) is not int or not low<=v<=high:raise ValueError('Invalid bar '+name+' '+key)
        result[key]=v
    return result

def validate(value):
    if not isinstance(value,dict) or set(value)-KEYS:raise ValueError('Invalid bar fields')
    if not {'id','node','player'}<=set(value):raise ValueError('Bar needs id, node and player')
    result={'id':_text(value['id'],SLUG,'id'),'node':_text(value['node'],NODE,'node'),'player':_text(value['player'],PLAYER,'player')}
    for key in ('quality','source'):
        if key in value:result[key]=_text(value[key],SENSOR,key)
    if 'details' in value:result['details']=_entities(value['details'],'details')
    if 'readings' in value:
        readings=value['readings']
        if not isinstance(readings,dict) or len(readings)>32:raise ValueError('Invalid bar readings')
        result['readings']={}
        for k,v in readings.items():
            if not isinstance(v,list) or len(v)>16:raise ValueError('Invalid bar readings')
            result['readings'][_text(k,COMPONENT,'readings key')]=[_reading(e) for e in v]
    if 'listeners' in value:result['listeners']=validate_listeners(value['listeners'])
    for name in GROUPS:result[name]=_group(value.get(name,{}),name)
    if 'lang' in value:
        if value['lang'] not in ('en','de','pl'):raise ValueError('Invalid bar lang')
        result['lang']=value['lang']
    return result

def validate_all(value):
    if not isinstance(value,list) or len(value)>8:raise ValueError('Invalid bars')
    bars=[validate(v) for v in value]
    if len({b['id'] for b in bars})!=len(bars):raise ValueError('Duplicate bar id')
    return bars
