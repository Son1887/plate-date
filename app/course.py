"""Erkennt, ob ein Rezept ein Hauptgericht fürs Abendessen ist.

Grundlage sind die Kategorie und Schlagwörter, die die Rezeptseiten mitliefern,
plus eindeutige Wörter im Titel (Kekse, Torte, Smoothie …).
"""
import re

# Kategorie/Schlagwort zeigt klar ein Hauptgericht an → immer erlaubt
MAIN_HINTS = ("hauptgericht", "hauptspeise", "hautspeise", "hauptmahlzeit", "abendessen",
              "mittagessen", "main course", "main dish", "mains", "dinner")

# Kategorie-Wörter, die immer gegen ein Abendessen sprechen (ganze Wörter, auch Plural)
STRONG_BAD = {
    "dessert", "nachspeise", "nachtisch", "süßspeise", "süßes", "süsses", "kuchen", "torte",
    "gebäck", "kleingebäck", "backen", "kekse", "keks", "plätzchen", "weihnachtsbäckerei",
    "getränk", "drink", "cocktail", "mocktail", "frühstück", "breakfast", "cake", "cookie",
    "brownie", "muffin", "marmelade", "konfitüre", "smoothie", "juice", "baking", "sweets",
}
# Nur aussagekräftig, wenn die Kategorie kurz ist (keine Schlagwort-Wolke wie bei madamecuisine)
WEAK_BAD = {
    "beilage", "side", "dip", "sauce", "soße", "dressing", "brot", "aufstrich", "snack",
    "brunch", "brotzeit", "pudding", "eis", "gravy",
}


def _tokens(category: str) -> list[list[str]]:
    items = [i.strip().lower() for i in re.split(r"[,;|/&]", category or "") if i.strip()]
    return [re.findall(r"[\wäöüß-]+", i) for i in items]


def _matches(token: str, words: set[str]) -> bool:
    candidates = {token, token[:-1], token[:-2]} if len(token) > 4 else {token}
    return any(c in words for c in candidates)


# Titelwörter, die eindeutig nicht ins Abendessen gehören (Wortanfänge)
BAD_TITLE = re.compile(
    r"\b(keks|plätzchen|cookie|torte\b|torten\b|törtchen|muffin|brownie|cupcake|tiramisu|pudding|mousse|"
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
BAD_SUFFIX = re.compile(r"\w(brot|kuchen|torte|kekse|plätzchen|muffins?|schnitten|riegel|kipferl|gebäck|dip|dressing|aufstrich|sauce|soße|chutney|pesto)\b", re.I)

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
    items = _tokens(category)
    short = len(items) <= 3
    for toks in items:
        for t in toks:
            if _matches(t, STRONG_BAD) or (short and _matches(t, WEAK_BAD)):
                return f"kein Hauptgericht (Kategorie: {t})"
    # Nur der Hauptteil des Titels zählt: „Ofengemüse mit Kräuterdip“ ist ein Hauptgericht
    head = re.split(r"\s(?:mit|und|an|auf|dazu|with|and|&|\+)\s", title or "", maxsplit=1, flags=re.I)[0]
    m = BAD_TITLE.search(head)
    if m:
        return f"kein Hauptgericht ({m.group(0).strip()})"
    m = BAD_SUFFIX.search(head)
    if m:
        return f"kein Hauptgericht ({m.group(1)})"
    if not cat and any(re.search(rf"\b{b}\b", kw) for b in ("dessert", "kuchen", "kekse", "plätzchen", "backen", "getränk")):
        return "kein Hauptgericht (Schlagwort)"
    return None
