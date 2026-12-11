"""Exercise the exporter's actual bill-selection SQL without a City database."""
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

import pytest


EXPORTER = Path(__file__).with_name("Export-BsaTaxRoll.ps1")


def _sql(name):
    source = EXPORTER.read_text(encoding="utf-8")
    fragments = dict(re.findall(r'\$(\w+) = @"\n(.*?)\n"@', source, re.S))
    sql = fragments[name].replace("$activeBillsCte", fragments["activeBillsCte"])
    # SQLite accepts the CTE, CAST and window functions unchanged. Adapt only
    # the existing SQL Server TOP syntax for the scalar homestead median.
    return sql.replace("SELECT TOP 1 city_tax", "SELECT city_tax")


@pytest.fixture
def roll():
    with sqlite3.connect(":memory:") as db:
        db.execute("ATTACH DATABASE ':memory:' AS dbo")
        db.executescript("""
            CREATE TABLE dbo.ParcelTaxBills (
                id TEXT, parcelnumber TEXT, billing_type INTEGER, adjusted INTEGER);
            CREATE TABLE dbo.ParcelTaxBillDetails (
                idParcelTaxBill TEXT, idUnitTaxNameDetail INTEGER, amount REAL);
            CREATE TABLE dbo.UnitTaxNameDetails (
                id INTEGER, taxHeaderCode TEXT, tax_unit_classification INTEGER,
                idTaxNameHeader INTEGER, mills REAL);
            CREATE TABLE dbo.UnitTaxNameHeaders (id INTEGER, billing_type INTEGER);
            CREATE TABLE dbo.Parcels (
                parcelnumber TEXT, prop_class TEXT, homestead_percent REAL,
                taxable_value REAL);
        """)
        db.executemany("INSERT INTO dbo.ParcelTaxBills VALUES (?, ?, ?, ?)", [
            ("A-summer", "A", 0, 0),
            ("A-winter-original", "A", 1, 0),
            ("A-winter-adjusted", "A", 1, 1),
            ("B-summer", "B", 0, 0),
            ("B-winter", "B", 1, 0),
            ("C-winter", "C", 1, 0),
        ])
        db.executemany("INSERT INTO dbo.UnitTaxNameHeaders VALUES (?, ?)", [(1, 0), (2, 1)])
        db.executemany("INSERT INTO dbo.UnitTaxNameDetails VALUES (?, ?, ?, ?, ?)", [
            (10, "CITY", 7, 1, 4), (20, "CITY", 7, 2, 4),
            (30, "COUNTY", 1, 2, 3), (40, "DDA", 7, 2, 1),
        ])
        db.executemany("INSERT INTO dbo.ParcelTaxBillDetails VALUES (?, ?, ?)", [
            ("A-summer", 10, 100),
            ("A-winter-original", 20, 500),
            ("A-winter-adjusted", 20, 200),
            ("A-winter-adjusted", 30, 50),
            ("A-winter-adjusted", 40, 20),
            ("B-summer", 10, 150), ("B-winter", 20, 250),
            ("C-winter", 20, 400),
        ])
        db.executemany("INSERT INTO dbo.Parcels VALUES (?, ?, ?, ?)", [
            ("A", "401", 100, 1000), ("B", "401", 100, 2000),
            ("C", "401", 0, 3000),
        ])
        yield db


def test_adjusted_bill_replaces_original_for_each_season_in_both_aggregates(roll):
    assert roll.execute(_sql("billSelectionSql")).fetchone() == (0,)
    levy = {(r[0], r[2]): (r[4], r[5]) for r in roll.execute(_sql("levySql"))}
    assert levy == {
        ("CITY", 0): (2, 250), ("CITY", 1): (3, 850),
        ("COUNTY", 1): (1, 50), ("DDA", 1): (1, 20),
    }
    # A has summer 100 plus replacement winter 200, not original 500 + 200.
    # B has 150 + 250; C lacks a full homestead exemption. Preserve the
    # exporter's existing lower-middle median convention for an even count.
    assert roll.execute(_sql("homesteadSql")).fetchone() == (2, 300)


@pytest.mark.parametrize("bill", [
    ("ambiguous-adjusted", "A", 1, 1),
    ("ambiguous-original", "B", 1, 0),
    ("unknown-version", "A", 1, None),
    ("unknown-season", "A", None, 0),
    ("unsupported-season", "A", 2, 0),
    ("unknown-parcel", None, 1, 0),
])
def test_bill_selection_rejects_ambiguous_or_incomplete_keys(roll, bill):
    roll.execute("INSERT INTO dbo.ParcelTaxBills VALUES (?, ?, ?, ?)", bill)
    assert roll.execute(_sql("billSelectionSql")).fetchone()[0] > 0


def test_duplicate_unselected_original_does_not_replace_unique_adjusted_bill(roll):
    roll.execute("INSERT INTO dbo.ParcelTaxBills VALUES (?, ?, ?, ?)",
                 ("A-old-copy", "A", 1, 0))
    roll.execute("INSERT INTO dbo.ParcelTaxBillDetails VALUES (?, ?, ?)",
                 ("A-old-copy", 20, 900))
    assert roll.execute(_sql("billSelectionSql")).fetchone() == (0,)
    levy = {(r[0], r[2]): r[5] for r in roll.execute(_sql("levySql"))}
    assert levy[("CITY", 1)] == 850


def test_exporter_stops_before_aggregation_when_selection_guard_fails(tmp_path):
    engine = shutil.which("powershell.exe") or shutil.which("pwsh")
    if engine is None:
        pytest.skip("PowerShell unavailable for the exporter guard runtime check")
    helper = tmp_path / "SyntheticBsa.psm1"
    helper.write_text("""
function Invoke-BsaQuery {
    param([string]$Database, [string]$Sql)
    if ($Sql -match 'AS invalid_groups') {
        return [pscustomobject]@{ invalid_groups = 1 }
    }
    throw 'Unexpected aggregate query before bill-selection rejection'
}
Export-ModuleMember -Function Invoke-BsaQuery
""", encoding="ascii")
    output = tmp_path / "must-not-exist.json"
    env = dict(os.environ, EXPLORE_BSA_HELPER_MODULE=str(helper),
               EXPLORE_BSA_TAX_DB_FORMAT="SyntheticTax{0}")
    run = subprocess.run([
        engine, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
        "-File", str(EXPORTER),
        "-TaxDatabase", "SyntheticTax", "-AssessingDatabase", "SyntheticAssessing",
        "-OutPath", str(output),
    ], env=env, capture_output=True, text=True, errors="replace", check=False)
    assert run.returncode != 0
    assert "Tax bill selection is ambiguous or incomplete" in run.stdout + run.stderr
    assert "Unexpected aggregate query" not in run.stdout + run.stderr
    assert not output.exists()
