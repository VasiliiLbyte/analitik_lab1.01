# Аналитик.Лаб — Telegram‑бот (aiogram 3 + Redis + SQLAlchemy + Word КП)

Этот проект — Telegram‑бот лаборатории **Аналитик.Лаб** с гибридным UX:
- **80%** — свободный текст (Intent Recognizer на **GigaChat Lite**: только intent + explain)
- **20%** — удобные reply/inline кнопки (каталог, корзина, КП)

Ключевые функции:
- Каталог услуг по прейскуранту 2026 года
- Полноценная корзина (Redis) + авто‑добавление **3% “Оформление протоколов”**
- FSM‑форма КП (6 шагов + предпросмотр)
- Генерация Word‑КП (docxtpl/jinja2) с **НДС 5%** и суммой прописью (**num2words**)
- Сохранение последнего заказа в БД и кнопка **“Повторить последний заказ”**
- Anti‑flood middleware (1 сообщение / 1.5 секунды) и защита от мусорного ввода

---

## Архитектура (строго по структуре)

```
bot/
├── main.py
├── config.py
├── database/
│   ├── models.py
│   ├── session.py
│   └── alembic/
│       ├── alembic.ini
│       ├── env.py
│       ├── script.py.mako
│       ├── versions/
│       └── README.md
├── states/
│   ├── user.py
│   └── kp_form.py
├── keyboards/
│   ├── main.py
│   ├── categories.py
│   └── cart.py
├── handlers/
│   ├── start.py
│   ├── free_text.py
│   ├── cart.py
│   ├── kp_form.py
│   ├── services.py
│   └── faq.py
├── services/
│   ├── cart_service.py
│   ├── kp_generator.py
│   ├── llm_intent.py
│   └── price_loader.py
├── templates/kp_template.docx
├── data/preyskurant_2026.json
├── utils/validators.py
├── middleware/anti_flood.py
└── requirements.txt
```

---

## Быстрый старт (Windows / PowerShell)

### 1) Установить зависимости

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r bot\requirements.txt
```

### 2) Поднять Redis

Варианты:
- локально установленный Redis
- Docker

Если Docker:

```powershell
docker run --name analitik-redis -p 6379:6379 -d redis:7
```

### 3) Настроить переменные окружения

Создайте `.env` в корне проекта:

```env
BOT_TOKEN=123456:ABC...
REDIS_URL=redis://localhost:6379/0

# dev (SQLite)
DATABASE_URL=sqlite+aiosqlite:///./bot.db

# prod (PostgreSQL)
# DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/dbname

LOG_LEVEL=INFO

# GigaChat Lite (опционально; без него intent работает по fallback-правилам)
GIGACHAT_CLIENT_ID=...
GIGACHAT_CLIENT_SECRET=...
GIGACHAT_SCOPE=GIGACHAT_API_B2B
GIGACHAT_BASE_URL=https://gigachat.devices.sberbank.ru/api/v1
```

> Примечание по GigaChat: для Python SDK может потребоваться корректная настройка TLS‑сертификатов/CA bundle в вашей среде. См. документацию SDK: [`ai-forever/gigachat`](https://github.com/ai-forever/gigachat).

### 4) Миграции базы данных (SQLite dev)

Alembic сконфигурирован в `bot/database/alembic/`.

```powershell
setx DATABASE_URL "sqlite+aiosqlite:///./bot.db"
alembic -c bot\database\alembic\alembic.ini upgrade head
```

### 5) Запуск бота

```powershell
python -m bot.main
```

---

## Прайслист 2026 (самое важное)

### Источник данных

Бот использует JSON:
- `bot/data/preyskurant_2026.json`

Если JSON пустой/битый — загрузчик попытается перестроить его:
1) **из DOCX** `ПРЕЙСКУРАНТ на 2026 год.docx` (приоритетно)
2) иначе из PDF `ПРЕЙСКУРАНТ на 2026 год.pdf`

Логика в:
- `bot/services/price_loader.py` → `load_price_list(...)`

### Почему DOCX лучше PDF

В ряде документов PDF‑извлечение текста ломает кириллицу (кракозябры), что делает поиск услуг и intent распознавание неточным. DOCX обычно сохраняет текст корректно.

---

## Корзина

Хранится в Redis (`cart:{tg_id}`), логика:
- `bot/services/cart_service.py`

Поддерживается:
- дедупликация добавления одной и той же услуги
- расчёт итогов:
  - подытог (без НДС)
  - **3% “Оформление протоколов”**
  - НДС 5%
  - итого с НДС
- автоочистка после успешной отправки КП
- восстановление последнего заказа из БД (“Повторить последний заказ”)

---

## FSM‑форма КП (6 шагов + предпросмотр)

Состояния:
- `bot/states/kp_form.py`

Handler:
- `bot/handlers/kp_form.py`

На каждом шаге поддерживается:
- `назад`
- `отмена`

Есть TTL‑защита:
- если пользователь вернулся в FSM спустя >24 часов — состояние сбрасывается (middleware `FSMExpiryMiddleware`).

---

## Генерация Word‑КП

Файлы:
- `bot/services/kp_generator.py`
- `bot/templates/kp_template.docx`

Особенности:
- шаблон `kp_template.docx` **создаётся автоматически**, если его нет
- таблица с позициями
- итоги: НДС 5%, итоговая сумма, сумма прописью (ru)
- добавлен блок “скидка” (как в примере №61) — скидка задаётся в шаге метаданных КП

---

## Intent Recognizer (GigaChat Lite)

Файлы:
- `bot/services/llm_intent.py`
- `bot/handlers/free_text.py`

Контракт structured output (Pydantic):
- `action`
- `services[]`
- `explanation_query`
- `confidence`

Поведение:
- `confidence < 0.75` → бот предлагает использовать кнопки/уточнить запрос
- если LLM вернул не‑JSON или “галлюцинации” — fallback к правил‑based логике

---

## Anti‑flood и защита от мусора

Файл:
- `bot/middleware/anti_flood.py`

Содержит:
- `AntiFloodMiddleware`: 1 сообщение / 1.5 секунды, детект повторов, mute при 50+ одинаковых
- `FSMExpiryMiddleware`: TTL FSM (>24ч)

---

## Развёртывание (prod)

Рекомендуется:
- PostgreSQL вместо SQLite
- отдельный Redis instance
- секреты только через env/secret‑manager
- наблюдаемость (лог‑агрегатор)
- reverse proxy (если добавится webhook)

---

## Команды для проверки локально

Импорт‑проверка:

```powershell
python -c "import bot.main; print('ok')"
```

---

## Что уже реализовано / что можно улучшить

Сделано:
- каркас бота + роутеры
- каталог по прейскуранту + добавление в корзину
- корзина + итоги + 3% протоколы
- FSM КП + генерация Word
- сохранение заказа в БД и повтор последнего заказа

Дальше можно усилить:
- более точную структуру категорий (склейка заголовков в “человеческие” категории)
- более глубокую валидацию полей КП (адрес/телефон/почта и т.д.)
- полное покрытие всех 42 сценариев точечными ветками и тестами

