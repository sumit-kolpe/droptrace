import pytest

from droptrace.sqlguard import UnsafeSQL, guard
from droptrace.tools import Toolbox


@pytest.mark.parametrize("sql", [
    "drop table sessions", "delete from orders", "select 1; drop table orders", "select * from read_csv('/etc/passwd')",
    "select * from '/etc/passwd'", "select getenv('HOME')", "select read_text('/etc/passwd')", "copy orders to 'x.csv'", "attach 'x.db'",
    "select * from information_schema.tables", "select * from query('drop table orders')", "select * from duckdb_settings()",
    "with x as (select * from read_text('/etc/passwd')) select * from x", "install httpfs", "not sql at all",
])
def test_blocks(sql):
    with pytest.raises(UnsafeSQL):
        guard(sql)


def test_allows_reads_and_limits_rows(make):
    sc, con = make("no_incident")
    out = Toolbox(con, sc.alert_day).call("run_sql", {"query": "with d as (select * from sessions) select session_id from d"})
    assert len(out.strip().splitlines()) == 31  # header + 30 rows


def test_database_itself_refuses_files(make):
    _, con = make("no_incident")
    with pytest.raises(Exception, match="(?i)disabled|permission|cannot access"):
        con.execute("select * from read_text('/etc/hostname')").fetchall()
