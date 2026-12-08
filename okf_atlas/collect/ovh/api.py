"""Read-only access to the OVH and SoYouStart APIs (standard library only).

Every call is a GET on one of the paths of `_ALLOWED`; anything else is refused
before any request is sent. From each response only the fields the collector
needs are kept (`_keep_names`, `_keep_datacenter`): the service name of a
server and its datacentre. The IP address, the reverse, the rack, the operating
system, the contacts and everything else of a response are dropped here and
never reach the collector.

Credentials are read from environment variables only (`ENV`), never from a
configuration file, and are never printed, logged or put in an error message;
neither are a signature, a URL that names a server, or a response body.
A failed call is not retried.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import NamedTuple, Optional

TIMEOUT_S = 30
MAX_SERVERS = 500
MAX_BYTES = 2_000_000

ENDPOINTS = {
    "ovh": "https://eu.api.ovh.com/1.0",
    "soyoustart": "https://eu.api.soyoustart.com/1.0",
}
PROVIDERS = tuple(ENDPOINTS)
LABELS = {"ovh": "OVH", "soyoustart": "SoYouStart"}

# provider -> (application key, application secret, consumer key) variable names.
ENV = {
    "ovh": ("OVH_APPLICATION_KEY", "OVH_APPLICATION_SECRET", "OVH_CONSUMER_KEY"),
    "soyoustart": ("SYS_APPLICATION_KEY", "SYS_APPLICATION_SECRET", "SYS_CONSUMER_KEY"),
}

TIME = "/auth/time"                 # not signed; gives the clock of the API
LIST = "/dedicated/server"
DETAIL = "/dedicated/server/{serviceName}"
_ALLOWED = (TIME, LIST, DETAIL)

# A service name goes into a URL path: one segment, no separator, no escape.
_SERVICE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,253}$")
_DATACENTER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
# A credential goes into an HTTP header.
_HEADER_VALUE = re.compile(r"^[\x21-\x7e]+$")


class OvhError(RuntimeError):
    """The message never holds a credential, a signature, a server name or a
    response body."""


class Credentials(NamedTuple):
    application_key: str
    application_secret: str
    consumer_key: str

    def __repr__(self) -> str:      # never shown, even by accident
        return "Credentials(<hidden>)"

    __str__ = __repr__


def credentials_from_env(provider: str, environ=None) -> Optional[Credentials]:
    """The credentials of `provider` from the environment, or None when none of
    its three variables is set (the provider is then skipped). Some but not all
    of them set is an error; the message names the missing variables, never a
    value."""
    if provider not in ENV:
        raise OvhError("unknown provider")
    env = os.environ if environ is None else environ
    values = [(env.get(name) or "").strip() for name in ENV[provider]]
    if not any(values):
        return None
    missing = [name for name, v in zip(ENV[provider], values) if not v]
    if missing:
        raise OvhError("incomplete credentials: " + ", ".join(missing) + " not set")
    if not all(_HEADER_VALUE.match(v) for v in values):
        raise OvhError("a credential variable holds a character that cannot be sent")
    return Credentials(*values)


def sign(application_secret: str, consumer_key: str, method: str, url: str, body: str,
         timestamp) -> str:
    """The OVH request signature: `$1$` + SHA-1, in hexadecimal, of the secret,
    the consumer key, the method, the full URL, the body and the timestamp,
    joined by `+`."""
    raw = "+".join([application_secret, consumer_key, method, url, body, str(timestamp)])
    return "$1$" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the signed headers to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _transport(url: str, headers: dict, timeout: float):
    """One GET. Returns (HTTP status, body bytes); raises OSError when the host
    cannot be reached. No redirect, no retry."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        e.close()                   # the error body is not read
        return e.code, b""


class Client:
    """Read-only client of one provider. `requests` counts the calls sent."""

    def __init__(self, provider: str, credentials: Credentials, transport=None,
                 clock=time.time):
        if provider not in ENDPOINTS:
            raise OvhError("unknown provider")
        if not isinstance(credentials, Credentials):
            raise OvhError("credentials are missing")
        self.provider = provider
        self._credentials = credentials
        self._transport = transport or _transport
        self._clock = clock
        self._delta = None          # API clock minus local clock, in seconds
        self.requests = 0

    def __repr__(self) -> str:
        return f"Client({self.provider})"

    def get(self, path: str, service_name: str = None):
        """One GET of an allowed path; the decoded JSON. `path` is the path
        template: the server name is given apart, checked, and never repeated
        in an error."""
        if path not in _ALLOWED:
            raise OvhError("call not allowed by the collector: GET " + str(path)[:80])
        if path == DETAIL:
            if not isinstance(service_name, str) or not _SERVICE_NAME.match(service_name) \
                    or ".." in service_name:
                raise OvhError(f"GET {path}: a server name cannot be used in a request")
            url = ENDPOINTS[self.provider] + path.replace("{serviceName}", service_name)
        elif service_name is not None:
            raise OvhError(f"GET {path} takes no server name")
        else:
            url = ENDPOINTS[self.provider] + path
        headers = {"Accept": "application/json"}
        if path != TIME:
            if self._delta is None:
                now = self.get(TIME)
                if isinstance(now, bool) or not isinstance(now, int):
                    raise OvhError(f"GET {TIME}: unexpected answer")
                self._delta = now - int(self._clock())
            timestamp = str(int(self._clock()) + self._delta)
            c = self._credentials
            headers.update({
                "X-Ovh-Application": c.application_key,
                "X-Ovh-Consumer": c.consumer_key,
                "X-Ovh-Timestamp": timestamp,
                "X-Ovh-Signature": sign(c.application_secret, c.consumer_key, "GET", url, "",
                                        timestamp),
            })
        self.requests += 1
        try:
            status, body = self._transport(url, headers, TIMEOUT_S)
        except OSError:
            # The exception text can hold the URL: only its kind is kept.
            raise OvhError(f"GET {path}: the API cannot be reached (network, DNS or "
                           "timeout)") from None
        if status in (401, 403):
            raise OvhError(f"GET {path} refused (HTTP {status}): check that the token is valid, "
                           "not expired, and allows this call")
        if status >= 500:
            raise OvhError(f"GET {path} failed (HTTP {status}): error on the API side; "
                           "run again later")
        if status != 200:
            raise OvhError(f"GET {path} failed (HTTP {status})")
        if len(body) > MAX_BYTES:
            raise OvhError(f"GET {path}: the answer is too large")
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            raise OvhError(f"GET {path}: the API did not return JSON") from None


def _keep_names(raw) -> list:
    """Of the server list: the service names, checked."""
    if not isinstance(raw, list) or len(raw) > MAX_SERVERS:
        raise OvhError(f"GET {LIST}: unexpected answer")
    for name in raw:
        if not isinstance(name, str) or not _SERVICE_NAME.match(name) or ".." in name:
            raise OvhError(f"GET {LIST}: a server name has an unexpected form")
    if len(set(raw)) != len(raw):
        raise OvhError(f"GET {LIST}: a server is listed twice")
    return sorted(raw)


def _keep_datacenter(raw) -> Optional[str]:
    """Of the description of a server: its datacentre, or None. Nothing else
    of the answer is kept."""
    if not isinstance(raw, dict):
        raise OvhError(f"GET {DETAIL}: unexpected answer")
    value = raw.get("datacenter")
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _DATACENTER.match(value):
        raise OvhError(f"GET {DETAIL}: the datacentre has an unexpected form")
    return value


def list_servers(client: Client) -> list:
    """[{"service_name": str, "datacenter": str or None}], sorted by name."""
    servers = []
    for name in _keep_names(client.get(LIST)):
        servers.append({"service_name": name,
                        "datacenter": _keep_datacenter(client.get(DETAIL, name))})
    return servers


def fetch(providers, environ=None, make=Client) -> dict:
    """Read the dedicated servers of each provider.

    {"providers": {provider: {"servers": [...] or None,
                              "skipped": bool,      # no credentials in the environment
                              "error": str or None}},
     "requests": int}

    A provider without credentials is skipped; one that cannot be read keeps
    its error (all of its servers or none: a partial list would report the
    missing servers as gone). The others are still read."""
    out, requests = {}, 0
    for provider in providers:
        state = {"servers": None, "skipped": False, "error": None}
        out[provider] = state
        try:
            creds = credentials_from_env(provider, environ)
        except OvhError as e:
            state["error"] = str(e)
            continue
        if creds is None:
            state["skipped"] = True
            continue
        client = make(provider, creds)
        try:
            state["servers"] = list_servers(client)
        except OvhError as e:
            state["error"] = str(e)
        requests += client.requests
    return {"providers": out, "requests": requests}
