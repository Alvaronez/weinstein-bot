# Fuentes de las listas

- `sp500.txt`, `nasdaq100.txt`: componentes actuales, de Wikipedia (se actualizan en cada ejecución).
- `sp500_2016.txt`, `sp500_hist.txt`, `sp500_intervals.csv`: composición histórica del S&P 500 desde 1996,
  del repositorio público https://github.com/fja05680/sp500 (licencia MIT, © 2019-2020 Farrell J. Aultman).
  Solo se usan en las pruebas de validación: permiten simular comprando únicamente acciones que en esa
  fecha estaban en el índice.
- `adr_europa.txt`, `adr_china.txt`, `materias_primas.txt`, `bitcoin.txt`: listas propias, hechas a mano.
- `sp400_hist.txt`, `sp600_hist.txt`, `sp1000_intervals.csv`: composición histórica del S&P 400 (medianas, cada
  trimestre desde marzo de 2011) y del S&P 600 (pequeñas, desde marzo de 2021), reconstruida con las versiones
  antiguas de las listas de Wikipedia (`python -m tools.indices_hist`). Solo se usan en las pruebas de validación.
  Muchas empresas que salieron del índice ya no tienen precios disponibles.
