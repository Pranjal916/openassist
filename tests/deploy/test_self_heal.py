"""A service that exits comes back (`core/util/watchdog.py`): every long-running service has `restart: unless-stopped` and a healthcheck; no sidecar restarts the unhealthy (that needs the Docker socket, held to the broker alone)."""

from __future__ import annotations

from tests.deploy.test_rooms_service import _services

#: The one-shots that apply `deploy/uids.table` to the volumes and are done.
ONE_SHOTS = {"volume-init-room", "volume-init-rails"}


def test_every_long_running_service_restarts_unless_stopped_and_has_a_healthcheck():
    services = _services()
    assert ONE_SHOTS < set(services)
    for name, service in services.items():
        if name in ONE_SHOTS:
            assert str(service.get("restart")) == "no", name
            continue
        assert service.get("restart") == "unless-stopped", f"{name} would not come back when its watchdog exits"
        assert service.get("healthcheck", {}).get("test"), f"{name} has no healthcheck"


def test_each_watchdogged_service_is_a_service_container_the_watchdog_will_start_in():
    """`watchdog.start` runs only where `OPENASSIST_ROLE` and the container marker are set, which compose does for each of them."""
    from tests.deploy.test_rooms_service import _env

    services = _services()
    for name in ("console", "vault", "rooms"):
        env = _env(services[name])
        assert env.get("OPENASSIST_ROLE") and env.get("OPENASSIST_IN_CONTAINER") == "1", name
