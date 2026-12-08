"""Erkennt, ob ein Rezept ein Hauptgericht fürs Abendessen ist.

Grundlage sind die Kategorie und Schlagwörter, die die Rezeptseiten mitliefern,
plus eindeutige Wörter im Titel (Kekse, Torte, Smoothie …).
"""
import re

# Kategorie/Schlagwort zeigt klar ein Hauptgericht an → immer erlaubt
MAIN_HINTS = ("hauptgericht", "hauptspeise", "hauptmahlzeit", "abendessen", "mittagessen",
              "main course", "main dish", "mains", "dinner")

# Kategorien, die kein Abendessen sind
BAD_CATEGORIES = (
    "dessert", "nachspeise", "nachtisch", "süßspeise", "süsses", "süßes", "kuchen", "torte",
    "gebäck", "backen", "kekse", "plätzchen", "weihnachtsbäckerei", "getränk", "drink",
    "cocktail", "frühstück", "breakfast", "snack", "beilage", "side", "dip", "soße", "sauce",
    "dressing", "brot", "aufstrich", "marmelade", "konfitüre", "baking", "cake", "cookie",
    "sweet", "pudding", "eis", "smoothie",
)

# Titelwörter, die eindeutig nicht ins Abendessen gehören (Wortanfänge)
BAD_TITLE = re.compile(
    r"\b(keks|plätzchen|cookie|torte|törtchen|muffin|brownie|cupcake|tiramisu|pudding|mousse|"
    r"sorbet|eis\b|eiscreme|smoothie|cocktail|likör|punsch|glühwein|limonade|sirup|marmelade|"
    r"konfitüre|granola|müsli|porridge|overnight oats|lebkuchen|stollen|spekulatius|makrone|"
    r"zimtschnecke|zimtstern|vanillekipferl|waffel|kompott|crumble|cheesecake|käsekuchen|"
    r"panna cotta|parfait|dessert|nachtisch|praline|fudge|karamell|bonbon|"
    r"brot\b|brötchen|baguette|zopf|dip\b|dressing|aufstrich|röstzwiebel|"
    r"shake|latte|kakao|kaffee|tee\b|chai|"
    r"biscuit|cake\b|cakes\b|tart\b|pie\b|crumble|ice cream|jam\b|cocktail|drink)",
    re.I,
)

# Zusammengesetzte Wörter, die auf Süßes/Gebackenes enden (Bananenbrot, Apfelkuchen …)
BAD_SUFFIX = re.compile(r"\w(brot|kuchen|torte|kekse|plätzchen|muffins?|schnitten|riegel|kipferl|gebäck)\b", re.I)

# Herzhafte Kuchen/Tartes sind erlaubt
SAVORY_EXCEPTIONS = re.compile(
    r"(gemüsekuchen|zwiebelkuchen|flammkuchen|quiche|lauchkuchen|spinatkuchen|"
    r"pfannkuchen|kartoffelkuchen|reibekuchen|shepherd'?s pie|cottage pie|pot pie|veggie pie|"
    r"pasta|pizza|knödel)", re.I)


def check(title: str, category: str = "", keywords: str = "") -> str | None:
    """None = Hauptgericht, sonst der Grund fürs Aussortieren."""
    cat = (category or "").lower()
    kw = (keywords or "").lower()
    if any(h in cat for h in MAIN_HINTS):
        return None
    if SAVORY_EXCEPTIONS.search(title or ""):
        return None
    for bad in BAD_CATEGORIES:
        if re.search(rf"\b{re.escape(bad)}", cat):
            return f"kein Hauptgericht (Kategorie: {category.strip()[:40]})"
    m = BAD_TITLE.search(title or "")
    if m:
        return f"kein Hauptgericht ({m.group(0).strip()})"
    m = BAD_SUFFIX.search(title or "")
    if m:
        return f"kein Hauptgericht ({m.group(1)})"
    if not cat and any(re.search(rf"\b{b}\b", kw) for b in ("dessert", "kuchen", "kekse", "plätzchen", "backen", "getränk")):
        return "kein Hauptgericht (Schlagwort)"
    return None
