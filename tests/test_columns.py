"""Compares the columns in the statements of the store and the live test with the files in sql/, because those need a real MonetDB to run."""
import glob
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class Columns(unittest.TestCase):
    def test_columns_exist(self):
        tables = {}
        for path in sorted(glob.glob(os.path.join(ROOT, "sql", "*.sql"))):
            text = re.sub(r"--.*", "", read(path))
            for name, body in re.findall(r"CREATE TABLE webadmin\.(\w+) \((.*?)\n\);", text, re.S):
                tables[name] = set(re.findall(r"^\s+([a-z_]+)\s", body, re.M))
            for name, column in re.findall(r"ALTER TABLE webadmin\.(\w+) ADD (?:COLUMN )?(\w+)", text):
                tables[name].add(column)
        self.assertGreater(len(tables), 12)
        code = {f: re.sub(r'"\s*\n\s*f?"', "", read(*f)) for f in (("app", "store.py"), ("tests", "live_testdb.py"))}
        found = 0
        for f, text in code.items():
            for name, column in re.findall(r"(?:DELETE FROM|UPDATE) webadmin\.(\w+)[^\"]*? WHERE (\w+) ", text):
                found += 1
                self.assertIn(column, tables[name], f"{f}: {name}")
            for name, columns in re.findall(r"INSERT INTO webadmin\.(\w+) \(([a-z_, ]+)\)", text):
                found += 1
                self.assertLessEqual(set(columns.split(", ")), tables[name], f"{f}: {name}")
        self.assertGreater(found, 20)
        listed = re.search(r"for table in \(([^)]*)\):\n\s+cur.execute\(f\"DELETE FROM webadmin.{table} WHERE (\w+)", read("tests", "live_testdb.py"))
        for name in re.findall(r"\w+", listed[1]):
            self.assertIn(listed[2], tables[name], name)


if __name__ == "__main__":
    unittest.main()
