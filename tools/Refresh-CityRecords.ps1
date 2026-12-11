<#
.SYNOPSIS
    One-command refresh of every Explore Burton feed that comes from the City's
    BS&A databases, followed by the Python panel builders that consume them.

.DESCRIPTION
    Runs on the IT workstation that holds the read-only BS&A credential
    (the helper module named by EXPLORE_BSA_HELPER_MODULE). Steps:
      1. Export-BsaCostOfLiving.ps1  -> tools/data/bsa-residential.json
      2. Export-BsaBudget.ps1        -> tools/data/bsa-budget.json
      3. Export-BsaTaxRoll.ps1       -> tools/data/bsa-taxroll.json (incl. collection history)
      4. Export-BsaPermits.ps1       -> tools/data/bsa-permits.json
      5. Export-BsaPermitWorkflow.ps1 -> tools/data/bsa-permit-workflow.json
      6. Export-BsaSpend.ps1         -> tools/data/bsa-spend.json
      7. Export-BsaSales.ps1         -> pipeline/data/sales-source.csv
      8. Export-BsaCommercialParcels.ps1 -> pipeline/data/commercial-parcels.csv
      9. Export-BsaNewHomes.ps1      -> pipeline/data/new-homes.csv
     10. fetch_costofliving.py (needs CENSUS_API_KEY), fetch_finances.py
         (--offline unless -Online), build_propertytax.py, build_utilities.py,
         build_capitalprojects.py, build_permits.py, build_sales_tiles.py,
         build_business_sites.py, build_new_homes.py
    Aggregates only leave the databases. Review the git diff, run the test
    suites, and open a PR as usual; nothing here commits or deploys.

.PARAMETER AssessmentYear
    Assessing roll year (one database per year). Also the tax year.

.PARAMETER FiscalYearEnd
    GL fiscal year end for the adopted budget (2027 = FY2026-27).

.PARAMETER Online
    Let fetch_finances.py call the State Community Financials API instead of
    reusing the committed audited figures.

.EXAMPLE
    .\tools\Refresh-CityRecords.ps1 -AssessmentYear 2026 -FiscalYearEnd 2027
#>
[CmdletBinding()]
param(
    [ValidateRange(2010, 2100)][int]$AssessmentYear = 2026,
    [ValidateRange(2010, 2100)][int]$FiscalYearEnd = 2027,
    [switch]$Online
)

$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = (Resolve-Path (Join-Path $tools '..')).Path

if (-not $env:EXPLORE_BSA_ASSESSING_DB_FORMAT) { throw 'Set EXPLORE_BSA_ASSESSING_DB_FORMAT (a format string where {0} is the 4-digit assessment year); the Export-Bsa* scripts list the other required settings.' }

Write-Output '[1/10] Cost of living (Assessing sales + Utility Billing) ...'
& (Join-Path $tools 'Export-BsaCostOfLiving.ps1') -Database ($env:EXPLORE_BSA_ASSESSING_DB_FORMAT -f $AssessmentYear)

Write-Output '[2/10] Budget and actuals (General Ledger) ...'
& (Join-Path $tools 'Export-BsaBudget.ps1') -FiscalYearEnd $FiscalYearEnd

Write-Output '[3/10] Tax roll, taxable value and collection history (Tax + Assessing) ...'
& (Join-Path $tools 'Export-BsaTaxRoll.ps1') -TaxYear $AssessmentYear

Write-Output '[4/10] Building permits (Assessing) ...'
& (Join-Path $tools 'Export-BsaPermits.ps1')

Write-Output '[5/10] Inspections and completion (Building Department) ...'
& (Join-Path $tools 'Export-BsaPermitWorkflow.ps1')

Write-Output '[6/10] Vendor payments by category (Accounts Payable) ...'
& (Join-Path $tools 'Export-BsaSpend.ps1')

Write-Output '[7/10] Home sales (Assessing, ADR-0003) ...'
& (Join-Path $tools 'Export-BsaSales.ps1') -AssessmentYear $AssessmentYear

Write-Output '[8/10] Commercial parcels (Assessing, ADR-0003) ...'
& (Join-Path $tools 'Export-BsaCommercialParcels.ps1') -AssessmentYear $AssessmentYear

Write-Output '[9/10] New homes permitted (Assessing, ADR-0003) ...'
& (Join-Path $tools 'Export-BsaNewHomes.ps1')

Write-Output '[10/10] Rebuilding panels ...'

Push-Location $tools
try {
    if (-not $env:CENSUS_API_KEY) { throw 'CENSUS_API_KEY is not set; fetch_costofliving.py needs it.' }
    & python fetch_costofliving.py --rpp-file data/bea-rpp.json
    if ($LASTEXITCODE -ne 0) { throw "fetch_costofliving.py exited $LASTEXITCODE" }
    $finArgs = @('fetch_finances.py')
    if (-not $Online) { $finArgs += '--offline' }
    & python @finArgs
    if ($LASTEXITCODE -ne 0) { throw "fetch_finances.py exited $LASTEXITCODE" }
    & python build_propertytax.py
    if ($LASTEXITCODE -ne 0) { throw "build_propertytax.py exited $LASTEXITCODE" }
    & python build_utilities.py
    if ($LASTEXITCODE -ne 0) { throw "build_utilities.py exited $LASTEXITCODE" }
    & python build_capitalprojects.py
    if ($LASTEXITCODE -ne 0) { throw "build_capitalprojects.py exited $LASTEXITCODE" }
    & python build_permits.py
    if ($LASTEXITCODE -ne 0) { throw "build_permits.py exited $LASTEXITCODE" }
    & python build_sales_tiles.py
    if ($LASTEXITCODE -ne 0) { throw "build_sales_tiles.py exited $LASTEXITCODE" }
    & python build_business_sites.py
    if ($LASTEXITCODE -ne 0) { throw "build_business_sites.py exited $LASTEXITCODE" }
    & python build_new_homes.py
    if ($LASTEXITCODE -ne 0) { throw "build_new_homes.py exited $LASTEXITCODE" }
} finally {
    Pop-Location
}

Write-Output ''
Write-Output 'Refresh complete. Next: review `git diff public/ tools/data/`, bump public/freshness.json if a'
Write-Output 'vintage changed, re-read the clarity copy for stale numbers, then run the test suites.'
& git -C $repo status --short -- public tools/data
