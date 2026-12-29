# Radar bursátil diario

Este repositorio genera y publica un dashboard bursátil estático, ejecuta por
separado el análisis de cartera y sus alertas de Telegram, y contiene dos
integraciones opcionales: un asistente privado en Google Cloud Run y un proxy
de cotizaciones intradía en Cloudflare Workers. El dashboard Python es el
producto principal; `react-portfolio/` es un prototipo auxiliar.

La arquitectura detallada, las decisiones de datos y las reglas cuantitativas
se describen en [ARCHITECTURE.md](./ARCHITECTURE.md). Este documento explica
cómo se conectan los componentes y los servicios externos. No incluye valores
de credenciales. Los nombres de secretos identifican interfaces de ejecución,
no confirman que sus valores existan o sean válidos en las consolas externas.

## Mapa del sistema

```text
CronJobs externos
  ├─ cada 5 min ──> workflow_dispatch: daily_report.yml
  │                    ├─ daily_report.py sin IA
  │                    ├─ market_data.json + index.html
  │                    └─ publicación en GitHub Pages (gh-pages)
  └─ cada 30 min ─> workflow_dispatch: portfolio_agent.yml
                       ├─ agent.py: análisis, señales y alertas
                       ├─ Telegram: narrativa IA y alertas de precios
                       ├─ estado/caché protegidos en rama data
                       └─ al completarse bien ──> daily_report.yml

Navegador ──> GitHub Pages
  ├─ market_data.json público
  ├─ opcional: Cloudflare Worker ──> datos intradía públicos de L&S
  └─ opcional: Google OAuth ──> Cloud Run ──> Gemini y vista privada
```

Los dos workflows tienen `workflow_dispatch`; el de Pages también reacciona al
`workflow_run` correcto de `Portfolio event agent`. Sus eventos `schedule`
están comentados. La periodicidad de 5 y 30 minutos corresponde a CronJobs
externos que disparan esos workflows. Su definición, proveedor, credenciales y
última ejecución no forman parte del repositorio y no se pueden verificar aquí.
El workflow de Pages también puede iniciarse manualmente desde GitHub Actions.

## Generación y publicación del dashboard

[`daily_report.py`](./daily_report.py) es el productor de datos y la aplicación
principal. Lee la lista de seguimiento de `COMPANIES` y los datos privados de
cartera que recibe el proceso de generación. Obtiene cotizaciones, históricos,
fundamentales y titulares de fuentes públicas —principalmente Yahoo Finance,
además de RSS y otras fuentes configuradas— y calcula las métricas y señales
deterministas. Genera HTML estático y `market_data.json`; el dashboard no
necesita un servidor de aplicación ni una base de datos de mercado.

El workflow
[`daily_report.yml`](./.github/workflows/daily_report.yml) usa Python 3.12,
ejecuta `tests/`, recupera el estado pertinente de `data`, genera el HTML y el
JSON sin consultar a la IA, valida que la salida pública no exponga importes ni
campos privados y publica `public/` en `gh-pages`. La publicación se hace como
historial huérfano. El dashboard se sirve desde GitHub Pages en
<https://danigardel.github.io/AGENTE-CARTERA/>.

La página incluye las vistas de mercado, cartera y seguimiento; heatmaps,
gráficos D3, sparklines, radar macro, VIX, screener, agenda y métricas. D3.js se
carga desde un CDN. Las cotizaciones y noticias públicas no requieren claves,
pero pueden retrasarse, cambiar o no estar disponibles.

## Análisis, alertas y estado persistente

[`agent.py`](./agent.py) es un proceso separado del generador HTML. En cada
ejecución examina eventos de la cartera, prepara el análisis IA cuando
corresponde, conserva la última respuesta válida y envía la narrativa solo
después de generarla correctamente. El análisis IA y su envío por Telegram se
sincronizan con el horario de sesión abierta de Lang & Schwarz Exchange (Trade
Republic): lunes a viernes de `07:30` a `23:00` (`Europe/Berlin`), excluyendo
fines de semana, festivos bursátiles estándar (1 de enero, Viernes Santo, Lunes
de Pascua, 1 de mayo, 24–26 de diciembre y 31 de diciembre, además de fechas
adicionales opcionales en `LS_EXTRA_CLOSED_DATES`) y jornadas sin cotizaciones
activas de L&S o mercados europeos. Los hitos horarios de renovación son
`09:00, 12:00, 15:00, 18:00, 21:00`; fuera de sesión no se consulta a los
proveedores IA, no se envía narrativa por Telegram y se conserva intacta la
última caché válida (anulable puntualmente con `ALLOW_CLOSED_MARKET_AI=true`).
Sus alertas deterministas de precios son independientes y se envían en texto
plano; no usan el formato HTML del bot de análisis IA. El agente no ejecuta
órdenes.

[`ai_providers.py`](./ai_providers.py) y [`ai_config.json`](./ai_config.json)
definen la selección y protección de proveedores. La cadena configurada es
`gemini-helium` → `gemini-4-hydrogen` → `gemini-3.8-flash` →
`gemini-3.5-flash-lite` → Groq (`openai/gpt-oss-20b`) → OpenRouter Free
(`openrouter/free`). Cerebras y
Mistral están deshabilitados. Las claves inexistentes no se imprimen ni se
incluyen en prompts. El código aplica validación de salida, reintentos,
backoff, cortacircuitos, reducción del prompt y salvaguardas para no seleccionar
modelos de pago de OpenRouter. Los límites reales dependen de cada proveedor,
cuenta y proyecto; no hay una cuota gratuita garantizada por este repositorio.

El análisis IA recibe datos estructurados y noticias. Antes de construir el
prompt se intenta un contraste determinista mediante Bing News RSS y métricas
públicas de Finviz para activos elegibles. Los fallos externos se registran y
no impiden continuar con los datos disponibles. No se activa Google Search
Grounding.

El bot IA envía por Telegram HTML escapado, sustituye tickers técnicos por
nombres y divide el mensaje por bloques. Si hay un error de parseo HTML, reintenta
una vez el fragmento como texto plano. El bot de alertas rápidas conserva su
formato de texto plano.

La rama `data` conserva `agent_state.json`, `ai_provider_state.json` y la
caché IA cifrada `gemini_cache.json.enc`. Los workflows restauran ese estado al
comenzar; después del análisis vuelven a cifrar la caché y publican el estado
actualizado. La caché sin cifrar se usa únicamente durante el trabajo del
runner. La rama contiene metadatos de tickers, alertas y la respuesta válida
del análisis, pero no debería contener claves ni cartera privada en claro.

## Datos privados y separación de vistas

La cartera y su historial de operaciones se entregan al workflow mediante el
secreto `PORTFOLIO_PRIVATE_DATA_JSON`; la reconstrucción usa coste FIFO. No se
incorpora al repositorio el extracto bancario original. La clave
`PORTFOLIO_ENCRYPTION_KEY` protege la instantánea privada y la caché del
análisis. El workflow produce una vista pública con porcentajes y métricas
permitidas, y adjunta la vista completa HTML/JSON como una carga cifrada en
`market_data.json`. El validador de privacidad comprueba el artefacto antes de
publicarlo.

El dashboard de Pages es público. La vista completa se sirve por separado
desde Cloud Run solo después de validar la identidad autorizada. El servicio
descarga la instantánea cifrada publicada y la descifra en memoria; la clave
no se envía al navegador. La configuración privada y la pública se generan en
el mismo workflow, pero solo la instantánea cifrada se incorpora al JSON
publicado.

## Servicios externos e integración

### GitHub Actions, Pages y cronjobs

Los workflows versionados son:

- [`daily_report.yml`](./.github/workflows/daily_report.yml): pruebas, generación
  sin IA, validación de privacidad y publicación en `gh-pages`.
- [`portfolio_agent.yml`](./.github/workflows/portfolio_agent.yml): ejecución
  del agente, envío de mensajes, recuperación de estado y persistencia en
  `data`.
- [`deploy-live-quotes.yml`](./.github/workflows/deploy-live-quotes.yml):
  publicación manual del Worker en Cloudflare.

Los secretos de Actions se inyectan como variables de entorno solo en los jobs
que los necesitan. Las variables no secretas controlan proveedor, perfil,
umbrales y URLs públicas. El contenido efectivo de Secrets/Variables y la
configuración de los CronJobs externos no está versionado y no queda expuesto
por este README.

### Google Cloud: Cloud Run, OAuth y Gemini

[`chat_service/`](./chat_service/) contiene una API FastAPI independiente,
empaquetada por [`Dockerfile`](./chat_service/Dockerfile). El repositorio no
incluye un workflow de despliegue de Cloud Run: el servicio, región, cuenta de
servicio, políticas de IAM y clientes OAuth son configuración externa.
Su disponibilidad y revisión desplegada no se pueden deducir del código.

El contrato de ejecución del servicio contempla:

- `GEMINI_API_KEY` y `PORTFOLIO_ENCRYPTION_KEY`, previstas como secretos de
  ejecución en Secret Manager; la vinculación efectiva del servicio con esos
  secretos solo puede confirmarse en Google Cloud.
- `CHAT_GOOGLE_CLIENT_ID` como audiencia OAuth, `CHAT_ALLOWED_EMAIL` para
  autorizar una dirección verificada y `CHAT_ALLOWED_ORIGINS` para CORS.
- En la generación estática, las variables de Actions `CHAT_API_URL` y
  `CHAT_GOOGLE_CLIENT_ID` conectan la pestaña con el backend y su cliente OAuth.

`/healthz` informa del estado básico; `/portfolio/dashboard` entrega la vista
privada autenticada y `/chat` responde mediante SSE. El chat requiere un token
Google válido para el cliente configurado y la dirección autorizada. Gemini
recibe la consulta y puede invocar únicamente herramientas de lectura sobre la
instantánea de cartera/mercado y la consulta acotada de Google News RSS. No
dispone de navegación general, escritura, sistema de archivos ni subagentes.
El historial conversacional se recibe en la petición, limitado a 12 mensajes;
el servicio no mantiene una base de datos de conversaciones. La clave Gemini no
se entrega al navegador.

El identificador OAuth es una configuración pública, no una clave secreta. La
dirección permitida, los tokens y las claves de cifrado/API son valores
externos: el repositorio solo documenta sus nombres y su función.

### Cloudflare Workers y cotizaciones intradía

[`cloudflare/live-quotes/`](./cloudflare/live-quotes/) contiene el Worker
`agente-cartera-live-quotes`. Su configuración versionada habilita el dominio
`workers.dev`, permite el origen del dashboard y fija una caché de 15 segundos.
La lista de instrumentos aceptados procede de una allowlist generada desde
`COMPANIES`; no se acepta un ticker arbitrario.

El navegador sondea `/quotes` cada 15 segundos solo con la pestaña visible y
dentro del horario configurado. El Worker consulta el endpoint público no
documentado de Lang & Schwarz para cotizaciones `mid`, limita cada petición a
10 tickers, procesa como máximo seis consultas simultáneas, impone timeout y
tamaño máximo de respuesta y descarta datos ausentes o antiguos. `/healthz`
expone una comprobación básica. CORS limita el uso desde navegadores al origen
esperado, pero no es autenticación; el endpoint solo devuelve datos públicos.
Si el proxy no está disponible o no hay cotización vigente, la página conserva
la instantánea estática. Esta integración es sondeo, no streaming, y no
garantiza precios en tiempo real ni paridad con Trade Republic.

El despliegue versionado es manual mediante `deploy-live-quotes.yml`; el job
usa los secretos de Actions `CLOUDFLARE_API_TOKEN` y
`CLOUDFLARE_ACCOUNT_ID`. La URL pública del Worker se pasa al generador mediante
la variable `LIVE_QUOTES_API_URL`. El modo interactivo queda desactivado si esa
variable no está presente. El estado actual de esos valores y de la publicación
real en Cloudflare no es verificable desde el repositorio.

## Mapa de configuración sensible

Los nombres siguientes describen qué consume cada integración. Ningún valor
real de secreto debe almacenarse en Git, `ai_config.json`, `market_data.json` o
el navegador.

| Sistema | Configuración referenciada por el código | Uso |
|---|---|---|
| GitHub Actions | `PORTFOLIO_PRIVATE_DATA_JSON`, `PORTFOLIO_ENCRYPTION_KEY` | Datos privados de cartera durante la generación y cifrado de la vista/caché. |
| GitHub Actions | `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`; opcionales `CEREBRAS_API_KEY`, `MISTRAL_API_KEY` | Credenciales de proveedores del análisis; Cerebras y Mistral están deshabilitados en `ai_config.json`. |
| GitHub Actions | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Bot de análisis IA. |
| GitHub Actions | `TELEGRAM_ALERTS_BOT_TOKEN`, `TELEGRAM_ALERTS_CHAT_ID` | Bot de alertas rápidas; si el par no está completo, `agent.py` usa el par principal. |
| GitHub Actions | `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | Autenticación del workflow que publica el Worker; no son credenciales del navegador. |
| Cloud Run (secretos previstos en Secret Manager) | `GEMINI_API_KEY`, `PORTFOLIO_ENCRYPTION_KEY` | Acceso a Gemini y descifrado de la instantánea privada; los enlaces efectivos son externos al repositorio. |
| GitHub Actions Variables / entorno | `AI_PROVIDERS`, `OPENROUTER_MODEL`, `INVESTOR_PROFILE`, `ALERT_DROP_PCT`, `LS_EXTRA_CLOSED_DATES`, `ALLOW_CLOSED_MARKET_AI` | Selección y parámetros no secretos del agente y del control de horario L&S. |
| GitHub Actions Variables / entorno | `CHAT_API_URL`, `CHAT_GOOGLE_CLIENT_ID`, `LIVE_QUOTES_API_URL` | URLs e identificador OAuth público incorporados a la página durante su generación. |
| Cloud Run | `CHAT_GOOGLE_CLIENT_ID`, `CHAT_ALLOWED_EMAIL`, `CHAT_ALLOWED_ORIGINS` | Verificación de identidad, autorización por correo y política CORS. |

La lista no revela valores ni prueba que cada secreto o variable esté creado en
la cuenta externa. `PORTFOLIO_ENCRYPTION_KEY` debe corresponder al mismo
material criptográfico en los procesos que cifran y descifran datos; perderla
impide recuperar las instantáneas protegidas.

## Responsabilidades del código

- [`daily_report.py`](./daily_report.py): fuentes de mercado, cálculos, señales,
  representación HTML/JavaScript, serialización y protección de la cartera.
- [`agent.py`](./agent.py): ejecución periódica del análisis y alertas
  deterministas de Telegram.
- [`ai_providers.py`](./ai_providers.py) y [`ai_config.json`](./ai_config.json):
  selección de modelos/proveedores, reintentos y límites de contexto.
- [`chat_service/main.py`](./chat_service/main.py): autenticación OAuth,
  autorización, consulta privada, herramientas del chat y streaming SSE.
- [`cloudflare/live-quotes/src/index.mjs`](./cloudflare/live-quotes/src/index.mjs):
  proxy de precios con allowlist, validación de cotización y caché.
- `scripts/protect_private_cache.py`: cifrado/descifrado de caché en el runner.
- `scripts/validate_public_portfolio.py`: controles de privacidad del artefacto
  público antes de desplegarlo.
- `tests/` y `chat_service/tests/`: pruebas del dashboard/agente y del servicio
  de chat, respectivamente.

## Alcance y límites

Los proveedores de datos, RSS, traducción y cotizaciones públicas pueden
retrasarse, cambiar sus interfaces o limitar solicitudes. Los datos no son
garantía de ejecución ni asesoramiento financiero. Las señales, métricas
cuantitativas y resultados de simulaciones son contexto para revisión humana,
no predicciones ni órdenes de compra/venta.

El sistema actual no es un agente autónomo 24/7 con conexión de mercado
continua, no mantiene un proceso permanente en OCI y no envía órdenes a un
bróker. La arquitectura futura de agentes bursátiles sigue siendo una propuesta
separada, todavía no implementada. Ni una cuenta gratuita ni las cuotas
externas implican coste cero o disponibilidad continua garantizados.
