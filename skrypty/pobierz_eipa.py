#!/usr/bin/env python3
"""Pobiera dane EIPA (UDT) o ogólnodostępnych stacjach ładowania
i zapisuje je w skróconej postaci dla strony (dane/ladowarki.json).

Źródło: oficjalne pliki JSON z https://eipa.udt.gov.pl/reader/export-data/...
(opis formatu: https://eipa.udt.gov.pl/reader/docs). Dostęp wymaga bezpłatnego
klucza z rejestracji. Klucz jest czytany ze zmiennej środowiskowej EIPA_KLUCZ
(w GitHubie: sekret repozytorium o tej nazwie) i nigdy nie trafia do plików
ani do dziennika.

Zasady bezpieczeństwa:
- jeśli pobranie albo odczyt się nie uda, stare dane zostają nietknięte,
- jeśli nowych lokalizacji jest podejrzanie mało, stare dane zostają nietknięte,
- za każdym razem powstaje dane/diagnostyka.txt z opisem tego, co przyszło.

Do testów bez internetu: zmienna EIPA_KATALOG wskazuje katalog z plikami
operator.json, pool.json, station.json, point.json, dictionary.json.
"""
import collections
import datetime
import gzip
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

ADRES = "https://eipa.udt.gov.pl/reader/export-data/{plik}/{klucz}"
PLIKI = ("operator", "pool", "station", "point", "dictionary")
KATALOG = "dane"
PLIK_DANYCH = os.path.join(KATALOG, "ladowarki.json")
PLIK_STANU = os.path.join(KATALOG, "stan.json")
PLIK_DIAG = os.path.join(KATALOG, "diagnostyka.txt")
KLUCZ = (os.environ.get("EIPA_KLUCZ") or "").strip()

diag = []


def log(tekst=""):
    tekst = str(tekst)
    if KLUCZ:
        tekst = tekst.replace(KLUCZ, "***")
    print(tekst)
    diag.append(tekst)


def nazwa_zlacza(surowa):
    """Nazwa złącza ze słownika EIPA -> nazwa zrozumiała dla kierowcy."""
    s = str(surowa).upper()
    if "T2-COMBO" in s:
        return "CCS"
    if "T1-COMBO" in s:
        return "CCS Typ 1"
    if "62196-T2" in s:
        return "Typ 2"
    if "62196-T1" in s:
        return "Typ 1"
    if "62196-T3" in s:
        return "Typ 3"
    if "CHADEMO" in s:
        return "CHAdeMO"
    if "TESLA" in s:
        return "Tesla"
    if s.startswith("DOMESTIC"):
        return "Gniazdo 230 V"
    if s.startswith("IEC-309"):
        return "CEE"
    return str(surowa)


def liczba(x):
    try:
        return float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return None


def tekst(x):
    return str(x).strip() if x is not None else ""


def pobierz(plik):
    katalog = os.environ.get("EIPA_KATALOG")
    if katalog:
        with open(os.path.join(katalog, plik + ".json"), "rb") as f:
            surowe = f.read()
        log(f"{plik}: tryb testowy, plik lokalny, bajtów: {len(surowe)}")
        return json.loads(surowe)
    ostatni_blad = None
    for proba in (1, 2):
        try:
            zapytanie = urllib.request.Request(ADRES.format(plik=plik, klucz=KLUCZ), headers={
                "User-Agent": "ladowarki-publiczne (GitHub Actions; strona prywatna)",
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            })
            with urllib.request.urlopen(zapytanie, timeout=180) as odp:
                surowe = odp.read()
                if surowe[:2] == b"\x1f\x8b":
                    surowe = gzip.decompress(surowe)
                log(f"{plik}: HTTP {odp.status}, typ: {odp.headers.get('Content-Type')}, bajtów: {len(surowe)}")
            try:
                return json.loads(surowe)
            except ValueError as blad:
                log(f"{plik}: odpowiedź nie jest poprawnym JSON ({blad}). Początek odpowiedzi:")
                log(surowe[:600].decode("utf-8", errors="replace"))
                raise RuntimeError(f"plik {plik} z EIPA nie jest poprawnym JSON") from None
        except urllib.error.HTTPError as blad:
            ostatni_blad = f"HTTP {blad.code} {blad.reason}"
            try:
                tresc = blad.read()[:400].decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                tresc = ""
            log(f"{plik}: próba {proba}: {ostatni_blad}. Treść odpowiedzi: {tresc}")
            if blad.code in (401, 403, 404, 429):
                break  # ponawianie nie pomoże, a zużywa limit pobrań
        except RuntimeError:
            raise
        except Exception as blad:  # noqa: BLE001 - chcemy zapisać każdy powód
            ostatni_blad = f"{type(blad).__name__}: {blad}"
            log(f"{plik}: próba {proba}: błąd pobierania: {ostatni_blad}")
        time.sleep(15)
    raise RuntimeError(f"nie udało się pobrać pliku {plik} z EIPA ({ostatni_blad})")


def rekordy(dane, plik):
    """Pliki EIPA mają postać {"data": [...]}."""
    if isinstance(dane, dict) and isinstance(dane.get("data"), list):
        return dane["data"]
    if isinstance(dane, list):
        return dane
    raise RuntimeError(f"plik {plik} ma nieznany układ (klucze: {list(dane)[:10] if isinstance(dane, dict) else type(dane).__name__})")


def slownik_zlaczy(slownik):
    """id złącza -> nazwa ze słownika EIPA. Układ słownika nie jest opisany,
    więc obsługujemy listę obiektów oraz zwykłe mapowanie id -> nazwa."""
    if isinstance(slownik, dict) and isinstance(slownik.get("data"), dict):
        slownik = slownik["data"]
    wpisy = slownik.get("connector_interface") if isinstance(slownik, dict) else None
    mapa = {}
    if isinstance(wpisy, list):
        for w in wpisy:
            if isinstance(w, dict) and "id" in w:
                nazwa = w.get("name") or w.get("description") or w.get("code")
                if nazwa:
                    mapa[str(w["id"])] = str(nazwa)
    elif isinstance(wpisy, dict):
        for ident, w in wpisy.items():
            if isinstance(w, dict):
                w = w.get("name") or w.get("description") or w.get("code")
            if w:
                mapa[str(ident)] = str(w)
    log(f"Słownik złączy: {len(mapa)} pozycji. Próbka surowego wpisu: "
        f"{json.dumps(wpisy[:2] if isinstance(wpisy, list) else (dict(list(wpisy.items())[:2]) if isinstance(wpisy, dict) else wpisy), ensure_ascii=False)[:400]}")
    return mapa


def zapisz_diagnostyke():
    os.makedirs(KATALOG, exist_ok=True)
    with open(PLIK_DIAG, "w", encoding="utf-8") as f:
        f.write("\n".join(diag) + "\n")


def zapisz_stan(ok, komunikat, ile):
    os.makedirs(KATALOG, exist_ok=True)
    if KLUCZ:
        komunikat = komunikat.replace(KLUCZ, "***")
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


def blad_koncowy(komunikat, ile_starych):
    log(f"BŁĄD: {komunikat} Stare dane zostają bez zmian.")
    zapisz_diagnostyke()
    zapisz_stan(False, komunikat, ile_starych)
    return 1


# Ceny spoza tych przedziałów uznajemy za błąd w danych operatora i pomijamy.
CENA_KWH = (0.5, 6.0)
CENA_MIN = (0.05, 3.0)
OKNO_CEN = datetime.timedelta(hours=1)


def ceny_punktow(dynamiczne, licz):
    """Plik dynamic -> {point_id: {"kWh": [ceny], "min": [ceny], "ts": najnowszy czas}}.
    Lista cen punktu bywa historią (te same ceny z kolejnymi datami), więc dla
    każdej jednostki bierzemy tylko wpisy z najnowszą datą (w oknie 1 h - kilka
    cen podanych naraz, np. różne moce). Wpisy bez daty tylko wtedy, gdy żaden
    wpis tej jednostki nie ma daty."""
    wynik = {}
    for r in dynamiczne:
        if not isinstance(r, dict) or not isinstance(r.get("prices"), list):
            continue
        punkt = {}
        for jednostka, (od, do) in (("kWh", CENA_KWH), ("min", CENA_MIN)):
            wpisy = []
            for c in r["prices"]:
                if isinstance(c, dict) and tekst(c.get("unit")) == jednostka:
                    wpisy.append((czas(c.get("ts")), liczba(c.get("price"))))
            if not wpisy:
                continue
            daty = [t for t, _ in wpisy if t is not None]
            if daty:
                najnowsza = max(daty)
                wybrane = [v for t, v in wpisy if t is not None and t >= najnowsza - OKNO_CEN]
            else:
                najnowsza = None
                wybrane = [v for _, v in wpisy]
            dobre = [v for v in wybrane if v is not None and od <= v <= do]
            if len(dobre) < len(wybrane):
                licz[f"ceny {jednostka} odrzucone (poza {od}-{do} zł albo nieczytelne)"] += len(wybrane) - len(dobre)
            if dobre:
                punkt[jednostka] = dobre
                if najnowsza and (punkt.get("ts") is None or najnowsza > punkt["ts"]):
                    punkt["ts"] = najnowsza
        if punkt.get("kWh") or punkt.get("min"):
            wynik[r.get("point_id")] = punkt
    return wynik


def zbuduj(operatorzy, bazy, stacje, punkty, zlacza_po_id, ceny=None):
    """Łączy cztery pliki EIPA w listę lokalizacji dla strony."""
    ceny = ceny or {}
    op_po_id = {o.get("id"): o for o in operatorzy}
    licz = collections.Counter()

    # Stacje elektryczne, które nie są zawieszone.
    stacje_po_bazie = collections.defaultdict(list)
    baza_stacji = {}
    for s in stacje:
        licz["stacje: typ " + tekst(s.get("type"))] += 1
        if s.get("type") != "E":
            continue
        if s.get("suspended"):
            licz["stacje elektryczne zawieszone (pominięte)"] += 1
            continue
        stacje_po_bazie[s.get("pool_id")].append(s)
        baza_stacji[s.get("id")] = s.get("pool_id")

    # Punkty ładowania: liczba, moc i złącza na bazę.
    ile_punktow = collections.Counter()
    ceny_bazy = collections.defaultdict(lambda: {"kWh": [], "min": [], "ts": None})
    moc = {}
    zlacza = collections.defaultdict(set)
    surowe_zlacza = collections.Counter()
    for p in punkty:
        baza_id = baza_stacji.get(p.get("station_id"))
        if baza_id is None:
            licz["punkty spoza czynnych stacji elektrycznych (pominięte)"] += 1
            continue
        ile_punktow[baza_id] += 1
        cp = ceny.get(p.get("id"))
        if cp:
            cb = ceny_bazy[baza_id]
            cb["kWh"] += cp.get("kWh", [])
            cb["min"] += cp.get("min", [])
            if cp.get("ts") and (cb["ts"] is None or cp["ts"] > cb["ts"]):
                cb["ts"] = cp["ts"]
        moce =[liczba(z.get("power")) for z in (p.get("connectors") or []) if isinstance(z, dict)]
        moce += [liczba(r.get("power")) for r in (p.get("charging_solutions") or []) if isinstance(r, dict)]
        moce = [m for m in moce if m is not None and m > 0]
        if moce and max(moce) > moc.get(baza_id, 0):
            moc[baza_id] = max(moce)
        for z in (p.get("connectors") or []):
            if not isinstance(z, dict):
                continue
            interfejsy = z.get("interfaces")
            if not isinstance(interfejsy, list):
                interfejsy = [interfejsy] if interfejsy is not None else []
            for i in interfejsy:
                surowa = zlacza_po_id.get(str(i), f"złącze nr {i}")
                surowe_zlacza[f"{i} = {surowa}"] += 1
                zlacza[baza_id].add(nazwa_zlacza(surowa))

    wynik = []
    for b in bazy:
        licz["bazy: wszystkie"] += 1
        licz[f"bazy: legalized={b.get('legalized')}"] += 1
        if not b.get("charging"):
            licz["bazy bez ładowania elektrycznego (pominięte)"] += 1
            continue
        moje_stacje = stacje_po_bazie.get(b.get("id"), [])
        if not moje_stacje:
            licz["bazy bez czynnej stacji elektrycznej (pominięte)"] += 1
            continue
        szer, dlug = liczba(b.get("latitude")), liczba(b.get("longitude"))
        if szer is None or dlug is None:
            for s in moje_stacje:
                szer, dlug = liczba(s.get("latitude")), liczba(s.get("longitude"))
                if szer is not None and dlug is not None:
                    licz["bazy z położeniem wziętym ze stacji"] += 1
                    break
        if szer is None or dlug is None:
            licz["bazy bez położenia (pominięte)"] += 1
            continue
        # Szeroki prostokąt wokół Polski - odsiewa oczywiste pomyłki (np. 0,0).
        if not (47.0 <= szer <= 56.5 and 12.0 <= dlug <= 26.0):
            licz["bazy z położeniem poza Polską (pominięte)"] += 1
            continue
        op = op_po_id.get(b.get("operator_id")) or {}
        operator = tekst(b.get("operator_name")) or tekst(op.get("short_name")) or tekst(op.get("name"))
        if not operator:
            licz["bazy bez nazwy operatora"] += 1
        dodatek = tekst(b.get("house_number_addition"))
        if dodatek in ("_", "-", "."):
            dodatek = ""
        numer = tekst(b.get("house_number"))
        if numer in ("_", "-", "."):
            numer = ""
        ulica = " ".join(x for x in (tekst(b.get("street")), numer, dodatek) if x)
        m = moc.get(b.get("id"))
        cb = ceny_bazy.get(b.get("id"))
        cena = {}
        if cb:
            if cb["kWh"]:
                cena["ck"] = [round(min(cb["kWh"]), 2), round(max(cb["kWh"]), 2)]
            if cb["min"]:
                cena["cm"] = [round(min(cb["min"]), 2), round(max(cb["min"]), 2)]
            if cena and cb["ts"]:
                cena["cd"] = cb["ts"].strftime("%Y-%m-%d")
        wynik.append({
            "lat": round(szer, 5),
            "lon": round(dlug, 5),
            "o": operator,
            "n": tekst(b.get("name")),
            "a": ulica,
            "c": tekst(b.get("city")),
            "k": tekst(b.get("postal_code")),
            "p": round(m, 1) if m else None,
            "pts": ile_punktow.get(b.get("id"), 0),
            "z": sorted(zlacza.get(b.get("id"), ())),
            **cena,
        })
    wynik.sort(key=lambda r: (r["lat"], r["lon"], r["n"], r["o"]))
    return wynik, licz, surowe_zlacza


def czas(x):
    """Tekst ISO 8601 z EIPA -> datetime ze strefą (albo None)."""
    try:
        t = datetime.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        return None
    return t


def wiek(t, wzgledem):
    """Przedział wieku znacznika czasu (do statystyk)."""
    if t is None:
        return "brak lub nieczytelny"
    sekund = (wzgledem - t).total_seconds()
    for granica, opis in ((-60, "w przyszłości"), (15 * 60, "do 15 min"), (3600, "15 min - 1 h"),
                          (6 * 3600, "1-6 h"), (24 * 3600, "6-24 h"), (7 * 86400, "1-7 dni"),
                          (30 * 86400, "7-30 dni")):
        if granica < 0 and sekund < granica:
            return opis
        if granica > 0 and sekund < granica:
            return opis
    return "ponad 30 dni"


def rozpoznaj_dynamiczne(operatorzy, bazy, stacje, punkty, dane):
    """ETAP 1 (tylko rozpoznanie): pobiera plik dynamic z EIPA i wypisuje
    do diagnostyki jego statystyki. Niczego nie zapisuje dla strony.
    Znaczenie pól wg https://eipa.udt.gov.pl/reader/docs:
    status.availability: 1 = dostępne, 0 = niedostępne;
    status.status: 1 = wolny, 0 = zajęty. Brak pola = brak danych."""
    log("=== ROZPOZNANIE PLIKU DYNAMICZNEGO (statystyki) ===")
    if isinstance(dane, dict):
        log(f"Klucze najwyższego poziomu: {list(dane)[:10]}; generated: {dane.get('generated')!r}")
    lista = rekordy(dane, "dynamic")
    teraz = datetime.datetime.now(datetime.timezone.utc)
    wygenerowano = czas(dane.get("generated")) if isinstance(dane, dict) else None
    log(f"Rekordów: {len(lista)}. Wiek pliku (generated): {wiek(wygenerowano, teraz)}")
    for r in lista[:3]:
        log(f"Próbka rekordu: {json.dumps(r, ensure_ascii=False)[:800]}")

    # Powiązania: punkt -> stacja -> baza -> operator.
    punkt_po_id = {p.get("id"): p for p in punkty}
    stacja_po_id = {s.get("id"): s for s in stacje}
    baza_po_id = {b.get("id"): b for b in bazy}
    op_po_id = {o.get("id"): o for o in operatorzy}

    def operator_punktu(punkt_id):
        p = punkt_po_id.get(punkt_id) or {}
        s = stacja_po_id.get(p.get("station_id")) or {}
        b = baza_po_id.get(s.get("pool_id")) or {}
        op = op_po_id.get(b.get("operator_id")) or {}
        return tekst(b.get("operator_name")) or tekst(op.get("short_name")) or tekst(op.get("name")) or "(nieznany)"

    def czynny_elektryczny(punkt_id):
        p = punkt_po_id.get(punkt_id) or {}
        s = stacja_po_id.get(p.get("station_id")) or {}
        return s.get("type") == "E" and not s.get("suspended")

    licz = collections.Counter()
    pary = collections.Counter()
    klucze_statusu = collections.Counter()
    wiek_statusu = collections.Counter()
    wiek_ceny = collections.Counter()
    jednostki = collections.Counter()
    ceny_na_punkt = collections.Counter()
    ceny_wg_jednostki = collections.defaultdict(list)
    literaly = collections.Counter()
    op_wszystkie = collections.Counter()
    op_ze_statusem = collections.Counter()
    op_z_cena = collections.Counter()
    op_status_swiezy = collections.Counter()

    for r in lista:
        if not isinstance(r, dict):
            licz["rekordy nie będące obiektem"] += 1
            continue
        pid = r.get("point_id")
        if pid in punkt_po_id:
            licz["point_id znaleziony w point.json"] += 1
        else:
            licz["point_id NIEZNALEZIONY w point.json"] += 1
        czynny = czynny_elektryczny(pid)
        if czynny:
            licz["punkty czynnych stacji elektrycznych"] += 1
        op = operator_punktu(pid)
        if czynny:
            op_wszystkie[op] += 1

        st = r.get("status")
        if isinstance(st, dict):
            licz["z obiektem status"] += 1
            for k in st:
                klucze_statusu[k] += 1
            pary[f"availability={st.get('availability', '(brak)')!r}, status={st.get('status', '(brak)')!r}"] += 1
            w = wiek(czas(st.get("ts")), teraz)
            wiek_statusu[w] += 1
            if czynny:
                op_ze_statusem[op] += 1
                if w in ("do 15 min", "15 min - 1 h"):
                    op_status_swiezy[op] += 1
        elif st is None:
            licz["bez statusu (brak pola lub null)"] += 1
        else:
            licz[f"status w nieznanej postaci: {type(st).__name__}"] += 1

        ceny = r.get("prices")
        if isinstance(ceny, list) and ceny:
            licz["z co najmniej jedną ceną"] += 1
            ceny_na_punkt[len(ceny)] += 1
            if czynny:
                op_z_cena[op] += 1
            for c in ceny:
                if not isinstance(c, dict):
                    licz["cena nie będąca obiektem"] += 1
                    continue
                j = tekst(c.get("unit")) or "(brak jednostki)"
                jednostki[j] += 1
                wartosc = liczba(c.get("price"))
                if wartosc is None:
                    licz["cena nieczytelna"] += 1
                else:
                    ceny_wg_jednostki[j].append(wartosc)
                if tekst(c.get("literal")):
                    literaly[tekst(c.get("literal"))[:120]] += 1
                wiek_ceny[wiek(czas(c.get("ts")), teraz)] += 1
        else:
            licz["bez cen"] += 1

    log("Liczniki:")
    for k, v in sorted(licz.items()):
        log(f"  {k}: {v}")
    log("Pola w obiekcie status (nazwa: ile razy):")
    for k, v in klucze_statusu.most_common():
        log(f"  {k}: {v}")
    log("Pary wartości (surowe, z typem) availability / status:")
    for k, v in pary.most_common(20):
        log(f"  {k}: {v}")
    log("Wiek znacznika ts w statusie:")
    for k, v in wiek_statusu.most_common():
        log(f"  {k}: {v}")
    log("Liczba cen na punkt (liczba cen: punktów):")
    for k, v in sorted(ceny_na_punkt.items()):
        log(f"  {k}: {v}")
    log("Jednostki cen:")
    for k, v in jednostki.most_common():
        w = sorted(ceny_wg_jednostki.get(k, []))
        zakres = f" (zł: najmniejsza {w[0]}, środkowa {w[len(w) // 2]}, największa {w[-1]})" if w else ""
        log(f"  {k}: {v}{zakres}")
    log("Wiek znacznika ts w cenach:")
    for k, v in wiek_ceny.most_common():
        log(f"  {k}: {v}")
    log("Najczęstsze opisy w polu literal:")
    for k, v in literaly.most_common(10):
        log(f"  {v} x {k}")
    log("Operatorzy (punkty czynnych stacji: wszystkie / ze statusem / status do 1 h / z ceną):")
    for op, ile in op_wszystkie.most_common(30):
        log(f"  {op}: {ile} / {op_ze_statusem[op]} / {op_status_swiezy[op]} / {op_z_cena[op]}")
    log()

    # ---- ETAP 1b: przykłady do ustalenia zasad pokazywania cen i stanu ----
    dyn = {r.get("point_id"): r for r in lista if isinstance(r, dict)}

    def krotko_ceny(ceny, ile=8):
        wynik = []
        for c in (ceny or [])[:ile]:
            if isinstance(c, dict):
                wynik.append(f"{c.get('price')} zł/{c.get('unit')} [{tekst(c.get('literal'))[:50]}] ts={c.get('ts')}")
        reszta = len(ceny or []) - ile
        return "; ".join(wynik) + (f"; ... i jeszcze {reszta}" if reszta > 0 else "")

    def krotko_punkt(pid):
        p = punkt_po_id.get(pid) or {}
        r = dyn.get(pid) or {}
        moce = sorted({liczba(z.get("power")) for z in (p.get("connectors") or []) if isinstance(z, dict)} - {None})
        return (f"punkt {pid} ({r.get('code')}), moc {moce} kW, status={json.dumps(r.get('status'), ensure_ascii=False)}, "
                f"cen {len(r.get('prices') or [])}: {krotko_ceny(r.get('prices'))}")

    log("=== ETAP 1b: PUNKTY Z WIELOMA CENAMI (ponad 3) ===")
    wiele = collections.defaultdict(list)
    for pid, r in dyn.items():
        if len(r.get("prices") or []) > 3:
            wiele[operator_punktu(pid)].append(pid)
    for op, pids in sorted(wiele.items(), key=lambda x: -len(x[1])):
        pids.sort(key=lambda x: -len(dyn[x].get("prices") or []))
        r = dyn[pids[0]]
        jedn = collections.Counter(tekst(c.get("unit")) for c in (r.get("prices") or []) if isinstance(c, dict))
        lit = len({tekst(c.get("literal")) for c in (r.get("prices") or []) if isinstance(c, dict)})
        log(f"{op}: {len(pids)} punktów z wieloma cenami. Największy: jednostki {dict(jedn)}, różnych opisów {lit}")
        log(f"  {krotko_punkt(pids[0])}"[:1500])
    log()

    log("=== ETAP 1b: CENY ZA kWh DLA PUNKTÓW Z 1-3 CENAMI (przedziały) ===")
    przedzialy = collections.Counter()
    for r in dyn.values():
        ceny = r.get("prices") or []
        if not 1 <= len(ceny) <= 3:
            continue
        for c in ceny:
            if isinstance(c, dict) and tekst(c.get("unit")) == "kWh":
                v = liczba(c.get("price"))
                if v is None:
                    przedzialy["nieczytelna"] += 1
                elif v == 0:
                    przedzialy["0 zł"] += 1
                elif v < 1:
                    przedzialy["poniżej 1 zł"] += 1
                elif v <= 4:
                    przedzialy["1-4 zł"] += 1
                elif v <= 10:
                    przedzialy["4-10 zł"] += 1
                else:
                    przedzialy["ponad 10 zł"] += 1
    for k, v in przedzialy.most_common():
        log(f"  {k}: {v}")
    log()

    log("=== ETAP 1b: PRÓBKI WYBRANYCH OPERATORÓW (do 4 punktów każdy) ===")
    for szukany in ("GreenWay", "Budimex", "ANWIM", "Lidl", "ORLEN", "Power Dot", "Tesla"):
        pids = [pid for pid in dyn if szukany.lower() in operator_punktu(pid).lower() and czynny_elektryczny(pid)]
        log(f"{szukany}: punktów {len(pids)}")
        for pid in pids[:: max(1, len(pids) // 4)][:4]:
            log(f"  {krotko_punkt(pid)}"[:1200])
    log()

    log("=== ETAP 1b: STACJE PRZY MOP SOPLE (S7) - nazwa/adres 'sople' albo do 6 km od 53.88 N 19.70 E ===")
    def odl_km(a, b, c, d):
        a, b, c, d = map(math.radians, (a, b, c, d))
        return 6371 * 2 * math.asin(math.sqrt(math.sin((c - a) / 2) ** 2 + math.cos(a) * math.cos(c) * math.sin((d - b) / 2) ** 2))

    stacje_bazy = collections.defaultdict(list)
    for s in stacje:
        stacje_bazy[s.get("pool_id")].append(s)
    punkty_stacji = collections.defaultdict(list)
    for p in punkty:
        punkty_stacji[p.get("station_id")].append(p.get("id"))
    znalezione = 0
    for b in bazy:
        opis = " ".join(tekst(b.get(k)) for k in ("name", "street", "city", "house_number")).lower()
        szer, dlug = liczba(b.get("latitude")), liczba(b.get("longitude"))
        blisko = szer is not None and dlug is not None and odl_km(53.88, 19.70, szer, dlug) <= 6
        if "sople" not in opis and not blisko:
            continue
        znalezione += 1
        odl = f"{odl_km(53.88, 19.70, szer, dlug):.1f} km" if szer is not None and dlug is not None else "?"
        log(f"Baza {b.get('id')}: {tekst(b.get('name'))} | {opis} | operator: {operator_punktu_baza(b, op_po_id)} | "
            f"charging={b.get('charging')} legalized={b.get('legalized')} | położenie {szer},{dlug} ({odl}) | ts={b.get('ts')}")
        for s in stacje_bazy.get(b.get("id"), []):
            log(f"  stacja {s.get('id')}: typ {s.get('type')}, suspended={s.get('suspended')}, ts={s.get('ts')}")
            for pid in punkty_stacji.get(s.get("id"), []):
                log(f"    {krotko_punkt(pid)}"[:1000])
    if not znalezione:
        log("Nie znaleziono w EIPA żadnej bazy pasującej do opisu (w pliku pool nie ma takiej lokalizacji).")
    log()


def operator_punktu_baza(b, op_po_id):
    op = op_po_id.get(b.get("operator_id")) or {}
    return tekst(b.get("operator_name")) or tekst(op.get("short_name")) or tekst(op.get("name")) or "(nieznany)"


def main():
    teraz =datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log(f"Diagnostyka pobrania danych EIPA, czas (UTC): {teraz}")
    log("Źródło: https://eipa.udt.gov.pl/reader/export-data/<plik>/<klucz> (klucz z sekretu EIPA_KLUCZ)")
    log()
    stare = stare_dane()
    ile_starych = len(stare["sites"]) if stare else 0

    if not KLUCZ and not os.environ.get("EIPA_KATALOG"):
        return blad_koncowy("Brak klucza EIPA: w repozytorium nie ma sekretu EIPA_KLUCZ.", ile_starych)

    try:
        surowe = {plik: pobierz(plik) for plik in PLIKI}
        operatorzy = rekordy(surowe["operator"], "operator")
        bazy = rekordy(surowe["pool"], "pool")
        stacje = rekordy(surowe["station"], "station")
        punkty = rekordy(surowe["point"], "point")
    except Exception as blad:  # noqa: BLE001
        return blad_koncowy(f"Nie udało się pobrać danych EIPA: {blad}.", ile_starych)

    log()
    log(f"Rekordów: operatorzy {len(operatorzy)}, bazy {len(bazy)}, stacje {len(stacje)}, punkty {len(punkty)}")
    for nazwa, lista in (("operator", operatorzy), ("pool", bazy), ("station", stacje), ("point", punkty)):
        if lista and isinstance(lista[0], dict):
            # Dane kontaktowe operatorów nie są potrzebne w diagnostyce.
            probka = {k: ("(pominięte)" if k in ("email", "phone") else v) for k, v in lista[0].items()}
            log(f"Pierwszy rekord pliku {nazwa}: {json.dumps(probka, ensure_ascii=False)[:1500]}")
    zlacza_po_id = slownik_zlaczy(surowe["dictionary"])
    log()

    # Plik dynamiczny (ceny). Jego brak nie blokuje aktualizacji reszty danych:
    # wtedy strona zachowuje ceny z poprzedniego pobrania.
    dynamiczne_surowe, ceny, licz_cen = None, None, collections.Counter()
    try:
        dynamiczne_surowe = pobierz("dynamic")
        ceny = ceny_punktow(rekordy(dynamiczne_surowe, "dynamic"), licz_cen)
        log(f"Ceny: punktów z poprawną ceną {len(ceny)}")
    except Exception as blad:  # noqa: BLE001
        log(f"Plik dynamiczny niedostępny ({type(blad).__name__}: {blad}) - ceny zostają z poprzedniego pobrania.")
    log()

    try:
        wynik, licz, surowe_zlacza = zbuduj(operatorzy, bazy, stacje, punkty, zlacza_po_id, ceny)
    except Exception as blad:  # noqa: BLE001
        return blad_koncowy(f"Nie udało się przetworzyć danych EIPA: {type(blad).__name__}: {blad}.", ile_starych)

    log("Liczniki przetwarzania:")
    for nazwa, ile in sorted(licz.items()):
        log(f"  {nazwa}: {ile}")
    log(f"Lokalizacji dla strony: {len(wynik)}")
    log(f"  z nazwą operatora: {sum(1 for r in wynik if r['o'])}")
    log(f"  z adresem: {sum(1 for r in wynik if r['a'] or r['c'])}")
    log(f"  z mocą: {sum(1 for r in wynik if r['p'] is not None)}")
    log(f"  z co najmniej jednym punktem: {sum(1 for r in wynik if r['pts'])}")
    moce = sorted(r["p"] for r in wynik if r["p"] is not None)
    if moce:
        log(f"Moc w kW: najmniejsza {moce[0]}, środkowa {moce[len(moce) // 2]}, największa {moce[-1]}")
    log("Złącza w danych (id = nazwa ze słownika: liczba):")
    for nazwa, ile in surowe_zlacza.most_common(40):
        log(f"  {nazwa}: {ile}  ->  {nazwa_zlacza(nazwa.split(' = ', 1)[1])}")
    log("Najczęstsi operatorzy (nazwa pokazywana na stronie: liczba lokalizacji):")
    for nazwa, ile in collections.Counter(r["o"] or "(brak)" for r in wynik).most_common(30):
        log(f"  {nazwa}: {ile}")
    if ceny is None and stare:
        stare_ceny = {(s.get("lat"), s.get("lon"), s.get("n"), s.get("o")): s for s in stare.get("sites", [])}
        przeniesione = 0
        for r in wynik:
            s = stare_ceny.get((r["lat"], r["lon"], r["n"], r["o"]))
            if s:
                for k in ("ck", "cm", "cd"):
                    if k in s:
                        r[k] = s[k]
                przeniesione += 1 if ("ck" in s or "cm" in s) else 0
        log(f"Ceny przeniesione z poprzedniego pobrania: {przeniesione} lokalizacji")
    for k, v in sorted(licz_cen.items()):
        log(f"  {k}: {v}")
    log(f"  lokalizacje z ceną za kWh: {sum(1 for r in wynik if 'ck' in r)}, z opłatą za minutę: {sum(1 for r in wynik if 'cm' in r)}")
    log(f"  lokalizacje z ceną starszą niż rok: {sum(1 for r in wynik if r.get('cd', '9999') < (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=365)).strftime('%Y-%m-%d'))}")
    log("Pięć przykładowych rekordów po przetworzeniu:")
    for r in wynik[:: max(1, len(wynik) // 5)][:5]:
        log("  " + json.dumps(r, ensure_ascii=False))
    log()

    if not wynik:
        return blad_koncowy("W danych EIPA nie znaleziono żadnej lokalizacji.", ile_starych)
    if ile_starych and len(wynik) < ile_starych * 0.5:
        return blad_koncowy(f"Pobrane dane EIPA wyglądają na niepełne ({len(wynik)} lokalizacji, było {ile_starych}).", ile_starych)

    if stare and stare.get("sites") == wynik:
        log("Dane bez zmian względem poprzedniego pobrania - pliku z danymi nie ruszam.")
    else:
        os.makedirs(KATALOG, exist_ok=True)
        with open(PLIK_DANYCH, "w", encoding="utf-8") as f:
            json.dump({"generated": teraz, "source": "EIPA (UDT)", "count": len(wynik), "sites": wynik},
                      f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        log(f"Zapisano {PLIK_DANYCH}: {len(wynik)} lokalizacji.")
    log()
    # Rozpoznanie pliku dynamicznego: błąd tutaj nie wpływa na dane strony.
    try:
        if dynamiczne_surowe is not None:
            rozpoznaj_dynamiczne(operatorzy, bazy, stacje, punkty, dynamiczne_surowe)
    except Exception as blad:  # noqa: BLE001
        log(f"Rozpoznanie pliku dynamicznego nieudane (dane strony nie są tym dotknięte): "
            f"{type(blad).__name__}: {blad}")
    zapisz_diagnostyke()
    zapisz_stan(True, "Dane pobrane poprawnie.", len(wynik))
    return 0


if __name__ == "__main__":
    sys.exit(main())
