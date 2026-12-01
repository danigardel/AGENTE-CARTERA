# Radar bursátil diario

La arquitectura vigente, decisiones de datos y límites operativos están
documentados en [ARCHITECTURE.md](./ARCHITECTURE.md).

El backend Python obtiene cotizaciones, titulares y fundamentales de Yahoo Finance, calcula métricas de cartera y genera el dashboard sin depender de IA. Un agente independiente analiza la cartera y gestiona alertas. La página publicada conserva los mapas de calor, el screener, las noticias y los sparklines, y exporta `market_data.json`. La cotización y las noticias no requieren claves.

## Acceso desde web y móvil

El dashboard se consulta en <https://danigardel.github.io/AGENTE-CARTERA/>. No
necesitas instalar Python o Node ni dejar tu ordenador encendido: GitHub Actions
genera y publica la web; Cloud Run aloja el Asistente IA cuando se configura.
La pestaña de chat no estará activa hasta completar los pasos de despliegue de
la sección [Activar el Asistente IA](#activar-el-asistente-ia-en-la-web).

El análisis usa la cadena configurable `gemini-4-hydrogen` → `gemini-3.8-flash` → `gemini-3.7-flash` → `gemini-3.8-flash-lite` → Groq → OpenRouter Free. Cerebras y Mistral están definidos, pero deshabilitados. Hydrogen usa Interactions API, `thinking_level: high`, un máximo de salida de 65.536 tokens y almacenamiento de interacciones desactivado; los modelos de respaldo conservan `generateContent`. Antes de Hydrogen se consulta `countTokens`; por encima de 200.000 tokens se sintetizan bloques con un Gemini Flash de respaldo y se espera 65 segundos antes del análisis final. Si `countTokens` no está disponible, se usa una estimación conservadora por bytes UTF-8. No se habilita Google Search Grounding: el análisis se basa en los datos y RSS recopilados. Antes de construir el prompt, `daily_report.py` intenta un contraste acotado con Bing News RSS y métricas públicas de Finviz para posiciones elegibles y candidatas Buy the Dip; deduplica titulares frente a Yahoo/Google News, informa discrepancias métricas superiores al 10 % y continúa con avisos si una fuente no está disponible. Las solicitudes tienen timeout, concurrencia y tamaño de respuesta limitados; no requieren clave ni activan Grounding. El resultado se compacta para los perfiles de proveedor y el límite de tamaño del prompt. El agente envía al proveedor activo los datos de cartera, watchlist y noticias necesarios; no incluye claves en el prompt. Los proveedores OpenAI-compatibles usan `POST /chat/completions`, validación estricta del JSON y un perfil `reduced` (máximo inicial de 25 noticias totales, 40 titulares macro, 15 empresas de watchlist y resúmenes de 200 caracteres). Gemini usa `full`. Si un prompt se rechaza por tamaño, se reduce una vez y luego se prueba el siguiente proveedor. El último análisis válido se cachea; fallos no reemplazan esa respuesta. Las RSS macro son contexto recuperado, no grounding ni verificación independiente.

El bot de análisis IA envía mensajes Telegram legibles en móvil con HTML seguro, encabezados claros, nombres de empresa en lugar de tickers técnicos y fragmentos divididos en bloques completos. Si Telegram rechaza un fragmento por un error de parseo HTML, se reintenta una vez como texto plano. Este formato no cambia el bot independiente de alertas de precios.

Las fichas y `market_data.json` incluyen un diagnóstico PER+PEG heurístico, sin ajuste sectorial ni cíclico. Se prioriza Forward PE positivo y el PER TTM solo se usa como respaldo; las categorías son informativas y no modifican la puntuación Buy the Dip ni bloquean señales de suelo. El prompt IA las recibe como contexto, no como criterio autónomo de acción. Los ETF/fondos y métricas incompletas no reciben clasificación.

El motor de **Precios Suelo** vigila 17 activos configurados y resuelve sus tickers europeos mediante el ticker matriz. Combina un suelo de plan y otro extremo con anclas técnicas: SMA200 y máximo de 52 semanas para grandes empresas estables; mínimo de Low de tres meses y máximo de 52 semanas para activos más volátiles. Los niveles en USD parten de EUR/USD 1,1057 y solo se reajustan cuando el cambio supera el 2 %. En posiciones cuyo peso excede el 5 % por valor de mercado o coste, los dos suelos efectivos se limitan además al 90 % del coste medio real.

El panel y `market_data.json` muestran niveles, fecha de la próxima aportación 2/16, RSI, cotización actual y posibles candados. Una señal manual solo puede sugerirse con cotización vigente, precio en la zona extrema, RSI(14) inferior a 35 y sin alerta de deterioro de tesis; esta última se limita a Forward PE negativo o subida superior al 25 % frente al PER TTM. Los soportes técnicos inferiores al 10 % del precio actual se descartan para evitar escalas de cotización incompatibles. Se mueve la ventana 2/16 al lunes si cae en fin de semana. El estado limita a un disparo manual por quincena y las alertas de suelo se deduplican por día. La aplicación no ejecuta compras ni órdenes; todas las señales son informativas y requieren revisión manual.

### Widget nativo para iPhone (Scriptable)

1. Instala **Scriptable** desde App Store.
2. En Scriptable crea un script nuevo, copia el contenido de [`scripts/ios_widget_scriptable.js`](./scripts/ios_widget_scriptable.js) y guárdalo, por ejemplo, como **Cartera**.
3. Ejecuta el script una vez desde Scriptable para comprobar la conexión y guardar la primera copia local de `market_data.json`.
4. En la pantalla de inicio del iPhone, mantén pulsado un espacio vacío, toca **Añadir widget**, busca **Scriptable** y elige el tamaño pequeño, mediano o grande.
5. Mantén pulsado el widget añadido, selecciona **Editar widget** y asigna el script **Cartera**.

El widget descarga el JSON público de Pages con un parámetro anti-caché, conserva el último JSON válido localmente para uso sin conexión y abre el dashboard al tocarlo. Solicita una actualización a los 15 minutos; iOS decide cuándo ejecutarla realmente y puede espaciarla para ahorrar batería.

`collect_market_radar()` deduplica títulos normalizados y admite hasta 400 titulares únicos; `MAX_GEMINI_NEWS_ITEMS` permite hasta 200 noticias de empresa y `MAX_HEADLINES` hasta 8 titulares por empresa. Las fuentes macro incluyen Yahoo Finance, CNBC, MarketWatch, Seeking Alpha, WSJ, Bloomberg e Investing.com España. Los límites reales de prompt, cuotas y disponibilidad dependen del proveedor y del plan.

### Proveedores IA y cuotas consultadas

Valores consultados el **01/11/2026** en documentación oficial; Gemini 4 Hydrogen se verificó el **13/11/2026**. Los límites de una cuenta pueden variar; los valores `max_prompt_chars` del proyecto son topes conservadores de caracteres, no cuotas oficiales.

| Proveedor | Modelo configurado | Contexto documentado | Límites / estado |
|---|---|---:|---|
| Gemini | Hydrogen, 3.8 Flash y 3.7 Flash | 1.048.576 tokens de ventana unificada para Hydrogen | Salida síncrona Hydrogen: 65.536 tokens. Cuotas del proyecto y modelos sujetos a disponibilidad. |
| Groq | `openai/gpt-oss-20b` | 131.072 tokens | La tabla oficial publica para Developer base 30 RPM, 8K TPM y 1K RPD; no son límites garantizados del nivel gratuito. Límites Free exactos: **sin verificar**, varían por organización. |
| OpenRouter | `openrouter/free` | Variable según el modelo que el router elija | Sin contexto ni cuota universal. Selección aleatoria, disponibilidad y límites variables; `model_used` registra el modelo real de la respuesta. |
| Cerebras | `qwen-3.8-27b` | 64K tokens en Free Trial | Free Trial: 5 RPM, 30K tokens no cacheados/min, 90K tokens totales/min, 1M tokens/hora y 1M/día. Requiere método de pago verificado y créditos promocionales; no es un nivel gratuito permanente. Deshabilitado. |
| Mistral | `mistral-small-2603` (candidato) | **Sin verificar** | ID, acceso gratuito y límites RPM/TPM/RPD: **sin verificar** en la documentación oficial consultada. Deshabilitado hasta verificar. |

Fuentes oficiales: [Gemini 4 Hydrogen](https://aistudio.google.com/docs/models/gemini-4-hydrogen.md), [cambios de Gemini 4 Hydrogen](https://aistudio.google.com/docs/whats-new-gemini-4-hydrogen.md), [Interactions API](https://aistudio.google.com/docs/interactions-overview.md), [Groq modelos](https://console.groq.com/docs/models), [Groq límites](https://console.groq.com/docs/rate-limits), [Cerebras catálogo](https://inference-docs.cerebras.ai/models/overview), [Cerebras Qwen 3.8 27B](https://inference-docs.cerebras.ai/models/qwen-3.8-27b.md), [Cerebras límites](https://inference-docs.cerebras.ai/support/rate-limits.md), [OpenRouter Free Models Router](https://openrouter.ai/docs/guides/routing/routers/free-models-router) y [Mistral modelos](https://docs.mistral.ai/models/). GitHub Models fue retirado el 30/07/2026; no es una opción.

### Configuración y privacidad

`ai_config.json` contiene el orden de proveedores, endpoints, modelos predeterminados, topes de caracteres, perfiles `full`/`reduced`, límites publicados y notas de verificación. No guardes secretos allí. `AI_CONFIG_PATH` selecciona otro archivo y `AI_PROVIDERS` permite ordenar o limitar la cadena con una lista CSV (por ejemplo, `gemini,groq,openrouter`). El límite previo de Hydrogen, tamaño de bloques y salida máxima de las síntesis se configuran con `gemini_tpm_safety_limit_tokens`, `gemini_summary_chunk_bytes` y `gemini_summary_output_tokens`. Para desactivar un proveedor, establece `"enabled": false` en su entrada de `providers`; Cerebras y Mistral están así por defecto. Los modelos y límites pueden sustituirse mediante las variables de entorno indicadas en el archivo (`GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL` y `GEMINI_37_FALLBACK_MODEL`, entre otras). Los topes de 18.000–20.000 caracteres para respaldos equivalen a unos 4.500–5.000 tokens con la estimación conservadora caracteres/4; se aplican además de los límites de contexto y cuotas del proveedor.

En Actions, crea los secretos `GEMINI_API_KEY`, `GROQ_API_KEY` y `OPENROUTER_API_KEY`; `CEREBRAS_API_KEY`, `MISTRAL_API_KEY` y las credenciales de Telegram son opcionales. `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` son para el bot de análisis IA; `TELEGRAM_ALERTS_BOT_TOKEN` y `TELEGRAM_ALERTS_CHAT_ID` son para las alertas rápidas de precios. Si no se configura el par de alertas, el agente usa el bot principal como fallback. Ambos pares se pasan al workflow `portfolio_agent.yml`; el workflow de Pages no recibe credenciales Telegram porque no envía mensajes. Usa las variables `AI_PROVIDERS`, `OPENROUTER_MODEL` y `ALERT_DROP_PCT` para configuración no secreta. Las claves admiten listas CSV cuando el proveedor las soporta. Un proveedor sin clave se omite. No definas `OPENROUTER_ALLOW_PAID` en Actions.

El bot de análisis conserva en `gemini_cache.json` los IDs de los fragmentos narrativos enviados durante la fecha local. Al publicar una nueva narrativa ese mismo día, primero la envía y, si obtiene IDs válidos, intenta borrar los fragmentos anteriores del día; los informes de días previos quedan como historial. Si no hay credenciales o falla el nuevo envío, no borra el informe anterior.

`openrouter/free` elige aleatoriamente un modelo gratuito disponible compatible con la petición; el modelo elegido puede variar entre reintentos y tener un contexto menor que el router. Para evitar costes, OpenRouter rechaza cualquier modelo salvo `openrouter/free` o un ID que termine en `:free`. Los proveedores de respaldo reciben datos de la cartera y noticias. Revisa sus condiciones de uso y la configuración de privacidad de OpenRouter para modelos gratuitos antes de activarlos; no incluyas datos personales en `INVESTOR_PROFILE`.

GitHub Actions genera el dashboard sin una llamada adicional a la IA cuando termina correctamente el agente. Un CronJob externo activa `portfolio_agent.yml` cada 30 minutos mediante `workflow_dispatch`; este hace el triaje de eventos, genera análisis en los hitos configurados y envía alertas deterministas de caídas/subidas de cartera, subidas de la watchlist y cruces de Precios Suelo, aunque falle la cadena IA. El análisis incluye siempre un resumen cuantitativo determinista; si no hay narrativa válida, muestra «Narrativa IA no disponible; mostrando datos verificados». El último análisis válido y el estado del agente se guardan en la rama `data`, que es pública: no contiene claves, pero sí análisis y metadatos de tickers/alertas. El dashboard lee ese estado y marca visualmente si la narrativa está desactualizada.

`ai_providers.py` clasifica errores, aplica backoff exponencial con jitter y respeta `Retry-After`. Un cortacircuitos por proveedor/modelo conserva solo fallos y hora de reapertura, nunca claves ni prompts; para OpenRouter usa la clave estable `openrouter/free`. La caché de Gemini almacena solo la huella SHA-256 del pool de claves, nunca las claves. `previous_analysis_memory` conserva contexto temporal validado. Si el prompt supera el límite, se recortan primero titulares macro, luego noticias y watchlist, sin eliminar cartera ni memoria.

## Activar el Asistente IA en la web

El asistente se sirve desde la cuarta pestaña del dashboard y el backend se
ejecuta en Cloud Run. La configuración inicial se hace una sola vez; después
puedes usarlo desde el navegador del ordenador o del móvil sin dejar el PC
encendido. La integración debe estar publicada en la rama `main` antes de
desplegarla. **No añadas el extracto bancario original ni archivos con datos
privados al repositorio.**

Para las consultas de noticias, el chat reutiliza los titulares por empresa ya
incluidos en `market_data.json` y solo consulta Google News RSS si no encuentra
titulares recientes (menos de 6 horas). No genera un segundo archivo de noticias
ni usa Google Search Grounding. La consulta se limita a empresas de la
instantánea, 5 titulares, 2 consultas RSS por petición de chat, 15 minutos de
caché en memoria y 512 KiB por feed; requiere timeout y solo acepta enlaces HTTPS.
Si RSS falla, el servicio informa del estado y conserva los titulares publicados
disponibles. Las URLs HTTPS citadas se muestran como enlaces seguros en el chat.

RSS no añade un cargo de herramienta Google Search; Gemini sigue consumiendo
tokens y cuota del proveedor. Esta integración evita cargos adicionales de
grounding, pero no puede garantizar un coste total de 0 € si la clave o el
proyecto tienen facturación habilitada.

1. **Prepara Google Cloud.** En <https://console.cloud.google.com/>, crea o
   selecciona un proyecto, vincula facturación y configura un presupuesto con
   alertas. Habilita Cloud Run, Cloud Build, Artifact Registry y Secret Manager.
2. **Guarda la clave de Gemini.** Crea una clave en Google AI Studio. En
   Secret Manager crea un secreto llamado `gemini-api-key` y guarda allí la
   clave; no la pegues en el código, GitHub Pages ni en la terminal.
3. **Crea la identidad de ejecución.** En IAM y administración → Cuentas de
   servicio, crea `cartera-chat-runtime`. En el secreto `gemini-api-key`, abre
   Permisos, concede a esa cuenta el rol **Secret Manager Secret Accessor**.
4. **Configura el acceso de Google.** En Google Auth Platform, configura la
   pantalla de consentimiento y crea un cliente OAuth de tipo **Aplicación
   web**. En **Orígenes autorizados de JavaScript**, añade exactamente
   `https://danigardel.github.io`. Copia el ID de cliente. Si la aplicación
   está en modo de pruebas, añade tu cuenta Google como usuario de prueba.
5. **Despliega desde Cloud Shell.** Abre Cloud Shell desde la consola de Google
   Cloud (se ejecuta en el navegador, no en tu PC), clona el repositorio y
   selecciona el proyecto:

   ```bash
   git clone https://github.com/danigardel/AGENTE-CARTERA.git
   cd AGENTE-CARTERA
   gcloud config set project PROJECT_ID
   ```

   Sustituye `PROJECT_ID`, `CLIENT_ID` y `TU_CORREO_GOOGLE` y ejecuta:

   ```bash
   gcloud run deploy cartera-chat \
     --source chat_service \
     --region europe-west1 \
     --allow-unauthenticated \
     --service-account cartera-chat-runtime@PROJECT_ID.iam.gserviceaccount.com \
     --min 0 \
     --max 1 \
     --concurrency 1 \
     --set-env-vars "CHAT_GOOGLE_CLIENT_ID=CLIENT_ID,CHAT_ALLOWED_EMAIL=TU_CORREO_GOOGLE,CHAT_ALLOWED_ORIGINS=https://danigardel.github.io" \
     --set-secrets "GEMINI_API_KEY=gemini-api-key:latest"
   ```

   Cloud Run debe aceptar conexiones HTTP para que GitHub Pages pueda llamarlo;
   las consultas siguen protegidas por el token de Google y el correo exacto
   configurado. Copia la URL HTTPS que muestra el despliegue. Añade `/healthz`
   al final para comprobar que el servicio está activo.
6. **Conecta GitHub Pages al servicio.** En GitHub abre el repositorio →
   **Settings → Secrets and variables → Actions → Variables** y crea:
   - `CHAT_API_URL`: URL HTTPS de Cloud Run, sin añadir `/chat`.
   - `CHAT_GOOGLE_CLIENT_ID`: el ID público del cliente OAuth del paso 4.
7. **Publica la web actualizada.** En GitHub abre **Actions → Daily stock
   report → Run workflow**, selecciona `main` y ejecútalo. Cuando termine,
   abre <https://danigardel.github.io/AGENTE-CARTERA/>, entra en **Asistente
   IA** e inicia sesión con la cuenta autorizada.

El navegador nunca recibe la clave Gemini. La página pública muestra la cartera mediante porcentajes y rendimientos, sin importes ni unidades. La vista completa se sirve desde Cloud Run después de validar la cuenta Google autorizada; el navegador no recibe la clave de cifrado.

Los movimientos y posiciones se mantienen en configuración privada, no en archivos rastreados. La instantánea completa se cifra antes de publicar `market_data.json`; el endpoint autenticado de Cloud Run la descifra después de verificar la identidad.

La lista de seguimiento está en `COMPANIES`. Las posiciones y movimientos privados se cargan desde `PORTFOLIO_PRIVATE_DATA_JSON` y se reconstruyen con coste FIFO. Se priorizan instrumentos europeos en EUR cuando están disponibles; fundamentales y noticias pueden usar el ticker matriz, y los importes de mercado dependen de la fuente de cotización.

Para una posición, la señal informativa de rotación requiere simultáneamente un rendimiento propio de al menos 100 % en algún año natural ya finalizado, más de 40 % sobre la SMA200 y precio en el máximo histórico. El rendimiento anual se calcula con el valor de la posición, compras, ventas y costes registrados en ese año, no con la variación general del ticker; el año en curso no cuenta. Se exige cotización vigente y datos suficientes. La señal se muestra en «Mis posiciones» y puede avisarse por Telegram; no es una recomendación ni una orden. Los datos se conservan con cuatro decimales y los valores visibles se redondean a dos.

También se distinguen dos reglas de salida. La venta parcial por euforia/rebalanceo requiere crecimiento de al menos 100 % en 12 meses, más de 40 % sobre SMA200 y ATH, además de valoración extrema (burbuja o sobrevalorada) o peso superior al 12 % con valor superior a 150 €. La respuesta sugerida es vender únicamente el 30-50 % y revisar Core/ETF. La venta total por deterioro de tesis usa señales de tesis ya calculadas, requiere posición de al menos 25 € y no sustituye el juicio humano ni hechos externos. Las posiciones Core, incluido el MSCI World, quedan protegidas frente a esta venta por máximos. Ambas señales son informativas y pueden aparecer en la ficha y Telegram.

Para activos con `ls_id` verificado, Lang & Schwarz aporta la cotización intradía `mid`, el cierre previo y la serie de hoy; el límite de concurrencia es tres y las respuestas ausentes/obsoletas conservan el fallback de Yahoo. Los ETF usan símbolos UCITS europeos como `QUTM.DE`, `XDEW.DE`, `EUNL.DE`, `VWCE.DE` y `EQQB.DE`. Solo se incorporan a `daily_report.py` identificadores de Lang & Schwarz contrastados por ISIN. Yahoo sigue proporcionando fundamentales, noticias e históricos. Ni Yahoo ni el endpoint público de L&S garantizan coincidencia exacta y permanente con Trade Republic ni disponibilidad de velas hasta las 23:00. La cartera privada se reconstruye con coste FIFO. Los periodos comparan el último cierre disponible en o antes de hoy menos 1, 7, 30, 180 y 365 días naturales.

## Privacidad de la cartera

El dashboard público muestra pesos y rendimientos porcentuales; el JSON público no contiene importes de posición, unidades ni movimientos. Para preparar localmente la configuración inicial, ejecuta `python scripts/export_private_portfolio_config.py`. Lee el archivo local ignorado `portfolio_activity.json` y escribe `private_portfolio_config.json`, también ignorado por Git; no envía datos a ningún servicio. No compartas ni añadas ese archivo al repositorio.

La publicación automatizada requiere los secretos de GitHub Actions `PORTFOLIO_PRIVATE_DATA_JSON` (contenido del archivo local) y `PORTFOLIO_ENCRYPTION_KEY`. Genera una clave Fernet localmente con `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. En GitHub, añádelos en **Settings → Secrets and variables → Actions**. Configura esa misma clave en Secret Manager para Cloud Run como `PORTFOLIO_ENCRYPTION_KEY` y vuelve a desplegar el servicio. Cloud Run también necesita `CHAT_GOOGLE_CLIENT_ID` y `CHAT_ALLOWED_EMAIL`; las variables `CHAT_API_URL` y `CHAT_GOOGLE_CLIENT_ID` del repositorio permiten que el botón de la página inicie la autenticación. Después de guardar los secretos, vuelve a ejecutar el workflow **Daily stock report**.

GitHub Actions recibe el JSON privado y la clave en tiempo de ejecución para generar la página, aunque solo publica la instantánea cifrada. Si no aceptas que el runner de GitHub procese esos datos, usa un runner propio o un proceso de publicación local.

La caché del análisis IA también puede contener datos de cartera. Los workflows la cifran antes de guardarla en la rama `data`; la clave es necesaria tanto en GitHub Actions como en Cloud Run. La siguiente ejecución del agente elimina la copia sin cifrar de esa rama.

**Aviso de historial:** dejar de rastrear `portfolio_activity.json`, `index.html`, `dashboard.html` o la caché sin cifrar de la rama `data` no elimina sus copias de commits anteriores. Los valores publicados previamente pueden seguir accesibles en el historial Git o en cachés; no se debe considerar completada la retirada hasta limpiar el historial y comprobar la visibilidad del repositorio y las páginas.

## Automatización y GitHub Pages

El workflow `.github/workflows/daily_report.yml` instala Python, ejecuta la suite de pruebas y genera `public\index.html` con el dashboard original y `public\market_data.json` con los datos estructurados. Los `schedule` de GitHub Actions están desactivados: dos CronJobs externos inician `daily_report.yml` cada 5 minutos y `portfolio_agent.yml` cada 30 minutos mediante `workflow_dispatch`. Además, cuando el agente termina correctamente, `daily_report.yml` se inicia por `workflow_run` para publicar el análisis recién guardado. El informe también se puede iniciar manualmente. Si el agente falla, no se dispara esa publicación posterior, aunque el CronJob de 5 minutos puede ejecutar el informe por separado.

El workflow publica `public/` en la rama `gh-pages` usando un commit huérfano para mantener pequeño el historial de publicación. Para la primera publicación, espera a que el workflow cree esa rama y configura una vez **Settings → Pages → Build and deployment → Source: Deploy from a branch**, seleccionando `gh-pages` y `/(root)`. Después, cada ejecución correcta publica el contenido actualizado en esa rama. La concurrencia evita despliegues simultáneos y no cancela una ejecución que ya está en curso. La hora del informe usa `Europe/Madrid`. Cada tarjeta muestra el último precio que los proveedores devuelven durante esa generación; puede haber retrasos o no cambiar cuando el mercado está cerrado.

### Activar las cotizaciones casi en vivo (opcional)

Esta función no requiere cambiar la frecuencia del agente ni dejar un ordenador
encendido. El cron y Pages siguen generando la instantánea estática y el proxy
actualiza precios directamente en las pestañas abiertas.

1. Crea una cuenta gratuita de Cloudflare y activa el subdominio `workers.dev`
   en **Workers & Pages**.
2. En **Manage Account → API Tokens**, crea un token con la plantilla
   **Edit Cloudflare Workers**, limitado a la cuenta donde se desplegará el
   Worker. Copia también el **Account ID** de esa cuenta. No compartas ni
   publiques el token.
3. En GitHub abre **Settings → Secrets and variables → Actions → Secrets** y
   crea los secretos `CLOUDFLARE_API_TOKEN` y `CLOUDFLARE_ACCOUNT_ID`.
4. Cuando la implementación esté publicada en `main`, ejecuta manualmente
   **Actions → Deploy live quotes proxy → Run workflow**.
   Comprueba que termine correctamente y copia la URL `workers.dev` que aparece
   en el resultado; debe responder en `/healthz`.
5. En **Settings → Secrets and variables → Actions → Variables**, crea
   `LIVE_QUOTES_API_URL` con la URL del Worker terminada en `/quotes`, por
   ejemplo `https://agente-cartera-live-quotes.<tu-subdominio>.workers.dev/quotes`.
6. Ejecuta **Actions → Daily stock report → Run workflow** para regenerar y
   publicar el HTML con la conexión. Abre Pages en horario de mercado; el
   estado «L&S» del encabezado indica cuándo se consultaron los últimos precios.

El endpoint público del Worker permite CORS desde
`https://danigardel.github.io` y tickers de la lista permitida generada desde
`COMPANIES`; CORS no es autenticación y no impide llamadas directas al endpoint.
Solo devuelve cotizaciones públicas, no cantidades ni datos de cartera. Según la
[documentación de límites de Cloudflare Workers](https://developers.cloudflare.com/workers/platform/limits/)
consultada el 16/11/2026, Workers Free publica 100.000 solicitudes al día y 50
subpeticiones por solicitud; cada llamada de este Worker está limitada a 10
instrumentos. La caché en memoria es local a la instancia y no se comparte entre
centros de datos. Los límites y condiciones del endpoint no documentado de L&S
pueden cambiar, así que no se garantiza que el servicio siga siendo gratuito ni
que cada cotización sea de tiempo real estricto.

Al finalizar correctamente `portfolio_agent.yml`, `daily_report.yml` vuelve a
generar y publicar el dashboard después de que el agente persiste el nuevo
análisis en `data`. Los fallos del agente no disparan esta publicación; se
conserva el último análisis válido hasta la siguiente ejecución correcta.

El archivo `market_data.json` publicado es accesible públicamente, como el resto
del sitio. Incluye las posiciones y el historial de inversión que ya se
mostraban en el dashboard; no contiene claves de API ni el extracto bancario
original.

Consulta «Configuración y privacidad» para crear los secretos y elegir proveedores. El agente usa el perfil de `INVESTOR_PROFILE` y, con respuestas válidas, actualiza el análisis en los hitos de las 00:00, 09:00, 12:00, 15:00, 18:00 y 21:00 de `Europe/Madrid`, no en cada generación del dashboard. Los feeds macro RSS son públicos y no requieren claves.

El agente, cada 30 minutos, fuerza un análisis fuera de horario cuando una
posición activa cruza el nivel secundario desde máximos o varía al menos un 4 %
en el día. Cada ticker activa como máximo un análisis de anomalía por fecha
local. Por separado, una caída diaria igual o superior al 2 % genera un aviso
determinista de Telegram ante movimientos de al menos `ALERT_DROP_PCT`: caídas
y subidas de posiciones de cartera, y solo subidas para acciones de la lista
de seguimiento que no estén en cartera. Ignora cotizaciones stale, agrupa los
avisos por categoría, deduplica por ticker/fecha y reavisa cuando el movimiento
se intensifica al menos 1 punto porcentual en la misma dirección. El estado se
conserva en `agent_state.json` dentro de la rama
`data`. Configura `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` para los mensajes de
análisis IA. Para las alertas de precios puedes configurar adicionalmente
`TELEGRAM_ALERTS_BOT_TOKEN` y `TELEGRAM_ALERTS_CHAT_ID`; si falta cualquiera
de estos dos secretos, `agent.py` usa el par principal. Los tokens y chats no
se escriben en la caché ni en `market_data.json`. `agent.py` desactiva las
alertas narrativas de Gemini para evitar duplicados.

En el repositorio, activa GitHub Pages con **GitHub Actions** como fuente de despliegue. El workflow necesita los permisos de Pages y OIDC que declara en el YAML. Tras una ejecución correcta, el dashboard se publica como `index.html`.

El dashboard incluye mapas de calor, curvas intradía y sparklines por activo. Los gráficos de la lista de seguimiento muestran la sesión del día actual (cierre de mercado previo hasta la última cotización disponible), no una ventana móvil de 24 horas; las tarjetas sin cotización de hoy ocultan el sparkline. En el mapa de calor de cartera, 1D usa exactamente la variación diaria de la cotización mostrada en la lista de seguimiento; 1W, 1M, 6M, YTD y 1Y muestran el rendimiento propio de cada posición en ese periodo, y MAX muestra el rendimiento desde su coste de adquisición (FIFO según el historial de operaciones publicado). La cartera pondera la variación intradía de cada posición por su valor de mercado y la compara con los ETF S&P 500 EUR (`SXR8.DE`) y MSCI World EUR (`EUNL.DE`). El selector de periodo del gráfico de beneficio sincroniza la comparación con el mismo intervalo. Los activos USD se convierten a EUR con el USD/EUR histórico y el tipo más reciente para la cotización actual. Si faltan valores actuales de posiciones, la serie intradía ponderada usa pesos iguales para las posiciones con datos. El mapa de cartera asigna a cada posición un área proporcional a su porcentaje del valor actual total. Una cotización solo se considera actualizada hoy si Yahoo Finance proporciona la fecha de mercado y esta coincide con la fecha local de su bolsa; cotizaciones antiguas o sin fecha/datos se ordenan debajo de una línea discontinua en la lista, sus sparklines se ocultan y sus bloques de heatmap conservan el color `var(--bg)`. Los mapas utilizan etiquetas cortas para los nombres largos; el texto se centra, se recorta dentro de cada bloque y se oculta cuando no hay espacio suficiente. Sus SVG se redimensionan al ancho disponible. El dashboard reorganiza tarjetas, controles, tablas y gráficos según el ancho de pantalla, incluidos móviles alrededor de 390 px y ventanas estrechas por zoom. Los históricos intradía se descargan de Yahoo Finance en intervalos de 5 minutos al generar cada página. En móviles la tabla de cartera se presenta como tarjetas compactas; los datos de inversión base y valor actual solo aparecen en el periodo MAX. D3.js se carga desde CDN para generar los SVG; la página es un único HTML generado, aunque las gráficas requieren conexión para cargar D3.

El panel de cartera incluye un escáner determinista de caídas (score mínimo 3), con RSI(14), distancia al máximo de 52 semanas, posición frente a SMA200, potencial medio de analistas, penalización solo para resultados próximos entre hoy y los tres días siguientes y PEG. La matriz PER+PEG no afecta al score, porque no está ajustada por sector ni ciclo. Las alertas Telegram se deduplican por ticker y score; no son órdenes de compra.

El análisis IA recibe métricas cuantitativas de riesgo calculadas con cierres históricos ajustados cuando están disponibles y pesos actuales constantes aplicados retrospectivamente; no reconstruyen la composición histórica real. Incluyen volatilidad anualizada con 252 sesiones, máximo drawdown, Sharpe (tipo libre de riesgo cero), Sortino (objetivo cero), beta y correlación frente a EUNL.DE, exposición sectorial y USD, look-through parcial de fondos y stress tests estimados. Son contexto para el análisis, no predicciones; la cobertura depende de Yahoo Finance. Estas métricas no se muestran en el dashboard.

## Fuentes y límites

- El dashboard Python se organiza en tres vistas con navegación superior: **Mercado** reúne los heatmaps, el gráfico diario de cartera, el resumen de sentimiento, el VIX y el rendimiento sectorial; **Cartera** agrupa gráficos, posiciones y análisis cuantitativo/IA; **Seguimiento** reúne la agenda desplegable, titulares clave y el screener. La navegación adapta sus controles a móviles y escritorio; los gráficos D3 y las funciones existentes se conservan.
- Google News RSS proporciona titulares del dashboard y Yahoo Finance RSS aporta titulares/resúmenes para el análisis por empresa (hasta 8 por ticker y 200 en total); el radar macro agrega hasta 400 titulares únicos de hoy de Yahoo Finance, CNBC, MarketWatch, Seeking Alpha, WSJ, Bloomberg e Investing.com España, sin traducirlos. El índice general RSS de Yahoo se acompaña con un feed ticker-scoped de mercados por si el índice no está disponible. En todos los casos solo se conservan los publicados en la fecha local del informe. Google Translate traduce secuencialmente los titulares al español en las tarjetas, con una pausa de 0,2 segundos entre solicitudes para reducir respuestas HTTP 429.
- VADER puntúa el tono léxico del titular original, sin filtrar relevancia financiera ni contexto. Las etiquetas describen el texto, no la acción; no se usan como señal direccional ni para ordenar candidatas del análisis.
- Yahoo Finance vía `yfinance` obtiene también el cierre más reciente de `^VIX` y su variación diaria. El indicador usa verde por debajo de 15, naranja entre 15 y 25 y rojo por encima de 25; si Yahoo no devuelve datos, muestra valores no disponibles sin interrumpir la generación. `market_data.json` expone el dato opcional como `macro_indicators.vix`.
- Yahoo Finance vía `yfinance` aporta precio actual, variación diaria, Forward PE y PER (TTM), ratios PEG, consenso, precio objetivo, sector, capitalización, beta, rentabilidad por dividendo, distancia al máximo de 52 semanas, fecha de resultados y fecha ex-dividendo cuando están disponibles. El screener filtra localmente por texto de nombre/ticker, sector, PEG, PER, diagnóstico PER+PEG, capitalización, dividendo, beta, variación diaria, consenso y retroceso desde máximos; el contador se actualiza al instante y los datos stale permanecen separados al final. No efectúa consultas adicionales al cambiar filtros. La agenda muestra fechas futuras disponibles en una ventana de 45 días. El PEG se muestra en verde (< 1,0), naranja (1,0–1,5) y rojo (> 1,5), y sin color si falta o es negativo; los ratios son referencias informativas, no recomendaciones de inversión. Los datos pueden faltar o tener retraso.
- El proveedor de IA activo recibe la cartera, las empresas de `COMPANIES` y el nodo `global_market_radar`; el contexto sectorial solo se incluye para empresas con sector devuelto por Yahoo Finance. La respuesta se valida y se descartan recomendaciones con tickers que no están en la lista de seguimiento o en la cartera correspondiente. El análisis puede equivocarse, no conoce el horizonte ni la tolerancia al riesgo del usuario y no es asesoramiento financiero personalizado.
- Se resume el consenso por empresa. La cartera publicada solo contiene porcentajes y rendimientos; las posiciones completas se obtienen mediante la ruta autenticada. El look-through de fondos, cuando Yahoo Finance lo ofrece, se limita a sus holdings y sectores publicados y no representa necesariamente toda la exposición del fondo.
- El screener permite filtrar por búsqueda instantánea de nombre/ticker, sector, PEG, PER, diagnóstico de valoración, capitalización, dividendo, beta, variación diaria, consenso y retroceso de 52 semanas; también puede ordenar por rendimiento diario, PEG, PER, capitalización, dividendo, beta, consenso o sentimiento. Funciona en el navegador sobre los datos ya incluidos en el informe.
- La interfaz publica `window.DashboardMarketData.applySnapshot([...])` y `window.DashboardMarketData.applyDelta([...])`. Cada actualización acepta `ticker`, `priceEur`, `previousCloseEur`, `marketDate` (`AAAA-MM-DD`), `marketTimezone` y, opcionalmente, `timestamp` ISO 8601. El controlador calcula el cambio porcentual, actualiza tarjetas, tabla, heatmaps, sparklines y curvas 1D, y vuelve a aplicar la separación stale/fresh. La capa opcional de Lang & Schwarz descrita abajo usa `applyDelta`; por sí sola, esta interfaz no abre conexiones ni transforma el HTML estático en streaming.
- La capa opcional de cotizaciones casi en vivo usa un Worker de Cloudflare como proxy limitado del endpoint intradía `mid` de Lang & Schwarz. La página consulta cada 15 segundos, solo mientras la pestaña está visible y de lunes a viernes entre 07:30 y 23:00 hora de Madrid; prioriza posiciones y tarjetas visibles. El proxy acepta únicamente tickers configurados, hasta 10 por petición, limita a seis las consultas simultáneas y usa una caché en memoria de 15 segundos por instancia. Si el proxy falla, se mantienen los datos publicados. Es sondeo, no un feed push ni una garantía de tiempo real; L&S no ofrece aquí una API documentada y el precio `mid` puede diferir de Trade Republic. El modo queda desactivado hasta configurar `LIVE_QUOTES_API_URL` y desplegar el Worker.
- En la tabla de cartera, los selectores cambian entre rendimientos 1D, 1W, 1M, 6M y 1Y, precios de cierre históricos en euros, o ganancia/rendimiento MAX. Activo, posición, inversión base, precio actual y valor actual permanecen siempre visibles. El gráfico comparativo de cartera sincroniza su periodo con el selector, junto con S&P 500 y MSCI World.
- En la celda de cada activo de «Mi cartera», el botón de escudo abre un panel accesible con el precio actual y medio, dos niveles ATR, volatilidad y explicación personalizada. Se reutiliza el histórico diario que ya carga la cartera, sin llamadas adicionales a Yahoo Finance. El ATR(14) es la media simple de 14 rangos verdaderos. El campo `atr_pct` guarda el ATR dividido por el último cierre y expresado en puntos porcentuales (por ejemplo, `2` representa `2 %`). Los niveles principales parten siempre del precio actual en euros: revisión = `precio_eur × (1 − 2.5 × atr_pct / 100)` y toma de beneficios = `precio_eur × (1 + 2 × 2.5 × atr_pct / 100)`, con variaciones respectivas de −2.5 × `atr_pct` y +5 × `atr_pct`. El ATR porcentual se calcula en la divisa nativa y luego se aplica al precio en euros, por lo que la conversión de divisa no altera la volatilidad relativa. Como referencia secundaria se conserva el nivel desde máximos: `(máximo de las últimas 22 sesiones / último cierre − 2.5 × atr_pct / 100) × precio_eur`. El bloque secundario y su mensaje se resaltan cuando el precio actual está en o por debajo de ese nivel; el escudo permanece neutro salvo cuando faltan datos, y el nivel puede bajar cuando un máximo antiguo sale de la ventana móvil. Con menos de 15 sesiones válidas, el panel marca «Sin datos» y no inventa niveles. La confianza es una etiqueta según las sesiones válidas del histórico usadas: «high» desde 100, «medium» desde 30 y «low» por debajo de 30; no es una probabilidad estadística. Son distancias basadas en volatilidad, no predicciones, stops automáticos ni órdenes de compra/venta; no alteran precios, rentabilidades ni totales. El campo opcional `risk_zones` de `market_data.json` es aditivo para mantener la compatibilidad con datos previos.
- Cada tarjeta de seguimiento incluye un sparkline SVG sin ejes ni etiquetas, usando los cierres intradía de 5 minutos limitados a la fecha local de la sesión bursátil; no representa una ventana móvil de 24 horas y se oculta cuando la cotización no pertenece a la sesión actual.
- La sección de análisis IA indica la fecha/hora local de su último resultado válido, que puede ser anterior a la actualización de cotizaciones por el periodo de caché.
- `market_data.json` añade de forma opcional `analysis.provider_used`, `analysis.is_stale` y `alerts_today`; el dashboard muestra una insignia de análisis desactualizado y resume las alertas deterministas del día.
