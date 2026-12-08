# Doble techo tras una ruptura fallida de la MM30 (prueba, 8 dic 2026)

Patrón probado sobre el sistema de rupturas (BrAInstein v4): el precio cierra sobre la MM30 y marca un máximo
sin que la fuerza relativa de Mansfield llegue a ser positiva; después cierra bajo la MM30 (ruptura fallida).
Desde ese cierre se coloca un stop de compra sobre aquel máximo (vale 52 semanas, mientras no se supere), solo
si el precio de la orden deja la fuerza relativa por encima de cero. Stop, tamaño, escalones y salidas, como v4.
Miembros del S&P 500 de cada momento, 2000-2026, cartera de 15 posiciones.
`python -m bot.backtest --experiment doble --universe sp500_hist --years 27 --dump` (volcado fuera del repositorio).

| Variante | Operaciones | Ganadoras | Resultado medio | Mediana | Cartera: rentabilidad anual | Caída máxima |
|---|---|---|---|---|---|---|
| v4 (actual) | 1.064 | 35 % | +0,9 % | −4,0 % | 4,4 % a 4,8 % | −23 % a −24 % |
| Doble techo, sin revisión | 93 | 30 % | +0,9 % | −4,2 % | 0,7 % (8 % invertido) | −9 % |
| Con venta el lunes si no cierra sobre el nivel con fuerza positiva | 94 | 27 % | +0,7 % | −2,0 % | 0,5 % | −5 % |
| Con venta el lunes si además falta Fase 2 o volumen | 95 | 53 % | +0,4 % | +0,2 % | 0,1 % | −2 % |
| Mismo dibujo sin condiciones de fuerza relativa | 1.572 | 37 % | +1,1 % | −3,5 % | 3,2 % a 4,3 % | −17 % a −25 % |

- De 4.987 órdenes colocadas se ejecutaron 93 (3,5 al año).
- Sin las tres mejores operaciones la media es −1,7 %. Intervalo del 90 % de la media por remuestreo: −2,3 % a +4,2 %.
- Fuerza relativa aún negativa al colocar la orden: 52 operaciones, 27 % ganadoras, −2,3 % de media.
  Ya positiva: 41 operaciones, 34 % ganadoras, +5,0 % de media.
- Desde 2018 la media anual es negativa salvo en 2020 y 2024.
- En el dibujo sin condiciones de fuerza, las órdenes que dejan la fuerza por encima de cero rinden +0,8 % de media
  y las que no, +2,6 %: la condición no separa las buenas de las malas.

Conclusión: no mejora a v4 y aparece demasiado poco para sostener una cartera.
