# Hewalex PCCO to MQTT

Dodatek Home Assistant: pompa ciepła **Hewalex PCCO** (sterownik PG-426 + moduł MG-426)
podłączona przez konwerter **USR-DR164** (RS485 ↔ WiFi, TCP 8899, tryb przezroczysty,
38400 8N1) do portu "modemowego" modułu (tam, gdzie był GECO EKO-LAN).

## 1.0.9 — pompa CO1 = bit 5 (15.10.2026)
Test 15.10 19:53 (zadana CO1 23 °C): od razu bit 5 rej. 208 i spadek T2 = pompy podłogówki.
Bit 3 = grzanie CWU, bity 0+2 = sprężarka/pompa ładująca, bit 6 pulsuje przy CO1.
`Pompa obiegowa CO1` liczy teraz bit 5 (wcześniej 0x88 = de facto grzanie CWU).
Log ZMIANA bez bitu 7 rej. 194 (szum).

## 1.0.8 — rozszyfrowanie wyjść (15.10.2026)
- `binary_sensor.pompa_ciepla_hewalex_pompa_obiegowa_co1` bez zmian (bity 0x08 lub 0x80 rej. 208)
  — to wyjście sterownika, pod które są wpięte pompy podłogówki (parter + piętro).
- Nowe (diagnostyczne): `binary_sensor…wyjscie_208_bit_3_0x08`, `…wyjscie_208_bit_7_0x80`,
  `sensor…wyjscia_rej_208_bity` (np. `0x0088 [3,7]`), `…maska_rej_194_bity`, `…maska_rej_196_bity`,
  `…rejestr_198_bity`.
- Log dodatku: każda zmiana 194/196/198/208 → linia `ZMIANA rej.208: … (wł. [3], wył. [])`
  z T1/T2/T12/I1/EV1/zadanymi. Po kilku dniach (CWU, CO, odszranianie, dezynfekcja) wiadomo,
  który bit jest czym.

## 1.0.7 — eko = komfort (11.10.2026)
HA steruje nastawami przez całą dobę, więc rozróżnienie komfort/eko w pompie
ma być bez znaczenia. Przy każdym zapisie `cwu_komfort` / `co1_pokojowa_komfort`
dodatek zapisuje tę samą wartość do rejestru eko (opcja `eko_rowne_komfort`,
domyślnie włączona): CO1 eko = rej. 1178 (potwierdzone: panel 21,3 = 1178).
**CWU eko: rejestr niepotwierdzony** — opcja `cwu_eko_reg` (0 = nie zapisuj).
Jak potwierdzić: na panelu Obieg CWU → „Temp. wody użytkowej eko” odczytaj wartość
i porównaj z sensorami diagnostycznymi „Rejestr 1072 (CWU eko?)” i „Rejestr 1188
(CWU eko?)”; zmień na panelu o 1 °C i zobacz, który sensor się zmienił → wpisz
jego numer w `cwu_eko_reg` i zrestartuj dodatek. Dodatkowo nowa encja
`number.pompa_ciepla_hewalex_co1_temperatura_pokojowa_eko`.
Niezależnie od tego, na panelu można ustawić programy czasowe na komfort całą dobę.

## Co daje

- sensory: T1–T15, EXT, obieg chłodniczy (Ta1, Tp1, Td1, Ts1, EV1, I1, U1, HP1, LP1),
  zadana CWU, zadane zasilanie CO1 z krzywej, tryb pracy, szacowana moc sprężarki (U·I)
  i scałkowana energia (kWh, `total_increasing` — nadaje się do panelu Energia jako
  "poszczególne urządzenie"; to **szacunek mocy pozornej**, nie licznik),
- binary: sprężarka pracuje, pompa obiegowa CO1, obieg CO1 włączony,
- `number`: CWU komfort (35–55 °C), CO1 temperatura pokojowa komfort (15–26 °C),
  CO1 histereza (0.1–2.0 °C), CO1 numer krzywej (1–9),
- `climate` **Ogrzewanie CO1** (zadana pokojowa + T12) i `water_heater` **Ciepła woda CWU**
  (zadana komfort + T1). Tryb w tych encjach jest tylko do odczytu — przełącza się na panelu.

## Alarmy i zegar (1.0.3)

- `sensor.pompa_ciepla_hewalex_alarmy` — lista aktywnych kodów (G01–G04 komunikacja,
  S01–S14 czujniki, S15 brak przepływu, C01/C02; P01–P13 i F01–F07 jednostki zewnętrznej,
  jeśli moduł udostępnia rej. 2120/2121) albo `brak`; atrybut `lista`. Do tego
  `alarmy_liczba`, `binary_sensor.pompa_ciepla_hewalex_alarm_aktywny` (device_class problem)
  i diagnostyczne `komunikaty_informacyjne` (P04/P07/P12 — normalna praca).
- Zegar: `zegar_sterownika_roznica` (s, pompa − HA), `binary_sensor…zegar_rozjechany` (> 5 min).
  **Zegara nie da się ustawić z HA** (sprawdzone 10.10.2026: zapis rej. 124/126 dostaje ack,
  ale moduł wraca do czasu z panelu — zegar żyje w panelu PG-426). Ustawiaj na panelu:
  Ustawienia sterownika → Data i czas. Po zaniku prądu (bateria CR2032 w MG-426 wlutowana,
  padła) warto mieć w HA automatyzację przypominającą (encja `zegar_rozjechany`).

## Instalacja

1. Ustawienia → Dodatki → Sklep → ⋮ → **Repozytoria** → dodaj `https://github.com/strzempa/hewalex-pcco-mqtt`.
2. Zainstaluj „Hewalex PCCO to MQTT”, w **Konfiguracji** wpisz `host` (IP konwertera DR164), uruchom.
   Potrzebny działający dodatek Mosquitto.
3. Encje pojawią się w urządzeniu "Pompa ciepła Hewalex" (integracja MQTT).

Opcje: `host`/`port` konwertera, `interval` (15 s domyślnie; moduł odpowiada ~0.3 s na blok,
4 bloki na cykl), `config_every` (co który cykl czytać nastawy), `allow_write`
(domyślnie **false** → wszystkie encje tylko do odczytu; włącz świadomie, zapis na własne ryzyko),
`energia_start_kwh` (stan początkowy licznika energii, np. przy przejściu z innej instalacji; używany tylko
przy pierwszym uruchomieniu).

## Zapis

`<base>/set/<nastawa>` z wartością w jednostkach użytkownika (np. `hewalex/set/cwu_komfort` ← `45`).
Skrypt pilnuje zakresów, zapisuje jedno słowo (FNC 0x60), czeka na ack 0x70 i czyta rejestr
z powrotem. Zweryfikowane 8.10.2026: panel pokazuje nową wartość od razu.

## Test z komputera

```bash
pip3 install pyserial paho-mqtt
python3 hewalex2mqtt.py --once                       # JSON stanu bez MQTT
python3 hewalex2mqtt.py --mqtt-host <broker> --mqtt-user <user> --mqtt-password <hasło>
```

Uwaga: port modemowy obsługuje jednego klienta TCP naraz (DR164) — wyłącz dodatek,
zanim uruchomisz skrypt z komputera.

## Protokół i licencja

Biblioteka `hewalex_geco/` pochodzi z [Domoticz-Hewalex](https://github.com/mvdklip/Domoticz-Hewalex)
(GPL-3), z dodaną klasą `PCCO` (mapa rejestrów PG-426 ustalona empirycznie, patrz komentarze
w `devices/pcco.py`). Cały dodatek jest na GPL-3.
