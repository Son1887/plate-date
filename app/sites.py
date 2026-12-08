"""Rezeptquellen für den Pool.

start_urls: Übersichtsseiten (vor allem vegetarische), die zuerst durchsucht werden.
Danach werden die Sitemaps der Seite genutzt, um weitere Rezepte zu finden.
"""

SITES = [
    {
        "key": "lecker",
        "name": "lecker.de",
        "base": "https://www.lecker.de",
        "lang": "de",
        "start_urls": ["https://www.lecker.de/vegetarische-rezepte"],
    },
    {
        "key": "foodwithlove",
        "name": "foodwithlove.de",
        "base": "https://www.foodwithlove.de",
        "lang": "de",
        "start_urls": ["https://www.foodwithlove.de/rezepte/veggie"],
    },
    {
        "key": "emmi",
        "name": "emmikochteinfach.de",
        "base": "https://emmikochteinfach.de",
        "lang": "de",
        "start_urls": ["https://emmikochteinfach.de/tag/vegetarische-rezepte/"],
    },
    {
        "key": "madamecuisine",
        "name": "madamecuisine.de",
        "base": "https://www.madamecuisine.de",
        "lang": "de",
        "start_urls": ["https://www.madamecuisine.de/rezepte/"],
    },
    {
        "key": "eut",
        "name": "essen-und-trinken.de",
        "base": "https://www.essen-und-trinken.de",
        "lang": "de",
        "start_urls": ["https://www.essen-und-trinken.de/vegetarische-rezepte"],
    },
    {
        "key": "malteskitchen",
        "name": "malteskitchen.de",
        "base": "https://www.malteskitchen.de",
        "lang": "de",
        "start_urls": ["https://www.malteskitchen.de/kochrezepte/vegetarische-rezepte/"],
    },
    {
        "key": "eatsmarter",
        "name": "eatsmarter.de",
        "base": "https://eatsmarter.de",
        "lang": "de",
        "start_urls": ["https://eatsmarter.de/rezepte/ernaehrung/vegetarisch"],
    },
    {
        "key": "jamieoliver",
        "name": "jamieoliver.com",
        "base": "https://www.jamieoliver.com",
        "lang": "en",
        "start_urls": ["https://www.jamieoliver.com/recipes/vegetarian/"],
    },
]

SITES_BY_KEY = {s["key"]: s for s in SITES}
