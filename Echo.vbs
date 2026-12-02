' Echo Native Desktop Launcher (ASCII-safe for Windows WScript)
Option Explicit
Dim fso, shell, rootDir, pywExe
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
pywExe = rootDir & "\backend\.venv\Scripts\pythonw.exe"
shell.CurrentDirectory = rootDir

If fso.FileExists(pywExe) Then
    shell.Run """" & pywExe & """ """ & rootDir & "\desktop_app.py""", 1, False
Else
    shell.Run "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & rootDir & "\start-echo.ps1""", 0, False
End If
