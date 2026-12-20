"""Подготовка текста к озвучке (edge-tts): чтобы диктор не «ломал» цифры, даты и названия мест.

edge-tts не пропускает свою разметку SSML (экранирует её), поэтому всё делаем в самом тексте:
  - числа, суммы, проценты, даты, годы, время — словами, в нужном падеже (по предлогу перед числом);
  - «4,4 млн» → «четыре целых четыре десятых миллиона», «2,5 тыс.» → «две с половиной тысячи»;
  - районы и города: латиница → кириллица для русского голоса, ударение (по желанию, stress_marks);
  - сокращения: «ул.» → «улица», «км/ч» → «километров в час», «№» → «номер»…
Язык — по голосу: ru-RU-* → русский, uz-UZ-* → узбекский.

Свои правки произношения — config.yaml → instagram.pronounce: {"как написано": "как читать"}.
В словаре «+» стоит ПОСЛЕ ударной гласной: «Юнусаба+д». С stress_marks: true плюс становится
знаком ударения (U+0301), иначе просто убирается.
"""
import re

ACUTE = "\u0301"

# ---------- места: корень → как читать (ударение «+» после гласной) ----------
# Корень меняется вместе с окончаниями: «Юнусабадском районе» → «Юнусаба́дском районе».
RU_PLACES = [
    # районы Ташкента (и узбекские написания кириллицей)
    ("Мирзо[- ]?Улугбек", "Мирзо-Улугбе+к"), ("Юнусабад", "Юнусаба+д"), ("Юнусобод", "Юнусаба+д"),
    ("Чиланзар", "Чиланза+р"), ("Чилонзор", "Чиланза+р"), ("Яшнабад", "Яшнаба+д"), ("Яшнобод", "Яшнаба+д"),
    ("Сергели", "Сергели+"), ("Яккасарай", "Яккасара+й"), ("Яккасарой", "Яккасара+й"),
    ("Шайхантахур", "Шайхантаху+р"), ("Шайхонтохур", "Шайхантаху+р"), ("Шайхантаур", "Шайхантаху+р"),
    ("Алмазар", "Алмаза+р"), ("Олмазор", "Алмаза+р"), ("Учтепинск", "Учтепи+нск"), ("Учтепа", "Учтепа+"),
    ("Бектемир", "Бектеми+р"), ("Мирабад", "Мираба+д"), ("Миробод", "Мираба+д"), ("Янгихаёт", "Янгихаёт"),
    # места Ташкента
    ("Чорсу", "Чорсу+"), ("Кукча", "Кукча+"), ("Бешагач", "Бешага+ч"), ("Минор", "Мино+р"),
    ("Ташкент[- ]Сити", "Ташке+нт Си+ти"), ("Ташкент", "Ташке+нт"), ("Чимган", "Чимга+н"), ("Чарвак", "Чарва+к"),
    ("Амира Тимура", "Ами+ра Тиму+ра"),
    # города и области
    ("Самарканд", "Самарка+нд"), ("Ферган", "Ферга+н"), ("Андижан", "Андижа+н"), ("Наманган", "Наманга+н"),
    ("Карши", "Карши+"), ("Нукус", "Нуку+с"), ("Термез", "Терме+з"), ("Ургенч", "Урге+нч"), ("Навои", "Навои+"),
    ("Джизак", "Джиза+к"), ("Гулистан", "Гулиста+н"), ("Чирчик", "Чирчи+к"), ("Ангрен", "Ангре+н"),
    ("Алмалык", "Алмалы+к"), ("Кашкадарь", "Кашкада+рь"), ("Сурхандарь", "Сурханда+рь"), ("Сырдарь", "Сырда+рь"),
    ("Хорезм", "Хоре+зм"), ("Каракалпакстан", "Каракалпакста+н"), ("Коканд", "Кока+нд"), ("Маргилан", "Маргила+н"),
    ("Шахрисабз", "Шахриса+бз"), ("Хива", "Хива+"), ("Бухарск", "Буха+рск"),
    # районы и города областей
    ("Касан", "Каса+н"), ("Денау", "Дена+у"), ("Байсун", "Байсу+н"), ("Шахрихан", "Шахриха+н"), ("Асака", "Аса+ка"),
    ("Зарафшан", "Зарафша+н"), ("Учкудук", "Учкуду+к"), ("Бекабад", "Бекаба+д"), ("Янгиюл", "Янгию+л"),
    ("Китаб", "Кита+б"), ("Гузар", "Гуза+р"), ("Шерабад", "Шераба+д"), ("Кунград", "Кунгра+д"),
    ("Ходжейли", "Ходжейли+"), ("Муйнак", "Муйна+к"), ("Ахангаран", "Ахангара+н"), ("Нурафшон", "Нурафшо+н"),
    ("Каттакурган", "Каттакурга+н"), ("Ургут", "Ургу+т"), ("Яккабаг", "Яккаба+г"), ("Зангиата", "Зангиата+"),
    ("Кибрай", "Кибра+й"), ("Паркент", "Парке+нт"), ("Бостанлык", "Бостанлы+к"), ("Газалкент", "Газалке+нт"),
    ("Галляарал", "Галляара+л"), ("Пахтакор", "Пахтако+р"), ("Кувасай", "Кува+сай"),
]
# Слова, где ударение падает на окончание — только целиком
RU_WORDS = {"Бухара": "Бухара+", "Бухары": "Бухары+", "Бухаре": "Бухаре+", "Бухару": "Бухару+",
            "Хивы": "Хивы+", "Хиве": "Хиве+"}
# Узбекская латиница и бренды внутри русского текста → как читать русскому диктору
RU_LATIN = [
    ("Mirzo Ulug['ʻ’`]?bek", "Мирзо-Улугбе+к"), ("Yunusobod", "Юнусаба+д"), ("Chilonzor", "Чиланза+р"),
    ("Yashnobod", "Яшнаба+д"), ("Sergeli", "Сергели+"), ("Yakkasaroy", "Яккасара+й"),
    ("Shayxontohur", "Шайхантаху+р"), ("Olmazor", "Алмаза+р"), ("Uchtepa", "Учтепа+"), ("Bektemir", "Бектеми+р"),
    ("Mirobod", "Мираба+д"), ("Yangihayot", "Янгихаёт"), ("Toshkent", "Ташке+нт"), ("Tashkent City", "Ташке+нт Си+ти"),
    ("Samarqand", "Самарка+нд"), ("Buxoro", "Бухара+"), ("Farg['ʻ’`]?ona", "Ферга+на"), ("Andijon", "Андижа+н"),
    ("Namangan", "Наманга+н"), ("Qarshi", "Карши+"), ("Nukus", "Нуку+с"), ("Termiz", "Терме+з"),
    ("Urganch", "Урге+нч"), ("Navoiy", "Навои+"), ("Jizzax", "Джиза+к"), ("Guliston", "Гулиста+н"), ("Xiva", "Хива+"),
    ("Uzbekistan Airways", "Узбекиста+н Э+йрвэйз"), ("Humo Air", "Хумо+ Э+йр"), ("Humo", "Хумо+"),
    ("Silk Avia", "Си+лк А+виа"), ("Qanot Sharq", "Кано+т Ша+рк"), ("Uzcard", "Узка+рд"), ("Payme", "Пэ+йми"),
    ("Click", "Кли+к"), ("Uzum", "Узу+м"), ("Yandex Go", "Я+ндекс Гоу"), ("MyTaxi", "Май Такси+"), ("BRT", "Би-Ар-Ти+"),
]
UZ_PLACES = [("Tashkent", "Toshkent"), ("Ташкент", "Toshkent")]

RU_ABBR = [
    (r"\bул\.\s*", "улица "), (r"\bр-н\b\.?", "район"), (r"\bр-не\b", "районе"), (r"\bр-на\b", "района"),
    (r"\bобл\.", "области"), (r"\bт\.\s?е\.", "то есть"), (r"\bт\.\s?д\.", "так далее"), (r"\bт\.\s?п\.", "тому подобное"),
    (r"\bг\.\s*(?=[А-ЯЁ])", "город "), (r"\bим\.\s*", "имени "), (r"\bпр-т\b\.?", "проспект"),
    (r"\bкв\.\s?м\b\.?", "м²"), (r"№\s*", "номер "), (r"\bЦБ\b", "Центробанк"), (r"\bЖК\b", "жилой комплекс"),
    (r"\bМВД\b", "эм-вэ-дэ"), (r"\bГУВД\b", "гэ-у-вэ-дэ"), (r"\bГАИ\b", "гаи"), (r"\bДТП\b", "дэ-тэ-пэ"),
]
UZ_ABBR = [(r"\bBHM\b", "bazaviy hisoblash miqdori"), (r"\bmln\b\.?", "million"), (r"\bmlrd\b\.?", "milliard"), (r"\bming\b", "ming"),
           (r"\bkm\b", "kilometr"), (r"\bkg\b", "kilogramm"), (r"\bsh\.\s*", "shahri "), (r"\bva h\.k\.", "va hokazo"),
           (r"№\s*", "raqam ")]

# ---------- русские числительные ----------
_U = {"m": ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"],
      "gen": ["ноля", "одного", "двух", "трёх", "четырёх", "пяти", "шести", "семи", "восьми", "девяти"]}
_TEEN = ["десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать",
         "семнадцать", "восемнадцать", "девятнадцать"]
_TEEN_G = [w[:-1] + "и" for w in _TEEN]
_TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
_TENS_G = ["", "", "двадцати", "тридцати", "сорока", "пятидесяти", "шестидесяти", "семидесяти", "восьмидесяти",
           "девяноста"]
_HUND = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
_HUND_G = ["", "ста", "двухсот", "трёхсот", "четырёхсот", "пятисот", "шестисот", "семисот", "восьмисот", "девятисот"]
_SCALES = [(10 ** 9, "f0", ("миллиард", "миллиарда", "миллиардов"), ("миллиарда", "миллиардов", "миллиардов")),
           (10 ** 6, "m", ("миллион", "миллиона", "миллионов"), ("миллиона", "миллионов", "миллионов")),
           (10 ** 3, "f", ("тысяча", "тысячи", "тысяч"), ("тысячи", "тысяч", "тысяч"))]


def plural(n, forms):
    """forms = (1, 2–4, 5+): 1 процент, 2 процента, 5 процентов."""
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def _below1000(n, case="nom", gender="m"):
    out = []
    h, r = divmod(n, 100)
    if h:
        out.append((_HUND_G if case == "gen" else _HUND)[h])
    if 10 <= r <= 19:
        out.append((_TEEN_G if case == "gen" else _TEEN)[r - 10])
    else:
        t, u = divmod(r, 10)
        if t:
            out.append((_TENS_G if case == "gen" else _TENS)[t])
        if u:
            if case == "gen":
                out.append("одной" if (u == 1 and gender == "f") else _U["gen"][u])
            elif u in (1, 2) and gender == "f":
                out.append("одна" if u == 1 else "две")
            elif u == 1 and gender == "n":
                out.append("одно")
            else:
                out.append(_U["m"][u])
    return out


def cardinal(n, case="nom", gender="m"):
    """Число словами: case — nom (именительный/винительный) или gen (родительный); gender — m/f/n."""
    n = int(n)
    if n == 0:
        return "ноль" if case == "nom" else "ноля"
    if n < 0:
        return "минус " + cardinal(-n, case, gender)
    if n >= 10 ** 12:
        return str(n)
    out = []
    for size, g, nom, gen in _SCALES:
        k, n = divmod(n, size)
        if k:
            if not (k == 1 and not out):  # «тысяча шестьсот», а не «одна тысяча шестьсот»
                out += _below1000(k, case, "f" if g == "f" else "m")
            out.append(plural(k, gen if case == "gen" else nom))
    if n:
        out += _below1000(n, case, gender)
    return " ".join(out)


# порядковые: основа + тип склонения (h — твёрдое -ый/-ой, t — «третий»)
_ORD = {1: "перв", 2: "втор", 3: "трет", 4: "четвёрт", 5: "пят", 6: "шест", 7: "седьм", 8: "восьм", 9: "девят",
        10: "десят", 11: "одиннадцат", 12: "двенадцат", 13: "тринадцат", 14: "четырнадцат", 15: "пятнадцат",
        16: "шестнадцат", 17: "семнадцат", 18: "восемнадцат", 19: "девятнадцат", 20: "двадцат", 30: "тридцат",
        40: "сороков", 50: "пятидесят", 60: "шестидесят", 70: "семидесят", 80: "восьмидесят", 90: "девяност",
        100: "сот"}
_END = {"nom_m": ("ый", "ий"), "nom_f": ("ая", "ья"), "nom_n": ("ое", "ье"), "gen": ("ого", "ьего"),
        "dat": ("ому", "ьему"), "prep": ("ом", "ьем"), "pl": ("ых", "ьих"), "ins": ("ым", "ьим")}
_STRESSED_OJ = {2, 6, 7, 8, 40}


def _ord_word(n, form):
    stem = _ORD[n]
    if n == 3:
        return stem + _END[form][1]
    end = _END[form][0]
    if form == "nom_m" and n in _STRESSED_OJ:
        end = "ой"
    return stem + end


def ordinal(n, form="gen"):
    """Порядковое: 1 → «первого» (form: nom_m, nom_f, nom_n, gen, dat, prep, pl, ins)."""
    n = int(n)
    if n <= 0 or n >= 10000:
        return str(n)
    if n in _ORD:
        return _ord_word(n, form)
    big, last = (n // 100) * 100, n % 100
    if n >= 1000 and last == 0 and n % 1000 == 0:
        k = n // 1000
        pre = {1: "", 2: "двух", 3: "трёх", 4: "четырёх", 5: "пяти"}.get(k)
        if pre is None:
            return str(n)
        return pre + "тысячн" + _END[form][0]
    if last == 0:  # 200, 300… — редкость, читаем количественным
        return cardinal(n)
    head = cardinal(big) + " " if big else ""
    if last in _ORD:
        return head + _ord_word(last, form)
    t, u = divmod(last, 10)
    return head + _TENS[t] + " " + _ord_word(u, form)


MONTHS_RU = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
GEN_PREP = {"до", "от", "с", "со", "из", "около", "свыше", "более", "менее", "больше", "меньше", "после", "для",
            "без", "у", "против", "порядка", "вместо", "кроме", "среди", "ради", "возле"}
DAT_PREP = {"к", "ко", "по"}
FEM = ("тысяч", "недел", "минут", "секунд", "станци", "улиц", "школ", "семь", "семей", "машин", "квартир", "книг",
       "тонн", "единиц", "позици", "строк", "причин", "услуг", "больниц", "смен", "пар", "поездк", "заявк", "компани",
       "площадк", "линии", "линий", "линия", "категори", "группы", "групп", "ночь", "ночи", "ночей", "женщин",
       "девочк", "семьи", "статьи", "стать", "выплат", "льгот", "камер", "точк", "остановк", "дорог", "трасс")
NEUT = ("мест", "место", "окно", "окон", "кафе", "метро", "такси", "колес", "здани", "предприяти", "дел")
UNITS = [  # (шаблон после числа, формы им. п., формы род. п., род)
    (r"км/ч", ("километр в час", "километра в час", "километров в час"),
     ("километра в час", "километров в час", "километров в час"), "m"),
    (r"кВт[·*.]?ч", ("киловатт-час", "киловатт-часа", "киловатт-часов"),
     ("киловатт-часа", "киловатт-часов", "киловатт-часов"), "m"),
    (r"км", ("километр", "километра", "километров"), ("километра", "километров", "километров"), "m"),
    (r"кг", ("килограмм", "килограмма", "килограммов"), ("килограмма", "килограммов", "килограммов"), "m"),
    (r"м²", ("квадратный метр", "квадратных метра", "квадратных метров"),
     ("квадратного метра", "квадратных метров", "квадратных метров"), "m"),
    (r"га", ("гектар", "гектара", "гектаров"), ("гектара", "гектаров", "гектаров"), "m"),
    (r"т", ("тонна", "тонны", "тонн"), ("тонны", "тонн", "тонн"), "f"),
    (r"°\s?C|°С|°", ("градус", "градуса", "градусов"), ("градуса", "градусов", "градусов"), "m"),
    (r"%", ("процент", "процента", "процентов"), ("процента", "процентов", "процентов"), "m"),
    (r"\$", ("доллар", "доллара", "долларов"), ("доллара", "долларов", "долларов"), "m"),
    (r"€", ("евро", "евро", "евро"), ("евро", "евро", "евро"), "n"),
    (r"млрд\.?", ("миллиард", "миллиарда", "миллиардов"), ("миллиарда", "миллиардов", "миллиардов"), "m"),
    (r"млн\.?", ("миллион", "миллиона", "миллионов"), ("миллиона", "миллионов", "миллионов"), "m"),
    (r"тыс\.?", ("тысяча", "тысячи", "тысяч"), ("тысячи", "тысяч", "тысяч"), "f"),
    (r"БРВ", ("базовая расчётная величина", "базовые расчётные величины", "базовых расчётных величин"),
     ("базовой расчётной величины", "базовых расчётных величин", "базовых расчётных величин"), "f"),
]
SCALE_WORD = re.compile(r"^(тысяч|миллион|миллиард)")


def _gender_of(next_word):
    w = (next_word or "").lower()
    if w.startswith(FEM):
        return "f"
    if w.startswith(NEUT):
        return "n"
    return "m"


def _case_of(prev_word):
    p = (prev_word or "").lower()
    return "gen" if p in GEN_PREP else "nom"


def _decimal_ru(whole, frac, case, gender):
    """4,4 → «четыре целых четыре десятых»; 2,5 → «две с половиной»; 1,5 → «полторы»."""
    whole, frac = int(whole), frac.rstrip("0")
    if not frac:
        return cardinal(whole, case, gender)
    if frac == "5":
        if whole == 1 and case == "nom":
            return "полторы" if gender == "f" else "полтора"
        return cardinal(whole, case, gender) + " с половиной"
    denom = {1: ("десятая", "десятых"), 2: ("сотая", "сотых"), 3: ("тысячная", "тысячных")}.get(len(frac))
    if not denom:
        return f"{whole} запятая {frac}"
    f = int(frac)
    if case == "gen":
        return (f"{cardinal(whole, 'gen', 'f')} {'целой' if whole % 10 == 1 and whole % 100 != 11 else 'целых'} "
                f"{cardinal(f, 'gen', 'f')} {'десятой сотой тысячной'.split()[len(frac) - 1] if f % 10 == 1 and f % 100 != 11 else denom[1]}")
    return (f"{cardinal(whole, 'nom', 'f')} {plural(whole, ('целая', 'целых', 'целых'))} "
            f"{cardinal(f, 'nom', 'f')} {denom[0] if f % 10 == 1 and f % 100 != 11 else denom[1]}")


_NUM = r"(\d+(?:[.,]\d+)?)"


def _expand_scale(m):
    whole, frac, unit = m.group(1), m.group(2), m.group(3)
    size = 10 ** 9 if unit.startswith(("млрд", "миллиард")) else 10 ** 6 if unit.startswith(("млн", "миллион")) \
        else 1000
    if size == 1000 and frac.rstrip("0") == "5":
        return m.group(0)  # «две с половиной тысячи» — так и говорят
    return str(int(whole) * size + int(frac.ljust(3, "0")[:3]) * size // 1000)


def _ru_numbers(text):
    t = text
    # пробелы-разделители тысяч: «1 620 000» → «1620000»
    t = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", t)
    t = re.sub(r"[–—]", "-", t)
    # суммы как говорят люди: «4,4 млн» → «4400000» → «четыре миллиона четыреста тысяч»;
    # «2,5 тысячи» оставляем «две с половиной тысячи», «1,2 тыс.» → «тысяча двести»
    t = re.sub(r"(\d+)[.,](\d{1,3})\s*(млрд\.?|млн\.?|миллиард\w*|миллион\w*|тыс\.?|тысяч\w*)(?![А-Яа-яЁё])",
               _expand_scale, t)
    # валюта перед числом: «$100» → «100 $»
    t = re.sub(r"([$€])\s?" + _NUM, r"\2 \1", t)

    # даты-диапазоны: «15-17 декабря» → «с пятнадцатого по семнадцатое декабря»
    def drange(m):
        prev = (m.group(1) or "").strip()
        lead = "" if prev.lower() in ("с", "со") else (prev + " " if prev else "")
        return f"{lead}с {ordinal(m.group(2), 'gen')} по {ordinal(m.group(3), 'nom_n')} {m.group(4)}"
    t = re.sub(r"(?:(\b[А-Яа-яЁё]+)\s+)?\b(\d{1,2})\s*-\s*(\d{1,2})\s+(" + MONTHS_RU + r")", drange, t)

    # даты: «с 1 января» → «с первого января», «к 5 марта» → «к пятому марта», «на 3 мая» → «на третье мая»
    def date(m):
        prev, n, month = m.group(1), m.group(2), m.group(4)
        p = (prev or "").lower()
        form = "dat" if p in ("к", "ко") else "nom_n" if p in ("на", "по") else "gen"
        return (prev + " " if prev else "") + ordinal(n, form) + " " + month
    t = re.sub(r"(?:(\b[А-Яа-яЁё]+)\s+)?\b(\d{1,2})(-го)?\s+(" + MONTHS_RU + r")", date, t)

    # годы: «в 2026 году» → «в две тысячи двадцать шестом году»
    def year(m):
        n, word = m.group(1), m.group(2)
        form = {"год": "nom_m", "года": "gen", "году": "prep", "годом": "ins", "г.": "gen", "г": "gen"}[word]
        return ordinal(n, form) + " " + ("года" if word in ("г.", "г") else word)
    t = re.sub(r"\b(1\d{3}|20\d{2})\s*(году|годом|года|год|г\.|г)(?![А-Яа-яЁё])", year, t)
    # «2026-2027 учебный год» и голые годы не трогаем — их нормально читает сам диктор

    # время: «в 8:00» → «в восемь ноль-ноль», «с 9:00 до 18:00» → «с девяти до восемнадцати»
    def clock(m):
        prev, h, mi = m.group(1), int(m.group(2)), int(m.group(3))
        case = _case_of(prev)
        hh = cardinal(h, case)
        if mi == 0:
            tail = "" if case == "gen" else " ноль-ноль"
        elif mi < 10:
            tail = " ноль " + cardinal(mi, case, "f")
        else:
            tail = " " + cardinal(mi, case, "f")
        return (prev + " " if prev else "") + hh + tail
    t = re.sub(r"(?:(\b[А-Яа-яЁё]+)\s+)?\b([01]?\d|2[0-3]):([0-5]\d)\b", clock, t)

    # «2-х», «5-ти» — количественные в род. п.: «двух», «пяти»
    t = re.sub(r"\b([234])-х\b", lambda m: cardinal(m.group(1), "gen"), t)
    t = re.sub(r"\b(\d{1,3})-(?:ти|и|ми)\b", lambda m: cardinal(m.group(1), "gen"), t)
    # порядковые с наращением: «5-й», «2-я», «1-го», «3-м»
    forms = {"й": "nom_m", "ый": "nom_m", "ой": "nom_m", "я": "nom_f", "ая": "nom_f", "е": "nom_n", "ое": "nom_n",
             "го": "gen", "ого": "gen", "му": "dat", "ому": "dat", "м": "prep", "ом": "prep", "х": "pl", "ых": "pl"}
    t = re.sub(r"\b(\d{1,4})-(ый|ой|ая|ое|ого|ому|ом|ых|й|я|е|го|му|м|х)(?![А-Яа-яЁё])",
               lambda m: ordinal(m.group(1), forms[m.group(2)]), t)

    # число (+ диапазон) + единица/слово: падеж — по предлогу перед числом, род — по слову после
    unit_re = "|".join(f"(?:{u[0]})" for u in UNITS)

    def number(m):
        prev, sign, a, b, unit, word = (m.group(i) for i in range(1, 7))
        case = _case_of(prev)
        lead = ((prev + " ") if prev else "") + {"+": "плюс ", "-": "минус ", None: ""}[sign]
        forms_ = None
        if unit:
            for pat, fn, fg, g in UNITS:
                if re.fullmatch(pat, unit):
                    forms_, gender = (fg if case == "gen" else fn), g
                    break
        else:
            gender = _gender_of(word)
        last = b or a

        def say(x):
            if re.search(r"[.,]", x):
                w, f = re.split(r"[.,]", x)
                return _decimal_ru(w, f, case, gender)
            if len(x) > 1 and x.startswith("0"):  # «05» — по цифрам
                return " ".join(_U["m"][int(c)] for c in x)
            return cardinal(x, case, gender)
        spoken = say(a) + (("-" + say(b)) if b else "")
        tail = ""
        if forms_:
            if re.search(r"[.,]\d*[1-9]", last):  # после дроби — род. п. ед. ч.: «процента», «миллиона»
                tail = forms_[1] if case == "nom" else forms_[0]
            else:
                tail = plural(int(re.split(r"[.,]", last)[0]), forms_)
            return f"{lead}{spoken} {tail}"
        return f"{lead}{spoken}"

    t = re.sub(r"(?:(\b[А-Яа-яЁё]+)\s+)?(?<![\w.,+-])(?:(?<=\s)|(?<=^)|(?<=\())?([+-](?=\d))?(?<![\w.,])(\d{1,12}(?:[.,]\d{1,3})?)(?:\s*-\s*(\d{1,12}(?:[.,]\d{1,3})?))?"
               r"(?:\s?(" + unit_re + r")(?![А-Яа-яЁёA-Za-z]))?(?=\s+([А-Яа-яЁё]+))?", number, t)
    return t


# ---------- узбекские числительные ----------
_UZ_U = ["nol", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz"]
_UZ_T = ["", "o'n", "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "to'qson"]
MONTHS_UZ = "yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sentyabr|oktyabr|noyabr|dekabr"


def uz_cardinal(n):
    n = int(n)
    if n == 0:
        return "nol"
    if n >= 10 ** 12:
        return str(n)
    out = []
    for size, name in ((10 ** 9, "milliard"), (10 ** 6, "million"), (1000, "ming")):
        k, n = divmod(n, size)
        if k:
            out += ([uz_cardinal(k)] if k > 1 or size > 1000 else []) + [name]
    h, r = divmod(n, 100)
    if h:
        out += ([_UZ_U[h]] if h > 1 else []) + ["yuz"]
    t, u = divmod(r, 10)
    if t:
        out.append(_UZ_T[t])
    if u:
        out.append(_UZ_U[u])
    return " ".join(out)


def uz_ordinal(n):
    w = uz_cardinal(n)
    return w + ("nchi" if w[-1] in "aeiou" else "inchi")


def _uz_decimal(whole, frac):
    frac = frac.rstrip("0")
    if not frac:
        return uz_cardinal(whole)
    if frac == "5":
        return uz_cardinal(whole) + " yarim"
    denom = {1: "o'ndan", 2: "yuzdan", 3: "mingdan"}.get(len(frac))
    return f"{uz_cardinal(whole)} butun {denom} {uz_cardinal(frac)}" if denom else f"{whole} vergul {frac}"


def _uz_expand_scale(m):
    """«4,4 mln» → «4400000» (to'rt million to'rt yuz ming); «2,5 ming» оставляем «ikki yarim ming»."""
    whole, frac, unit = m.group(1), m.group(2), m.group(3)
    size = 10 ** 9 if unit.startswith(("mlrd", "milliard")) else 10 ** 6 if unit.startswith(("mln", "million")) \
        else 1000
    if size == 1000 and frac.rstrip("0") == "5":
        return m.group(0)
    return str(int(whole) * size + int(frac.ljust(3, "0")[:3]) * size // 1000)


def _uz_numbers(text):
    t = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", text)
    t = re.sub(r"[–—]", "-", t)
    t = re.sub(r"\$\s?(\d+)", r"\1 dollar", t)
    t = re.sub(r"(\d+)[.,](\d{1,3})\s*(mlrd\.?|mln\.?|milliard|million|ming)\b", _uz_expand_scale, t)
    # «12-yanvardan» → «o'n ikkinchi yanvardan»; «2026-yil» → «ikki ming yigirma oltinchi yil»
    t = re.sub(r"\b(\d{1,2})\s*-\s*(\d{1,2})\s*-?\s*(" + MONTHS_UZ + r")",
               lambda m: f"{uz_ordinal(m.group(1))}-{uz_ordinal(m.group(2))} {m.group(3)}", t, flags=re.I)
    t = re.sub(r"\b(\d{1,4})\s*-\s*(?=[A-Za-zʻ’'`])", lambda m: uz_ordinal(m.group(1)) + " ", t)
    t = re.sub(r"\b(\d{1,2})\s+(" + MONTHS_UZ + r")", lambda m: uz_ordinal(m.group(1)) + " " + m.group(2), t,
               flags=re.I)
    # vaqt: «soat 8:00» / «8:30»
    def clock(m):
        said = uz_cardinal(m.group(2)) + ("" if m.group(3) == "00" else " " + uz_cardinal(m.group(3)))
        recent = t[max(0, m.start() - 30):m.start()]  # «soat 9:00 dan 18:00 gacha» — второй «soat» не нужен
        lead = "soat " if (m.group(1) or "soat" not in recent) else ""
        return lead + said + (m.group(4) or "")
    t = re.sub(r"(\bsoat\s+)?\b([01]?\d|2[0-3]):([0-5]\d)\b(?:\s+(dan|gacha|da|ga)\b)?", clock, t)
    t = re.sub(r"(^|[\s(])\+(?=\d)", r"\1plyus ", t)
    t = re.sub(r"(^|[\s(])-(?=\d)", r"\1minus ", t)

    def number(m):
        a, b, unit = m.group(1), m.group(2), m.group(3) or ""

        def say(x):
            if re.search(r"[.,]", x):
                return _uz_decimal(*re.split(r"[.,]", x))
            return uz_cardinal(x)
        unit = {"%": " foiz", "°": " daraja", "km": " kilometr", "kg": " kilogramm"}.get(unit.strip(), unit)
        return say(a) + ("-" + say(b) if b else "") + unit
    return re.sub(r"(?<![\w.,])(\d{1,12}(?:[.,]\d{1,3})?)(?:\s*-\s*(\d{1,12}(?:[.,]\d{1,3})?))?(\s?%|°|\s?km\b|\s?kg\b)?",
                  number, t)


# ---------- сборка ----------
def _apply_places(text, places, words, latin, extra):
    for src, dst in (extra or {}).items():  # свои правки из config — первыми
        text = re.sub(re.escape(src), dst, text)
    for w, dst in (words or {}).items():
        text = re.sub(rf"(?<![А-Яа-яЁё]){w}(?![А-Яа-яЁё])", dst, text)
    for src, dst in latin or []:
        text = re.sub(rf"(?<![A-Za-z]){src}", dst, text, flags=re.I)
    for src, dst in places or []:
        def keep_case(m, dst=dst):
            s = m.group(0)
            return dst if s[:1].isupper() else dst[:1].lower() + dst[1:]
        text = re.sub(rf"(?<![А-Яа-яЁё]){src}", keep_case, text, flags=re.I)
    return text


def lang_of(voice):
    return "uz" if (voice or "").lower().startswith("uz") else "ru"


def prepare(text, voice="", pronounce=None, stress_marks=False):
    """Текст → строка для диктора. voice — имя голоса Edge (по нему язык)."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if lang_of(voice) == "uz":
        t = re.sub(r"[ʻ’`]", "'", t)
        t = _apply_places(t, UZ_PLACES, None, None, pronounce)
        for pat, rep in UZ_ABBR:
            t = re.sub(pat, rep, t)
        t = _uz_numbers(t)
    else:
        t = _apply_places(t, RU_PLACES, RU_WORDS, RU_LATIN, pronounce)
        for pat, rep in RU_ABBR:
            t = re.sub(pat, rep, t)
        t = _ru_numbers(t)
    t = t.replace("+", ACUTE if stress_marks else "")
    return re.sub(r"\s+", " ", t).strip()
