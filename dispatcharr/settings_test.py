"""
Django settings for running the backend test suite in isolation.

Always use this module instead of dispatcharr.settings when running tests:

    python manage.py test

`manage.py` selects this module automatically for the ``test`` command.
"""
from dispatcharr.settings import *  # noqa: F401,F403

TEST_RUNNER = "dispatcharr.test_runner.DispatcharrDiscoverRunner"

# Signals PluginManager not to spawn its leader-election background thread --
# unit tests construct bare PluginManager() instances liberally (bypassing
# the process singleton for isolation), and a real daemon thread per
# instantiation would leak across the suite for no test benefit.
TESTING = True

# Fast password hashing for tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Do NOT run Celery tasks inline during tests. post_save signals on M3UAccount and
# EPGSource call .delay(); eager mode runs them inside TestCase transactions and
# closes/poisons the DB connection for subsequent queries in the same test.
CELERY_TASK_ALWAYS_EAGER = False
CELERY_TASK_EAGER_PROPAGATES = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# Tests must never reconfigure or signal a live collector on the host.
LOG_FILE_DIR = None
