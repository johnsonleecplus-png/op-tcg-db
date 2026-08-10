@echo off
REM =====================================================
REM  OPCG-海贼王卡牌库 - install desktop shortcut (wrapper)
REM
REM  GENERATED from _shared\launchers\_install-shortcut.bat.template.
REM  DO NOT EDIT.
REM =====================================================

chcp 65001 >nul
powershell -ExecutionPolicy Bypass -File "%~dp0create-desktop-shortcut.ps1"
pause
