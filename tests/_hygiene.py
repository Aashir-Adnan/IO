"""Test hygiene guards (imported by conftest; kept out of conftest so the
exception class has one identity whether imported as `conftest` or
`tests.conftest`)."""
import os
import re

import pytest


# ── test hygiene: never the user's containers, never the user's database ────
# The app may be running while the suite runs (often from several worktrees at
# once). A test that reaches `docker compose up/stop/restart`, `dev.sh` or
# systemctl would restart io-db-1 / stop io-searxng-1 under it, so the whole
# session refuses those commands. IO_DOCKER_TESTS=1 lifts the guard, for a
# deliberate run against a throwaway stack.

class ContainerGuardError(RuntimeError):
    pass


_CONTAINER_CMD = re.compile(
    r"(?:^|[\s/;&|('\"])(?:docker|docker-compose|podman|podman-compose)(?=$|[\s;&|)'\"])"
    r"|(?:^|[\s/;&|('\"])dev\.(?:sh|ps1)\b"
    r"|\bsystemctl\s+(?:--\S+\s+)*(?:start|stop|restart|kill|reload)\b")


def _guard_command(cmd) -> None:
    if isinstance(cmd, (str, bytes, os.PathLike)):
        line = os.fsdecode(cmd)
    else:
        line = " ".join(os.fsdecode(a) for a in cmd)
    if _CONTAINER_CMD.search(line):
        raise ContainerGuardError(
            f"the test suite may not manage containers: {line!r} "
            "(set IO_DOCKER_TESTS=1 for a deliberate run against a throwaway stack)")


def assert_test_database_url(url: str) -> None:
    """Refuse anything but a test database: the suite drops and rebuilds the
    schema, and the user's own `io` database must never be the target."""
    from sqlalchemy.engine import make_url

    name = (make_url(url).database or "").lower()
    if not re.fullmatch(r"(?:\w+_)?test(?:_\w+)?|\w+_test", name) or "prod" in name:
        raise pytest.UsageError(
            f"IO_TEST_DATABASE_URL names database {name!r}; the suite drops its "
            "schema, so it only runs against a test database (io_test, …_test_…).")
