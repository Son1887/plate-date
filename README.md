# Plate Date

Rezept-Swipe-App fürs NAS: Jede Woche Vorschläge aus einem Rezept-Pool, gemeinsames Swipen zu zweit, Matches landen in Mealie.

- `/` – Swipe-App (aufs Handy als Startbildschirm-App legen)
- `/pool` – Rezept-Pool verwalten

## Bausteine
1. Rezept-Pool: liest Rezepte von den Seiten in `app/sites.py` aus (SQLite unter `/data`)
2. Swipen zu zweit: Wochenrunde (15 vegetarisch + 2 Fleisch), verdeckt abstimmen, Match, Herz = direkt ins Kochbuch
3. Mealie: Kochbuch-Rezepte per URL importieren und mit Tag versehen

## Umgebungsvariablen (alle optional)
| Variable | Standard | Bedeutung |
|---|---|---|
| USER1_NAME / USER1_PIN | Sebastian / leer | erste Person, PIN leer = ohne PIN |
| USER2_NAME / USER2_PIN | Helen / leer | zweite Person |
| VEG_COUNT / MEAT_COUNT | 15 / 2 | Rezepte pro Runde |
| DECK_WEEKDAY / DECK_HOUR | 5 / 6 | neue Runde Samstag ab 6 Uhr (0 = Montag) |
| MEALIE_URL | leer | z. B. http://192.168.178.136:9925 |
| MEALIE_API_TOKEN | leer | API-Token aus Mealie |
| MEALIE_TAG | Plate Date | Tag für importierte Rezepte |
| MEALIE_RECIPE_PATH | /g/home/r/{slug} | Link-Format (Mealie 1.x: /recipe/{slug}) |
| PER_SITE_LIMIT | 70 | Rezepte je Quelle im Pool |
| VEG_SHARE | 0.8 | Anteil vegetarisch im Pool |
| MAX_TIME_MIN | 60 | maximale Gesamtzeit |
| REQUEST_DELAY_SEC | 4 | Pause zwischen Abrufen |
