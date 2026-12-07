"""Test settings: a separate database and Redis DB so tests never touch real data.

Create the test database once:
    sudo -u postgres psql -c "CREATE DATABASE oj_test OWNER oj;"
"""
import os

os.environ.setdefault("OJ_DATABASE_URL", "postgresql+psycopg://oj:oj@localhost/oj_test")
os.environ.setdefault("OJ_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("OJ_SANDBOX", "local")
