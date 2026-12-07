"""Test settings: separate database, Redis DB and data folder, so tests never
touch real data. Create the test database once:

    sudo -u postgres psql -c "CREATE DATABASE oj_test OWNER oj;"
"""
import os
import tempfile

os.environ.setdefault("OJ_DATABASE_URL", "postgresql+psycopg://oj:oj@localhost/oj_test")
os.environ.setdefault("OJ_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("OJ_SANDBOX", "local")
os.environ.setdefault("OJ_SECRET_KEY", "test-secret-key-that-is-long-enough-for-hs256")
os.environ.setdefault("OJ_SUBMIT_COOLDOWN_S", "0")
os.environ.setdefault("OJ_DATA_DIR", tempfile.mkdtemp(prefix="oj-test-data-"))
