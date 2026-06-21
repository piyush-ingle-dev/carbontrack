import pytest
import os
import tempfile
from app import app as flask_app, init_db


@pytest.fixture(scope="session")
def app():
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    flask_app.config.update({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key-for-pytest",
        "WTF_CSRF_ENABLED": False,
        "SERVER_NAME": None,
    })

    import app as app_module
    original_db = app_module.DB_PATH
    app_module.DB_PATH = db_path

    with flask_app.app_context():
        init_db()

    yield flask_app

    app_module.DB_PATH = original_db
    os.close(db_fd)
    os.unlink(db_path)


@pytest.fixture(scope="session")
def client(app):
    return app.test_client()


@pytest.fixture(scope="session")
def registered_client(client):
    client.post("/register", data={
        "name": "Test User",
        "email": "testuser@carbontrack.com",
        "password": "securepass123",
        "confirm_password": "securepass123"
    }, follow_redirects=True)
    return client