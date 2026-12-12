param([string]$PackageDir = '', [string]$ExpectedVersion = '0.2.2')
$ErrorActionPreference = 'Stop'
function Find-OwnedBase([System.Diagnostics.Process]$Owned, [int]$PreferredPort) {
  $deadline = [DateTime]::UtcNow.AddSeconds(20)
  while ([DateTime]::UtcNow -lt $deadline) {
    if ($Owned.HasExited) {
      throw "Packaged app exited $($Owned.ExitCode). stdout=$($Owned.StandardOutput.ReadToEnd()) stderr=$($Owned.StandardError.ReadToEnd())"
    }
    foreach ($candidate in $PreferredPort..([Math]::Min(65535, $PreferredPort + 10))) {
      try {
        $url = "http://127.0.0.1:$candidate"
        $identity = Invoke-RestMethod -Uri "$url/api/instance" -TimeoutSec 1
        if ($identity.pid -eq $Owned.Id -and $identity.version -eq $ExpectedVersion -and $identity.port -eq $candidate) { return $url }
      } catch { }
      if ([DateTime]::UtcNow -ge $deadline) { break }
    }
    Start-Sleep -Milliseconds 100
  }
  throw 'No version/PID-matched test instance within 20 seconds; no writes were attempted'
}
if ([string]::IsNullOrWhiteSpace($PackageDir)) {
  $pkg = Join-Path $PSScriptRoot '..\..\dist\ILA_Scope'
} else {
  $pkg = $PackageDir
}
$pkg = [System.IO.Path]::GetFullPath($pkg)
$exe = Join-Path $pkg 'ILA_Scope.exe'
$profileSource = Join-Path $pkg 'profiles/ila_profile.yaml'
$launcher = Join-Path $pkg 'Start_ILA_Scope.cmd'
$work = Join-Path (Join-Path $PSScriptRoot "..\..\docs\validation") ("package_smoke_" + [guid]::NewGuid().ToString('N'))
$work = [System.IO.Path]::GetFullPath($work)
$runtime = Join-Path $work "runtime"
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$listener.Start()
$port = $listener.LocalEndpoint.Port
$listener.Stop()
$usedPorts = [System.Collections.Generic.HashSet[int]]::new()
if (-not (Test-Path -LiteralPath $exe)) { throw "Missing executable: $exe" }
if (-not (Test-Path -LiteralPath $profileSource)) { throw "Missing profile: $profileSource" }
if (-not (Test-Path -LiteralPath $launcher)) { throw "Missing launcher: $launcher" }
$launcherText = [System.IO.File]::ReadAllText($launcher).Replace([string][char]92, '/')
if (-not $launcherText.Contains('vivado_path.txt') -or -not $launcherText.Contains('--vivado-bat') -or -not $launcherText.Contains('set /p')) { throw 'Launcher does not prompt for and pass a customer-local Vivado path' }
if ($launcherText.Contains('D:/Xilinx/Vivado/2019.1/bin/vivado.bat')) { throw 'Launcher still contains the developer Vivado path' }
if (Test-Path -LiteralPath (Join-Path $pkg 'config/vivado_path.txt')) { throw 'A machine-local Vivado path must not be included in the distributable package' }
New-Item -ItemType Directory -Force -Path $work | Out-Null
$profile = Join-Path $work 'profile.yaml'
Copy-Item -LiteralPath $profileSource -Destination $profile
# Hold an exclusive, NON-LISTENING loopback socket for the offline health probe.
# The fixture cannot contact a real hw_server or reuse an unrelated listener.
$offlineGuard = [Net.Sockets.Socket]::new([Net.Sockets.AddressFamily]::InterNetwork, [Net.Sockets.SocketType]::Stream, [Net.Sockets.ProtocolType]::Tcp)
$offlineGuard.ExclusiveAddressUse = $true
$offlineGuard.Bind([Net.IPEndPoint]::new([Net.IPAddress]::Loopback, 0))
$offlineHwPort = $offlineGuard.LocalEndPoint.Port
[IO.File]::WriteAllText($profile, ([IO.File]::ReadAllText($profile) + "`nhw_url: '127.0.0.1:$offlineHwPort'`n"), [Text.UTF8Encoding]::new($false))
Write-Output "OFFLINE_HW_URL=127.0.0.1:$offlineHwPort (test-owned non-listening socket; no hardware)"
$csv = Join-Path $work 'fixture.csv'
$lines = [System.Collections.Generic.List[string]]::new()
$lines.Add('Sample in Buffer,data_i[15:0],data_q[15:0]')
$lines.Add('unsigned,unsigned,unsigned')
for ($k = 0; $k -lt 512; $k++) {
  $iv = [int](12000 * [Math]::Sin(2.0 * [Math]::PI * $k / 32.0))
  $qv = [int](12000 * [Math]::Cos(2.0 * [Math]::PI * $k / 32.0))
  $ih = ($iv -band 0xffff).ToString('x4')
  $qh = ($qv -band 0xffff).ToString('x4')
  $lines.Add("$k,$ih,$qh")
}
[System.IO.File]::WriteAllLines($csv, $lines, [System.Text.UTF8Encoding]::new($false))
$psi = [System.Diagnostics.ProcessStartInfo]::new()
$psi.FileName = $exe
$psi.Arguments = "--profile `"$profile`" --csv `"$csv`" --offline-csv --workdir `"$runtime`" --remember-profile --port $port --no-browser"
$psi.WorkingDirectory = $work
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.EnvironmentVariables['PATH'] = 'C:\Windows\System32;C:\Windows'
$process = [System.Diagnostics.Process]::new()
$process.StartInfo = $psi
if (-not $process.Start()) { throw 'Failed to start packaged executable' }
try {
  $base = Find-OwnedBase $process $port
  $activePort = ([uri]$base).Port
  [void]$usedPorts.Add($activePort)
  $r = Invoke-WebRequest -UseBasicParsing -Uri "$base/" -TimeoutSec 2
  if ($r.StatusCode -ne 200 -or $r.Headers['X-ILA-Scope-Pid'] -ne [string]$process.Id) { throw 'Home page is not from the owned test process' }
  if (-not $r.Content.Contains('id="serverAddress"') -or -not $r.Content.Contains("v$ExpectedVersion")) { throw 'Page lacks visible version/address identity' }
  if (-not $r.Content.Contains('saveAsBtn') -or -not $r.Content.Contains('openProfileBtn') -or -not $r.Content.Contains('autoYBtn')) { throw 'Packaged page is missing the requested new controls' }
  if (-not $r.Content.Contains('healthSummary') -or -not $r.Content.Contains('showSkipped') -or -not $r.Content.Contains('resumeAutoBtn')) { throw 'Packaged page is missing the health/refresh controls' }
  if ($r.Content.Contains('importProfileFile')) { throw 'Packaged page still has the removed import control' }
  if (-not $r.Content.Contains('ila_name')) { throw 'Profile page does not expose the ILA core name field' }
  $health = Invoke-RestMethod -Uri "$base/api/health" -TimeoutSec 10
  [IO.File]::WriteAllText((Join-Path $PSScriptRoot '..\..\docs\validation\gate5-smoke-health.json'), ($health | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
  if ($health.overall -notin @('ok','warn','fail')) { throw "Unexpected health response: $($health | ConvertTo-Json -Depth 6)" }
  $prof = Invoke-RestMethod -Uri "$base/api/profile" -TimeoutSec 10
  if (-not $prof.profile.name) { throw 'Profile API returned no profile name' }
  if ($prof.profile_path -ne $profile) { throw 'Wrong test instance; refusing to mutate any Profile' }
  if ($prof.profile.ila_name -ne 'hw_ila_1') { throw "Profile API returned unexpected ILA core name: $($prof.profile.ila_name)" }
  $retainedCsvHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $csv).Hash
  $updated = Invoke-RestMethod -Method Post -Uri "$base/api/profile" -ContentType 'application/x-www-form-urlencoded' -Body 'ila_name=hw_ila_2&ila_sample_rate_hz=384000000&decimation=2&points=512' -TimeoutSec 10
  if (-not $updated.ok -or $updated.profile.ila_name -ne 'hw_ila_2') { throw "Profile save did not select hw_ila_2: $($updated | ConvertTo-Json -Depth 5)" }
  $prof = Invoke-RestMethod -Uri "$base/api/profile" -TimeoutSec 10
  if ($prof.profile.ila_name -ne 'hw_ila_2') { throw 'Saved ILA core name did not persist across profile reload' }
  # A changed core/rate invalidates the retained CSV even in this offline
  # session. Do not start hardware: explicitly reopen it on the relaunch below.
  $waitingCode = 0
  $waiting = $null
  try { Invoke-RestMethod -Uri "$base/api/status" -TimeoutSec 10 | Out-Null }
  catch {
    if (-not $_.Exception.Response) { throw }
    $waitingCode = [int]$_.Exception.Response.StatusCode
    if ($waitingCode -ne 409) { throw }
    $errorBody = $_.ErrorDetails.Message
    if (-not $errorBody) {
      $reader = [IO.StreamReader]::new($_.Exception.Response.GetResponseStream())
      try { $errorBody = $reader.ReadToEnd() } finally { $reader.Dispose() }
    }
    $waiting = $errorBody | ConvertFrom-Json
  }
  if ($waitingCode -ne 409 -or $waiting.frame_state -ne 'waiting_new_project_frame' -or $waiting.ok -ne $false) { throw 'Changed source did not reject the retained CSV' }
  if ((Get-FileHash -Algorithm SHA256 -LiteralPath $csv).Hash -ne $retainedCsvHash) { throw 'Project switch modified the retained CSV' }
  Write-Output "PROJECT_SWITCH_WAIT=PASS HTTP=409 retained_csv=unchanged"
  $custom = Join-Path $work ("custom " + [char]0x4e2d + [char]0x6587 + ".yaml")
  $saveBody = "path=" + [uri]::EscapeDataString($custom)
  $saved = Invoke-RestMethod -Method Post -Uri "$base/api/profile/save-as" -ContentType "application/x-www-form-urlencoded" -Body $saveBody -TimeoutSec 10
  if ($saved.profile_path -ne $custom -or -not (Test-Path -LiteralPath $custom)) { throw "Unicode save-as failed" }
  $prof = Invoke-RestMethod -Uri "$base/api/profile" -TimeoutSec 10
  if ($prof.profile_path -ne $custom) { throw "Selected profile did not persist" }
  Write-Output "PROFILE_UNICODE_SAVE_AS=PASS"
  $process.Kill()
  $process.WaitForExit(10000) | Out-Null
  $process.Dispose()
  $process = [System.Diagnostics.Process]::new()
  $process.StartInfo = $psi
  if (-not $process.Start()) { throw 'Failed to restart packaged executable' }
  $base = Find-OwnedBase $process $port
  [void]$usedPorts.Add(([uri]$base).Port)
  $remembered = Invoke-RestMethod -Uri "$base/api/profile" -TimeoutSec 2
  if (-not $remembered -or $remembered.profile_path -ne $custom) { throw 'Remembered profile was not restored on relaunch' }
  if ($remembered.profile.ila_name -ne 'hw_ila_2') { throw 'Saved ILA core name was not restored on relaunch' }
  Write-Output "PROFILE_RELAUNCH_MEMORY=PASS"
  # --offline-csv deliberately selects this export in a new process with the
  # remembered Profile. This does not authorize unknown live provenance.
  $status = Invoke-RestMethod -Uri "$base/api/status" -TimeoutSec 10
  if ($status.sample_count -ne 256) { throw "Expected 256 analyzed samples, got $($status.sample_count)" }
  if ($status.fs_hz -ne 192000000 -or $status.ila_sample_rate_hz -ne 384000000) { throw "Raw/D rate semantics failed" }
  Write-Output "RATE_RAW_DIV_D=PASS raw=384000000 D=2 fs=192000000"
  $plot = Invoke-WebRequest -UseBasicParsing -Uri "$base/spectrum.png?yscale=manual&ymin=-220&ymax=10" -TimeoutSec 20
  if ($plot.StatusCode -ne 200 -or $plot.RawContentLength -lt 1000) { throw "Spectrum PNG failed: status=$($plot.StatusCode), bytes=$($plot.RawContentLength)" }
  $pngBytes = $plot.RawContentStream.ToArray()
  if ($pngBytes.Length -lt 8 -or [BitConverter]::ToString($pngBytes[0..7]) -ne "89-50-4E-47-0D-0A-1A-0A") { throw "Response is not a real PNG" }
  Write-Output "PNG_SIGNATURE=PASS"
  Remove-Item -LiteralPath $csv -Force
  $statusCode = 0
  try { Invoke-WebRequest -UseBasicParsing -Uri "$base/api/status" -TimeoutSec 10 | Out-Null }
  catch { $statusCode = [int]$_.Exception.Response.StatusCode }
  if ($statusCode -ne 404) { throw "Missing-CSV API should return 404, got $statusCode" }
  Write-Output "PACKAGED_EXE_START=PASS"
  Write-Output "SYSTEM_PYTHON_ON_PATH=NO"
  Write-Output "HOME_HTTP=200"
  Write-Output "HEALTH_API=PASS overall=$($health.overall)"
  Write-Output "PROFILE_API=PASS name=$($prof.profile.name)"
  Write-Output "ILA_NAME_FIELD=PASS core=$($prof.profile.ila_name)"
  Write-Output "ANALYSIS_API=PASS samples=$($status.sample_count)"
  Write-Output "SPECTRUM_PNG=PASS bytes=$($plot.RawContentLength)"
  Write-Output "MISSING_CSV=PASS HTTP=$statusCode"
  Write-Output 'CAPTURE=NOT_RUN (smoke test does not invoke Vivado or JTAG)'
}
finally {
  if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit(10000) | Out-Null }
  $process.Dispose()
  $offlineGuard.Dispose()
  foreach ($used in $usedPorts) {
    $client = [Net.Sockets.TcpClient]::new()
    $stillListening = $false
    try { $client.Connect("127.0.0.1", $used); $stillListening = $true } catch { } finally { $client.Dispose() }
    if ($stillListening) { throw "Test listener remains on $used after owned EXE exit; no other process was stopped" }
  }
  Write-Output "TEST_LISTENER_CLOSED=PASS"
  if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
}
