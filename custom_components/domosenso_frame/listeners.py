"""Map LD2450 radar targets into HiFiSync room metres and count people at the listening position."""
import math
import re

ENTITY=re.compile(r'sensor\.[a-z0-9_]+')
DEFAULT_ZONE={'width_m':2.4,'depth_m':1.2}
KEYS={'targets','pose','zone','radar_zone','spot_radius_m'}

def _num(value,low=-math.inf,high=math.inf):
    if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:raise ValueError('Invalid listeners number')
    return float(value)

def validate(value):
    if not isinstance(value,dict) or set(value)-KEYS:raise ValueError('Invalid listeners fields')
    items=value.get('targets')
    if not isinstance(items,list) or not 1<=len(items)<=3:raise ValueError('Select 1 to 3 radar targets')
    result={'targets':[]}
    for item in items:
        if not isinstance(item,dict) or set(item)!={'x','y'} or not all(isinstance(item[k],str) and ENTITY.fullmatch(item[k]) for k in 'xy'):raise ValueError('Invalid radar target')
        result['targets'].append({'x':item['x'],'y':item['y']})
    if 'pose' in value:
        pose=value['pose']
        if not isinstance(pose,dict) or set(pose)-{'x_m','y_m','rotation_deg','mirror_x'} or not {'x_m','y_m','rotation_deg'}<=set(pose):raise ValueError('Invalid radar pose')
        mirror=pose.get('mirror_x',False)
        if not isinstance(mirror,bool):raise ValueError('Invalid radar pose')
        result['pose']={'x_m':_num(pose['x_m'],-100,100),'y_m':_num(pose['y_m'],-100,100),'rotation_deg':_num(pose['rotation_deg'],-360,360),'mirror_x':mirror}
    zone=value.get('zone',{})
    if not isinstance(zone,dict) or set(zone)-set(DEFAULT_ZONE):raise ValueError('Invalid listeners zone')
    zone={**DEFAULT_ZONE,**zone}
    result['zone']={k:_num(zone[k],0.1,20) for k in DEFAULT_ZONE}
    if 'radar_zone' in value:
        rz=value['radar_zone']
        if not isinstance(rz,dict) or set(rz)!={'x_min_mm','x_max_mm','y_min_mm','y_max_mm'}:raise ValueError('Invalid radar zone')
        rz={k:_num(v,-20000,20000) for k,v in rz.items()}
        if rz['x_min_mm']>=rz['x_max_mm'] or rz['y_min_mm']>=rz['y_max_mm']:raise ValueError('Invalid radar zone')
        result['radar_zone']=rz
    result['spot_radius_m']=_num(value.get('spot_radius_m',0.5),0.05,5)
    return result

def _mm(states,eid):
    state=states.get(eid)
    try:n=float(state.state)
    except (AttributeError,ValueError,TypeError):return None
    return n if math.isfinite(n) else None

def targets(states,config):
    points=[]
    for item in config['targets']:
        x,y=_mm(states,item['x']),_mm(states,item['y'])
        if x is None or y is None or (x==0 and y==0):continue
        points.append((x/1000,y/1000))
    return points

def to_room(point,pose):
    t=math.radians(pose['rotation_deg']);x,y=point
    if pose.get('mirror_x'):x=-x
    return (pose['x_m']+x*math.cos(t)+y*math.sin(t),pose['y_m']-x*math.sin(t)+y*math.cos(t))

def _spot(room):
    for p in (room or {}).get('placements') or []:
        if p.get('role')=='listening':return p['xM'],p['yM']
    return None

def compute(points,config,room):
    spot=_spot(room)
    if spot and config.get('pose'):
        zone={**DEFAULT_ZONE,**(config.get('zone') or {})};radius=config.get('spot_radius_m',0.5)
        people=[]
        for p in points:
            x,y=to_room(p,config['pose'])
            if abs(x-spot[0])<=zone['width_m']/2 and abs(y-spot[1])<=zone['depth_m']/2:
                people.append({'x_m':x,'y_m':y,'distance_to_spot_m':math.hypot(x-spot[0],y-spot[1])})
        return {'count':len(people),'in_spot':sum(p['distance_to_spot_m']<=radius for p in people),'people':people}
    rz=config.get('radar_zone')
    if rz:points=[p for p in points if rz['x_min_mm']<=p[0]*1000<=rz['x_max_mm'] and rz['y_min_mm']<=p[1]*1000<=rz['y_max_mm']]
    return {'count':len(points),'in_spot':None,'people':None}
