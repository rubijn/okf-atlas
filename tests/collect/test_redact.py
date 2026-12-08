"""collect/lib/redact.py. Secret-shaped values are built at runtime from
fragments, so that no literal secret, path or e-mail sits in this file."""
import unittest
from datetime import date, datetime, timezone

from okf_atlas.collect.lib import redact as R
from tests.collect.helpers import j


class CheckStringTests(unittest.TestCase):
    def rule(self, value, names=()):
        return R.check_string(value, names)

    def test_clean_values(self):
        for v in ("main", "db-password", "fleet-db-credentials", "gl:example-group/x",
                  "https://gitlab.example.com/example-group/x", "CPUUtilization >= 80 for 3 periods",
                  "/aws/lambda/example-function", "git@gitlab.example.com:group/x.git",
                  "rbx8", "example-alerts-topic"):
            self.assertIsNone(self.rule(v), v)

    def test_tokens_from_scan_secrets(self):
        self.assertEqual(self.rule(j("AK", "IA", "ABCDEFGHIJKLMNOP")), "aws-access-key")
        self.assertEqual(self.rule(j("gl", "pat-", "abcdefghij0123456789xyz")), "gitlab-token")
        self.assertEqual(self.rule(j("pass", "word=", "s3cr3tValue99")), "secret-assignment")
        self.assertEqual(self.rule(j("-----", "BEGIN PRIVATE", " KEY-----")), "private-key")

    def test_vault(self):
        self.assertEqual(self.rule(j("https://", "vault", ".example.com/ui/", "vault/x")), "vault-link")
        self.assertEqual(self.rule(j("https://", "secrets.example.com/v1/", "secret/example/app/db")),
                         "vault-link")
        self.assertEqual(self.rule(j("vault", " kv get secret/example/app/db")), "vault-link")

    def test_vault_path_is_a_secret_name(self):
        """ADR 0005 amendment of 2026-11-14: a bare Vault path is the name of a secret."""
        for v in ("secret/example/app/db", "kv/example/app/api-token", "secret/data/example/app/db"):
            self.assertIsNone(self.rule(v), v)

    def test_emails_all_refused(self):
        self.assertEqual(self.rule(j("someone", "@", "example", ".com")), "email")
        self.assertEqual(self.rule(j("noreply", "@", "example", ".org")), "email")
        self.assertEqual(self.rule(j("root+aws", "@", "corp-example", ".io")), "personal-email")

    def test_env_values(self):
        self.assertEqual(self.rule("DB_HOST=db.internal"), "env-value")
        self.assertEqual(self.rule("export LOG_LEVEL=debug"), "env-value")
        self.assertIsNone(self.rule("DB_HOST"))

    def test_local_paths(self):
        self.assertEqual(self.rule(j("/Us", "ers/", "someone/src/x")), "local-path")
        self.assertEqual(self.rule(j("/ho", "me/", "ubuntu/app")), "local-path")
        self.assertEqual(self.rule(j("~", "/src/x")), "local-path")
        self.assertEqual(self.rule(j("/var", "/folders/ab/T/x")), "local-path")
        self.assertEqual(self.rule(j("C:", "\\", "work\\x")), "local-path")
        self.assertEqual(self.rule(j("fi", "le:", "///x")), "local-path")

    def test_scan_marker(self):
        self.assertEqual(self.rule(j("x # scan", ":allow local-path")), "scan-marker")

    def test_person_names(self):
        names = ["Jane Example", "jexample"]
        self.assertEqual(self.rule("maintained by jane example", names), "person-name")
        self.assertEqual(self.rule("jexample-tools", names), "person-name")
        self.assertIsNone(self.rule("jexampletools", names))
        self.assertIsNone(self.rule("anything", ["ab"]))  # too short to match safely


class RedactTests(unittest.TestCase):
    def test_error_names_field_never_value(self):
        secret = j("gl", "pat-", "abcdefghij0123456789xyz")
        with self.assertRaises(R.RedactionError) as cm:
            R.redact("deployment", {"secret_refs": ["ok-name", secret]})
        msg = str(cm.exception)
        self.assertIn("deployment.secret_refs[1]", msg)
        self.assertIn("gitlab-token", msg)
        self.assertNotIn(secret[:8], msg)
        self.assertEqual(cm.exception.field, "secret_refs[1]")

    def test_secret_names_pass(self):
        out = R.redact("deployment", {"secret_refs": ["fleet-db-password", "api-token-name"]})
        self.assertEqual(out["secret_refs"], ["fleet-db-password", "api-token-name"])

    def test_vault_path_in_secret_refs(self):
        out = R.redact("deployment", {"secret_refs": ["secret/example/app/db", "fleet-db-password"]})
        self.assertEqual(out["secret_refs"], ["secret/example/app/db", "fleet-db-password"])
        link = j("https://", "secrets.example.com/v1/", "secret/example/app/db")
        with self.assertRaises(R.RedactionError) as cm:
            R.redact("deployment", {"secret_refs": ["secret/example/app/db", link]})
        self.assertEqual((cm.exception.field, cm.exception.rule), ("secret_refs[1]", "vault-link"))
        self.assertNotIn("example/app", str(cm.exception))

    def test_public_identifier_only_in_publishable_fields(self):
        # account_id is not publishable: 12 digits allowed.
        self.assertEqual(R.redact("cloud-account", {"account_id": "000000000000"})["account_id"],
                         "000000000000")
        # account_name and regions are publishable.
        with self.assertRaises(R.RedactionError) as cm:
            R.redact("cloud-account", {"account_name": "acct-000000000000"})
        self.assertEqual(cm.exception.rule, "public-identifier")
        with self.assertRaises(R.RedactionError):
            R.redact("repo", {"title": "Server 192.0.2.10"})
        # hosts is not publishable: an IP is allowed there.
        self.assertEqual(R.redact("hosting-site", {"hosts": "192.0.2.10"})["hosts"], "192.0.2.10")

    def test_normalize(self):
        out = R.redact("repo", {"last_activity": datetime(2026, 11, 12, 8, 0, tzinfo=timezone.utc),
                                "forge_id": 7, "archived": True})
        self.assertEqual(out["last_activity"], "2026-11-12T08:00:00+00:00")
        self.assertEqual(R.normalize(date(2026, 1, 2)), "2026-01-02")
        self.assertEqual(R.normalize(("a", "b")), ["a", "b"])
        with self.assertRaises(ValueError):
            R.normalize(datetime(2026, 1, 1))
        with self.assertRaises(ValueError):
            R.normalize(1.5)
        with self.assertRaises(ValueError):
            R.normalize(["a", None])

    def test_none_passes(self):
        self.assertEqual(R.redact("repo", {"archived": None}), {"archived": None})


if __name__ == "__main__":
    unittest.main()
