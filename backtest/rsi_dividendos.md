# RSI semanal en sobreventa con pagadoras de dividendo (prueba, 7 dic 2026)

Idea probada: comprar un importe fijo cada vez que el RSI semanal (14) de una empresa cae por debajo de 30,
sin vender nunca, solo en empresas del S&P 500 de cada momento que pagan dividendo y no lo han recortado en
cinco años. Compras entre 2003 y 2026 en la apertura de la semana siguiente; dividendos reinvertidos.
Herramientas: `tools/dividendos.py` (historial de dividendos) y `tools/rsi_dividendos.py`.

## Resultado

| Qué se compra | Compras | Rentabilidad anual del dinero | Mismo dinero y fechas en el S&P 500 | En la cesta del grupo |
|---|---|---|---|---|
| Todas las del índice | 3.721 | 16,1 % | 13,3 % | 13,8 % |
| Pagan dividendo | 2.964 | 13,3 % | 13,3 % | 13,8 % |
| Sin recorte en 5 años | 2.270 | 13,0 % | 13,3 % | 13,5 % |
| Sin recorte en 10 años | 1.581 | 13,2 % | 13,9 % | 13,8 % |
| Sin recorte 5 a. y rentabilidad ≥ 4 % | 677 | 13,4 % | 13,8 % | 15,6 % |
| Sin recorte 5 a. y rentabilidad ≥ 6 % | 243 | 14,4 % | 14,3 % | 18,8 % |
| No pagan dividendo | 757 | 21,5 % | 13,2 % | 13,7 % |

- El mismo dinero aportado cada semana al S&P 500, sin esperar señales: 12,1 %.
- Comprar al recuperar el 30 en vez de al perderlo: 12,9 %. Vender si recorta el dividendo: 13,3 %.
- Compras de 2022 a 2026: 13,6 % frente a 16,5 % del S&P 500 con el mismo dinero y fechas.
- Cuenta completa con una aportación semanal fija y la caja esperando señales (sin intereses): 11,0 %,
  con un 22 % de caja de media; el mismo dinero cada semana al S&P 500, 12,1 %.
- Sin reinvertir: 2,27 M$ invertidos valen 7,72 M$ y han cobrado 1,23 M$ en dividendos; la renta de 2025
  es el 6,1 % de lo invertido y el 1,8 % del valor de mercado.
- Las compras se concentran: 346 en 2008, 293 en 2020, 6 en 2013.

## Límites

- Ninguna de las 716 empresas con datos deja de cotizar: faltan todas las que quebraron o fueron excluidas.
  Es el sesgo que más favorece a una estrategia que compra caídas y no vende nunca.
- No incluye análisis fundamental; el filtro de dividendos es el único criterio de calidad.
- Solo empresas del S&P 500. No dice nada de valores de alta rentabilidad fuera del índice.
- El detector de recortes da algunos falsos recortes (excluye de más, no de menos).
