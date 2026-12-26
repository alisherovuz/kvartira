"""Turns a rental post (Uzbek Latin, Uzbek Cyrillic or Russian) into fields.

Plain rules only. Anything the rules cannot read stays None, so it is shown
as "unknown" instead of being guessed.
"""
import re
import unicodedata
from dataclasses import dataclass, field

DISTRICTS = {
    "Bektemir": r"bektemir|бектемир",
    "Chilonzor": r"ch[ie]l[ao]n[zs][ao]r|chilanzar|chilonzr|чил[ао]н[зс][ао]р",
    "Mirobod": r"mir[ao]b[ao]d|мир[ао]б[ао]д",
    "Mirzo Ulug'bek": r"(?:mirzo|\bm)[\s\-.]*ulu[gq]'?\s?bek|м\.?\s?улугбек|мирзо[\s\-]*улу[гғ]бек|м[\s\-/]*у(?:лугбек)?\s*район",
    "Olmazor": r"[oa]lm[ao]z[ao]r|[оа]лм[ао]з[ао]р",
    "Sergeli": r"serg[ie]li|sirg'?ali|серг[еи]ли|сергелийск|сирғали",
    "Shayxontohur": r"sha[yi](?:x|h|kh)[ao]n?t[ao](?:x|h|kh)?[uoi]r|ша[йи][хҳ][ао]н?т[ао][хҳ]?[уи]р",
    "Uchtepa": r"uch[\s\-]?tep[ao]|уч[\s\-]?теп",
    "Yakkasaroy": r"yak[k]?a[\s-]?sar[oa][yi]|яккасар[ао]й",
    "Yangihayot": r"yangi[\s-]?(?:h|x|kh)ay[oa]t|янги[\s-]?[хҳ]а[её]т",
    "Yashnobod": r"yashn[ao]b[ao]d|яшн[ао]б[ао]д",
    "Yunusobod": r"yunus[ao]b[ao]d|yunusbad|юнус[ао]б[ао]д",
}
DISTRICTS = {k: re.compile(v) for k, v in DISTRICTS.items()}

# Well known places, used only when a post names no district. A place can be near a border, so it is a hint.
LANDMARKS = {
    "Shayxontohur": re.compile(
        r"chors?u\b|чорсу|samar[qk]and\s*darvoza|самар[қк]анд\s*дарвоза|g'?afur\s*g'?ulom|[ғг]афур\s*[ғг]ул[оя]м|tinchlik|тинчлик"
        r"|xalqlar\s*do'?stligi|дружб\w*\s*народов|milliy\s*bog|милли[йи]\s*бо[ғг]|ko'?kcha|к[ўу]кча|sebzor|себзор|labzak|лабзак"
        r"|tashkent\s*city|toshkent\s*siti|ташкент\s*сити|ibn\s*sino|ибн\s*сино"),
}

OPERATORS = "20|33|50|55|61|62|65|66|67|69|70|71|73|74|75|76|77|78|79|87|88|90|91|93|94|95|97|98|99"
PHONE = re.compile(
    rf"(?<![\d])(?:\+?\s?998)?[\s\-().]*({OPERATORS})[\s\-().]*(\d{{3}})[\s\-.]*(\d{{2}})[\s\-.]*(\d{{2}})(?!\d)")

ROOM = r"(?:x[oо]na|hon[ao]|хона|хoна|комн|ком\b|ком\.|к\.?\s?кв|room|bedroom|bdrm|br\b)"
RE_ROOMS = re.compile(rf"(?<![\d/|])([1-9])\s*(?:[-–]?\s*(?:ta|та|х|x|ти|и|я))?[\s\-–.]*{ROOM}")
RE_ROOMS_LABEL = re.compile(r"(?:xonalar\w*|xona(?:\s?soni)?|хоналар\w*|хона|комнат\w*|количество комнат|rooms?|bedrooms?)\s*[:\-–]\s*([1-9])(?!\d|\s*/)")
RE_TRIPLE = re.compile(r"(?<![\d/|.])([1-9])\s*[/|\\]\s*(\d{1,2})\s*[/|\\]\s*(\d{1,2})(?![\d/|])")
RE_FLOOR = re.compile(r"(?<![\d/|])(\d{1,2})\s*[/|\\]\s*(\d{1,2})(?![\d/|])")

NUM = r"(\d{1,3}(?:[ .,]\d{3})+|\d+(?:[.,]\d+)?)"
RE_USD = re.compile(rf"\$\s*{NUM}|{NUM}\s*(?:\$|у\.?\s?е|y\.?\s?e\b|usd|dollar|доллар)")
RE_MLN = re.compile(rf"{NUM}\s*(?:mln|млн|million|миллион|mil\b|милл?\b)")
RE_MING = re.compile(rf"{NUM}\s*(?:ming|минг|тыс)")
RE_SUM = re.compile(rf"{NUM}\s*(?:so'?m|sum|сум|сўм|uzs)")
RE_RANGE = re.compile(r"(?:\$\s*\d{2,4}\s*[-–—]\s*\$?\s*\d{2,4}|\d{2,4}\s*\$?\s*[-–—]\s*\$?\s*\d{2,4}\s*(?:\$|usd|dollar|доллар))")
RE_BIG = re.compile(r"(?<!\d)(\d{1,2}(?:[ .,]\d{3}){2}|\d{3}[ .,]\d{3}|\d{6,8})(?!\d)")
RE_PRICE_LINE = re.compile(r"narx|narh|нарх|цена|оплат|to'?lov|тўлов|тулов|ijara haqi|стоимост|price|rent\b|аренда\s*:")
RE_DEPOSIT = re.compile(r"(?:depozit|deposit|депозит|zaklad|заклад|залог|predoplat|предоплат|komissiya|commission|комиссия|makler\s*(?:haqi|xizmati))\s*[:=–-]?\s*(?:\$\s*)?\d[\d., ]*(?:\$|usd|dollar|so'?m|сум|млн|mln|ming|тыс|%)?")

RE_PER_PERSON = re.compile(
    r"(?:kishi|odam)\s?boshi|(?:киши|одам)\s?боши|(?:1|bir)\s*(?:ta\s*)?(?:kishi|odam|qiz|bola|talaba)\w*\s*(?:uchun|ga\b(?!\s*ham)|dan)"
    r"|(?:kishi|odam)(?:ga|dan|siga)\b(?!\s*ham)|har\s?bir(?:iga|\s*(?:kishi|qiz|bola|odam))|одам(?:га|дан)|киши(?:га|дан)"
    r"|с\s*чел|за\s*(?:одного\s*)?чел|на\s*чел|по\s*чел|per\s*person|/\s*person")
RE_SHARED = re.compile(
    r"sherik|шерик|подселен|1\s*ta\s*xona(?:si)?\s*beriladi|bitta\s*xona(?:si)?\s*beriladi|xozayka(?:li|lik)"
    r"|roommate|flatmate|shared\s+(?:room|flat)|койко.?мест|hozyayka?li|xo'?jayin\s*bilan|с\s*хозяйкой|qizlar\s*(?:bilan|bn|yoniga)|yoniga\s*(?:qiz|bola)"
    r"|\d\s*(?:ta|та)\s*(?:qiz|bola|yigit|киз|қиз|бола)\w*\s*(?:kerak|керак|olinadi)")

RE_SKIP = {
    "wanted": re.compile(
        r"(?:kvartira|uy|xona|joy|квартира|уй)\s*(?:kerak|керак)\b(?!\s*(?:bo'?lsa|бўлса|булса))"
        r"|izlayap|qidiryap|qidirayap|излаяп|қидир|кидиряп|\bсниму\b|ищу\s|ищем\s|looking\s+for|wanted\s+apartment"),
    "sale": re.compile(r"sotiladi|sotuvda|сотилади|прода[её]т|продам|ipoteka|ипотек|for\s+sale"),
    "rented": re.compile(r"ijaraga\s*berildi\b|ижарага\s*берилди\b|topshirildi\b|топширилди\b|band\s*bo'?ldi|банд\s*б[ўу]лди"
                         r"|квартира\s*сдана|уже\s*сдан|\bсдали\b|already\s+rented|no\s+longer\s+available"),
    "daily": re.compile(r"kunlik|sutkalik|кунлик|суткал|посуточ|на\s*сутки|суточн|per\s+day|daily\s+rent"),
}
RE_RENT = re.compile(r"ijara|ижара|arenda|аренд|сда[юёме]|сдаётся|beriladi|берилади|kvartira|квартир|xona|хона|комнат"
                     r"|apartment|flat\b|for\s+rent|bedroom|(?<!\d)[1-9]\s*[/|]\s*\d{1,2}\s*[/|]\s*\d{1,2}")

# "sotilmaydi", "kunlik emas", "не продается": the post says it is NOT that, so do not drop it
RE_NOT_SKIP = re.compile(r"(?:kunlik|sutkalik|кунлик|суткалик)\w*(?:ga|га)?\s*(?:emas|берилмайди|berilmaydi|эмас)"
                         r"|не\s*(?:прода[её]тся|посуточн\w*|на\s*сутки)|(?:sotuvda|сотувда)\s*(?:emas|эмас)")
WORD_ROOMS = {"bir": 1, "ikki": 2, "uch": 3, "to'rt": 4, "besh": 5, "бир": 1, "икки": 2, "уч": 3, "тўрт": 4, "турт": 4,
              "беш": 5, "одно": 1, "двух": 2, "трех": 3, "трёх": 3, "четырех": 4, "четырёх": 4}
RE_WORD_ROOMS = re.compile(rf"\b({'|'.join(WORD_ROOMS)})\s*-?\s*(?:xonali|хонали|комнатн)")
QAVAT = r"\s*-?\s*(?:chi\s*|чи\s*|й\s*|ый\s*)?(?:qavat|etaj|қават|кават|этаж)"
RE_FLOOR_OF = (
    (re.compile(rf"(?<!\d)(\d{{1,2}}){QAVAT}\w*\s*(?:из|/)\s*(\d{{1,2}})(?!\d)"), (1, 2)),
    (re.compile(rf"(?<!\d)(\d{{1,2}}){QAVAT}(?:li|ли)\w*\W+(?:\w+\W+){{0,2}}?(\d{{1,2}}){QAVAT}"), (2, 1)),
)

NEG = r"(?:yo'?q|йук|йўқ|\bnet\b|нет|olinmaydi|emas|эмас|(?<!\d)0\s?%|без|bez|siz\b|сиз\b)"
RE_FEE = re.compile(
    r"(?:makler|маклер|rielt|realtor|риелт|риэлт|xizmat|хизмат|komiss|комисс|услуг|agent|агент|vositachi|посредник)"
    r"[^\n]{0,35}?(?:\d{2,3}\s?(?:%|foiz|фоиз|процент)|haqi|хаки|ҳақи)"
    r"|(?:komiss|комисс|(?:makler|маклер)\w*\s*(?:xizmat|хизмат))\w*\s*(?:bor|бор|есть)\b"
    r"|(?:\d{2,3}\s?(?:%|foiz|фоиз|процент))[^\n]{0,25}"
    r"(?:makler|маклер|rielt|риелт|риэлт|xizmat|хизмат|komiss|комисс|услуг)")
RE_CLAIM_OWNER = re.compile(
    r"makler\s?siz|маклер\s?сиз|bez\s*(?:makler|posred)|без\s*(?:маклер|посредн|риелт|риэлт|комисс)"
    r"|egasi(?:dan)?\b|эгаси|xo'?jayin(?:i)?dan|собственник|от\s*хозяина|makler\w*\s*(?:xizmati\s*)?yo'?q")

AUDIENCE = {
    "family": re.compile(r"\boila|оила|семь|семей"),
    "girls": re.compile(r"\bqiz|ayol|қиз|киз(?:лар|га)|а[её]л|девуш|девоч|женщин"),
    "boys": re.compile(r"\bbola(?:lar|ga)|yigit|erkak|болалар|йигит|парн|мальчик|мужчин"),
    "students": re.compile(r"talaba|student|талаба|студент"),
    "foreigners": re.compile(r"inostran|иностран|chet\s*el"),
}


@dataclass
class Listing:
    skip: str | None = None          # wanted / sale / daily / not_rental
    district: str | None = None
    rooms: int | None = None
    floor: str | None = None         # "3/9"
    price_uzs: int | None = None
    price_text: str | None = None
    per_person: bool = False
    shared: bool = False
    phones: list = field(default_factory=list)
    audience: list = field(default_factory=list)
    fee_mentioned: bool = False
    claims_owner: bool = False


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)               # fancy bold letters -> normal
    text = re.sub("[\ufe0f\u20e3\u200b-\u200f\u2060]", "", text)  # keycap digits, invisible marks
    text = re.sub("[\u02bb\u02bc\u2018\u2019\u0060\u00b4]", "'", text)
    text = text.replace("\u00a0", " ").lower()
    latin_to_cyr = str.maketrans({"a":"а","c":"с","e":"е","o":"о","p":"р","x":"х","y":"у","k":"к","m":"м","t":"т","b":"в","h":"н"})
    cyr_to_latin = str.maketrans({"а":"a","с":"c","е":"e","о":"o","р":"p","х":"x","у":"y","к":"k","м":"m","т":"t","в":"b","н":"h"})
    def mixed(match):
        word = match[0]
        latin = len(re.findall(r"[a-z]", word))
        cyr = len(re.findall(r"[а-яёқғўҳ]", word))
        if latin and cyr:
            if latin >= cyr:
                return word.translate(cyr_to_latin)
            return word.translate(latin_to_cyr)
        return word
    text = re.sub(r"[a-zа-яёқғўҳ]+", mixed, text)
    return re.sub(r"[*_~]+", "", text)


def landmark(text: str) -> str | None:
    """The district of a well known place in the text, if it points to exactly one district."""
    t = normalise(text)
    hits = [name for name, rx in LANDMARKS.items() if rx.search(t)]
    return hits[0] if len(hits) == 1 else None


def contact(text: str) -> str | None:
    """The @username to write to, skipping the channel's own "place an ad" lines."""
    for line in normalise(text).splitlines():
        if not re.search(r"e'?lon|kanal|reklama|guruh|obuna|эълон|канал|реклам|объявл|группа|гурух|bot\b", line):
            m = re.search(r"(?<![\w/.])@([a-z]\w{4,31})", line)
            if m:
                return "@" + m[1]
    return None


def _num(raw: str) -> float:
    raw = raw.strip()
    if re.fullmatch(r"\d{1,3}(?:[ .,]\d{3})+", raw):
        return float(re.sub(r"[ .,]", "", raw))
    return float(raw.replace(",", "."))


def _price(chunk: str, usd_rate: float):
    """Returns (so'm per month, text as written) for the first believable price."""
    found = []
    for rx, mult in ((RE_USD, usd_rate), (RE_MLN, 1e6), (RE_MING, 1e3), (RE_SUM, 1), (RE_BIG, 1)):
        for m in rx.finditer(chunk):
            value = _num(next(g for g in m.groups() if g)) * mult
            if 200_000 <= value <= 150_000_000:
                found.append((m.start(), int(value), m.group(0).strip()))
    if not found:
        return None, None
    _, value, raw = min(found)
    return value, raw


def parse(text: str, usd_rate: float = 12_700) -> Listing:
    t = normalise(text)
    out = Listing()

    offered = RE_NOT_SKIP.sub(" ", t)
    for reason, rx in RE_SKIP.items():
        if rx.search(offered):
            out.skip = reason
            return out
    if not RE_RENT.search(t):
        out.skip = "not_rental"
        return out

    seen = []
    for m in PHONE.finditer(t):
        number = "+998" + "".join(m.groups())
        if number not in seen:
            seen.append(number)
    out.phones = seen
    body = PHONE.sub(" ", t)

    # The address line is the best evidence; otherwise accept one clear district.
    address = "\n".join(l for l in body.splitlines()
                        if re.search(r"manzil|манзил|адрес|tuman|туман|район|p-н|р-н", l))
    for chunk in (address, body):
        hits = [name for name, rx in DISTRICTS.items() if rx.search(chunk)]
        if len(hits) == 1:
            out.district = hits[0]
            break

    triple = RE_TRIPLE.search(body)
    if triple and int(triple[2]) <= int(triple[3]):
        out.rooms, out.floor = int(triple[1]), f"{triple[2]}/{triple[3]}"
    else:
        room_hits = {int(m[1]) for rx in (RE_ROOMS_LABEL, RE_ROOMS) for m in rx.finditer(body)}
        room_hits.update(WORD_ROOMS[m[1]] for m in RE_WORD_ROOMS.finditer(body))
        if len(room_hits) == 1:
            out.rooms = next(iter(room_hits))
        for m in RE_FLOOR.finditer(body):
            if 1 <= int(m[1]) <= int(m[2]) and int(m[2]) > 1:
                out.floor = f"{m[1]}/{m[2]}"
                break
        for rx, (own, total) in RE_FLOOR_OF:
            m = rx.search(body)
            if m and not out.floor and 1 <= int(m[own]) <= int(m[total]):
                out.floor = f"{m[own]}/{m[total]}"

    # Keep the building's last digit out of a following price: "2/1/9 351$"
    # means $351, not $9,351. Parse rooms/floors first, then mask their notation.
    price_body = RE_TRIPLE.sub(" ", body)
    price_body = RE_FLOOR.sub(" ", price_body)
    lines = RE_DEPOSIT.sub(" ", price_body).splitlines()  # a deposit is not the rent
    chunks = [l for l in lines if RE_PRICE_LINE.search(l)]
    chunks.append("\n".join(lines))
    # Ranges are ambiguous (multiple flats, negotiable range, or two prices).
    # Do not silently interpret the upper/lower endpoint as the monthly price.
    for chunk in chunks:
        if RE_RANGE.search(chunk):
            break
        out.price_uzs, out.price_text = _price(chunk, usd_rate)
        if out.price_uzs:
            break

    out.per_person = bool(RE_PER_PERSON.search(body))
    out.shared = bool(RE_SHARED.search(body))
    out.audience = [k for k, rx in AUDIENCE.items() if rx.search(body)]
    out.claims_owner = bool(RE_CLAIM_OWNER.search(body))
    out.fee_mentioned = any(not re.search(NEG, m.group(0)) and
                            not re.match(rf"\s*[:\-–]?\s*{NEG}", body[m.end():m.end() + 15])
                            for m in RE_FEE.finditer(body))
    return out

