"""Tests of the OVH collector (hosting-site). Every value is fictional: no
real server name, no real credential. Nothing here calls a network."""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from okf_atlas.ci.lib import frontmatter as reader
from okf_atlas.collect.ovh import api, collector
from okf_atlas.collect.ovh.collector import (ConfigError, collect_servers, load_neutral_names,
                                   repeats_host_name, server_key)

from .helpers import LATER, RUN_AT, TempAtlas, j

# Fictional credentials, joined so that no secret-shaped literal sits here.
APP = j("example-", "app")
PRIVATE = j("example-", "app-", "private")
CONSUMER = j("example-", "consumer")
CREDS = api.Credentials(APP, PRIVATE, CONSUMER)
ENV_OVH = dict(zip(api.ENV["ovh"], CREDS))
ENV_SYS = dict(zip(api.ENV["soyoustart"], (j("sys-", "app"), j("sys-", "private"),
                                           j("sys-", "consumer"))))
EVERY_CREDENTIAL = list(ENV_OVH.values()) + list(ENV_SYS.values())

SRV_A = "srv-alpha.example.net"
SRV_B = "srv-bravo.example.net"
SRV_C = "srv-charlie.example.net"
LABEL = "EXAMPLE-LABEL-2"
NOW = 1700000000
OVH = api.ENDPOINTS["ovh"]


def entity(provider="ovh", hosts=SRV_A, extra=""):
    return f"""\
---
type: hosting-site
title: Example build server
description: Dedicated server described by hand.
status: draft
lifecycle: active
# owner confirmed by the platform team
owner: example-platform-team
provider: {provider}
operator: example-ops-team  # set by hand
hosts:
  - {hosts}
access_path: Through the example bastion.
{extra}unconfirmed:
  - location
  - hosts
  - contract_ref
verified:
  - by: "process:migrate-example-inventory"
    at: 2026-11-12T00:00:00+01:00
sources:
  - id: hosting
    resource: "user:2026-11-12"
    title: Hosting stated by an admin
stale_after: 2027-05-11T00:00:00+01:00
---

# Layout

- One dedicated server; the example build runs on it.[^hosting]

# Open questions

- `contract_ref`: not given.[^hosting]

[^hosting]: Hosting stated by an admin.
"""


def data(ovh=None, soyoustart=None):
    """What `api.fetch` returns. A list of (name, datacentre) is a provider
    that was read, None one without credentials, a string one in error."""
    out = {}
    for provider, value in (("ovh", ovh), ("soyoustart", soyoustart)):
        state = {"servers": None, "skipped": False, "error": None}
        if value is None:
            state["skipped"] = True
        elif isinstance(value, str):
            state["error"] = value
        else:
            state["servers"] = [{"service_name": n, "datacenter": d} for n, d in value]
        out[provider] = state
    return {"providers": out, "requests": 0}


class FakeApi:
    """Stands for the transport: answers from a table, records every call."""

    def __init__(self, servers=None, status=None, fail=None):
        self.servers = servers if servers is not None else {SRV_A: "gra2"}
        self.status = status or {}      # path suffix -> HTTP status
        self.fail = fail                # path suffix that raises OSError
        self.calls = []                 # (url, headers)

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers)))
        path = url.split("/1.0", 1)[1]
        if self.fail and path.startswith(self.fail):
            raise OSError(f"cannot connect to {url}")
        for prefix, status in self.status.items():
            if path.startswith(prefix):
                return status, b'{"message": "refused for ' + CONSUMER.encode() + b'"}'
        if path == "/auth/time":
            return 200, str(NOW).encode()
        if path == "/dedicated/server":
            return 200, json.dumps(sorted(self.servers)).encode()
        name = path.rsplit("/", 1)[1]
        return 200, json.dumps({
            "name": name, "datacenter": self.servers[name], "ip": "192.0.2.10",
            "reverse": "reverse.example.net", "rack": "R01", "os": "example-os",
            "serverId": 12345, "state": "ok", "commercialRange": "example"}).encode()

    def paths(self):
        return [u.split("/1.0", 1)[1] for u, _ in self.calls]


def client(fake, provider="ovh"):
    return api.Client(provider, CREDS, transport=fake, clock=lambda: NOW - 5)


class SignatureTests(unittest.TestCase):
    def test_signature_of_a_known_request(self):
        # SHA-1 of "example-app-private+example-consumer+GET+
        # https://eu.api.ovh.com/1.0/dedicated/server++1700000000", computed apart.
        self.assertEqual(
            api.sign(PRIVATE, CONSUMER, "GET", OVH + "/dedicated/server", "", NOW),
            "$1$f0ffa9726fe9e7d28b7a8ea749ca74ab9cc9ff84")

    def test_request_is_signed_with_the_clock_of_the_api(self):
        fake = FakeApi()
        client(fake).get(api.LIST)
        (time_url, time_headers), (url, headers) = fake.calls
        self.assertEqual(time_url, OVH + "/auth/time")
        self.assertFalse([h for h in time_headers if h.lower().startswith("x-ovh")])
        self.assertEqual(url, OVH + "/dedicated/server")
        self.assertEqual(headers["X-Ovh-Application"], APP)
        self.assertEqual(headers["X-Ovh-Consumer"], CONSUMER)
        self.assertEqual(headers["X-Ovh-Timestamp"], str(NOW))   # local clock is 5 s late
        self.assertEqual(headers["X-Ovh-Signature"],
                         api.sign(PRIVATE, CONSUMER, "GET", url, "", NOW))
        self.assertNotIn(PRIVATE, json.dumps(headers))

    def test_soyoustart_uses_its_own_endpoint(self):
        fake = FakeApi()
        client(fake, "soyoustart").get(api.LIST)
        self.assertTrue(all(u.startswith("https://eu.api.soyoustart.com/1.0/")
                            for u, _ in fake.calls))


class AllowListTests(unittest.TestCase):
    def test_other_paths_are_refused_before_any_request(self):
        fake = FakeApi()
        c = client(fake)
        for path in ("/me", "/dedicated/server/{serviceName}/ips", "/dedicated/server/",
                     "/auth/credential", "/ip", "dedicated/server"):
            with self.assertRaises(api.OvhError):
                c.get(path)
        self.assertEqual(fake.calls, [])
        self.assertEqual(c.requests, 0)

    def test_a_server_name_cannot_change_the_path(self):
        fake = FakeApi()
        c = client(fake)
        for name in ("a/b", "../me", "a?b=c", "a b", "", None, "a%2Fb", "a..b"):
            with self.assertRaises(api.OvhError) as cm:
                c.get(api.DETAIL, name)
            if name:
                self.assertNotIn(name, str(cm.exception))
        self.assertEqual(fake.calls, [])

    def test_only_get_exists(self):
        self.assertFalse([n for n in dir(api.Client)
                          if n.lower() in ("post", "put", "delete", "patch")])


class ResponseTests(unittest.TestCase):
    def test_only_the_name_and_the_datacentre_are_kept(self):
        fake = FakeApi({SRV_A: "gra2", SRV_B: "rbx5"})
        servers = api.list_servers(client(fake))
        self.assertEqual(servers, [{"service_name": SRV_A, "datacenter": "gra2"},
                                   {"service_name": SRV_B, "datacenter": "rbx5"}])
        self.assertEqual(fake.paths(), ["/auth/time", "/dedicated/server",
                                        "/dedicated/server/" + SRV_A,
                                        "/dedicated/server/" + SRV_B])

    def test_missing_datacentre_is_none(self):
        self.assertIsNone(api._keep_datacenter({"name": "x", "ip": "192.0.2.10"}))

    def test_unexpected_answers_are_refused(self):
        for raw in ({"a": 1}, [1], ["a/b"], [SRV_A, SRV_A], "x"):
            with self.assertRaises(api.OvhError):
                api._keep_names(raw)
        for raw in ([], {"datacenter": 3}, {"datacenter": "a\nb"}):
            with self.assertRaises(api.OvhError):
                api._keep_datacenter(raw)


class HttpErrorTests(unittest.TestCase):
    def check(self, status, expect):
        fake = FakeApi(status={"/dedicated/server": status})
        c = client(fake)
        with self.assertRaises(api.OvhError) as cm:
            api.list_servers(c)
        message = str(cm.exception)
        self.assertIn(f"HTTP {status}", message)
        self.assertIn(expect, message)
        for value in CREDS:
            self.assertNotIn(value, message)
        # One call for the clock, one for the list: no second try.
        self.assertEqual(fake.paths(), ["/auth/time", "/dedicated/server"])

    def test_401(self):
        self.check(401, "token")

    def test_403(self):
        self.check(403, "token")

    def test_500(self):
        self.check(500, "API side")

    def test_503(self):
        self.check(503, "API side")

    def test_404(self):
        self.check(404, "failed")

    def test_error_on_one_server_does_not_name_it(self):
        fake = FakeApi(status={"/dedicated/server/": 500})
        with self.assertRaises(api.OvhError) as cm:
            api.list_servers(client(fake))
        self.assertNotIn(SRV_A, str(cm.exception))
        self.assertIn("{serviceName}", str(cm.exception))
        self.assertEqual(len(fake.calls), 3)

    def test_network_error_hides_the_url(self):
        fake = FakeApi(fail="/dedicated/server/")
        with self.assertRaises(api.OvhError) as cm:
            api.list_servers(client(fake))
        self.assertNotIn(SRV_A, str(cm.exception))
        self.assertIn("cannot be reached", str(cm.exception))

    def test_not_json(self):
        with self.assertRaises(api.OvhError):
            api.Client("ovh", CREDS, transport=lambda u, h, t: (200, b"<html>")).get(api.TIME)


class CredentialTests(unittest.TestCase):
    def test_absent_is_none(self):
        self.assertIsNone(api.credentials_from_env("ovh", {}))
        self.assertIsNone(api.credentials_from_env("soyoustart", ENV_OVH))

    def test_read_per_provider(self):
        self.assertEqual(api.credentials_from_env("ovh", ENV_OVH), CREDS)
        self.assertEqual(api.credentials_from_env("soyoustart", ENV_SYS).application_key,
                         ENV_SYS["SYS_APPLICATION_KEY"])

    def test_incomplete_names_the_variable_not_a_value(self):
        env = dict(ENV_OVH)
        del env["OVH_CONSUMER_KEY"]
        with self.assertRaises(api.OvhError) as cm:
            api.credentials_from_env("ovh", env)
        self.assertIn("OVH_CONSUMER_KEY", str(cm.exception))
        for value in CREDS:
            self.assertNotIn(value, str(cm.exception))

    def test_value_that_cannot_be_a_header(self):
        env = dict(ENV_OVH, OVH_CONSUMER_KEY="a\r\nX-Injected: 1")
        with self.assertRaises(api.OvhError) as cm:
            api.credentials_from_env("ovh", env)
        self.assertNotIn("Injected", str(cm.exception))

    def test_credentials_do_not_print(self):
        for text in (repr(CREDS), str(CREDS), f"{CREDS}", repr(client(FakeApi()))):
            for value in CREDS:
                self.assertNotIn(value, text)

    def test_no_configuration_file_is_read(self):
        source = Path(api.__file__).read_text(encoding="utf-8")
        for word in ("expanduser", "ovh.conf", "configparser", "read_text", "Path", " open("):
            self.assertNotIn(word, source)

    def test_fetch_skips_a_provider_without_credentials(self):
        fake = FakeApi()
        made = []

        def make(provider, creds):
            made.append(provider)
            return api.Client(provider, creds, transport=fake)

        out = api.fetch(api.PROVIDERS, environ=ENV_OVH, make=make)
        self.assertEqual(made, ["ovh"])
        self.assertEqual(out["providers"]["ovh"]["servers"],
                         [{"service_name": SRV_A, "datacenter": "gra2"}])
        self.assertTrue(out["providers"]["soyoustart"]["skipped"])
        self.assertIsNone(out["providers"]["soyoustart"]["servers"])
        self.assertEqual(out["requests"], 3)

    def test_fetch_keeps_the_error_of_a_provider_and_reads_the_other(self):
        def make(provider, creds):
            fake = FakeApi(status={"/dedicated/server": 403}) if provider == "ovh" else FakeApi()
            return api.Client(provider, creds, transport=fake)

        out = api.fetch(api.PROVIDERS, environ={**ENV_OVH, **ENV_SYS}, make=make)
        self.assertIn("HTTP 403", out["providers"]["ovh"]["error"])
        self.assertIsNone(out["providers"]["ovh"]["servers"])
        self.assertEqual(len(out["providers"]["soyoustart"]["servers"]), 1)


class NeutralNamesTests(unittest.TestCase):
    def write(self, content):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "neutral-names.json"
        p.write_text(json.dumps(content), encoding="utf-8")
        return p

    def test_shipped_table_is_valid_and_empty(self):
        self.assertEqual(load_neutral_names(), {})

    def test_key_is_a_hash_of_provider_and_name(self):
        key = server_key("ovh", SRV_A)
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        self.assertNotEqual(key, server_key("soyoustart", SRV_A))
        self.assertEqual(key, server_key("ovh", SRV_A + "\n"))
        self.assertNotIn("alpha", key)

    def test_loads_entries_and_ignores_comments(self):
        p = self.write({"$comment": "x", server_key("ovh", SRV_A): "hosting-site/example-build"})
        self.assertEqual(load_neutral_names(p),
                         {server_key("ovh", SRV_A): "hosting-site/example-build"})

    def test_a_server_name_as_key_is_refused_and_not_repeated(self):
        p = self.write({SRV_A: "hosting-site/example-build"})
        with self.assertRaises(ConfigError) as cm:
            load_neutral_names(p)
        self.assertNotIn(SRV_A, str(cm.exception))

    def test_bad_values_are_refused(self):
        key = server_key("ovh", SRV_A)
        for value in ("example-build", "tool/example", "hosting-site/Example", 3,
                      "hosting-site/srv-192.0.2.10"):
            with self.assertRaises(ConfigError, msg=str(value)):
                load_neutral_names(self.write({key: value}))
        with self.assertRaises(ConfigError):
            load_neutral_names(self.write({key: "hosting-site/a",
                                           server_key("ovh", SRV_B): "hosting-site/a"}))

    def test_neutral_name_must_not_repeat_the_server_name(self):
        self.assertTrue(repeats_host_name("hosting-site/srv-alpha", SRV_A))
        self.assertTrue(repeats_host_name("hosting-site/ovh-srv-alpha-example-net", SRV_A))
        self.assertFalse(repeats_host_name("hosting-site/example-build", SRV_A))


class CollectServersTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        self.atlas.write("hosting-site/example-build", entity())

    def collect(self, d, **kw):
        kw.setdefault("run_at", RUN_AT)
        kw.setdefault("neutral_names", {})
        return collect_servers(d, atlas_dir=self.atlas.root, **kw)

    def fm(self, entity_id):
        return reader.read_text(self.atlas.read(entity_id)).data

    def test_mapped_server_refreshes_the_existing_entity(self):
        names = {server_key("ovh", SRV_A): "hosting-site/example-build"}
        report, out, entry = self.collect(data(ovh=[(SRV_A, "gra2")]), neutral_names=names)
        self.assertFalse(report.has_errors())
        tr = report.t("hosting-site")
        self.assertEqual(tr.updated, ["hosting-site/example-build"])
        self.assertEqual((tr.created, tr.not_seen, tr.warnings), ([], [], []))
        fm = self.fm("hosting-site/example-build")
        self.assertEqual(fm["provider"], "ovh")
        self.assertEqual(reader.read_text(self.atlas.read("hosting-site/example-build"))
                         .data["location"], "gra2")
        self.assertIn(fm["hosts"], (SRV_A, [SRV_A]))
        self.assertEqual(fm["unconfirmed"], ["contract_ref"])
        self.assertEqual(fm["verified"][0]["by"], "process:collect-ovh")
        self.assertEqual(fm["verified"][1]["by"], "process:migrate-example-inventory")
        resources = [s["resource"] for s in fm["sources"]]
        self.assertEqual(resources, ["user:2026-11-12", "ovh:dedicated/server",
                                     "ovh:dedicated/server/{serviceName}"])
        self.assertEqual(fm["status"], "draft")     # contract_ref is still unconfirmed
        self.assertEqual(out.listed, {"ovh": 1})
        self.assertIn("OVH: 1 servers listed", entry)
        self.assertIn("Refreshed the OVH and SoYouStart dedicated servers",
                      self.atlas.read("log"))

    def test_hand_written_fields_and_body_are_preserved(self):
        before = self.atlas.read("hosting-site/example-build")
        self.collect(data(ovh=[(SRV_A, "gra2")]))   # matched by its key, no table entry needed
        after = self.atlas.read("hosting-site/example-build")
        self.assertEqual(after.split("\n---\n", 1)[1], before.split("\n---\n", 1)[1])
        for line in ("title: Example build server",
                     "description: Dedicated server described by hand.",
                     "# owner confirmed by the platform team",
                     "owner: example-platform-team",
                     "operator: example-ops-team  # set by hand",
                     "access_path: Through the example bastion.",
                     "  - id: hosting",
                     '    resource: "user:2026-11-12"',
                     "    title: Hosting stated by an admin"):
            self.assertIn(line + "\n", after)
        fm = self.fm("hosting-site/example-build")
        self.assertEqual(fm["title"], "Example build server")
        self.assertEqual(fm["lifecycle"], "active")

    def test_missing_datacentre_keeps_a_hand_written_location(self):
        self.atlas.write("hosting-site/example-build", entity(extra="location: Example city\n"))
        self.collect(data(ovh=[(SRV_A, None)]))
        fm = self.fm("hosting-site/example-build")
        self.assertEqual(fm["location"], "Example city")
        self.assertEqual([s["resource"] for s in fm["sources"]],
                         ["user:2026-11-12", "ovh:dedicated/server"])

    def test_unmapped_server_is_reported_and_not_created(self):
        before = self.atlas.files()
        report, out, entry = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]),
                                          dry_run=True)
        self.assertEqual(self.atlas.files(), before)
        key = server_key("ovh", SRV_B)
        self.assertEqual(out.unmapped, [(key, "ovh", SRV_B)])
        self.assertEqual(report.t("hosting-site").created, [])
        text = report.summary() + entry + collector.describe(out)
        self.assertIn(key[:12], report.summary())
        self.assertIn(key, collector.describe(out))
        self.assertNotIn(SRV_B, text)
        self.assertNotIn("bravo", text)
        self.assertIn("1 servers without a neutral name, not created", entry)
        self.assertIn(SRV_B, collector.describe(out, show_names=True))

    def test_unmapped_server_writes_no_file(self):
        self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]))
        self.assertEqual(sorted(f for f in self.atlas.files() if f != "log.md"),
                         ["hosting-site/example-build.md"])
        self.assertNotIn(SRV_B, self.atlas.read("log"))

    def test_creation_from_the_table(self):
        names = {server_key("soyoustart", SRV_C): "hosting-site/example-backup"}
        report, out, _ = self.collect(data(ovh=[(SRV_A, "gra2")], soyoustart=[(SRV_C, "sbg3")]),
                                      neutral_names=names)
        self.assertFalse(report.has_errors())
        self.assertEqual(report.t("hosting-site").created, ["hosting-site/example-backup"])
        fm = self.fm("hosting-site/example-backup")
        self.assertEqual(fm["type"], "hosting-site")
        self.assertEqual(fm["provider"], "soyoustart")
        self.assertEqual(fm["hosts"], SRV_C)
        self.assertEqual(fm["location"], "sbg3")
        self.assertEqual(fm["owner"], "example-platform-team")
        self.assertEqual(fm["operator"], "unknown")
        self.assertEqual(fm["lifecycle"], "active")
        self.assertEqual(fm["status"], "draft")
        self.assertEqual(fm["unconfirmed"], ["operator"])
        self.assertEqual(fm["title"], "SoYouStart dedicated server example-backup")
        self.assertEqual(fm["verified"], [{"by": "process:collect-ovh",
                                           "at": fm["verified"][0]["at"]}])
        self.assertTrue(all(s["resource"].startswith("ovh:") for s in fm["sources"]
                            if s.get("id") != "owner"))
        self.assertIn("# Open questions", self.atlas.read("hosting-site/example-backup"))

    def test_slug_is_never_derived_from_the_host_name(self):
        # Without a table entry no ID exists at all, whatever the server is called.
        report, out, _ = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]))
        self.assertEqual(report.t("hosting-site").created, [])
        for f in self.atlas.files():
            self.assertNotIn("bravo", f)
        # A table entry that repeats the server name is refused.
        names = {server_key("ovh", SRV_B): "hosting-site/srv-bravo"}
        report, out, _ = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]),
                                      neutral_names=names, run_at=LATER)
        tr = report.t("hosting-site")
        self.assertEqual(tr.created, [])
        self.assertEqual(len(tr.skipped), 1)
        self.assertIn("repeats the name of the server", tr.skipped[0][1])
        self.assertNotIn("bravo", tr.skipped[0][0])
        self.assertTrue(report.has_errors())
        self.assertFalse(self.atlas.exists("hosting-site/srv-bravo"))

    def test_server_no_longer_listed_is_not_seen_and_not_modified(self):
        self.atlas.write("hosting-site/example-old", entity(hosts=SRV_B))
        before = self.atlas.read("hosting-site/example-old")
        report, _, entry = self.collect(data(ovh=[(SRV_A, "gra2")]))
        self.assertEqual(report.t("hosting-site").not_seen, ["hosting-site/example-old"])
        self.assertEqual(self.atlas.read("hosting-site/example-old"), before)
        self.assertIn("1 not found in the source", entry)

    def test_dry_run_writes_nothing(self):
        names = {server_key("ovh", SRV_B): "hosting-site/example-backup"}
        before = self.atlas.files()
        report, _, entry = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]),
                                        neutral_names=names, dry_run=True)
        self.assertEqual(self.atlas.files(), before)
        tr = report.t("hosting-site")
        self.assertEqual((tr.created, tr.updated),
                         (["hosting-site/example-backup"], ["hosting-site/example-build"]))
        self.assertIn("* **Collection**", entry)

    def test_second_run_with_the_same_instant_gives_no_diff(self):
        self.collect(data(ovh=[(SRV_A, "gra2")]), write_log=False)
        first = self.atlas.files()
        report, _, _ = self.collect(data(ovh=[(SRV_A, "gra2")]), write_log=False)
        self.assertEqual(self.atlas.files(), first)
        self.assertEqual(report.t("hosting-site").unchanged, ["hosting-site/example-build"])

    def test_entity_whose_hosts_is_a_label_is_kept_and_reported(self):
        self.atlas.write("hosting-site/example-git", entity(hosts=LABEL))
        before = self.atlas.read("hosting-site/example-git")
        names = {server_key("ovh", SRV_B): "hosting-site/example-git"}
        report, out, entry = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]),
                                          neutral_names=names)
        self.assertEqual(self.atlas.read("hosting-site/example-git"), before)
        tr = report.t("hosting-site")
        self.assertEqual(tr.created, [])
        self.assertEqual(tr.not_seen, [])           # the table says where it is
        self.assertEqual(tr.collisions, [])
        self.assertFalse(report.has_errors())
        self.assertEqual([h[0] for h in out.held], ["hosting-site/example-git"])
        warning = [w for w in tr.warnings if w.startswith("hosting-site/example-git")][0]
        self.assertIn("its hosts is not the service name of the server; not written", warning)
        self.assertNotIn(SRV_B, report.summary() + entry + collector.describe(out))
        self.assertIn("1 servers mapped to an entity whose hosts differs, not written", entry)
        self.assertIn(SRV_B, collector.describe(out, show_names=True))

    def test_label_entity_is_refreshed_once_an_admin_wrote_the_service_name(self):
        self.atlas.write("hosting-site/example-git", entity(hosts=SRV_B))
        names = {server_key("ovh", SRV_B): "hosting-site/example-git"}
        report, out, _ = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]),
                                      neutral_names=names)
        self.assertEqual(out.held, [])
        self.assertEqual(self.fm("hosting-site/example-git")["location"], "rbx5")

    def test_mapped_entity_of_another_provider_is_not_written(self):
        self.atlas.write("hosting-site/example-lab", entity(provider="lab", hosts=LABEL))
        before = self.atlas.read("hosting-site/example-lab")
        names = {server_key("ovh", SRV_B): "hosting-site/example-lab"}
        report, out, _ = self.collect(data(ovh=[(SRV_A, "gra2"), (SRV_B, "rbx5")]),
                                      neutral_names=names)
        self.assertEqual(self.atlas.read("hosting-site/example-lab"), before)
        self.assertIn("its provider is not ovh", out.held[0][4])

    def test_entities_of_a_provider_not_read_are_left_alone(self):
        self.atlas.write("hosting-site/example-sys", entity(provider="soyoustart", hosts=SRV_C))
        self.atlas.write("hosting-site/example-lab", entity(provider="lab", hosts=LABEL))
        self.atlas.write("hosting-site/example-site",
                         entity(provider="on-prem").replace("hosts:\n  - " + SRV_A + "\n", ""))
        before = self.atlas.files()
        report, out, entry = self.collect(data(ovh=[(SRV_A, "gra2")], soyoustart=None))
        self.assertEqual(report.t("hosting-site").not_seen, [])
        after = self.atlas.files()
        self.assertEqual(report.t("hosting-site").unkeyed, [])
        for f in ("hosting-site/example-sys.md", "hosting-site/example-lab.md"):
            self.assertEqual(after[f], before[f])
        self.assertEqual(out.skipped, ["soyoustart"])
        self.assertIn("SoYouStart: not read (no credentials)", entry)

    def test_provider_in_error_is_reported_and_its_entities_kept(self):
        self.atlas.write("hosting-site/example-sys", entity(provider="soyoustart", hosts=SRV_C))
        report, out, entry = self.collect(data(ovh=[(SRV_A, "gra2")],
                                               soyoustart="GET /dedicated/server refused"))
        self.assertEqual(report.t("hosting-site").not_seen, [])
        self.assertEqual(out.errors, [("soyoustart", "GET /dedicated/server refused")])
        self.assertIn("SoYouStart: not read (error)", entry)

    def test_same_name_at_two_providers_is_two_servers(self):
        names = {server_key("soyoustart", SRV_A): "hosting-site/example-twin"}
        report, _, _ = self.collect(data(ovh=[(SRV_A, "gra2")], soyoustart=[(SRV_A, "sbg3")]),
                                    neutral_names=names)
        self.assertEqual(report.t("hosting-site").created, ["hosting-site/example-twin"])
        self.assertEqual(self.fm("hosting-site/example-build")["provider"], "ovh")

    def test_nothing_read_is_an_error(self):
        with self.assertRaises(api.OvhError):
            self.collect(data())


class MainTests(unittest.TestCase):
    def setUp(self):
        self.atlas = TempAtlas()
        self.addCleanup(self.atlas.cleanup)
        (self.atlas.root / "index.md").write_text("---\nokf_version: \"0.2\"\n---\n",
                                                  encoding="utf-8")
        self.atlas.write("hosting-site/example-build", entity())

    def run_main(self, argv, env, fake=None, names=None, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        fake = fake or FakeApi({SRV_A: "gra2", SRV_B: "rbx5"})
        env = {**env, "OKF_ATLAS_ROOT": os.environ["OKF_ATLAS_ROOT"]}   # the test atlas
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(api, "_transport", fake), \
                mock.patch.object(collector, "load_neutral_names", return_value=names or {}), \
                mock.patch("sys.stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = collector.main(argv)
        return code, out.getvalue(), err.getvalue(), fake

    def args(self, *more):
        return ["--atlas", str(self.atlas.root), "--run-at", "2026-11-13T10:00:00+00:00", *more]

    def test_credentials_never_appear_anywhere(self):
        names = {server_key("ovh", SRV_B): "hosting-site/example-backup"}
        code, out, err, fake = self.run_main(self.args("--show-names"),
                                             {**ENV_OVH, **ENV_SYS}, names=names)
        self.assertEqual(code, 0, err)
        self.assertTrue(fake.calls)
        written = "".join(self.atlas.files().values())
        for value in EVERY_CREDENTIAL:
            for text in (out, err, written):
                self.assertNotIn(value, text)
        for text in (out, err, written):
            self.assertNotIn("$1$", text)           # a signature
            self.assertNotIn("192.0.2.10", text)    # dropped from the answers
            self.assertNotIn("reverse.example.net", text)
            self.assertNotIn("example-os", text)
        self.assertTrue(self.atlas.exists("hosting-site/example-backup"))

    def test_credentials_absent_from_error_output(self):
        fake = FakeApi(status={"/dedicated/server": 403})
        code, out, err, fake = self.run_main(self.args(), ENV_OVH, fake=fake)
        self.assertEqual(code, 2)
        self.assertIn("HTTP 403", err)
        self.assertIn("nothing written", err)
        for value in EVERY_CREDENTIAL:
            self.assertNotIn(value, out + err)
        self.assertEqual(fake.paths(), ["/auth/time", "/dedicated/server"])   # no retry
        self.assertNotIn("Collection", self.atlas.read("log"))

    def test_one_provider_without_credentials_is_skipped(self):
        code, out, err, fake = self.run_main(self.args("--dry-run"), ENV_OVH)
        self.assertEqual(code, 0, err)
        self.assertIn("soyoustart: skipped, no credentials in the environment "
                      "(SYS_APPLICATION_KEY, SYS_APPLICATION_SECRET, SYS_CONSUMER_KEY)", out)
        self.assertTrue(all(u.startswith(OVH) for u, _ in fake.calls))
        self.assertIn("dry run", out)

    def test_no_credentials_at_all(self):
        before = self.atlas.files()
        code, out, err, fake = self.run_main(self.args(), {})
        self.assertEqual(code, 2)
        self.assertEqual(fake.calls, [])
        self.assertIn("no provider could be read; nothing written", err)
        self.assertIn("OVH_APPLICATION_KEY", err)
        self.assertEqual(self.atlas.files(), before)

    def test_provider_option_restricts_the_calls(self):
        code, out, err, fake = self.run_main(self.args("--dry-run", "--provider", "soyoustart"),
                                             {**ENV_OVH, **ENV_SYS})
        self.assertEqual(code, 0, err)
        self.assertTrue(all(u.startswith(api.ENDPOINTS["soyoustart"]) for u, _ in fake.calls))
        self.assertNotIn("hosting-site/example-build", out)     # an ovh entity: out of scope

    def test_provider_in_error_gives_a_non_zero_code_but_the_other_is_written(self):
        fake = FakeApi({SRV_A: "gra2"})
        real = fake.__call__

        def transport(url, headers, timeout):
            if url.startswith(api.ENDPOINTS["soyoustart"]) and url.endswith("/dedicated/server"):
                fake.calls.append((url, dict(headers)))
                return 503, b""
            return real(url, headers, timeout)

        code, out, err, _ = self.run_main(self.args(), {**ENV_OVH, **ENV_SYS}, fake=transport)
        self.assertEqual(code, 1)
        self.assertIn("soyoustart: not read: GET /dedicated/server failed (HTTP 503)", out)
        self.assertIn("gra2", self.atlas.read("hosting-site/example-build"))

    def test_dry_run_writes_nothing(self):
        before = self.atlas.files()
        code, out, err, _ = self.run_main(self.args("--dry-run"), ENV_OVH)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.atlas.files(), before)
        self.assertIn("log entry (not written, dry run)", out)

    def test_key_prints_the_key_and_nothing_else(self):
        code, out, err, fake = self.run_main(["--key", "ovh"], {}, stdin=SRV_A + "\n")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, server_key("ovh", SRV_A) + "\n")
        self.assertEqual(fake.calls, [])

    def test_key_without_a_name(self):
        code, out, err, _ = self.run_main(["--key", "ovh"], {}, stdin="")
        self.assertEqual((code, out), (2, ""))

    def test_not_a_bundle(self):
        (self.atlas.root / "index.md").unlink()
        code, out, err, fake = self.run_main(self.args(), ENV_OVH)
        self.assertEqual(code, 2)
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
