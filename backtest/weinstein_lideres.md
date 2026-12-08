# Líderes en Fase 2: el mejor sistema Weinstein que sale de los datos (9 dic 2026)

Encargo: construir el mejor sistema posible basado en la metodología de Stan Weinstein. Se han probado sus reglas
una a una y combinadas con `tools/lab_w.py` (S&P 500 de cada momento, 2000-2026, decisión el fin de semana y
ejecución en la apertura siguiente, coste del 0,05 % por lado), eligiendo por estabilidad y no por la mejor cifra.
`python -m tools.lab_w /tmp/precios` reproduce los resultados.

## Reglas

- **Mercado.** Solo se compra con el S&P 500 en fase alcista: por encima de su media de 40 semanas (se abre al
  superarla un 2 % y se cierra al perderla un 2 %).
- **Fase 2.** El valor cierra por encima de su media de 30 semanas y la media sube (más alta que hace 4 semanas).
- **Fuerza relativa.** Mansfield por encima de cero y entre el 10 % del índice con más fuerza relativa a 26 semanas
  (sin contar las 4 últimas).
- **Ruptura.** Ha cerrado en un máximo de 26 semanas en alguna de las últimas 4 semanas.
- **Compra.** Hasta 20 valores, un 5 % de la cuenta cada uno, por orden de fuerza, en la apertura del lunes.
- **Venta.** Al salir del tercio más fuerte del índice, o al entrar en Fase 4 (cierre bajo la media de 30 semanas
  con la media bajando). Recorte al 7,5 % cuando un valor pasa del 9,4 % de la cuenta. Sin stops ni objetivos.

## Resultado

| | Rentabilidad anual | Mayor caída | 2000-10 | 2010-16 | 2016-26 |
|---|---|---|---|---|---|
| Líderes en Fase 2 | 15,5 % | −41,2 % | 14,1 % | 13,0 % | 18,7 % |
| Rotación por fuerza (sistema publicado) | 16,5 % | −39,5 % | 13,9 % | 12,5 % | 22,0 % |
| BrAInstein v4 (rupturas) | 4,5 % | −26,4 % | | | |
| Todos a partes iguales | 11,6 % | −57,0 % | 7,9 % | 15,0 % | 12,9 % |
| S&P 500 | 8,0 % | −54,6 % | −0,9 % | 12,5 % | 14,5 % |

946 operaciones (35 al año), 58 % ganadoras, +10,2 % de media, 22 semanas de mediana, 83 % invertido.
Gana al S&P 500 en 18 de 27 años; 6 años negativos, el peor −16 % (2008). Siete caídas de más del 20 %;
la mayor, −41,2 % entre junio y noviembre de 2026. Sin 2026: 14,7 %.

## Comprobaciones

- Orden al azar entre las que cumplen todo lo demás (10 veces): 7,7 % (4,9 % a 8,8 %).
- 30 submuestras con el 70 % de los valores: gana a «todos a partes iguales» en 28, por 1,7 puntos de media.
- Costes del 0,2 % y 0,5 % por lado: 14,9 % y 13,9 %. Decidir con 1 y 2 semanas de retraso: 14,9 % y 15,0 %.
- S&P 400 de cada momento, 2011-2026: 13,4 % (−42,1 %) frente a 12,3 % de todos a partes iguales y 10,3 % del índice.
  La rotación por fuerza da 15,8 % ahí.
- Correlación semanal con la rotación por fuerza: 0,98. Es, en la práctica, el mismo sistema.

## Qué aporta cada regla de Weinstein

| Cambio sobre el diseño final | Rentabilidad anual | Mayor caída |
|---|---|---|
| Diseño final | 15,5 % | −41,2 % |
| Sin Fase 2 ni Mansfield > 0 | 15,4 % | −41,3 % |
| Sin ruptura | 15,0 % | −39,6 % |
| Ruptura esa misma semana | 14,8 % | −40,3 % |
| Sin salida por Fase 4 | 15,5 % | −41,0 % |
| Sin filtro de mercado | 14,2 % | −48,6 % |
| Sin venta por pérdida de fuerza (solo Fase 4) | 13,6 % | −41,7 % |
| Ordenando por Mansfield en vez de fuerza a 26 semanas | 13,4 % | −36,5 % |
| Venta al cerrar bajo la media de 30 semanas | 12,2 % | −34,6 % |
| Volumen doble en la semana de ruptura | 6,3 % | −20,4 % |

Lo que sostiene el resultado es comprar las más fuertes, venderlas cuando dejan de serlo y no comprar con el
mercado bajista. Fase 2, Mansfield positivo, ruptura reciente y salida por Fase 4 no suman ni restan: los valores
más fuertes ya los cumplen casi siempre. El volumen y la venta al perder la media restan.

## Límites

Los de toda la investigación: faltan las empresas desaparecidas, las reglas se han elegido con estos mismos datos,
las compras son simuladas y no hay datos de sectores históricos, así que el filtro de sector de Weinstein no se ha
podido probar.
