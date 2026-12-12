# ColorSpeck one-line installer:  irm https://github.com/mutesonix/ColorSpeck/releases/latest/download/install-win.ps1 | iex
$ErrorActionPreference = 'Stop'
$url = 'https://github.com/mutesonix/ColorSpeck/releases/latest/download/ColorSpeck-Setup.exe'
$dst = Join-Path $env:TEMP 'ColorSpeck-Setup.exe'
Write-Host 'Downloading ColorSpeck...'
Invoke-WebRequest -Uri $url -OutFile $dst -UseBasicParsing
Start-Process -FilePath $dst
