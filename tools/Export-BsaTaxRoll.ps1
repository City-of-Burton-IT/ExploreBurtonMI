<#
.SYNOPSIS
    Export tax-roll and taxable-value aggregates from the City's BS&A Tax and
    Assessing databases for the Property Taxes and City Finances dashboards.
    Aggregates only; never parcel rows.

.DESCRIPTION
    Runs on a workstation with the read-only BS&A helper and credential
    (the helper module named by EXPLORE_BSA_HELPER_MODULE; db_datareader on the Tax and Assessing databases).
    Writes tools/data/bsa-taxroll.json, read by tools/build_propertytax.py and
    tools/fetch_finances.py.

    From the Tax module (one database per tax year):
      * City millage lines on the roll (tax unit classification 7, excluding
        the DDA district levy): code, mills, levy dollars, parcels billed.
      * Levy by taxing unit for the roll year (summer and winter where billed).
      * Median City tax on a homestead residential parcel (class 401, 100%
        principal residence exemption).
    From the Assessing module (one database per year):
      * Taxable value total and by property class group on the current roll.
      * Taxable value and SEV history by year from ParcelPreviousYearTotals.
    Collection history (one Tax database per roll year, CollectionHistoryFrom
    through TaxYear): per season, what was billed (Parcels.tax_billed_x), what
    is still owed (base_tax_left_x), and net receipts (ReceiptHeaders.amt, all
    transaction codes so reversals and refunds net out) posted by the due date,
    within 90 days of it, and to date. A season is included only once its due
    date has passed; the 90-day figure is null until 90 days have passed.

.EXAMPLE
    .\tools\Export-BsaTaxRoll.ps1 -TaxYear 2026
#>
[CmdletBinding()]
param(
    [ValidateRange(2010, 2100)]
    [int]$TaxYear = 2026,

    [string]$TaxDatabase,

    [string]$AssessingDatabase,

    [ValidateRange(2000, 2100)]
    [int]$HistoryFrom = 2010,

    [ValidateRange(2000, 2100)]
    [int]$CollectionHistoryFrom = 2021,

    [string]$OutPath = (Join-Path $PSScriptRoot 'data\bsa-taxroll.json')
)

$ErrorActionPreference = 'Stop'
$bsaModule = $env:EXPLORE_BSA_HELPER_MODULE
if (-not $bsaModule) { throw 'Set EXPLORE_BSA_HELPER_MODULE to the path of the read-only BS&A helper module (.psm1) before running this script.' }
Import-Module $bsaModule

$taxDbFormat = $env:EXPLORE_BSA_TAX_DB_FORMAT
if (-not $taxDbFormat) { throw 'Set EXPLORE_BSA_TAX_DB_FORMAT (a format string where {0} is the 2-digit tax year) for the per-year Tax databases.' }
if (-not $TaxDatabase) { $TaxDatabase = $taxDbFormat -f $TaxYear.ToString().Substring(2) }
if (-not $AssessingDatabase) {
    if (-not $env:EXPLORE_BSA_ASSESSING_DB_FORMAT) { throw 'Set -AssessingDatabase, or EXPLORE_BSA_ASSESSING_DB_FORMAT (a format string where {0} is the 4-digit assessment year).' }
    $AssessingDatabase = $env:EXPLORE_BSA_ASSESSING_DB_FORMAT -f $TaxYear
}
if ($TaxDatabase -notmatch '^[A-Za-z0-9 _-]+$') { throw "Unexpected Tax database name: $TaxDatabase" }
if ($AssessingDatabase -notmatch '^[A-Za-z0-9 _-]+$') { throw "Unexpected Assessing database name: $AssessingDatabase" }

function ConvertTo-WholeNumber([object]$v) { return [long][math]::Round([double]$v) }

# --- Tax module -----------------------------------------------------------------
# An adjusted bill replaces the original for the same parcel and season. Select
# that version before joining detail rows; never add both versions or guess by id.
$activeBillsCte = @"
WITH bill_versions AS (
    SELECT parcelnumber, billing_type, MAX(CAST(adjusted AS int)) AS adjusted,
           SUM(CASE WHEN adjusted IS NULL THEN 1 ELSE 0 END) AS null_versions
    FROM dbo.ParcelTaxBills
    GROUP BY parcelnumber, billing_type
),
active_bills AS (
    SELECT b.id, b.parcelnumber, b.billing_type
    FROM dbo.ParcelTaxBills b
    JOIN bill_versions v ON v.parcelnumber = b.parcelnumber
      AND v.billing_type = b.billing_type AND v.adjusted = CAST(b.adjusted AS int)
)
"@
$billSelectionSql = @"
$activeBillsCte
SELECT COUNT(*) AS invalid_groups
FROM (
    SELECT v.parcelnumber, v.billing_type
    FROM bill_versions v
    LEFT JOIN active_bills b ON b.parcelnumber = v.parcelnumber AND b.billing_type = v.billing_type
    GROUP BY v.parcelnumber, v.billing_type, v.null_versions
    HAVING v.parcelnumber IS NULL OR v.billing_type IS NULL OR v.billing_type NOT IN (0, 1)
       OR v.null_versions > 0 OR COUNT(b.id) <> 1
) invalid
"@
$levySql = @"
$activeBillsCte
SELECT d.taxHeaderCode AS code, d.tax_unit_classification AS classification, h.billing_type AS season,
       MAX(d.mills) AS mills, COUNT(DISTINCT b.parcelnumber) AS parcels, SUM(x.amount) AS levy
FROM dbo.ParcelTaxBillDetails x
JOIN dbo.UnitTaxNameDetails d ON d.id = x.idUnitTaxNameDetail
JOIN dbo.UnitTaxNameHeaders h ON h.id = d.idTaxNameHeader
JOIN active_bills b ON b.id = x.idParcelTaxBill
GROUP BY d.taxHeaderCode, d.tax_unit_classification, h.billing_type
HAVING SUM(x.amount) > 0
ORDER BY levy DESC
"@

$homesteadSql = @"
$activeBillsCte,
city AS (
    SELECT b.parcelnumber, SUM(x.amount) AS city_tax
    FROM dbo.ParcelTaxBillDetails x
    JOIN dbo.UnitTaxNameDetails d ON d.id = x.idUnitTaxNameDetail
    JOIN active_bills b ON b.id = x.idParcelTaxBill
    JOIN dbo.Parcels p ON p.parcelnumber = b.parcelnumber
    WHERE d.tax_unit_classification = 7 AND d.taxHeaderCode <> 'DDA'
      AND p.prop_class = '401' AND p.homestead_percent >= 100 AND p.taxable_value > 0
    GROUP BY b.parcelnumber
),
ranked AS (SELECT city_tax, ROW_NUMBER() OVER (ORDER BY city_tax) AS rn, COUNT(*) OVER () AS n FROM city)
SELECT (SELECT COUNT(*) FROM city) AS parcels,
       (SELECT TOP 1 city_tax FROM ranked WHERE rn = (n + 1) / 2) AS median_city_tax
"@

# Collection to date for the current roll: what was billed per season, what is
# still owed, how many parcels are unpaid, and the weekly flow of payments.
# Season due dates come from the Units table (interest start date).
$collectionSql = @"
SELECT (SELECT MIN(intrst_duedate_0) FROM dbo.Units) AS summer_due,
       (SELECT MIN(intrst_duedate_1) FROM dbo.Units) AS winter_due,
       SUM(CASE WHEN tax_billed_0 > 0 THEN 1 ELSE 0 END) AS parcels_billed_summer,
       SUM(tax_billed_0) AS billed_summer, SUM(CASE WHEN tax_billed_0 > 0 THEN base_tax_left_0 ELSE 0 END) AS owed_summer,
       SUM(CASE WHEN tax_billed_0 > 0 AND base_tax_left_0 > 0 THEN 1 ELSE 0 END) AS parcels_unpaid_summer,
       SUM(CASE WHEN tax_billed_1 > 0 AND base_tax_left_1 < tax_billed_1 THEN 1 ELSE 0 END) AS parcels_paid_winter,
       SUM(tax_billed_1) AS billed_winter, SUM(CASE WHEN tax_billed_1 > 0 THEN base_tax_left_1 ELSE 0 END) AS owed_winter
FROM dbo.Parcels
"@
$weeklySql = @"
SELECT MIN(CAST(posting_date AS date)) AS week_start, SUM(amt) AS amount, COUNT(*) AS receipts
FROM dbo.ReceiptHeaders
WHERE billing_type = 0 AND transdesccode = 1
GROUP BY DATEPART(year, posting_date), DATEPART(week, posting_date)
ORDER BY week_start
"@
$sourceSql = @"
SELECT payment_src AS src, SUM(amt) AS amount, COUNT(*) AS receipts
FROM dbo.ReceiptHeaders WHERE billing_type = 0 AND transdesccode = 1 GROUP BY payment_src
"@

$billSelection = Invoke-BsaQuery -Database $TaxDatabase -Sql $billSelectionSql
if (-not $billSelection -or $null -eq $billSelection.invalid_groups -or [int]$billSelection.invalid_groups -ne 0) {
    throw 'Tax bill selection is ambiguous or incomplete; expected one original-or-adjusted bill per parcel and season. Refusing to write.'
}
$levy = @(Invoke-BsaQuery -Database $TaxDatabase -Sql $levySql)
$homestead = Invoke-BsaQuery -Database $TaxDatabase -Sql $homesteadSql
$collection = Invoke-BsaQuery -Database $TaxDatabase -Sql $collectionSql
$weekly = @(Invoke-BsaQuery -Database $TaxDatabase -Sql $weeklySql)
$sources = @(Invoke-BsaQuery -Database $TaxDatabase -Sql $sourceSql)
if (-not $collection -or [int]$collection.parcels_billed_summer -lt 1000) { throw 'Collection query returned an implausible parcel count; refusing to write.' }
if ($levy.Count -lt 5) { throw "Levy query returned only $($levy.Count) rows; refusing to write." }
if (-not $homestead -or [int]$homestead.parcels -lt 1000) { throw 'Homestead query returned an implausible parcel count; refusing to write.' }

$cityLines = @($levy | Where-Object { [int]$_.classification -eq 7 -and $_.code -ne 'DDA' })
if ($cityLines.Count -lt 2) { throw 'Fewer than two City millage lines found; check tax_unit_classification.' }
$cityMills = [math]::Round((($cityLines | Measure-Object mills -Sum).Sum), 4)

# --- Assessing module -------------------------------------------------------------
$classSql = @"
SELECT propclass, COUNT(*) AS parcels, SUM(MborTaxableFullCpi) AS taxable, SUM(mborsev) AS sev
FROM dbo.Parcels WHERE mborsev > 0 GROUP BY propclass ORDER BY propclass
"@
$historySql = @"
SELECT year, SUM(mbortax) AS taxable, SUM(mborsev) AS sev
FROM dbo.ParcelPreviousYearTotals WHERE year >= $HistoryFrom AND year < $TaxYear
GROUP BY year ORDER BY year
"@
$classes = @(Invoke-BsaQuery -Database $AssessingDatabase -Sql $classSql)
$history = @(Invoke-BsaQuery -Database $AssessingDatabase -Sql $historySql)
if ($classes.Count -lt 3) { throw 'Class query returned too few rows; refusing to write.' }

# Michigan property class codes: first digit 2 commercial, 3 industrial, 4 residential,
# 5 utility; x51 codes are personal property. Group for the public chart.
function Get-ClassGroup([string]$code) {
    if ($code -match '^[2345]5\d$') { return 'Personal property (business and utility)' }
    switch ($code.Substring(0, 1)) {
        '2' { return 'Commercial' }
        '3' { return 'Industrial' }
        '4' { return 'Residential' }
        '5' { return 'Utility' }
        default { return 'Other' }
    }
}
$groups = @{}
foreach ($c in $classes) {
    $g = Get-ClassGroup ([string]$c.propclass)
    if (-not $groups.ContainsKey($g)) { $groups[$g] = [ordered]@{ group = $g; parcels = 0; taxable = [long]0; sev = [long]0 } }
    $groups[$g].parcels += [int]$c.parcels
    $groups[$g].taxable += ConvertTo-WholeNumber $c.taxable
    $groups[$g].sev += ConvertTo-WholeNumber $c.sev
}
$totalTaxable = ConvertTo-WholeNumber (($classes | Measure-Object taxable -Sum).Sum)
$totalSev = ConvertTo-WholeNumber (($classes | Measure-Object sev -Sum).Sum)

# --- Collection history, one Tax database per roll year ----------------------------
# Net receipts (all transaction codes; reversals and refunds are negative rows) posted
# by the due date, within 90 days of it, and to date, against what the roll billed.
# Receipts before June 1 of the roll year are stray postings and are excluded.
$asOf = (Get-Date).Date
if ($CollectionHistoryFrom -gt $TaxYear) { throw 'CollectionHistoryFrom must not be after TaxYear.' }
function Get-SeasonCollection([string]$Db, [int]$Season, [datetime]$Due, [int]$RollYear, [object]$Totals) {
    $billed = ConvertTo-WholeNumber $Totals."billed_$Season"
    if ($billed -le 0) { return $null }
    if ($Due -gt $asOf) { return $null }
    $dueLit = $Due.AddDays(1).ToString('yyyy-MM-dd')
    $ninetyDate = $Due.AddDays(90)
    $ninetyLit = $ninetyDate.AddDays(1).ToString('yyyy-MM-dd')
    $sql = @"
SELECT SUM(CASE WHEN posting_date < '$dueLit' THEN amt ELSE 0 END) AS by_due,
       SUM(CASE WHEN posting_date < '$ninetyLit' THEN amt ELSE 0 END) AS within_90,
       SUM(amt) AS to_date, COUNT(*) AS receipts
FROM dbo.ReceiptHeaders
WHERE billing_type = $Season AND posting_date >= '$RollYear-06-01'
"@
    $r = Invoke-BsaQuery -Database $Db -Sql $sql
    if (-not $r -or [int]$r.receipts -lt 1000) { throw "Receipt query for $Db season $Season returned too few receipts; refusing to write." }
    $byDue = ConvertTo-WholeNumber $r.by_due
    $toDate = ConvertTo-WholeNumber $r.to_date
    if ($byDue -lt 0.5 * $billed -or $byDue -gt 1.05 * $billed) { throw "$Db season ${Season}: paid by due date ($byDue) is implausible against billed ($billed); refusing to write." }
    if ($toDate -lt $byDue) { throw "$Db season ${Season}: receipts to date are below receipts by the due date; refusing to write." }
    $within90 = $null
    if ($ninetyDate -le $asOf) { $within90 = ConvertTo-WholeNumber $r.within_90 }
    return [ordered]@{
        due            = $Due.ToString('yyyy-MM-dd')
        parcels_billed = [int]$Totals."parcels_$Season"
        billed         = $billed
        owed           = ConvertTo-WholeNumber $Totals."owed_$Season"
        paid_by_due    = $byDue
        paid_within_90 = $within90
        paid_to_date   = $toDate
    }
}
$historyYears = @()
foreach ($y in $CollectionHistoryFrom..$TaxYear) {
    $db = $taxDbFormat -f $y.ToString().Substring(2)
    if ($db -notmatch '^[A-Za-z0-9 _-]+$') { throw "Unexpected Tax database name: $db" }
    $totalsSql = @"
SELECT (SELECT MIN(intrst_duedate_0) FROM dbo.Units) AS due_0, (SELECT MIN(intrst_duedate_1) FROM dbo.Units) AS due_1,
       SUM(tax_billed_0) AS billed_0, SUM(CASE WHEN tax_billed_0 > 0 THEN base_tax_left_0 ELSE 0 END) AS owed_0,
       SUM(CASE WHEN tax_billed_0 > 0 THEN 1 ELSE 0 END) AS parcels_0,
       SUM(tax_billed_1) AS billed_1, SUM(CASE WHEN tax_billed_1 > 0 THEN base_tax_left_1 ELSE 0 END) AS owed_1,
       SUM(CASE WHEN tax_billed_1 > 0 THEN 1 ELSE 0 END) AS parcels_1
FROM dbo.Parcels
"@
    $t = Invoke-BsaQuery -Database $db -Sql $totalsSql
    if (-not $t -or [int]$t.parcels_0 -lt 10000) { throw "Collection totals for $db returned an implausible parcel count; refusing to write." }
    $summer = Get-SeasonCollection -Db $db -Season 0 -Due ([datetime]$t.due_0) -RollYear $y -Totals $t
    $winter = Get-SeasonCollection -Db $db -Season 1 -Due ([datetime]$t.due_1) -RollYear $y -Totals $t
    if (-not $summer) { throw "No summer collection for $db (due $($t.due_0)); refusing to write." }
    $historyYears += [ordered]@{ tax_year = $y; summer = $summer; winter = $winter }
}
if ($historyYears.Count -lt 4) { throw "Collection history covers only $($historyYears.Count) years; need at least 4. Refusing to write." }

$out = [ordered]@{
    _source        = "City of Burton BS&A Tax module and Assessing module, read-only aggregate export. Levy = sum of billed tax lines by taxing unit; City millage = tax unit classification 7 excluding the DDA district levy; homestead median = class 401 parcels with a 100 percent principal residence exemption. Taxable value = March Board of Review taxable value on the roll; history from ParcelPreviousYearTotals."
    extracted      = (Get-Date).ToString('yyyy-MM-dd')
    tax_year       = $TaxYear
    city_mills     = $cityMills
    city_lines     = @($cityLines | ForEach-Object {
        [ordered]@{ code = [string]$_.code; mills = [double]$_.mills; levy = ConvertTo-WholeNumber $_.levy; parcels = [int]$_.parcels }
    })
    levy_by_unit   = @($levy | ForEach-Object {
        [ordered]@{ code = [string]$_.code; classification = [int]$_.classification; season = [int]$_.season; mills = [double]$_.mills; levy = ConvertTo-WholeNumber $_.levy; parcels = [int]$_.parcels }
    })
    homestead      = [ordered]@{ parcels = [int]$homestead.parcels; median_city_tax = [math]::Round([double]$homestead.median_city_tax, 2) }
    collection     = [ordered]@{
        as_of                 = (Get-Date).ToString('yyyy-MM-dd')
        summer_due            = ([datetime]$collection.summer_due).ToString('yyyy-MM-dd')
        winter_due            = ([datetime]$collection.winter_due).ToString('yyyy-MM-dd')
        summer                = [ordered]@{
            parcels_billed = [int]$collection.parcels_billed_summer
            billed         = ConvertTo-WholeNumber $collection.billed_summer
            owed           = ConvertTo-WholeNumber $collection.owed_summer
            parcels_unpaid = [int]$collection.parcels_unpaid_summer
        }
        winter                = [ordered]@{
            billed       = ConvertTo-WholeNumber $collection.billed_winter
            owed         = ConvertTo-WholeNumber $collection.owed_winter
            parcels_paid = [int]$collection.parcels_paid_winter
        }
        weekly_receipts_summer = @($weekly | ForEach-Object { [ordered]@{ week_start = ([datetime]$_.week_start).ToString('yyyy-MM-dd'); amount = ConvertTo-WholeNumber $_.amount; receipts = [int]$_.receipts } })
        payment_sources_summer = @($sources | ForEach-Object { [ordered]@{ source = [string]$_.src; amount = ConvertTo-WholeNumber $_.amount; receipts = [int]$_.receipts } })
    }
    taxable_value  = [ordered]@{
        year     = $TaxYear
        total    = $totalTaxable
        sev      = $totalSev
        by_group = @($groups.Values | Sort-Object taxable -Descending)
        history  = @($history | ForEach-Object { [ordered]@{ year = [int]$_.year; taxable = ConvertTo-WholeNumber $_.taxable; sev = ConvertTo-WholeNumber $_.sev } }) + @([ordered]@{ year = $TaxYear; taxable = $totalTaxable; sev = $totalSev })
    }
    collection_history = [ordered]@{
        as_of = $asOf.ToString('yyyy-MM-dd')
        from  = $CollectionHistoryFrom
        to    = $TaxYear
        note  = 'Per roll year and season: billed and still owed from Parcels (tax_billed, base_tax_left); paid_by_due, paid_within_90 and paid_to_date are net ReceiptHeaders.amt (all transaction codes) posted by the due date, within 90 days of it, and to date. A season appears only after its due date; paid_within_90 is null until 90 days have passed.'
        years = $historyYears
    }
}

$json = $out | ConvertTo-Json -Depth 6
$tmp = Join-Path $env:TEMP 'bsa-taxroll.json'
[System.IO.File]::WriteAllText($tmp, $json + "`n", (New-Object System.Text.UTF8Encoding($false)))
Copy-Item -Path $tmp -Destination $OutPath -Force
Write-Host "Wrote $OutPath"
Write-Host ("  {0} roll: City {1} mills ({2}); homestead median City tax {3:N2} over {4:N0} parcels" -f $TaxYear, $cityMills, (($cityLines | ForEach-Object { "$($_.code) $($_.mills)" }) -join ', '), $out.homestead.median_city_tax, $out.homestead.parcels)
Write-Host ("  taxable value {0:N0} (SEV {1:N0}); history {2}-{3}" -f $totalTaxable, $totalSev, $HistoryFrom, $TaxYear)
foreach ($h in $historyYears) {
    $s = $h.summer
    $w = 'winter not yet due'
    if ($h.winter) { $w = ('winter by due {0:P1}' -f ($h.winter.paid_by_due / $h.winter.billed)) }
    $n90 = 'n/a'
    if ($null -ne $s.paid_within_90) { $n90 = ('{0:P1}' -f ($s.paid_within_90 / $s.billed)) }
    Write-Host ("  {0}: summer by due {1:P1}, within 90 days {2}, to date {3:P1}; {4}" -f $h.tax_year, ($s.paid_by_due / $s.billed), $n90, (($s.billed - $s.owed) / $s.billed), $w)
}
