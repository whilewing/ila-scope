param(
  [Parameter(Mandatory=$true)][string]$LauncherPath,
  [string]$ReportPath = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$validation = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\docs\validation'))
if (-not $ReportPath) { $ReportPath = Join-Path $validation '20261019-windows-launcher.json' }
$root = Join-Path $validation ('launcher_smoke_' + [guid]::NewGuid().ToString('N'))
$stage = Join-Path $root 'package with spaces'
$checks = [ordered]@{}
$report = [ordered]@{status='FAIL_HOST_LAUNCHER'; hardware='NOT_RUN'; checks=$checks; source_sha256=''; runs=@(); error=$null}
$oldTemp=$env:TEMP; $oldTmp=$env:TMP
try {
  New-Item -ItemType Directory -Path $root | Out-Null
  New-Item -ItemType Directory -Path $stage | Out-Null
  New-Item -ItemType Directory -Path (Join-Path $root 'compiler_temp') | Out-Null
  $env:TEMP=Join-Path $root 'compiler_temp'; $env:TMP=$env:TEMP
  $launcher = Join-Path $stage 'Start_ILA_Scope.cmd'
  Copy-Item -LiteralPath $LauncherPath -Destination $launcher
  $bytes=[IO.File]::ReadAllBytes($launcher)
  $checks.ascii_no_bom=(@($bytes | Where-Object { $_ -gt 127 }).Count -eq 0)
  $text=[Text.Encoding]::ASCII.GetString($bytes)
  $checks.crlf_only=(-not $text.Replace("`r`n",'').Contains("`n"))
  $report.source_sha256=(Get-FileHash -Algorithm SHA256 -LiteralPath $launcher).Hash.ToLowerInvariant()
  $vendor=Join-Path $root 'Vendor Suite path\bin'
  New-Item -ItemType Directory -Force -Path $vendor | Out-Null
  $vendor=Join-Path $vendor 'vivado.bat'
  $invoked=Join-Path $root 'VENDOR_MUST_NOT_RUN.txt'
  [IO.File]::WriteAllText($vendor, ('@echo off' + "`r`n" + 'echo unexpected > "' + $invoked + '"' + "`r`nexit /b 99`r`n"), [Text.Encoding]::ASCII)
  $code=@'
using System;
using System.IO;
public static class LauncherArgumentRecorder {
    public static void Main(string[] args) {
        File.WriteAllLines(Environment.GetEnvironmentVariable("ILA_FIXTURE_ARGUMENTS"), args);
    }
}
'@
  Add-Type -TypeDefinition $code -OutputAssembly (Join-Path $stage 'ILA_Scope.exe') -OutputType WindowsApplication
  $config=Join-Path $stage 'config\vivado_path.txt'
  $expected=@('--profile',(Join-Path $stage 'profiles\ila_profile.yaml'),'--csv',(Join-Path $stage 'work\live.csv'),'--workdir',(Join-Path $stage 'work'),'--remember-profile','--vivado-bat',$vendor,'--port','8791')
  foreach($run in @('first_run','remembered_run')) {
    $capture=Join-Path $root ($run+'.args.txt')
    $psi=New-Object Diagnostics.ProcessStartInfo
    $psi.FileName=Join-Path $env:SystemRoot 'System32\cmd.exe'
    $psi.Arguments='/d /s /c ""'+$launcher+'""'
    $psi.WorkingDirectory=$root
    $psi.UseShellExecute=$false
    $psi.CreateNoWindow=$true
    $psi.RedirectStandardInput=$true
    $psi.RedirectStandardOutput=$true
    $psi.RedirectStandardError=$true
    $psi.EnvironmentVariables['PATH']=(Join-Path $env:SystemRoot 'System32')+';'+$env:SystemRoot
    $psi.EnvironmentVariables['ILA_FIXTURE_ARGUMENTS']=$capture
    $proc=New-Object Diagnostics.Process
    $proc.StartInfo=$psi
    try {
      if(-not $proc.Start()){throw 'Launcher fixture did not start'}
      if($run -eq 'first_run'){$proc.StandardInput.WriteLine('"'+$vendor+'"')}
      $proc.StandardInput.Close()
      if(-not $proc.WaitForExit(15000)){throw 'Launcher exceeded its bounded timeout'}
      $stdout=$proc.StandardOutput.ReadToEnd(); $stderr=$proc.StandardError.ReadToEnd()
      if($proc.ExitCode -ne 0){throw "Launcher exit $($proc.ExitCode): $stdout $stderr"}
      $deadline=[DateTime]::UtcNow.AddSeconds(5)
      while((-not (Test-Path -LiteralPath $capture)) -and [DateTime]::UtcNow -lt $deadline){Start-Sleep -Milliseconds 50}
      if(-not (Test-Path -LiteralPath $capture)){throw 'The intercepted EXE was not invoked'}
      $actual=[IO.File]::ReadAllLines($capture)
      if($actual.Length -ne $expected.Length){throw 'Launcher argument count mismatch'}
      for($i=0;$i -lt $expected.Length;$i++){
        if($actual[$i] -cne $expected[$i]){throw "Argument $i mismatch: [$($actual[$i])] expected [$($expected[$i])]"}
      }
      $persisted=[IO.File]::ReadAllText($config).Trim().Trim('"')
      if($persisted -cne $vendor){throw 'Persisted vendor path lost spaces or changed'}
      $checks[($run+'_arguments_exact')]=$true
      $checks[($run+'_local_path_persisted')]=$true
      $checks[($run+'_prompt_correct')]=(($run -eq 'first_run') -eq $stdout.Contains('Configure Vivado for this computer.'))
      $report.runs+=@{run=$run; exit_code=$proc.ExitCode; arguments=$actual; prompted=$stdout.Contains('Configure Vivado for this computer.')}
    } finally {
      if(-not $proc.HasExited){$proc.Kill();$proc.WaitForExit(5000)|Out-Null}
      $proc.Dispose()
    }
  }
  $checks.vendor_never_invoked=(-not (Test-Path -LiteralPath $invoked))
  $checks.system_only_path=$true
  if(@($checks.Values | Where-Object { -not $_ }).Count -ne 0){throw 'A launcher acceptance check failed'}
  $report.status='PASS_HOST_LAUNCHER'
} catch {
  $report.error=$_.Exception.Message
} finally {
  $env:TEMP=$oldTemp; $env:TMP=$oldTmp
  if(Test-Path -LiteralPath $root){Remove-Item -LiteralPath $root -Recurse -Force}
  $report.cleanup_complete=(-not (Test-Path -LiteralPath $root))
  if(-not $report.cleanup_complete){$report.status='FAIL_HOST_LAUNCHER'}
  [IO.File]::WriteAllText($ReportPath,($report | ConvertTo-Json -Depth 8),[Text.UTF8Encoding]::new($false))
}
Write-Output ($report | ConvertTo-Json -Depth 8 -Compress)
if($report.status -ne 'PASS_HOST_LAUNCHER'){exit 1}
