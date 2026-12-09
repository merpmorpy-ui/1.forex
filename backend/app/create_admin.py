from getpass import getpass

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database import get_engine
from app.security import hash_password


def main() -> None:
    print("Create the first FOREX-AI administrator account.")
    username = input("Username: ").strip()
    if len(username) < 3 or len(username) > 80:
        raise SystemExit("Username must be between 3 and 80 characters.")

    password = getpass("Password (at least 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters.")
    if password != confirmation:
        raise SystemExit("The passwords did not match.")

    try:
        with get_engine().begin() as connection:
            existing_admin = connection.execute(
                text("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1")
            ).first()
            if existing_admin:
                raise SystemExit("An administrator already exists. Ask an admin to create additional accounts.")
            connection.execute(
                text(
                    """INSERT INTO users (username, password_hash, role)
                       VALUES (:username, :password_hash, 'admin')"""
                ),
                {"username": username, "password_hash": hash_password(password)},
            )
    except IntegrityError as exc:
        raise SystemExit("That username already exists.") from exc
    print(f"Administrator account '{username}' created.")


if __name__ == "__main__":
    main()
