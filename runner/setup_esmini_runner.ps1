# One-time setup of the esmini runner on the developer's PC. Afterwards it starts by itself at every Windows sign-in.
#   powershell -ExecutionPolicy Bypass -File runner\setup_esmini_runner.ps1            ask for the server and token, start now and at sign-in
#   powershell -ExecutionPolicy Bypass -File runner\setup_esmini_runner.ps1 -Remove    stop it and take it out of sign-in
param([switch]$Remove, [string]$Api, [switch]$NoStartup)
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$EnvFile = Join-Path $Here "esmini.env.local"
# handoff-esmini://start is what the page opens when the runner is off. It passes nothing on: whatever a page
# puts in the link, Windows only runs the start script, with the server saved here.
$Protocol = "HKCU:\Software\Classes\handoff-esmini"
$Shortcut = Join-Path ([Environment]::GetFolderPath("Startup")) "handoff-esmini-runner.lnk"

if ($Remove) {
    if (Test-Path $Shortcut) { Remove-Item $Shortcut }
    if (Test-Path $Protocol) { Remove-Item $Protocol -Recurse }
    & (Join-Path $Here "stop_esmini_runner.ps1")
    "자동 시작을 해제했어요. 설정 파일은 남아 있어요: $EnvFile"
    return
}

# Keep what an earlier setup wrote; pressing Enter reuses it.
$Old = @{}
if (Test-Path $EnvFile) { foreach ($line in Get-Content $EnvFile -Encoding UTF8) { if ($line -match '^\s*([A-Z_]+)\s*=\s*(.*?)\s*$') { $Old[$Matches[1]] = $Matches[2] } } }

if (-not $Api) {
    $hint = if ($Old.HANDOFF_API) { " (Enter = $($Old.HANDOFF_API))" } else { "" }
    $Api = Read-Host "케이스 페이지 주소를 붙여 넣으세요$hint"
    if (-not $Api) { $Api = $Old.HANDOFF_API }
}
if ($Api -notmatch '^https?://') { throw "주소는 http:// 또는 https:// 로 시작해야 해요" }
$Api = ([Uri]$Api.Trim()).GetLeftPart([UriPartial]::Authority)   # a page address is fine, only the server part is used

$Token = $env:HANDOFF_RUNNER_TOKEN
if (-not $Token) {
    $hint = if ($Old.HANDOFF_RUNNER_TOKEN) { " (Enter = 저장된 토큰)" } else { "" }
    $Token = (New-Object Net.NetworkCredential("", (Read-Host "실행기 토큰 (화면에 안 보여요)$hint" -AsSecureString))).Password.Trim()
    if (-not $Token) { $Token = $Old.HANDOFF_RUNNER_TOKEN }
}
if (-not $Token) { throw "실행기 토큰이 필요해요. 서버를 배포한 사람에게 받아 주세요." }

$Lib = @($env:ESMINI_LIB_PATH, $Old.ESMINI_LIB_PATH, (Join-Path $HOME "tools\esmini-demo\bin\esminiLib.dll")) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $Lib) { $Lib = Read-Host "esminiLib.dll 경로" }
if (-not $Lib -or -not (Test-Path $Lib)) { throw "esminiLib.dll을 찾지 못했어요: $Lib" }

# Ask the server before saving, so a wrong address or token shows here and not as an endless wait on the page.
$body = @{ runner_id = "$($env:COMPUTERNAME.ToLower())-esmini"; name = "setup"; info = @{} } | ConvertTo-Json
try {
    Invoke-RestMethod "$Api/v1/esmini-runner/heartbeat" -Method Post -ContentType "application/json" -Headers @{ Authorization = "Bearer $Token" } -Body $body -TimeoutSec 15 | Out-Null
} catch {
    $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
    $why = switch ($code) {
        401 { "토큰이 서버와 달라요" }
        503 { "서버에 실행기 토큰이 설정되지 않았어요. 배포한 사람이 TF_VAR_runner_token을 넣고 다시 배포해야 해요" }
        404 { "서버가 esmini 실행기를 모르는 옛 버전이에요. 다시 배포해야 해요" }
        403 { "서버가 접속을 막았어요. 배포한 사람에게 내 IP가 허용돼 있는지 확인해 주세요" }
        0   { "서버에 연결하지 못했어요: $($_.Exception.Message)" }
        default { "서버 응답 $code" }
    }
    throw "$Api : $why"
}

$name = if ($Old.RUNNER_NAME) { $Old.RUNNER_NAME } else { "개발자 PC" }
[IO.File]::WriteAllLines($EnvFile, @("HANDOFF_API=$Api", "HANDOFF_RUNNER_TOKEN=$Token", "ESMINI_LIB_PATH=$Lib", "RUNNER_NAME=$name"), (New-Object Text.UTF8Encoding($false)))

if (-not $NoStartup) {
    New-Item "$Protocol\shell\open\command" -Force | Out-Null
    Set-Item $Protocol "URL:esmini runner"
    New-ItemProperty $Protocol -Name "URL Protocol" -Value "" -Force | Out-Null
    Set-Item "$Protocol\shell\open\command" "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $Here 'start_esmini_runner.ps1')`""
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($Shortcut)
    $link.TargetPath = "powershell.exe"
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $Here 'start_esmini_runner.ps1')`""
    $link.WorkingDirectory = Split-Path $Here
    $link.WindowStyle = 7
    $link.Save()
}
& (Join-Path $Here "stop_esmini_runner.ps1") | Out-Null   # an older one would keep the old settings
& (Join-Path $Here "start_esmini_runner.ps1")
if ($NoStartup) { "연결됐어요: $Api" } else { "연결됐어요: $Api · Windows에 로그인할 때 자동으로 켜지고, 꺼져 있으면 케이스 화면의 버튼이 켜요" }
