# Removes Odin from Windows, for "Installed apps" in the settings. What it kept for the user stays: %LOCALAPPDATA%\Odin.
$ours = { Get-Process | Where-Object Path -like "$PSScriptRoot\*" }
# A window that is open closes as if the user had done that.
& $ours | ForEach-Object { $null = $_.CloseMainWindow() }
foreach ($i in 1..50) { if (-not (& $ours)) { break }; Start-Sleep -Milliseconds 100 }
& $ours | Stop-Process -Force
Start-Sleep -Milliseconds 300
Remove-Item "$([Environment]::GetFolderPath('Programs'))\Odin.lnk"
'Classes\OdinPage', 'Classes\AppUserModelId\Odin', 'Clients\StartMenuInternet\Odin', 'Microsoft\Windows\CurrentVersion\Uninstall\Odin' | ForEach-Object { Remove-Item "HKCU:\Software\$_" -Recurse -ErrorAction SilentlyContinue }
Remove-ItemProperty HKCU:\Software\RegisteredApplications Odin
$path = (Get-Item HKCU:\Environment).GetValue('Path', '', 'DoNotExpandEnvironmentNames') -split ';' -ne $PSScriptRoot -join ';'
Set-ItemProperty HKCU:\Environment Path $path -Type ExpandString
[Environment]::SetEnvironmentVariable('ODIN_NEWS', [NullString]::Value, 'User')
Remove-Item $PSScriptRoot -Recurse -Force
"Odin is gone. Bookmarks, passwords and the like are still in $env:LOCALAPPDATA\Odin."
Start-Sleep 3
