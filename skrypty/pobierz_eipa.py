#!/usr/bin/env python3
"""Pobiera publiczne dane EIPA (UDT) o ogólnodostępnych stacjach ładowania
i zapisuje je w skróconej postaci dla strony (dane/ladowarki.json).

Źródło: https://eipa.udt.gov.pl/static/datex/datex_energy.xml (format DATEX II).

Zasady bezpieczeństwa:
- jeśli pobranie albo odczyt się nie uda, stare dane zostają nietknięte,
- jeśli nowych lokalizacji jest podejrzanie mało, stare dane zostają nietknięte,
- za każdym razem powstaje dane/diagnostyka.txt z opisem tego, co przyszło.

Do testów bez internetu: zmienna EIPA_PLIK wskazuje lokalny plik XML.
"""
import collections
import datetime
import gzip
import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

URL = "https://eipa.udt.gov.pl/static/datex/datex_energy.xml"
KATALOG = "dane"
PLIK_DANYCH = os.path.join(KATALOG, "ladowarki.json")
PLIK_STANU = os.path.join(KATALOG, "stan.json")
PLIK_DIAG = os.path.join(KATALOG, "diagnostyka.txt")

# Nazwy złączy z DATEX II -> nazwy zrozumiałe dla kierowcy.
ZLACZA = {
    "iec62196t2": "Typ 2",
    "iec62196t2combo": "CCS",
    "iec62196t1": "Typ 1",
    "iec62196t1combo": "CCS Typ 1",
    "iec62196t3a": "Typ 3A",
    "iec62196t3c": "Typ 3C",
    "chademo": "CHAdeMO",
    "teslaconnectoreurope": "Tesla",
    "teslaconnectoramerica": "Tesla",
    "tesla": "Tesla",
    "domestice": "Gniazdo 230 V",
    "domesticf": "Gniazdo 230 V",
    "cee3": "CEE",
    "cee5": "CEE",
}

diag = []


def log(tekst=""):
    print(tekst)
    diag.append(str(tekst))


def lok(tag):
    """Nazwa elementu bez przestrzeni nazw."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def dzieci(elem, nazwa):
    return [d for d in elem if lok(d.tag) == nazwa]


def potomkowie(elem, nazwa):
    return [d for d in elem.iter() if lok(d.tag) == nazwa and d is not elem]


def tekst_wielojezyczny(elem):
    """Tekst z elementu DATEX II (values/value), najchętniej po polsku."""
    if elem is None:
        return ""
    wartosci = [v for v in elem.iter() if lok(v.tag) == "value" and (v.text or "").strip()]
    for v in wartosci:
        if (v.attrib.get("lang") or "").lower().startswith("pl"):
            return v.text.strip()
    if wartosci:
        return wartosci[0].text.strip()
    return (elem.text or "").strip()


def pierwszy_tekst(elem, nazwa):
    for d in potomkowie(elem, nazwa):
        if (d.text or "").strip():
            return d.text.strip()
    return ""


def liczba(tekst):
    try:
        return float(str(tekst).replace(",", "."))
    except (TypeError, ValueError):
        return None


def pobierz():
    plik = os.environ.get("EIPA_PLIK")
    if plik:
        log(f"Tryb testowy: czytam plik lokalny {plik}")
        with open(plik, "rb") as f:
            return f.read()
    ostatni_blad = None
    for proba in range(1, 4):
        try:
            zapytanie = urllib.request.Request(URL, headers={
                "User-Agent": "Mozilla/5.0 (ladowarki-publiczne; GitHub Actions)",
                "Accept": "application/xml,text/xml,*/*",
                "Accept-Encoding": "gzip",
            })
            with urllib.request.urlopen(zapytanie, timeout=180) as odp:
                dane = odp.read()
                log(f"Próba {proba}: HTTP {odp.status}, typ: {odp.headers.get('Content-Type')}, "
                    f"kodowanie: {odp.headers.get('Content-Encoding')}, bajtów: {len(dane)}")
                if dane[:2] == b"\x1f\x8b":
                    dane = gzip.decompress(dane)
                    log(f"Po rozpakowaniu: {len(dane)} bajtów")
                return dane
        except Exception as blad:  # noqa: BLE001 - chcemy zapisać każdy powód
            ostatni_blad = blad
            log(f"Próba {proba}: błąd pobierania: {type(blad).__name__}: {blad}")
            time.sleep(10 * proba)
    raise RuntimeError(f"Nie udało się pobrać danych EIPA: {ostatni_blad}")


def mapa_nazw_po_id(korzen):
    """id -> nazwa, dla elementów, do których inne mogą się odwoływać."""
    mapa = {}
    for e in korzen.iter():
        ident = e.attrib.get("id")
        if not ident:
            continue
        nazwy = dzieci(e, "name")
        if nazwy:
            nazwa = tekst_wielojezyczny(nazwy[0])
            if nazwa:
                mapa.setdefault(ident, nazwa)
    return mapa


def nazwa_operatora(baza, nazwy_po_id, licznik_zrodel):
    """Operator bazy ładowania. Zwraca nazwę albo pusty tekst."""
    for pole in ("operator", "owner", "serviceProvider"):
        kandydaci = dzieci(baza, pole) or potomkowie(baza, pole)
        for k in kandydaci:
            nazwy = dzieci(k, "name") or potomkowie(k, "name")
            for n in nazwy:
                nazwa = tekst_wielojezyczny(n)
                if nazwa:
                    licznik_zrodel[pole + " (nazwa wprost)"] += 1
                    return nazwa
            # Odwołanie do organizacji opisanej w innym miejscu pliku.
            for e in k.iter():
                ident = e.attrib.get("id") or e.attrib.get("targetId")
                if ident and ident in nazwy_po_id:
                    licznik_zrodel[pole + " (odwołanie po id)"] += 1
                    return nazwy_po_id[ident]
    licznik_zrodel["brak"] += 1
    return ""


def adres_bazy(baza):
    odniesienia = dzieci(baza, "locationReference") or [baza]
    for odn in odniesienia:
        linie = []
        for linia in potomkowie(odn, "addressLine"):
            t = tekst_wielojezyczny(linia)
            if t and t not in linie:
                linie.append(t)
        miasta = potomkowie(odn, "city")
        miasto = tekst_wielojezyczny(miasta[0]) if miasta else ""
        kod = pierwszy_tekst(odn, "postcode")
        if linie or miasto:
            return " ".join(linie), miasto, kod
    return "", "", ""


def wspolrzedne(baza):
    odniesienia = dzieci(baza, "locationReference") + [baza]
    for odn in odniesienia:
        szer = liczba(pierwszy_tekst(odn, "latitude"))
        dlug = liczba(pierwszy_tekst(odn, "longitude"))
        if szer is not None and dlug is not None:
            return szer, dlug
    return None, None


def moc_kw(tekst):
    """Moc w kW. Wartości powyżej 1000 traktujemy jako waty."""
    w = liczba(tekst)
    if w is None or w <= 0:
        return None
    return w / 1000.0 if w > 1000 else w


def opisz_baze(baza, nazwy_po_id, licznik_zrodel, surowe_zlacza):
    szer, dlug = wspolrzedne(baza)
    nazwy = dzieci(baza, "name")
    nazwa = tekst_wielojezyczny(nazwy[0]) if nazwy else ""
    ulica, miasto, kod = adres_bazy(baza)
    zlacza = []
    najwieksza_moc = None
    for z in potomkowie(baza, "connector"):
        typ = pierwszy_tekst(z, "connectorType")
        if typ:
            surowe_zlacza[typ] += 1
            ladna = ZLACZA.get(typ.lower(), typ)
            if ladna not in zlacza:
                zlacza.append(ladna)
        m = moc_kw(pierwszy_tekst(z, "maxPowerAtSocket"))
        if m is not None and (najwieksza_moc is None or m > najwieksza_moc):
            najwieksza_moc = m
    rekord = {
        "lat": round(szer, 5) if szer is not None else None,
        "lon": round(dlug, 5) if dlug is not None else None,
        "o": nazwa_operatora(baza, nazwy_po_id, licznik_zrodel),
        "n": nazwa,
        "a": ulica,
        "c": miasto,
        "k": kod,
        "p": round(najwieksza_moc, 1) if najwieksza_moc is not None else None,
        "pts": len(potomkowie(baza, "refillPoint")),
        "z": sorted(zlacza),
    }
    return rekord


def zapisz_diagnostyke():
    os.makedirs(KATALOG, exist_ok=True)
    with open(PLIK_DIAG, "w", encoding="utf-8") as f:
        f.write("\n".join(diag) + "\n")


def zapisz_stan(ok, komunikat, ile):
    os.makedirs(KATALOG, exist_ok=True)
    stan = {
        "sprawdzono": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ok": ok,
        "komunikat": komunikat,
        "liczba": ile,
    }
    with open(PLIK_STANU, "w", encoding="utf-8") as f:
        json.dump(stan, f, ensure_ascii=False, indent=1)
        f.write("\n")


def stare_dane():
    try:
        with open(PLIK_DANYCH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main():
    teraz = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log(f"Diagnostyka pobrania danych EIPA, czas (UTC): {teraz}")
    log(f"Adres: {URL}")
    log()
    stare = stare_dane()
    ile_starych = len(stare["sites"]) if stare else 0

    try:
        surowe = pobierz()
    except Exception as blad:  # noqa: BLE001
        log(f"BŁĄD: {blad}")
        zapisz_diagnostyke()
        zapisz_stan(False, f"Nie udało się pobrać danych EIPA: {blad}", ile_starych)
        return 1

    log()
    log("--- Początek pliku (pierwsze 1500 znaków) ---")
    log(surowe[:1500].decode("utf-8", errors="replace"))
    log("--- koniec początku pliku ---")
    log()

    try:
        korzen = ET.fromstring(surowe)
    except ET.ParseError as blad:
        log(f"BŁĄD: plik nie jest poprawnym XML: {blad}")
        zapisz_diagnostyke()
        zapisz_stan(False, f"Dane EIPA nie są poprawnym XML: {blad}", ile_starych)
        return 1

    licznik_nazw = collections.Counter(lok(e.tag) for e in korzen.iter())
    log(f"Element główny: {korzen.tag}")
    log("Najczęstsze elementy w pliku (nazwa: liczba):")
    for nazwa, ile in licznik_nazw.most_common(90):
        log(f"  {nazwa}: {ile}")
    log()

    bazy = [e for e in korzen.iter() if lok(e.tag) == "energyInfrastructureSite"]
    log(f"Baz ładowania (energyInfrastructureSite): {len(bazy)}")
    if bazy:
        probka = ET.tostring(bazy[0], encoding="unicode")
        log("--- Pierwsza baza w pliku, surowy XML (do 9000 znaków) ---")
        log(probka[:9000])
        log("--- koniec pierwszej bazy ---")
        log()

    nazwy_po_id = mapa_nazw_po_id(korzen)
    licznik_zrodel = collections.Counter()
    surowe_zlacza = collections.Counter()
    wynik = []
    bez_polozenia = 0
    poza_zakresem = 0
    for baza in bazy:
        r = opisz_baze(baza, nazwy_po_id, licznik_zrodel, surowe_zlacza)
        if r["lat"] is None or r["lon"] is None:
            bez_polozenia += 1
            continue
        # Szeroki prostokąt wokół Polski - odsiewa oczywiste pomyłki (np. 0,0).
        if not (47.0 <= r["lat"] <= 56.5 and 12.0 <= r["lon"] <= 26.0):
            poza_zakresem += 1
            continue
        wynik.append(r)
    wynik.sort(key=lambda r: (r["lat"], r["lon"], r["n"], r["o"]))

    z_operatorem = sum(1 for r in wynik if r["o"])
    z_moca = sum(1 for r in wynik if r["p"] is not None)
    z_adresem = sum(1 for r in wynik if r["a"] or r["c"])
    log(f"Lokalizacji z położeniem w Polsce: {len(wynik)}")
    log(f"  bez położenia: {bez_polozenia}, poza zakresem: {poza_zakresem}")
    log(f"  z nazwą operatora: {z_operatorem}")
    log(f"  z adresem: {z_adresem}")
    log(f"  z mocą: {z_moca}")
    log(f"Skąd wzięto operatora: {dict(licznik_zrodel)}")
    log(f"Typy złączy w pliku: {dict(surowe_zlacza.most_common(40))}")
    moce = sorted(r["p"] for r in wynik if r["p"] is not None)
    if moce:
        log(f"Moc (po przeliczeniu na kW): najmniejsza {moce[0]}, środkowa {moce[len(moce)//2]}, największa {moce[-1]}")
    log("Najczęstsi operatorzy:")
    for nazwa, ile in collections.Counter(r["o"] or "(brak)" for r in wynik).most_common(30):
        log(f"  {nazwa}: {ile}")
    log("Pięć przykładowych rekordów po przetworzeniu:")
    for r in wynik[:: max(1, len(wynik) // 5)][:5]:
        log("  " + json.dumps(r, ensure_ascii=False))
    log()

    if not wynik:
        log("BŁĄD: nie znaleziono żadnej lokalizacji - stare dane zostają bez zmian.")
        zapisz_diagnostyke()
        zapisz_stan(False, "W danych EIPA nie znaleziono żadnej lokalizacji.", ile_starych)
        return 1
    if ile_starych and len(wynik) < ile_starych * 0.5:
        log(f"BŁĄD: nowych lokalizacji jest {len(wynik)}, a było {ile_starych} - "
            "to wygląda na niepełne pobranie, stare dane zostają bez zmian.")
        zapisz_diagnostyke()
        zapisz_stan(False, "Pobrane dane EIPA wyglądają na niepełne.", ile_starych)
        return 1

    if stare and stare.get("sites") == wynik:
        log("Dane bez zmian względem poprzedniego pobrania - pliku z danymi nie ruszam.")
    else:
        os.makedirs(KATALOG, exist_ok=True)
        with open(PLIK_DANYCH, "w", encoding="utf-8") as f:
            json.dump({"generated": teraz, "source": "EIPA (UDT)", "count": len(wynik), "sites": wynik},
                      f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        log(f"Zapisano {PLIK_DANYCH}: {len(wynik)} lokalizacji.")
    zapisz_diagnostyke()
    zapisz_stan(True, "Dane pobrane poprawnie.", len(wynik))
    return 0


if __name__ == "__main__":
    sys.exit(main())
