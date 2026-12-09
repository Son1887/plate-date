<div align="center">

<img src="app/static/icon-192.png" width="96" alt="Plate Date">

# Plate Date

**Rezepte zu zweit swipen statt diskutieren.**
Jede Woche neue Vorschläge, beide stimmen ab, bei einem Match landet das Rezept in Mealie.

Selbst gehostet · Docker · für Synology/Portainer gemacht

</div>

---

## Worum es geht

„Was kochen wir diese Woche?“ ist am Wochenende schnell beantwortet: Plate Date stellt jeden Samstag 20 Rezepte zusammen, 18 vegetarisch und 2 mit Fleisch. Beide wischen auf dem Handy nach rechts oder links, ohne zu sehen, wie der andere abgestimmt hat. Mögen beide ein Rezept, ist es ein Match und wandert automatisch ins gemeinsame Kochbuch in [Mealie](https://mealie.io).

<p align="center">
  <img src="docs/screenshots/02-swipen.png" width="23%" alt="Swipen">
  <img src="docs/screenshots/04-wischen.png" width="23%" alt="Nach rechts wischen">
  <img src="docs/screenshots/05-match.png" width="23%" alt="Match">
  <img src="docs/screenshots/06-matches.png" width="23%" alt="Matches">
</p>

## Funktionen

- **Wochenrunde**: jeden Samstag ab 6 Uhr automatisch, bunt gemischt über alle Quellen, ohne Wiederholungen der letzten Wochen
- **Swipen wie bei Tinder**: rechts = Ja, links = Nein, ♥ = direkt ins Kochbuch, auch ohne den anderen
- **Karte umdrehen**: ein Tipp zeigt Zutaten, Zubereitung und den Link zum Original
- **Verdeckt abstimmen**: die Stimme des anderen ist erst sichtbar, wenn man selbst abgestimmt hat
- **Matches-Übersicht**: Treffer der Woche, „Wartet auf …“, eure Stimmen und frühere Wochen
- **Angebote**: täglich die aktuellen Angebote von REWE, Aldi Süd und Edeka für eure Postleitzahl; Rezepte mit Angebotszutaten werden bevorzugt und zeigen „Im Angebot: …“
- **Sprachmodell**: übersetzt englische Rezepte, schlägt für Fleischrezepte eine fleischfreie Alternative vor und schätzt ein, ob sich der Monsieur Cuisine lohnt
- **Mealie-Anbindung**: Matches und Herz-Rezepte werden importiert, mit Tag „Plate Date“, deutscher Fassung, Monsieur-Cuisine-Version als zweiter Abschnitt und der Fleisch-Alternative als Notiz
- **Rezept-Pool**: liest Rezepte von ausgewählten Seiten ein, erkennt vegetarisch, Fleisch und Fisch, nimmt nur Hauptgerichte (keine Kekse, Kuchen oder Getränke), filtert lange Rezepte und Doppelte
- **Schnell unter der Woche**: mindestens 15 der 20 Rezepte dauern höchstens 30 Minuten
- **Als App aufs Handy**: über „Zum Home-Bildschirm“ mit eigenem Symbol

<p align="center">
  <img src="docs/screenshots/01-anmeldung.png" width="23%" alt="Anmeldung">
  <img src="docs/screenshots/03-rueckseite.png" width="23%" alt="Rückseite mit Zutaten">
  <img src="docs/screenshots/07-einstellungen.png" width="23%" alt="Einstellungen">
</p>

<p align="center">
  <img src="docs/screenshots/08-rezept-pool.png" width="94%" alt="Rezept-Pool">
</p>

<sub>Die Bilder in den Screenshots sind Platzhalter-Illustrationen. In der App erscheinen die Fotos der Rezeptseiten.</sub>

## So funktioniert es

```
Rezeptseiten ──► Rezept-Pool ──► Wochenrunde (Sa) ──► Swipen zu zweit ──► Match / ♥ ──► Mealie
                 (SQLite)         18 veg + 2 Fleisch     verdeckt              Tag „Plate Date“
```

Der Rezept-Pool liest die strukturierten Rezeptdaten der Seiten aus, langsam, mit Pausen und gemäß `robots.txt`. Er ist nur für den privaten Gebrauch gedacht.

### Rezeptquellen

lecker.de · essen-und-trinken.de · eatsmarter.de · emmikochteinfach.de · madamecuisine.de · malteskitchen.de · jamieoliver.com · hellofresh.de · rewe.de · foodboom.de

Anpassbar in [`app/sites.py`](app/sites.py).

## Installation (Portainer)

1. **Stacks › Add stack**, Name `plate-date`
2. Build method **Repository**
   - Repository URL: `https://github.com/Son1887/plate-date`
   - Reference: `refs/heads/main`
   - Compose path: `docker-compose.yml`
   - Authentication: GitHub-Benutzer + Personal Access Token
3. Umgebungsvariablen eintragen (siehe unten, alle optional)
4. **Deploy the stack**
5. `http://<NAS-IP>:8520/pool` öffnen und **Pool aufbauen**
6. In den Einstellungen **Runde jetzt starten** oder bis Samstag warten

**Updates:** Stack öffnen › **Pull and redeploy**. Die Daten liegen im Volume `plate_date_data` und bleiben erhalten.

### Mealie verbinden

1. In Mealie: Profil › **API Tokens** › Token erzeugen
2. In Portainer `MEALIE_URL` und `MEALIE_API_TOKEN` setzen
3. In Plate Date: Einstellungen › **Verbindung testen**
4. Optional in Mealie ein Kochbuch „Plate Date“ anlegen, das nach dem Tag filtert

## Umgebungsvariablen

| Variable | Standard | Bedeutung |
|---|---|---|
| `USER1_NAME` / `USER1_PIN` | Sebastian / leer | erste Person, leere PIN = Anmeldung ohne PIN |
| `USER2_NAME` / `USER2_PIN` | Helen / leer | zweite Person |
| `VEG_COUNT` / `MEAT_COUNT` | 18 / 2 | Rezepte pro Runde |
| `DECK_WEEKDAY` / `DECK_HOUR` | 5 / 6 | neue Runde samstags ab 6 Uhr (0 = Montag) |
| `QUICK_MAX_MIN` | 30 | „schnell“ heißt bis zu so vielen Minuten |
| `LONG_PER_WEEK` | 5 | höchstens so viele Rezepte pro Runde dürfen länger dauern |
| `MEALIE_URL` | leer | z. B. `http://192.168.178.136:9925` |
| `MEALIE_API_TOKEN` | leer | API-Token aus Mealie |
| `MEALIE_TAG` | Plate Date | Tag für importierte Rezepte |
| `MEALIE_RECIPE_PATH` | `/g/home/r/{slug}` | Link-Format (Mealie 1.x: `/recipe/{slug}`) |
| `PER_SITE_LIMIT` | 70 | Rezepte je Quelle im Pool |
| `VEG_SHARE` | 0.8 | Anteil vegetarischer Rezepte im Pool |
| `MAX_TIME_MIN` | 60 | maximale Gesamtzeit in Minuten |
| `REQUEST_DELAY_SEC` | 4 | Pause zwischen zwei Abrufen |
| `OFFER_ZIP` | 50226 | Postleitzahl für die Angebote |
| `OFFER_RETAILERS` | REWE,ALDI SÜD,EDEKA | Händler, deren Angebote zählen |
| `OFFER_HOUR` | 5 | Angebote werden täglich ab dieser Uhrzeit aktualisiert |
| `ANTHROPIC_API_KEY` | leer | Schlüssel fürs Sprachmodell (Übersetzung, Alternative, Monsieur Cuisine) |
| `ANTHROPIC_MODEL` | claude-haiku-5-5 | verwendetes Modell |
| `FLARESOLVERR_URL` | `http://plate-date-flaresolverr:8191` | FlareSolverr für Seiten mit Bot-Schutz (REWE); läuft im Stack mit |

## Fahrplan

- [x] Rezept-Pool von ausgewählten Seiten
- [x] Swipen zu zweit mit verdeckter Abstimmung
- [x] Mealie-Anbindung
- [x] Übersetzung englischer Rezepte, fleischfreie Alternative für Fleischrezepte
- [x] Monsieur-Cuisine-Version der Schritte, wo sie sich lohnt
- [x] Angebote von REWE, Aldi und Edeka einbeziehen (über Marktguru)

## Technik

Python 3.12 · FastAPI · SQLite · [recipe-scrapers](https://github.com/hhursev/recipe-scrapers) · Vanilla JS · Docker
