# Orden en el nivel que deja la fuerza relativa positiva (prueba, 8 dic 2026)

Idea probada sobre el sistema de rupturas (BrAInstein v4): no esperar al cierre semanal confirmado, sino colocar un
stop de compra sobre la resistencia más cercana cuyo precio, de ejecutarse, deja la fuerza relativa de Mansfield
por encima de cero. Solo se exige precio sobre la MM30; no se exige Fase 2 ni fuerza positiva al colocar la orden.
Stop, tamaño por riesgo, escalones y salidas, como en v4. Miembros del S&P 500 de cada momento, 2000-2026,
cartera de 15 posiciones. `python -m bot.backtest --experiment nivel --universe sp500_hist --years 27 --dump`
(el volcado, de 80 MB, no se guarda en el repositorio).

| Variante | Operaciones | Ganadoras | Resultado medio | Cartera: rentabilidad anual | Caída máxima |
|---|---|---|---|---|---|
| v4 (actual) | 1.064 | 35 % | +0,9 % | 4,4 % a 4,8 % | −23 % a −24 % |
| Orden en el nivel, sin revisión | 5.528 | 36 % | +1,2 % | 2,7 % a 4,9 % | −27 % a −34 % |
| Con venta el lunes si no cierra sobre el nivel con fuerza positiva | 7.773 | 27 % | +0,6 % | 2,6 % a 5,2 % | −22 % a −34 % |
| Con venta el lunes si además falta Fase 2 o volumen | 14.038 | 50 % | +0,2 % | 1,1 % a 3,0 % | −16 % a −37 % |

El rango de cartera recoge distintas formas de elegir qué órdenes colocar (las más cercanas al precio o las de más
fuerza estimada) y cuántas órdenes de más se permiten (5, 15 o sin tope).

- Órdenes colocadas con fuerza relativa negativa: 1.008 operaciones, 35 % ganadoras, +0,8 % de media (resto: +1,3 %).
- Solo el 4,2 % de las órdenes ejecutadas acaba la semana confirmada (Fase 2, fuerza positiva, volumen 2×).
  Esas 236, compradas en el nivel: 47 % ganadoras y +6,1 % de media. Las mismas rupturas compradas como hace v4,
  la semana siguiente y un 4,9 % de media por encima del nivel: 36 % ganadoras y +0,8 %.
- Las no confirmadas cierran su primera semana, de media, al precio de compra (−0,04 %).

Conclusión: no mejora la cartera. La ventaja de comprar en el nivel existe solo en las rupturas que luego se
confirman, y no hay forma de saber cuáles serán al colocar la orden.
