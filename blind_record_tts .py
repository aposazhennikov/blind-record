"""
Blind-Record TTS
================
Источник : Excel (.xlsx)
TTS      : TTSFree.com API

Структура папок:
    audio_output/
    ├── russian/
    │   ├── men/
    │   │   └── Dmitry/
    │   │       └── battery_level_russian_men_01.mp3
    │   └── women/
    │       └── Nastya/
    │           └── battery_level_russian_women_01.mp3
    ├── english/
    │   ├── men/
    │   │   └── en-US3/
    │   └── women/
    │       └── en-US6/
    └── uzbek/
        ├── men/
        │   └── uz-UZ2/
        └── women/
            └── uz-UZ/

Колонки Excel:
    B — Фраза
    C — Язык (Русский / English / Узбекский)
    D — Озвучено (скрипт пишет в новый файл)
    E — Название файла (скрипт пишет в новый файл)
    H — Голос (Мужской / Женский / Мужской/Женский)
    I — SSML/Ударение (необязательно)

.env содержит только Voice ID:
    VOICE_russian_men_01=Dmitry
    VOICE_russian_women_01=Nastya
    VOICE_english_men_01=en-US3
    VOICE_english_women_01=en-US6
    VOICE_uzbek_men_01=uz-UZ2
    VOICE_uzbek_women_01=uz-UZ

Установка:
    pip install openpyxl requests python-dotenv russtress googletrans==4.0.0-rc1
"""

import os, re, sys, time, base64, logging, json
from pathlib import Path

import requests
from dotenv import load_dotenv

# ── Инициализация ────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent
load_dotenv(SCRIPT_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

# ── Колонки Excel (0-based) ──────────────────────────────────────
COL_PHRASE   = 1   # B
COL_LANG     = 2   # C
COL_STATUS   = 3   # D
COL_FILENAME = 4   # E
COL_GENDER   = 7   # H
COL_SSML     = 8   # I

# ── Список дикторов (из .env) ────────────────────────────────────
# Формат: (язык, пол, номер, voice_id)
# Раскомментируйте строки чтобы добавить дикторов
VOICES = [
    # ── RUSSIAN ───────────────────────────────────────────────────
    ("russian", "men",   "01", os.getenv("VOICE_russian_men_01",   "ru-RU")),    # Dmitry Neural
    ("russian", "women", "01", os.getenv("VOICE_russian_women_01", "ru-RU2")),   # Svetlana Neural

    # ── ENGLISH ───────────────────────────────────────────────────
    # Мужской — выбери один (раскомментируй):
    ("english", "men",   "01", os.getenv("VOICE_english_men_01",   "en-GB3")),   # Ryan Neural (UK) ✅ выбран
    # ("english", "men",   "01", os.getenv("VOICE_english_men_01", "en-GB-Neural2-D")),  # Neural2-D (UK) — альтернатива
    # Женский:
    ("english", "women", "01", os.getenv("VOICE_english_women_01", "en-US-Studio-O")),  # Studio-O (US) ✅ выбран

    # ── UZBEK ─────────────────────────────────────────────────────
    ("uzbek",   "men",   "01", os.getenv("VOICE_uzbek_men_01",     "uz-UZ2")),   # Sardor Neural
    ("uzbek",   "women", "01", os.getenv("VOICE_uzbek_women_01",   "uz-UZ")),    # Madina Neural
]

TTS_URL = "https://ttsfree.com/api/v1/tts"
CACHE_FILE = SCRIPT_DIR / ".translation_cache.json"


# ════════════════════════════════════════════════════════════════
# Запрос параметров у пользователя
# ════════════════════════════════════════════════════════════════

def ask_startup_params() -> tuple[str, Path]:
    """Спрашивает API ключ и путь к Excel при каждом запуске."""
    print("\n" + "═" * 55)
    print("  Blind-Record TTS — генератор озвучки")
    print("═" * 55)

    # API ключ
    api_key = input("\n🔑 Введите API ключ TTSFree: ").strip()
    if not api_key:
        log.error("API ключ не введён — выход.")
        sys.exit(1)

    # Путь к Excel
    while True:
        raw = input("\n📂 Путь к Excel файлу (.xlsx): ").strip().strip('"').strip("'")
        if not raw:
            log.error("Путь не введён — выход.")
            sys.exit(1)
        p = Path(raw)
        if not p.exists():
            print(f"   ⚠️  Файл не найден: {p}\n   Попробуйте ещё раз.")
            continue
        if not p.is_file():
            print(f"   ⚠️  Это папка, укажите файл.\n   Попробуйте ещё раз.")
            continue
        if p.suffix.lower() not in (".xlsx", ".xlsm"):
            print(f"   ⚠️  Нужен .xlsx файл, а не {p.suffix}\n   Попробуйте ещё раз.")
            continue
        break

    print()
    return api_key, p


# ════════════════════════════════════════════════════════════════
# Excel — чтение
# ════════════════════════════════════════════════════════════════

def load_excel(path: Path):
    try:
        import openpyxl
    except ImportError:
        log.error("❌ pip install openpyxl")
        sys.exit(1)
    log.info(f"📂 Открываю: {path}")
    wb = openpyxl.load_workbook(path)
    return wb, wb.active


def get_cell(ws, row: int, col: int) -> str:
    val = ws.cell(row=row, column=col + 1).value
    return str(val).strip() if val is not None else ""


# ════════════════════════════════════════════════════════════════
# Excel — сохранение результата в новый файл
# ════════════════════════════════════════════════════════════════

def save_result_excel(source_path: Path, results: dict[int, list[str]]) -> Path:
    """
    Копирует исходный Excel, добавляет в колонки D и E результаты,
    сохраняет как новый файл рядом с оригиналом.
    """
    import openpyxl, shutil

    result_path = source_path.parent / (source_path.stem + "_result.xlsx")
    shutil.copy2(source_path, result_path)

    wb = openpyxl.load_workbook(result_path)
    ws = wb.active

    for row_idx, filenames in results.items():
        ws.cell(row=row_idx, column=COL_STATUS   + 1).value = "TRUE"
        ws.cell(row=row_idx, column=COL_FILENAME + 1).value = ", ".join(filenames)

    wb.save(result_path)
    log.info(f"💾 Результат сохранён: {result_path}")
    return result_path


# ════════════════════════════════════════════════════════════════
# Нормализация
# ════════════════════════════════════════════════════════════════

def normalize_language(raw: str) -> str | None:
    return {
        "русский": "russian", "russian": "russian",
        "английский": "english", "english": "english",
        "узбекский": "uzbek", "o'zbek": "uzbek", "uzbek": "uzbek",
    }.get(raw.strip().lower())


def normalize_gender(raw: str) -> str | None:
    return {
        "мужской": "men", "men": "men", "male": "men", "man": "men",
        "женский": "women", "women": "women", "female": "women", "woman": "women",
        "мужской/женский": "both", "both": "both",
    }.get(raw.strip().lower())


def get_voices_for(language: str, gender: str) -> list[tuple[str, str, str]]:
    return [
        (g, num, vid)
        for lang, g, num, vid in VOICES
        if lang == language and (gender == "both" or g == gender)
    ]


# ════════════════════════════════════════════════════════════════
# Перевод фразы → английское имя файла
# ════════════════════════════════════════════════════════════════

_cache: dict[str, str] = {}


def _load_cache():
    global _cache
    if CACHE_FILE.exists():
        try:
            _cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            log.info(f"📖 Кеш переводов: {len(_cache)} фраз")
        except Exception:
            _cache = {}


def _save_cache():
    CACHE_FILE.write_text(
        json.dumps(_cache, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def to_snake(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", "_", text.strip().lower())
    return re.sub(r"_+", "_", text).strip("_")


def translate_to_english(phrase: str) -> str:
    phrase = phrase.strip()
    if phrase in _cache:
        return _cache[phrase]

    translated = None
    try:
        from googletrans import Translator
        result = Translator().translate(phrase, dest="en")
        if result and result.text:
            translated = result.text
            log.info(f"  🌐 {phrase!r} → {translated!r}")
    except Exception as e:
        log.warning(f"  googletrans ошибка: {e}")

    if not translated:
        try:
            from transliterate import translit
            translated = translit(phrase, reversed=True)
        except Exception:
            translated = phrase

    result_snake = to_snake(translated)
    _cache[phrase] = result_snake
    _save_cache()
    return result_snake


# ════════════════════════════════════════════════════════════════
# SSML и ударения
# ════════════════════════════════════════════════════════════════

def add_stress_russian(text: str) -> str:
    try:
        from russtress import Accent
        stressed = Accent().put_stress(text)
        return re.sub(r"([аеёиоуыэюяАЕЁИОУЫЭЮЯ])\u0301", r"+\1", stressed)
    except Exception:
        return text


def add_stress_uzbek(text: str) -> str:
    vowels = "aeiouAEIOUаеёиоуыэюяАЕЁИОУЫЭЮЯ"
    def stress_word(w):
        for i in range(len(w) - 1, -1, -1):
            if w[i] in vowels:
                return w[:i] + "+" + w[i:]
        return w
    return " ".join(stress_word(w) for w in text.split())


def prepare_ssml(phrase: str, language: str, manual_ssml: str) -> str:
    if manual_ssml.strip():
        s = manual_ssml.strip()
        return s if s.startswith("<speak") else f"<speak>{s}</speak>"
    if language == "russian":
        text = add_stress_russian(phrase)
    elif language == "uzbek":
        text = add_stress_uzbek(phrase)
    else:
        text = phrase
    return f"<speak>{text.replace('&', '&amp;')}</speak>"


# ════════════════════════════════════════════════════════════════
# TTSFree API
# ════════════════════════════════════════════════════════════════

def call_ttsfree(api_key: str, ssml_text: str, voice_id: str) -> bytes:
    service     = os.getenv("TTSFREE_SERVICE", "servicebin")
    speed       = os.getenv("TTSFREE_SPEED",   "0")
    pitch       = os.getenv("TTSFREE_PITCH",   "0")
    headers     = {"Content-Type": "application/json", "apikey": api_key}

    # Разбиваем длинный текст на части
    inner = re.sub(r"^<speak>(.*)</speak>$", r"\1", ssml_text, flags=re.DOTALL).strip()
    chunks = []
    while inner:
        if len(inner) <= 480:
            chunks.append(inner)
            break
        cut = inner.rfind(" ", 0, 480)
        if cut == -1: cut = 480
        chunks.append(inner[:cut].strip())
        inner = inner[cut:].strip()

    audio_parts = []
    for chunk in chunks:
        payload = {
            "text":         f"<speak>{chunk}</speak>",
            "voiceService": service,
            "voiceID":      voice_id,
            "voiceSpeed":   speed,
            "voicePitch":   pitch,
        }
        resp = requests.post(TTS_URL, json=payload, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            raise RuntimeError(f"TTSFree: {data.get('mess', data)}")
        audio_data = data.get("audioData", "")
        if not audio_data:
            raise ValueError("API вернул пустой audioData")
        audio_parts.append(base64.b64decode(audio_data))

    return b"".join(audio_parts)


def generate_audio(api_key: str, ssml_text: str, voice_id: str, output_path: Path) -> bool:
    max_retries = int(os.getenv("MAX_RETRIES", "3"))
    retry_delay = int(os.getenv("RETRY_DELAY", "2"))

    for attempt in range(1, max_retries + 1):
        try:
            audio_bytes = call_ttsfree(api_key, ssml_text, voice_id)
            output_path.write_bytes(audio_bytes)
            if output_path.stat().st_size == 0:
                raise ValueError("Файл пустой")
            log.info(f"    ✅ {output_path.name} ({output_path.stat().st_size // 1024} KB)")
            return True
        except Exception as e:
            log.warning(f"    ⚠️  Попытка {attempt}/{max_retries}: {e}")
            if attempt < max_retries:
                time.sleep(retry_delay)

    log.error(f"    ❌ Не удалось: {output_path.name}")
    return False


# ════════════════════════════════════════════════════════════════
# Основная логика
# ════════════════════════════════════════════════════════════════

def process(api_key: str, excel_path: Path) -> None:
    start_time = time.time()

    output_dir = Path(os.getenv("OUTPUT_DIR", str(SCRIPT_DIR / "audio_output")))
    log.info(f"🎵 Папка для аудио: {output_dir}")

    wb, ws = load_excel(excel_path)
    total_rows = ws.max_row
    _load_cache()

    # ── Читаем все строки и группируем по языкам ──────────────────
    lang_batches: dict[str, list[dict]] = {
        "russian": [], "english": [], "uzbek": []
    }

    for row_idx in range(2, total_rows + 1):
        phrase     = get_cell(ws, row_idx, COL_PHRASE)
        lang_raw   = get_cell(ws, row_idx, COL_LANG)
        gender_raw = get_cell(ws, row_idx, COL_GENDER)
        manual_ssml = get_cell(ws, row_idx, COL_SSML)

        if not phrase:
            continue

        language = normalize_language(lang_raw)
        gender   = normalize_gender(gender_raw)

        if not language:
            log.warning(f"Строка {row_idx}: неизвестный язык '{lang_raw}' — пропущено")
            continue
        if not gender:
            log.warning(f"Строка {row_idx}: неизвестный пол '{gender_raw}' — пропущено")
            continue

        lang_batches[language].append({
            "row":    row_idx,
            "phrase": phrase,
            "gender": gender,
            "ssml":   manual_ssml,
        })

    for lang, count in {k: len(v) for k, v in lang_batches.items()}.items():
        log.info(f"  📦 {lang}: {count} фраз")

    # ── Обрабатываем каждый языковой пакет последовательно ────────
    results: dict[int, list[str]] = {}   # row_idx → список имён файлов
    total = errors = 0

    for language, rows in lang_batches.items():
        if not rows:
            continue
        log.info(f"\n{'─'*50}")
        log.info(f"  🌍 Обрабатываю: {language.upper()} ({len(rows)} фраз)")
        log.info(f"{'─'*50}")

        for item in rows:
            row_idx = item["row"]
            phrase  = item["phrase"]
            gender  = item["gender"]
            ssml    = prepare_ssml(phrase, language, item["ssml"])
            eng_name = translate_to_english(phrase)
            voices   = get_voices_for(language, gender)

            if not voices:
                log.warning(f"  Строка {row_idx}: нет дикторов для ({language}, {gender})")
                continue

            log.info(f"📝 Строка {row_idx}: \"{phrase}\" → {eng_name}")

            row_files = []
            row_ok = True

            for gender_slug, number, voice_id in voices:
                # Путь: audio_output/russian/men/Dmitry/phrase_russian_men_01.mp3
                voice_folder = output_dir / language / gender_slug / voice_id
                voice_folder.mkdir(parents=True, exist_ok=True)

                filename    = f"{eng_name}_{language}_{gender_slug}_{number}.mp3"
                output_path = voice_folder / filename

                ok = generate_audio(api_key, ssml, voice_id, output_path)
                if ok:
                    row_files.append(str(output_path.relative_to(output_dir)))
                else:
                    errors += 1
                    row_ok = False

            if row_files:
                results[row_idx] = row_files
            if row_ok and row_files:
                total += 1

    # ── Сохраняем результат в новый Excel ─────────────────────────
    if results:
        save_result_excel(excel_path, results)

    # ── Итог ──────────────────────────────────────────────────────
    elapsed = time.time() - start_time
    log.info("")
    log.info("═" * 50)
    log.info(f"  ✅ Обработано строк:   {total}")
    log.info(f"  ❌ Ошибок (файлов):   {errors}")
    log.info(f"  ⏱️  Время:             {elapsed:.1f}с")
    log.info("═" * 50)


# ════════════════════════════════════════════════════════════════
# Точка входа
# ════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    api_key, excel_path = ask_startup_params()
    process(api_key, excel_path)