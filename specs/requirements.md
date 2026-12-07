# 1 · Requisitos

Bot de trading semanal basado en el Análisis de Fases de Stan Weinstein.
Formato EARS (CUANDO / SI … ENTONCES el sistema DEBE …). Cada requisito tiene un
identificador que se referencia desde `design.md`, `tasks.md` y los tests.

## Contexto y decisiones cerradas

| Decisión | Valor |
|---|---|
| Bróker | Alpaca, cuenta **paper** (API REST v2) |
| Universo | S&P 500 + Nasdaq 100 + ADR europeos y chinos (operables, R-U5) y STOXX 600 (solo señal, ver R-U3) |
| Marco temporal | Velas semanales; media de 30 semanas |
| Momento de decisión | Fin de semana, mercado cerrado |
| Ejecución y web | GitHub Actions + GitHub Pages |
| Sentido | Solo largos |

## R-U · Universo y datos

- **R-U1** El sistema DEBE construir el universo con los componentes del S&P 500 y del Nasdaq 100, con caché local por si la fuente falla.
- **R-U2** El sistema DEBE trabajar con velas semanales (cierre de viernes) obtenidas agregando datos diarios, y DEBE descartar la vela de la semana en curso si no está cerrada.
- **R-U3** Alpaca solo opera acciones de EE. UU. Para los valores del STOXX 600 el sistema DEBE calcular fase y señales y mostrarlas en la web como «señal sin ejecución», y NO DEBE enviar órdenes.
- **R-U4** El sistema DEBE poder comprar un valor a partir de 30 semanas de histórico (la media de 30 semanas; su pendiente necesita 4 más). Con menos de 52 semanas, la fuerza relativa se calcula con las semanas disponibles.
- **R-U5** El universo operable PUEDE ampliarse con listas propias de valores cotizados en EE. UU. (`universe/*.txt`): ADR europeos y ADR chinos, activos; fondos de materias primas, desactivados tras la prueba. Se analizan y operan como cualquier otro valor, con la fuerza relativa medida contra el S&P 500. El sistema NO DEBE tener abiertas a la vez más posiciones de un grupo que las indicadas en `universe.max_open` (ADR chinos: 2); las compras ya colocadas esa semana cuentan para el tope.
- **R-U6** El sistema NO opera criptomonedas, ni directamente ni mediante fondos cotizados: cotizan también en fin de semana y el sistema toma sus decisiones con el mercado cerrado. La web DEBE decirlo.

## R-F · Clasificación de fases

- **R-F1** El sistema DEBE calcular para cada valor: MM30 semanal, su pendiente (variación a 4 semanas), la Fuerza Relativa de Mansfield (52 semanas) frente a su índice y el ratio de volumen frente a la media de las 4 semanas previas.
- **R-F2** El sistema DEBE etiquetar cada semana como:
  - **Fase 2** — cierre sobre la MM30 y MM30 ascendente.
  - **Fase 4** — cierre bajo la MM30 y MM30 descendente.
  - **Fase 3** — cualquier otro estado cuando la última tendencia definida fue la Fase 2 (media que se aplana o precio que la pierde).
  - **Fase 1** — cualquier otro estado cuando la última tendencia definida fue la Fase 4 (suelo).
- **R-F3** El sistema DEBE conocer cuántas semanas lleva vigente la tendencia actual (antigüedad de la Fase 2).

## R-R · Resistencias

- **R-R1** El sistema DEBE detectar máximos pivote (máximo de una ventana de ±3 semanas) en las últimas 104 semanas y agruparlos en zonas de resistencia cuando difieran menos de un 3 %.
- **R-R2** Una zona es un nivel de ruptura válido si tiene al menos 2 toques o su último toque tiene 3 semanas o más. El máximo reciente aún no confirmado como pivote NO lo es (no hay base formada).
- **R-R3** Las zonas por debajo del cierre actual se consideran superadas y NO cuentan.

## R-E · Entradas

El bot no se adelanta a la ruptura: compra cuando ya está confirmada y en su retroceso.

- **R-E1** El sistema solo DEBE proponer compras en valores en **Fase 2**, o saliendo de la base (cierre sobre la MM30 y MM30 sin caer), con MRS > 0 (`entry.min_mrs`; la versión 1 probó un mínimo de 10, que medido en cartera no aporta). NO se descarta un valor por estar lejos de su MM30.
- **R-E2** DEBE existir una **ruptura confirmada**: en las últimas 6 semanas un cierre semanal superó en un 0,5 % una zona de resistencia válida, con un volumen esa semana de al menos 2× la media de las 4 semanas previas. SI el precio volvió a cerrar más de un 3 % por debajo del nivel roto, la ruptura se considera fallida.
- **R-E3** Con una ruptura confirmada el sistema DEBE colocar UNA orden límite GTC con el tamaño completo (`entry.full_first`): la compra en confirmación el fin de semana de la ruptura o, si ya pasó, la compra en retroceso. (Hasta la versión 0 eran dos órdenes a mitad de tamaño; las acciones que no retrocedían, las mejores, se quedaban con media posición.)
  - **compra en confirmación** — solo el fin de semana de la ruptura, por lejos que haya cerrado del nivel roto (el tamaño se ajusta al riesgo, R-E5); límite un 1 % sobre el último cierre;
  - **compra en retroceso** — durante toda la ventana de 6 semanas; límite un 1 % sobre el nivel roto.
- **R-E4** El sistema NO DEBE colocar una orden SI:
  - a) la siguiente resistencia anterior queda a menos de un **12 %** por encima del precio de compra (el 12 % es la rentabilidad anual objetivo). Ese margen se guarda en cada señal (`room_pct`; subida libre si no hay resistencia) y DEBE puntuar en el motor de patrimonio al elegir entre señales o sustituir una posición por otra (pendiente de definir, R-P);
  - b) (Retirado: no hay tope de distancia al stop. Un stop lejano reduce el capital invertido, R-E5.)
  - c) el S&P 500 está en Fase 4.
  SI el S&P 500 está en Fase 3, el riesgo por operación DEBE reducirse a la mitad.
- **R-E5** El tamaño total DEBE calcularse por riesgo: 1 % del patrimonio dividido por la distancia al stop, con un máximo del 10 % del patrimonio por posición, un máximo de 15 posiciones y sin apalancamiento.
- **R-E5b** (v2) La liquidez que no está invertida en acciones DEBE aparcarse en el índice (`idle.symbol`, por defecto SPY): cada fin de semana se vende índice para pagar las compras previstas y se compra con lo que sobra, sin operar por diferencias menores del 2 % del patrimonio. El índice aparcado NO es una posición del método: no lleva stop ni se gestiona. SI una compra deja la liquidez en negativo, el guardián diario vende índice para cubrirla.
- **R-E5d** (v3) El sistema PUEDE ampliar una posición abierta hasta `entry.pyramid` veces (2): SOLO con una nueva ruptura confirmada esa semana por encima de la anterior, sin señales de debilidad y con el stop ya por encima del precio medio de compra. El tamaño se calcula por riesgo hasta el stop actual, sin superar el de la compra original ni el peso máximo por posición.
- **R-E5c** (v2) El sistema PUEDE colocar hasta `risk.overbook` órdenes de compra más que huecos libres; el guardián diario cancela las sobrantes, de menor prioridad, cuando la cartera se llena.
- **R-E5e** (v4) El riesgo por operación DEBE ajustarse a la fuerza relativa de Mansfield de la señal (`risk.strength`): × 1,5 si es 25 o más, × 0,6 si es menor de 10 y × 1 en el resto. El máximo del 10 % por posición no cambia.
- **R-E5f** (v4) El sistema DEBE ampliar una posición abierta por avance (`entry.scale: tortuga`): media posición más cuando el cierre semanal supera el precio de la primera compra en una vez el rango medio semanal (ATR de 14 semanas) que había al comprar, y otra media al superarlo en dos veces. SOLO sin señales de debilidad, sin ventas esa semana, con el S&P 500 fuera de Fase 4, sin superar el 10 % por posición y sin apalancamiento. El stop es el de la posición.
- **R-E8** (rotación, `rotation.enabled`) Con la cartera llena, una señal con fuerza relativa de Mansfield de `rotation.min_signal_mrs` (25) o más PUEDE desplazar a la posición que más pierde de las que llevan al menos `rotation.min_weeks` (4) semanas en cartera; como máximo `rotation.max_per_week` (2) por semana. Si ninguna posición cumple las condiciones, no hay rotación.
  - a) Si hay liquidez libre para la compra nueva, el sistema DEBE colocarla con esa liquidez (de forma excepcional habrá una posición más que el máximo) y anunciar qué posición saldría. SOLO si la compra se ejecuta, el guardián diario DEBE vender esa posición a mercado en la sesión siguiente; si no se ejecuta, no se vende nada. Si la venta no llegó a darse antes del fin de semana, la da el ciclo semanal.
  - b) Si no hay liquidez libre y la compra nueva es en confirmación (se ejecuta el 99 % de las semanas), el sistema DEBE dar el fin de semana las dos órdenes: vender a mercado la posición que sale, en la apertura siguiente, y colocar la compra limitada. Una compra en retroceso (se ejecuta el 17 % de las semanas) NO provoca rotación sin liquidez.
  - c) El guardián diario NO DEBE cancelar una compra por rotación por estar la cartera llena.
- **R-E6** CUANDO haya más candidatos que huecos, el sistema DEBE priorizar por MRS descendente. A una posición ya abierta solo se le puede añadir la compra en retroceso, una vez, y nunca si ha dado señales de debilidad.
- **R-E7** Las órdenes de entrada no ejecutadas DEBEN cancelarse y recalcularse cada fin de semana.
- **R-E8** Toda ruptura que no acabe en orden DEBE quedar registrada con su motivo (en `state/analysis.json` y en el registro de la simulación). No se muestra en la web.

## R-S · Stops

- **R-S1** El stop inicial DEBE quedar siempre por debajo de la MM30 y por debajo del último pivote relevante (el mínimo desde el que arrancó la subida que rompe la resistencia): un 1 % bajo el menor de los dos.
- **R-S2** Toda posición abierta DEBE tener en el bróker una orden **sell stop GTC** por la totalidad de sus títulos.
- **R-S3** En Fase 2 el stop DEBE subirse a un 1 % por debajo del menor entre el último mínimo de corrección confirmado y la MM30. En Fase 3 DEBE ajustarse bajo el último mínimo de corrección aunque quede por encima de la MM30.
- **R-S4** El stop NUNCA DEBE bajarse.
- **R-S5** SI una entrada se ejecuta entre semana sin stop asociado, ENTONCES el guardián diario DEBE colocarlo ese mismo día al nivel decidido el fin de semana. El guardián no toma ninguna otra decisión.

## R-D · Reducciones y salidas por debilidad

- **R-D1** CUANDO una posición pase a **Fase 3**, el sistema DEBE vender el 50 %.
- **R-D2** CUANDO la MRS sea negativa dos semanas seguidas, el sistema DEBE vender el 25 %.
- **R-D3** (Retirado: el volumen se exige antes de comprar, R-E2.)
- **R-D4** Cada regla de reducción DEBE aplicarse una sola vez por posición; si coinciden varias se aplica la mayor.
- **R-D5** CUANDO una posición pase a **Fase 4**, el sistema DEBE vender la totalidad a mercado en la siguiente apertura.
- **R-D6** Tras una reducción, el stop DEBE recolocarse por los títulos restantes.

## R-X · Ejecución

- **R-X1** El ciclo semanal DEBE negarse a ejecutarse si el mercado está abierto.
- **R-X2** El sistema DEBE ofrecer un modo `--dry-run` que calcule y registre las decisiones sin enviar órdenes.
- **R-X3** Las claves de Alpaca DEBEN leerse de variables de entorno y nunca guardarse en el repositorio.
- **R-X4** Un error con un valor NO DEBE detener el ciclo del resto.
- **R-X5** La ejecución programada NO DEBE depender de que GitHub lance cada tarea a su hora: sus tareas programadas llegan con horas de retraso y a veces no llegan. El ciclo semanal se programa varias veces durante el fin de semana y solo el primer intento que llega lo ejecuta (`--once`, con la marca `state/last_weekly.txt`). El guardián diario se programa varias veces al día; repetirlo no tiene efecto.

## R-W · Web

- **R-W1** La web DEBE mostrar la rentabilidad acumulada desde la puesta en marcha del bot, el patrimonio con la liquidez y, con al menos 90 días de datos, el CAGR (rentabilidad anualizada) junto al del S&P 500.
- **R-W2** La web DEBE mostrar el alfa frente al S&P 500 como exceso de rentabilidad acumulada.
- **R-W3** La web DEBE mostrar la curva de patrimonio del bot y la del S&P 500 en base 100 sobre un mismo eje.
- **R-W4** La web DEBE mostrar las **nuevas órdenes de la semana** (valor, orden, motivo): solo lo que cambia respecto a la semana anterior. Tipos: compra tras ruptura confirmada y compra en retroceso (con su precio y su stop), venta parcial (con el porcentaje de la posición), salida total y subida de stop (con el nivel anterior y el nuevo). Los precios van en la divisa del activo. Un stop que no se mueve NO aparece aquí.
- **R-W5** La web DEBE mostrar las **posiciones abiertas** (valor, precio medio, stop vigente y análisis). El análisis se escribe cada fin de semana para todas las posiciones, haya señal o no: situación del valor, qué se ha hecho esa semana y qué se vigila. También DEBE mostrar las señales europeas.
- **R-W6** La web DEBE ser estática y regenerarse en cada ejecución.
- **R-W7** Tras cada ciclo semanal el sistema DEBE publicar un **resumen en tres frases** (estado del mercado, órdenes nuevas, estado de la cartera), añadirlo al archivo de semanas (`docs/semanas.json`, hasta 104) y a una **fuente RSS** (`docs/feed.xml`), que es el único mecanismo de avisos: la web NO DEBE pedir datos personales.
- **R-W8** La web DEBE mostrar el **estado del mercado**: la fase del S&P 500, lo que implica para el sistema y el número de valores operables en cada fase; y DEBE permitir **buscar un valor** del universo y ver su fase, su fuerza relativa, su distancia a la MM30 y, si lo hay, el motivo por el que no tiene orden (`docs/fases.json`). La ficha describe lo que hacen las reglas y NO DEBE redactarse como recomendación.
- **R-W9** La web DEBE mostrar el **historial verificable**: todas las operaciones cerradas, de la primera compra a la última venta, sin seleccionar (`docs/operaciones.json`), con su gráfico de **velas japonesas semanales**, la MM30 y las compras y ventas marcadas (`docs/velas/`), y un enlace al historial público de cambios de los datos. Las posiciones abiertas y las órdenes de la semana DEBEN tener el mismo gráfico con el stop.
- **R-W10** La web DEBE indicar el **estado del sistema**: fecha del último ciclo semanal y del último control diario, y si el ciclo va con retraso.
- **R-W11** La web DEBE incluir, en lenguaje llano: cómo funciona (todas las reglas), resultados y límites (la prueba con la composición histórica del índice y lo que no se sabe), el registro de cambios de reglas con las ideas descartadas, una introducción al método y una página con la identidad del autor, sus conflictos de interés, las fuentes, la frecuencia de actualización y los riesgos.
- **R-W12** La web NO DEBE prometer rentabilidades, destacar solo las mejores operaciones, meter prisa ni ofrecer ningún canal de consejo personal. Los datos de ejemplo (`?demo`) DEBEN ir rotulados como inventados y NO DEBEN mostrar un resultado mejor que el del índice.

- **R-W13** Desde el 7 de diciembre de 2026 la web pública DEBE mostrar **solo el segundo sistema** (R-M). El primero sigue funcionando en su cuenta de prueba y generando sus datos para poder compararlos más adelante, pero sus páginas quedan fuera del menú y sin indexar (`w-index.html`, `w-historial.html`). R-W1 a R-W12 se aplican a las páginas del sistema publicado.

## R-M · Segundo sistema: rotación por fuerza

Sistema independiente del anterior, en paralelo, para compararlos en vivo. Reglas fijadas tras la investigación del
5 de diciembre de 2026 (`backtest/rotacion.md`). No comparte estado, órdenes ni cuenta con el primero.

- **R-M1** El universo son los miembros actuales del S&P 500. El sistema NO DEBE usar bróker ni claves: lleva una **cartera simulada** de 100.000 $ ficticios que arranca en liquidez el día de la primera ejecución.
- **R-M2** Cada fin de semana DEBE ordenar los valores por su **fuerza**: la subida del cierre semanal ajustado en 26 semanas, sin contar las 4 más recientes. Se excluyen los valores sin historia suficiente o con saltos semanales de más del 80 % en el último año.
- **R-M3** **Filtro de mercado:** con banda del 2 % sobre la media de 40 semanas del S&P 500 (SPY). Se abre cuando el cierre semanal supera la media en un 2 % y se cierra cuando cae un 2 % por debajo. Con el filtro cerrado NO DEBE comprar; las posiciones abiertas siguen su regla de venta.
- **R-M4** **Compra:** hasta 20 valores, un 5 % del patrimonio cada uno, de entre el 10 % más fuerte de la lista y que coticen sobre su media de 30 semanas, por orden de fuerza y sin gastar más liquidez de la disponible.
- **R-M5** **Venta:** toda la posición cuando el valor sale del tercio más fuerte o deja de estar en la lista. **Recorte:** si una posición pesa más del 9,4 % de la cartera, se vende lo necesario para dejarla en el 7,5 %. No hay stops ni objetivos de beneficio.
- **R-M6** Las órdenes DEBEN ejecutarse, en la simulación, al **precio de apertura de la primera sesión posterior** a la decisión, primero las ventas, con un coste del 0,05 % por operación. Los dividendos de las posiciones se abonan en liquidez y los splits ajustan el número de títulos.
- **R-M7** El proceso DEBE poder lanzarse cualquier día y repetirse sin efecto: cada orden se ejecuta una sola vez y cada semana se decide una sola vez. Un fallo suyo NO DEBE afectar al primer sistema.
- **R-M8** La web DEBE mostrar: el resumen de la semana, el estado del filtro, las órdenes con su motivo, la cartera con velas semanales, la curva frente al S&P 500 con dividendos (portada); la clasificación completa con buscador (`docs/fuerza_lista.json`); todas las operaciones cerradas con su gráfico y el archivo de semanas; las reglas con ejemplos históricos; el resultado de la simulación con sus reservas, y una fuente RSS (`docs/avisos.xml`). DEBE dejar claro que es una cartera simulada y cumplir R-W12.

## Fuera de alcance

Cortos, opciones, intradía, ejecución en Europa, optimización de parámetros y backtesting (se propone como siguiente iteración).
