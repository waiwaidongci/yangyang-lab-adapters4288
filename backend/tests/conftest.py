import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
_DB_FD, _DB_PATH = tempfile.mkstemp(prefix='transfer-test-', suffix='.db')
os.close(_DB_FD)
os.unlink(_DB_PATH)
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_DB_PATH}')
os.environ.setdefault('JWT_SECRET', 'test-signing-key')
os.environ.setdefault('SEED_DEMO', 'false')

from fastapi.testclient import TestClient  # noqa: E402

from src.config.database import Base, Session, engine  # noqa: E402
from src.constants.workflow import Role  # noqa: E402
from src.main import app  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.utils.security import hash_password, token_for  # noqa: E402


@pytest.fixture(scope='session')
def client():
    Base.metadata.create_all(engine)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture()
def session():
    with Session() as db:
        yield db


@pytest.fixture()
def accounts(session):
    ids = {}
    for role in Role:
        account = Account(email=f'{role.value}@test.local', role=role,
                          password_hash=hash_password('pw-12345678'))
        session.add(account)
        session.flush()
        ids[role.value] = account.id
    session.commit()
    return ids


@pytest.fixture()
def tokens(accounts):
    return {role: token_for(account_id) for role, account_id in accounts.items()}


@pytest.fixture()
def auth(tokens):
    def _headers(role):
        return {'Authorization': f'Bearer {tokens[role]}'}
    return _headers
