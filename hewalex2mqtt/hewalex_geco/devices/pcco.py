from .base import BaseDevice

# Hewalex PCCO (pompa ciepla CO/CWU) na sterowniku PG-426 + modul MG-426.
# Mapa zbudowana 2026-10-08 przez porownanie rejestrow z ekranem serwisowym panelu
# (menu -> lista czujnikow T1..T15, EXT, Ta1, Tp1, Ts1, Td1, EV1, I1, U1, HP1, LP1).
# Uklad rozni sie od PCWU (pcwu.py): tu rejestry 300-330 to nadal POMIARY obiegu
# chlodniczego, a konfiguracja zaczyna sie dalej (czesciowo zidentyfikowana).
#
# Port RS485 "modemowy" (po GECO EKO-LAN): adres fizyczny 4, logiczny 2; nasz
# kontroler 1/1. 38400 8N1.


class PCCO(BaseDevice):

    REG_MAX_ADR = 1436       # sondowanie 8.10.2026: modul odpowiada do 1436, dalej NACK
    REG_MAX_NUM = 226
    REG_CONFIG_START = 1000  # 538-998 puste; nastawy uzytkownika 1000-1436

    # Data/czas: PCCO pakuje je inaczej niz PCWU -> osobne typy 'dmyw' i 'hms'
    # 120: [dzien, miesiac], 122: [rok(2 cyfry), dzien tygodnia], 124: [godz, min], 126: [sek, ?]

    registers = {
        # --- czujniki temperatury (te10 = int16 / 10; -50.0 = brak czujnika "Rozw.", 130.0 = zwarcie "Zwar.") ---
        130: {'type': 'te10', 'name': 'T1',  'desc': 'T1 Temp. C - zasobnik CWU'},
        132: {'type': 'te10', 'name': 'T2',  'desc': 'T2 Temp. b - bufor CO'},
        134: {'type': 'te10', 'name': 'T3',  'desc': 'T3 Temp. w - (zasilanie? spada po starcie CO1)'},
        136: {'type': 'te10', 'name': 'T4',  'desc': 'T4 Temp. c'},
        138: {'type': 'te10', 'name': 'T5',  'desc': 'T5 (u nas Rozw. = brak)'},
        140: {'type': 'te10', 'name': 'T6',  'desc': 'T6'},
        142: {'type': 'te10', 'name': 'T7',  'desc': 'T7'},
        144: {'type': 'te10', 'name': 'T8',  'desc': 'T8'},
        146: {'type': 'te10', 'name': 'T9',  'desc': 'T9'},
        148: {'type': 'te10', 'name': 'T10', 'desc': 'T10 (brak na liscie panelu, -50.0)'},
        150: {'type': 'te10', 'name': 'T11', 'desc': 'T11'},
        152: {'type': 'te10', 'name': 'T12', 'desc': 'T12 - temperatura pokojowa CO1'},
        154: {'type': 'te10', 'name': 'T13', 'desc': 'T13 (u nas Rozw.)'},
        156: {'type': 'te10', 'name': 'T14', 'desc': 'T14 - temperatura zewnetrzna ("zew" na ekranie glownym)'},
        158: {'type': 'te10', 'name': 'T15', 'desc': 'T15 (u nas Zwar. = 130.0)'},
        160: {'type': 'te10', 'name': 'EXT', 'desc': 'EXT (u nas Zwar.)'},

        # --- stany elementow (male liczby, znaczenie do ustalenia) ---
        162: {'type': 'word', 'name': 'state162'}, 164: {'type': 'word', 'name': 'state164'},
        166: {'type': 'word', 'name': 'state166'}, 168: {'type': 'word', 'name': 'state168'},
        170: {'type': 'word', 'name': 'state170'}, 172: {'type': 'word', 'name': 'state172'},
        174: {'type': 'word', 'name': 'state174'}, 176: {'type': 'word', 'name': 'state176'},
        178: {'type': 'word', 'name': 'state178'}, 180: {'type': 'word', 'name': 'state180'},
        182: {'type': 'word', 'name': 'state182'}, 184: {'type': 'word', 'name': 'state184'},
        186: {'type': 'word', 'name': 'state186'}, 188: {'type': 'word', 'name': 'state188'},
        190: {'type': 'word', 'name': 'state190'}, 192: {'type': 'word', 'name': 'state192'},
        194: {'type': 'word', 'name': 'StatusMask194', 'desc': 'maska bitowa (0xA37F w spoczynku)'},
        196: {'type': 'word', 'name': 'Mask196'},
        198: {'type': 'word', 'name': 'Reg198'},
        208: {'type': 'word', 'name': 'Relays208', 'desc': 'skacze 0/8/128 przy pracy pompy obiegowej CO1 (przekazniki?)'},

        # --- obieg chlodniczy / elektryka (ekran serwisowy) ---
        300: {'type': 'te10', 'name': 'Ta1', 'desc': 'Ta1 - temperatura powietrza przy jednostce'},
        302: {'type': 'te10', 'name': 'Tp1', 'desc': 'Tp1 - parowanie'},
        304: {'type': 'te10', 'name': 'Td1', 'desc': 'Td1 - tloczenie'},
        306: {'type': 'te10', 'name': 'Ts1', 'desc': 'Ts1 - ssanie'},
        316: {'type': 'word', 'name': 'EV1', 'desc': 'EV1 - polozenie zaworu rozpreznego (kroki)'},
        318: {'type': 'fl10', 'name': 'I1',  'desc': 'I1 - prad sprezarki [A]'},
        320: {'type': 'word', 'name': 'U1',  'desc': 'U1 - napiecie [V]'},
        326: {'type': 'fl10', 'name': 'HP1', 'desc': 'HP1 - cisnienie wysokie [bar]'},
        330: {'type': 'fl10', 'name': 'LP1', 'desc': 'LP1 - cisnienie niskie [bar]'},

        # --- wyliczone / zadane (zmienily sie przy wlaczeniu CO1 8.10.2026) ---
        408: {'type': 'te10', 'name': 'CWU_Temp_zadana', 'desc': '"CWU Temp." z ekranu (44.0 -> 41.0 po wlaczeniu CO1) - DO POTWIERDZENIA zmiana zadanej na panelu'},
        410: {'type': 'te10', 'name': 'CO1_Temp_zadana', 'desc': '"CO1 Temp." = wyliczone zasilanie z krzywej (0 -> 28.8)'},
        412: {'type': 'te10', 'name': 'CO2_Temp_zadana', 'desc': '"CO2 Temp." (0.0, obieg nieuzywany)'},
        436: {'type': 'word', 'name': 'Enable436', 'desc': '1 -> 257 (bit 8) po wlaczeniu CO1'},
        440: {'type': 'word', 'name': 'Mode440',   'desc': '2 -> 3 po wlaczeniu CO1 (tryb pracy?)'},
        450: {'type': 'word', 'name': 'Reg450',    'desc': '0 -> 28 po wlaczeniu CO1'},
        468: {'type': 'te10', 'name': 'Reg468',    'desc': '-2.0 -> 26.8 po wlaczeniu CO1 (dolny prog zasilania CO1?)'},
        470: {'type': 'te10', 'name': 'Reg470',    'desc': '0 -> 28.8 po wlaczeniu CO1 (= CO1_Temp_zadana)'},

        # --- NASTAWY UZYTKOWNIKA (potwierdzone 8.10.2026 zmiana na panelu -> rejestr) ---
        1070: {'type': 'te10', 'name': 'CWU_komfort',        'desc': 'Obieg CWU > Temp. wody uzytkowej komfort [C] (ZAPIS)'},
        1176: {'type': 'te10', 'name': 'CO1_pokojowa_komfort', 'desc': 'Obieg CO1 > Temperatura pokojowa komfort [C] (ZAPIS)'},
        1178: {'type': 'te10', 'name': 'CO1_pokojowa_1178',  'desc': '21.3 - prawdopodobnie eko/noc (do potwierdzenia)'},
        1182: {'type': 'te10', 'name': 'CO1_pokojowa_1182',  'desc': '21.5 - do potwierdzenia'},
        1184: {'type': 'fl10', 'name': 'CO1_histereza',      'desc': 'Obieg CO1 > Histereza temp. pokojowej [C] (3 -> 4 -> 3)'},
        1186: {'type': 'te10', 'name': 'Reg1186',            'desc': '45.0 (CWU?)'},
        1188: {'type': 'te10', 'name': 'Reg1188',            'desc': '40.0 (CWU eko?)'},
        1192: {'type': 'word', 'name': 'CO1_krzywa',         'desc': 'Obieg CO1 > Numer krzywej grzewczej (ZAPIS); zmiana od razu przelicza 410/468/470'},
        1020: {'type': 'te10', 'name': 'Reg1020',            'desc': '-20.0 (temp. obliczeniowa?)'},
        1240: {'type': 'te10', 'name': 'Reg1240',            'desc': '21.0'},
        1242: {'type': 'te10', 'name': 'Reg1242',            'desc': '60.0 (max zasilania CO?)'},
    }

    # zakresy bezpiecznego zapisu (surowe slowa)
    WRITE_LIMITS = {1070: (350, 550), 1176: (150, 260), 1184: (1, 20), 1192: (1, 9)}

    def parse_datetime(self, words):
        """words: slownik {reg: word} z rejestrami 120..126 -> 'YYYY-MM-DD HH:MM:SS'."""
        try:
            # Kolejnosc bajtow jak w bibliotece zrodlowej (base.parseRegisters, typ
            # 'date'): [rok, miesiac, dzien] -- 120 = rok | miesiac<<8, 122 = dzien |
            # dzien_tyg<<8. Do 1.0.4 bylo odwrotnie (dzien<->rok) -- 10.10.2026
            # panel 26-10-10 czytalismy jako 2010-10-26.
            y, m = words[120] & 0xff, words[120] >> 8
            d = words[122] & 0xff
            h, mi = words[124] & 0xff, words[124] >> 8
            s = words[126] & 0xff
            return f"20{y:02d}-{m:02d}-{d:02d} {h:02d}:{mi:02d}:{s:02d}"
        except (KeyError, TypeError):
            return None
