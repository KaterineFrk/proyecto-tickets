# Modelo de datos — Mesa de atención con Telegram

Este documento describe el esquema relacional del proyecto. Explica qué guarda cada tabla, qué reglas impone la propia base de datos y cuáles quedan a cargo de la aplicación.

- **Motor:** MariaDB 11.4.
- **Acceso a datos:** SQLAlchemy 2 con PyMySQL.
- **Migraciones:** Alembic.

## Índice

1. [Convenciones generales](#1-convenciones-generales)
2. [Tablas](#2-tablas)
3. [Diagrama de relaciones](#3-diagrama-de-relaciones)
4. [Historias de usuario y su soporte en el modelo](#4-historias-de-usuario-y-su-soporte-en-el-modelo)
5. [Garantías principales](#5-garantías-principales)
6. [Migraciones de Alembic](#6-migraciones-de-alembic)
7. [Datos semilla](#7-datos-semilla)
8. [Riesgos, decisiones discutibles y límites](#8-riesgos-decisiones-discutibles-y-límites)

---

## 1. Convenciones generales

| Tema | Decisión |
| --- | --- |
| Charset | `utf8mb4` en la base y en todas las tablas, con collation por defecto `utf8mb4_uca1400_ai_ci` (no distingue mayúsculas ni acentos). |
| Columnas binarias exactas | `request_key`, `token_hash`, `secret_hash`, `key_prefix` y `tg_claim_token` usan `ascii_bin`. Así se comparan byte a byte: `"ABC"`, `"abc"` y `"abc "` son valores distintos. |
| Email | Usa la collation por defecto, que no distingue mayúsculas. La aplicación lo guarda siempre en minúsculas. |
| Llaves primarias | `BIGINT UNSIGNED AUTO_INCREMENT`. |
| Fechas | `DATETIME(6)` en UTC, generadas por la aplicación. No se usa `CURRENT_TIMESTAMP` ni `TIMESTAMP`. La conexión fija `time_zone = '+00:00'`. La API devuelve las fechas en ISO 8601 con sufijo `Z`. |
| Booleanos | `BOOLEAN` (`TINYINT(1)`). |
| Enumeraciones | `VARCHAR` con `CHECK ... IN (...)`. No se usa `ENUM` nativo. |
| Textos de negocio | Se guardan ya normalizados por la aplicación: espacios extremos recortados y la referencia vacía convertida en `NULL`. La base solo exige longitud mínima y máxima. |
| Borrado | Todas las llaves foráneas usan `ON DELETE RESTRICT ON UPDATE RESTRICT`, porque el alcance no incluye eliminar nada. |
| Aislamiento | Todas las tablas con datos del negocio llevan `org_id`. Las tablas referidas por llaves foráneas compuestas declaran `UNIQUE (org_id, id)`. |
| Índices de las FK | MariaDB exige un índice cuyas primeras columnas sean las de cada llave foránea; si no existe, lo crea por su cuenta con otro nombre. Para que el esquema sea explícito y coincida con los modelos, cada FK compuesta que no está cubierta por otro índice tiene un índice `ix_*` declarado (seis en total, marcados como «índice de FK» en cada tabla). La migración crea las FK al final, después de los índices. |

**Llaves foráneas compuestas con columnas nulas.** MariaDB solo verifica una llave foránea compuesta cuando todas sus columnas tienen valor (semántica `MATCH SIMPLE`). Por eso `tickets.assignee_id` puede ser `NULL` en `PENDIENTE`. Cuando tiene valor, el par `(org_id, assignee_id)` tiene que existir en `users`.

---

## 2. Tablas

En las tablas de columnas, «Nulo» indica si la columna admite `NULL`.

### 2.1 `organizations`

Organización de soporte: el proveedor y su equipo. Es el ámbito de aislamiento.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| name | VARCHAR(100) | No | |
| created_at | DATETIME(6) | No | |

- `UNIQUE (name)`

### 2.2 `client_companies`

Empresa cliente atendida por una organización. No es una organización independiente.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | FK → `organizations(id)` |
| name | VARCHAR(150) | No | |
| created_at | DATETIME(6) | No | |

- `UNIQUE (org_id, id)`: destino de las llaves foráneas compuestas.
- `UNIQUE (org_id, name)`

### 2.3 `users`

Personas que usan el panel. Cada usuario pertenece a una sola organización.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | FK → `organizations(id)` |
| email | VARCHAR(254) | No | En minúsculas; collation por defecto |
| full_name | VARCHAR(120) | No | Se muestra como «Tomado por …» |
| role | VARCHAR(16) | No | `ADMIN` o `AGENTE` |
| password_hash | VARCHAR(255) | No | Hash Argon2 (argon2-cffi) |
| is_active | BOOLEAN | No | |
| created_at | DATETIME(6) | No | |

- `UNIQUE (email)`: único global, porque el login no pide organización.
- `UNIQUE (org_id, id)`
- `CHECK (role IN ('ADMIN', 'AGENTE'))`

### 2.4 `sessions`

Sesiones web con token opaco. El cliente recibe `secrets.token_urlsafe(32)` y la base solo guarda su hash SHA-256.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| user_id | BIGINT UNSIGNED | No | FK → `users(id)` |
| token_hash | CHAR(64) `ascii_bin` | No | SHA-256 en hexadecimal |
| created_at | DATETIME(6) | No | |
| expires_at | DATETIME(6) | No | |
| revoked_at | DATETIME(6) | Sí | Lo fija el logout |

- `UNIQUE (token_hash)`
- `INDEX (user_id)`
- `CHECK (expires_at > created_at)`

Una sesión es válida si `revoked_at IS NULL`, `expires_at > ahora` y el usuario está activo. Se comprueba en cada petición, uniendo con `users`. La sesión no lleva `org_id` propio: la organización se obtiene siempre del usuario.

### 2.5 `integration_credentials`

Credenciales de la API para aplicaciones externas. Cada una está asociada a una empresa cliente de su organización.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | |
| client_company_id | BIGINT UNSIGNED | No | |
| name | VARCHAR(100) | No | Nombre descriptivo |
| key_prefix | VARCHAR(16) `ascii_bin` | No | Parte no secreta: 12 caracteres hexadecimales; sirve para identificar la credencial en logs |
| secret_hash | CHAR(64) `ascii_bin` | No | SHA-256 del secreto |
| is_active | BOOLEAN | No | |
| created_at | DATETIME(6) | No | |

- FK `(org_id, client_company_id)` → `client_companies(org_id, id)`
- `UNIQUE (key_prefix)`, `UNIQUE (secret_hash)`
- `UNIQUE (org_id, id)`
- `UNIQUE (org_id, id, client_company_id)`: destino de la FK de tres columnas desde `tickets`.
- `INDEX ix_integration_credentials_company (org_id, client_company_id)`: índice de FK.

**Formato de la credencial:** `<prefijo>_<secreto>`.

- `prefijo`: 12 caracteres hexadecimales (`secrets.token_hex(6)`). Se guarda tal cual en `key_prefix`.
- `secreto`: `secrets.token_urlsafe(32)`. **El hash SHA-256 se calcula solo sobre el secreto**, no sobre el valor completo, y es lo único que se guarda (`secret_hash`).
- El prefijo no contiene `_`, así que el valor se separa sin ambigüedad en el **primer** `_`, aunque el secreto también contenga `_`.

El valor completo se muestra una sola vez, cuando se genera. El consumidor lo envía como `Authorization: Bearer <prefijo>_<secreto>`. El servidor lo separa, busca la credencial por `key_prefix` y compara el SHA-256 del secreto con `secret_hash` en tiempo constante.

### 2.6 `telegram_destinations`

Chat de Telegram donde se publican los avisos de cada organización.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | FK → `organizations(id)` |
| chat_id | BIGINT | No | ID de Telegram; en grupos es negativo |
| is_simulated | BOOLEAN | No | `1` = destino de pruebas, nunca se envía a Telegram real |
| created_at | DATETIME(6) | No | |

- `UNIQUE (org_id)`: un destino por organización.
- `UNIQUE (chat_id)`: un chat no puede pertenecer a dos organizaciones. Esto evita que la configuración simulada de Vertex apunte al chat real de Nexo.

### 2.7 `telegram_links`

Vínculo entre una cuenta de Telegram y un usuario.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | |
| user_id | BIGINT UNSIGNED | No | |
| tg_user_id | BIGINT | No | `from.id` de Telegram |
| created_at | DATETIME(6) | No | |

- FK `(org_id, user_id)` → `users(org_id, id)`
- `UNIQUE (tg_user_id)`: una cuenta de Telegram corresponde a un solo usuario.
- `UNIQUE (user_id)`: un usuario tiene como máximo un vínculo.
- `INDEX ix_telegram_links_org_user (org_id, user_id)`: índice de FK.

Pertenecer al grupo o tener cierto nombre de usuario en Telegram no da ningún permiso. Solo cuenta este vínculo.

### 2.8 `tickets`

Solicitudes de soporte.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK; identificador visible y estable |
| org_id | BIGINT UNSIGNED | No | FK → `organizations(id)` |
| client_company_id | BIGINT UNSIGNED | No | |
| title | VARCHAR(120) | No | |
| description | VARCHAR(4000) | No | |
| priority | VARCHAR(8) | No | `ALTA`, `NORMAL` o `BAJA` |
| priority_rank | TINYINT UNSIGNED | No | 1, 2 o 3; se usa para ordenar |
| status | VARCHAR(16) | No | `PENDIENTE`, `EN_ATENCION` o `RESUELTA` |
| external_reference | VARCHAR(200) | Sí | `NULL` si está vacía |
| origin | VARCHAR(16) | No | `USUARIO` o `INTEGRACION` |
| created_by_user_id | BIGINT UNSIGNED | Sí | Solo si el origen es `USUARIO` |
| created_by_credential_id | BIGINT UNSIGNED | Sí | Solo si el origen es `INTEGRACION` |
| assignee_id | BIGINT UNSIGNED | Sí | Responsable |
| taken_at | DATETIME(6) | Sí | |
| resolution_comment | VARCHAR(4000) | Sí | |
| resolved_at | DATETIME(6) | Sí | |
| created_at | DATETIME(6) | No | |
| updated_at | DATETIME(6) | No | |
| state_version | INT UNSIGNED | No | 1 al crear; +1 en cada toma o resolución |
| tg_chat_id | BIGINT | Sí | Chat al que pertenece `tg_message_id` |
| tg_message_id | BIGINT | Sí | Mensaje de aviso guardado |
| tg_sync_status | VARCHAR(16) | No | `PENDIENTE`, `ENVIANDO`, `SINCRONIZADO` o `FALLIDO` |
| tg_last_error | VARCHAR(500) | Sí | Detalle del último fallo, sin secretos |
| tg_claim_token | CHAR(32) `ascii_bin` | Sí | Token de quien reclamó el envío |
| tg_claim_expires_at | DATETIME(6) | Sí | Vencimiento del reclamo |
| tg_synced_version | INT UNSIGNED | Sí | `state_version` que refleja Telegram; `NULL` = nunca sincronizado |

**Llaves foráneas compuestas:**

| Columnas | Referencia | Garantiza |
| --- | --- | --- |
| `(org_id, client_company_id)` | `client_companies(org_id, id)` | La empresa cliente es de la misma organización |
| `(org_id, assignee_id)` | `users(org_id, id)` | El responsable es de la misma organización |
| `(org_id, created_by_user_id)` | `users(org_id, id)` | El creador humano es de la misma organización |
| `(org_id, created_by_credential_id, client_company_id)` | `integration_credentials(org_id, id, client_company_id)` | La credencial es de la misma organización **y** la empresa del ticket es la de la credencial |

**Claves únicas:**

- `UNIQUE (org_id, id)`: destino de las FK desde `ticket_events` e `idempotency_keys`.

**CHECK:**

```sql
-- Valores permitidos
CHECK (priority IN ('ALTA', 'NORMAL', 'BAJA'))
CHECK (status IN ('PENDIENTE', 'EN_ATENCION', 'RESUELTA'))
CHECK (origin IN ('USUARIO', 'INTEGRACION'))
CHECK (tg_sync_status IN ('PENDIENTE', 'ENVIANDO', 'SINCRONIZADO', 'FALLIDO'))

-- priority_rank coherente con priority
CHECK ((priority = 'ALTA'   AND priority_rank = 1)
    OR (priority = 'NORMAL' AND priority_rank = 2)
    OR (priority = 'BAJA'   AND priority_rank = 3))

-- Longitudes mínimas (las máximas las da VARCHAR)
CHECK (CHAR_LENGTH(title) >= 1)
CHECK (CHAR_LENGTH(description) >= 1)
CHECK (external_reference IS NULL OR CHAR_LENGTH(external_reference) >= 1)
CHECK (resolution_comment IS NULL OR CHAR_LENGTH(resolution_comment) >= 1)

-- Coherencia de estado
CHECK (
     (status = 'PENDIENTE'
        AND assignee_id IS NULL AND taken_at IS NULL
        AND resolution_comment IS NULL AND resolved_at IS NULL)
  OR (status = 'EN_ATENCION'
        AND assignee_id IS NOT NULL AND taken_at IS NOT NULL
        AND resolution_comment IS NULL AND resolved_at IS NULL)
  OR (status = 'RESUELTA'
        AND assignee_id IS NOT NULL AND taken_at IS NOT NULL
        AND resolution_comment IS NOT NULL AND resolved_at IS NOT NULL)
)
CHECK (taken_at IS NULL OR taken_at >= created_at)
CHECK (resolved_at IS NULL OR resolved_at >= taken_at)

-- Origen: exactamente un creador, coherente con el origen
CHECK (
     (origin = 'USUARIO'     AND created_by_user_id IS NOT NULL AND created_by_credential_id IS NULL)
  OR (origin = 'INTEGRACION' AND created_by_user_id IS NULL     AND created_by_credential_id IS NOT NULL)
)

-- Telegram: chat y mensaje van juntos
CHECK ((tg_chat_id IS NULL) = (tg_message_id IS NULL))

-- Telegram: el reclamo existe solo mientras se está enviando
CHECK (
     (tg_sync_status = 'ENVIANDO'
        AND tg_claim_token IS NOT NULL AND tg_claim_expires_at IS NOT NULL)
  OR (tg_sync_status <> 'ENVIANDO'
        AND tg_claim_token IS NULL AND tg_claim_expires_at IS NULL)
)

-- Telegram: SINCRONIZADO significa que el mensaje refleja el estado actual
CHECK (tg_synced_version IS NULL OR tg_synced_version <= state_version)
CHECK (tg_sync_status <> 'SINCRONIZADO'
       OR (tg_synced_version IS NOT NULL AND tg_synced_version = state_version))
```

**Por qué el `IS NOT NULL` explícito.** En SQL, `x = NULL` no da falso, da `NULL` (desconocido), y un CHECK solo rechaza la fila cuando la expresión es falsa. Sin esa condición, un ticket `SINCRONIZADO` con `tg_synced_version` en `NULL` pasaría el CHECK. Con ella, la expresión queda en falso y la base lo rechaza.

**Índices:**

| Índice | Uso |
| --- | --- |
| `(org_id, status, priority_rank, created_at, id)` | Listado por estado y orden de Pendientes: prioridad → antigüedad → id ascendente |
| `(org_id, assignee_id, status, priority_rank, created_at, id)` | «Mis solicitudes» (`EN_ATENCION` del agente) en el mismo orden que la cola, sin filesort (revisión `0003`); también sirve a la FK del responsable |
| `(org_id, created_by_credential_id, client_company_id)` | FK de la credencial y listado «solo las creadas con mi credencial» |
| `(org_id, client_company_id)` | FK de la empresa cliente |
| `(org_id, created_by_user_id)` | FK del creador humano |

**Desempate de Pendientes:** si dos tickets tienen la misma prioridad y el mismo `created_at`, se ordenan por `id` ascendente. El id es único e inmutable, así que el orden es estable.

### 2.9 `ticket_events`

Historial de solo inserción: creación, toma, notas y resolución, cada uno con actor y fecha. El texto de las notas vive aquí. El comentario de resolución vive en `tickets.resolution_comment`.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | |
| ticket_id | BIGINT UNSIGNED | No | |
| event_type | VARCHAR(16) | No | `CREACION`, `TOMA`, `NOTA` o `RESOLUCION` |
| actor_user_id | BIGINT UNSIGNED | Sí | |
| actor_credential_id | BIGINT UNSIGNED | Sí | Solo en `CREACION` por integración |
| body | VARCHAR(4000) | Sí | Texto de la nota; solo en `NOTA` |
| once_key | VARCHAR(16) | Sí | Columna generada `PERSISTENT` (ver abajo) |
| created_at | DATETIME(6) | No | |

- FK `(org_id, ticket_id)` → `tickets(org_id, id)`
- FK `(org_id, actor_user_id)` → `users(org_id, id)`
- FK `(org_id, actor_credential_id)` → `integration_credentials(org_id, id)`
- `once_key VARCHAR(16) AS (CASE WHEN event_type <> 'NOTA' THEN event_type END) PERSISTENT`
- `UNIQUE (ticket_id, once_key)`: como mucho una `CREACION`, una `TOMA` y una `RESOLUCION` por ticket. Las notas tienen `once_key = NULL`, así que pueden repetirse.
- `INDEX ix_ticket_events_history (org_id, ticket_id, created_at, id)`: historial en orden cronológico; también sirve a la FK del ticket.
- `INDEX ix_ticket_events_actor_user (org_id, actor_user_id)`: índice de FK.
- `INDEX ix_ticket_events_actor_credential (org_id, actor_credential_id)`: índice de FK.

```sql
CHECK (event_type IN ('CREACION', 'TOMA', 'NOTA', 'RESOLUCION'))
-- Exactamente un actor
CHECK ((actor_user_id IS NULL) <> (actor_credential_id IS NULL))
-- Una credencial solo puede crear
CHECK (actor_credential_id IS NULL OR event_type = 'CREACION')
-- body obligatorio en NOTA y prohibido en el resto
CHECK ((event_type = 'NOTA') = (body IS NOT NULL))
CHECK (body IS NULL OR CHAR_LENGTH(body) >= 1)
```

Dos triggers, `BEFORE UPDATE` y `BEFORE DELETE`, rechazan cualquier modificación con `SIGNAL SQLSTATE '45000'` (sección 6).

### 2.10 `idempotency_keys`

Deduplicación de creaciones por API. No expira y sobrevive a reinicios.

| Columna | Tipo | Nulo | Notas |
| --- | --- | --- | --- |
| id | BIGINT UNSIGNED | No | PK |
| org_id | BIGINT UNSIGNED | No | |
| credential_id | BIGINT UNSIGNED | No | |
| request_key | VARCHAR(100) `ascii_bin` | No | Elegido por el consumidor |
| payload_hash | CHAR(64) `ascii_bin` | No | SHA-256 del payload normalizado |
| ticket_id | BIGINT UNSIGNED | No | Ticket creado |
| created_at | DATETIME(6) | No | |

- FK `(org_id, credential_id)` → `integration_credentials(org_id, id)`
- FK `(org_id, ticket_id)` → `tickets(org_id, id)`
- `UNIQUE (credential_id, request_key)`: credenciales distintas pueden repetir el mismo identificador sin interferir.
- `UNIQUE (ticket_id)`
- `INDEX ix_idempotency_keys_credential (org_id, credential_id)`: índice de FK.
- `INDEX ix_idempotency_keys_ticket (org_id, ticket_id)`: índice de FK.
- `CHECK (request_key REGEXP '^[A-Za-z0-9._:-]{1,100}$')`. La aplicación valida el mismo formato y responde `422` si no se cumple.

**Payload normalizado:** JSON canónico (claves ordenadas, UTF-8, sin espacios) con `title`, `description`, `priority` y `external_reference`, después de recortar espacios y convertir la referencia vacía en `null`. La empresa cliente no forma parte del payload, porque la determina la credencial.

---

## 3. Diagrama de relaciones

Mermaid no dibuja llaves foráneas compuestas. Cada relación del diagrama corresponde a una FK que también incluye `org_id`, como se indica en la sección 2.

```mermaid
erDiagram
    organizations ||--o{ client_companies : "tiene"
    organizations ||--o{ users : "tiene"
    organizations ||--o| telegram_destinations : "publica en"
    organizations ||--o{ integration_credentials : "emite"
    organizations ||--o{ tickets : "contiene"

    client_companies ||--o{ integration_credentials : "asociada a"
    client_companies ||--o{ tickets : "atendida en"

    users ||--o{ sessions : "inicia"
    users ||--o| telegram_links : "vinculado"
    users ||--o{ tickets : "crea (ADMIN)"
    users ||--o{ tickets : "responsable (AGENTE)"
    users ||--o{ ticket_events : "actor"

    integration_credentials ||--o{ tickets : "crea"
    integration_credentials ||--o{ ticket_events : "actor (CREACION)"
    integration_credentials ||--o{ idempotency_keys : "usa"

    tickets ||--|{ ticket_events : "historial"
    tickets ||--o| idempotency_keys : "creado por"

    organizations {
        bigint id PK
        varchar name UK
    }
    client_companies {
        bigint id PK
        bigint org_id FK
        varchar name
    }
    users {
        bigint id PK
        bigint org_id FK
        varchar email UK
        varchar role
        boolean is_active
    }
    sessions {
        bigint id PK
        bigint user_id FK
        char token_hash UK
        datetime expires_at
        datetime revoked_at
    }
    integration_credentials {
        bigint id PK
        bigint org_id FK
        bigint client_company_id FK
        varchar key_prefix UK
        char secret_hash UK
    }
    telegram_destinations {
        bigint id PK
        bigint org_id FK,UK
        bigint chat_id UK
        boolean is_simulated
    }
    telegram_links {
        bigint id PK
        bigint org_id FK
        bigint user_id FK,UK
        bigint tg_user_id UK
    }
    tickets {
        bigint id PK
        bigint org_id FK
        bigint client_company_id FK
        varchar status
        varchar priority
        tinyint priority_rank
        varchar origin
        bigint created_by_user_id FK
        bigint created_by_credential_id FK
        bigint assignee_id FK
        int state_version
        varchar tg_sync_status
        int tg_synced_version
    }
    ticket_events {
        bigint id PK
        bigint org_id FK
        bigint ticket_id FK
        varchar event_type
        bigint actor_user_id FK
        bigint actor_credential_id FK
        varchar once_key
    }
    idempotency_keys {
        bigint id PK
        bigint org_id FK
        bigint credential_id FK
        varchar request_key
        char payload_hash
        bigint ticket_id FK,UK
    }
```

---

## 4. Historias de usuario y su soporte en el modelo

| HU | Tablas | Restricciones y mecanismos |
| --- | --- | --- |
| **HU-01** Entrar con la identidad correcta | `users`, `sessions`, `organizations` | `UNIQUE (email)` global; `password_hash` Argon2; `token_hash` SHA-256 único. Una sesión es válida si `revoked_at IS NULL`, `expires_at > ahora` y `users.is_active = 1`, comprobado en cada petición. El logout fija `revoked_at`. Nombre, rol y organización salen de `users` + `organizations`. |
| **HU-02** Registrar desde el panel | `tickets`, `ticket_events`, `client_companies` | La FK `(org_id, client_company_id)` impide usar un cliente de otro proveedor; la app responde `404` antes de insertar. CHECK de coherencia: un ticket nace `PENDIENTE` sin responsable. CHECK de origen `USUARIO` con `created_by_user_id`. Ticket y evento `CREACION` se guardan en una sola transacción, sin registros parciales. Que solo el ADMIN cree lo valida la app. |
| **HU-03** Recibir desde otra aplicación | `integration_credentials`, `idempotency_keys`, `tickets`, `ticket_events` | Solo `secret_hash` persistido. La FK de tres columnas obliga a que la empresa del ticket sea la de la credencial. `UNIQUE (credential_id, request_key)` + `payload_hash` + `ticket_id`, en la misma transacción que el ticket. El listado filtra por `created_by_credential_id` (índice dedicado); lo demás responde `404`. |
| **HU-04** Entender el trabajo del equipo | `tickets`, `client_companies`, `users`, `ticket_events` | Índice `(org_id, status, priority_rank, created_at, id)` para Pendientes con desempate por id; `(org_id, assignee_id, status, priority_rank, created_at, id)` para «Mis solicitudes», que no se limita a un cliente. Todo listado filtra por `org_id` de la sesión. El historial se lee por `(org_id, ticket_id, created_at, id)`. |
| **HU-05** Avisar por Telegram sin detener el trabajo | `telegram_destinations`, `tickets` (columnas `tg_*`) | Un destino por organización (`UNIQUE (org_id)`), con `chat_id` único e `is_simulated`. El ticket se confirma antes de enviar; `tg_sync_status`, `tg_last_error`, `tg_chat_id`/`tg_message_id` y las versiones persisten lo necesario para reintentar después de reiniciar. Reclamo con vencimiento para el reintento manual (sección 5.4). |
| **HU-06** Asumir una solicitud una sola vez | `tickets`, `ticket_events`, `telegram_links`, `telegram_destinations`, `users` | `UPDATE` condicional `WHERE status = 'PENDIENTE'` + evento `TOMA` en la misma transacción. `UNIQUE (ticket_id, once_key)` impide un segundo evento de toma. FK `(org_id, assignee_id)`. Desde Telegram se valida: `chat_id` → destino → organización; `tg_user_id` → vínculo → usuario activo, `AGENTE` y de la misma organización; y el ticket de esa organización. |
| **HU-07** Registrar avance y resolución | `tickets`, `ticket_events` | Las notas son eventos `NOTA` con `body` obligatorio (CHECK). La app las inserta solo si el ticket está `EN_ATENCION` y el usuario es el responsable, bloqueando la fila con `SELECT … FOR UPDATE`. La resolución es un `UPDATE` condicional `WHERE status = 'EN_ATENCION' AND assignee_id = :yo`; el CHECK exige comentario y fecha. `UNIQUE (ticket_id, once_key)` impide una segunda resolución. Los triggers impiden editar o borrar el historial. |
| **HU-08** Conservar datos y separar proveedores | Todas | `org_id` en toda tabla de negocio + FK compuestas: un ticket no puede apuntar a datos de otra organización. Persistencia en el volumen `db_data` de MariaDB. La app filtra por `org_id` y responde `404`. Un callback de Telegram sin destino o vínculo válido no modifica nada. |

---

## 5. Garantías principales

### 5.1 Responsable único

La toma, desde el panel o desde Telegram (las dos usan la misma función de servicio), es **una transacción corta** con cuatro pasos:

1. **Ámbito, sin bloqueo:** `SELECT id FROM tickets WHERE id = :id AND org_id = :org`. Si no hay fila: `404`. Al ser una lectura sin bloqueo, una petición de otra organización nunca espera la fila de un ticket ajeno, así que el tiempo de espera no delata que existe.
2. **Permiso:** si quien toma no es `AGENTE`: `403`. El rol se revisa aquí, después del ámbito, y no antes con una dependencia de rol: así se respeta el orden del reto (404 antes que 403).
3. **Bloqueo de la fila, solo sobre `tickets`:**

   ```sql
   SELECT status, assignee_id, resolution_comment, state_version
     FROM tickets
    WHERE id = :id AND org_id = :org
      FOR UPDATE;
   ```

   Va sin JOIN: MariaDB no admite `FOR UPDATE OF <tabla>`, así que un JOIN bloquearía también las filas unidas (por ejemplo, la del usuario responsable).
4. **Decisión con el estado leído:**
   - `PENDIENTE`: `UPDATE` condicional y, en la **misma** transacción, el `INSERT` del evento `TOMA` (con `created_at = taken_at`). Luego COMMIT.

     ```sql
     UPDATE tickets
        SET status = 'EN_ATENCION', assignee_id = :agente, taken_at = :ahora,
            updated_at = :ahora, state_version = state_version + 1,
            tg_sync_status = CASE WHEN tg_sync_status = 'SINCRONIZADO'
                                  THEN 'PENDIENTE' ELSE tg_sync_status END
      WHERE id = :id AND org_id = :org AND status = 'PENDIENTE';
     ```

   - `EN_ATENCION` con `assignee_id = :agente`: devuelve la asignación actual, sin escritura ni evento nuevo (`200` con `Idempotent-Replayed: true`).
   - `EN_ATENCION` de otro agente: `409 ya_tomada`, con el responsable en `error.data.assignee`.
   - `RESUELTA`: `409 ya_resuelta`, sin cambios.

**Por qué hace falta el bloqueo.** La transacción de la petición abre su foto (REPEATABLE READ) en la primera lectura, la de la autenticación. Si la toma fuera solo el `UPDATE` condicional y, al no afectar filas, se releyera el ticket con un `SELECT` normal, esa relectura vería **la foto vieja**: Pendiente y sin responsable. Respondería mal en lugar de un `409` con el nombre. `SELECT ... FOR UPDATE` es una **lectura actual**: quien llega segundo espera el COMMIT del primero y lee el estado ya cambiado. Toda decisión se toma sobre esa lectura.

**Orden de bloqueo.** Tomar, anotar y resolver siempre bloquean primero la fila del ticket y después insertan el evento. Como las tres usan el mismo orden, no se forman ciclos de deadlock entre ellas. Si igual ocurre un deadlock (1213), la transacción se reintenta una vez desde cero. Si la espera de un bloqueo supera `innodb_lock_wait_timeout` (5 s), la respuesta es `503` genérico.

**Tres barreras independientes para que gane exactamente uno:**

1. **`FOR UPDATE`:** pone en fila a las tomas simultáneas, aunque lleguen por canales distintos (panel y Telegram).
2. **`UPDATE ... WHERE status = 'PENDIENTE'`:** también es una lectura actual. Aunque fallara la barrera anterior, solo una fila puede cumplir la condición.
3. **`UNIQUE (ticket_id, once_key)`:** la base rechaza un segundo evento `TOMA` para el mismo ticket.

El `UPDATE` y el `INSERT` van en la misma transacción. Si cualquiera falla, se deshacen los dos: nunca queda un ticket tomado sin su evento. Además, el CHECK de coherencia impide un `EN_ATENCION` sin responsable ni `taken_at`.

**Notas y resolución** siguen el mismo patrón (ámbito sin bloqueo → `FOR UPDATE` → escritura + evento):

- **Nota:** si quien escribe no es el responsable (incluidos el Administrador y cualquiera en una Pendiente): `403`. Si el ticket está `RESUELTA`: `409 no_admite_notas`. Si no: `INSERT` del evento `NOTA` y actualización de `updated_at` (sin tocar `state_version` ni Telegram). Como la nota y la resolución bloquean la misma fila, nunca queda una `NOTA` posterior a la `RESOLUCION`.
- **Resolución:** si quien resuelve no es el responsable: `403`. Si está `EN_ATENCION`:

  ```sql
  UPDATE tickets
     SET status = 'RESUELTA', resolution_comment = :comentario, resolved_at = :ahora,
         updated_at = :ahora, state_version = state_version + 1,
         tg_sync_status = CASE WHEN tg_sync_status = 'SINCRONIZADO'
                               THEN 'PENDIENTE' ELSE tg_sync_status END
   WHERE id = :id AND org_id = :org
     AND status = 'EN_ATENCION' AND assignee_id = :yo;
  ```

  y el evento `RESOLUCION`. Si ya está `RESUELTA` por el mismo responsable, la app compara **en Python** el comentario recortado con `resolution_comment` (en SQL, la collation sin distinción de mayúsculas daría «Listo» = «listo»):
  - Igual: devuelve el resultado existente, sin evento (`200` con `Idempotent-Replayed: true`).
  - Distinto: `409 resolucion_distinta`, conservando el original.

**Por qué el `CASE` va en la misma sentencia.** El CHECK `tg_sync_status <> 'SINCRONIZADO' OR (tg_synced_version IS NOT NULL AND tg_synced_version = state_version)` se evalúa sobre la fila resultante. Si la toma o la resolución solo incrementaran `state_version` en un ticket ya publicado (`SINCRONIZADO`), la fila quedaría con `tg_synced_version < state_version` y el `UPDATE` fallaría por el CHECK. Por eso, en la misma sentencia:

- `SINCRONIZADO` pasa a `PENDIENTE`: el mensaje de Telegram ya no refleja el estado actual.
- `PENDIENTE` y `FALLIDO` quedan igual: ya indican que falta sincronizar.
- `ENVIANDO` queda igual: quien tiene el reclamo verá `state_version > v` al cerrar y dejará el ticket en `PENDIENTE` (sección 5.4).

**Integraciones.** Una credencial de integración no puede tomar, anotar ni resolver (en el reto, `alcance.md:44-45`). Las tres rutas distinguen:

| Caso | Respuesta |
| --- | --- |
| Token ausente, inválido, vencido, credencial inactiva o usuario inactivo | `401` |
| Credencial válida, solicitud fuera de su ámbito (del panel, de otra credencial u otra organización) | `404` (`alcance.md:48`, `:111`) |
| Credencial válida, solicitud creada con esa misma credencial | `403`: conoce la solicitud pero no tiene permiso (`alcance.md:112`) |

### 5.2 Aislamiento entre organizaciones

1. **Integridad:** cada tabla de negocio lleva `org_id`. Las FK compuestas `(org_id, x_id)` hacen imposible guardar un ticket con una empresa, responsable, creador o credencial de otra organización, aunque la aplicación tenga un error.
2. **Consultas:** toda lectura y escritura filtra `WHERE org_id = :org_de_la_identidad`. La organización sale de la sesión, de la credencial o del destino de Telegram, nunca del cliente HTTP. Los recursos ajenos responden `404`, sin confirmar que existen.
3. **Integraciones:** además se filtra `created_by_credential_id = :credencial`.
4. **Telegram:** `chat_id` del callback → `telegram_destinations` → `org_id`. Esa organización debe coincidir con la del usuario vinculado y con la del ticket. Un rechazo no revela datos.

### 5.3 Idempotencia de la creación por API

1. La app valida y normaliza el payload y calcula `payload_hash`.
2. En una transacción inserta el ticket, el evento `CREACION` y la fila de `idempotency_keys`, y confirma.
3. Si el `INSERT` de `idempotency_keys` choca con `UNIQUE (credential_id, request_key)`, la transacción se deshace completa: no queda ni ticket ni evento. Después:
   - Relee la fila existente.
   - Si `payload_hash` coincide, devuelve el ticket guardado en `ticket_id`.
   - Si no coincide, responde `409`.
4. Dos peticiones simultáneas con la misma llave se resuelven igual: una gana y la otra cae en el paso 3. El aviso a Telegram solo se intenta después de una creación nueva, así que la repetición no genera otro aviso pendiente.

### 5.4 Sincronización y reintento de Telegram

**Modo de Telegram (`TELEGRAM_MODE`).** Es obligatorio y no tiene valor por defecto (en el reto, `alcance.md:119`: «el modo conectado no arranca si falta configuración requerida; un modo simulado debe identificarse expresamente»):

| Valor | Comportamiento |
| --- | --- |
| `conectado` | Usa la Bot API real. Requiere `TELEGRAM_BOT_TOKEN`; si falta, la API y el servicio `telegram` no arrancan y explican qué agregar |
| `simulado` | No se conecta a la red. Lo anuncian el log al arrancar y `/health` (`"telegram": "simulado"`) |
| ausente o inválido | La API y el servicio `telegram` no arrancan, con un mensaje que explica los dos valores posibles |

**Clientes.** La sincronización elige el cliente según el destino:

- **`HttpTelegramClient`:** Telegram real (httpx). Solo en modo `conectado` y con destinos `is_simulated = 0`.
- **`SimulatedTelegramClient`:** no toca la red. Registra lo que «enviaría» y devuelve `message_id` ficticios. Lo usan los destinos `is_simulated = 1` (Vertex Support) **también en modo conectado**, y todos los destinos en modo `simulado` (`alcance.md:93`: la configuración simulada no envía al chat real). Un ticket así queda `SINCRONIZADO` con id ficticio, y el detalle del panel lo marca con `telegram.simulated: true`.

**Quién sincroniza.** La creación (panel e integración), la toma y la resolución se confirman al guardar en la base, sin depender de Telegram (`alcance.md:99`). Después del COMMIT, la API programa la sincronización con `BackgroundTasks`: la respuesta sale primero y el envío ocurre justo después, en el mismo proceso. Una creación repetida por idempotencia no vuelve a avisar. El reintento manual del Administrador ejecuta la misma rutina dentro de la petición. La toma desde Telegram la sincroniza el servicio `telegram` después de su COMMIT.

**Servicio `telegram`.** Es un servicio aparte de Docker Compose (`python -m app.telegram.poller`) con **una sola réplica**: Telegram no admite dos `getUpdates` a la vez para el mismo bot.

- Solo **recibe** callbacks del botón Tomar (`allowed_updates = ["callback_query"]`). No reintenta envíos ni recorre la cola (`alcance.md:101` no exige un proceso en segundo plano).
- Cada update se procesa y **después** se avanza el offset. Tras un reinicio, Telegram vuelve a entregar los no confirmados y se procesan: un callback ya procesado es inofensivo porque la toma es idempotente.
- En modo `simulado` no se conecta: espera sin hacer nada y lo anuncia en el log.

**1. Reclamo.** Solo un proceso puede enviar a la vez:

```sql
UPDATE tickets
   SET tg_sync_status = 'ENVIANDO',
       tg_claim_token = :token_aleatorio,
       tg_claim_expires_at = :ahora + INTERVAL 60 SECOND
 WHERE id = :id
   AND (tg_sync_status IN ('PENDIENTE', 'FALLIDO')
        OR (tg_sync_status = 'ENVIANDO' AND tg_claim_expires_at < :ahora));
```

- Si no actualiza ninguna fila, otro proceso ya está enviando o el ticket ya está sincronizado, y no se envía nada.
- El reclamo dura **60 s**, más que el tiempo máximo de una llamada a Telegram (5 s de conexión + 10 s de lectura). Así, dos procesos no envían a la vez salvo que uno quede colgado más de un minuto.
- Si el proceso se cae a mitad del envío, el reclamo vence y el ticket no se queda trabado en `ENVIANDO`. El panel muestra un `ENVIANDO` vencido como «falta sincronizar».

**2. Envío.** Cada paso usa su propia transacción corta y **nunca** hay una transacción abierta durante la llamada de red. La app lee el ticket después del reclamo y recuerda su `state_version` (`v`). Con ese estado actual, y no con uno anterior, arma el mensaje en texto plano: identificador, empresa cliente, título, prioridad, y el botón Tomar o «Tomado por …» o «Resuelta». Nunca incluye descripción, notas ni comentario de resolución (`alcance.md:95`).

- Si `tg_message_id` es `NULL`, o `tg_chat_id` no es el chat del destino actual: mensaje nuevo con `sendMessage`.
- Si no: se edita el mensaje guardado con `editMessageText`.
  - «message is not modified» se trata como éxito.
  - «message to edit not found» (el mensaje se borró): se envía uno nuevo y se guardan sus ids.
- Si la organización no tiene destino: `FALLIDO` con «La organización no tiene un destino de Telegram configurado».

**3. Cierre.** El resultado solo se guarda si el reclamo sigue siendo propio:

```sql
-- Éxito
UPDATE tickets
   SET tg_sync_status = CASE WHEN state_version = :v THEN 'SINCRONIZADO' ELSE 'PENDIENTE' END,
       tg_synced_version = :v, tg_chat_id = :chat, tg_message_id = :msg,
       tg_last_error = NULL, tg_claim_token = NULL, tg_claim_expires_at = NULL
 WHERE id = :id AND tg_claim_token = :token_aleatorio;

-- Fallo
UPDATE tickets
   SET tg_sync_status = 'FALLIDO', tg_last_error = :detalle,
       tg_claim_token = NULL, tg_claim_expires_at = NULL
 WHERE id = :id AND tg_claim_token = :token_aleatorio;
```

Si el estado cambió durante el envío, por ejemplo porque alguien tomó el ticket mientras se publicaba el aviso, entonces `state_version > v` y el ticket queda `PENDIENTE` en lugar de `SINCRONIZADO`. En ese caso la app repite la sincronización **una vez** de inmediato. Si el reclamo ya venció y otro proceso lo tomó, el `UPDATE` no afecta ninguna fila y el resultado se descarta.

**`tg_last_error` sin token.** La URL de la Bot API lleva el token (`…/bot<TOKEN>/sendMessage`) y httpx la incluye en sus excepciones, así que nunca se guarda el texto de una excepción. El cliente convierte cada fallo en un error propio (red, timeout, respuesta de la API con su `description`, o 429 con `retry_after`). Antes de guardar se reemplaza el token y cualquier texto con forma de token por `bot<oculto>` y se recorta a 500 caracteres. Solo el Administrador ve este campo. Además:

- un filtro en los handlers de log borra el token;
- los logs de nivel INFO de httpx están silenciados, porque escriben la URL completa.

**4. Timeout incierto.** Si un `sendMessage` da timeout, no se sabe si el mensaje llegó. El ticket queda `FALLIDO` sin `tg_message_id`, y el reintento envía un mensaje nuevo. Puede haber un mensaje duplicado en el chat, pero nunca en la base. No se exige envío exactamente una vez. Un error de conexión, en cambio, asegura que no se envió nada, así que su reintento no duplica. Ante un 429 de Telegram el ticket queda `FALLIDO` con «reintenta en N s», sin reintento automático.

**5. Callback desde otro mensaje.** Puede llegar un callback desde un mensaje distinto al guardado: un duplicado por timeout o un botón antiguo. La toma se procesa igual, de forma idempotente. Al confirmarla, la app edita también el mensaje de ese callback (su `chat_id` y `message_id` vienen en el propio callback) para retirar el botón. Esa edición es de mejor esfuerzo y no se guarda en la base.

**6. Reintento manual.** `POST /tickets/{id}/telegram/reintentar`, solo para el Administrador (`alcance.md:46`). El orden es ámbito (404) → rol (403) → estado:

- Ya sincronizado: `200` sin enviar.
- Otro envío en curso con reclamo vigente: `409 sincronizacion_en_curso`.
- En otro caso: se sincroniza dentro de la petición y responde `200` con el estado resultante, aunque Telegram vuelva a fallar.

**7. Reinicio.** `tg_sync_status`, `tg_last_error`, `tg_message_id` y las versiones están en la base. Después de reiniciar, el panel sigue sabiendo qué tickets faltan por sincronizar, y el reintento funciona igual.
---

## 6. Migraciones de Alembic

| Revisión | Contenido |
| --- | --- |
| `0001_esquema_inicial` | Las diez tablas, con llaves, índices, CHECK y la columna generada `once_key`. |
| `0002_ticket_events_inmutable` | Triggers de solo inserción en `ticket_events`. Va aparte para poder revisarla y revertirla por separado. |
| `0003_indice_mis_solicitudes` | Reemplaza `ix_tickets_assignee (org_id, assignee_id, status)` por `(org_id, assignee_id, status, priority_rank, created_at, id)` en un solo `ALTER TABLE` (MariaDB no deja borrar el índice de una FK sin reemplazo en la misma sentencia). Con downgrade. |

Triggers de la revisión `0002`:

```sql
CREATE TRIGGER ticket_events_no_update BEFORE UPDATE ON ticket_events
FOR EACH ROW SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'ticket_events es de solo inserción';

CREATE TRIGGER ticket_events_no_delete BEFORE DELETE ON ticket_events
FOR EACH ROW SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'ticket_events es de solo inserción';
```

**Pruebas automatizadas:** como `DELETE` sobre `ticket_events` falla por diseño, **las pruebas limpian la base recreando el esquema** (`alembic downgrade base` + `upgrade head`, o `DROP`/`CREATE DATABASE` + `upgrade head`), **nunca con `DELETE`**.

El usuario de la aplicación creado por la imagen de MariaDB tiene todos los privilegios sobre su base, incluido `TRIGGER`. La imagen no activa el log binario, así que crear triggers no requiere `SUPER`.

---

## 7. Datos semilla

La semilla se carga con un script reproducible sobre una base recién migrada. **Ningún secreto queda en el repositorio ni en ningún archivo:**

- **Contraseñas:** cada usuario ficticio recibe su propia contraseña aleatoria, generada con `secrets.token_urlsafe`. En la base solo se guarda su hash Argon2. No hay una contraseña compartida ni una variable de entorno con contraseñas.
- **Credenciales de integración:** el script genera el prefijo y el secreto de cada una. En la base solo se guarda el SHA-256 del secreto.
- **Salida única:** al terminar, el script muestra en la terminal una sola vez:
  - una tabla con correo, rol y contraseña de cada usuario;
  - una tabla con nombre, empresa cliente y valor completo (`<prefijo>_<secreto>`) de cada credencial.

  No escribe esos valores en archivos ni en logs.
- **Quién la ejecuta:** la persona participante, en su propia terminal. Así los secretos no pasan por herramientas de asistencia ni quedan en historiales de conversación.
- **Telegram:** el `chat_id` real y el `tg_user_id` de la persona participante se leen de `TELEGRAM_CHAT_ID` y de una variable nueva (por ejemplo `TELEGRAM_AGENT_USER_ID`), que se agregará a `.env.example`.

**Si se pierden las contraseñas o los secretos:** no se pueden recuperar, porque solo existen sus hashes. Hay que recrear la base y volver a ejecutar las migraciones y la semilla:

1. `docker compose down -v`: borra el volumen `db_data` con todos los datos.
2. `docker compose up -d`: crea una base vacía.
3. `alembic upgrade head`: crea el esquema.
4. Ejecutar el script de semilla: genera y muestra secretos nuevos.

Los comandos exactos se documentarán en el README al implementar la semilla.

### 7.1 Organizaciones y empresas cliente

| Organización | Empresas cliente |
| --- | --- |
| Nexo | Taller Horizonte, Comercial Aurora |
| Vertex Support | Distribuidora Boreal |

### 7.2 Usuarios

Los nombres y correos son ficticios, con el dominio reservado `.test`.

| Organización | Nombre | Email | Rol | Activo | Telegram |
| --- | --- | --- | --- | --- | --- |
| Nexo | Carla Méndez | carla@nexo.test | ADMIN | Sí | — |
| Nexo | Ana Torres | ana@nexo.test | AGENTE | Sí | Vínculo real (`TELEGRAM_AGENT_USER_ID`) |
| Nexo | Luis Ramírez | luis@nexo.test | AGENTE | Sí | — (solo panel) |
| Nexo | Pedro Salas | pedro@nexo.test | AGENTE | **No** | — |
| Vertex Support | Marta Ríos | marta@vertex.test | ADMIN | Sí | — |
| Vertex Support | Diego Paz | diego@vertex.test | AGENTE | Sí | Vínculo simulado (`tg_user_id` ficticio) |
| Vertex Support | Sofía Lara | sofia@vertex.test | AGENTE | Sí | — |

### 7.3 Destinos Telegram

| Organización | `chat_id` | `is_simulated` |
| --- | --- | --- |
| Nexo | Valor de `TELEGRAM_CHAT_ID` | 0 |
| Vertex Support | Valor ficticio fijo (p. ej. `-1009000000002`) | 1 |

### 7.4 Credenciales de integración

| Organización | Empresa cliente | Nombre |
| --- | --- | --- |
| Nexo | Taller Horizonte | Integración Taller A |
| Nexo | Taller Horizonte | Integración Taller B |
| Vertex Support | Distribuidora Boreal | Integración Boreal |

Las dos credenciales de Taller Horizonte permiten comprobar dos cosas. Una no ve los tickets de la otra aunque sean de la misma empresa, y ambas pueden usar el mismo `request_key` sin interferir.

### 7.5 Solicitudes de ejemplo

Fechas fijas en UTC para que el resultado sea reproducible. Todas quedan con `tg_sync_status = 'PENDIENTE'` y sin `tg_message_id`, porque nunca se enviaron a Telegram. El Administrador puede publicarlas con el reintento manual.

**Nexo (7):**

| # | Empresa | Prioridad | Estado | Origen | Responsable | Notas para la demo |
| --- | --- | --- | --- | --- | --- | --- |
| N1 | Comercial Aurora | ALTA | PENDIENTE | USUARIO (Carla) | — | Primera en Pendientes |
| N2 | Taller Horizonte | NORMAL | PENDIENTE | USUARIO (Carla) | — | Mismo `created_at` que N3 |
| N3 | Comercial Aurora | NORMAL | PENDIENTE | USUARIO (Carla) | — | Empate con N2: se ordena por id |
| N4 | Taller Horizonte | BAJA | PENDIENTE | INTEGRACION (Taller A) | — | `external_reference` y `request_key` `seed-th-0001` en `idempotency_keys` |
| N5 | Taller Horizonte | ALTA | EN_ATENCION | USUARIO (Carla) | Luis | Una nota |
| N6 | Comercial Aurora | NORMAL | EN_ATENCION | USUARIO (Carla) | Ana | Aparece en «Mis solicitudes» de Ana |
| N7 | Comercial Aurora | NORMAL | RESUELTA | USUARIO (Carla) | Luis | Una nota y comentario de resolución |

Orden esperado de Pendientes en Nexo: N1 → N2 → N3 → N4.

**Vertex Support (3):**

| # | Empresa | Prioridad | Estado | Origen | Responsable |
| --- | --- | --- | --- | --- | --- |
| V1 | Distribuidora Boreal | NORMAL | PENDIENTE | USUARIO (Marta) | — |
| V2 | Distribuidora Boreal | ALTA | EN_ATENCION | USUARIO (Marta) | Diego |
| V3 | Distribuidora Boreal | BAJA | RESUELTA | INTEGRACION (Boreal), con su fila en `idempotency_keys` | Sofía |

Cada ticket lleva eventos coherentes con su estado: `CREACION` siempre, `TOMA` si ya fue tomado, y las `NOTA` y la `RESOLUCION` indicadas. Las fechas respetan `created_at ≤ taken_at ≤ fecha de notas ≤ resolved_at`. `state_version` vale 1 en Pendiente, 2 en En atención y 3 en Resuelta. `tg_synced_version` queda en `NULL`.

---

## 8. Riesgos, decisiones discutibles y límites

### 8.1 Decisiones discutibles

1. **El rol no se garantiza con FK.** Que el responsable sea `AGENTE` y el creador humano sea `ADMIN` lo valida la aplicación. MariaDB no admite llaves foráneas sobre columnas generadas, así que no hay una forma limpia de llevarlo a la base.
2. **TRIM de MariaDB vs. Python.** `TRIM()` de MariaDB solo quita espacios, mientras que `str.strip()` quita todo espacio en blanco. Por eso la normalización y la comparación de comentarios las hace la aplicación, y los CHECK solo exigen longitud mínima.
3. **Columnas añadidas a lo pedido:** `state_version`, `tg_synced_version`, `tg_claim_token` y `tg_chat_id`. Sin ellas, un envío lento podría marcar `SINCRONIZADO` un mensaje que muestra un estado viejo, o un reclamo vencido podría sobrescribir el resultado de otro. Además, un `message_id` solo es válido dentro de su chat.
4. **VARCHAR(4000) en lugar de TEXT.** Con `utf8mb4`, la fila de `tickets` cabe en el límite de 65 535 bytes de InnoDB (formato `DYNAMIC` guarda fuera de página los valores largos) y el mapeo en SQLAlchemy es directo. `TEXT` con CHECK de longitud sería igual de válido.
5. **Ids con huecos.** Un rollback, como el de una creación duplicada, consume un valor de `AUTO_INCREMENT`. Los ids siguen siendo estables y únicos, pero no consecutivos.
6. **Historial inmutable con triggers.** Protege incluso de errores de la aplicación, pero obliga a recrear el esquema en las pruebas (sección 6).
7. **Tickets semilla en `PENDIENTE` de Telegram.** Es honesto, porque nunca se enviaron, pero el panel los mostrará como «falta sincronizar» desde el inicio.

### 8.2 Lo que el modelo no cubre (queda en la aplicación o la configuración)

- **Validar las entradas de Telegram:** `secret_token` del webhook, o polling iniciado por la propia API. Una entrada no verificada no llega a modificar datos.
- **Callbacks repetidos con polling:** un reinicio de la API puede reentregar callbacks antiguos, los que no se habían confirmado con el `offset` de `getUpdates`. Es inofensivo: la toma es idempotente, así que no cambia el responsable ni duplica el historial.
- **Permisos por rol:** que el Administrador no tome ni resuelva, que el Agente no cree, y que solo el responsable agregue notas o resuelva.
- **Fechas con zona horaria:** `DATETIME` no guarda zona horaria. La aplicación convierte siempre a UTC con zona (`Z`) al responder.
- **Mensaje antiguo en un callback:** se edita el mensaje que originó el callback (sección 5.4, punto 5), sin guardarlo.
- **Limpieza de sesiones vencidas:** no es necesaria para el tamaño del ejercicio.
- **Estado `ENVIANDO` vencido:** el panel lo muestra como «falta sincronizar», aunque en la base siga `ENVIANDO` hasta el siguiente reclamo.
- **Secretos fuera del código y de los logs:** `tg_last_error` debe guardar solo un detalle seguro, nunca el token del bot ni la URL de la API con el token.
