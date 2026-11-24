"""Base declarativa, tipos y opciones comunes (docs/modelo-datos.md §1)."""

from datetime import UTC, datetime

from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase

# Opciones de todas las tablas: InnoDB, utf8mb4 y collation explícita.
TABLE_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_uca1400_ai_ci",
}

# Todas las llaves foráneas: sin borrado ni actualización en cascada.
RESTRICT = {"ondelete": "RESTRICT", "onupdate": "RESTRICT"}

UBigInt = mysql.BIGINT(unsigned=True)
UInt = mysql.INTEGER(unsigned=True)
UTinyInt = mysql.TINYINT(unsigned=True)
DateTime6 = mysql.DATETIME(fsp=6)


def ascii_bin_char(length: int) -> mysql.CHAR:
    """CHAR comparado byte a byte: "ABC", "abc" y "abc " son distintos."""
    return mysql.CHAR(length, charset="ascii", collation="ascii_bin")


def ascii_bin_varchar(length: int) -> mysql.VARCHAR:
    """VARCHAR comparado byte a byte: "ABC", "abc" y "abc " son distintos."""
    return mysql.VARCHAR(length, charset="ascii", collation="ascii_bin")


def utc_now() -> datetime:
    """Fecha actual en UTC sin tzinfo: DATETIME(6) no guarda zona horaria."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass
