"""Music bar payloads: the static model (system, room, strings) and the live values. Pure Python."""
import math
import json
import logging
from .bar_strings import strings

_LOGGER=logging.getLogger(__name__)
LIMIT=32768
CLASS='bar-1920x480'
UNKNOWN=('unavailable','unknown')

def encode(obj):
    return json.dumps(obj,separators=(',',':'),ensure_ascii=False)

def fits(text):
    return len(text.encode('utf-8'))<=LIMIT

def system_parts(system):
    """Ramka order (hifisync-music.js systemParts): rack order first, unracked last; quantity expands to parts."""
    order={}
    for cid in (i for row in system.get('rack',[]) for i in row):
        order.setdefault(cid,len(order))
    components=sorted(system.get('components',[]),key=lambda c:order.get(c['id'],float('inf')))
    return [(c,i) for c in components for i in range(c['quantity'])]

def room_parts(room):
    """Ramka order (roomParts): left, right, subwoofers; listening position last."""
    rank={'left':0,'right':1,'subwoofer':2,'listening':3}
    placements=sorted(room.get('placements',[]),key=lambda p:rank.get(p['role'],len(rank)))
    return [{'role':p['role'],'xM':p['xM'],'yM':p['yM'],'rotationDeg':p.get('rotationDeg')} for p in placements]

def _cut(model):
    """Shrink until the payload fits: labels, drawings, components from the end, room, system. One warning names the cuts."""
    if fits(encode(model)):return model
    cuts=[]
    parts=model['system']['components'] if model['system'] else []
    if any(p['label'] is not None for p in parts):
        for part in parts:part['label']=None
        cuts.append('component labels')
    if not fits(encode(model)) and any(p.get('drawing') is not None for p in parts):
        for part in parts:part['drawing']=None
        cuts.append('component drawings')
    if not fits(encode(model)) and parts:
        total=len(parts)
        while parts and not fits(encode(model)):parts.pop()
        cuts.append('%d of %d components'%(total-len(parts),total))
    if not fits(encode(model)) and model['room'] is not None:
        model['room']=None;cuts.append('room')
    if not fits(encode(model)) and model['system'] is not None:
        model['system']=None;cuts.append('system')
    _LOGGER.warning('Music bar model exceeds %d bytes; dropped %s',LIMIT,', '.join(cuts))
    return model

def drawing(component):
    """HiFiSync's SVG for the bar to fetch; the revision in the URL makes a changed drawing a new address."""
    url,revision=component.get('drawingUrl'),component.get('drawingRevision')
    return url+'?r='+revision if url and revision else None

def build_model(config,projection,lang,image_url=None):
    snapshot=projection['snapshot'] if projection else None
    system=room=None
    if snapshot:
        s=snapshot['system']
        system={'name':s['name'],'components':[
            {'key':'%s:%d'%(c['id'],i),'id':c['id'],'index':i,'label':c['label'],'role':c['role'],
             'image':image_url(c['id']) if image_url else None,'drawing':drawing(c)} for c,i in system_parts(s)]}
        r=snapshot.get('room')
        if r:room={'widthM':r['widthM'],'lengthM':r['lengthM'],'placements':room_parts(r),'image':None}
    return _cut({'v':1,'class':CLASS,'lang':lang,'strings':strings(lang),'system':system,'room':room})

def _state(states,entity):
    return states.get(entity)

def _text(states,entity):
    s=_state(states,entity) if entity else None
    return None if s is None or s.state in UNKNOWN else s.state

def _number(state,precision):
    """A numeric state for the screen: `precision` decimals when known, else at most two, trailing zeros dropped."""
    try:x=float(state)
    except (TypeError,ValueError):return state
    if not math.isfinite(x):return state
    if precision is not None:return f'{x:.{precision}f}'
    if x.is_integer() and '.' not in state and 'e' not in state.lower():return state
    return f'{x:.2f}'.rstrip('0').rstrip('.')

def _reading(states,entry,precision=None):
    """`entry` is an entity id or {entity, label?, precision?} from the bar's `readings:`."""
    if isinstance(entry,dict):
        entity,label,digits=entry['entity'],entry.get('label'),entry.get('precision')
    else:entity,label,digits=entry,None,None
    if digits is None and precision is not None:digits=precision(entity)
    s=_state(states,entity)
    if s is None or s.state in UNKNOWN:
        return {'label':label or entity,'value':None,'state':'unavailable'}
    attrs=s.attributes or {}
    unit=attrs.get('unit_of_measurement')
    return {'label':label or attrs.get('friendly_name',entity),'value':_number(s.state,digits)+(' '+unit if unit else ''),'state':'ok'}

def update_last_played(previous,player):
    """Memory for build_values: the last track seen while playing."""
    if player and player.get('state')=='playing' and player.get('title'):
        return {k:player.get(k) for k in ('title','artist','album','cover')}
    return previous

def build_values(config,states,listeners,last_played,precision=None):
    """`precision(entity)` gives an entity's display precision from Home Assistant, or None."""
    s=_state(states,config['player'])
    attrs=(s.attributes or {}) if s is not None else {}
    state=s.state if s is not None else 'unavailable'
    volume=attrs.get('volume_level')
    player={'state':state,'title':attrs.get('media_title'),'artist':attrs.get('media_artist'),
            'album':attrs.get('media_album_name'),'service':attrs.get('app_name'),
            'cover':attrs.get('entity_picture'),'position':attrs.get('media_position'),
            'duration':attrs.get('media_duration'),'updated':attrs.get('media_position_updated_at'),
            'volume':round(volume*100) if isinstance(volume,(int,float)) else None,
            'quality':_text(states,config.get('quality')),'source':_text(states,config.get('source')),
            'details':[r for r in (_reading(states,e,precision) for e in config.get('details',[])) if r['state']=='ok']}
    for key in ('title','artist','album','service','cover','position','duration','updated'):
        if player[key] in ('',None):player[key]=None
    if hasattr(player['updated'],'isoformat'):
        player['updated']=player['updated'].isoformat()
    readings={k:[_reading(states,e,precision) for e in ids] for k,ids in config.get('readings',{}).items()}
    return {'player':player,'readings':readings,'listeners':listeners,'last_played':last_played}
