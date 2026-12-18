# Xem màn hình kiosk của tủ thật (CAB-TU01) theo thời gian thực, ở đâu cũng được — để chia sẻ trong Meet / Zoom / Teams.
# Bấm đúp Xem-man-hinh-tu.cmd: mở link https://api.locker-drone.tech/man-hinh-tu01/ trong trình duyệt (chỉ xem,
# không mật khẩu, không cài gì). Lần đầu tạo lối tắt "Màn hình tủ CAB-TU01" trên Desktop (mở thẳng link).
# Link chưa lên mà máy này có khoá SSH vào Pi và đang cùng mạng với tủ ⇒ tự cài phía Pi (scripts/pi-vnc-chi-xem.sh).
# Repo công khai: không ghi mật khẩu, khoá hay IP riêng vào đây.
param([string]$PiHost = '')

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch { }
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$TenTu = 'CAB-TU01'
$Link = 'https://api.locker-drone.tech/man-hinh-tu01/'
$PiUser = 'lockr'
$ThuMucRieng = Join-Path $env:LOCALAPPDATA 'LockR\xem-man-hinh-tu'
$FileDiaChi = Join-Path $ThuMucRieng 'dia-chi.txt'           # địa chỉ Pi lần trước cài được
$FileDiaChiThem = Join-Path $ThuMucRieng 'dia-chi-them.txt'  # tuỳ chọn: mỗi dòng một địa chỉ Pi thử thêm
$FileDaTaoLoiTat = Join-Path $ThuMucRieng 'da-tao-loi-tat.txt'
$FilePiScript = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\scripts\pi-vnc-chi-xem.sh'))
New-Item -ItemType Directory -Force -Path $ThuMucRieng | Out-Null
$Host.UI.RawUI.WindowTitle = "Màn hình tủ $TenTu"

# Mã HTTP của trang xem: 200 = đang phát, 503 = tủ tắt / chưa nối máy chủ, 0 = không tới được máy chủ.
function Get-MaLink {
  try {
    return [int](Invoke-WebRequest -Uri "${Link}vnc.html" -UseBasicParsing -TimeoutSec 10 -Method Head).StatusCode
  } catch {
    if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
    return 0
  }
}

function Test-Cong([string]$h, [int]$port, [int]$choMs) {
  $c = New-Object Net.Sockets.TcpClient
  try { $ar = $c.BeginConnect($h, $port, $null, $null); return ($ar.AsyncWaitHandle.WaitOne($choMs) -and $c.Connected) }
  catch { return $false } finally { $c.Close() }
}

function ConvertTo-ArgString([string[]]$items) {
  ($items | ForEach-Object {
    if ($_ -eq '') { '""' } elseif ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
  }) -join ' '
}

# Cài phía Pi qua SSH nếu máy này có khoá vào Pi. Trả $true khi đã chạy xong script trên Pi.
function Install-PhiaPi {
  $khoa = @(foreach ($t in 'id_ed25519', 'id_ecdsa', 'id_rsa') {
    $f = Join-Path $env:USERPROFILE ".ssh\$t"; if (Test-Path $f) { '-i'; $f }
  })
  if (-not $khoa.Count -or -not (Get-Command ssh.exe -ErrorAction SilentlyContinue) -or -not (Test-Path $FilePiScript)) { return $false }
  $ds = @()
  if ($PiHost) { $ds += $PiHost }
  if (Test-Path $FileDiaChi) { $ds += @(Get-Content $FileDiaChi | ForEach-Object { $_.Trim() }) }
  $ds += 'lockr-tu01.local', 'lockr-tu01'
  if (Test-Path $FileDiaChiThem) { $ds += @(Get-Content $FileDiaChiThem | ForEach-Object { $_.Trim() } | Where-Object { -not $_.StartsWith('#') }) }
  foreach ($h in @($ds | Where-Object { $_ } | Select-Object -Unique)) {
    if (-not (Test-Cong $h 22 1500)) { continue }
    $tag = [guid]::NewGuid().ToString('N').Substring(0, 8)
    $vao = Join-Path $env:TEMP "lockr-man-hinh-$tag.sh"; $ra = "$vao.out"; $loi = "$vao.err"
    [IO.File]::WriteAllText($vao, ([IO.File]::ReadAllText($FilePiScript) -replace "`r", ''), (New-Object Text.UTF8Encoding $false))
    $a = @('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6', '-o', 'StrictHostKeyChecking=accept-new') + $khoa + @("$PiUser@$h", 'bash -s')
    Write-Host "Thấy Pi ở $h — đang bật phát màn hình trên Pi (lần đầu có thể mất vài phút để cài noVNC)..."
    try {
      $p = Start-Process ssh.exe -ArgumentList (ConvertTo-ArgString $a) -NoNewWindow -Wait -PassThru `
             -RedirectStandardInput $vao -RedirectStandardOutput $ra -RedirectStandardError $loi
      $out = "$(Get-Content $ra -Raw -Encoding UTF8)"; $err = "$(Get-Content $loi -Raw -Encoding UTF8)"
    } finally { Remove-Item $vao, $ra, $loi -ErrorAction SilentlyContinue }
    if ($p.ExitCode -eq 255) { Write-Host '   (máy này không vào được Pi bằng SSH — bỏ qua)'; continue }
    $out.TrimEnd() -split "`n" | Where-Object { $_ -notmatch '^KHOA_PI=' } | ForEach-Object { Write-Host "   $_" }
    Set-Content -Path $FileDiaChi -Value $h -Encoding ASCII
    return ($p.ExitCode -eq 0)
  }
  return $false
}

function New-LoiTatDesktop {
  if (Test-Path $FileDaTaoLoiTat) { return }
  try {
    $f = Join-Path ([Environment]::GetFolderPath('Desktop')) "Màn hình tủ $TenTu.url"
    if (-not (Test-Path $f)) {
      [IO.File]::WriteAllText($f, "[InternetShortcut]`r`nURL=$Link`r`n", [Text.Encoding]::ASCII)
      Write-Host "Đã tạo lối tắt 'Màn hình tủ $TenTu' trên Desktop — lần sau bấm đúp ở đó." -ForegroundColor Green
    }
    Set-Content -Path $FileDaTaoLoiTat -Value (Get-Date -Format s) -Encoding ASCII
  } catch {
    Write-Host "Không tạo được lối tắt trên Desktop ($($_.Exception.Message)) — vẫn mở được bằng link $Link" -ForegroundColor DarkYellow
  }
}

New-LoiTatDesktop
$ma = Get-MaLink
if ($ma -ne 200 -and (Install-PhiaPi)) {
  for ($i = 0; $i -lt 6 -and $ma -ne 200; $i++) { Start-Sleep -Seconds 5; $ma = Get-MaLink }
}
Start-Process $Link
Write-Host ''
if ($ma -eq 200) { Write-Host "Đã mở màn hình tủ $TenTu trong trình duyệt (chỉ xem)." -ForegroundColor Green }
else {
  Write-Host "Đã mở trang xem — tủ $TenTu hiện chưa phát (Pi tắt hoặc mất mạng). Trang tự tải lại, tủ bật là hiện." -ForegroundColor Yellow
}
Write-Host 'Chia sẻ trong Meet / Zoom / Teams: chọn tab trình duyệt đó.'
Start-Sleep -Seconds 4
