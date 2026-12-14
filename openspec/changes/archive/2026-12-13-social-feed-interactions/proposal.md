# Proposal: Social Feed Post Mutations (Owner Edit & Delete)

## Why

В `social-service` уже реализованы создание и чтение постов (`POST/GET /social/posts` с курсорной пагинацией), комментарии (`POST/GET /social/posts/{post_id}/comments`), реакции (`POST /social/posts/{post_id}/reactions`) и подписки (`POST/DELETE /social/follow/{user_id}`, `GET /social/subscriptions`). Однако отсутствуют эндпоинты редактирования и удаления собственного поста, без которых пользователь социальной ленты не может исправить опечатку или удалить ошибочно опубликованную запись.

## What Changes

- **Редактирование собственного поста (`PATCH /social/posts/{post_id}` в `social-service/posts.py`):**
  - Принимает `PostUpdate` (`content: str | None`, `scope: str | None` с той же валидацией, что при создании: непустой `content <= 5000`, допустимый `scope in {'public', 'followers', 'private'}`).
  - Проверяет существование поста (`deleted_at IS NULL` → иначе `404`) и владение (`post.firebase_uid == user_id` → иначе `403 Forbidden`).
  - Обновляет поля, `updated_at`, сохраняет outbox-событие `social.post.updated` и возвращает `PostResponse`.
- **Удаление собственного поста (`DELETE /social/posts/{post_id}` в `social-service/posts.py`):**
  - Проверяет существование поста (`deleted_at IS NULL` → иначе `404`) и владение (`post.firebase_uid == user_id` → иначе `403 Forbidden`).
  - Выполняет мягкое удаление (`post.deleted_at = datetime.utcnow()`), сохраняет outbox-событие `social.post.deleted` и возвращает `{"deleted": true, "id": str(post.id)}`.
  - Удалённые посты не возвращаются в `GET /social/posts` и `GET /social/posts/{post_id}`.
- **Автотесты (`social-service/test_post_mutations.py`):**
  - Проверки `PATCH` и `DELETE` владельцем, отказ `403` при попытке изменить/удалить чужой пост, исключение удалённого поста из ленты и `404` при повторном обращении.

## Capabilities

### New Capabilities
- `social-post-mutations`: редактирование и мягкое удаление постов социальной ленты с проверкой владения (`ACCESS`).

## Impact

- **Карта возможностей (`docs/architecture/system-map.md`):** контур `EVENTS / social` (`social-service/posts.py`) и потребитель `CLIENT / Flutter` (`SocialFeedScreen`, `SocialService` в парном change `social-feed-interactions`).
- **Применимые принятые контракты:**
  - `ACCESS` (`docs/decisions/DEC-20261112-access-contract.md`): инициатор берётся из доверенного `X-User-Id` (`get_user_id`), редактировать/удалять пост может только его автор (`post.firebase_uid == user_id`).
  - `COMPAT` (`docs/decisions/DEC-20261112-contract-compatibility.md`): добавление `PATCH`/`DELETE` обратно совместимо с существующими эндпоинтами `social-service` и `gateway/gateway_app/routes/social.py` (gateway уже проксирует `PATCH` и `DELETE`).
- **Non-goals:** модерация постов администраторами, редактирование/удаление комментариев, загрузка медиавложений.
