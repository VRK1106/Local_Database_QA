"""Unit tests: LLM-written SQL must be a single read-only SELECT."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.structured_query import is_safe_select  # noqa: E402


class SqlGuardTests(unittest.TestCase):
    def test_allows_reads(self):
        for sql in [
            "SELECT * FROM t",
            "with a as (select 1) select * from a",
            "select * from t where x=1;",
            "select name from t where note like '%update%'",
            "select * from t where a='x;y'",
            "SELECT COUNT(*) FROM t WHERE CAST(REPLACE(ctc, ',', '') AS REAL) > 10",
        ]:
            self.assertTrue(is_safe_select(sql), sql)

    def test_blocks_writes_and_chains(self):
        for sql in [
            "",
            "DROP TABLE t",
            "select 1; drop table t",
            "select 1; select 2",
            "pragma table_info(t)",
            "selectx from t",
            "select * from t where id in (delete from t)",
            "with x as (select 1) delete from t",
        ]:
            self.assertFalse(is_safe_select(sql), sql)


if __name__ == "__main__":
    unittest.main()
