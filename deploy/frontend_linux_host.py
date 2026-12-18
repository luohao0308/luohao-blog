"""Frontend-specific Docker and Caddy adapter for a registered Linux host."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
from threading import local
import time
from urllib.parse import urlencode

from frontend_caddy_route import CaddyFrontendRoutes, SERVERS
from frontend_replacement import Baseline, Candidate


_ID = re.compile(r"[0-9a-f]{64}")
_IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
_OPERATION = re.compile(r"[0-9a-f]{32}")
_DIAL = re.compile(r"[a-z0-9][a-z0-9-]{0,62}:3000")
_HOST = re.compile(r"[A-Za-z0-9.-]{1,253}")
_LABEL = "org.luohao.blog.replacement-operation"
_SMOKE_HEADER = "X-Blog-Frontend-Upstream"
_MAX_RESPONSE = 2 * 1024 * 1024
_PUBLIC_ENV = {
    "PATH", "NODE_VERSION", "YARN_VERSION", "NODE_ENV", "HOST", "PORT", "NITRO_HOST",
    "NITRO_PORT", "NUXT_BACKEND_BASE", "NUXT_PUBLIC_SITE_URL", "NUXT_PUBLIC_ICP_NUMBER",
    "NUXT_PUBLIC_CHAT_MASCOT_SRC", "NUXT_PUBLIC_ANALYTICS_ENABLED",
}
_CONTAINER_FIELDS = (
    "User", "Env", "Cmd", "Healthcheck", "WorkingDir", "Entrypoint", "ExposedPorts",
    "StopSignal", "Shell", "StopTimeout", "AttachStdout", "AttachStderr",
)
_EMPTY_HOST_FIELDS = (
    "BlkioDeviceReadBps", "BlkioDeviceReadIOps", "BlkioDeviceWriteBps",
    "BlkioDeviceWriteIOps", "BlkioWeightDevice", "Devices", "DnsOptions", "DnsSearch",
)
_HOST_FIELDS = (
    "LogConfig", "RestartPolicy", "SecurityOpt", "ReadonlyRootfs", "CapDrop", "Init",
    "OomKillDisable", *_EMPTY_HOST_FIELDS,
)


@dataclass(frozen=True)
class HostProfile:
    environment: str
    host_id: str
    original_id: str
    image_id: str
    configuration_sha256: str
    network_id: str
    caddy_id: str
    caddy_admin_socket: Path
    smoke_socket: Path
    unrelated_ids: tuple[str, ...]
    route_paths: tuple[tuple[str | int, ...], ...]
    route_configuration_sha256: str
    original_dial: str = "frontend:3000"
    expected_routes: int = 2
    registry_digest: str | None = None
    smoke_host: str = "localhost"


def _digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _path_info(path: Path, *, directory=False, docker=False):
    owner = os.geteuid()
    if not path.is_absolute() or ".." in path.parts:
        raise PermissionError("host path must be absolute")
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, owner) or (
            info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
        ):
            raise PermissionError("host path has an untrusted parent")
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISSOCK
    restricted = 0o077 if directory else (0o002 if docker else 0o022)
    if not check(info.st_mode) or info.st_uid != owner or info.st_mode & restricted:
        raise PermissionError("host path is outside the registered owner boundary")


class _UnixHTTP(HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._path))


def _request(endpoint, method, path, *, body=None, headers=None, timeout=10, docker=False, receipt_header="ETag"):
    _path_info(endpoint, docker=docker)
    with closing(_UnixHTTP(endpoint, timeout)) as connection:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read(_MAX_RESPONSE + 1)
        if len(payload) > _MAX_RESPONSE:
            raise RuntimeError("host response exceeded its size limit")
        return response.status, response.getheader(receipt_header), payload


def container_configuration_sha256(container: dict) -> str:
    """Hash runtime configuration while allowing operation-specific Docker names and labels."""
    config = {key: value for key, value in container["Config"].items()
              if key not in {"Hostname", "Image", "Labels"}}
    config["Labels"] = {key: value for key, value in (container["Config"].get("Labels") or {}).items()
                        if key != _LABEL and not key.startswith("com.docker.compose.")}
    host = {key: value for key, value in container["HostConfig"].items() if key != "NetworkMode"}
    # Docker collapses an explicit false into its unset OOM-killer default.
    if host.get("OomKillDisable") is None or host["OomKillDisable"] is False:
        host.pop("OomKillDisable", None)
    return _digest({"config": config, "host": host})


def route_configuration_sha256(servers, paths) -> str:
    """Hash Caddy's server projection, excluding only the registered upstream dials."""
    normalized = json.loads(json.dumps(servers))
    for route in paths:
        upstream = normalized
        for member in route:
            upstream = upstream[member]
        if not isinstance(upstream.get("dial"), str):
            raise ValueError("registered Caddy route has no upstream dial")
        upstream["dial"] = ""
    return _digest(normalized)


def _private_file(path: Path) -> int:
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        os.close(descriptor)
        raise PermissionError("replacement state must be private and unlinked")
    return descriptor


class LinuxFrontendHost:
    def __init__(self, profile: HostProfile, *, state_dir: Path, docker_socket=Path("/run/docker.sock")):
        ids = (profile.original_id, profile.network_id, profile.caddy_id, *profile.unrelated_ids)
        if (not all(_ID.fullmatch(value) for value in ids)
                or not _IMAGE.fullmatch(profile.image_id)
                or not _ID.fullmatch(profile.configuration_sha256)
                or not _ID.fullmatch(profile.route_configuration_sha256)
                or not profile.environment or not profile.host_id
                or not _HOST.fullmatch(profile.smoke_host)
                or not _DIAL.fullmatch(profile.original_dial)
                or profile.original_id in profile.unrelated_ids
                or profile.caddy_id not in profile.unrelated_ids
                or len(set(profile.unrelated_ids)) != len(profile.unrelated_ids)
                or len(set(profile.route_paths)) != profile.expected_routes
                or len(profile.route_paths) != profile.expected_routes
                or (profile.environment == "production" and profile.registry_digest is None)
                or (profile.registry_digest is not None and not re.fullmatch(
                    r"[a-z0-9./:_-]+@sha256:[0-9a-f]{64}", profile.registry_digest,
                ))):
            raise ValueError("invalid registered frontend host profile")
        self.profile = profile
        self.docker_socket = Path(docker_socket)
        self.state_dir = Path(state_dir)
        _path_info(self.state_dir, directory=True)
        self._journal = self.state_dir / "host-mutations.sqlite3"
        os.close(_private_file(self._journal))
        self._local = local()
        self._routes = CaddyFrontendRoutes(self._caddy_request, profile.original_dial, profile.expected_routes)
        self._route_id = f"caddy:{profile.caddy_id}:{profile.route_configuration_sha256}"
        self._scope = _digest([profile.host_id, profile.environment])
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS mutations (scope TEXT NOT NULL, operation_id TEXT NOT NULL, "
                "action TEXT NOT NULL, completed INTEGER NOT NULL, PRIMARY KEY (scope, operation_id, action))"
            )

    def _connect(self):
        return sqlite3.connect(self._journal, timeout=5)

    @contextmanager
    def operation(self):
        if getattr(self._local, "locked", False):
            raise RuntimeError("nested deployment host operation")
        descriptor = _private_file(self.state_dir / "replacement.lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._local.locked = True
            self._daemon()
            yield
        finally:
            self._local.locked = False
            os.close(descriptor)

    def _daemon(self):
        status, _, raw = _request(self.docker_socket, "GET", "/v1.43/info", docker=True)
        if status != 200 or json.loads(raw).get("ID") != self.profile.host_id:
            raise RuntimeError("Docker daemon does not match the registered host")

    def _engine(self, method, path, *, payload=None, expected=(200,)):
        self._daemon()
        data = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        status, _, raw = _request(
            self.docker_socket, method, f"/v1.43{path}", body=data, docker=True,
            headers={"Content-Type": "application/json"} if data is not None else None,
            timeout=45 if method == "POST" else 10,
        )
        if status not in expected:
            raise RuntimeError("Docker did not confirm the scoped request")
        return status, json.loads(raw) if raw and status != 404 else None

    def _inventory(self):
        query = urlencode({"all": "1", "filters": json.dumps({"network": [self.profile.network_id]})})
        _, rows = self._engine("GET", f"/containers/json?{query}")
        inventory = {row["Id"]: row for row in rows}
        registered = {self.profile.original_id, *self.profile.unrelated_ids}
        if len(inventory) != len(rows) or not registered.issubset(inventory):
            raise RuntimeError("registered unrelated container inventory is incomplete")
        with closing(self._connect()) as db:
            for container_id in sorted(inventory.keys() - registered):
                row = inventory[container_id]
                operation_id = (row.get("Labels") or {}).get(_LABEL)
                if not isinstance(operation_id, str) or row["Names"] != [f"/{self._name(operation_id)}"]:
                    raise RuntimeError("an unregistered container joined the deployment network")
                if db.execute(
                    "SELECT 1 FROM mutations WHERE scope = ? AND operation_id = ? AND action = 'create'",
                    (self._scope, operation_id),
                ).fetchone() is None:
                    raise RuntimeError("frontend candidate has no recorded creation request")
        return inventory

    def unrelated_fingerprint(self):
        inventory = self._inventory()
        return _digest([
            [row["Id"], row["ImageID"], row["Created"], row["State"], row["Names"]]
            for container_id in sorted(self.profile.unrelated_ids) for row in (inventory[container_id],)
        ])

    def _caddy_request(self, method, path, body=None, headers=None):
        if path != SERVERS or method not in ("GET", "PATCH"):
            raise ValueError("unsupported Caddy request")
        row = self._inventory()[self.profile.caddy_id]
        if row["State"] != "running":
            raise RuntimeError("registered Caddy instance is not running")
        if method == "PATCH":
            self._check_routes(body)
        result = _request(Path(self.profile.caddy_admin_socket), method, path, body=body, headers=headers)
        if method == "GET" and result[0] == 200:
            self._check_routes(result[2])
        return result

    def _check_routes(self, payload):
        if route_configuration_sha256(json.loads(payload), self.profile.route_paths) != self.profile.route_configuration_sha256:
            raise RuntimeError("Caddy configuration differs from its registered scope")

    def _route(self, route_id):
        if route_id != self._route_id:
            raise ValueError("route identity does not match the host profile")
        return self._routes.inspect(self.profile.route_paths)

    def current_route(self, route_id):
        return self._route(route_id).dial

    def _inspect(self, identifier, *, allow_missing=False):
        if not (_ID.fullmatch(identifier) or re.fullmatch(r"blog-frontend-r-[0-9a-f]{32}", identifier)):
            raise ValueError("invalid frontend container identity")
        statuses = (200, 404) if allow_missing else (200,)
        _, container = self._engine("GET", f"/containers/{identifier}/json", expected=statuses)
        return container

    def _container(self, identifier, dial):
        result = self._inspect(identifier)
        self._check_container(result, dial)
        return result

    def _check_container(self, container, dial, *, creating_on=None):
        config, host = container["Config"], container["HostConfig"]
        networks = container["NetworkSettings"]["Networks"]
        if len(networks) != 1:
            raise RuntimeError("frontend must use exactly one registered network")
        endpoint = next(iter(networks.values()))
        alias = dial.removesuffix(":3000")
        network_bound = endpoint["NetworkID"] == self.profile.network_id
        if creating_on is not None and container["State"]["Status"] == "created":
            network_bound = network_bound or (
                endpoint["NetworkID"] == "" and tuple(networks) == (creating_on,) and host["NetworkMode"] == creating_on
            )
        if container["Image"] != self.profile.image_id:
            raise RuntimeError("Docker frontend image differs from the registered image")
        if not network_bound or alias not in {
            container["Name"].removeprefix("/"), *(endpoint.get("Aliases") or []),
        }:
            raise RuntimeError("Docker frontend network or alias differs from the registered scope")
        if (container.get("Mounts") or config.get("Volumes") or config.get("OpenStdin") or config.get("Tty")
                or host.get("Binds") or host.get("Mounts") or host.get("VolumesFrom")
                or host.get("Privileged") or host.get("CapAdd") or host.get("DeviceRequests")
                or host.get("PortBindings") or host.get("PublishAllPorts") or host.get("PidMode") or host.get("UsernsMode")
                or any(host.get(key) not in (None, []) for key in _EMPTY_HOST_FIELDS)
                or (host.get("OomKillDisable") is not None and host["OomKillDisable"] is not False)
                or host.get("NetworkMode") in ("host", "none") or endpoint.get("IPAMConfig")):
            raise RuntimeError("Docker frontend requests unsupported host privileges or resource mounts")
        if (config.get("Cmd") != ["node", ".output/server/index.mjs"]
                or config.get("Entrypoint") not in (["docker-entrypoint.sh"], ["/usr/local/bin/docker-entrypoint.sh"])
                or config.get("WorkingDir") != "/app"
                or any(item.partition("=")[0] not in _PUBLIC_ENV for item in (config.get("Env") or []))
                or not (config.get("Healthcheck") or {}).get("Test")):
            raise RuntimeError("Docker frontend startup config differs from its supported recipe")
        if container_configuration_sha256(container) != self.profile.configuration_sha256:
            raise RuntimeError("Docker frontend configuration digest differs from the registered value")
        if any(option != "no-new-privileges" for option in (host.get("SecurityOpt") or [])):
            raise RuntimeError("unsupported frontend Docker security override")

    def _image(self):
        _, record = self._engine("GET", f"/images/{self.profile.image_id}/json")
        if (record["Id"] != self.profile.image_id or (
            self.profile.registry_digest is not None and self.profile.registry_digest not in (record.get("RepoDigests") or [])
        )):
            raise RuntimeError("immutable image does not match the registry pin")

    def _baseline(self):
        profile = self.profile
        return Baseline(profile.environment, "frontend", profile.original_id, profile.image_id,
                        self._route_id, profile.original_dial, profile.configuration_sha256,
                        self.unrelated_fingerprint())

    def observe(self):
        profile = self.profile
        self._image()
        original = self._container(profile.original_id, profile.original_dial)
        if (original["Id"] != profile.original_id or not self._is_healthy(original)
                or self.current_route(self._route_id) != profile.original_dial):
            raise RuntimeError("registered original is not serving the pinned frontend route")
        return self._baseline()

    @staticmethod
    def _name(operation_id):
        if not _OPERATION.fullmatch(operation_id):
            raise ValueError("invalid replacement operation identity")
        return f"blog-frontend-r-{operation_id}"

    def _require_lock(self):
        if not getattr(self._local, "locked", False):
            raise RuntimeError("replacement mutation ledger requires the host lock")

    @contextmanager
    def _mutation(self, operation_id, action):
        self._require_lock()
        self._name(operation_id)
        key = (self._scope, operation_id, action)
        with closing(self._connect()) as db, db:
            if action == "restore":
                claimed = db.execute(
                    "INSERT INTO mutations VALUES (?, ?, ?, 0) "
                    "ON CONFLICT(scope, operation_id, action) DO UPDATE SET completed = 0 WHERE completed = 2",
                    key,
                )
                if claimed.rowcount != 1:
                    raise RuntimeError("a previous restore request may already have taken effect")
            else:
                db.execute("INSERT INTO mutations VALUES (?, ?, ?, 0)", key)
        yield
        with closing(self._connect()) as db, db:
            db.execute("UPDATE mutations SET completed = 1 WHERE scope = ? AND operation_id = ? AND action = ?", key)

    def settle(self, operation_id):
        self._require_lock()
        self._name(operation_id)
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT 1 FROM mutations WHERE scope = ? AND operation_id = ? AND completed = 0",
                (self._scope, operation_id),
            ).fetchone() is None

    def find_candidate(self, baseline, operation_id):
        if baseline != self._baseline() or not self.settle(operation_id):
            raise RuntimeError("candidate discovery is outside the verified operation scope")
        name = self._name(operation_id)
        container = self._inspect(name, allow_missing=True)
        if container is None:
            return None
        original = self._container(baseline.original_id, baseline.route_dial)
        network = next(iter(original["NetworkSettings"]["Networks"]))
        return self._candidate(container, name, operation_id, creating_on=network)

    def _candidate(self, container, name, operation_id, *, creating_on=None):
        dial = f"{name}:3000"
        self._check_container(container, dial, creating_on=creating_on)
        if (container["Name"] != f"/{name}" or container["Config"]["Hostname"] != name
                or (container["Config"].get("Labels") or {}).get(_LABEL) != operation_id):
            raise RuntimeError("frontend candidate does not belong to the operation")
        return Candidate(container["Id"], container["Image"], dial, container_configuration_sha256(container))

    def create_candidate(self, baseline, operation_id):
        self._require_lock()
        if self.observe() != baseline:
            raise RuntimeError("frontend baseline changed before candidate creation")
        name = self._name(operation_id)
        original = self._container(baseline.original_id, baseline.route_dial)
        network = next(iter(original["NetworkSettings"]["Networks"]))
        config = original["Config"]
        body = {key: config[key] for key in _CONTAINER_FIELDS if key in config}
        body.update(
            Image=baseline.image_id, Hostname=name, Labels={_LABEL: operation_id},
            HostConfig={
                **{key: original["HostConfig"][key] for key in _HOST_FIELDS if key in original["HostConfig"]},
                "NetworkMode": network,
            },
            NetworkingConfig={"EndpointsConfig": {network: {"Aliases": [name]}}},
        )
        self._image()
        with self._mutation(operation_id, "create"):
            _, created = self._engine("POST", f"/containers/create?name={name}", payload=body, expected=(201,))
        candidate = self._candidate(self._inspect(created["Id"]), name, operation_id, creating_on=network)
        with self._mutation(operation_id, "start"):
            self._engine("POST", f"/containers/{candidate.container_id}/start", expected=(204,))
        return candidate

    @staticmethod
    def _is_healthy(container):
        state = container["State"]
        return state["Running"] is True and state.get("Health", {}).get("Status") == "healthy"

    def _exact(self, candidate):
        if candidate.image_id != self.profile.image_id or candidate.configuration_sha256 != self.profile.configuration_sha256:
            raise RuntimeError("candidate differs from the registered frontend configuration")
        container = self._container(candidate.container_id, candidate.route_dial)
        if container["Id"] != candidate.container_id:
            raise RuntimeError("Docker returned an unexpected container")
        if candidate.container_id != self.profile.original_id:
            name = container["Config"]["Hostname"]
            operation_id = name.removeprefix("blog-frontend-r-")
            if self._name(operation_id) != name or self._candidate(container, name, operation_id) != candidate:
                raise RuntimeError("unregistered frontend candidate")
        elif candidate.route_dial != self.profile.original_dial:
            raise RuntimeError("original frontend cannot serve a different upstream")
        return container

    def healthy(self, candidate, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if self._is_healthy(self._exact(candidate)):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.5, remaining))

    def confirmed_stopped(self, route_id, candidate):
        route = self._route(route_id)
        state = self._exact(candidate)["State"]
        return (route.dial == candidate.route_dial and state["Status"] == "exited"
                and state["Running"] is False and state["Restarting"] is False
                and self._route(route_id) == route)

    def replace_route(self, route_id, expected_dial, destination, operation_id):
        self._require_lock()
        name = self._name(operation_id)
        orig = self.profile.original_dial
        if (expected_dial, destination.route_dial) == (orig, f"{name}:3000"):
            action = "switch"
        elif (expected_dial, destination.route_dial) == (f"{name}:3000", orig):
            action = "restore"
        else:
            raise ValueError("route transition is outside the registered operation")
        snapshot = self._route(route_id)
        if snapshot.dial != expected_dial:
            return False
        with self._mutation(operation_id, action):
            confirmed = self._routes.replace(snapshot, destination.route_dial, lambda: self._is_healthy(self._exact(destination)))
        if action == "restore" and confirmed is False:
            # A rejected conditional write had no effect. A future independently
            # approved restore may try again. Unknown or successful writes stay sealed.
            with closing(self._connect()) as db, db:
                db.execute(
                    "UPDATE mutations SET completed = 2 WHERE scope = ? AND operation_id = ? AND action = ?",
                    (self._scope, operation_id, action),
                )
        return confirmed

    def smoke(self, expected_dial, timeout):
        route = self._route(self._route_id)
        if route.dial != expected_dial:
            raise RuntimeError("frontend is no longer the expected route")
        status, receipt, _ = _request(
            Path(self.profile.smoke_socket), "GET", "/health",
            headers={"Host": self.profile.smoke_host}, timeout=timeout, receipt_header=_SMOKE_HEADER,
        )
        # Caddy's reverse_proxy upstream-address placeholder includes the
        # network prefix even when the registered dial omits it.
        if self._route(self._route_id) != route or receipt != f"tcp/{expected_dial}":
            raise RuntimeError("Caddy did not confirm successful frontend smoke")
        if status == 200:
            return True
        if status == 503:
            return False
        raise RuntimeError("Caddy did not confirm the frontend readiness status")
