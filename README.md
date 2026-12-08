# Учебный backend веб-портала

Демонстрационная реализация по теме ОКВЭД 63.12: приём пользовательских публикаций, модерация, публикация разрешённого контента и аудит действий. Интерфейс администратора и настоящий вход пользователей в учебный стенд не входят.

## Состав проекта

- `implementation/src/portal_service.py` — HTTP API, проверка ролей, жизненный цикл публикации и структурированные события.
- `implementation/sql/schema.sql` — таблицы публикаций, решений, апелляций и аудита для PostgreSQL.
- `implementation/config/nginx.conf` — балансировка запросов между двумя экземплярами API и сокращённый access log.
- `implementation/docker-compose.yml` — PostgreSQL, два API-сервиса и NGINX.
- `implementation/src/estimate_load.py` — расчёт сценарной пиковой нагрузки.
- `implementation/tests/smoke_test.py` — сквозные проверки запущенного стенда.

## Запуск

Из корня репозитория:

```powershell
docker compose -f implementation/docker-compose.yml up --build -d
docker compose -f implementation/docker-compose.yml ps
```

API доступно через NGINX по `http://127.0.0.1:8081`. Проверка готовности: `GET /health`; метрики конкретного экземпляра: `GET /metrics`. Данные PostgreSQL сохраняются в Docker volume `portal_db`.

Остановить сервисы, сохранив данные:

```powershell
docker compose -f implementation/docker-compose.yml down
```

Удаление данных стенда:

```powershell
docker compose -f implementation/docker-compose.yml down -v
```

Последняя команда удаляет локальную базу проекта.

## Жизненный цикл и API

Роли стенда передаются заголовками `X-Actor-Role` и `X-Actor-Ref`. Это учебная заглушка авторизации: заголовки не удостоверяют личность и не защищают опубликованный в интернете сервис. Значения `X-Actor-Ref` должны быть псевдонимами, без имени, адреса или других прямых идентификаторов.

| Действие | Запрос | Результат |
| --- | --- | --- |
| Отправить публикацию | `POST /contents` (роль `author`) | `pending` |
| Просмотреть очередь | `GET /moderation/queue` (роль `moderator`) | `pending` или `needs_review` |
| Решение модератора | `POST /contents/{id}/moderation` | `allowed` → `approved`; `prohibited` → `rejected`; `detailed_review` → `needs_review` |
| Опубликовать разрешённое | `POST /contents/{id}/publish` (роль `moderator`) | `published` |
| Просмотреть опубликованное | `GET /contents` | Только опубликованные записи |
| Оспорить отказ | `POST /contents/{id}/appeals` (автор публикации) | `open` |
| Разрешить апелляцию | `POST /appeals/{id}/resolve` (роль `moderator`) | `upheld` или `overturned` |

Отказ модератора требует `reason_code`: `spam`, `prohibited_content`, `personal_data`, `copyright` или `other`. Автор видит последнее решение, человекочитаемую причину и публичную заметку в `GET /contents/{id}`. Для всех операций изменения состояния в одной транзакции с изменением данных создаётся запись аудита. В аудит не попадают текст публикации, IP-адрес или User-Agent. Журнал NGINX содержит время, метод, URI без query-параметров, статус и длительность.

Пример PowerShell:

```powershell
$base = "http://127.0.0.1:8081"
$author = @{ "X-Actor-Role" = "author"; "X-Actor-Ref" = "author-demo" }
$moderator = @{ "X-Actor-Role" = "moderator"; "X-Actor-Ref" = "moderator-demo" }
$item = Invoke-RestMethod -Uri "$base/contents" -Method Post -Headers $author `
  -ContentType "application/json" -Body (@{ title = "Демо-публикация"; body = "Учебный текст" } | ConvertTo-Json)
$id = $item.content_id
Invoke-RestMethod -Uri "$base/contents/$id/moderation" -Method Post -Headers $moderator `
  -ContentType "application/json" -Body (@{ decision = "allowed" } | ConvertTo-Json)
Invoke-RestMethod -Uri "$base/contents/$id/publish" -Method Post -Headers $moderator
Invoke-RestMethod -Uri "$base/contents" -Method Get
```

Проверить API и негативные сценарии на запущенном стенде:

```powershell
python implementation/tests/smoke_test.py
```

Проверить отказоустойчивость: выполнить `docker compose -f implementation/docker-compose.yml stop api-1`, затем повторить `GET /health` и запрос публикации; после проверки запустить экземпляр командой `docker compose -f implementation/docker-compose.yml start api-1`.

Событийный endpoint `POST /events` сохранён для совместимости с первыми проверками макета. В теле разрешены только тип события, псевдонимный автор и код причины; произвольные поля не сохраняются.

## Оценка пиковой нагрузки

Пример сценарного расчёта:

```powershell
python implementation/src/estimate_load.py --users 20000 --requests-per-user 40 --peak-factor 5 --reserve 0.30
```

При этих допущениях получается 800 000 запросов в сутки, 9,26 запроса/с в среднем и около 60,19 запроса/с в расчётный пик с резервом; после округления вверх — 61 запрос/с. Это оценка по заданным параметрам, а не результат нагрузочного испытания.

## Границы учебного решения

Стенд предназначен для локального показа архитектуры и API. В нём нет настоящей аутентификации, TLS, очереди модераторов, очистки пользовательского текста, резервного копирования или нагрузочного профиля. Пароль PostgreSQL в Compose демонстрационный. Эти ограничения следует учитывать при описании результата и не представлять проект как продукционную систему.

## Файлы отчёта

Каталог `report/` в `.gitignore`: локальные DOCX-файлы пока содержат шаблонные страницы и чужие идентификационные сведения. Их следует редактировать отдельно, заменив первые страницы на собственные утверждённые документы.
