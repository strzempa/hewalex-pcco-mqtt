#!/usr/bin/env python3
"""
hewalex2mqtt -- pompa ciepla Hewalex PCCO (sterownik PG-426 + modul MG-426) -> MQTT
z automatycznym wykrywaniem encji w Home Assistant (MQTT Discovery).

Polaczenie: konwerter USR-DR164 (RS485 <-> WiFi, TCP server 8899, tryb przezroczysty,
38400 8N1) wpiety w port "modemowy" modulu MG-426 (po GECO EKO-LAN). Protokol GECO
obsluguje biblioteka `hewalex_geco` (GPL-3, z Domoticz-Hewalex) z wlasna klasa PCCO.
Adresy: nasz kontroler 1/1, modul 4/2 (fizyczny/logiczny).

Co robi skrypt:
  1. co `interval` s czyta bloki rejestrow statusu (czujniki T1..T15, obieg chlodniczy,
     wyliczone zadane, tryb) i co `config_every` cykli blok nastaw (1070..1243),
  2. splaszcza to do JSON-a na `<base>/state`,
  3. szacuje moc sprezarki (U1*I1) i caluje ja do kWh (plik w /data),
  4. publikuje discovery: sensory, binary_sensory, `number` dla nastaw, `climate` CO1
     i `water_heater` CWU,
  5. slucha `<base>/set/<nastawa>` i zapisuje do modulu (FNC 0x60, oczekuje ack 0x70),
     potem od razu czyta rejestr z powrotem.

Zapis dziala tylko dla rejestrow z WRITABLE i w ich zakresie; `allow_write: false`
w opcjach wylacza go calkowicie (encje number/climate staja sie tylko do odczytu).

Zweryfikowane 8.10.2026: zapis 1070 (CWU komfort) -> ack 0x70, panel pokazuje nowa wartosc.

1.0.3 (10.10.2026):
  6. ALARMY: dekoduje rejestry 414 (G01-G04), 418 (S01-S14), 422 (S15/C01/C02) z bloku
     statusu oraz -- jesli modul je udostepnia -- 2120 (P01-P13) i 2121 (F01-F07).
     Encje: sensor `alarmy` (lista kodow albo "brak", atrybut `lista`), `alarmy_liczba`,
     binary `alarm_aktywny`.
  7. ZEGAR: sensor `zegar_roznica_s` (zegar pompy - HA), binary `zegar_rozjechany` (> 5 min).

1.0.4 (10.10.2026):
  - USUNIETA synchronizacja zegara. Sprawdzone na zywo: zapis rej. 124/126 dostaje ack 0x70,
    ale modul MG-426 po sekundzie wraca do czasu z panelu PG-426 -- zegar zyje w panelu,
    modul tylko go kopiuje (patrz hewalex_geco/devices/pcwu.py: rej. 252 = 0x14 "date/time
    changed" -> modul czyta 120.. z panelu). Z portu modemowego nie ma drogi do panelu.
    Zegar ustawia sie TYLKO na panelu (Ustawienia sterownika -> Data i czas). Zostaje
    pomiar roznicy + binary "rozjechany" (push w HA). Konwencja dnia tyg. w 122: 0 = Pn.

1.0.5 (10.10.2026):
  - POPRAWKA DATY: rej. 120 = [rok | miesiac<<8], 122 = [dzien | dzien_tyg<<8] (jak w
    bibliotece zrodlowej). Wczesniej dzien i rok byly zamienione.
1.0.6 (10.10.2026):
  - climate/water_heater: szablony temperatury NIE uzywaja juz `this.state` jako zapasu
    (dla climate this.state to tryb "heat"/"off" -> "Could not parse temperature_state_template
    from heat"); zapas = this.attributes.temperature / current_temperature.
  - binary_sensor: brak klucza w payloadzie (zgubiony blok) -> poprzedni stan, nie blad.
1.0.8 (15.10.2026):
  - ROZSZYFROWANIE WYJSC: rej. 208 (przekazniki) oraz 194/196/198 jako HEX + lista
    zapalonych bitow (sensor `wyjscia_208` itd., diagnostyczne). Osobne binary dla bitow
    0x08 i 0x80 z rej. 208 (dotad oba razem = "pompa obiegowa CO1"; pompy podlogowki
    parter+pietro sa na tym wyjsciu sterownika). Kazda zmiana 194/196/198/208 idzie do
    logu dodatku z kontekstem (T1, T2, T12, I1, EV1, zadane) -- do ustalenia, ktory bit
    to pompa CO1, zawor CWU/CO, grzalka.
1.0.9 (15.10.2026):
  - log ZMIANA pomija bit 7 rej. 194 (miga co ~15 s przy pracy sprezarki).
1.1.1 (16.10.2026):
  - rej. 1182 (CO1 pokojowa, 21.5 -- podejrzenie: zadana nocna/programu) do zapisu
    (`<base>/set/co1_pokojowa_1182`); opcja co1_lustro_1182 = zapis komfort CO1 takze do 1182.
1.1.0 (16.10.2026):
  - SKAN REJESTROW (opcja skan_rejestrow, domyslnie wlaczona): w kazdym cyklu jeden
    blok (226 B) z zakresu skan_od..skan_do (domyslnie 0..2600), czyli pelny przebieg
    co ~3 min. Kazda zmiana slowa -> /share/hewalex2mqtt/skan/zmiany-RRRR-MM-DD.csv
    z kontekstem (T1, T2, T12, T14, I1, rej. 208, tryb). Rejestry, ktore zmieniaja sie
    prawie przy kazdym przebiegu (temperatury, zegar), sa automatycznie wyciszane
    (lista w szum.json). Bloki z NACK pomijane (ponawiane co 50 przebiegow).
    Ostatni pelny obraz: obraz.json. Do rozpracowania 162-192, bitu grzalki,
    odszraniania, dezynfekcji itd.
  - "Pompa obiegowa CO1" = bit 5 rej. 208 (test 15.10: zadana 23 -> bit 5 + spadek T2);
    dotad maska 0x88 pokazywala grzanie CWU. Nowe: "Grzanie CWU" (bit 3), "Pompa
    ladujaca" (bit 0), "bit 6"; usunieta encja bit 7.
"""

import argparse
import json
import logging
import os
import queue
import signal
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import serial  # noqa: E402
from hewalex_geco.devices import PCCO  # noqa: E402

VERSION = "1.2.3"

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover
    sys.exit("brak biblioteki paho-mqtt: pip install paho-mqtt")

log = logging.getLogger("hewalex2mqtt")


# --------------------------------------------------------------------------- #
# konfiguracja
# --------------------------------------------------------------------------- #

def env(name, default=None, cast=str):
    val = os.environ.get(name)
    if val is None or val == "":
        return default
    try:
        return cast(val)
    except ValueError:
        log.warning("zla wartosc %s=%r, uzywam %r", name, val, default)
        return default


def env_bool(name, default):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description="Most Hewalex PCCO (GECO RS485 przez USR-DR164) -> MQTT z HA discovery.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--host", default=env("HEWALEX_HOST", "192.168.1.100"))
    ap.add_argument("--port", type=int, default=env("HEWALEX_PORT", 8899, int))
    ap.add_argument("--ids", default=env("HEWALEX_IDS", "1,1;4,2"),
                    help="adresy kontroler;modul jako hard,soft;hard,soft")
    ap.add_argument("--interval", type=float, default=env("POLL_INTERVAL", 15.0, float))
    ap.add_argument("--config-every", type=int, default=env("CONFIG_EVERY", 4, int),
                    help="co ktory cykl czytac blok nastaw 1070..1243")
    ap.add_argument("--mqtt-host", default=env("MQTT_HOST", "core-mosquitto"))
    ap.add_argument("--mqtt-port", type=int, default=env("MQTT_PORT", 1883, int))
    ap.add_argument("--mqtt-user", default=env("MQTT_USER"))
    ap.add_argument("--mqtt-password", default=env("MQTT_PASSWORD"))
    ap.add_argument("--base-topic", default=env("MQTT_BASE_TOPIC", "hewalex"))
    ap.add_argument("--discovery-prefix", default=env("DISCOVERY_PREFIX", "homeassistant"))
    ap.add_argument("--device-id", default=env("DEVICE_ID", "hewalex_pcco"))
    ap.add_argument("--device-name", default=env("DEVICE_NAME", "Pompa ciepla Hewalex"))
    ap.add_argument("--state-file", default=env("STATE_FILE", "/data/hewalex2mqtt_energy.json"))
    ap.add_argument("--energia-start", type=float, default=env("ENERGIA_START_KWH", 0.0, float),
                    help="stan poczatkowy licznika energii w kWh, uzywany tylko gdy nie ma jeszcze pliku licznika")
    ap.add_argument("--allow-write", dest="allow_write", action="store_true",
                    default=env_bool("ALLOW_WRITE", False))
    ap.add_argument("--no-write", dest="allow_write", action="store_false")
    ap.add_argument("--log-level", default=env("LOG_LEVEL", "info"))
    ap.add_argument("--eko-mirror", dest="eko_mirror", action="store_true",
                    default=env_bool("EKO_MIRROR", True),
                    help="przy zapisie komfort zapisz te sama wartosc do eko (CO1 1178, CWU wg --cwu-eko-reg)")
    ap.add_argument("--cwu-eko-reg", type=int, default=env("CWU_EKO_REG", 0, int),
                    help="rejestr CWU eko (0 = nieznany, nie zapisuj; kandydat 1188)")
    ap.add_argument("--co1-lustro-1182", action="store_true", default=env_bool("CO1_LUSTRO_1182", False),
                    help="zapis komfort CO1 takze do rej. 1182")
    ap.add_argument("--skan", dest="skan", action="store_true", default=env_bool("SKAN", False))
    ap.add_argument("--no-skan", dest="skan", action="store_false")
    ap.add_argument("--skan-od", type=int, default=env("SKAN_OD", 0, int))
    ap.add_argument("--skan-do", type=int, default=env("SKAN_DO", 2600, int))
    ap.add_argument("--skan-katalog", default=env("SKAN_KATALOG", "/share/hewalex2mqtt/skan"))
    ap.add_argument("--once", action="store_true", help="jeden odczyt, JSON na stdout, bez MQTT")
    return ap.parse_args(argv)


def parse_ids(s):
    a, b = s.split(";")
    ch, cs = (int(x) for x in a.split(","))
    dh, ds = (int(x) for x in b.split(","))
    return ch, cs, dh, ds


# --------------------------------------------------------------------------- #
# mapa rejestrow -> klucze JSON
# --------------------------------------------------------------------------- #
# te10: int16/10; -50.0 = "Rozw." (brak czujnika), 130.0 = "Zwar." -> None

TEMPS = {
    130: "t1_cwu", 132: "t2_bufor", 134: "t3", 136: "t4", 138: "t5", 140: "t6", 142: "t7",
    144: "t8", 146: "t9", 148: "t10", 150: "t11", 152: "t12_pokoj_co1", 154: "t13",
    156: "t14_zewnetrzna", 158: "t15", 160: "ext",
    300: "ta1_powietrze", 302: "tp1_parowanie", 304: "td1_tloczenie", 306: "ts1_ssanie",
    408: "cwu_zadana", 410: "co1_zasilanie_zadane", 412: "co2_zasilanie_zadane",
    468: "co1_zasilanie_dolne", 470: "co1_zasilanie_gorne",
}
WORDS = {
    194: "mask194", 196: "mask196", 198: "reg198", 208: "relays208",
    316: "ev1_zawor", 320: "u1_napiecie", 436: "enable436", 440: "mode440", 450: "reg450",
}
FL10 = {318: "i1_prad", 326: "hp1_cisnienie", 330: "lp1_cisnienie"}

# nastawy: klucz -> (rejestr, typ, min_raw, max_raw, krok_raw)
WRITABLE = {
    "cwu_komfort":        (1070, "te10", 350, 550, 5),
    "co1_pokojowa_komfort": (1176, "te10", 150, 260, 1),
    "co1_pokojowa_eko":   (1178, "te10", 150, 260, 1),   # 1.0.7: eko CO1 (panel 21.3 = rej. 1178)
    "co1_histereza":      (1184, "fl10", 1, 20, 1),
    "co1_krzywa":         (1192, "word", 1, 9, 1),
    "co1_pokojowa_1182":  (1182, "te10", 150, 260, 1),
    "max_bieg_pv":        (1262, "word", 1, 10, 1),     # 1.2.1: panel Konfiguracja "Max. bieg sprezarki: PV, magazyn ciepla" (test 17.11)   # 1.1.1: test -- zadana nocna?
}
# EKO = KOMFORT (1.0.7, decyzja 11.10): HA steruje nastawami przez caly dzien,
# wiec program czasowy komfort/eko w pompie ma byc bez znaczenia. Przy kazdym
# zapisie komfort zapisujemy te sama wartosc do rejestru eko. CWU eko: numer
# rejestru z opcji `cwu_eko_reg` (0 = wylaczone, dopoki nie potwierdzony na
# panelu; kandydat 1188 = 40.0).
EKO_MIRROR = {"cwu_komfort": ["cwu_eko"], "co1_pokojowa_komfort": ["co1_pokojowa_eko"]}
# pozostale nastawy tylko do odczytu (znaczenie czesciowo nieznane)
CONFIG_RO = {1072: ("te10", "reg1072"), 1074: ("te10", "reg1074"),
             1182: ("te10", "co1_pokojowa_1182"),
             1186: ("te10", "reg1186"), 1188: ("te10", "reg1188"),
             1240: ("te10", "reg1240"), 1242: ("te10", "reg1242")}

# bloki odczytu (start, liczba rejestrow); kazdy <= 226
STATUS_BLOCKS = [(120, 182), (300, 40), (408, 64)]   # 1.2.0: 300..339 (332-338: odszranianie, żądanie CWU, postój)
# 1.0.8: slowa bitowe do rozszyfrowania (wyjscia/maski) -- HEX + lista bitow + log zmian
BITREGS = (194, 196, 198, 208)
# 1.0.9: bity, ktore migaja co kilkanascie s (szum w logu) -- pomijane w logu ZMIANA
BIT_SZUM = {194: 0x0080}


def bits_txt(v):
    """0x0088 -> '0x0088 [3,7]'."""
    on = [i for i in range(16) if v >> i & 1]
    return "0x%04X [%s]" % (v & 0xFFFF, ",".join(str(i) for i in on))
CONFIG_BLOCK = (1070, 194)   # 1.2.1: do 1263 -- rej. 1262 max bieg sprezarki (PV/magazyn)
# P/F-kody jednostki zewnetrznej (instrukcja serwisowa) -- poza mapa, modul moze
# odpowiedziec NACK; wtedy po 5 nieudanych probach czytamy je tylko co 40 cykli.
ALARM_EXT_BLOCK = (2120, 4)

# ---- ALARMY (instrukcja serwisowa PCCO, rozdz. komunikaty) ----
# rejestr -> {bit: "KOD opis"}
ALARM_BITS = {
    414: {0: "G01 brak komunikacji panel-modul", 1: "G02 brak komunikacji modul-panel",
          2: "G03 brak komunikacji z jednostka zewnetrzna", 3: "G04 blad komunikacji"},
    418: {0: "S01 czujnik T1 (CWU)", 1: "S02 czujnik T2 (bufor)", 2: "S03 czujnik T3",
          3: "S04 czujnik T4", 4: "S05 czujnik T5", 5: "S06 czujnik T6", 6: "S07 czujnik T7",
          7: "S08 czujnik T8", 8: "S09 czujnik T9", 9: "S10 czujnik T10", 10: "S11 czujnik T11",
          11: "S12 czujnik T12 (pokojowy)", 12: "S13 czujnik T13", 13: "S14 czujnik T14 (zewnetrzny)"},
    422: {0: "C01", 1: "C02", 3: "S15 brak przeplywu (filtr/zapowietrzenie/cisnienie)"},
    2120: {0: "P01 zasilanie", 1: "P02 fazy sprezarki", 2: "P03 IPM", 3: "P04 korki oleju",
           4: "P05 presostat HP", 5: "P06 wysokie cisnienie", 6: "P07 podgrzewanie oleju",
           7: "P08 temp. tloczenia", 8: "P09 parownik", 9: "P10 napiecie AC",
           10: "P11 T zewn. poza zakresem", 11: "P12 predkosc", 12: "P13 presostat LP"},
    2121: {0: "F01 czujnik Ta", 1: "F02 czujnik Tp", 2: "F03 czujnik Td", 3: "F04 czujnik Ts",
           4: "F05 czujnik HP", 5: "F06 czujnik LP", 6: "F07 blokada (3x P05/P13)"},
}
# kody informacyjne, nie alarmy (pojawiaja sie przy normalnej pracy)
ALARM_INFO = {"P04", "P07", "P12"}


def decode_alarms(words):
    """-> (lista kodow alarmowych, lista informacyjnych)."""
    alarms, info = [], []
    for reg, bits in ALARM_BITS.items():
        w = words.get(reg)
        if w is None:
            continue
        for bit, txt in bits.items():
            if w & (1 << bit):
                (info if txt.split()[0] in ALARM_INFO else alarms).append(txt)
    return alarms, info

MODES = {1: "chlodzenie", 2: "cwu", 3: "grzanie"}


def s16(w):
    return w - 0x10000 if w & 0x8000 else w


def te10(w):
    v = s16(w) / 10.0
    if v <= -50.0 or v >= 130.0:
        return None
    return v


# --------------------------------------------------------------------------- #
# pompa: polaczenie TCP + odczyt/zapis
# --------------------------------------------------------------------------- #

class Pump:
    def __init__(self, host, port, ids):
        self.host, self.port = host, port
        self.ids = parse_ids(ids)
        self.dev = PCCO(*self.ids)
        self.ser = None
        self.lock = threading.Lock()

    def open(self):
        self.close()
        self.ser = serial.serial_for_url(f"socket://{self.host}:{self.port}", timeout=1)
        log.info("polaczono z %s:%d (modul %d/%d)", self.host, self.port, self.ids[2], self.ids[3])

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:  # noqa: BLE001
                pass
            self.ser = None

    def _ensure(self):
        if self.ser is None:
            self.open()

    def read_words(self, start, num, retries=3):
        """Surowe slowa LE z rejestrow start..start+num-1; {} gdy brak/uszkodzona odpowiedz."""
        out = {}

        def grab(obj, h, sh, m):
            if sh["FNC"] != 0x50:
                return
            data = sh["RestMessage"]
            for i in range(0, min(len(data) - 1, sh["RegLen"] - 1), 2):
                out[sh["RegStart"] + i] = data[i] | (data[i + 1] << 8)

        for attempt in range(retries):
            try:
                self._ensure()
                with self.lock:
                    self.dev.readRegisters(self.ser, start, num, onMessage=grab)
            except (serial.SerialException, OSError) as exc:
                log.warning("blad polaczenia przy odczycie %d..%d: %s", start, start + num - 1, exc)
                self.close()
                time.sleep(1)
                continue
            except Exception as exc:  # noqa: BLE001 -- uszkodzona ramka
                log.debug("uszkodzona ramka %d..%d: %s (proba %d)", start, start + num - 1, exc, attempt + 1)
                out.clear()
                time.sleep(0.2)
                continue
            if out:
                return out
            time.sleep(0.2)
        return out

    def write_word(self, reg, val):
        """Zapis jednego slowa; True gdy modul odpowiedzial ack 0x70."""
        acks = []

        def grab(obj, h, sh, m):
            acks.append(sh["FNC"])

        self._ensure()
        with self.lock:
            try:
                self.dev.writeRegister(self.ser, reg, val, onMessage=grab)
            except (serial.SerialException, OSError) as exc:
                log.error("blad polaczenia przy zapisie %d: %s", reg, exc)
                self.close()
                return False
            except Exception as exc:  # noqa: BLE001
                log.warning("niezrozumiala odpowiedz na zapis %d: %s", reg, exc)
        return 0x70 in acks


class Skaner:
    """1.1.0: powolny skan calej pamieci modulu i dziennik zmian (do rozpracowania rejestrow).

    1.1.2: blok, ktory dwa razy z rzedu dostal NACK, jest dzielony na polowy (az do
    MIN_BLOK adresow) -- zeby znalezc czesciowo dostepne zakresy (0-119, > 1356).
    Bloki z NACK pomijane bez marnowania cyklu; obraz.json ma "zakresy" (co czytelne).
    """
    BLOK = 226
    MIN_BLOK = 8
    KONTEKST = (("T1", 130, "t"), ("T2", 132, "t"), ("T12", 152, "t"), ("T14", 156, "t"),
                ("I1", 318, "a"), ("r208", 208, "h"), ("tryb", 440, "d"))

    def __init__(self, katalog, od, do):
        self.kat = katalog
        self.bloki = [(a, min(self.BLOK, do - a)) for a in range(od - od % 2, do, self.BLOK)]
        self.i = 0
        self.przebieg = 0
        self.obraz = {}            # reg -> slowo
        self.nack = {}             # start bloku -> nr przebiegu ostatniej porazki
        self.nack_raz = {}         # (start, num) -> 1 po pierwszym NACK (drugi z rzedu = podzial)
        self.podzialy = 0
        self.licz = {}             # reg -> liczba zmian w oknie
        self.okno = 0
        self.szum = set()
        try:
            os.makedirs(self.kat, exist_ok=True)
            p = os.path.join(self.kat, "szum.json")
            if os.path.exists(p):
                self.szum = set(int(x) for x in json.load(open(p)))
        except Exception:  # noqa: BLE001
            pass

    def _ctx(self, words):
        out = []
        for _n, r, typ in self.KONTEKST:
            w = words.get(r)
            if w is None:
                out.append("")
            elif typ == "t":
                v = te10(w)
                out.append("" if v is None else f"{v:.1f}")
            elif typ == "a":
                out.append(f"{s16(w) / 10.0:.1f}")
            elif typ == "h":
                out.append(f"0x{w:04X}")
            else:
                out.append(str(w))
        return out

    def _dalej(self):
        self.i += 1
        if self.i >= len(self.bloki):
            self.i = 0
            self.przebieg += 1
            self._koniec_przebiegu()

    def krok(self, pump, words):
        if not self.bloki:
            return
        # pomin bloki z niedawnym NACK (bez zuzywania cyklu odczytu)
        for _ in range(len(self.bloki)):
            start, num = self.bloki[self.i]
            ost = self.nack.get(start)
            # ponowienie po 50-69 przebiegach (rozlozone, zeby male bloki nie wracaly naraz)
            if ost is None or self.przebieg - ost >= 50 + (start // 8) % 20:
                break
            self._dalej()
        else:
            return
        got = pump.read_words(start, num, retries=1)
        if not got:
            klucz = (start, num)
            if num > self.MIN_BLOK and self.nack_raz.get(klucz):
                # drugi NACK z rzedu -> podziel na polowy (parzyste), czytaj je od razu
                h = max(2, (num // 2) // 2 * 2)
                self.bloki[self.i:self.i + 1] = [(start, h), (start + h, num - h)]
                self.nack_raz.pop(klucz, None)
                self.podzialy += 1
                log.debug("skan: NACK %d+%d -> dziele na %d+%d i %d+%d",
                          start, num, start, h, start + h, num - h)
                return
            if num > self.MIN_BLOK:
                self.nack_raz[klucz] = 1      # pierwszy NACK: sprobuj jeszcze w nastepnym przebiegu
            else:
                self.nack[start] = self.przebieg
            self._dalej()
            return
        self.nack_raz.pop((start, num), None)
        self.nack.pop(start, None)
        self._dalej()
        teraz = time.strftime("%Y-%m-%d %H:%M:%S")
        wiersze = []
        for r, v in sorted(got.items()):
            stare = self.obraz.get(r)
            self.obraz[r] = v
            if stare is None or stare == v:
                continue
            self.licz[r] = self.licz.get(r, 0) + 1
            if r in self.szum:
                continue
            zm = stare ^ v
            bity = [b for b in range(16) if zm >> b & 1]
            wiersze.append([teraz, r, f"0x{stare:04X}", f"0x{v:04X}", s16(stare), s16(v),
                            ",".join(map(str, bity))] + self._ctx(words))
        if wiersze:
            p = os.path.join(self.kat, f"zmiany-{time.strftime('%Y-%m-%d')}.csv")
            nowy = not os.path.exists(p)
            try:
                with open(p, "a", encoding="utf-8") as fh:
                    if nowy:
                        fh.write("czas;reg;stare_hex;nowe_hex;stare;nowe;bity_zmienione;"
                                 + ";".join(n for n, _r, _t in self.KONTEKST) + "\n")
                    for w in wiersze:
                        fh.write(";".join(str(x) for x in w) + "\n")
            except OSError as exc:
                log.debug("skan: zapis %s: %s", p, exc)

    def _zakresy(self):
        """Ciagle zakresy adresow, ktore kiedykolwiek odpowiedzialy: ["226-1354", ...]."""
        out, a, b = [], None, None
        for r in sorted(self.obraz):
            if a is None:
                a = b = r
            elif r <= b + 2:
                b = r
            else:
                out.append(f"{a}-{b}")
                a = b = r
        if a is not None:
            out.append(f"{a}-{b}")
        return out

    def _koniec_przebiegu(self):
        self.okno += 1
        if self.okno >= 20:
            # rejestr zmieniajacy sie w >= 15 z 20 przebiegow = szum (temperatury, zegar, liczniki)
            nowe = {r for r, n in self.licz.items() if n >= 15} - self.szum
            if nowe:
                self.szum |= nowe
                log.info("skan: wyciszam %d szumiacych rejestrow: %s", len(nowe),
                         ", ".join(map(str, sorted(nowe)[:30])))
            self.licz, self.okno = {}, 0
        try:
            json.dump(sorted(self.szum), open(os.path.join(self.kat, "szum.json"), "w"))
            json.dump({"czas": time.strftime("%Y-%m-%d %H:%M:%S"), "przebieg": self.przebieg,
                       "bloki": len(self.bloki), "podzialy": self.podzialy,
                       "zakresy": self._zakresy(),
                       "nack_bloki": sorted(self.nack), "rejestry": {str(k): v for k, v in sorted(self.obraz.items())}},
                      open(os.path.join(self.kat, "obraz.json"), "w"))
        except OSError:
            pass


def read_status(pump):
    """Zwraca (slowa, liczba_zgubionych_blokow)."""
    words = {}
    lost = 0
    for start, num in STATUS_BLOCKS:
        got = pump.read_words(start, num)
        if got:
            words.update(got)
        else:
            lost += 1
    return words, lost


def read_config(pump):
    return pump.read_words(*CONFIG_BLOCK)


def flatten(words, cfg_words, errors):
    """Slowa -> plaski JSON stanu."""
    flat = {}
    for reg, key in TEMPS.items():
        if reg in words:
            flat[key] = te10(words[reg])
    for reg, key in WORDS.items():
        if reg in words:
            flat[key] = words[reg]
    for reg, key in FL10.items():
        if reg in words:
            flat[key] = s16(words[reg]) / 10.0

    if 436 in words:
        flat["co1_wlaczony"] = bool(words[436] & 0x100)
    if 440 in words:
        flat["tryb"] = MODES.get(words[440], f"nieznany({words[440]})")
    if 318 in words and 320 in words:
        i1 = s16(words[318]) / 10.0
        flat["sprezarka_pracuje"] = i1 > 0.5
        flat["moc_szacowana"] = round(i1 * words[320], 0)
    if 208 in words:
        # 1.0.9 (test 15.10 19:53, zadana CO1 23): bit 5 = pompa obiegowa CO1
        # (pompy podłogówki; od razu spada T2), bit 6 pulsuje przy pracy CO1,
        # bit 3 = grzanie CWU (zawór), bity 0+2 = sprężarka/pompa ładująca.
        flat["pompa_co1_pracuje"] = bool(words[208] & 0x20)
        flat["wyj208_b3"] = bool(words[208] & 0x08)
        flat["wyj208_b6"] = bool(words[208] & 0x40)
        flat["wyj208_b0"] = bool(words[208] & 0x01)
        # 1.2.0 (analiza skanu 16.10-01.11): bit 10 = odszranianie (27.10 02:36, razem z 434=1, 332=1,
        # wentylator 334=4), bity 11+12 = antylegionella (pn ~05:00, ~90 min), bit 7 = nieustalony.
        flat["odszranianie"] = bool(words[208] & 0x400) or words.get(434) == 1 or words.get(332) == 1
        flat["antylegionella"] = bool(words[208] & 0x1800)
        flat["wyj208_b7"] = bool(words[208] & 0x80)
    if 200 in words:
        flat["bieg_sprezarki"] = words[200]      # 1.2.0: 0-10, I1 rośnie z biegiem (1 ~ 4 A, 10 ~ 15 A)
    if 336 in words:
        flat["cwu_zadanie"] = bool(words[336] & 0x800)   # 1.2.0: bit 11 = żądanie grzania CWU
    if 334 in words:
        flat["wentylator_334"] = words[334]      # 0 / 64 / 80 praca, ~4 odszranianie
    for reg in BITREGS:
        if reg in words:
            flat[f"wyjscia_{reg}"] = bits_txt(words[reg])
    dt = PCCO(1, 1, 4, 2).parse_datetime(words)
    if dt:
        flat["zegar_pompy"] = dt[:16]  # bez sekund: encja zmienia sie co minute, nie co odczyt
        diff = clock_diff(dt)
        if diff is not None:
            flat["zegar_roznica_s"] = int(round(diff))
            flat["zegar_rozjechany"] = abs(diff) > 300
        if 122 in words:
            flat["zegar_dzien_tyg_raw"] = words[122] >> 8

    alarms, info = decode_alarms(words)
    flat["alarmy"] = "; ".join(alarms) if alarms else "brak"
    flat["alarmy_lista"] = alarms
    flat["alarmy_info"] = "; ".join(info) if info else "brak"
    flat["alarmy_liczba"] = len(alarms)
    flat["alarm_aktywny"] = bool(alarms)
    for reg in (414, 418, 422, 2120, 2121):
        if reg in words:
            flat[f"reg{reg}"] = words[reg]

    for key, (reg, typ, *_rest) in WRITABLE.items():
        if reg in cfg_words:
            flat[key] = decode(typ, cfg_words[reg])
    for reg, (typ, key) in CONFIG_RO.items():
        if reg in cfg_words:
            flat[key] = decode(typ, cfg_words[reg])

    flat["czujniki_odczytane"] = sum(1 for r in TEMPS if r in words)
    flat["bledy_odczytu"] = errors
    flat["ostatni_odczyt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return flat


def decode(typ, w):
    if typ == "te10":
        return s16(w) / 10.0
    if typ == "fl10":
        return s16(w) / 10.0
    return w


def encode(typ, value):
    if typ in ("te10", "fl10"):
        return int(round(float(value) * 10))
    return int(round(float(value)))


# --------------------------------------------------------------------------- #
# zegar sterownika
# --------------------------------------------------------------------------- #

def clock_diff(dt_str):
    """Sekundy: zegar pompy - zegar lokalny (TZ z run.sh). None gdy data bezsensowna."""
    import datetime as _dt
    try:
        pump = _dt.datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return (pump - _dt.datetime.now()).total_seconds()


# --------------------------------------------------------------------------- #
# licznik energii (szacunek z U1*I1)
# --------------------------------------------------------------------------- #

class EnergyMeter:
    def __init__(self, path, start_kwh=0.0):
        self.path = path
        self.kwh = 0.0
        self.last_ts = None
        self.last_w = None
        # 1.2.3: stan poczatkowy (np. po przejsciu z innej instalacji) tylko przy braku pliku;
        # uszkodzony plik nie jest nadpisywany wartoscia startowa
        if start_kwh and start_kwh > 0 and not os.path.exists(path):
            self.kwh = float(start_kwh)
            log.info("nowy licznik energii: start od %.3f kWh", self.kwh)
            self.save()
        else:
            self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            self.kwh = float(d.get("kwh", 0.0))
            log.info("wczytano licznik energii: %.3f kWh", self.kwh)
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"kwh": self.kwh, "saved": time.time()}, f)
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("nie moge zapisac licznika: %s", exc)

    def update(self, ts, watts):
        if watts is None:
            return self.kwh
        if self.last_ts is not None and self.last_w is not None:
            dt = ts - self.last_ts
            if 0 < dt < 600:
                self.kwh += (self.last_w + watts) / 2.0 * dt / 3600.0 / 1000.0
        self.last_ts, self.last_w = ts, watts
        return self.kwh


# --------------------------------------------------------------------------- #
# definicje encji
# --------------------------------------------------------------------------- #
TEMP = ("temperature", "°C", "measurement")
SENSORS = [
    # klucz, nazwa, device_class, jednostka, state_class, ikona, kategoria
    ("t1_cwu",             "T1 Zasobnik CWU",            *TEMP, None, None),
    ("t2_bufor",           "T2 Bufor CO",                *TEMP, None, None),
    ("t3",                 "T3",                         *TEMP, None, "diagnostic"),
    ("t4",                 "T4",                         *TEMP, None, "diagnostic"),
    ("t5",                 "T5",                         *TEMP, None, "diagnostic"),
    ("t6",                 "T6",                         *TEMP, None, "diagnostic"),
    ("t7",                 "T7",                         *TEMP, None, "diagnostic"),
    ("t8",                 "T8",                         *TEMP, None, "diagnostic"),
    ("t9",                 "T9",                         *TEMP, None, "diagnostic"),
    ("t10",                "T10",                        *TEMP, None, "diagnostic"),
    ("t11",                "T11",                        *TEMP, None, "diagnostic"),
    ("t12_pokoj_co1",      "T12 Temperatura pokojowa",   *TEMP, None, None),
    ("t13",                "T13",                        *TEMP, None, "diagnostic"),
    ("t14_zewnetrzna",     "T14 Temperatura zewnętrzna", *TEMP, None, None),
    ("t15",                "T15",                        *TEMP, None, "diagnostic"),
    ("ext",                "EXT",                        *TEMP, None, "diagnostic"),
    ("ta1_powietrze",      "Ta1 Powietrze przy jednostce", *TEMP, None, None),
    ("tp1_parowanie",      "Tp1 Parowanie",              *TEMP, None, "diagnostic"),
    ("td1_tloczenie",      "Td1 Tłoczenie",              *TEMP, None, "diagnostic"),
    ("ts1_ssanie",         "Ts1 Ssanie",                 *TEMP, None, "diagnostic"),
    ("ev1_zawor",          "EV1 Zawór rozprężny",        None, "kroki", "measurement", "mdi:valve", "diagnostic"),
    ("i1_prad",            "I1 Prąd sprężarki",          "current", "A", "measurement", None, None),
    ("bieg_sprezarki",     "Bieg sprężarki (0-10)",      None, None, "measurement", "mdi:speedometer", None),
    ("wentylator_334",     "Wentylator (rej. 334)",      None, None, "measurement", "mdi:fan", "diagnostic"),
    ("u1_napiecie",        "U1 Napięcie",                "voltage", "V", "measurement", None, "diagnostic"),
    ("hp1_cisnienie",      "HP1 Ciśnienie wysokie",      "pressure", "bar", "measurement", None, "diagnostic"),
    ("lp1_cisnienie",      "LP1 Ciśnienie niskie",       "pressure", "bar", "measurement", None, "diagnostic"),
    ("moc_szacowana",      "Moc sprężarki (szacunek U·I)", "power", "W", "measurement", "mdi:heat-pump", None),
    ("energia_szacowana",  "Energia sprężarki (szacunek)", "energy", "kWh", "total_increasing", "mdi:heat-pump", None),
    ("cwu_zadana",         "CWU zadana (aktualna)",      *TEMP, "mdi:water-boiler", None),
    ("co1_zasilanie_zadane", "CO1 zasilanie zadane (z krzywej)", *TEMP, "mdi:radiator", None),
    ("co1_zasilanie_dolne", "CO1 zasilanie dolny próg", *TEMP, None, "diagnostic"),
    ("tryb",               "Tryb pracy",                 None, None, None, "mdi:state-machine", None),
    ("zegar_pompy",        "Zegar sterownika",           None, None, None, "mdi:clock-outline", "diagnostic"),
    ("zegar_roznica_s",    "Zegar sterownika -- różnica", "duration", "s", "measurement", "mdi:clock-alert-outline", "diagnostic"),
    ("zegar_dzien_tyg_raw", "Zegar -- dzień tyg. (rej. 122)", None, None, None, None, "diagnostic"),
    ("alarmy",             "Alarmy",                     None, None, None, "mdi:alert", None),
    ("alarmy_liczba",      "Liczba alarmów",             None, None, "measurement", "mdi:alert-circle", None),
    ("alarmy_info",        "Komunikaty informacyjne",    None, None, None, "mdi:information-outline", "diagnostic"),
    ("reg414",             "Rejestr 414 (G-kody)",       None, None, None, None, "diagnostic"),
    ("reg418",             "Rejestr 418 (S-kody)",       None, None, None, None, "diagnostic"),
    ("reg422",             "Rejestr 422 (S15/C)",        None, None, None, None, "diagnostic"),
    ("reg2120",            "Rejestr 2120 (P-kody)",      None, None, None, None, "diagnostic"),
    ("reg2121",            "Rejestr 2121 (F-kody)",      None, None, None, None, "diagnostic"),
    ("czujniki_odczytane", "Czujniki odczytane",         None, None, None, "mdi:counter", "diagnostic"),
    ("bledy_odczytu",      "Błędy odczytu",              None, None, "total_increasing", "mdi:alert-circle-outline", "diagnostic"),
    ("mode440",            "Rejestr 440 (tryb)",         None, None, None, None, "diagnostic"),
    ("enable436",          "Rejestr 436",                None, None, None, None, "diagnostic"),
    ("relays208",          "Rejestr 208 (przekaźniki)",  None, None, None, None, "diagnostic"),
    ("mask194",            "Rejestr 194 (maska)",        None, None, None, None, "diagnostic"),
    ("wyjscia_208",        "Wyjścia rej. 208 (bity)",    None, None, None, "mdi:electric-switch", "diagnostic"),
    ("wyjscia_194",        "Maska rej. 194 (bity)",      None, None, None, "mdi:numeric", "diagnostic"),
    ("wyjscia_196",        "Maska rej. 196 (bity)",      None, None, None, "mdi:numeric", "diagnostic"),
    ("wyjscia_198",        "Rejestr 198 (bity)",         None, None, None, "mdi:numeric", "diagnostic"),
    ("reg1072",            "Rejestr 1072 (CWU eko?)",    *TEMP, None, "diagnostic"),
    ("reg1074",            "Rejestr 1074",               *TEMP, None, "diagnostic"),
    ("co1_pokojowa_1182",  "CO1 pokojowa 1182",          *TEMP, None, "diagnostic"),
    ("reg1186",            "Rejestr 1186",               *TEMP, None, "diagnostic"),
    ("reg1188",            "Rejestr 1188 (CWU eko?)",    *TEMP, None, "diagnostic"),
    ("reg1242",            "Rejestr 1242 (max zasilania?)", *TEMP, None, "diagnostic"),
]
BINARY = [
    ("sprezarka_pracuje", "Sprężarka pracuje", "running", None),
    ("pompa_co1_pracuje", "Pompa obiegowa CO1", "running", None),
    ("wyj208_b3",         "Grzanie CWU (rej. 208 bit 3)", "running", "mdi:water-boiler"),
    ("wyj208_b0",         "Pompa ładująca / sprężarka (rej. 208 bit 0)", "running", "mdi:pump"),
    ("wyj208_b6",         "Rej. 208 bit 6 (pulsuje przy CO1)", "running", "mdi:pump"),
    ("co1_wlaczony",      "Obieg CO1 włączony", None, "mdi:radiator"),
    ("odszranianie",      "Odszranianie", "running", "mdi:snowflake-melt"),
    ("antylegionella",    "Antylegionella aktywna", "running", "mdi:bacteria-outline"),
    ("cwu_zadanie",       "Żądanie grzania CWU", "running", "mdi:water-boiler-alert"),
    ("wyj208_b7",         "Rej. 208 bit 7 (nieustalony)", "running", "mdi:help-circle-outline"),
    ("alarm_aktywny",     "Alarm pompy",        "problem", None),
    ("zegar_rozjechany",  "Zegar rozjechany (> 5 min)", "problem", "mdi:clock-alert"),
]
NUMBERS = [
    # klucz, nazwa, min, max, krok, jednostka, ikona
    ("cwu_komfort",          "CWU komfort",                 35.0, 55.0, 0.5, "°C", "mdi:water-boiler"),
    ("co1_pokojowa_komfort", "CO1 temperatura pokojowa komfort", 15.0, 26.0, 0.1, "°C", "mdi:home-thermometer"),
    ("co1_pokojowa_eko",     "CO1 temperatura pokojowa eko", 15.0, 26.0, 0.1, "°C", "mdi:home-thermometer-outline"),
    ("co1_histereza",        "CO1 histereza pokojowa",      0.1, 2.0, 0.1, "°C", "mdi:delta"),
    ("co1_krzywa",           "CO1 numer krzywej grzewczej", 1, 9, 1, None, "mdi:chart-bell-curve-cumulative"),
    ("max_bieg_pv",          "Max. bieg sprężarki (PV, magazyn ciepła)", 1, 10, 1, None, "mdi:speedometer"),
]


# --------------------------------------------------------------------------- #
# MQTT
# --------------------------------------------------------------------------- #

class Bridge:
    def __init__(self, args, commands):
        self.a = args
        self.commands = commands
        self.state_topic = f"{args.base_topic}/state"
        self.avail_topic = f"{args.base_topic}/availability"
        self.set_prefix = f"{args.base_topic}/set/"
        self.ha_status_topic = f"{args.discovery_prefix}/status"
        self.device_info = {
            "identifiers": [args.device_id],
            "name": args.device_name,
            "manufacturer": "Hewalex",
            "model": "PCCO (PG-426 / MG-426)",
        }
        self.connected = threading.Event()
        self.stop = threading.Event()
        self.client = self._make_client()

    def _make_client(self):
        cid = f"hewalex2mqtt-{socket.gethostname()}"
        if hasattr(mqtt, "CallbackAPIVersion"):
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid, clean_session=True)
        else:
            client = mqtt.Client(client_id=cid, clean_session=True)
        if self.a.mqtt_user:
            client.username_pw_set(self.a.mqtt_user, self.a.mqtt_password or None)
        client.will_set(self.avail_topic, "offline", qos=1, retain=True)
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        return client

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        ok = (reason_code == 0) if isinstance(reason_code, int) else not reason_code.is_failure
        if not ok:
            log.error("broker odrzucil polaczenie: %s", reason_code)
            return
        log.info("polaczono z brokerem %s:%d", self.a.mqtt_host, self.a.mqtt_port)
        client.subscribe(self.ha_status_topic)
        client.subscribe(self.set_prefix + "#")
        self.publish_discovery()
        client.publish(self.avail_topic, "online", qos=1, retain=True)
        self.connected.set()

    def _on_disconnect(self, client, userdata, *rest):
        self.connected.clear()
        log.warning("rozlaczono z brokerem -- paho ponawia w tle")

    def _on_message(self, client, userdata, msg):
        payload = msg.payload.decode(errors="ignore").strip()
        if msg.topic == self.ha_status_topic:
            if payload == "online":
                log.info("Home Assistant wystartowal -- ponawiam discovery")
                self.publish_discovery()
                client.publish(self.avail_topic, "online", qos=1, retain=True)
            return
        if msg.topic.startswith(self.set_prefix):
            key = msg.topic[len(self.set_prefix):]
            if key == "cwu_mode" or key == "co1_mode":
                # water_heater/climate wysylaja tryb; nie sterujemy nim -- ignorujemy
                log.info("zignorowano zmiane trybu %s=%s (tryb ustawia sie na panelu)", key, payload)
                return
            if key not in WRITABLE:
                log.warning("nieznana nastawa %r", key)
                return
            self.commands.put((key, payload))

    def connect(self):
        while not self.stop.is_set():
            try:
                self.client.connect(self.a.mqtt_host, self.a.mqtt_port, keepalive=60)
                self.client.loop_start()
                return
            except (OSError, ValueError) as exc:
                log.error("nie moge polaczyc sie z brokerem %s:%d (%s) -- ponawiam za 10 s",
                          self.a.mqtt_host, self.a.mqtt_port, exc)
                self.stop.wait(10)

    def _base(self, key, name):
        return {
            "name": name,
            "unique_id": f"{self.a.device_id}_{key}",
            "object_id": f"{self.a.device_id}_{key}",
            "availability_topic": self.avail_topic,
            "device": self.device_info,
            "origin": {"name": "hewalex2mqtt", "sw_version": VERSION},
        }

    def _pub(self, component, key, cfg):
        topic = f"{self.a.discovery_prefix}/{component}/{self.a.device_id}/{key}/config"
        self.client.publish(topic, json.dumps(cfg, ensure_ascii=False), qos=1, retain=True)

    def publish_discovery(self):
        n = 0
        # null w JSON -> "None" -> HA ustawia unknown bez bledu; brak klucza (np. nastawy
        # przed pierwszym odczytem bloku konfiguracji) -> poprzedni stan, o ile jest.
        tmpl = ("{%% if value_json.%s is defined %%}{{ value_json.%s }}"
                "{%% elif this.state not in ['unknown', 'unavailable'] %%}{{ this.state }}"
                "{%% else %%}None{%% endif %%}")
        for key, name, dev_class, unit, state_class, icon, category in SENSORS:
            cfg = self._base(key, name)
            cfg["state_topic"] = self.state_topic
            cfg["value_template"] = tmpl % (key, key)
            if dev_class:
                cfg["device_class"] = dev_class
            if unit:
                cfg["unit_of_measurement"] = unit
            if state_class:
                cfg["state_class"] = state_class
            if icon:
                cfg["icon"] = icon
            if category:
                cfg["entity_category"] = category
            if unit == "kWh":
                cfg["suggested_display_precision"] = 2
            elif unit == "°C":
                cfg["suggested_display_precision"] = 1
            if key == "alarmy":
                cfg["json_attributes_topic"] = self.state_topic
                cfg["json_attributes_template"] = (
                    "{{ {'lista': value_json.alarmy_lista | default([]), "
                    "'info': value_json.alarmy_info | default('')} | tojson }}")
            self._pub("sensor", key, cfg)
            n += 1
        for key, name, dev_class, icon in BINARY:
            cfg = self._base(key, name)
            cfg["state_topic"] = self.state_topic
            cfg["value_template"] = (
                "{%% if value_json.%s is defined %%}{{ 'ON' if value_json.%s else 'OFF' }}"
                "{%% elif this.state in ['on', 'off'] %%}{{ this.state | upper }}"
                "{%% else %%}OFF{%% endif %%}" % (key, key))
            if dev_class:
                cfg["device_class"] = dev_class
            if icon:
                cfg["icon"] = icon
            self._pub("binary_sensor", key, cfg)
            n += 1
        # 1.0.9: usunięte encje (pusty retained config = HA kasuje encję)
        for key in ("wyj208_b7",):
            self.client.publish(f"{self.a.discovery_prefix}/binary_sensor/{self.a.device_id}/{key}/config", "", qos=1, retain=True)
        for key, name, lo, hi, step, unit, icon in NUMBERS:
            cfg = self._base(key, name)
            cfg.update({
                "state_topic": self.state_topic,
                "value_template": tmpl % (key, key),
                "command_topic": self.set_prefix + key,
                "min": lo, "max": hi, "step": step, "mode": "box",
                "icon": icon,
            })
            if unit:
                cfg["unit_of_measurement"] = unit
                cfg["device_class"] = "temperature"
            if not self.a.allow_write:
                cfg.pop("command_topic")
                cfg["entity_category"] = "diagnostic"
            self._pub("number", key, cfg)
            n += 1

        # Szablony dla climate/water_heater: zapasem jest ATRYBUT (this.attributes),
        # nie this.state (= tryb).
        def attr_tmpl(key, attr):
            return ("{%% if value_json.%s is defined %%}{{ value_json.%s }}"
                    "{%% elif this.attributes.%s is defined and this.attributes.%s is not none %%}"
                    "{{ this.attributes.%s }}{%% else %%}None{%% endif %%}"
                    % (key, key, attr, attr, attr))

        # climate CO1: zadana pokojowa (1176) + aktualna T12; tryb tylko do odczytu
        cfg = self._base("co1", "Ogrzewanie CO1")
        cfg.update({
            "modes": ["heat", "off"],
            "mode_state_topic": self.state_topic,
            "mode_state_template": "{{ 'heat' if value_json.co1_wlaczony | default(true) else 'off' }}",
            "mode_command_topic": self.set_prefix + "co1_mode",
            "current_temperature_topic": self.state_topic,
            "current_temperature_template": attr_tmpl("t12_pokoj_co1", "current_temperature"),
            "temperature_state_topic": self.state_topic,
            "temperature_state_template": attr_tmpl("co1_pokojowa_komfort", "temperature"),
            "temperature_command_topic": self.set_prefix + "co1_pokojowa_komfort",
            "min_temp": 15, "max_temp": 26, "temp_step": 0.1,
            "temperature_unit": "C", "precision": 0.1,
            "icon": "mdi:radiator",
        })
        if not self.a.allow_write:
            cfg.pop("temperature_command_topic")
        self._pub("climate", "co1", cfg)

        # water_heater CWU: zadana komfort (1070) + aktualna T1
        cfg = self._base("cwu", "Ciepła woda CWU")
        cfg.update({
            "modes": ["eco", "performance", "off"],
            "mode_state_topic": self.state_topic,
            "mode_state_template": "{{ 'performance' if value_json.tryb is defined else 'off' }}",
            "mode_command_topic": self.set_prefix + "cwu_mode",
            "current_temperature_topic": self.state_topic,
            "current_temperature_template": attr_tmpl("t1_cwu", "current_temperature"),
            "temperature_state_topic": self.state_topic,
            "temperature_state_template": attr_tmpl("cwu_komfort", "temperature"),
            "temperature_command_topic": self.set_prefix + "cwu_komfort",
            "min_temp": 35, "max_temp": 55,
            "temperature_unit": "C", "precision": 0.5,
        })
        if not self.a.allow_write:
            cfg.pop("temperature_command_topic")
        self._pub("water_heater", "cwu", cfg)
        log.info("opublikowano discovery dla %d encji (+ climate CO1, water_heater CWU)", n)

    def publish_state(self, flat):
        self.client.publish(self.state_topic, json.dumps(flat, ensure_ascii=False), qos=0, retain=False)

    def publish_availability(self, online):
        self.client.publish(self.avail_topic, "online" if online else "offline", qos=1, retain=True)

    def close(self):
        self.stop.set()
        try:
            self.client.publish(self.avail_topic, "offline", qos=1, retain=True).wait_for_publish(2)
            self.client.disconnect()
            self.client.loop_stop()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# petla glowna
# --------------------------------------------------------------------------- #

def apply_command(pump, key, payload, cfg_words, mirror=False):
    if key not in WRITABLE:
        log.warning("zapis %s: brak rejestru (CWU eko niepotwierdzone -- opcja cwu_eko_reg)", key)
        return
    reg, typ, lo, hi, _step = WRITABLE[key]
    try:
        raw = encode(typ, payload)
    except ValueError:
        log.warning("zapis %s: niepoprawna wartosc %r", key, payload)
        return
    if not lo <= raw <= hi:
        log.warning("zapis %s: %s poza zakresem (%s..%s) -- odrzucam",
                    key, payload, decode(typ, lo), decode(typ, hi))
        return
    ok = pump.write_word(reg, raw)
    time.sleep(0.5)
    back = pump.read_words(reg, 2)
    if reg in back:
        cfg_words[reg] = back[reg]
    got = back.get(reg)
    if ok and got == raw:
        log.info("zapis %s (reg %d) = %s -> OK (ack 0x70, odczyt zgodny)", key, reg, decode(typ, raw))
    elif got == raw:
        log.info("zapis %s (reg %d) = %s -> brak ack, ale odczyt zgodny", key, reg, decode(typ, raw))
    else:
        log.error("zapis %s (reg %d) = %s NIE PRZYJETY (ack=%s, odczyt=%s)",
                  key, reg, decode(typ, raw), ok, decode(typ, got) if got is not None else None)
    # EKO = KOMFORT: ta sama wartosc do rejestru eko (jedna nastawa, dwa rejestry)
    if mirror and key in EKO_MIRROR:
        for eko in EKO_MIRROR[key]:
            if eko in WRITABLE:
                log.info("eko = komfort: powtarzam zapis jako %s", eko)
                apply_command(pump, eko, payload, cfg_words, mirror=False)
            else:
                log.info("eko = komfort: rejestr %s nieznany (cwu_eko_reg=0) -- pomijam", eko)


def run(args):
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(message)s")
    log.info("hewalex2mqtt %s start: pompa %s:%d, interwal %.0f s, zapis %s",
             VERSION, args.host, args.port, args.interval, "wlaczony" if args.allow_write else "WYLACZONY")

    if args.cwu_eko_reg > 0:
        WRITABLE["cwu_eko"] = (args.cwu_eko_reg, "te10", 350, 550, 5)
        log.info("CWU eko: rejestr %d (zapis razem z komfort)", args.cwu_eko_reg)
    if args.co1_lustro_1182:
        EKO_MIRROR["co1_pokojowa_komfort"].append("co1_pokojowa_1182")
    log.info("eko = komfort: %s%s", "TAK" if args.eko_mirror else "nie",
             " (+ rej. 1182)" if args.co1_lustro_1182 else "")
    commands = queue.Queue()
    bridge = Bridge(args, commands)
    pump = Pump(args.host, args.port, args.ids)
    meter = EnergyMeter(args.state_file, args.energia_start)
    stop = bridge.stop

    def on_signal(signum, frame):
        log.info("sygnal %d -- koncze", signum)
        stop.set()
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    bridge.connect()
    errors = 0
    cycle = 0
    cfg_words = {}
    last_words, last_words_ts = {}, 0.0
    last_bits = {}   # 1.0.8: poprzednie wartosci 194/196/198/208
    last_save = time.time()
    offline_since = None
    ext_fail, ext_words = 0, {}
    skaner = Skaner(args.skan_katalog, args.skan_od, args.skan_do) if args.skan else None
    if skaner:
        log.info("skan rejestrow %d..%d: %d blokow, pelny przebieg co ~%.0f min -> %s",
                 args.skan_od, args.skan_do, len(skaner.bloki), len(skaner.bloki) * args.interval / 60,
                 args.skan_katalog)

    while not stop.is_set():
        t0 = time.time()
        # zapisy maja pierwszenstwo
        while not commands.empty():
            key, payload = commands.get()
            if not args.allow_write:
                log.warning("zapis %s odrzucony: allow_write=false", key)
                continue
            apply_command(pump, key, payload, cfg_words, mirror=args.eko_mirror)

        fresh, lost = read_status(pump)
        # P/F-kody (2120/2121): poza mapa; po 5 porazkach tylko co 40 cykli
        if ext_fail < 5 or cycle % 40 == 0:
            got = pump.read_words(*ALARM_EXT_BLOCK, retries=1)
            if got:
                if ext_fail >= 5:
                    log.info("rejestry 2120/2121 jednak odpowiadaja")
                ext_fail, ext_words = 0, got
            else:
                ext_fail += 1
                if ext_fail == 5:
                    log.info("rejestry 2120/2121 (P/F-kody) nie odpowiadaja -- modul ich nie udostepnia; "
                             "sprawdzam co 40 cykli")
        if ext_words:
            fresh.update(ext_words)
        if cycle % max(1, args.config_every) == 0 or not cfg_words:
            cw = read_config(pump)
            if cw:
                cfg_words = cw
        if skaner and fresh:
            try:
                skaner.krok(pump, fresh)
            except Exception as exc:  # noqa: BLE001
                log.debug("skan: %s", exc)
        cycle += 1

        # Pojedynczy zgubiony blok (zdarza sie co kilka minut na RS485) nie
        # uniewaznia odczytu: brakujace rejestry bierzemy z poprzedniego cyklu,
        # o ile nie jest starszy niz 3 interwaly. Dopiero brak WSZYSTKICH blokow
        # to "brak odpowiedzi".
        if fresh and lost:
            log.debug("zgubiono %d z %d blokow -- uzupelniam poprzednim odczytem", lost, len(STATUS_BLOCKS))
            errors += 1
        if fresh:
            if lost and last_words and t0 - last_words_ts < 3 * args.interval:
                words = dict(last_words)
                words.update(fresh)
            else:
                words = fresh
            if not lost:
                last_words, last_words_ts = fresh, t0
        else:
            words = {}

        if words and 130 in words:
            flat = flatten(words, cfg_words, errors)
            flat["energia_szacowana"] = round(meter.update(t0, flat.get("moc_szacowana")), 4)
            if offline_since:
                log.info("pompa znow odpowiada")
                offline_since = None
            if flat.get("alarm_aktywny") and not getattr(run, "_alarm_logged", False):
                log.warning("ALARM pompy: %s", flat["alarmy"])
                run._alarm_logged = True
            elif not flat.get("alarm_aktywny"):
                run._alarm_logged = False
            # 1.0.8: log zmian slow bitowych z kontekstem (do rozszyfrowania wyjsc)
            for reg in BITREGS:
                if reg in fresh:
                    v = fresh[reg]
                    old = last_bits.get(reg)
                    szum = BIT_SZUM.get(reg, 0)
                    if old is not None and (old & ~szum) != (v & ~szum):
                        log.info("ZMIANA rej.%d: %s -> %s (wl. %s, wyl. %s) | T1 %s T2 %s T12 %s I1 %s A EV1 %s CWU zad %s CO1 zas %s tryb %s",
                                 reg, bits_txt(old), bits_txt(v),
                                 [i for i in range(16) if (v & ~old) >> i & 1],
                                 [i for i in range(16) if (old & ~v) >> i & 1],
                                 flat.get("t1_cwu"), flat.get("t2_bufor"), flat.get("t12_pokoj_co1"),
                                 flat.get("i1_prad"), flat.get("ev1_zawor"), flat.get("cwu_zadana"),
                                 flat.get("co1_zasilanie_zadane"), flat.get("tryb"))
                    last_bits[reg] = v
            bridge.publish_state(flat)
            bridge.publish_availability(True)
            log.debug("stan: %s", json.dumps(flat, ensure_ascii=False))
        else:
            errors += 1
            if offline_since is None:
                offline_since = t0
                log.warning("brak odpowiedzi z pompy")
            elif t0 - offline_since > 60:
                bridge.publish_availability(False)

        if time.time() - last_save > 300:
            meter.save()
            last_save = time.time()

        stop.wait(max(1.0, args.interval - (time.time() - t0)))

    meter.save()
    pump.close()
    bridge.close()


def once(args):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    pump = Pump(args.host, args.port, args.ids)
    words, lost = read_status(pump)
    cfg = read_config(pump)
    flat = flatten(words, cfg, lost)
    print(json.dumps(flat, ensure_ascii=False, indent=2))
    pump.close()


def main(argv=None):
    args = parse_args(argv)
    if args.once:
        once(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
