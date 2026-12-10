@echo off
rem Bam dup: xem man hinh kiosk cua tu that (CAB-TU01) o bat ky dau, trong trinh duyet - chi xem.
rem Mo link https://api.locker-drone.tech/man-hinh-tu01/ - khong mat khau, khong cai gi. Huong dan: README.md.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0xem-man-hinh-tu.ps1" %*
