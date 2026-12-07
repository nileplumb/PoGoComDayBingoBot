import gzip
import logging
import tempfile
import unittest
from pathlib import Path

from bingobot.logging_setup import JsonFormatter, file_handler


class LogRotationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.logger = logging.getLogger(f"rotation-test-{id(self)}")
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

    def attach(self, max_mb, backups):
        handler = file_handler(self.dir / "bingo.log", max_mb, backups, JsonFormatter())
        self.logger.addHandler(handler)
        self.addCleanup(lambda: (self.logger.removeHandler(handler), handler.close()))
        return handler

    def write(self, count, size=200):
        for i in range(count):
            self.logger.info("x" * size, extra={"n": i})

    def test_old_logs_are_compressed_and_readable(self):
        self.attach(max_mb=0.01, backups=3)  # ~10 KB
        self.write(200)
        archives = sorted(self.dir.glob("bingo.log.*.gz"))
        self.assertTrue(archives)
        with gzip.open(archives[0], "rt") as handle:
            self.assertIn('"message"', handle.readline())
        self.assertEqual(list(self.dir.glob("bingo.log.[0-9]")), [])  # no uncompressed leftovers

    def test_file_size_limit_and_backup_count_bound_disk_use(self):
        self.attach(max_mb=0.01, backups=2)
        self.write(2000)
        self.assertLessEqual(len(list(self.dir.glob("bingo.log.*.gz"))), 2)
        self.assertLess((self.dir / "bingo.log").stat().st_size, 0.01 * 1024 * 1024 + 600)  # limit plus at most one record
        total = sum(p.stat().st_size for p in self.dir.iterdir())
        self.assertLess(total, 3 * 0.01 * 1024 * 1024 + 2000)  # active file + 2 compressed backups, which are smaller

    def test_creates_the_log_folder(self):
        handler = file_handler(self.dir / "nested" / "dir" / "bingo.log", 1, 1, JsonFormatter())
        handler.close()
        self.assertTrue((self.dir / "nested" / "dir").is_dir())

    def test_at_least_one_backup_is_kept(self):
        self.attach(max_mb=0.01, backups=0)
        self.write(200)
        self.assertTrue(list(self.dir.glob("bingo.log.1.gz")))


class ReservedExtraKeyTests(unittest.TestCase):
    def test_no_logging_call_uses_a_reserved_logrecord_field_in_extra(self):
        """extra={"message": ...} raises KeyError inside the logging call, which can abort error handling."""
        import ast
        reserved = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}
        offenders = []
        for path in (Path(__file__).resolve().parent.parent / "bingobot").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call):
                    for keyword in node.keywords:
                        if keyword.arg == "extra" and isinstance(keyword.value, ast.Dict):
                            keys = {k.value for k in keyword.value.keys if isinstance(k, ast.Constant)}
                            if keys & reserved:
                                offenders.append((path.name, node.lineno, sorted(keys & reserved)))
        self.assertEqual(offenders, [])

    def test_the_failure_mode_is_real(self):
        logger = logging.getLogger("reserved-key-demo")
        with self.assertRaises(KeyError):
            logger.warning("x", extra={"message": "boom"})


if __name__ == "__main__":
    unittest.main()
