# UX & Product Backlog (to-do)

Рабочий список незаконченных и сырых мест пользовательского опыта по результатам статического обзора кода `WorkoutApp` (backend) и `workoutapp_clients/flutter_app` (Flutter) от 2026-12-12.
Это рабочий backlog наблюдений и задач, а не утверждённые OpenSpec-требования.

---

## P0 — Блокеры релиза и сломанные пользовательские потоки

### Навигация и скрытие отладочных экранов
- [x] Убрать `HomeTab.debug` (`DebugScreen`) из пользовательской навигации или спрятать за `kDebugMode` (`../workoutapp_clients/flutter_app/lib/screens/home_screen_new.dart`).
- [x] Убрать `Amplitude Test` (`AmplitudeTestScreen`) из пользовательского экрана настроек или спрятать за `kDebugMode` (`../workoutapp_clients/flutter_app/lib/screens/settings/settings_home_screen.dart`).
- [x] Добавить пользовательские точки входа в маркетплейс и работу атлета с тренерами:
  - [x] каталог пользователей/тренеров (`all_users_screen.dart`) → публичный профиль (`public_user_profile_screen.dart`);
  - [x] экран «Мои тренеры» (`my_coaches_screen.dart`, вынесен в `AllUsersScreen`, `SocialFeedScreen` и `UserProfileScreen`).
- [x] Решить судьбу остальных экранов, доступных сейчас только через `DebugScreen` *(реализовано по `DEC-20261213-client-surfaces-and-l10n-scope`: встроены `UserMaxScreen`, `ExerciseListScreen`, `SessionHistoryScreen`, `AnalyticsScreen`, `NutritionPlansList`, `NutritionPlanActive` в `UserProfileScreen`; удалены `exercises_screen.dart`, `progression_detail_screen.dart`, `workout_list_screen.dart`, `workout_session_history_screen.dart`, `splash_screen_new.dart`)*.

### Питание и добавки (Nutrition Plan / Supplements)
- [x] Довести сквозной поток до рабочего состояния:
  - [x] Исправить расхождение маршрутов (`OBS-12`): `gateway/gateway_app/routes/workouts.py` проксирует в `/workouts/supplements/...`, совпадая с `services/workouts-service/workouts_service/main.py`.
  - [x] Убрать in-memory SQLite fallback (`OBS-01`, `DEC-20261112-postgresql-without-sqlite-fallback`, явный HTTP `503` при недоступной PostgreSQL) и перевести `SessionDataModel.user_id` на доверенный principal `String(128)` с персональной изоляцией (`OBS-02`, `services/workouts-service/workouts_service/supplements/`).
  - [x] Убрать захардкоженный `'user_id': 1` при открытии из `workout_detail_screen.dart` и удалить технические поля `Session ID`, `User ID`, `Workout ID` в форме `nutrition_plan_create.dart`.
  - [x] Свести `calendar_plans.nutrition_plan` и `supplements/session_data` в единую модель (`nutrition_targets`, `/workouts/supplements/target` & `/overview`, обновлённый `NutritionPlanActive`, `DEC-20261213-nutrition-unified-model-direction`) и применить идемпотентную миграцию `session_data.user_id` (`VARCHAR(128)`) на живой локальной PostgreSQL БД `workout_supplements` (`migrate_supplements_pg.py`).

### Предрелизные заглушки
- [ ] Заменить плейсхолдеры юрлица, адреса, юрисдикции и email (`[Operator / Legal Entity Name]`, `*.example`) в `../workoutapp_clients/flutter_app/lib/config/constants/legal_constants.dart` *(отложено до регистрации юрлица/домена по `DEC-20261213-client-surfaces-and-l10n-scope`; предупреждения сохраняются)*.
- [x] Заменить стоковый `FlutterLogo(size: 80)` на фирменный брендированный знак приложения в `../workoutapp_clients/flutter_app/lib/features/auth/sign_in_screen.dart`.

---

## P1 — Сырые пользовательские сценарии

### Чат «тренер ↔ атлет» (Messaging)
- [x] Подключить WebSocket из `messaging-service/websocket_handler.py` в клиент `messaging_service.dart` и `coach_chat_screen.dart` (включая JWT-проверку `/messaging/ws`, нормализацию `firebase_uid_to_uuid` и REST → WS broadcast).
- [x] Привести `coach_chat_screen.dart` к базовому UX мессенджера:
  - [x] отображать имя отправителя вместо сырого `sender_id.toUpperCase()`;
  - [x] визуально разделять свои и чужие сообщения;
  - [x] исправить захардкоженную роль `'role': 'coach'` в AI-контексте (для атлета должна быть роль атлета);
  - [x] добавить список диалогов (`MessagesInboxScreen` + `last_message`/`unread_count`), курсорную пагинацию истории (`before`), статусы доставки/прочтения (REST `ack` + WS `delivered`/`read`) и регистрацию push-токенов (`POST`/`DELETE /messaging/push-tokens`). *(Фактическая отправка FCM/APNs требует production-ключей Firebase Admin/APNs.)*

### Социальная лента (Social Feed)
- [x] Сделать кликабельными автора/аватар поста для перехода в `PublicUserProfileScreen` (`social_feed_screen.dart`).
- [x] Исправить гонку при лайке: дождаться `await socialSvc.toggleReaction(...)` с оптимистичным обновлением и откатом при ошибке.
- [x] Подключить комментарии в UI (`_CommentsSheet` через `getPostComments` + `addComment`) и подписки (`Follow`/`Following` через `social-service/subscriptions.py`).
- [x] Добавить редактирование/удаление своих постов (`PATCH`/`DELETE /social/posts/{post_id}` + `InstrumentDialog`) и курсорную пагинацию ленты (`Load more`).

### Тренировки, таймер и лог истории
- [x] Добавить таймер отдыха между подходами (`RestTimerModule` / `RestTimerController`) в `workout_detail_screen.dart` с пресетами `60s`/`90s`/`120s`/`180s`, `-15s`/`+15s` и автозапуском при завершении подхода в активной сессии.
- [ ] Доработать `session_log_screen.dart`:
  - [x] убрать диагностический блок `RAW PROGRESS` (`Diagnostics only: JSON with a "completed" key...`) из пользовательского UI;
  - [x] отформатировать длительность в человекочитаемый вид (`formatSessionDuration`) вместо сырых секунд (`... s`) и убрать технический `WORKOUT ID`;
  - [x] показывать состояние ошибки с кнопкой Retry при сбое `_loadWorkout()` вместо тихого `catch (_) {}`;
  - [ ] проверить отображение завершённых подходов из истории на живой БД/реальных сессиях.

### AI-ассистент (чат-оверлей)
- [x] Добавить осмысленный empty state в `chat_screen.dart` (обсидиановый `InstrumentSurface` с приветствием и быстрыми подсказками).
- [x] Решить сохранение/восстановление истории чата: `SessionStartedEvent` в `chat_provider.dart` больше не очищает `messages` при реконнекте, добавлены `clearHistory()` и кэширование последних 40 сообщений в `SharedPreferences`.
- [ ] Проверить, какие tool-ответы `agent-service` нуждаются в UI-виджетах помимо `applied_plan` и `applied_schedule_shift` (`tool_widget_factory.dart`).

### Макросы (Macros)
- [ ] Проверить и закрыть оставшийся жизненный цикл вставки мезоцикла и политику частичного сбоя (см. `docs/architecture/system-map.md`, `docs/architecture/change-roadmap.md` — `make-rule-execution-outcomes-explicit`; базовый atomic set preview/apply уже реализован в `atomic-set-macros`).

---

## P2 — Полировка UI, локализация и техдолг

- [x] Убрать технические хвосты в карточках и инструментах профиля:
  - [x] `my_coaches_screen.dart`: убрать строки `COACH LINK · #N` и `Channel: <id | not created>`;
  - [x] `user_profile_screen.dart` (генератор аватара): убрать упоминание модели `fofr/sdxl-emoji` и сделать кликабельной кнопку рандомизации промпта (`Icons.casino_outlined`).
- [x] Долокализовать оставшиеся захардкоженные английские строки (~34 пользовательских экрана Flutter + `RestTimerModule`) в `app_en.arb` и `app_uk.arb` *(1702 ключа со 100% паритетом EN + UK по `DEC-20261213-client-surfaces-and-l10n-scope`)*.
- [x] Заменить явные заглушки в `user_analytics_service.dart` (`resolveUserExperienceLevel` с fallback `'unknown'`, `calculateDropoutRate` с реальным `totalActivePlans`).
- [x] Запланировать и реализовать интеграцию `tg_bot/` с основным REST API отдельным OpenSpec change (`tg-bot-api-integration`: `WorkoutApiClient`, `/link <uid>`, миграция всех хендлеров без SQLite `bot.db`, 10/10 pytest).
