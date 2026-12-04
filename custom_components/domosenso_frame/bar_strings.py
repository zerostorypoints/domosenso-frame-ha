"""Strings the music bar draws, per language. Pure Python."""
STRINGS={
 'en':{'last_played':'Last played','system':'System','room':'Room','listeners':'Listeners',
       'unavailable':'Unavailable','paused':'Paused','idle':'Idle','playing':'Playing'},
 'de':{'last_played':'Zuletzt gespielt','system':'Anlage','room':'Raum','listeners':'Zuhörer',
       'unavailable':'Nicht verfügbar','paused':'Pausiert','idle':'Bereit','playing':'Wiedergabe'},
 'pl':{'last_played':'Ostatnio grane','system':'System','room':'Pokój','listeners':'Słuchacze',
       'unavailable':'Niedostępne','paused':'Wstrzymano','idle':'Bezczynny','playing':'Gra'},
}
DEFAULT='en'

def strings(lang):
    return dict(STRINGS.get(lang,STRINGS[DEFAULT]))
