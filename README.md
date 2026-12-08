# Plate Date

Rezept-Swipe-App fürs NAS: Wochenvorschläge aus einem Rezept-Pool und den aktuellen Angeboten, gemeinsames Swipen, Matches landen in Mealie.

## Baustein 1: Rezept-Pool
Liest Rezepte von den Quellseiten in `app/sites.py` aus und speichert sie in SQLite (`/data/platedate.db`).
Weboberfläche auf Port 8520.

Einstellungen (Umgebungsvariablen, optional): `PER_SITE_LIMIT` (70), `VEG_SHARE` (0.8), `MAX_TIME_MIN` (60), `REQUEST_DELAY_SEC` (4).
