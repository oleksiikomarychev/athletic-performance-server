# WorkoutApp Telegram Bot (`tg_bot`)

Telegram-клиент WorkoutApp на базе `aiogram 3`, работающий исключительно через основной REST API (`gateway`) без локального хранилища SQLite (`bot.db`).

## Переменные окружения

| Переменная | Обязательна | Значение по умолчанию | Описание |
| --- | --- | --- | --- |
| `BOT_TOKEN` | Да | — | Токен Telegram-бота от `@BotFather` |
| `GATEWAY_BASE_URL` | Нет | `http://localhost:8000` | Базовый URL основного `gateway` API |
| `INTERNAL_GATEWAY_SECRET` | Для production / auth middleware | — | Секрет для заголовка `X-Internal-Secret` при обращении к `gateway` |
| `TG_USER_LINKS` | Нет | — | JSON-объект соответствий Telegram ID → `user_id` основного приложения, например `{"123456789": "firebase_uid_1"}` |

## Привязка аккаунта (`/link`)

По умолчанию бот обращается к `gateway` с заголовком `X-User-Id: tg:<telegram_id>`.

Чтобы синхронизировать бота с существующим аккаунтом WorkoutApp (Flutter/Web), выполните:

```text
/link <ваш_uid>
```

Для сброса привязки:

```text
/link unlink
```

Статические соответствия также можно задать через `TG_USER_LINKS`.

## Команды бота

- `/start` — приветствие, список команд и текущий `user_id`
- `/link <uid>` — привязка Telegram к основному `user_id` WorkoutApp
- `/maxes` — просмотр текущих повторных максимумов (1RM) из `/api/v1/user-max/`
- `/add_max` — добавление нового 1RM через `/api/v1/user-max/`
- `/multi_maxes` — массовое добавление 1RM (например: `/multi_maxes Присідання: 120, Жим лежачи: 90`)
- `/plans` — просмотр активного плана, выбор календарного плана, применение и отмена плана (`/api/v1/plans/...`)
- `/workout` — загрузка следующей запланированной тренировки (`/api/v1/workouts/generated/next`), старт и завершение (`/start`, `/finish`)
- `/export` — экспорт актуального снимка данных (`maxes`, `active_plan`, `workouts`) в `workout_data.json`

При недоступности `gateway` бот возвращает явное сообщение об ошибке и не выполняет fallback на локальную SQLite.

## Запуск и тестирование

Запуск бота:

```bash
cd tg_bot
python main.py
```

Запуск интеграционных unit-тестов (из корня репозитория):

```bash
PYTHONPATH=tg_bot .venv/bin/python -m pytest tg_bot/tests/test_api_integration.py -v
```
