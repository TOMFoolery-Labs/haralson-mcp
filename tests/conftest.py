import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Tools call _require_credentials() before touching the network; set fakes so
# tests exercise real logic rather than the missing-credentials guard.
os.environ.setdefault("ICLOUD_EMAIL", "test@icloud.com")
# Keep a developer's own .env files (the checkout's and ~/.haralson/.env) out
# of the suite: a HARALSON_READ_ONLY=1 there would unregister half the tools.
os.environ.setdefault("HARALSON_ENV_FILE", os.devnull)
os.environ.setdefault("ICLOUD_APP_PASSWORD", "abcd-efgh-ijkl-mnop")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def reset_addressbook_cache():
    import server
    server._addressbook_cache.update(books=None, expires=0.0)
    yield
    server._addressbook_cache.update(books=None, expires=0.0)
