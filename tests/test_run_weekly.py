import datetime as dt

from bot import run_weekly


def test_r_x6_el_ciclo_semanal_no_se_repite_aunque_se_programe_varias_veces(tmp_path):
    sabado, domingo, lunes = dt.date(2026, 12, 5), dt.date(2026, 12, 6), dt.date(2026, 12, 7)
    assert run_weekly.week_id(sabado) == run_weekly.week_id(domingo) == "2026-12-04"   # el viernes de esa vela
    assert run_weekly.week_id(lunes) == "2026-12-04" and run_weekly.week_id(dt.date(2026, 12, 12)) == "2026-12-11"
    assert not run_weekly.already_done(tmp_path, sabado)                 # nunca se ha ejecutado
    (tmp_path / "last_weekly.txt").write_text("2026-12-04\n", encoding="utf-8")
    assert run_weekly.already_done(tmp_path, sabado) and run_weekly.already_done(tmp_path, domingo)
    assert not run_weekly.already_done(tmp_path, dt.date(2026, 12, 12))  # el fin de semana siguiente toca otra vez
