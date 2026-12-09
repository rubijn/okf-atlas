"""Tests for ci/scan_secrets.py. Secret-shaped fixtures are built at runtime
from fragments so that no literal secret appears in this file."""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from okf_atlas.ci import scan_secrets as S  # noqa: E402

def rules(line):
    return {h.rule for h in S.scan_line(line)}


def j(*parts):
    return "".join(parts)


class RuleTests(unittest.TestCase):
    def test_private_key(self):
        self.assertIn("private-key", rules(j("-----", "BEGIN RSA PRIVATE", " KEY-----")))
        self.assertIn("private-key", rules(j("-----", "BEGIN PRIVATE", " KEY-----")))
        self.assertNotIn("private-key", rules("a public key block: BEGIN PUBLIC KEY"))

    def test_aws_access_key(self):
        self.assertIn("aws-access-key", rules("id " + j("AK", "IA", "ABCDEFGHIJKLMNOP")))
        self.assertNotIn("aws-access-key", rules("id " + j("AK", "IA", "IOSFODNN7EXAMPLE")))
        self.assertNotIn("aws-access-key", rules("AKIA is a prefix"))

    def test_gitlab_token(self):
        self.assertIn("gitlab-token", rules(j("gl", "pat-", "a1b2c3d4e5f6g7h8i9j0")))
        self.assertNotIn("gitlab-token", rules("create a glpat- token in settings"))

    def test_github_token(self):
        self.assertIn("github-token", rules(j("gh", "p_", "a" * 36)))
        self.assertIn("github-token", rules(j("github", "_pat_", "A1b2" * 6)))
        self.assertNotIn("github-token", rules("ghp_ prefix"))

    def test_slack_token(self):
        self.assertIn("slack-token", rules(j("xo", "xb-", "1234567890-abcdefghij")))
        self.assertIn("slack-token", rules(j("https://hooks.slack", ".com/services/", "T0001/B0002/abcDEF123")))
        self.assertNotIn("slack-token", rules("see https://slack.com/help"))

    def test_jwt(self):
        tok = j("ey", "Jhbgcio1234.", "ey", "Jzdwiabcdef.", "sig12345678")
        self.assertIn("jwt", rules("Bearer " + tok))
        self.assertNotIn("jwt", rules("a JWT looks like header.payload.signature"))

    def test_secret_assignment(self):
        self.assertIn("secret-assignment", rules(j("pass", "word = ", "hunter2hunter2")))
        self.assertIn("secret-assignment", rules(j('"api_', 'key": "', 'k9x8y7z6w5v4"')))
        self.assertIn("secret-assignment", rules(j("DB_PASS", "WORD: ", "s3cr3tvalue99")))

    def test_secret_assignment_negatives(self):
        for line in [
            "password = <your password>",
            "token: ${TOKEN}",
            "secret_refs: [aws-secrets-manager/atlas-db-2]",
            "token_url: https://example.com/tok3n12345",
            "password: changeme",
            "token: string",
            "api_key = os.environ.get('K')",
            "password: xxxxxxxx",
            "the token is rotated monthly",
        ]:
            with self.subTest(line=line):
                self.assertNotIn("secret-assignment", rules(line))

    def test_vault_link(self):
        for line in [
            "https://va" "ult.example.com/ui/va" "ult/secrets/kv/show/app",
            "https://abc.va" "ult.hashicorp.cloud:8200/x",
            "https://tools.example.com/ui/va" "ult/auth",
            "run va" "ult kv get secret/app",
            "VAULT" "_ADDR=https://host.example.com:8200",
            "https://x.example.com/v1/sec" "ret/data/app",
            # Links to a Vault server that point at a secret path stay forbidden
            # (ADR 0005 amendment of 2026-11-14): only the bare path is a name.
            "https://va" "ult.example.com/v1/sec" "ret/example/app/db",
            "https://secrets.example.com/v1/sec" "ret/example/app/db",  # KV v1 API URL
            "https://sec" "rets.example.com:8200/v1/k" "v/example/app",
            "- https://secrets.example.com/ui/va" "ult/secrets/secret/show/example/app/db",
            "va" "ult://secret/example/app/db",
            "va" "ult kv get secret/example/app/db",
        ]:
            with self.subTest(line=line):
                self.assertIn("vault-link", rules(line))

    def test_vault_path_as_secret_name_is_not_a_link(self):
        """A bare Vault path written as the name of a secret in secret_refs (ADR 0005
        amendment of 2026-11-14) is not a Vault link and trips no other rule."""
        for line in [
            "secret/example/app/db",
            "  - secret/example/app/db",
            '  - "secret/example/app/db"',
            "  - kv/example/app/api-token",
            "  - secret/data/example/app/db",
            "secret_refs: [secret/example/app/db]",
            "secret_ref: secret/example/app/db",
        ]:
            with self.subTest(line=line):
                self.assertEqual(rules(line), set())

    def test_vault_negatives(self):
        for line in [
            "secret kept in Vault: ask an admin",
            "the notes vault is read-only",
            "https://developer.hashicorp.com/vault/docs",
            "https://github.com/hashicorp/vault",
            "https://www.vaultproject.io/docs",
        ]:
            with self.subTest(line=line):
                self.assertNotIn("vault-link", rules(line))

    def test_share_key_url(self):
        for line in [
            "https://files.example.com/x?" + j("to", "ken=", "ab12cd34ef56"),
            "https://files.example.com/x?a=1&" + j("k", "ey=", "AIza12345678abcd"),
            "https://b.example.com/o?" + j("X-Amz-", "Signature=", "0123abcd4567ef89"),
            "https://docs.google.com/spreadsheets/d/abc/edit?usp=" "sharing",
            "https://app.example.com/share/" + "a1B2c3D4e5F6g7H8i9",
            "https://app.box.com/s/" + "a1b2c3d4e5f6g7h8",
        ]:
            with self.subTest(line=line):
                self.assertIn("share-key-url", rules(line))

    def test_share_key_negatives(self):
        for line in [
            "https://example.com/search?key=name",
            "https://example.com/x?token=<token>",
            "https://example.com/x?sig=",
            "https://example.com/share/",
            "https://example.com/page?id=12345678",
        ]:
            with self.subTest(line=line):
                self.assertNotIn("share-key-url", rules(line))

    def test_url_credentials(self):
        self.assertIn("url-credentials", rules(j("https://ci:", "p4ssw0rd99", "@example.com/x")))
        self.assertNotIn("url-credentials", rules("https://user:<password>@example.com/x"))
        self.assertNotIn("url-credentials", rules("git@gitlab.example.com:group/repo.git"))
        self.assertNotIn("url-credentials", rules("http://localhost:8080/path"))

    def test_local_path(self):
        for line in [
            j("/Users/", "jsmith", "/Projects/x"),
            j("/Users/", "jsmith"),
            j("/home/", "jsmith", "/work"),
            j("C:", "\\Users\\", "jsmith", "\\Desktop"),
            j("C:", "\\\\Users\\\\", "jsmith", "\\\\Desktop"),
            j("~/", "Projects/atlas"),
        ]:
            with self.subTest(line=line):
                self.assertIn("local-path", rules("at " + line))

    def test_local_path_negatives(self):
        for line in [
            "/path/to/fleetboard",
            "/private/tmp/work",
            "/Users/<name>/Projects",
            "~/Projects/<gitlab-path>",
            "/Users/you/x and /home/user/x/y",
            "~/.aws/config and ~/.ssh/id",
            "https://app.example.com/home/overview",
            "docs/Users/guide",
            "/home/overview",
            "/tmp/x",
        ]:
            with self.subTest(line=line):
                self.assertNotIn("local-path", rules(line))

    def test_personal_email(self):
        self.assertIn("personal-email", rules("contact " + j("jane.doe", "@", "corp-mail.com")))
        self.assertIn("personal-email", rules(j("jane", "@", "gmail.com")))

    def test_email_negatives(self):
        for line in [
            "noreply@corp-mail.com", "no-reply@corp-mail.com",
            "someone@example.com", "x@sub.example.org", "x@example.net",
            "git@gitlab.corp-mail.com:g/r.git", "icon@2x.png", "pkg@1.2.3",
            "@types/node",
        ]:
            with self.subTest(line=line):
                self.assertNotIn("personal-email", rules(line))

    def test_account_ids_and_ips_not_flagged(self):
        self.assertEqual(rules("account 123456789012 at 192.0.2.10 and 2001:db8::1"), set())


class RedactionTests(unittest.TestCase):
    def test_redact(self):
        self.assertEqual(S.redact("abcdefghij"), "abcd…")
        self.assertEqual(S.redact("ab"), "ab…")

    def test_output_never_contains_value(self):
        secret = j("gl", "pat-", "Zq9Zq9Zq9Zq9Zq9Zq9Zq9")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.md").write_text("tok " + secret + "\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = S.main([d, "--allowlist", str(Path(d) / "none.txt")])
        self.assertEqual(code, 1)
        self.assertIn("a.md:1: gitlab-token", out.getvalue())
        self.assertNotIn(secret[4:], out.getvalue())
        self.assertIn(secret[:4] + "…", out.getvalue())


class AllowlistTests(unittest.TestCase):
    def test_inline_marker(self):
        line = j("/Users/", "jsmith", "/x")
        self.assertIn("local-path", rules(line))
        self.assertNotIn("local-path", rules(line + "  <!-- scan:allow local-path -->"))
        # a marker for another rule does not hide it
        self.assertIn("local-path", rules(line + " scan:allow personal-email"))
        self.assertNotIn("local-path", rules(line + " scan:allow personal-email, local-path"))

    def test_file_allowlist(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "a.md").write_text(j("/Users/", "jsmith", "/x\n"))
            al = d / "al.txt"
            al.write_text("# header\n*/a.md:local-path  # fixture\n")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(S.main([str(d), "--allowlist", str(al)]), 0)
                al.write_text("*/a.md:personal-email  # wrong rule\n")
                self.assertEqual(S.main([str(d), "--allowlist", str(al)]), 1)

    def test_allowlist_requires_comment_and_known_rule(self):
        with tempfile.TemporaryDirectory() as d:
            al = Path(d) / "al.txt"
            for bad in ["a.md:local-path\n", "a.md:local-path  #  \n", "a.md:nope  # why\n", "local-path  # why\n"]:
                al.write_text(bad)
                with self.subTest(bad=bad), self.assertRaises(S.AllowlistError):
                    S.load_allowlist(al)
            al.write_text("a.md:local-path  # why\n")
            self.assertEqual(S.load_allowlist(al), [("a.md", "local-path")])


class WalkTests(unittest.TestCase):
    def run_scan(self, d, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = S.main([str(d), "--allowlist", str(Path(d) / "none.txt"), *extra])
        return code, out.getvalue()

    def test_forbidden_file_names_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / ".env").write_text("harmless\n")
            (d / "k.pem").write_text("harmless\n")
            (d / ".env.example").write_text("A=1\n")
            code, out = self.run_scan(d)
            self.assertEqual(code, 1)
            self.assertIn(".env:0: forbidden-file", out)
            self.assertIn("k.pem:0: forbidden-file", out)
            self.assertNotIn(".env.example", out)
            self.assertNotIn("harmless", out)

    def test_skips_binary_git_tmp_exports(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bad = j("/Users/", "jsmith", "/x\n")
            (d / "bin.dat").write_bytes(b"\0\1" + bad.encode())
            for sub in (".git", "tmp", "exports"):
                (d / sub).mkdir()
                (d / sub / "a.md").write_text(bad)
            code, _ = self.run_scan(d)
            self.assertEqual(code, 0)
            # explicitly passed export dir is scanned
            code, out = self.run_scan(d / "exports")
            self.assertEqual(code, 1)

    def test_default_scope_skips_git_ignored_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "atlas.json").write_text("{}\n")
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            work = d / ".ai" / "proposal"
            work.mkdir(parents=True)
            (work / ".gitignore").write_text("*.local.*\n")
            mail = "owner " + j("jane.doe", "@", "corp-mail.com") + "\n"
            (work / "inventory.local.tsv").write_text(mail)
            (work / "notes.md").write_text(mail)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                    mock.patch.object(S.atlas_root, "find_root", return_value=d):
                code = S.main(["--allowlist", str(d / "none.txt")])
            self.assertEqual(code, 1)
            self.assertIn("notes.md:1: personal-email", out.getvalue())
            self.assertNotIn("inventory.local.tsv", out.getvalue())
            # an explicit path is scanned in full, git-ignored files included
            code, out = self.run_scan(work)
            self.assertEqual(code, 1)
            self.assertIn("inventory.local.tsv:1: personal-email", out)

    def test_clean_exit_zero_and_missing_path(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ok.md").write_text("nothing here, 192.0.2.10 and 123456789012\n")
            self.assertEqual(self.run_scan(d)[0], 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(S.main([str(Path(d) / "missing")]), 2)

    def test_list_rules(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(S.main(["--list-rules"]), 0)
        for rid in ("private-key", "vault-link", "share-key-url", "local-path", "personal-email", "forbidden-file"):
            self.assertIn(rid, out.getvalue())


if __name__ == "__main__":
    unittest.main()
