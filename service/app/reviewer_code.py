"""Prints the reviewer code: docker compose exec service python -m app.reviewer_code"""
from .settings import DATA_DIR
from .store import Store

if __name__ == "__main__":
    print(Store(DATA_DIR).code_path.read_text())
