"""Erkennt anhand der Zutaten, ob ein Rezept vegetarisch ist, Fleisch oder Fisch enthält."""
import re

# Zeilen mit diesen Wörtern gelten als pflanzlicher Ersatz und werden übersprungen
QUALIFIERS = [
    "vegan", "vegetar", "veggie", "pflanzlich", "tofu", "soja", "seitan", "tempeh",
    "ersatz", "fleischlos", "plant-based", "plant based", "meat-free", "meatless",
    "meat free", "vegetable stock", "veg stock", "jackfruit",
]

# Begriffe, die Fleisch-/Fischwörter enthalten, aber keins sind
FALSE_FRIENDS = [
    "fleischtomate", "fruchtfleisch", "kokosfleisch", "kürbisfleisch", "ochsenherz",
    "hühnerei", "gemüsebrühe", "gemüsefond", "käserinde", "brotrinde", "zitronenrinde",
    "wildkräuter", "wildreis", "wildheidelbeer", "wildpreiselbeer", "eggplant",
    "hamburger bun", "hamburgerbrötchen", "fischgewürz",
]

MEAT = [
    r"fleisch", r"hackfleisch", r"\bhack\b", r"rinderhack", r"schweinehack", r"lammhack",
    r"wurst", r"würstchen", r"speck", r"schinken", r"salami", r"chorizo", r"pancetta",
    r"guanciale", r"prosciutto", r"mortadella", r"bacon", r"lardon", r"\bham\b",
    r"\brind(er|fleisch|s|hack|steak|filet|erbrühe|erfond|erhüfte|erroulade)",
    r"\bkalb", r"\blamm", r"\bpute", r"truthahn", r"hähnchen", r"hühner", r"\bhuhn",
    r"geflügel", r"schwein", r"\bente\b", r"enten(brust|keule|fett)", r"\bgans\b", r"gänse",
    r"wildschwein", r"hirsch", r"reh(rücken|keule|fleisch)", r"kaninchen", r"leber",
    r"steak", r"gulasch", r"kassler", r"kasseler", r"frikadelle", r"gelatine",
    r"chicken", r"\bbeef\b", r"\bpork\b", r"\blamb\b", r"sausage", r"\bmince\b",
    r"turkey", r"\bduck\b", r"\bveal\b", r"venison", r"gelatin", r"\blard\b",
    r"\bsuet\b", r"worcester",
]

FISH = [
    r"fisch", r"lachs", r"thunfisch", r"garnele", r"shrimp", r"krabbe", r"muschel",
    r"tintenfisch", r"sardelle", r"anchovi", r"sardine", r"forelle", r"kabeljau",
    r"seelachs", r"dorade", r"zander", r"scampi", r"hering", r"matjes", r"makrele",
    r"calamar", r"oktopus", r"krebs", r"hummer", r"\bfish\b", r"salmon", r"\btuna\b",
    r"prawn", r"anchov", r"mussel", r"\bcod\b", r"haddock", r"mackerel", r"\bsquid\b",
    r"\bcrab\b", r"lobster", r"scallop", r"\bclam", r"oyster",
]

_MEAT_RE = [re.compile(p) for p in MEAT]
_FISH_RE = [re.compile(p) for p in FISH]


def _clean(line: str) -> str:
    text = line.lower()
    for ff in FALSE_FRIENDS:
        text = text.replace(ff, " ")
    return text


def classify(ingredients: list[str], title: str = "") -> tuple[str, list[str]]:
    """Gibt ("vegetarisch" | "fleisch" | "fisch", gefundene Begriffe) zurück."""
    meat_hits: list[str] = []
    fish_hits: list[str] = []
    for line in list(ingredients) + [title]:
        text = _clean(line)
        if any(q in text for q in QUALIFIERS):
            continue
        for rx in _MEAT_RE:
            m = rx.search(text)
            if m:
                meat_hits.append(line.strip())
                break
        else:
            for rx in _FISH_RE:
                m = rx.search(text)
                if m:
                    fish_hits.append(line.strip())
                    break
    if meat_hits:
        return "fleisch", meat_hits[:5]
    if fish_hits:
        return "fisch", fish_hits[:5]
    return "vegetarisch", []
