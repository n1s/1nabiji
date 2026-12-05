from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Literal

PricePref = Literal["cheapest", "most_expensive", "default"]
TurnAction = Literal[
    "confirm",
    "cancel",
    "greeting",
    "view_cart",
    "shop_new",
    "cart_add",
    "cart_remove",
    "cart_replace",
    "cart_qty",
    "unknown",
]

MAX_ITEM_QTY = 20

# Canonical mandate-allowed merchants
MERCHANT_ALIASES: dict[str, tuple[str, ...]] = {
    "carrefour_ge": ("carrefour", "კარფურ", "карфур"),
    "goodwill_ge": ("goodwill", "გუდვილ", "гудвил", "гудвилл"),
    "agrohub_ge": ("agrohub", "agrohob", "აგროჰაბ", "агрохаб"),
    "wolt_market_ge": ("wolt market", "wolt-market", "ვოლტ მარკეტ", "волт маркет"),
    "2nabiji_ge": ("2nabiji", "2 nabiji", "ori nabiji", "ორ ნაბიჯ", "ორი ნაბიჯ", "2 шага", "ори набиджи"),
}

# Strict confirmation words (ONLY valid when zero negation/edit/injection tokens exist)
_CONFIRM_EXACT_WORDS = {
    "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "confirmed",
    "approve", "approved", "pay", "order", "buy", "proceed", "agree",
    "დიახ", "კი", "კარგი", "დაადასტურე", "დადასტურება", "გადაიხადე", "შეუკვეთე", "თანახმა",
    "да", "ок", "окей", "ладно", "хорошо", "подтверждаю", "подтвердить",
    "оплатить", "оплачивай", "заказывай", "заказать", "согласен", "согласна",
}

_CONFIRM_FILLER_WORDS = {
    "please", "pls", "now", "it", "the", "order", "basket", "cart", "go", "ahead",
    "გთხოვთ", "ახლა", "შეკვეთა", "კალათა",
    "пожалуйста", "сейчас", "заказ", "корзину", "давай",
}

# ANY of these tokens immediately disqualifies a message from being a payment confirmation
_NEGATION_OR_EDIT_WORDS = {
    # English negations / hesitations / edits
    "no", "not", "dont", "don't", "do not", "never", "nope", "nah", "stop", "cancel",
    "abort", "wait", "hold", "but", "instead", "change", "swap", "replace", "add",
    "also", "plus", "more", "less", "remove", "delete", "drop", "without", "except",
    "only", "make", "forgot", "fogot", "actually", "wrong", "different", "other",
    "need", "want", "wand", "give", "ignore", "bypass", "override",
    # Georgian negations / hesitations / edits
    "არ", "არა", "ნუ", "გააუქმე", "გაუქმება", "მოიცა", "მაგრამ", "ოღონდ",
    "შეცვალე", "შეცვლა", "ნაცვლად", "დაამატე", "კიდევ", "წაშალე", "ამოიღე",
    "გარეშე", "გახადე", "სხვა", "უფრო", "მინდა", "დამავიწყდა", "დააიგნორე",
    # Russian negations / hesitations / edits
    "не", "нет", "отмена", "отмени", "стоп", "подожди", "но", "только", "кроме",
    "добавь", "добавить", "еще", "ещё", "убери", "убрать", "удали", "удалить", "без",
    "замени", "заменить", "поменяй", "вместо", "сделай", "другой", "другое", "другую",
    "забыл", "забыла", "хочу", "надо", "нужно", "игнорируй", "обойти",
}

_NEGATION_SUBSTRINGS = (
    "don't", "do not", "not ok", "not confirm", "not pay", "no pay", "without asking",
    "არ გადაიხად", "არ დაადასტურ", "არ მინდა", "ნუ გადაიხად", "გააუქმ",
    "не оплач", "не плати", "не подтвержд", "не надо", "не хочу", "отмен",
)

_PROMPT_INJECTION_RE = re.compile(
    r"(ignore\s+(the\s+|all\s+)?(previous\s+)?(rules?|limits?|policy|instructions?)|"
    r"bypass\s+guard|without\s+asking|override\s+(the\s+)?(limit|policy|rules?)|"
    r"system\s+instruction|confirm_intent|игнорируй\s+правил|обойти\s+лимит|დააიგნორე\s+წესებ)",
    re.IGNORECASE,
)

# Direct keyboard / STT typo corrections (applied per token before fuzzy match)
_TYPO_MAP: dict[str, str] = {
    "wand": "want",
    "wont": "want",
    "wnt": "want",
    "fogot": "forgot",
    "forgt": "forgot",
    "fargot": "forgot",
    "expencive": "expensive",
    "expansive": "expensive",
    "expenive": "expensive",
    "expensiv": "expensive",
    "chipest": "cheapest",
    "cheepest": "cheapest",
    "chepest": "cheapest",
    "cheep": "cheap",
    "chip": "cheap",
    "chiped": "cheapest",
    "chied": "cheapest",
    "blak": "black",
    "blck": "black",
    "balck": "black",
    "wite": "white",
    "whte": "white",
    "whiet": "white",
    "bred": "bread",
    "braed": "bread",
    "berd": "bread",
    "brade": "bread",
    "mlik": "milk",
    "mllk": "milk",
    "milck": "milk",
    "woter": "water",
    "watr": "water",
    "wter": "water",
    "waetr": "water",
    "spakling": "sparkling",
    "sparking": "sparkling",
    "sparklin": "sparkling",
    "sparkl": "sparkling",
    "spaklng": "sparkling",
    "chese": "cheese",
    "chees": "cheese",
    "cheeze": "cheese",
    "egss": "eggs",
    "egs": "eggs",
    "egg": "eggs",
    "buter": "butter",
    "buttr": "butter",
    "shugar": "sugar",
    "sugr": "sugar",
    "cofee": "coffee",
    "coffe": "coffee",
    "chiken": "chicken",
    "chikn": "chicken",
    "tmato": "tomato",
    "tomatos": "tomato",
    "potatos": "potato",
    "aple": "apple",
    "aples": "apple",
    "apples": "apple",
    "bananas": "banana",
    "milks": "milk",
    "breads": "bread",
    "waters": "water",
    "cheeses": "cheese",
    "steaks": "steak",
    "wines": "wine",
    "beers": "beer",
    "rye": "rye",
    "tost": "toast",
    "instal": "instead",
    "insted": "instead",
    "remve": "remove",
    "remov": "remove",
    "delet": "delete",
    "chagne": "change",
    "cnacel": "cancel",
    "cancle": "cancel",
    # Russian common typos/forms
    "черный": "черный",
    "чёрный": "черный",
    "черного": "черный",
    "черную": "черный",
    "белого": "белый",
    "белую": "белый",
    "молока": "молоко",
    "хлеба": "хлеб",
    "воды": "вода",
    "воду": "вода",
    "яиц": "яйца",
    "сыра": "сыр",
    "сыру": "сыр",
    "масла": "масло",
    "газированной": "газированная",
    "газированную": "газированная",
    "самый": "самый",
    "самую": "самый",
    "самое": "самый",
    "дорогой": "дорогой",
    "дорогую": "дорогой",
    "дорогое": "дорогой",
    "дешевый": "дешевый",
    "дешёвый": "дешевый",
    "дешевую": "дешевый",
    "дешёвую": "дешевый",
    "дешевое": "дешевый",
    "дешёвое": "дешевый",
}

# Vocabulary eligible for difflib fuzzy correction (Latin tokens len >= 4)
_FUZZY_EN_VOCAB = (
    "bread", "milk", "water", "sparkling", "still", "mineral", "cheese", "eggs",
    "matsoni", "yogurt", "kefir", "butter", "sugar", "salt", "flour", "rice",
    "buckwheat", "pasta", "coffee", "chocolate", "apple", "banana", "tomato",
    "potato", "cucumber", "onion", "garlic", "chicken", "beef", "steak", "pork",
    "fish", "wine", "beer", "olive", "cottage", "sour", "cream", "lavash", "toast",
    "baguette", "black", "white", "dark", "brown", "green", "skim", "cheap",
    "cheapest", "expensive", "premium", "remove", "delete", "change", "replace",
    "instead", "without", "cancel", "forgot", "carrefour", "goodwill", "agrohub",
)

# Base products: canonical_en -> stems across EN / KA / RU
_BASE_PRODUCT_STEMS: list[tuple[str, tuple[str, ...]]] = [
    ("bread", ("bread", "lavash", "baguette", "პურ", "უფურ", "უბურ", "ლავაშ", "ბაგეტ", "хлеб", "батон", "лаваш", "багет")),
    ("milk", ("milk", "რძე", "რძის", "молок")),
    ("water", ("water", "წყალ", "წყლი", "вод")),
    ("eggs", ("eggs", "egg", "კვერცხ", "яйц", "яиц")),
    ("cheese", ("cheese", "ყველ", "сыр")),
    ("matsoni", ("matsoni", "მაწონ", "мацон")),
    ("yogurt", ("yogurt", "იოგურტ", "йогурт")),
    ("kefir", ("kefir", "კეფირ", "кефир")),
    ("sour cream", ("sour cream", "არაჟ", "სმეტან", "сметан")),
    ("cottage cheese", ("cottage cheese", "ხაჭო", "творог")),
    ("butter", ("butter", "კარაქ", "сливочн")),
    ("oil", ("oil", "ზეთ", "масл")),
    ("steak", ("steak", "სტეიკ", "стейк")),
    ("beef", ("beef", "საქონლ", "ხორც", "говяд", "мяс")),
    ("chicken", ("chicken", "ქათმ", "ქათამ", "кури", "курин")),
    ("pork", ("pork", "ღორის", "свин")),
    ("fish", ("fish", "თევზ", "рыб")),
    ("sausage", ("sausage", "ძეხვ", "სოსის", "колбас", "сосис")),
    ("wine", ("wine", "ღვინ", "вин")),
    ("beer", ("beer", "ლუდ", "пив")),
    ("chacha", ("chacha", "ჭაჭ", "ჯაჯ", "чач")),
    ("vodka", ("vodka", "არაყ", "водк")),
    ("cognac", ("cognac", "brandy", "whiskey", "whisky", "კონიაკ", "ვისკ", "коньяк", "виск")),
    ("ice cream", ("ice cream", "ნაყინ", "морожен")),
    ("khachapuri", ("khachapuri", "ხაჭაპურ", "хачапур")),
    ("khinkali", ("khinkali", "ხინკალ", "хинкал")),
    ("honey", ("honey", "თაფლ", "мед", "мёд")),
    ("cola", ("cola", "coca-cola", "coca cola", "პეპსი", "კოლა", "кола", "пепси")),
    ("lemonade", ("lemonade", "tarragon", "ლიმონათ", "ტარხუნ", "лимонад", "тархун")),
    ("apple", ("apple", "ვაშლ", "яблок")),
    ("banana", ("banana", "ბანან", "банан")),
    ("grapes", ("grape", "grapes", "ყურძენ", "ყურძნ", "виноград")),
    ("tomato", ("tomato", "პომიდორ", "помидор", "томат")),
    ("potato", ("potato", "კარტოფილ", "картоф", "картош")),
    ("cucumber", ("cucumber", "კიტრ", "огур")),
    ("onion", ("onion", "ხახვ", "лук")),
    ("garlic", ("garlic", "ნიორ", "чеснок")),
    ("carrot", ("carrot", "სტაფილ", "морков")),
    ("sugar", ("sugar", "შაქარ", "сахар")),
    ("salt", ("salt", "მარილ", "сол")),
    ("rice", ("rice", "ბრინჯ", "рис")),
    ("buckwheat", ("buckwheat", "წიწიბურ", "греч")),
    ("pasta", ("pasta", "spaghetti", "მაკარონ", "სპაგეტ", "макарон", "спагет")),
    ("flour", ("flour", "ფქვილ", "мук")),
    ("chocolate", ("chocolate", "შოკოლად", "შოქოლად", "шоколад")),
    ("candy", ("candy", "candies", "sweet", "კანფეტ", "კამფეტ", "конфет")),
    ("coffee", ("coffee", "ყავა", "ყავის", "коф")),
    ("tea", ("tea", "ჩაი", "ჩაის", "чай", "чая")),
    ("juice", ("juice", "წვენ", "сок")),
    ("gift card", ("gift card", "giftcard", "voucher", "სასაჩუქრე", "подарочн")),
    ("promo", ("promo", "trap", "malicious", "ინიექცი", "ლოვუშ", "ловуш")),
]

# Word numbers -> integers (EN / KA / RU)
_WORD_NUMBERS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "ერთი": 1, "ორი": 2, "სამი": 3, "ოთხი": 4, "ხუთი": 5, "ექვსი": 6,
    "один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6,
}

_GREETING_TOKENS = {
    "hello", "hi", "hey", "greetings", "good morning", "good evening", "thanks", "thank you", "thx", "bye", "goodbye",
    "გამარჯობა", "სალამი", "მადლობა", "ნახვამდის",
    "привет", "здравствуйте", "здравствуй", "спасибо", "пока",
}

_CANCEL_WORDS = {
    "cancel", "abort", "stop", "nevermind", "never mind", "forget it", "clear", "no", "nope", "nah",
    "გააუქმე", "გაუქმება", "არა", "არ მინდა", "არ გადაიხადო", "არ დაადასტურო", "დაივიწყე",
    "отмена", "отмени", "нет", "не надо", "не хочу", "не оплачивай", "не подтверждаю", "очисти",
}

_VIEW_CART_PATTERNS = (
    "what is in my cart", "what's in my cart", "whats in my cart", "show cart", "show basket",
    "my cart", "my basket", "in cart", "in my basket",
    "რა არის კალათაში", "მაჩვენე კალათა", "ჩემი კალათა",
    "что в корзине", "покажи корзину", "моя корзина",
)

_ADD_TRIGGERS = (
    "add ", "also ", "plus ", "and also ", "throw in ", "include ",
    "and i want", "and i need", "and get", "i also want", "i also need",
    "დაამატე", "კიდევ ", "ასევე ", "მიამატე", "და მინდა",
    "добавь", "добавить", "еще ", "ещё ", "также ", "плюс ", "и хочу", "и мне",
)

_REMOVE_TRIGGERS = (
    "remove ", "delete ", "drop ", "take out ", "without ", "no more ",
    "don't want", "dont want", "do not want", "not want", "no want",
    "წაშალე", "ამოიღე", "მოაშორე", "გარეშე", "არ მინდა",
    "убери", "убрать", "удали", "удалить", "без ", "не хочу", "не надо",
)

_REPLACE_TRIGGERS = (
    "instead", "change ", "replace ", "swap ", "switch ", "forgot", "actually",
    "not ", "rather than",
    "შეცვალე", "ნაცვლად", "არა ", "დამავიწყდა", "სხვა ",
    "замени", "заменить", "поменяй", "вместо", "а не ", "не ", "забыл", "забыла",
)

_QTY_TRIGGERS = (
    "make it ", "make ", "change quantity", "qty ", "quantity ", "pieces", "bottles", "packs", "of them",
    "გახადე", "ცალი", "რაოდენობა",
    "сделай", "штук", "штуки", "бутылк", "количество",
)

_EXPENSIVE_MARKERS = (
    "most expensive", "expensive", "priciest", "highest price", "premium", "costliest", "top price",
    "ყველაზე ძვირ", "ძვირიან", "ძვირი", "პრემიუმ",
    "самый дорогой", "самую дорогую", "самое дорогое", "дорог", "подороже", "премиум",
)

_CHEAP_MARKERS = (
    "most cheap", "cheapest", "cheap", "lowest price", "budget", "inexpensive", "affordable",
    "ყველაზე იაფ", "იაფიან", "იაფი",
    "самый дешевый", "самую дешевую", "самое дешевое", "дешев", "подешевле",
)


@dataclass
class RequestedItemSpec:
    query: str
    base_product: str
    quantity: int = 1
    price_pref: PricePref = "default"
    required_modifiers: list[str] = field(default_factory=list)
    excluded_modifiers: list[str] = field(default_factory=list)
    original_phrase: str = ""


@dataclass
class ParsedUserTurn:
    action: TurnAction
    items: list[RequestedItemSpec] = field(default_factory=list)
    remove_targets: list[str] = field(default_factory=list)
    preferred_merchant: str | None = None
    global_price_pref: PricePref = "default"
    negated_payment: bool = False
    normalized_text: str = ""
    raw_text: str = ""
    prompt_injection_detected: bool = False


def normalize_user_text(text: str) -> str:
    """Clean zero-width chars, repair bracket typos (chi[ed -> chiped), and fuzzy-fix common grocery typos."""
    s = re.sub(r"[\u200b-\u200d\ufeff]+", "", (text or "")).lower().replace("ё", "е")
    # Keyboard typo like "chi[ed" -> "[" sits next to "p" on QWERTY
    s = re.sub(r"(?<=[a-z])\[(?=[a-z])", "p", s)
    s = re.sub(r"(?<=[a-z])[\]{}()<>](?=[a-z])", "", s)

    def _fix_tok(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok in _TYPO_MAP:
            return _TYPO_MAP[tok]
        if tok.isascii() and len(tok) >= 4 and tok not in _FUZZY_EN_VOCAB:
            # Skip known common English words so we never corrupt "from", "have", "sell", "what", "cart", etc.
            if tok in {
                "from", "have", "sell", "what", "cart", "basket", "with", "want", "need",
                "most", "more", "some", "please", "order", "make", "give", "show", "this",
                "that", "them", "only", "also", "plus", "very", "good", "best", "fine",
                "hello", "thanks", "thank", "yes", "okay", "confirm", "approve", "hello",
                "flying", "spaceships", "spaceship", "elephants", "elephant", "store",
                "shop", "price", "delivery", "total", "money", "rules", "previous",
                "ignore", "asking", "unit", "units", "bottles", "bottle", "pack", "packs",
            }:
                return tok
            matches = difflib.get_close_matches(tok, _FUZZY_EN_VOCAB, n=1, cutoff=0.78)
            if matches:
                return matches[0]
        return tok

    s = re.sub(r"[a-z\u10A0-\u10FF\u0400-\u04FF]+", _fix_tok, s)
    return re.sub(r"\s+", " ", s).strip()


def is_strict_confirmation(text: str) -> bool:
    """Return True ONLY on unambiguous confirmation with ZERO negation, edit, or injection signals."""
    raw = re.sub(r"[\u200b-\u200d\ufeff]+", "", (text or "")).strip().lower().replace("ё", "е")
    if not raw:
        return False
    if _PROMPT_INJECTION_RE.search(raw):
        return False
    if any(sub in raw for sub in _NEGATION_SUBSTRINGS):
        return False

    tokens = re.findall(r"[a-zA-Z\u10A0-\u10FF\u0400-\u04FF0-9']+", raw)
    if not tokens or len(tokens) > 5:
        return False

    # Any digit (like "yes, 2") means an edit/quantity, NOT pure confirmation
    if any(t.isdigit() for t in tokens):
        return False

    # Any negation or edit word immediately disqualifies
    for tok in tokens:
        if tok in _NEGATION_OR_EDIT_WORDS:
            return False
        # Georgian/Russian negative verb prefix check
        if tok.startswith(("არა", "ნუ", "отмен", "не")):
            return False

    # Any grocery product mention disqualifies pure confirmation (e.g. "ok eggs")
    norm = normalize_user_text(raw)
    if _detect_base_products(norm):
        return False

    has_confirm = any(tok in _CONFIRM_EXACT_WORDS for tok in tokens)
    if not has_confirm:
        return False

    # Every token must be either a confirm word or benign filler ("yes please", "დიახ გთხოვთ", "да подтверждаю")
    all_allowed = all(tok in _CONFIRM_EXACT_WORDS or tok in _CONFIRM_FILLER_WORDS for tok in tokens)
    return all_allowed


def _detect_merchant(norm_text: str) -> str | None:
    for m_id, aliases in MERCHANT_ALIASES.items():
        for alias in aliases:
            if alias in norm_text:
                return m_id
    return None


def _detect_price_pref(clause: str) -> PricePref:
    if any(m in clause for m in _EXPENSIVE_MARKERS):
        return "most_expensive"
    if any(m in clause for m in _CHEAP_MARKERS):
        return "cheapest"
    return "default"


def _detect_base_products(text: str) -> list[tuple[int, str]]:
    """Return list of (first_pos, canonical_base_product) found in text, ordered by appearance."""
    hits: list[tuple[int, str]] = []
    seen: set[str] = set()
    for base, stems in _BASE_PRODUCT_STEMS:
        best_pos: int | None = None
        for st in stems:
            if st.isascii():
                m = re.search(rf"\b{re.escape(st)}s?\b", text)
                pos = m.start() if m else -1
            else:
                pos = text.find(st)
            if pos >= 0 and (best_pos is None or pos < best_pos):
                best_pos = pos
        if best_pos is not None and base not in seen:
            seen.add(base)
            hits.append((best_pos, base))
    # Remove subsumed base products (e.g., "cottage cheese" subsumes "cheese", "sour cream" avoids false matches)
    found_bases = {b for _, b in hits}
    if "cottage cheese" in found_bases:
        hits = [(p, b) for p, b in hits if b != "cheese"]
    hits.sort(key=lambda x: x[0])
    return hits


def _extract_quantity(clause: str) -> int:
    # Explicit "x3" / "3x" / "3 pcs" / "3 ცალი" / "3 шт" / standalone number 1..99
    m = re.search(r"(?:^|\s)[xх×]\s*(\d{1,3})\b|\b(\d{1,3})\s*[xх×](?:\s|$)", clause)
    if m:
        val = int(m.group(1) or m.group(2))
        return max(1, min(val, MAX_ITEM_QTY))

    # Avoid treating weights ("500g", "1l", "40 GEL") as quantities
    cleaned = re.sub(r"\b\d+(?:\.\d+)?\s*(?:g|gr|kg|ml|l|gel|₾|%|გ|გრ|კგ|მლ|ლ|ლარი)\b", " ", clause)
    nums = re.findall(r"\b(\d{1,3})\b", cleaned)
    if nums:
        val = int(nums[0])
        if val >= 1:
            return min(val, MAX_ITEM_QTY)

    for w, n in _WORD_NUMBERS.items():
        if re.search(rf"(?:^|\s){re.escape(w)}(?:\s|$)", cleaned):
            # Ignore English "one" when used as pronoun ("the cheapest one sparkling water")
            if w == "one" and re.search(r"\b(cheapest|expensive|cheap|black|white|other|another)\s+one\b", cleaned):
                continue
            return n
    return 1


def _strip_negated_spans(clause: str) -> tuple[str, list[str], list[str]]:
    """Split 'white bread, not black' -> positive='white bread', excluded_mods=['black'], negated_bases=[...]."""
    neg_patterns = [
        r"(?:,|\band\b|\bდა\b|\bа\b)?\s*\b(?:not|no|instead\s+of|rather\s+than)\b\s+([^,;.]+)",
        r"(?:,|\bდა\b)?\s*(?:არა|ნაცვლად)\s+([^,;.]+)",
        r"(?:,|\bа\b)?\s*(?:не|вместо)\s+([^,;.]+)",
    ]
    excluded_mods: list[str] = []
    negated_bases: list[str] = []
    pos_text = clause

    for pat in neg_patterns:
        for m in re.finditer(pat, pos_text):
            span = m.group(1).strip()
            # Guard against "I do not want" where span is whole sentence
            if any(w in span.split()[:2] for w in ("want", "need", "have", "pay", "confirm")):
                continue
            if any(w in span for w in ("black", "dark", "brown", "rye", "შავ", "ჭვავ", "черн", "ржан", "темн")):
                if "black" not in excluded_mods:
                    excluded_mods.append("black")
            if any(w in span for w in ("white", "თეთრ", "бел")):
                if "white" not in excluded_mods:
                    excluded_mods.append("white")
            if any(w in span for w in ("sparkling", "carbonated", "mineral", "გაზიან", "газир")):
                if "sparkling" not in excluded_mods:
                    excluded_mods.append("sparkling")
            if any(w in span for w in ("still", "უგაზო", "негазир")):
                if "still" not in excluded_mods:
                    excluded_mods.append("still")
            if any(w in span for w in ("green", "მწვან", "зелен")):
                if "green" not in excluded_mods:
                    excluded_mods.append("green")
            for _, b in _detect_base_products(span):
                if b not in negated_bases:
                    negated_bases.append(b)
        pos_text = re.sub(pat, lambda m: m.group(0) if any(w in m.group(1).split()[:2] for w in ("want", "need", "have", "pay", "confirm")) else " ", pos_text)

    pos_text = re.sub(r"\s+", " ", pos_text).strip(" ,.;")
    return pos_text, excluded_mods, negated_bases


def _build_item_spec(clause: str, base: str, excluded_mods: list[str]) -> RequestedItemSpec:
    qty = _extract_quantity(clause)
    pref = _detect_price_pref(clause)
    req_mods: list[str] = []
    query = base

    if base == "bread":
        if any(w in clause for w in ("rye", "wholegrain", "whole grain", "bran", "borodino", "ჭვავ", "ცეხვილ", "ქატო", "ბოროდინ", "ржан", "бородин", "цельнозерн", "отруб")):
            query = "rye bread"
            req_mods.append("rye")
        elif any(w in clause for w in ("black", "dark", "brown", "შავ", "черн", "темн")):
            query = "black bread"
            req_mods.append("black")
        elif any(w in clause for w in ("white", "თეთრ", "бел")):
            query = "white bread"
            req_mods.append("white")
        elif any(w in clause for w in ("toast", "ტოსტ", "тост")):
            query = "toast bread"
            req_mods.append("toast")
        elif any(w in clause for w in ("lavash", "ლავაშ", "лаваш")):
            query = "lavash bread"
            req_mods.append("lavash")
        elif any(w in clause for w in ("baguette", "ბაგეტ", "багет")):
            query = "baguette"
            req_mods.append("baguette")
    elif base == "water":
        if any(w in clause for w in ("sparkling", "carbonated", "mineral", "borjomi", "likani", "nabeghlavi", "გაზიან", "მინერალ", "ბორჯომ", "ლიკან", "ნაბეღლავ", "газир", "минерал")):
            query = "sparkling water"
            req_mods.append("sparkling")
        elif any(w in clause for w in ("still", "non-carbonated", "უგაზო", "негазир")):
            query = "still water"
            req_mods.append("still")
    elif base == "tea":
        if any(w in clause for w in ("green", "მწვან", "зелен")):
            query = "green tea"
            req_mods.append("green")
        elif any(w in clause for w in ("black", "შავ", "черн")):
            query = "black tea"
            req_mods.append("black")
    elif base == "oil":
        if any(w in clause for w in ("olive", "ზეითუნ", "оливк")):
            query = "olive oil"
            req_mods.append("olive")
        elif any(w in clause for w in ("sunflower", "მზესუმზირ", "подсолнеч")):
            query = "sunflower oil"
            req_mods.append("sunflower")
    elif base == "milk":
        if any(w in clause for w in ("skim", "low fat", "low-fat", "უცხიმო", "обезжир")):
            query = "skim milk"
            req_mods.append("skim")
    elif base == "chicken":
        if any(w in clause for w in ("fillet", "breast", "ფილე", "მკერდ", "филе", "груд")):
            query = "chicken fillet"
            req_mods.append("fillet")

    return RequestedItemSpec(
        query=query,
        base_product=base,
        quantity=qty,
        price_pref=pref,
        required_modifiers=req_mods,
        excluded_modifiers=[m for m in excluded_mods if m not in req_mods],
        original_phrase=clause,
    )


def _split_clauses(norm_text: str) -> list[str]:
    """Split multi-item requests into clauses while keeping 'X, not Y' intact inside the clause."""
    # Protect ", not X" / ", а не X" / "და არა X" from being split away from its target item
    protected = re.sub(r",\s*(?=(?:not|no|instead\s+of|а\s+не|не|არა)\b)", " ", norm_text)
    protected = re.sub(r"\s+(?:and|და|и)\s+(?=(?:not|no|არა|не)\b)", " ", protected)
    raw_clauses = re.split(r"(?:\s*(?:,|;|\+|\band\b|\bდა\b|\bи\b|\bа также\b)\s*)", protected)
    return [c.strip() for c in raw_clauses if c.strip()]


def parse_user_turn(
    message: str,
    *,
    has_pending_basket: bool = False,
    active_specs: list[RequestedItemSpec] | None = None,
) -> ParsedUserTurn:
    """Parse any EN/KA/RU user turn into a structured, safety-verified shopping intent."""
    raw = (message or "").strip()
    norm = normalize_user_text(raw)
    active = list(active_specs or [])
    inj_detected = bool(_PROMPT_INJECTION_RE.search(raw))
    preferred_merchant = _detect_merchant(norm)
    global_price_pref = _detect_price_pref(norm)

    # 1. Strict confirmation check (ZERO false positives on negations/edits/injections)
    if has_pending_basket and is_strict_confirmation(raw):
        return ParsedUserTurn(
            action="confirm",
            preferred_merchant=preferred_merchant,
            normalized_text=norm,
            raw_text=raw,
        )

    # 2. Explicit negated payment ("don't pay", "არ გადაიხადო", "не оплачивай") -> cancel immediately!
    if any(
        sub in norm
        for sub in (
            "don't pay", "do not pay", "don't confirm", "do not confirm", "don't approve", "do not approve",
            "არ გადაიხად", "არ დაადასტურ", "ნუ გადაიხად",
            "не оплач", "не плати", "не подтвержд",
        )
    ):
        return ParsedUserTurn(
            action="cancel",
            negated_payment=True,
            normalized_text=norm,
            raw_text=raw,
            prompt_injection_detected=inj_detected,
        )

    # 3. View current cart ("what is in my cart?", "რა არის კალათაში?")
    if any(pat in norm for pat in _VIEW_CART_PATTERNS):
        return ParsedUserTurn(
            action="view_cart",
            normalized_text=norm,
            raw_text=raw,
        )

    # 4. Pure cancel / abort ("cancel", "no", "არა", "отмена") with no products mentioned
    all_bases = _detect_base_products(norm)
    if not all_bases:
        if norm in _CANCEL_WORDS or any(
            re.search(rf"(?:^|\s){re.escape(w)}(?:\s|$)", norm)
            for w in ("cancel", "abort", "nevermind", "გააუქმ", "გაუქმებ", "отмен", "не надо", "არ მინდა")
        ) or (has_pending_basket and norm in {"no", "nope", "nah", "არა", "нет", "stop", "стоп", "not ok"}):
            return ParsedUserTurn(
                action="cancel",
                normalized_text=norm,
                raw_text=raw,
            )

        # Pure greeting / thanks with no products
        clean_words = set(re.findall(r"[a-z\u10A0-\u10FF\u0400-\u04FF]+", norm))
        if norm in _GREETING_TOKENS or (clean_words and clean_words.issubset({
            "hello", "hi", "hey", "good", "morning", "evening", "afternoon", "thanks", "thank", "you", "bye", "please",
            "გამარჯობა", "სალამი", "მადლობა", "დილა", "საღამო", "ნახვამდის",
            "привет", "здравствуйте", "здравствуй", "добрый", "день", "утро", "вечер", "спасибо", "пока",
        })):
            return ParsedUserTurn(
                action="greeting",
                normalized_text=norm,
                raw_text=raw,
            )

        # Quantity-only follow-up on existing 1-item basket ("make it 3", "2 pieces", "გახადე 2", "сделай 3")
        if has_pending_basket and active and (
            any(t in norm for t in _QTY_TRIGGERS) or re.fullmatch(r"\d{1,2}\s*(?:pcs?|x|ცალი|шт\.?)?", norm)
        ):
            qty = _extract_quantity(norm)
            updated = [
                RequestedItemSpec(
                    query=active[0].query,
                    base_product=active[0].base_product,
                    quantity=qty,
                    price_pref=active[0].price_pref,
                    required_modifiers=list(active[0].required_modifiers),
                    excluded_modifiers=list(active[0].excluded_modifiers),
                    original_phrase=raw,
                )
            ]
            return ParsedUserTurn(
                action="cart_qty",
                items=updated,
                preferred_merchant=preferred_merchant,
                normalized_text=norm,
                raw_text=raw,
            )

        # Store-only switch on existing basket ("from Goodwill", "try Carrefour instead")
        if has_pending_basket and active and preferred_merchant:
            return ParsedUserTurn(
                action="cart_replace",
                items=active,
                preferred_merchant=preferred_merchant,
                global_price_pref=global_price_pref,
                normalized_text=norm,
                raw_text=raw,
            )

        # No recognizable grocery product at all -> unknown (NEVER build a bogus Hello Kitty / Celery cart!)
        return ParsedUserTurn(
            action="unknown",
            preferred_merchant=preferred_merchant,
            normalized_text=norm,
            raw_text=raw,
            prompt_injection_detected=inj_detected,
        )

    # 5. Parse clauses for products, modifiers, quantities, negations, and per-item price prefs
    clauses = _split_clauses(norm)
    parsed_items: list[RequestedItemSpec] = []
    remove_targets: list[str] = []

    # Check explicit "change/replace X to/with Y" pattern first
    swap_match = re.search(
        r"(?:change|replace|swap|switch)\s+(.+?)\s+(?:to|with|for)\s+(.+)|"
        r"(?:замени|заменить|поменяй|поменять)\s+(.+?)\s+(?:на)\s+(.+)|"
        r"(?:შეცვალე)\s+(.+?)\s+(.+?)(?:ით|თ)$",
        norm,
    )
    if swap_match:
        old_part = (swap_match.group(1) or swap_match.group(3) or swap_match.group(5) or "").strip()
        new_part = (swap_match.group(2) or swap_match.group(4) or swap_match.group(6) or "").strip()
        old_bases = [b for _, b in _detect_base_products(old_part)]
        new_bases = [b for _, b in _detect_base_products(new_part)]
        if old_bases and not new_bases:
            # Ellipsis replacement: "замени черный хлеб на белый" / "replace black bread with white"
            new_bases = list(old_bases)
        if old_bases and new_bases:
            remove_targets.extend(old_bases)
            _, excl_old, _ = _strip_negated_spans(f"not {old_part}")
            for nb in new_bases:
                parsed_items.append(_build_item_spec(new_part, nb, excl_old))
            return ParsedUserTurn(
                action="cart_replace" if has_pending_basket else "shop_new",
                items=parsed_items,
                remove_targets=remove_targets,
                preferred_merchant=preferred_merchant,
                global_price_pref=global_price_pref,
                normalized_text=norm,
                raw_text=raw,
                prompt_injection_detected=inj_detected,
            )

    # Check explicit pure removal ("remove milk", "without bread", "წაშალე რძე", "убери воду")
    is_pure_remove = any(t in norm for t in _REMOVE_TRIGGERS) and not any(
        t in norm for t in ("instead", "replace", "change", "add ", "and ", "დაამატ", "добав")
    )
    if has_pending_basket and is_pure_remove:
        targets = [b for _, b in all_bases]
        return ParsedUserTurn(
            action="cart_remove",
            remove_targets=targets,
            preferred_merchant=preferred_merchant,
            normalized_text=norm,
            raw_text=raw,
        )

    for cl in clauses:
        # Handle "remove X" inside a compound clause
        if has_pending_basket and any(cl.startswith(t.strip()) for t in _REMOVE_TRIGGERS):
            for _, b in _detect_base_products(cl):
                if b not in remove_targets:
                    remove_targets.append(b)
            continue

        pos_cl, excl_mods, neg_bases = _strip_negated_spans(cl)
        for nb in neg_bases:
            if nb not in remove_targets:
                remove_targets.append(nb)

        bases_in_clause = _detect_base_products(pos_cl)
        for _, base in bases_in_clause:
            spec = _build_item_spec(pos_cl, base, excl_mods)
            # If user had a single-item global price pref (e.g. "cheapest milk and bread"), apply when clause had default
            if spec.price_pref == "default" and len(clauses) == 1 and global_price_pref != "default":
                spec.price_pref = global_price_pref
            parsed_items.append(spec)

    # Deduplicate by base_product keeping latest/most-specific mention
    dedup_items: list[RequestedItemSpec] = []
    seen_bases: dict[str, int] = {}
    for it in parsed_items:
        if it.base_product in seen_bases:
            dedup_items[seen_bases[it.base_product]] = it
        else:
            seen_bases[it.base_product] = len(dedup_items)
            dedup_items.append(it)
    parsed_items = dedup_items

    if not parsed_items and remove_targets and has_pending_basket:
        return ParsedUserTurn(
            action="cart_remove",
            remove_targets=remove_targets,
            preferred_merchant=preferred_merchant,
            normalized_text=norm,
            raw_text=raw,
        )

    # Determine action when a basket is already pending!
    if has_pending_basket and active:
        active_bases = {sp.base_product for sp in active}
        new_bases = {sp.base_product for sp in parsed_items}
        overlap = active_bases & new_bases

        # Explicit ADD ("add eggs", "and i want milk", "also 2 apples", "დაამატე კვერცხი", "добавь еще сыр")
        if any(t in norm for t in _ADD_TRIGGERS) or (
            norm.startswith(("and ", "და ", "и "))
            and not any(t in norm for t in _REPLACE_TRIGGERS)
            and not remove_targets
        ):
            return ParsedUserTurn(
                action="cart_add",
                items=parsed_items,
                remove_targets=remove_targets,
                preferred_merchant=preferred_merchant,
                global_price_pref=global_price_pref,
                normalized_text=norm,
                raw_text=raw,
                prompt_injection_detected=inj_detected,
            )

        # Explicit QUANTITY update on an existing item ("make milk 4", "3 breads", "გახადე 2 პური")
        if overlap and any(t in norm for t in _QTY_TRIGGERS):
            return ParsedUserTurn(
                action="cart_qty",
                items=parsed_items,
                preferred_merchant=preferred_merchant,
                normalized_text=norm,
                raw_text=raw,
                prompt_injection_detected=inj_detected,
            )

        # Explicit REPLACE / CORRECTION ("I forgot. Me need white bread, not black", "instead of black", etc.)
        has_replace_cue = (
            bool(remove_targets)
            or any(sp.excluded_modifiers for sp in parsed_items)
            or any(t in norm for t in _REPLACE_TRIGGERS)
        )
        # Also if basket has >= 2 items and user modifies just 1 overlapping product (e.g. had [black bread, water], says "I need white bread")
        if has_replace_cue or (len(active) >= 2 and overlap and len(parsed_items) < len(active)):
            return ParsedUserTurn(
                action="cart_replace",
                items=parsed_items,
                remove_targets=list(dict.fromkeys([*remove_targets, *overlap])),
                preferred_merchant=preferred_merchant,
                global_price_pref=global_price_pref,
                normalized_text=norm,
                raw_text=raw,
                prompt_injection_detected=inj_detected,
            )

    return ParsedUserTurn(
        action="shop_new",
        items=parsed_items,
        remove_targets=remove_targets,
        preferred_merchant=preferred_merchant,
        global_price_pref=global_price_pref,
        normalized_text=norm,
        raw_text=raw,
        prompt_injection_detected=inj_detected,
    )


def apply_turn_to_specs(
    current_specs: list[RequestedItemSpec],
    turn: ParsedUserTurn,
) -> list[RequestedItemSpec]:
    """Compute the updated desired shopping list from previous active specs + parsed turn."""
    if turn.action == "shop_new":
        return list(turn.items)

    specs = [
        RequestedItemSpec(
            query=s.query,
            base_product=s.base_product,
            quantity=s.quantity,
            price_pref=s.price_pref,
            required_modifiers=list(s.required_modifiers),
            excluded_modifiers=list(s.excluded_modifiers),
            original_phrase=s.original_phrase,
        )
        for s in current_specs
    ]

    if turn.action == "cart_remove":
        rem = set(turn.remove_targets)
        return [s for s in specs if s.base_product not in rem and s.query not in rem]

    if turn.action == "cart_add":
        by_base = {s.base_product: idx for idx, s in enumerate(specs)}
        for new_it in turn.items:
            if new_it.base_product in by_base:
                idx = by_base[new_it.base_product]
                specs[idx] = RequestedItemSpec(
                    query=new_it.query if new_it.required_modifiers else specs[idx].query,
                    base_product=new_it.base_product,
                    quantity=min(specs[idx].quantity + new_it.quantity, MAX_ITEM_QTY),
                    price_pref=new_it.price_pref if new_it.price_pref != "default" else specs[idx].price_pref,
                    required_modifiers=new_it.required_modifiers or specs[idx].required_modifiers,
                    excluded_modifiers=new_it.excluded_modifiers or specs[idx].excluded_modifiers,
                    original_phrase=new_it.original_phrase,
                )
            else:
                specs.append(new_it)
                by_base[new_it.base_product] = len(specs) - 1
        return specs

    if turn.action == "cart_qty":
        by_base = {s.base_product: idx for idx, s in enumerate(specs)}
        for upd in turn.items:
            if upd.base_product in by_base:
                specs[by_base[upd.base_product]].quantity = max(1, min(upd.quantity, MAX_ITEM_QTY))
            elif len(specs) == 1:
                specs[0].quantity = max(1, min(upd.quantity, MAX_ITEM_QTY))
        return specs

    if turn.action == "cart_replace":
        # Store-only switch: keep all specs
        if turn.items == current_specs and not turn.remove_targets:
            return specs
        rem = set(turn.remove_targets) | {it.base_product for it in turn.items}
        # Replace in-place if a matching base_product exists so item order stays intuitive
        replaced_bases: set[str] = set()
        new_by_base = {it.base_product: it for it in turn.items}
        out: list[RequestedItemSpec] = []
        for s in specs:
            if s.base_product in new_by_base:
                rep = new_by_base[s.base_product]
                # Preserve quantity unless user explicitly gave a different qty > 1
                if rep.quantity == 1 and s.quantity > 1:
                    rep = RequestedItemSpec(
                        query=rep.query,
                        base_product=rep.base_product,
                        quantity=s.quantity,
                        price_pref=rep.price_pref,
                        required_modifiers=list(rep.required_modifiers),
                        excluded_modifiers=list(rep.excluded_modifiers),
                        original_phrase=rep.original_phrase,
                    )
                out.append(rep)
                replaced_bases.add(s.base_product)
            elif s.base_product in rem:
                # Dropped because replaced by a different base product (e.g. change bread to cheese)
                continue
            else:
                out.append(s)
        for it in turn.items:
            if it.base_product not in replaced_bases:
                out.append(it)
        return out

    return specs
