"""Strings the music bar draws, per language. Pure Python.
The right half's words follow the Ramka's card.hifisync translations (components/ramka/translations)."""
STRINGS={
 'en':{'last_played':'Last played','system':'System','room':'Room','listeners':'Listeners',
       'unavailable':'Unavailable','paused':'Paused','idle':'Idle','playing':'Playing','offline':'Offline',
       'role_speaker':'Speaker','role_speakers':'Speakers','role_speaker_pair':'Pair of speakers',
       'role_subwoofer':'Subwoofer','role_subwoofers':'Subwoofers','role_subwoofer_pair':'Pair of subwoofers',
       'role_amplifier':'Amplifier','role_source':'Source','role_dac':'DAC','role_processor':'Processor',
       'role_headphone_amp':'Headphone amplifier','role_headphones':'Headphones','role_other':'Component',
       'overview_system':'Whole system','plan':'Top view','of':'of','listeners_count':'{count} on the sofa',
       'in_spot':'At the listening spot','from_spot':'From the spot','sub':'sub',
       'listener':'To listening position','front_wall':'To front wall','side_wall':'To nearest side wall','angle':'Toe-in',
       'player':'Player','readings':'Readings','input':'Input','signal':'Signal','quality':'Quality','volume':'Volume'},
 'de':{'last_played':'Zuletzt gespielt','system':'Anlage','room':'Raum','listeners':'Zuhörer',
       'unavailable':'Nicht verfügbar','paused':'Pausiert','idle':'Bereit','playing':'Wiedergabe','offline':'Offline',
       'role_speaker':'Lautsprecher','role_speakers':'Lautsprecher','role_speaker_pair':'Lautsprecherpaar',
       'role_subwoofer':'Subwoofer','role_subwoofers':'Subwoofer','role_subwoofer_pair':'Subwooferpaar',
       'role_amplifier':'Verstärker','role_source':'Quelle','role_dac':'DAC','role_processor':'Prozessor',
       'role_headphone_amp':'Kopfhörerverstärker','role_headphones':'Kopfhörer','role_other':'Komponente',
       'overview_system':'Gesamtes System','plan':'Draufsicht','of':'von','listeners_count':'{count} auf dem Sofa',
       'in_spot':'Am Hörplatz','from_spot':'Abstand zum Hörplatz','sub':'Sub',
       'listener':'Zum Hörplatz','front_wall':'Zur Vorderwand','side_wall':'Zur nächsten Seitenwand','angle':'Einwinkelung',
       'player':'Player','readings':'Messwerte','input':'Eingang','signal':'Signal','quality':'Qualität','volume':'Lautstärke'},
 'pl':{'last_played':'Ostatnio grane','system':'System','room':'Pokój','listeners':'Słuchacze',
       'unavailable':'Niedostępne','paused':'Wstrzymano','idle':'Gotowe','playing':'Gra','offline':'Brak połączenia',
       'role_speaker':'Kolumna','role_speakers':'Kolumny','role_speaker_pair':'Para kolumn',
       'role_subwoofer':'Subwoofer','role_subwoofers':'Subwoofery','role_subwoofer_pair':'Para subwooferów',
       'role_amplifier':'Wzmacniacz','role_source':'Źródło','role_dac':'Przetwornik DAC','role_processor':'Procesor',
       'role_headphone_amp':'Wzmacniacz słuchawkowy','role_headphones':'Słuchawki','role_other':'Komponent',
       'overview_system':'Cały zestaw','plan':'Rzut z góry','of':'z','listeners_count':'Na kanapie: {count}',
       'in_spot':'Na miejscu odsłuchu','from_spot':'Odległość od miejsca odsłuchu','sub':'sub',
       'listener':'Do miejsca odsłuchu','front_wall':'Od przedniej ściany','side_wall':'Od najbliższej ściany bocznej','angle':'Kąt dogięcia',
       'player':'Odtwarzacz','readings':'Odczyty','input':'Wejście','signal':'Sygnał','quality':'Jakość','volume':'Głośność'},
}
DEFAULT='en'

def strings(lang):
    return dict(STRINGS.get(lang,STRINGS[DEFAULT]))
