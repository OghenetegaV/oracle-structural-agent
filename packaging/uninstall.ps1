# Oracle Studio uninstaller (Start menu > Oracle Studio > Uninstall, or Apps & features). Removes the program, its
# shortcuts and its Apps & features entry. The user's projects, drawings and API key are kept unless they say
# otherwise.
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms

$Name = "Oracle Studio"
$Target = Split-Path -Parent $MyInvocation.MyCommand.Path
$Keep = @("app\projects", "app\input_dwgs", "app\.env")

function Ask($text, $buttons = "YesNo", $icon = "Question") {
    return [System.Windows.Forms.MessageBox]::Show($text, "Uninstall $Name", $buttons, $icon)
}

try {
    if ((Ask "Uninstall $Name from this computer?") -ne "Yes") { exit 0 }
    $running = Get-Process python, pythonw -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($Target, [StringComparison]::OrdinalIgnoreCase) }
    if ($running) {
        Ask "$Name is running. Close its window first, then uninstall again." "OK" "Warning" | Out-Null
        exit 1
    }
    $keepData = (Ask "Keep your projects, drawings and API key?`n`n(Yes keeps them in $Target\app, so a later install finds them again.)" "YesNoCancel")
    if ($keepData -eq "Cancel") { exit 0 }

    # shortcuts and the Apps & features entry
    $menu = Join-Path ([Environment]::GetFolderPath("Programs")) $Name
    Remove-Item -LiteralPath $menu -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath("Desktop")) "$Name.lnk") -Force -ErrorAction SilentlyContinue
    Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\OracleStudio" -Recurse -Force -ErrorAction SilentlyContinue

    # the program
    Set-Location $env:TEMP
    if ($keepData -eq "Yes") {
        Get-ChildItem -LiteralPath $Target -Force | Where-Object { $_.Name -ne "app" } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        $kept = $Keep | ForEach-Object { Split-Path $_ -Leaf }
        Get-ChildItem -LiteralPath (Join-Path $Target "app") -Force | Where-Object { $kept -notcontains $_.Name } |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        Ask "$Name is uninstalled. Your projects, drawings and API key are kept in $Target\app." "OK" "Information" | Out-Null
    }
    else {
        Remove-Item -LiteralPath $Target -Recurse -Force -ErrorAction SilentlyContinue
        Ask "$Name is uninstalled." "OK" "Information" | Out-Null
    }
    exit 0
}
catch {
    Ask "Uninstalling did not finish:`n`n$($_.Exception.Message)" "OK" "Error" | Out-Null
    exit 1
}
