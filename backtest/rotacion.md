# Investigación: rotación por fuerza (5 de diciembre de 2026)

Encargo: diseñar con libertad un sistema que detecte una tendencia y opere a favor de ella, iterando en simulación.
**Nada de esto está aplicado al bot.** Se reproduce con `python -m tools.lab precios` (precios en la rama `datos`).

## Diseño al que se llegó

| Pieza | Regla |
|---|---|
| Universo | Miembros del S&P 500 en cada momento |
| Decisión | Cada fin de semana, con velas semanales; se ejecuta en la apertura siguiente |
| Fuerza | Subida de las últimas 26 semanas, sin contar las 4 más recientes |
| Compra | Hasta 20 valores, a partes iguales (5 %), de entre el 10 % más fuerte y por encima de su media de 30 semanas |
| Filtro de mercado | No se compra si el S&P 500 está bajo su media de 40 semanas (banda del 2 % para evitar idas y venidas) |
| Venta | Cuando el valor deja de estar en el tercio más fuerte |
| Recorte | Si una posición pasa del 9,4 % de la cartera, se recorta al 7,5 % |

Sin stops, sin objetivos de beneficio y sin apalancamiento. Coste simulado: 0,05 % por operación.

## Resultado

| S&P 500 de cada momento, 2000–2026 | Rentabilidad anual | Mayor caída |
|---|---|---|
| Rotación por fuerza | 16,5 % | −39,5 % |
| Todos los miembros disponibles, a partes iguales | 11,6 % | −57,0 % |
| S&P 500 (SPY, con dividendos) | 8,0 % | −54,6 % |
| Sistema actual del bot (v4) | 4,5 % | −26,4 % |

Por periodos (rotación / todos a partes iguales / SPY): 2000–2010 13,9 / 7,9 / −0,9; 2010–2016 12,5 / 15,0 / 12,5;
2016–2026 22,0 / 12,9 / 14,5. Sin contar 2026, la rotación da 14,9 % al año.

| Fuera de muestra: S&P 400 de cada momento, 2011–2026 (mismas reglas) | Rentabilidad anual | Mayor caída |
|---|---|---|
| Rotación por fuerza | 15,8 % | −39,6 % |
| Todos los miembros disponibles, a partes iguales | 12,3 % | −41,4 % |
| S&P 400 (IJH) | 10,3 % | −39,7 % |

## Comprobaciones

- **Vecindad:** con subidas de 13 a 39 semanas el resultado se mueve entre 13 % y 16,5 %; con 52 semanas baja a 11–12 %.
- **Placebo** (ordenar cada valor por la fuerza de otro al azar): 9,3 % de media en el S&P 500 y 7,9 % en el S&P 400.
- **Submuestras** (30 sorteos con el 70 % de los valores): gana a «todos a partes iguales» en 30 de 30 en el S&P 500
  (+2,5 puntos de media) y en 23 de 30 en el S&P 400 (+1,2 puntos).
- **Costes:** con 0,2 % por operación, 15,8 %; con 0,5 %, 14,5 %.
- **Retraso** de una o dos semanas entre señal y ejecución: 15,9 % y 14,6 %.
- 996 operaciones en 27 años (37 al año), 20 semanas de permanencia mediana, 57 % ganadoras.

## Límites

- **Sesgo de supervivencia.** Faltan los precios de muchas empresas desaparecidas: en 2000 solo hay datos del 47 % de
  los miembros; hoy, de casi todos. Por eso la vara justa no es el SPY sino «todos a partes iguales», que con estos
  mismos datos da 11,6 %. La ventaja medida frente a esa vara es de 2 a 5 puntos al año.
- **No es un sistema defensivo.** Nueve caídas de más del 20 %; la mayor, −39 % entre octubre y noviembre de 2026,
  con el índice casi plano, por concentración en un mismo tipo de empresas. En 2020, −35 %.
- **Hubo años perdiendo frente al índice** (8 de 27) y un periodo entero, 2010–2016, por debajo de tener todo.
- **Se probaron decenas de variantes** sobre los mismos datos. El diseño se eligió por mesetas y por coincidir en los
  dos índices, pero parte de la ventaja puede ser ajuste al pasado.

## Lo que se probó y no se incorporó

Salida al perder la media de 30 semanas (menos caída en el S&P 500, peor en el S&P 400), stops de seguimiento,
salir de todo con el mercado bajista, tamaño por volatilidad (2,5 puntos menos de rentabilidad por 3–6 de caída),
más posiciones, filtros de volatilidad, fuerza a 52 semanas, pendiente de regresión, liquidez en bonos (+0,3).

También, con las reglas actuales del bot: medianas y pequeñas de cada momento (5,0 % y 4,5 % al año) y stop del 8 %
con venta por objetivo (3,0 % a 4,6 %). Seguir solo la tendencia del propio índice (dentro sobre su media de 40
semanas, fuera por debajo) da entre 5 % y 8 % al año con caídas de −19 % a −34 %.
