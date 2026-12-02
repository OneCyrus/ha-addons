<#
    Dump every read-only Enotea/mygrid API response to a file, so the real
    payload shapes can be inspected instead of inferred.

    Prompts for the account email and password (password masked), logs in, then
    calls each GET endpoint and writes the full JSON for each.

    Usage:
      pwsh -File Dump-EnoteaApi.ps1
      pwsh -File Dump-EnoteaApi.ps1 -Out C:\temp\enotea-dump.txt
      pwsh -File Dump-EnoteaApi.ps1 -Raw        # also print bodies to console

    Nothing is written to disk except the dump file. The token is kept in memory.
#>
[CmdletBinding()]
param(
    [string]$Out = "$env:TEMP\enotea-api-dump.txt",
    [string]$BaseUrl = 'https://backoffice.mygrid.services/api',
    [pscredential]$Credential,
    [switch]$Raw
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Fail([string]$message) {
    Write-Host ''
    Write-Host "FAILED: $message" -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------- credentials
if (-not $Credential) {
    Write-Host ''
    Write-Host 'Enotea / mygrid API dump' -ForegroundColor Cyan
    Write-Host 'Sign in with the account used in the Enotea app.' -ForegroundColor DarkGray
    Write-Host ''
    try {
        $Credential = Get-Credential -Message 'Enotea account (email + password)'
    } catch {
        Fail "Credential prompt cancelled: $($_.Exception.Message)"
    }
    if (-not $Credential) { Fail 'No credentials entered.' }
}

$email = $Credential.UserName
$password = $Credential.GetNetworkCredential().Password

# ------------------------------------------------------------------- transport
$script:Token = $null
$script:Log = [System.Collections.Generic.List[string]]::new()

function Write-Log([string]$line, [string]$color = 'Gray') {
    $script:Log.Add($line)
    Write-Host $line -ForegroundColor $color
}

function ConvertTo-DumpJson($value) {
    <#
        Serialise for the dump. A single-element array must stay an array, and a
        null or non-JSON body must read clearly rather than throw.
    #>
    if ($null -eq $value) { return '(no body)' }
    if ($value -is [string]) { return $value }
    try {
        return ($value | ConvertTo-Json -Depth 100)
    } catch {
        return "(could not serialise: $($_.Exception.Message))`n$value"
    }
}

function Invoke-Api {
    <#
        One request. Returns an object with Status, Body (parsed or raw string),
        Url, and Error. Never throws for HTTP errors, so a single failing
        endpoint cannot abort the dump.
    #>
    param(
        [Parameter(Mandatory)][string]$Path,
        [hashtable]$Query,
        [switch]$NoAuth
    )

    $url = "$BaseUrl$Path"
    if ($Query -and $Query.Count -gt 0) {
        $pairs = foreach ($k in $Query.Keys) {
            "$([uri]::EscapeDataString($k))=$([uri]::EscapeDataString([string]$Query[$k]))"
        }
        $url = "$url`?$($pairs -join '&')"
    }

    $headers = @{ Accept = 'application/json' }
    if (-not $NoAuth -and $script:Token) {
        $headers['Authorization'] = "Bearer $script:Token"
    }

    try {
        $resp = Invoke-WebRequest -Uri $url -Method GET -Headers $headers `
            -SkipHttpErrorCheck -TimeoutSec 40
    } catch {
        return [pscustomobject]@{
            Url = $url; Status = 0; Body = $null
            Error = $_.Exception.Message
        }
    }

    # Content is a string normally, but a bodyless response (204) or a binary
    # content-type surfaces as byte[]. Normalise before any string work.
    $raw = $resp.Content
    if ($raw -is [byte[]]) {
        $text = [System.Text.Encoding]::UTF8.GetString($raw)
    } elseif ($null -eq $raw) {
        $text = ''
    } else {
        $text = [string]$raw
    }

    $parsed = $null
    $isJson = $false

    # A one-element JSON array deserialises to a scalar; keep it wrapped so the
    # dump reflects what the server actually sent.
    $looksLikeArray = $text.TrimStart().StartsWith('[')
    if (-not [string]::IsNullOrWhiteSpace($text)) {
        try {
            $parsed = $text | ConvertFrom-Json -Depth 100 -ErrorAction Stop
            $isJson = $true
        } catch {
            $parsed = $text
        }
    }

    [pscustomobject]@{
        Url    = $url
        Status = [int]$resp.StatusCode
        Body   = if ($looksLikeArray -and $null -ne $parsed -and $parsed -isnot [System.Array]) { ,@($parsed) } else { $parsed }
        IsJson = $isJson
        Bytes  = if ($text) { $text.Length } else { 0 }
        Error  = $null
    }
}

function Show-Result([string]$label, $result) {
    $status = $result.Status
    $color = if ($status -ge 200 -and $status -lt 300) { 'Green' }
             elseif ($status -eq 0) { 'Red' }
             else { 'Yellow' }

    $shape = ''
    if ($result.Body -is [System.Array]) {
        $shape = "array[$($result.Body.Count)]"
    } elseif ($result.Body -is [System.Collections.IList]) {
        $shape = "list[$($result.Body.Count)]"
    } elseif ($result.Body -is [pscustomobject]) {
        $props = @($result.Body.PSObject.Properties.Name)
        $shape = "object{$($props.Count)}: $($props -join ',')"
        if ($shape.Length -gt 160) { $shape = $shape.Substring(0, 160) + '...' }
    } elseif ($null -eq $result.Body) {
        $shape = '(empty)'
    } else {
        $shape = 'non-JSON'
    }

    Write-Log ("{0,-46} {1,4}  {2}" -f $label, $(if ($status -eq 0) { 'ERR' } else { $status }), $shape) $color
    if ($result.Error) { Write-Log ("     -> " + $result.Error) 'Red' }
}

# ------------------------------------------------------------------- 1. login
$script:Log.Add('# Enotea API dump')
$script:Log.Add("# generated $(Get-Date -Format o)")
$script:Log.Add("# account $email")
$script:Log.Add('')

Write-Log 'POST /auth/login' 'Cyan'
try {
    $body = @{ email = $email; password = $password } | ConvertTo-Json -Compress
    $login = Invoke-WebRequest -Uri "$BaseUrl/auth/login" -Method POST `
        -ContentType 'application/json' -Body $body -SkipHttpErrorCheck -TimeoutSec 40
    $loginJson = $login.Content | ConvertFrom-Json -Depth 20
} catch {
    Fail "Could not reach $BaseUrl - $($_.Exception.Message)"
}

# This endpoint answers HTTP 200 even on failure; the body decides.
if (-not $loginJson.success) {
    $err = if ($loginJson.error) { $loginJson.error } else { 'unknown error' }
    Fail "Login rejected: $err"
}
$script:Token = $loginJson.token
if (-not $script:Token) { Fail 'Login succeeded but no token was returned.' }
Write-Log ("{0,-46} {1,4}  ok" -f 'POST /auth/login', [int]$login.StatusCode) 'Green'

$script:Log.Add('')
$script:Log.Add('## /auth/login')
$script:Log.Add('{"success":true,"token":"<redacted>"}')
$script:Log.Add('')

# ------------------------------------------------------- 2. chargers + tariff
Write-Log '' 'Gray'
Write-Log '--- chargers and tariffs ---' 'Cyan'

$chargersResult = Invoke-Api -Path '/chargers'
Show-Result 'GET /chargers' $chargersResult
$script:Log.Add('## /chargers'); $script:Log.Add((ConvertTo-DumpJson $chargersResult.Body)); $script:Log.Add('')

# The list endpoint returns an array, but a single-charger account can answer
# with a bare object. Normalise both.
$chargers = @()
if ($null -ne $chargersResult.Body) {
    $chargers = @($chargersResult.Body)
}

# The tariff path takes the **deviceId**, not the numeric id:
#   GET /chargers/1904/tariff      -> 404 {"error":"Charger not found"}
#   GET /chargers/ECJBP9ST/tariff  -> 200
# This loop used the numeric id, so every tariff call came back 404 and the
# dump contained no tariff data at all: no current price, no priceElements and
# no "upcoming" block. That is why the upcoming fields looked permanently empty.
foreach ($ch in $chargers) {
    $deviceId = $ch.deviceId
    if ([string]::IsNullOrWhiteSpace($deviceId)) {
        Write-Log "  ! charger has no deviceId, skipping tariff" 'Yellow'
        continue
    }
    $label = "GET /chargers/$deviceId/tariff"
    $r = Invoke-Api -Path "/chargers/$deviceId/tariff"
    Show-Result $label $r
    $script:Log.Add("## /chargers/$deviceId/tariff  (numeric id=$($ch.id))")
    $script:Log.Add((ConvertTo-DumpJson $r.Body)); $script:Log.Add('')
}

# --------------------------------------------------- 3. the remaining reads
Write-Log '' 'Gray'
Write-Log '--- account and activity ---' 'Cyan'

$reads = @(
    @{ Path = '/users/me';                  Label = 'GET /users/me' }
    @{ Path = '/user/info';                 Label = 'GET /user/info' }
    @{ Path = '/users/me/addresses/home';   Label = 'GET /users/me/addresses/home' }
    @{ Path = '/transactions/live';         Label = 'GET /transactions/live' }
    @{ Path = '/transactions/history';      Label = 'GET /transactions/history' }
    @{ Path = '/transactions/insights/daily';   Label = 'GET /transactions/insights/daily' }
    @{ Path = '/transactions/insights/monthly'; Label = 'GET /transactions/insights/monthly' }
    @{ Path = '/invoices';                  Label = 'GET /invoices' }
    @{ Path = '/rfids';                     Label = 'GET /rfids' }
    @{ Path = '/payment-methods';           Label = 'GET /payment-methods' }
    @{ Path = '/zev/live';                  Label = 'GET /zev/live' }
)

foreach ($item in $reads) {
    $r = Invoke-Api -Path $item.Path
    Show-Result $item.Label $r
    $script:Log.Add("## $($item.Path)")
    $script:Log.Add((ConvertTo-DumpJson $r.Body))
    $script:Log.Add('')
}

# ------------------------------------------------------------ 4. ZEV history
Write-Log '' 'Gray'
Write-Log '--- ZEV history (parameterised) ---' 'Cyan'

$now = Get-Date
# Portable unix seconds ( -UFormat %s does not work on Windows PowerShell ).
$epoch = [DateTimeOffset]::new($now.AddHours(-3).ToUniversalTime()).ToUnixTimeSeconds()

$zev = @(
    @{ Path = '/zev/history/hour';  Query = @{ startTimestamp = $epoch }; Label = 'GET /zev/history/hour' }
    @{ Path = '/zev/history/day';   Query = @{ date = $now.ToString('yyyy-MM-dd') };  Label = 'GET /zev/history/day' }
    @{ Path = '/zev/history/week';  Query = @{ startDate = $now.ToString('yyyy-MM-dd') }; Label = 'GET /zev/history/week' }
    @{ Path = '/zev/history/month'; Query = @{ year = $now.Year };                    Label = 'GET /zev/history/month' }
    @{ Path = '/zev/history/year';  Query = @{ year = $now.Year };                    Label = 'GET /zev/history/year' }
)

foreach ($item in $zev) {
    $r = Invoke-Api -Path $item.Path -Query $item.Query
    Show-Result $item.Label $r
    $qs = ($item.Query.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join '&'
    $script:Log.Add("## $($item.Path)?$qs")
    $script:Log.Add((ConvertTo-DumpJson $r.Body))
    $script:Log.Add('')
}

# --------------------------------------------------------------- 5. write out
$script:Log | Out-File -FilePath $Out -Encoding utf8

Write-Host ''
Write-Host ("Dump written to: $Out") -ForegroundColor Cyan
Write-Host ("Size: {0:N1} KB" -f ((Get-Item -LiteralPath $Out).Length / 1KB)) -ForegroundColor DarkGray
Write-Host ''
Write-Host 'Review it for the account email before sharing.' -ForegroundColor Yellow
