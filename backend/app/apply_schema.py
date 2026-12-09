from pathlib import Path

from app.database import get_engine


def main() -> None:
    schema_path = Path(__file__).resolve().parent / "db" / "schema.sql"
    statements = []
    for part in schema_path.read_text(encoding="utf-8").split(";"):
        sql = "\n".join(line for line in part.splitlines() if not line.lstrip().startswith("--")).strip()
        if sql:
            statements.append(sql)

    with get_engine().begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
    print(f"Database schema applied from {schema_path.name}.")


if __name__ == "__main__":
    main()
