# Oracle Studio installer (run by OracleSetup.exe). Installs for this Windows user only, in their own AppData:
# no administrator rights needed, nothing outside that folder, the Start menu, the desktop shortcut and the
# Apps & features entry is touched. Updating keeps the user's projects, drawings and API key.
param([Parameter(Mandatory = $true)][string]$Payload)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.IO.Compression.FileSystem

$Name = "Oracle Studio"
$Target = Join-Path $env:LOCALAPPDATA "Programs\Oracle Studio"
$Keep = @("app\projects", "app\input_dwgs", "app\.env")          # the user's own: never replaced or removed

function Ask($text, $buttons = "OKCancel", $icon = "Information") {
    return [System.Windows.Forms.MessageBox]::Show($text, $Name, $buttons, $icon)
}

try {
    Write-Host "Installing $Name..."
    # Studio must not be running while its files are replaced
    $running = Get-Process python, pythonw -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($Target, [StringComparison]::OrdinalIgnoreCase) }
    if ($running) {
        Ask "$Name is running. Close its window (the black Oracle Studio window), then run the setup again." "OK" "Warning" | Out-Null
        exit 1
    }

    # unpack
    $tmp = Join-Path $env:TEMP ("OracleStudioSetup-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    Write-Host "Unpacking (this takes a minute)..."
    [System.IO.Compression.ZipFile]::ExtractToDirectory($Payload, $tmp)
    $version = (Get-Content (Join-Path $tmp "VERSION.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)

    # an earlier install: set the user's own files aside, then replace the rest
    $saved = Join-Path $env:TEMP ("OracleStudioKeep-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    if (Test-Path $Target) {
        Write-Host "Updating the earlier install (your projects, drawings and API key are kept)..."
        New-Item -ItemType Directory -Force $saved | Out-Null
        foreach ($k in $Keep) {
            $p = Join-Path $Target $k
            if (Test-Path $p) {
                $dest = Join-Path $saved $k
                New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
                Move-Item -LiteralPath $p -Destination $dest
            }
        }
        Remove-Item -LiteralPath $Target -Recurse -Force
    }

    Write-Host "Copying the files..."
    New-Item -ItemType Directory -Force $Target | Out-Null
    & robocopy $tmp $Target /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying the files failed (robocopy $LASTEXITCODE)." }
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue

    if (Test-Path $saved) {
        foreach ($k in $Keep) {
            $from = Join-Path $saved $k
            if (Test-Path $from) {
                $to = Join-Path $Target $k
                if (Test-Path $to) { Remove-Item -LiteralPath $to -Recurse -Force }
                Move-Item -LiteralPath $from -Destination $to
            }
        }
        Remove-Item -LiteralPath $saved -Recurse -Force -ErrorAction SilentlyContinue
    }

    # shortcuts: Start menu (with the uninstaller) and desktop
    Write-Host "Adding the shortcuts..."
    $shell = New-Object -ComObject WScript.Shell
    $menu = Join-Path ([Environment]::GetFolderPath("Programs")) $Name
    New-Item -ItemType Directory -Force $menu | Out-Null
    function Link($path, $target, $arguments, $dir, $desc) {
        $s = $shell.CreateShortcut($path)
        $s.TargetPath = $target
        if ($arguments) { $s.Arguments = $arguments }
        $s.WorkingDirectory = $dir
        $s.IconLocation = (Join-Path $Target "oracle.ico") + ",0"
        $s.Description = $desc
        $s.Save()
    }
    $launcher = Join-Path $Target "Oracle Studio.cmd"
    Link (Join-Path $menu "$Name.lnk") $launcher $null (Join-Path $Target "app") "Open Oracle Studio"
    Link (Join-Path ([Environment]::GetFolderPath("Desktop")) "$Name.lnk") $launcher $null (Join-Path $Target "app") "Open Oracle Studio"
    $uninstall = "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $Target 'uninstall.ps1')`""
    Link (Join-Path $menu "Uninstall $Name.lnk") "powershell.exe" $uninstall $Target "Uninstall Oracle Studio"
    $guide = Join-Path $Target "app\HOW TO USE.md"
    if (Test-Path $guide) {
        $s = $shell.CreateShortcut((Join-Path $menu "How to use $Name.lnk")); $s.TargetPath = "notepad.exe"
        $s.Arguments = "`"$guide`""; $s.Save()
    }

    # Apps & features
    $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\OracleStudio"
    New-Item -Path $key -Force | Out-Null
    $size = [int]((Get-ChildItem $Target -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
    $values = @{ DisplayName = $Name; DisplayVersion = "$version"; Publisher = "Oracle"; InstallLocation = $Target;
                 DisplayIcon = (Join-Path $Target "oracle.ico"); UninstallString = "powershell.exe $uninstall" }
    foreach ($v in $values.GetEnumerator()) { New-ItemProperty -Path $key -Name $v.Key -Value $v.Value -Force | Out-Null }
    New-ItemProperty -Path $key -Name NoModify -Value 1 -PropertyType DWord -Force | Out-Null
    New-ItemProperty -Path $key -Name NoRepair -Value 1 -PropertyType DWord -Force | Out-Null
    New-ItemProperty -Path $key -Name EstimatedSize -Value $size -PropertyType DWord -Force | Out-Null

    # what else Oracle needs on this computer
    $missing = @()
    $oda = Get-ChildItem "C:\Program Files\ODA\ODAFileConverter*\ODAFileConverter.exe", "C:\Program Files (x86)\ODA\ODAFileConverter*\ODAFileConverter.exe" -ErrorAction SilentlyContinue
    if (-not $oda) { $missing += "- ODA File Converter (free), to read DWG drawings: https://www.opendesign.com/guestfiles/oda_file_converter" }
    $staad = Get-ChildItem "C:\SProV8i*\STAAD\Staadpro.exe", "C:\Program Files\Bentley\Engineering\STAAD.Pro*\STAAD\Staadpro.exe", "C:\Program Files (x86)\Bentley\Engineering\STAAD.Pro*\STAAD\Staadpro.exe" -ErrorAction SilentlyContinue
    if (-not $staad) { $missing += "- STAAD.Pro (licensed, from Bentley), for the analysis and design" }
    $note = "Oracle Studio $version is installed.`n`nThe first time it opens it asks for your Anthropic API key (console.anthropic.com); it stays on this computer."
    if ($missing.Count) { $note += "`n`nAlso install, if you have not:`n" + ($missing -join "`n") }
    $note += "`n`nOpen Oracle Studio now?"
    if ((Ask $note "YesNo" "Information") -eq "Yes") {
        Start-Process -FilePath $launcher -WorkingDirectory (Join-Path $Target "app")
    }
    exit 0
}
catch {
    Ask "Oracle Studio could not be installed:`n`n$($_.Exception.Message)" "OK" "Error" | Out-Null
    exit 1
}
