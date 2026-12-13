# Ładowarki w pobliżu

Prosta strona‑aplikacja na telefon: pokazuje ogólnodostępne ładowarki samochodów
elektrycznych w promieniu 15 km od miejsca, w którym jesteś, razem z nazwą operatora.

Adres strony: https://piotrwww-source.github.io/ladowarki-publiczne/

## Jak to działa

1. Automat GitHub (`.github/workflows/dane.yml`) raz na dobę uruchamia skrypt
   `skrypty/pobierz_eipa.py`.
2. Skrypt pobiera dane z Ewidencji Infrastruktury Paliw Alternatywnych
   (EIPA, Urząd Dozoru Technicznego) i zapisuje ich skróconą postać w `dane/ladowarki.json`.
   Pobieranie wymaga bezpłatnego klucza z rejestracji w EIPA. Klucz jest przechowywany
   wyłącznie jako sekret repozytorium o nazwie `EIPA_KLUCZ` (nigdy w plikach).
3. Strona (`index.html`) pyta telefon o położenie, liczy odległości i pokazuje listę.
   Położenie zostaje w telefonie, strona nigdzie go nie wysyła.

## Pliki

| Plik | Do czego służy |
| --- | --- |
| `index.html` | cała strona |
| `manifest.webmanifest`, `ikona-*.png` | nazwa i ikona na ekranie telefonu |
| `skrypty/pobierz_eipa.py` | pobieranie i przetwarzanie danych EIPA |
| `.github/workflows/dane.yml` | harmonogram automatu |
| `dane/ladowarki.json` | dane dla strony (tworzy automat) |
| `dane/stan.json` | kiedy ostatnio sprawdzano dane i z jakim wynikiem |
| `dane/diagnostyka.txt` | opis ostatniego pobrania, do szukania przyczyn kłopotów |

## Źródło danych

EIPA (UDT): https://eipa.udt.gov.pl. Dane podają operatorzy stacji.
