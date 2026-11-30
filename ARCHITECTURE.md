# Estado de arquitectura

Última actualización: 17 de noviembre de 2026.

## Componentes y flujo de datos

- `daily_report.py` es el backend principal. Descarga datos públicos de Yahoo
  Finance con `yfinance`, calcula cotizaciones, métricas, noticias y vistas de
  cartera, y genera el dashboard estático original (`index.html`) y
  `market_data.json`.
- El dashboard Python es el producto principal: conserva los mapas de calor,
  las gráficas D3, los sparklines, el radar macro, el VIX, el buscador y la
  navegación por secciones adaptable a ordenador e iPhone. `dashboard.html` es
  una plantilla/prototipo auxiliar; React bajo `react-portfolio/` es opcional y
  consume el JSON.
- `portfolio_activity.json` es un extracto público filtrado de operaciones,
  dividendos, Saveback y beneficios de valores. No es el extracto bancario
  original. La cartera se reconstruye desde esas operaciones, aplicando coste
  FIFO, y se comprueba frente a `PORTFOLIO`.
- `agent.py` ejecuta por separado el análisis de cartera y las alertas. Usa la
  cadena de proveedores configurada en `ai_config.json`, conserva el último
  análisis válido y puede enviarlo por Telegram. Las claves se configuran como
  secretos/variables locales; no se guardan en los datos públicos.
- Los workflows de GitHub Actions publican el dashboard en Pages y ejecutan el
  agente por separado. Dos CronJobs externos inician `daily_report.yml` cada
  cinco minutos y `portfolio_agent.yml` cada 30 minutos por
  `workflow_dispatch`; los eventos `schedule` de GitHub Actions están
  desactivados. La ejecución del agente puede tardar; al persistir un análisis
  nuevo se programa además una generación posterior del dashboard. El workflow
  del dashboard se activa por `workflow_run` al completarse correctamente el
  agente y publica el sitio estático en la rama `gh-pages`.
- La pestaña opcional «Asistente IA» del dashboard estático puede conectarse a
  `chat_service/`, un backend independiente para Cloud Run. Este verifica
  tokens OAuth de Google, autoriza una dirección de correo permitida y limita
  el SDK a herramientas de solo lectura sobre el `market_data.json` público.
  La clave Gemini se guarda en Secret Manager, nunca en Pages ni en el
  navegador. El mensaje y el historial reciente se envían a Gemini; el
  servicio no mantiene una base de datos de conversaciones. El despliegue
  requiere configurar Cloud Run, OAuth y las variables de Actions; no se
  despliega automáticamente desde este repositorio.
- La herramienta `get_company_news` resuelve nombres y tickers solo contra las
  empresas publicadas, reutiliza sus titulares de `market_data.json` si alguno
  tiene menos de seis horas y consulta Google News RSS únicamente cuando faltan
  titulares recientes. No guarda otra copia de noticias ni habilita Google
  Search Grounding. El fallback limita el feed a 512 KiB, cinco resultados,
  dos consultas por petición de chat y 15 minutos de caché en memoria; los
  enlaces externos deben ser HTTPS. Los fallos del feed se registran y devuelven
  un estado explícito junto con los titulares guardados que estén disponibles.
- La RSS pública no añade un cargo de herramienta Google Search; las respuestas
  siguen consumiendo la cuota/tokens normales del modelo y su coste depende de
  la clave y facturación configuradas. En el chat, las URLs HTTPS de fuentes se
  convierten en enlaces accesibles sin interpretar HTML ni Markdown del modelo.
- La integración opcional de cotizaciones casi en vivo usa un Worker de
  Cloudflare como proxy limitado del endpoint `mid` no documentado de L&S.
  Cuando está configurado, el navegador consulta cada 15 segundos mientras la
  pestaña está visible y dentro del horario de mercado; prioriza posiciones y
  activos visibles. El proxy solo acepta tickers permitidos, procesa hasta 10
  por solicitud, limita la concurrencia a seis y usa caché local de 15 segundos
  por instancia. La interfaz existente `DashboardMarketData.applyDelta()` actualiza
  la página sin regenerar el HTML. El cron y el snapshot estático siguen como
  respaldo; no se habilitan streaming real, alertas nuevas ni autenticación.
  La activación requiere los secretos de despliegue de Cloudflare y la variable
  de Actions `LIVE_QUOTES_API_URL`. El proveedor puede cambiar o limitar el
  endpoint y sus datos pueden diferir de Trade Republic.

## Datos de mercado y símbolos

- Las cotizaciones se solicitan primero al símbolo europeo configurado en
  `Company.ticker`; `Company.primary_ticker` conserva el símbolo matriz para
  noticias, fundamentales y fallback de precio. La cotización europea de hoy
  se conserva cuando está disponible; solo se prefiere una vela matriz de hoy
  si tiene una marca de tiempo posterior.
- Los símbolos `.DE`, `.F` y `.SG` se tratan como cotizaciones europeas. Yahoo
  puede retrasar o no ofrecer datos; no se garantiza que replique el precio,
  spread u horario de Trade Republic.
- Los símbolos europeos de la lista deben corresponder al activo real, no solo
  parecerse por precio: por ejemplo, `6B0.SG` es SoFi (no `4S0.SG`, que
  identifica ServiceNow), `55H0.SG` es MP Materials (no `54M.SG`) y
  `LYOR.DE` es Smart Overnight Return (no `LYXE.DE`). McDonald's e Indra están
  en seguimiento como `MDO.SG` e `IDA.SG`; Nike y Novo Nordisk ya no se siguen,
  aunque sus operaciones históricas se conservan. El ISIN de SpaceX
  `US84615Q1031` se asocia a `SPCX` y su cotización alemana en EUR se configura
  como `SPX.SG`.
- La comprobación de Yahoo del 2 de noviembre de 2026 mostró velas `.SG` hasta
  las 21:55, no hasta las 23:00. Además, los precios y porcentajes pueden
  diferir de Trade Republic incluso con el mismo activo y la misma divisa;
  comparar cierres no demuestra paridad de proveedor.
- Los precios, cierres anteriores y objetivos se normalizan a EUR. Para una
  cotización no EUR, el precio actual usa el FX más reciente y el cierre
  anterior usa el último cierre FX diario previo, de modo que la variación
  diaria en euros incluye el cambio de divisa.
- Las empresas que tienen un `ls_id` verificado consultan la serie intradía
  `mid` del endpoint público de Lang & Schwarz. El precio y el cierre previo
  del proveedor se usan en EUR para la cotización, el cambio diario y los
  gráficos; solo se aceptan velas de hoy entre 07:30 y 23:00 hora de Madrid y
  no futuras. Las peticiones se limitan a tres simultáneas y usan timeout
  `(4, 10)`. Si falta el identificador, la respuesta falla o la vela queda
  obsoleta durante la sesión, se conserva el fallback existente de Yahoo.
  `yfinance` sigue proporcionando fundamentales, noticias RSS e históricos
  diarios/intradía largos para métricas. `scripts/discover_ls_instruments.py`
  busca identificadores en el endpoint público; la configuración fija solo
  incluye coincidencias verificadas por ISIN.
- Distancias a máximos de 52 semanas y medias móviles y potencial de analistas
  se recalculan respecto al precio actual en EUR, convirtiendo a la divisa
  original de cada referencia fundamental cuando sea necesario.
- La SMA200 representa la media de 200 cierres de sesión. Se usa el dato
  `twoHundredDayAverage` de Yahoo cuando está disponible, dando prioridad al
  ticker matriz si existe; para ETF y fondos indexados se calcula desde los
  últimos 200 cierres, y Azvalor International desde sus últimos 200 valores
  liquidativos del feed público de la gestora. Los precios de la matriz se
  escalan al instrumento local cuando hay una relación de unidades conocida
  (Samsung GDR: 25 acciones ordinarias). Los valores se normalizan a EUR y se
  guardan con cuatro decimales; la interfaz los muestra con dos. Si falta
  historial suficiente, no se inventa la métrica. La distancia al precio es
  contexto descriptivo, no predicción.
- `COMPANIES` clasifica instrumentos como acciones, ETF, fondos indexados,
  fondos activos o empresas privadas. SpaceX se clasifica como acción cotizada;
  Anthropic sigue siendo privada. Los fondos y activos privados no reciben
  valoración PER/PEG como si fueran empresas cotizadas ni señales de rotación
  diseñadas para acciones.
- MercadoLibre se presenta de forma consistente como `MLB1.SG` (EUR), con
  `MELI` como ticker matriz. Ambos identificadores permanecen excluidos del
  análisis IA de posiciones, junto con los ETF excluidos configurados en
  `AI_EXCLUDED_PORTFOLIO_TICKERS`.
- Solo `MLB1.SG` de los símbolos exactos `.SG` adicionales revisados
  (`12D.SG`, `MWV.SG`, `1BE.SG`, `DLT.SG`, `MLB1.SG` y `NOVC.SG`) devolvió
  datos intradía válidos en la comprobación de Yahoo realizada el 2 de
  noviembre de 2026. Esto no implica que variantes con otro código, como
  `12DA.SG` o `1ZB.SG`, carezcan de datos.

## Análisis, alertas y métricas

- El dashboard periódico se genera sin llamar a la IA. El agente independiente
  crea análisis en hitos horarios, mantiene el análisis válido anterior ante
  fallos de proveedor y envía el análisis nuevo a Telegram solo tras generarse
  correctamente.
- El prompt del análisis cubre contexto macro, noticias y comportamiento de
  posiciones incluidas, decisiones mantener/comprar/vender, riesgos y
  candidatas de compra. `EUNL.DE`, `XDWT.DE`, MercadoLibre y otros símbolos
  excluidos no deben reaparecer como posiciones analizadas.
- El escáner «buy the dip» puntúa señales deterministas (drawdown de 52 semanas,
  RSI(14), SMA200 y potencial de analistas, PEG y proximidad de resultados); la
  IA puede explicar la señal, no sustituye la puntuación. La matriz PER+PEG
  prioriza Forward PE positivo sobre PER TTM y muestra combinaciones
  orientativas, pero no ajusta el score ni bloquea señales de suelo porque no
  está ajustada por sector ni ciclo. No clasifica ETF/fondos ni datos
  incompletos.
- La señal informativa de rotación de una posición exige, a la vez, un
  rendimiento propio de al menos 100 % en algún año natural ya finalizado,
  una distancia estrictamente superior al 40 % sobre la SMA200 y una
  cotización en el máximo histórico. El rendimiento anual se calcula con el
  valor de la posición, compras, ventas y costes registrados en ese año, no
  con la variación general del ticker; el año en curso no cuenta. Se exige una
  cotización vigente y datos suficientes. La ficha de la posición se actualiza
  con cotizaciones en vivo y el agente notifica una nueva entrada en esas
  condiciones por Telegram, con deduplicación persistente. Es un aviso para
  revisión manual, no una recomendación ni una orden; no se aplica a
  fondos/ETF ni a empresas privadas.
- Las reglas de salida se separan en dos modos. La «venta parcial por
  euforia/rebalanceo» exige crecimiento de al menos 100 % en los últimos 12
  meses, una distancia estrictamente superior al 40 % sobre SMA200, cotización
  en máximo histórico y una valoración extrema (burbuja/sobrevalorada) o peso
  superior al 12 % con valor superior a 150 €. Sugiere solo el 30-50 % para
  revisión y posible traslado a Core/ETF. La «venta total por tesis rota» usa
  deterioros fundamentales ya calculados por el motor, exige al menos 25 € de
  posición y requiere confirmación externa de la tesis. Las posiciones Core
  configuradas quedan excluidas de ambas ventas por máximos. Las señales se
  muestran en la posición y pueden deduplicarse por Telegram; no son órdenes.
- El diagnóstico de valoración se exporta en las fichas y `market_data.json`,
  llega al prompt IA y acompaña el contexto de alertas de precios y candidatas
  Buy the Dip cuando existen PER y PEG positivos; no es una señal autónoma ni
  altera el score del escáner o los candados de compra. Los beneficios TTM
  atípicos pueden distorsionar el PER; cuando no existe Forward PE, el TTM es
  solo respaldo.
- Las métricas cuantitativas de riesgo (volatilidad, drawdown, Sharpe/Sortino,
  beta/correlación, exposiciones, look-through y stress tests) se calculan con
  históricos públicos para aportar contexto al análisis; no son predicciones.
  Las secciones de riesgo cuantitativo y próxima aportación no se muestran en
  el dashboard.
- Las alertas de movimiento y anomalía son deterministas, con deduplicación y
  estado persistido en la rama `data`. Los secretos de Telegram no se publican.

## Decisiones y límites que deben conservarse

- Mantener el dashboard Python y sus mapas de calor como superficie principal;
  no sustituirlos por el prototipo React.
- La idea de un agente autónomo persistente que reaccione a un feed de mercado
  en tiempo real queda anotada como opción futura, no implementada. El agente
  actual procesa ejecuciones periódicas de los CronJobs externos de 5 y 30
  minutos; no mantiene una conexión WebSocket continua ni envía órdenes.
  Cualquier evolución debe empezar en modo informativo/paper trading, con
  controles de riesgo deterministas, auditoría y aprobación humana antes de
  considerar ejecución.
- No modificar ni leer archivos locales de credenciales para tareas de código,
  ni incluir claves en commits, prompts, JSON o artefactos publicados.
- No hacer commit o push sin solicitud explícita. Si se solicita publicar,
  revisar el estado remoto y confirmar qué cambios locales están incluidos.
- No alterar el historial público de operaciones salvo que la tarea lo pida;
  sus importes y tickers alimentan la reconstrucción FIFO y los gráficos.
- Los datos Yahoo son públicos y pueden estar retrasados, incompletos o diferir
  de la plaza de negociación real. La conversión FX no elimina spreads ni
  diferencias entre proveedores.
- Lang & Schwarz y Trade Republic pueden mostrar distintos lados del spread o
  actualizarse en momentos diferentes. La serie de L&S disponible en Yahoo
  para la comparación puede no contener velas hasta las 23:00; el endpoint
  público y su disponibilidad también pueden cambiar.

## Validación reciente

La suite específica del informe se ejecuta con:

```powershell
python -m unittest discover -s tests -p test_daily_report.py
```

En la validación del 30 de noviembre de 2026 pasaron las 213 pruebas de
`tests/`, las 11 de `chat_service/tests/`, las comprobaciones JavaScript
inline y la sintaxis Python. Repetir las suites tras cambios posteriores
antes de publicar.
