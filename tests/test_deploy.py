"""scripts/deploy.sh finds the right version. The installation itself is not run."""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "deploy.sh")


class Deploy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source, self.root = os.path.join(folder.name, "source"), os.path.join(folder.name, "root")
        self.git("init", "-q", "-b", "main", source)
        for i in range(12):
            with open(os.path.join(source, "RELEASE"), "w") as f:
                f.write(f"0.{i}.0\n")
            self.git("-C", source, "add", "RELEASE")
            self.git("-C", source, "commit", "-q", "-m", f"0.{i}.0")
        self.git("clone", "-q", source, self.root)
        with open(SCRIPT) as f:
            text = f.read()
        for old, new in (("ROOT=/opt/monetdb-web-admin\n", f"ROOT={self.root}\n"), ('[ "$(id -u)" -eq 0 ]', "true"),
                         ('WEBADMIN_FETCHED=1 exec bash "$ROOT/scripts/deploy.sh"', 'echo "would install $(cat RELEASE)"; exit 0')):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        self.script = os.path.join(folder.name, "deploy.sh")
        with open(self.script, "w") as f:
            f.write(text)

    @staticmethod
    def git(*words):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *words], check=True, capture_output=True)

    def deploy(self, *words):
        r = subprocess.run(["bash", self.script, *words], capture_output=True, text=True)
        return r.returncode, r.stdout.strip(), r.stderr.strip()

    def test_versions(self):
        for wanted, found in (("0.10.0", "0.10.0"), ("v0.3.0", "0.3.0"), ("0.0.0", "0.0.0"), ("0.11.0", "0.11.0")):
            self.assertEqual(self.deploy(wanted), (0, "would install " + found, ""))
        self.assertEqual(self.deploy(), (0, "would install 0.11.0", ""))
        code, out, _ = self.deploy("list")
        self.assertEqual((code, len(out.splitlines())), (0, 13))
        for wrong in ("0.1", "0.99.0", "--help", "x;y"):
            code, out, _ = self.deploy(wrong)
            self.assertEqual((code, "There is no version" in out), (1, True), wrong)

    def test_it_never_stops_without_a_word(self):
        code, _, problem = self.deploy("abcdef0")            # looks like the code of a commit, but there is none
        self.assertNotEqual(code, 0)
        self.assertIn("Stopped: line", problem)


if __name__ == "__main__":
    unittest.main()
