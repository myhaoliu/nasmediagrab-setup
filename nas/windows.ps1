# Started by "Set Up NAS.cmd" and "Remove MediaGrab.cmd". Does on Windows what "Set Up NAS.command" does on a Mac.
# Your password goes straight to the NAS; it is not saved anywhere. Plain characters only: Windows PowerShell 5 reads it so.
param([string]$Task = "install")

$folder = Split-Path -Parent $PSScriptRoot
$addressFile = Join-Path $folder "nas-address.txt"
$options = @("-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10")
function Stop-Here([string[]]$lines) { Write-Host ""; $lines | ForEach-Object { Write-Host $_ }; exit 1 }
function New-Code { [guid]::NewGuid().ToString("N") }

foreach ($tool in "ssh", "tar", "curl") {
  if (-not (Get-Command $tool -CommandType Application -ErrorAction SilentlyContinue)) {
    Stop-Here "Windows is missing '$tool'.", "In Settings, search for Optional features and add OpenSSH Client. It needs Windows 10 version 1803 or newer."
  }
}

function Read-Address {
  Write-Host ""
  Write-Host "What do you type in your browser to open your NAS? For example: 192.168.1.20 or mynas.local"
  $address = "$(Read-Host "NAS address")" -replace "\s", "" -replace "^[a-zA-Z]+://", "" -replace "[/:].*", ""
  $name = "$(Read-Host "Your sign-in name on the NAS (an administrator)")".Trim()
  "$name@$address"
}

Write-Host "Step 1 of 3: connecting to your NAS"
$nas = if (Test-Path $addressFile) { (Get-Content $addressFile -TotalCount 1).Trim() } else { "" }
if (-not $nas) { $nas = Read-Address }

# The setup page's address holds a one-time code. Making it here saves typing the password once more to ask for it.
$code = New-Code
$kit = "/tmp/mediagrab-$(New-Code)"
$work = Join-Path ([IO.Path]::GetTempPath()) "mediagrab-$(New-Code)"
New-Item -ItemType Directory $work | Out-Null
try {
  [IO.File]::WriteAllText((Join-Path $work "code.txt"), "$code`n")
  $packed = Join-Path $work "kit.tgz"
  $files = "compose.yaml", "install.sh", "uninstall.sh", "away/away.py", "setup/server.py", "setup/tools.py", "setup/library.py", "setup/jellyfin.py", "setup/qrcodegen.py", "setup/page.html", "setup/links.json"
  & tar -czf $packed -C (Join-Path $folder "nas") @files -C $work code.txt
  if ($LASTEXITCODE -ne 0) { Stop-Here "Could not pack the setup files. Unzip the whole download first, then try again." }
  # As text, because Windows PowerShell changes other bytes on their way into a program.
  $text = [Convert]::ToBase64String([IO.File]::ReadAllBytes($packed), "InsertLineBreaks")

  while ($true) {
    Write-Host ""
    Read-Host "Press Enter when you are ready to type the NAS password for $nas" | Out-Null
    Write-Host "Type the password and press Enter. Nothing appears while you type; that is normal."
    $text | & ssh @options $nas "umask 077; mkdir $kit && base64 -di | tar -xzf - -C $kit"
    if ($LASTEXITCODE -eq 0) { break }
    Write-Host ""
    Write-Host "Could not sign in to $nas. Check these three:"
    Write-Host "  1. In DSM, Control Panel > Terminal & SNMP: Enable SSH service is ticked."
    Write-Host "  2. The address and name are right, and the name is an administrator."
    Write-Host "  3. This computer is on the same network as the NAS."
    if ((Read-Host "Press Enter to try again, or type n and Enter for another address or name") -match "^[Nn]") { $nas = Read-Address }
    $kit = "/tmp/mediagrab-$(New-Code)"
  }
} finally { Remove-Item -Recurse -Force $work }
[IO.File]::WriteAllText($addressFile, "$nas`n")

Write-Host ""
$script = if ($Task -eq "remove") { "uninstall.sh" } else { "install.sh" }
Write-Host $(if ($Task -eq "remove") { "Step 2 of 3: removing" } else { "Step 2 of 3: installing" })
Write-Host "The NAS asks for the same password twice more."
Write-Host ""
& ssh @options -t $nas "sudo -p 'NAS password: ' bash $kit/$script; result=`$?; rm -rf $kit; exit `$result"
if ($LASTEXITCODE -ne 0) { Stop-Here "It did not finish. What to do is just above. It is safe to run this again." }
if ($Task -eq "remove") { exit 0 }

Write-Host ""
Write-Host "Step 3 of 3: opening the setup page in your browser"
$curl = (Get-Command curl -CommandType Application | Select-Object -First 1).Source # plain "curl" means something else in PowerShell
$machine = $nas.Substring($nas.LastIndexOf("@") + 1)
foreach ($port in 8099..8109) { # the installer takes the next free one if 8099 is in use
  $link = "http://${machine}:$port/$code/"
  & $curl -fsS -m 5 -o $(if ($env:OS -eq "Windows_NT") { "NUL" } else { "/dev/null" }) $link 2>$null
  if ($LASTEXITCODE -eq 0) {
    if ($env:OPEN_WITH) { & $env:OPEN_WITH $link } else { Start-Process $link }
    Write-Host "You can close this window."
    exit 0
  }
}
Stop-Here "The tools are installed, but this computer cannot open the setup page. Try the address above in your browser.",
  "If that fails too, the NAS firewall may be blocking it. In DSM: Control Panel > Security > Firewall > Edit Rules,",
  "allow port 8099 from your home network, then run this again."
