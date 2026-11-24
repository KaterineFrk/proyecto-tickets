"""Pruebas unitarias del limitador: ventana deslizante y tope de memoria."""

from app.auth.rate_limit import LoginRateLimiter
from tests.conftest import FakeClock


def make(clock: FakeClock, max_entries: int = 100) -> LoginRateLimiter:
    return LoginRateLimiter(
        max_failures_per_email_ip=3,
        max_failures_per_ip=10,
        window_seconds=60,
        max_entries=max_entries,
        clock=clock,
    )


def test_los_fallos_fuera_de_la_ventana_no_cuentan():
    clock = FakeClock()
    limiter = make(clock)
    limiter.register_failure("a@x.test", "1.1.1.1")
    limiter.register_failure("a@x.test", "1.1.1.1")
    clock.advance(61)
    limiter.register_failure("a@x.test", "1.1.1.1")

    assert limiter.retry_after("a@x.test", "1.1.1.1") is None


def test_el_bloqueo_vence_solo():
    clock = FakeClock()
    limiter = make(clock)
    for _ in range(3):
        limiter.register_failure("a@x.test", "1.1.1.1")

    assert limiter.retry_after("a@x.test", "1.1.1.1") == 60
    clock.advance(30)
    assert limiter.retry_after("a@x.test", "1.1.1.1") == 30
    clock.advance(30)
    assert limiter.retry_after("a@x.test", "1.1.1.1") is None


def test_tope_de_entradas_limpia_las_vencidas_y_no_crece_sin_limite():
    clock = FakeClock()
    limiter = make(clock, max_entries=10)
    for i in range(5):
        limiter.register_failure(f"u{i}@x.test", f"10.0.0.{i}")  # 2 entradas por fallo
    assert len(limiter) == 10

    clock.advance(61)  # todas vencidas
    limiter.register_failure("nuevo@x.test", "10.0.1.1")
    assert len(limiter) == 2

    for i in range(100):
        limiter.register_failure(f"flood{i}@x.test", f"10.1.0.{i}")
    assert len(limiter) <= 10


def test_el_tope_conserva_los_bloqueos_vigentes_mientras_puede():
    clock = FakeClock()
    limiter = make(clock, max_entries=6)
    for _ in range(3):
        limiter.register_failure("victima@x.test", "1.1.1.1")  # bloqueada
    for i in range(4):
        limiter.register_failure(f"otro{i}@x.test", f"2.2.2.{i}")

    assert limiter.retry_after("victima@x.test", "1.1.1.1") is not None
