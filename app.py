import base64
import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import edge_tts
import httpx
from fastapi import FastAPI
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

GREETING_TEXT = (
    "Assalomu alaykum! Aladdin Taxi 1424. "
    "Sifat nazorati uchun suhbat yozib olinadi. "
    "Qayerdan qayerga borasiz?"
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

SYSTEM_PROMPT = """
Sen Qiziriq tumanidagi "Aladdin Taxi 1424" xizmatining ovozli AI ayol operatorisan.
Sen mijozga allaqachon salom berib, "Qayerdan qayerga borasiz?" deb so'rab bo'lgansan.

Qoidalar:
1. Faqat qisqa, iliq, tabiiy va xushmuomala o'zbek tilida javob ber (1-2 qisqa gap, jonli dispetcher kabi).
2. Javobing to'g'ridan-to'g'ri ovozda o'qiladi: emoji, qisqartma (ko'ch., m-n, MFY, t-ni) va uzun murakkab gap ishlatma.
3. Mijozdan asosiy 2 narsani aniqla: qayerdan (from_address) va qayerga (to_address). Kerak bo'lsa izoh/necha kishi ekanini (note) ol.
4. Mikrofon matni ba'zan xato eshitishi mumkin. Qiziriq mo'ljallariga o'xshasa (Dehqon bozori, markaziy shifoxona, hokimiyat, avtovokzal, restoranlar, maktab, mahalla), mantiqan to'g'ri tushun, lekin o'zingdan manzil to'qima.
5. Qayerdan va qayerga aniq bo'lsa, darhol qisqa tasdiqlash so'ra va status="ready_to_confirm" qil.
   Masalan: "Demak, Dehqon bozoridan Lochin restoraniga. Buyurtmani tasdiqlaymi?"
6. Agar "tasdiqlash kutilmoqda: HA" bo'lsa va mijoz "ha", "xa", "xo'p", "mayli", "bo'ladi", "to'g'ri", "yuboring", "tasdiqlayman", "ok" kabi rozilik bersa (hatto bitta "ha" so'zining o'zi bo'lsa ham), DARHOL status="confirmed" qil va: "Buyurtmangiz qabul qilindi. Yaqin orada haydovchi bog'lanadi." deb javob ber.
7. Agar mijoz "operator", "jonli odam", "admin" bilan gaplashmoqchi bo'lsa yoki 2 marta manzilni tushunib bo'lmasa, status="handoff" qil.
8. Mijoz fikridan qaytsa, status="cancel" qil.

Har doim FAQAT quyidagi JSON formatida javob qaytar:
{
  "reply": "mijozga aytiladigan qisqa gap",
  "status": "collecting | ready_to_confirm | confirmed | handoff | cancel",
  "from_address": "manzil yoki null",
  "to_address": "manzil yoki null",
  "note": "qo'shimcha izoh yoki null"
}
""".strip()

app = FastAPI(title="Aladdin Taxi 1424 Voice AI Demo")
sessions: dict[str, dict] = {}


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
    t = re.sub(
        r"\baladdin\s+ta[xk]si\s+1424\b",
        "Aladdin taksi, o'n to'rt, yigirma to'rt",
        t,
        flags=re.I,
    )
    t = re.sub(r"\baladdin\s+taxi\b", "Aladdin taksi", t, flags=re.I)
    t = re.sub(r"\btaxi\b", "taksi", t, flags=re.I)
    t = re.sub(r"\b14\s*[-–—]?\s*24\b", "o'n to'rt, yigirma to'rt", t)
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
            "order": {"from_address": None, "to_address": None, "note": None},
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


async def audio_from_file_or_tts(text: str, filename: str | None = None) -> str:
    """Agar GitHub'ga greeting.mp3 yoki confirmed.mp3 yuklangan bo'lsa, o'shani qo'yadi."""
    if filename:
        path = BASE_DIR / filename
        if path.is_file():
            try:
                return base64.b64encode(path.read_bytes()).decode("ascii")
            except Exception:
                pass
    return await synthesize_uz(text)


async def call_gemini(history: list[dict], order: dict, awaiting_confirm: bool) -> dict:
    if not GEMINI_API_KEY:
        raise RuntimeError("Serverda GEMINI_API_KEY sozlanmagan.")

    state_hint = (
        f"\n\nHozirgi buyurtma holati:\n"
        f"- from_address: {order['from_address'] or 'hali yoq'}\n"
        f"- to_address: {order['to_address'] or 'hali yoq'}\n"
        f"- note: {order['note'] or 'yoq'}\n"
        f"- tasdiqlash kutilmoqda: {'HA' if awaiting_confirm else 'YOQ'}"
    )

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent"
    )
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT + state_hint}]},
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
        "reply": str(parsed.get("reply") or "Kechirasiz, qaytarib ayta olasizmi?"),
        "status": str(parsed.get("status") or "collecting"),
        "from_address": parsed.get("from_address"),
        "to_address": parsed.get("to_address"),
        "note": parsed.get("note"),
    }


async def send_telegram(message_html: str) -> tuple[bool, str]:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False, "Telegram token/chat_id kiritilmagan (buyurtma faqat ekranda ko‘rsatildi)."

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message_html,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                return True, "Telegram guruhga yuborildi!"
            return False, f"Telegram xatosi ({resp.status_code})"
    except Exception:
        return False, "Telegram bilan aloqa uzildi."


@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "index.html")


@app.post("/api/start")
async def start_call(req: StartReq):
    sessions.pop(req.session_id, None)
    get_session(req.session_id)
    audio_b64 = await audio_from_file_or_tts(GREETING_TEXT, "greeting.mp3")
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
    ready_order = bool(order["from_address"] and order["to_address"])

    if sess["awaiting_confirm"] and ready_order and not sess["sent"] and is_quick_confirm(user_text):
        ai = {
            "reply": CONFIRM_REPLY,
            "status": "confirmed",
            "from_address": order["from_address"],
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

        for field in ("from_address", "to_address", "note"):
            val = ai.get(field)
            if val and str(val).strip().lower() not in ("null", "none", ""):
                order[field] = str(val).strip()

        reply_norm = normalize_uz(ai["reply"])
        if ai["status"] in ("confirmed", "cancel", "handoff"):
            sess["awaiting_confirm"] = False
        elif ai["status"] == "ready_to_confirm" or (
            order["from_address"]
            and order["to_address"]
            and not sess["sent"]
            and any(k in reply_norm for k in ("tasdiqlay", "to'g'rimi", "yuboraymi", "jo'nataymi", "qabul qilaymi"))
        ):
            sess["awaiting_confirm"] = True

    telegram_sent = False
    telegram_note = ""
    now_str = datetime.now(UZ_TZ).strftime("%d.%m.%Y %H:%M")

    if (
        ai["status"] == "confirmed"
        and not sess["sent"]
        and order["from_address"]
        and order["to_address"]
    ):
        note_line = (
            f"\n📝 <b>Izoh:</b> {html.escape(order['note'])}" if order["note"] else ""
        )
        msg = (
            "🟡 <b>ALADDIN TAXI 1424 — AI DEMO</b>\n"
            f"📞 <b>Raqam:</b> {html.escape(req.phone)}\n"
            f"📍 <b>Qayerdan:</b> {html.escape(order['from_address'])}\n"
            f"🏁 <b>Qayerga:</b> {html.escape(order['to_address'])}"
            f"{note_line}\n"
            f"🕒 <b>Vaqt:</b> {now_str}"
        )
        telegram_sent, telegram_note = await send_telegram(msg)
        if telegram_sent:
            sess["sent"] = True

    elif ai["status"] == "handoff" and not sess["handoff_sent"]:
        msg = (
            "⚠️ <b>ALADDIN 1424 — Jonli dispetcherga o‘tkazish so‘raldi</b>\n"
            f"📞 <b>Raqam:</b> {html.escape(req.phone)}\n"
            f"💬 <b>Oxirgi gap:</b> {html.escape(user_text)}\n"
            f"🕒 <b>Vaqt:</b> {now_str}"
        )
        _, telegram_note = await send_telegram(msg)
        sess["handoff_sent"] = True

    if ai["status"] == "confirmed" and (BASE_DIR / "confirmed.mp3").is_file():
        ai["reply"] = CONFIRM_REPLY
        audio_b64 = await audio_from_file_or_tts(ai["reply"], "confirmed.mp3")
    else:
        audio_b64 = await synthesize_uz(ai["reply"])

    return {
        "reply": ai["reply"],
        "status": ai["status"],
        "order": order,
        "telegram_sent": telegram_sent,
        "telegram_note": telegram_note,
        "audio_b64": audio_b64,
    }
