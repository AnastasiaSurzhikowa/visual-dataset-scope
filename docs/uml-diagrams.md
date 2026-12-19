# UML-диаграммы Visual Dataset Scope

Диаграммы отражают реализованную структуру проекта: локальные модели
`backend/app/models.py`, публичную конфигурацию `/api/cloud/config`,
клиентскую логику `frontend/cloud.js` и облачную схему
`scripts/supabase_setup.sql`. Их можно использовать в разделе
«Проектирование системы» отчёта. Полный состав полей БД приведён
в `database-schema.md`; ниже показаны ключевые атрибуты.

## 1. Диаграмма классов локальной модели данных

```mermaid
classDiagram
    direction TB
    class Dataset {
        +UUID id
        +str name
        +str description
        +int data_revision
        +int labels_revision
    }
    class ImageRecord {
        +UUID id
        +UUID dataset_id
        +str relative_path
        +str storage_key
        +str label
        +str sha256
        +bool excluded_from_export
    }
    class AnalysisRun {
        +UUID id
        +UUID dataset_id
        +str status
        +str model_name
        +str embeddings_key
        +dict config
        +dict metrics
    }
    class AnalysisItem {
        +UUID run_id
        +UUID image_id
        +int embedding_index
        +float pca_x
        +float pca_y
        +str label_snapshot
    }
    class ReviewDecision {
        +UUID dataset_id
        +str issue_key
        +str decision
        +int data_revision
        +int labels_revision
    }
    class StabilityRun {
        +UUID id
        +UUID dataset_id
        +UUID source_run_id
        +str status
        +dict config
        +int progress
        +str result_key
        +dict metrics
    }
    Dataset "1" --> "0..*" StabilityRun : имеет эксперименты
    AnalysisRun "1" --> "0..*" StabilityRun : исходные признаки
    Dataset "1" --> "0..*" ImageRecord : содержит
    Dataset "1" --> "0..*" AnalysisRun : имеет запуски
    Dataset "1" --> "0..*" ReviewDecision : хранит решения
    AnalysisRun "1" --> "0..*" AnalysisItem : содержит результаты
    ImageRecord "1" --> "0..*" AnalysisItem : участвует в анализе
```

**Рисунок — Диаграмма классов локальной модели данных Visual Dataset Scope.**

Основной класс Dataset представляет коллекцию изображений. Каждый ImageRecord
принадлежит одному датасету и хранит метаданные, текущую метку, SHA-256 и ссылку
на файл. Атрибут label может отсутствовать: изображения без разметки тоже
поддерживаются. Сами изображения находятся в файловом хранилище.

AnalysisRun описывает отдельный запуск обработки: состояние, модель,
конфигурацию, метрики и путь к массиву эмбеддингов. Один запуск включает
результаты AnalysisItem для обработанных изображений. AnalysisItem связывает
изображение с запуском, индексом строки в массиве признаков и координатами PCA.
Составной ключ этой записи — run_id и image_id. Значения embeddings_key и
label_snapshot также могут отсутствовать в предусмотренных моделью случаях.

ReviewDecision хранит последнее решение пользователя по предложению системы:
accepted или dismissed. Составной ключ — dataset_id и issue_key. Номера редакций
позволяют отличать решения для разных состояний данных. Прямых внешних ключей
из ReviewDecision на изображение или запуск нет: предложение определяется
issue_key. Все показанные связи соответствуют внешним ключам локальной БД.

StabilityRun описывает отдельный эксперимент устойчивости, связанный с датасетом
и исходным анализом. Конфигурация, прогресс и метрики хранятся в БД, а полные
отчёты и матрицы признаков — в файловом хранилище.

## 2. Диаграмма последовательности работы облачного профиля

Ниже приведён успешный сценарий входа в уже созданную учётную запись
и сохранения настроек. При первом входе отсутствующие строки профиля
и настроек создаются клиентом через Data API. Подтверждение почты
выполняется предварительно, если оно включено в Supabase Auth.

```mermaid
sequenceDiagram
    actor User as Пользователь
    participant UI as Интерфейс
    participant API as FastAPI
    participant Auth as Supabase Auth
    participant Data as Supabase Data API

    UI->>API: GET /api/cloud/config
    API-->>UI: URL проекта и publishable key
    User->>UI: Вводит почту и пароль
    UI->>Auth: POST /auth/v1/token, grant_type=password
    Auth-->>UI: Access token и refresh token
    UI->>Auth: GET /auth/v1/user с access token
    Auth-->>UI: Подтверждённая учётная запись
    UI->>Data: Читает свой профиль и настройки
    Note over Data: PostgreSQL: vds_profiles и vds_user_settings<br/>Права и RLS ограничивают доступ своими записями
    Data-->>UI: Имя профиля и сохранённые настройки
    UI-->>User: Показывает профиль и применяет оформление
    User->>UI: Меняет размер страницы и сохраняет
    UI->>UI: Сохраняет локально и отмечает отправку
    UI->>Data: UPSERT vds_user_settings с access token
    Data-->>UI: Сохранённая запись и updated_at
    UI-->>User: Настройки сохранены в облаке
```

**Рисунок — Диаграмма последовательности входа и сохранения облачных настроек.**

FastAPI предоставляет браузеру публичные параметры подключения. Регистрация
и вход выполняются напрямую через Supabase Auth по HTTPS. Пароль не
записывается в локальную базу приложения. Для запросов к собственным данным
браузер использует пользовательский access token; publishable key сам по себе
не предоставляет доступ к строкам других пользователей.

После успешного входа браузер получает имя профиля из vds_profiles и настройки
из vds_user_settings. При сохранении пользовательских параметров приложение
сначала сохраняет их в браузере, затем отправляет в облако. Сообщение об
облачном сохранении появляется после успешного ответа Data API.
При недоступности сети изменения остаются для повторной отправки.

Диаграмма показывает успешный сценарий; обработка ошибок, обновление токенов
и подтверждение почты в неё не включены, чтобы сохранить читаемость.
Изображения, датасеты и результаты анализа остаются на локальном сервере.
Облачный профиль не является владельцем локальных датасетов и не создаёт
для них отдельное пространство на каждого пользователя.
