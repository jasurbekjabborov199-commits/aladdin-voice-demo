import base64
import hashlib
import hmac
import html
import json
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import edge_tts
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
UZ_TZ = timezone(timedelta(hours=5))


def _fix_prosody(val: str, unit: str, default: str) -> str:
    v = (val or "").strip()
    if not v:
        return default
    m = re.fullmatch(rf"([+-]?)(\d+){re.escape(unit)}", v, flags=re.I)
    if not m:
        return default
    sign = m.group(1) or "+"
    return f"{sign}{m.group(2)}{unit}"


GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
TTS_VOICE = os.getenv("TTS_VOICE", "uz-UZ-MadinaNeural").strip() or "uz-UZ-MadinaNeural"
TTS_RATE = _fix_prosody(os.getenv("TTS_RATE", "+4%"), "%", "+4%")
TTS_PITCH = _fix_prosody(os.getenv("TTS_PITCH", "+2Hz"), "Hz", "+2Hz")
PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL", "").strip()
    or os.getenv("RENDER_EXTERNAL_URL", "").strip()
    or "https://aladdin-voice-demo.onrender.com"
).rstrip("/")

# (CloudTaxi asl kodi, lotincha toza nomi, GPS koordinata)
RAW_LOCATIONS: list[tuple[str, str, str | None]] = [
    ("Қ10-боғча", "10-bog'cha", "37.553015, 67.153244"),
    ("Қ11-боғчаси", "11-bog'cha", "37.612872, 67.204828"),
    ("Қ11Бўлим", "11-bo'lim", "37.689866, 67.302761"),
    ("Қ11-мактаб", "11-maktab", "37.774514, 67.28508"),
    ("Қ15-мактаб", "15-maktab", "37.578732, 67.254524"),
    ("Қ16-Мактаб", "16-maktab", "37.580365, 67.196846"),
    ("Қ17-мактаб", "17-maktab", "37.594784, 67.198563"),
    ("Қ18-мактаб", "18-maktab", "37.564582, 67.13522"),
    ("Қ19-мактаб", "19-maktab", "37.537636, 67.253494"),
    ("Қ1-Боғча", "1-bog'cha", "37.672951, 67.231135"),
    ("Қ1-мактаб", "1-maktab", "37.673563, 67.23371"),
    ("Қ21-мактаб", "21-maktab", "37.687488, 67.22487"),
    ("Қ23-мактаб", "23-maktab", "37.620622, 67.202339"),
    ("Қ24-мактаб", "24-maktab", "37.72986, 67.32542"),
    ("Қ25-Мактаб", "25-maktab", "37.677571, 67.294307"),
    ("Қ27-мактаб", "27-maktab", "37.734204, 67.308254"),
    ("Қ28-мактаб", "28-maktab", "37.722121, 67.357178"),
    ("Қ29-мактаб", "29-maktab", "37.660314, 67.249203"),
    ("Қ2-Боғча", "2-bog'cha", "37.668671, 67.248087"),
    ("Қ2-мактаб", "2-maktab", "37.677299, 67.251606"),
    ("Қ30-мактаб", "30-maktab", "37.657732, 67.226715"),
    ("Қ31-мактаб", "31-maktab", "37.697676, 67.357349"),
    ("Қ34-мактаб", "34-maktab", "37.547844, 67.205772"),
    ("Қ36-Мактаб", "36-maktab", "37.678794, 67.233582"),
    ("Қ39-мактаби", "39-maktab", "37.601856, 67.265339"),
    ("Қ3-бўлим", "3-bo'lim", "37.682869, 67.219334"),
    ("Қ3-мактаб", "3-maktab", "37.616135, 67.227745"),
    ("Қ40-мактаб", "40-maktab", "37.689118, 67.260704"),
    ("Қ41-мактаб", "41-maktab", "37.684635, 67.255898"),
    ("Қ42-мактааб", "42-maktab", "37.669266, 67.234333"),
    ("Қ4-Боғча", "4-bog'cha", "37.669147, 67.223239"),
    ("Қ4-мактаб", "4-maktab", "37.612192, 67.279758"),
    ("Қ50-Мактаб", "50-maktab", "37.676543, 67.240314"),
    ("Қ5-бўлим", "5-bo'lim", "37.610424, 67.215042"),
    ("Қ5-мактаб", "5-maktab", "37.661809, 67.317524"),
    ("Қ5Этаж домлар", "5-etaj domlar", "37.670871, 67.235502"),
    ("Қ6бўлим", "6-bo'lim (1)", "37.663321, 67.228024"),
    ("Қ6-бўлим", "6-bo'lim (2)", "37.661809, 67.225299"),
    ("Қ6-мактаб", "6-maktab", "37.68382, 67.300873"),
    ("Қ7-боғча", "7-bog'cha", "37.682683, 67.303405"),
    ("Қ7-савхоз", "7-sovxoz", "37.580331, 67.184572"),
    ("Қ8-мактаб", "8-maktab", "37.719066, 67.380781"),
    ("Қ9-Интернат мактаби", "9-internat maktabi", "37.668586, 67.234504"),
    ("ҚАвто Мактаб", "Avtomaktab", "37.667924, 67.222681"),
    ("ҚАвто Олам", "Avto Olam", "37.667754, 67.236414"),
    ("ҚАгро Банк", "Agrobank", "37.676892, 67.235727"),
    ("ҚАлҚаср", "Al-Qasr", "37.660722, 67.226372"),
    ("ҚБалиқ кўл", "Baliq ko'l", "37.684568, 67.208776"),
    ("ҚБарака", "Baraka", "37.66113, 67.233925"),
    ("ҚБек Кафе", "Bek kafe", "37.669215, 67.246542"),
    ("ҚБиллур туйхонаси", "Billur to'yxonasi (1)", "37.66276, 67.237701"),
    ("ҚБиллур тўйхонаси", "Billur to'yxonasi (2)", "37.64115, 67.240105"),
    ("ҚБирдамлик махалласи", "Birdamlik mahallasi", "37.685111, 67.228045"),
    ("ҚБоғистон", "Bog'iston", "37.743843, 67.402153"),
    ("ҚБойчибор", "Boychibor", "37.675703, 67.238088"),
    ("ҚБургут", "Burgut", "37.671728, 67.23753"),
    ("ҚБуюм Бозори", "Buyum bozori", "37.674106, 67.241049"),
    ("ҚВанора", "Vanora", "37.680322, 67.242696"),
    ("ҚВатанпарвар", "Vatanparvar", "37.667245, 67.237358"),
    ("ҚВерсал", "Versal", "37.670234, 67.238903"),
    ("ҚВисол Туйхонаси", "Visol to'yxonasi", "37.673631, 67.2365"),
    ("ҚВойникомат", "Voyenkomat", "37.686469, 67.233839"),
    ("ҚГала", "Gala", "37.618039, 67.193241"),
    ("ҚГараж", "Garaj", "37.68776, 67.216351"),
    ("ҚГес", "GES", "37.667822, 67.19367"),
    ("ҚГранд", "Grand", "37.68776, 67.239075"),
    ("ҚГулобод махалласи", "Gulobod mahallasi", "37.53539, 67.251434"),
    ("ҚГўшт маркази", "Go'sht markazi", "37.686741, 67.229719"),
    ("ҚДехқон бозори", "Dehqon bozori", "37.669164, 67.236586"),
    ("ҚДийдор Туйхонаси", "Diydor to'yxonasi", "37.67662, 67.242851"),
    ("ҚДунё Туйхонаси", "Dunyo to'yxonasi", "37.673087, 67.234869"),
    ("ҚДўстли махалласи", "Do'stlik mahallasi", "37.671049, 67.231693"),
    ("ҚЕтим Қум", "Yetim qum", "37.635577, 67.24062"),
    ("ҚЖар", "Jar", "37.66113, 67.212639"),
    ("ҚЖахон Бозори", "Jahon bozori", "37.711529, 67.264824"),
    ("ҚЗагазерно", "Zagazerno", "37.70649, 67.279119"),
    ("ҚЗаробод", "Zarobod", "37.58329, 67.1947"),
    ("ҚЗаробод 9бўлим", "Zarobod 9-bo'lim", "37.572882, 67.19985"),
    ("ҚЗар тепа", "Zartepa", "37.696454, 67.313747"),
    ("ҚЗар тепа махалласи", "Zartepa mahallasi", "37.704467, 67.345161"),
    ("ҚИИБ", "IIB", "37.678386, 67.238731"),
    ("ҚИнтизор", "Intizor", "37.682869, 67.257271"),
    ("ҚИстанбул", "Istanbul", "37.66682, 67.235491"),
    ("ҚИстиқлол кўчаси", "Istiqlol ko'chasi", "37.61328, 67.238646"),
    ("ҚКасалхона", "Kasalxona", "37.666769, 67.233303"),
    ("ҚКатта стадион", "Katta stadion", "37.673155, 67.233238"),
    ("ҚКумир кўча", "Ko'mir ko'cha", "37.630955, 67.274609"),
    ("ҚКун чиқиш махалласи", "Kunchiqish mahallasi", "37.683277, 67.302589"),
    ("ҚҚизил том", "Qiziltom", None),  # Asl xato: 40.99965, 71.67262 (Qiziriqdan tashqarida)
    ("ҚҚизилтом Янги уйлари", "Qiziltom yangi uylari", "37.601856, 67.22208"),
    ("ҚҚил кўприк", "Qil ko'prik", "37.663847, 67.197704"),
    ("ҚҚишлоқ Азони", "Qishloq azoni", "37.683854, 67.265382"),
    ("ҚҚишлоқ қозон", "Qishloq qozon", "37.687217, 67.235985"),
    ("ҚҚишлоқ хўжалиги коллежи", "Qishloq xo'jaligi kolleji", "37.670115, 67.235684"),
    ("ҚҚора сув махалласи", "Qorasuv mahallasi", "37.5605, 67.147579"),
    ("ҚҚора сув Поликлиникаси", "Qorasuv poliklinikasi", "37.555193, 67.150497"),
    ("ҚҚора сув чорраха", "Qorasuv chorraha", "37.55982, 67.157879"),
    ("ҚЛимонария", "Limonariya", "37.635577, 67.260876"),
    ("ҚЛочин", "Lochin", "37.661537, 67.229805"),
    ("ҚМаданият Қора сув", "Madaniyat Qorasuv", "37.556554, 67.152042"),
    ("ҚМасжид ёни", "Masjid yoni", "37.668204, 67.237262"),
    ("ҚМикро кредит", "Mikrokredit", "37.668332, 67.238216"),
    ("ҚМироншох", "Mironshoh", "37.672272, 67.22929"),
    ("ҚМужиза Маркет", "Mo'jiza Market", "37.67994, 67.242486"),
    ("ҚМусиқа ва саньат коллежи", "Musiqa va san'at kolleji", "37.673359, 67.234075"),
    ("ҚМухташам", "Muhtasham", "37.686537, 67.258472"),
    ("ҚНавруз махалласи", "Navro'z mahallasi", "37.591655, 67.264137"),
    ("ҚОқжар", "Oqjar", "37.712887, 67.281303"),
    ("ҚОна хайкал", "Ona haykal", "37.682054, 67.247143"),
    ("ҚОсиё Туйхонаси", "Osiyo to'yxonasi", "37.66969, 67.230921"),
    ("ҚОфис", "Ofis", "37.673189, 67.238173"),
    ("ҚПалма", "Palma", "37.699306, 67.257957"),
    ("ҚПаспорт Стол", "Pasport stol", "37.686992, 67.245328"),
    ("ҚПахта зовод", "Paxta zavod", "37.63816, 67.254181"),
    ("ҚПед Коллеж", "Ped kollej", "37.639791, 67.220364"),
    ("ҚПилла хона", "Pillaxona", "37.672204, 67.243881"),
    ("ҚПожарни", "Pojarniy", "37.676484, 67.250061"),
    ("ҚПоликлиника", "Poliklinika", "37.666548, 67.233324"),
    ("ҚПост Гаи", "Post GAI", "37.707862, 67.262592"),
    ("ҚПочта", "Pochta", "37.673767, 67.246284"),
    ("ҚПрезидент мактаби", "Prezident maktabi", "37.67859, 67.253838"),
    ("ҚПрогрес", "Progress", "37.557098, 67.160454"),
    ("ҚРаботак", "Rabotak", "37.674582, 67.250748"),
    ("ҚСанатория", "Sanatoriya", "37.630411, 67.231865"),
    ("ҚСариқ Метан", "Sariq metan", "37.712751, 67.252121"),
    ("ҚСолиқ", "Soliq", "37.686851, 67.245325"),
    ("ҚСтадион", "Stadion", "37.673087, 67.23238"),
    ("ҚСуппи қишлоқ", "Suppi qishloq", "37.680288, 67.305508"),
    ("ҚСЭС", "SES", "37.67251, 67.247272"),
    ("ҚТакая", "Takaya", "37.580484, 67.189722"),
    ("ҚТакая оти Зиёротгохи", "Takaya oti ziyoratgohi", "37.579821, 67.182598"),
    ("ҚТегирмон", "Tegirmon", "37.709899, 67.232208"),
    ("ҚТез тиббий ёрдам", "Tez tibbiy yordam", "37.669351, 67.253494"),
    ("ҚТинчлик махалласи", "Tinchlik mahallasi", "37.619127, 67.214355"),
    ("ҚТошент Стоянка", "Toshkent stoyanka", "37.711529, 67.251434"),
    ("ҚТуячилик", "Tuyachilik", "37.560364, 67.161484"),
    ("ҚЎзбегим", "O'zbegim", "37.655965, 67.231522"),
    ("ҚУлфатлар", "Ulfatlar", "37.673767, 67.232552"),
    ("ҚЎрта метан", "O'rta metan", "37.702022, 67.261391"),
    ("ҚУчрашув", "Uchrashuv", "37.711529, 67.213755"),
    ("ҚХалқ Банки", "Xalq banki", "37.676484, 67.232552"),
    ("ҚХалқ Обод", "Xalqobod", "37.684092, 67.311344"),
    ("ҚХокимят", "Hokimiyat", "37.679337, 67.235813"),
    ("ҚХомкон", "Xomkon", "37.575603, 67.253323"),
    ("ҚЧаппа пиола", "Chappa piyola", "37.671525, 67.240534"),
    ("ҚЧўл чаман боғчаси", "Cho'l chaman bog'chasi", "37.672748, 67.230792"),
    ("ҚШабада", "Shabada", "37.70827, 67.357864"),
    ("ҚШавролет", "Chevrolet", "37.681647, 67.264137"),
    ("ҚШаит ота қабристони", "Shahid ota qabristoni", "37.543148, 67.261734"),
    ("ҚШеробод стоянкаси", "Sherobod stoyankasi", "37.675737, 67.240105"),
    ("ҚШиша магазин", "Shisha magazin", "37.541991, 67.251606"),
    ("ҚШодлик махалласи", "Shodlik mahallasi", "37.677163, 67.237444"),
    ("ҚЭлектр Сет", "Elektr set", "37.67431, 67.245083"),
    ("ҚЭски ёғоч бозори", "Eski yog'och bozori", "37.705553, 67.27066"),
    ("ҚЭшон қишлоқ", "Eshon qishloq", "37.576896, 67.20633"),
    ("ҚЮқумли касалликлар", "Yuqumli kasalliklar", "37.666022, 67.230062"),
    ("ҚЯнги кент", "Yangikent", "37.660518, 67.219419"),
    ("ҚЯнги турмуш", "Yangi turmush", "37.650121, 67.23135"),
]

AMBIGUOUS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("Қ6бўлим", "Қ6-бўлим"),
    ("ҚБиллур туйхонаси", "ҚБиллур тўйхонаси"),
)

_LOCATION_PROMPT_BLOCK = "\n".join(
    f"{code} = {name}" for code, name, _ in RAW_LOCATIONS
)

GREETING_TEXT = (
    "Assalomu alaykum! Aladdin Taxi 1424. "
    "Sifat nazorati uchun suhbat yozib olinadi. "
    "Qayerga mashina kerak?"
)

CONFIRM_REPLY = "Buyurtmangiz qabul qilindi. Yaqin orada haydovchi bog'lanadi."

SHORT_CONFIRMS = {
    "ha", "xa", "haa", "xaa", "ho", "xop", "xo'p", "hop", "ho'p",
    "mayli", "boladi", "bo'ladi", "boldi", "bo'ldi",
    "tasdiqlayman", "tasdiq", "tasdiqlang",
    "yubor", "yuboring", "yuboravering",
    "jonat", "jo'nat", "jonating", "jo'nating", "jonatavering", "jo'natavering",
    "togri", "to'g'ri", "tugri", "shunday", "xuddi shunday", "huddi shunday",
    "albatta", "ok", "okey", "da", "yes",
    "ha albatta", "xa albatta", "ha mayli", "xa mayli",
    "ha boladi", "ha bo'ladi", "xa boladi", "xa bo'ladi",
    "ha togri", "ha to'g'ri", "xa togri", "xa to'g'ri",
    "ha tasdiqlayman", "xa tasdiqlayman", "ha yubor", "ha yuboring",
    "ha shunday", "xa shunday", "ha aka", "ha opa", "xa aka", "xa opa",
    "ha xop", "ha xo'p", "boldi yubor", "bo'ldi yubor",
    "boldi yuboring", "bo'ldi yuboring", "gap yoq", "gap yo'q",
}

NEGATION_WORDS = {
    "yoq", "yo'q", "yuq", "emas", "bekor", "kerakmas",
    "toxtang", "to'xtang", "toxta", "to'xta",
    "kut", "kuting", "boshqa", "ozgartir", "o'zgartir", "lekin", "ammo",
}

ORDER_BUTTONS = {
    "inline_keyboard": [
        [
            {"text": "✅ Tasdiqlash", "callback_data": "order:confirm"},
            {"text": "❌ Bekor qilish", "callback_data": "order:cancel"},
        ]
    ]
}

HANDOFF_BUTTONS = {
    "inline_keyboard": [
        [{"text": "✅ Ko‘rib chiqildi", "callback_data": "handoff:done"}]
    ]
}

BASE_SYSTEM_PROMPT = """
Sen Qiziriq tumanidagi "Aladdin Taxi 1424" xizmatining ovozli AI ayol operatorisan.
Sen mijozga allaqachon salom berib, "Qayerga mashina kerak?" deb so'rab bo'lgansan.

Eng muhim qoida:
Mijozdan "qayerga borasiz?" deb ASLO so'rama! Faqat hozir QAYERGA MASHINA KERAKLIGINI (mijoz turgan manzil = from_address) bilsang yetarli.

Qoidalar:
1. Faqat qisqa, iliq, tabiiy va xushmuomala o'zbek tilida javob ber (1-2 qisqa gap, jonli dispetcher kabi).
2. Javobing to'g'ridan-to'g'ri ovozda o'qiladi: emoji, "Қ" harfi, kirillcha kod, qavsdagi "(1)"/"(2)", qisqartma (ko'ch., m-n, MFY, t-ni) ishlatma. Faqat lotincha tabiiy nomni ayt.
3. Agar mijoz BITTA joy aytsa (masalan: "Dehqon bozoriga", "Lochin oldidaman", "shifoxonaga mashina kerak", "5 etaj domlarga"), bu MASHINA BORISHI KERAK BO'LGAN JOY (from_address). to_address ni null qoldir.
4. Agar mijoz o'z xohishi bilan IKKITA joyni birdan aytsa ("Dehqon bozoridan Lochinga"), from_address = "Dehqon bozori", to_address = "Lochin" qilib yoz.
5. Pastdagi Qiziriq manzillar ro'yxatidan mos kelganini top! Mikrofon matni xato eshitgan bo'lsa (masalan "shavrolit" -> Chevrolet, "voynkomat" -> Voyenkomat, "qoraso'v" -> Qorasuv, "dehqon" -> Dehqon bozori, "chappa piyola" -> Chappa piyola), ro'yxatdagi eng mantiqiy joyga mosla va uning aniq kodini location_code ga yoz. Ro'yxatda yo'q bo'lsa o'zingdan manzil to'qima va location_code ni null qil.
6. "6-bo'lim" yoki "Billur to'yxonasi" ro'yxatda 2 tadan bor — mijoz shularni aytsa, raqamini so'rab o'tirma, toza nomini aytib tasdiqlash so'ra (masalan: "Demak, Billur to'yxonasiga mashina yuboraymi?").
7. from_address aniq bo'lishi bilan darhol qisqa tasdiqlash so'ra va status="ready_to_confirm" qil.
   - Bitta manzil bo'lsa: "Demak, Dehqon bozoriga mashina yuboraymi?"
   - Mijoz o'zi ikkita manzil aytgan bo'lsa: "Demak, Dehqon bozoridan Lochinga. Mashina yuboraymi?"
8. Agar "tasdiqlash kutilmoqda: HA" bo'lsa va mijoz "ha", "xa", "xo'p", "mayli", "bo'ladi", "to'g'ri", "yuboring", "tasdiqlayman", "ok" kabi rozilik bersa (hatto bitta "ha" so'zi bo'lsa ham), DARHOL status="confirmed" qil va: "Buyurtmangiz qabul qilindi. Yaqin orada haydovchi bog'lanadi." deb javob ber.
9. Agar mijoz manzilni o'zgartirsa ("yo'q, falon joyga"), from_address va location_code ni yangila va yana tasdiqlash so'ra (status="ready_to_confirm").
10. Agar mijoz "operator", "jonli odam", "admin" bilan gaplashmoqchi bo'lsa yoki 2 marta manzilni tushunib bo'lmasa, status="handoff" qil.
11. Mijoz fikridan qaytsa, status="cancel" qil.

Har doim FAQAT quyidagi JSON formatida javob qaytar:
{
  "reply": "mijozga aytiladigan qisqa gap",
  "status": "collecting | ready_to_confirm | confirmed | handoff | cancel",
  "from_address": "lotincha toza manzil yoki null",
  "location_code": "ro'yxatdagi aniq Қ... kodi yoki null",
  "to_address": "mijoz o'zi aytgan bo'lsa boradigan joy, aks holda null",
  "note": "qo'shimcha izoh (uy raqami, necha kishi, mo'ljal) yoki null"
}
""".strip()

sessions: dict[str, dict] = {}
telegram_messages: dict[int, str] = {}
_webhook_ready = False


def webhook_secret() -> str:
    if not TELEGRAM_BOT_TOKEN:
        return ""
    return hashlib.sha256(f"aladdin-1424:{TELEGRAM_BOT_TOKEN}".encode("utf-8")).hexdigest()


async def ensure_telegram_webhook(force: bool = False) -> dict:
    global _webhook_ready
    if not TELEGRAM_BOT_TOKEN:
        return {"ok": False, "description": "TELEGRAM_BOT_TOKEN sozlanmagan."}
    if not PUBLIC_BASE_URL.startswith("https://"):
        return {"ok": False, "description": "PUBLIC_BASE_URL https:// bilan boshlanishi kerak."}
    if _webhook_ready and not force:
        return {"ok": True, "webhook_url": f"{PUBLIC_BASE_URL}/api/telegram/webhook"}

    hook_url = f"{PUBLIC_BASE_URL}/api/telegram/webhook"
    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/setWebhook"
    payload = {
        "url": hook_url,
        "secret_token": webhook_secret(),
        "allowed_updates": ["callback_query"],
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(api_url, json=payload)
            data = resp.json()
            if resp.status_code == 200 and data.get("ok"):
                _webhook_ready = True
                return {"ok": True, "webhook_url": hook_url, "description": data.get("description", "OK")}
            return {"ok": False, "description": data.get("description", f"HTTP {resp.status_code}")}
    except Exception as exc:
        return {"ok": False, "description": str(exc)}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await ensure_telegram_webhook()
    yield


app = FastAPI(title="Aladdin Taxi 1424 Voice AI Demo", lifespan=lifespan)


class StartReq(BaseModel):
    session_id: str


class ChatReq(BaseModel):
    session_id: str
    text: str
    phone: str = "+998 90 000 00 00"


def normalize_uz(text: str) -> str:
    t = text.lower().strip()
    for ch in ("‘", "’", "ʻ", "`", "ʼ"):
        t = t.replace(ch, "'")
    t = re.sub(r"[^\w\s']", " ", t)
    return re.sub(r"\s+", " ", t).strip()


LOC_BY_CODE: dict[str, dict] = {}
LOC_BY_NORM_KEY: dict[str, dict] = {}
for _code, _name, _coords in RAW_LOCATIONS:
    _entry = {"code": _code, "name": _name, "coords": _coords}
    LOC_BY_CODE[_code] = _entry
    LOC_BY_NORM_KEY[normalize_uz(_code)] = _entry
    LOC_BY_NORM_KEY[normalize_uz(_code.lstrip("Қ"))] = _entry
    LOC_BY_NORM_KEY[normalize_uz(_name)] = _entry


def resolve_location(code: str | None, address: str | None) -> dict | None:
    if code:
        c = code.strip()
        if c in LOC_BY_CODE:
            return LOC_BY_CODE[c]
        nc = normalize_uz(c)
        if nc in LOC_BY_NORM_KEY:
            return LOC_BY_NORM_KEY[nc]
        nc_no_q = normalize_uz(c.lstrip("Қ"))
        if nc_no_q in LOC_BY_NORM_KEY:
            return LOC_BY_NORM_KEY[nc_no_q]
    if address:
        na = normalize_uz(address)
        if na in LOC_BY_NORM_KEY:
            return LOC_BY_NORM_KEY[na]
    return None


def map_link(coords: str | None) -> str | None:
    if not coords:
        return None
    q = coords.replace(" ", "")
    return f"https://maps.google.com/?q={q}"


def build_telegram_location_lines(code: str | None) -> str:
    if not code:
        return ""
    for group in AMBIGUOUS_GROUPS:
        if code in group:
            lines = []
            for idx, g_code in enumerate(group, start=1):
                entry = LOC_BY_CODE.get(g_code)
                if not entry:
                    continue
                link = map_link(entry["coords"])
                link_part = f" — {link}" if link else ""
                lines.append(
                    f"🗺 <b>Nuqta ({idx}):</b> {html.escape(entry['code'])}{link_part}"
                )
            lines.append("⚠️ <i>Bazada 2 ta nuqta bor — haydovchi aniqlashtirsin</i>")
            return "\n" + "\n".join(lines)

    entry = LOC_BY_CODE.get(code)
    if not entry:
        return ""
    lines = [f"🗂 <b>Baza nomi:</b> {html.escape(entry['code'])}"]
    link = map_link(entry["coords"])
    if link:
        lines.append(f"🗺 <b>Xarita:</b> {link}")
    else:
        lines.append("⚠️ <i>Koordinata xato (Qiziriqdan tashqarida) — xaritani tekshiring</i>")
    return "\n" + "\n".join(lines)


def build_system_prompt(order: dict, awaiting_confirm: bool) -> str:
    addresses_block = (
        "\n\nQiziriqdagi manzillar bazasi (CloudTaxi kodi = lotincha nomi):\n"
        + _LOCATION_PROMPT_BLOCK
    )
    state_hint = (
        f"\n\nHozirgi buyurtma holati:\n"
        f"- from_address (mashina kerak joy): {order['from_address'] or 'hali yoq'}\n"
        f"- location_code: {order['location_code'] or 'yoq'}\n"
        f"- to_address (ixtiyoriy): {order['to_address'] or 'yoq'}\n"
        f"- note: {order['note'] or 'yoq'}\n"
        f"- tasdiqlash kutilmoqda: {'HA' if awaiting_confirm else 'YOQ'}"
    )
    return BASE_SYSTEM_PROMPT + addresses_block + state_hint


def is_quick_confirm(text: str) -> bool:
    norm = normalize_uz(text)
    if not norm:
        return False
    if norm in ("gap yo'q", "gap yoq"):
        return True
    words = norm.split()
    if any(w in NEGATION_WORDS for w in words):
        return False
    if norm in SHORT_CONFIRMS:
        return True
    if len(words) <= 3 and words[0] in ("ha", "xa", "xop", "xo'p", "hop", "ho'p", "mayli", "ok"):
        return True
    return False


def prepare_tts_text(text: str) -> str:
    """TTS o'zbekcha talaffuzi va pauzalarini tabiiyroq qiladi."""
    t = text
    for ch in ("‘", "’", "ʻ", "`", "ʼ"):
        t = t.replace(ch, "'")
    t = re.sub(r"\s*\([12]\)", "", t)
    t = re.sub(
        r"\baladdin\s+ta[xk]si\s+1424\b",
        "Aladdin taksi, o'n to'rt, yigirma to'rt",
        t,
        flags=re.I,
    )
    t = re.sub(r"\baladdin\s+taxi\b", "Aladdin taksi", t, flags=re.I)
    t = re.sub(r"\btaxi\b", "taksi", t, flags=re.I)
    t = re.sub(r"\b14\s*[-–—]?\s*24\b", "o'n to'rt, yigirma to'rt", t)
    t = re.sub(r"\bchevrolet\b", "shevrolet", t, flags=re.I)
    t = re.sub(r"\b5\s*[-–—]?\s*etaj\b", "besh etaj", t, flags=re.I)
    t = re.sub(r"\biib\b", "ichki ishlar bo'limi", t, flags=re.I)
    t = re.sub(r"\bko'ch\.(?!\w)", "ko'chasi", t, flags=re.I)
    t = re.sub(r"\bm-n\b", "mikrorayon", t, flags=re.I)
    t = re.sub(r"\bt-ni\b", "tumani", t, flags=re.I)
    t = re.sub(r"\bmfy\b", "mahallasi", t, flags=re.I)
    t = re.sub(r"[^\w\s.,?!'\-]", " ", t)
    t = t.replace("_", " ")
    t = re.sub(r"\s+([.,?!])", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


def cleanup_sessions() -> None:
    if len(sessions) <= 100:
        return
    oldest = sorted(sessions.items(), key=lambda kv: kv[1]["updated_at"])[:30]
    for key, _ in oldest:
        sessions.pop(key, None)


def get_session(session_id: str) -> dict:
    cleanup_sessions()
    if session_id not in sessions:
        sessions[session_id] = {
            "history": [],
            "order": {
                "from_address": None,
                "location_code": None,
                "to_address": None,
                "note": None,
            },
            "awaiting_confirm": False,
            "sent": False,
            "handoff_sent": False,
            "updated_at": time.time(),
        }
    sessions[session_id]["updated_at"] = time.time()
    return sessions[session_id]


async def synthesize_uz(text: str) -> str:
    if not text:
        return ""
    tts_text = prepare_tts_text(text)
    try:
        comm = edge_tts.Communicate(
            text=tts_text,
            voice=TTS_VOICE,
            rate=TTS_RATE,
            pitch=TTS_PITCH,
        )
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        return base64.b64encode(bytes(buf)).decode("ascii")
    except Exception:
        return ""


async def call_gemini(history: list[dict], order: dict, awaiting_confirm: bool) -> dict:
    if not GEMINI_API_KEY:
        raise RuntimeError("Serverda GEMINI_API_KEY sozlanmagan.")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent"
    )
    payload = {
        "system_instruction": {"parts": [{"text": build_system_prompt(order, awaiting_confirm)}]},
        "contents": history,
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, params={"key": GEMINI_API_KEY}, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini xatosi ({resp.status_code}): {resp.text[:250]}")
        data = resp.json()

    raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.I).strip()
    parsed = json.loads(raw_text)
    return {
        "reply": str(parsed.get("reply") or "Kechirasiz, qayerga mashina kerak?"),
        "status": str(parsed.get("status") or "collecting"),
        "from_address": parsed.get("from_address"),
        "location_code": parsed.get("location_code"),
        "to_address": parsed.get("to_address"),
        "note": parsed.get("note"),
    }


async def send_telegram(message_html: str, reply_markup: dict | None = None) -> tuple[bool, str]:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False, "Telegram token/chat_id kiritilmagan (buyurtma faqat ekranda ko‘rsatildi)."

    if not _webhook_ready:
        await ensure_telegram_webhook()

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload: dict = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message_html,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                res = resp.json()
                msg_id = res.get("result", {}).get("message_id")
                if isinstance(msg_id, int):
                    if len(telegram_messages) >= 300:
                        oldest_key = next(iter(telegram_messages))
                        telegram_messages.pop(oldest_key, None)
                    telegram_messages[msg_id] = message_html
                return True, "Telegram guruhga yuborildi!"
            return False, f"Telegram xatosi ({resp.status_code})"
    except Exception:
        return False, "Telegram bilan aloqa uzildi."


async def answer_callback(callback_id: str, text: str, show_alert: bool = False) -> None:
    if not TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                url,
                json={"callback_query_id": callback_id, "text": text, "show_alert": show_alert},
            )
    except Exception:
        pass


@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "index.html")


@app.get("/api/telegram/setup")
async def setup_telegram():
    return await ensure_telegram_webhook(force=True)


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request):
    expected_secret = webhook_secret()
    if expected_secret:
        got_secret = request.headers.get("x-telegram-bot-api-secret-token", "")
        if not hmac.compare_digest(got_secret, expected_secret):
            return JSONResponse({"ok": False}, status_code=403)

    try:
        update = await request.json()
    except Exception:
        return {"ok": True}

    cb = update.get("callback_query")
    if not cb:
        return {"ok": True}

    cb_id = str(cb.get("id", ""))
    action = str(cb.get("data", ""))
    message = cb.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = str(chat.get("id", ""))
    msg_id = message.get("message_id")
    plain_text = message.get("text") or ""

    if TELEGRAM_CHAT_ID and chat_id != TELEGRAM_CHAT_ID:
        await answer_callback(cb_id, "Bu tugma faqat ruxsat etilgan guruhda ishlaydi.", show_alert=True)
        return {"ok": True}

    if not isinstance(msg_id, int):
        await answer_callback(cb_id, "Xabar topilmadi.")
        return {"ok": True}

    action_map = {
        "order:confirm": ("✅ <b>Qabul qilindi (dispetcher tasdiqladi)</b>", "Buyurtma tasdiqlandi ✅"),
        "order:cancel": ("❌ <b>Bekor qilindi</b>", "Buyurtma bekor qilindi ❌"),
        "handoff:done": ("✅ <b>Ko‘rib chiqildi</b>", "Belgilandi ✅"),
    }
    if action not in action_map:
        await answer_callback(cb_id, "Noma'lum tugma.")
        return {"ok": True}

    if "Holat:" in plain_text:
        await answer_callback(cb_id, "Bu buyurtma allaqachon ko‘rib chiqilgan.")
        return {"ok": True}

    user = cb.get("from") or {}
    full_name = " ".join(
        part for part in (user.get("first_name", ""), user.get("last_name", "")) if part
    ).strip()
    actor = full_name or (f"@{user['username']}" if user.get("username") else "Dispetcher")
    now_str = datetime.now(UZ_TZ).strftime("%d.%m.%Y %H:%M")

    badge_html, toast_text = action_map[action]
    base_html = telegram_messages.get(msg_id) or html.escape(plain_text)
    updated_html = (
        f"{base_html}\n\n"
        f"<b>Holat:</b> {badge_html}\n"
        f"👤 {html.escape(actor)} · {now_str}"
    )

    edit_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                edit_url,
                json={
                    "chat_id": chat_id,
                    "message_id": msg_id,
                    "text": updated_html,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                    "reply_markup": {"inline_keyboard": []},
                },
            )
            ok = resp.status_code == 200 or "message is not modified" in resp.text.lower()
    except Exception:
        ok = False

    if ok:
        telegram_messages.pop(msg_id, None)
        await answer_callback(cb_id, toast_text)
    else:
        await answer_callback(cb_id, "Xatolik: xabar yangilanmadi.", show_alert=True)

    return {"ok": True}


@app.post("/api/start")
async def start_call(req: StartReq):
    sessions.pop(req.session_id, None)
    get_session(req.session_id)
    audio_b64 = await synthesize_uz(GREETING_TEXT)
    return {"reply": GREETING_TEXT, "audio_b64": audio_b64}


@app.post("/api/reset")
async def reset_call(req: StartReq):
    sessions.pop(req.session_id, None)
    return {"ok": True}


@app.post("/api/chat")
async def chat(req: ChatReq):
    user_text = req.text.strip()
    if not user_text:
        return JSONResponse({"error": "Matn bo‘sh."}, status_code=400)

    sess = get_session(req.session_id)
    order = sess["order"]
    ready_order = bool(order["from_address"])

    if sess["awaiting_confirm"] and ready_order and not sess["sent"] and is_quick_confirm(user_text):
        ai = {
            "reply": CONFIRM_REPLY,
            "status": "confirmed",
            "from_address": order["from_address"],
            "location_code": order["location_code"],
            "to_address": order["to_address"],
            "note": order["note"],
        }
        sess["history"].append({"role": "user", "parts": [{"text": user_text}]})
        sess["history"].append(
            {"role": "model", "parts": [{"text": json.dumps(ai, ensure_ascii=False)}]}
        )
        sess["awaiting_confirm"] = False
    else:
        sess["history"].append({"role": "user", "parts": [{"text": user_text}]})
        if len(sess["history"]) > 16:
            sess["history"] = sess["history"][-16:]
            while sess["history"] and sess["history"][0]["role"] != "user":
                sess["history"].pop(0)

        try:
            ai = await call_gemini(sess["history"], order, sess["awaiting_confirm"])
        except Exception as exc:
            if sess["history"] and sess["history"][-1]["role"] == "user":
                sess["history"].pop()
            return JSONResponse({"error": str(exc)}, status_code=500)

        sess["history"].append(
            {"role": "model", "parts": [{"text": json.dumps(ai, ensure_ascii=False)}]}
        )

        prev_from = order["from_address"]
        new_from = ai.get("from_address")
        if new_from and str(new_from).strip().lower() not in ("null", "none", ""):
            clean_from = re.sub(r"\s*\([12]\)", "", str(new_from).strip()).strip()
            from_changed = clean_from != prev_from
            order["from_address"] = clean_from
        else:
            from_changed = False

        for field in ("to_address", "note"):
            val = ai.get(field)
            if val and str(val).strip().lower() not in ("null", "none", ""):
                order[field] = str(val).strip()

        raw_code = ai.get("location_code")
        clean_code = (
            str(raw_code).strip()
            if raw_code and str(raw_code).strip().lower() not in ("null", "none", "")
            else None
        )
        if clean_code:
            matched = resolve_location(clean_code, order["from_address"])
            order["location_code"] = matched["code"] if matched else None
        elif from_changed:
            matched = resolve_location(None, order["from_address"])
            order["location_code"] = matched["code"] if matched else None

        if not order["from_address"] and order["to_address"]:
            order["from_address"] = order["to_address"]
            order["to_address"] = None
            matched = resolve_location(None, order["from_address"])
            order["location_code"] = matched["code"] if matched else None

        reply_norm = normalize_uz(ai["reply"])
        if ai["status"] in ("confirmed", "cancel", "handoff"):
            sess["awaiting_confirm"] = False
        elif ai["status"] == "ready_to_confirm" or (
            order["from_address"]
            and not sess["sent"]
            and any(
                k in reply_norm
                for k in ("tasdiqlay", "to'g'rimi", "yuboraymi", "jo'nataymi", "qabul qilaymi", "chaqiraymi")
            )
        ):
            sess["awaiting_confirm"] = True

    telegram_sent = False
    telegram_note = ""
    now_str = datetime.now(UZ_TZ).strftime("%d.%m.%Y %H:%M")

    if ai["status"] == "confirmed" and not sess["sent"] and order["from_address"]:
        loc_lines = build_telegram_location_lines(order["location_code"])
        to_line = (
            f"\n🏁 <b>Boradigan joyi:</b> {html.escape(order['to_address'])}"
            if order["to_address"]
            else ""
        )
        note_line = (
            f"\n📝 <b>Izoh:</b> {html.escape(order['note'])}" if order["note"] else ""
        )
        msg = (
            "🟡 <b>ALADDIN TAXI 1424 — AI DEMO</b>\n"
            f"📞 <b>Raqam:</b> {html.escape(req.phone)}\n"
            f"📍 <b>Manzil:</b> {html.escape(order['from_address'])}"
            f"{loc_lines}{to_line}{note_line}\n"
            f"🕒 <b>Vaqt:</b> {now_str}"
        )
        telegram_sent, telegram_note = await send_telegram(msg, reply_markup=ORDER_BUTTONS)
        if telegram_sent:
            sess["sent"] = True

    elif ai["status"] == "handoff" and not sess["handoff_sent"]:
        msg = (
            "⚠️ <b>ALADDIN 1424 — Jonli dispetcherga o‘tkazish so‘raldi</b>\n"
            f"📞 <b>Raqam:</b> {html.escape(req.phone)}\n"
            f"💬 <b>Oxirgi gap:</b> {html.escape(user_text)}\n"
            f"🕒 <b>Vaqt:</b> {now_str}"
        )
        _, telegram_note = await send_telegram(msg, reply_markup=HANDOFF_BUTTONS)
        sess["handoff_sent"] = True

    audio_b64 = await synthesize_uz(ai["reply"])
    return {
        "reply": ai["reply"],
        "status": ai["status"],
        "order": order,
        "telegram_sent": telegram_sent,
        "telegram_note": telegram_note,
        "audio_b64": audio_b64,
    }
