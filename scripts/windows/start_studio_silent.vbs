Option Explicit

Dim fso, shell, scriptDir, projectRoot, pythonwExe, pythonExe, targetExe, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
projectRoot = fso.GetParentFolderName(fso.GetParentFolderName(scriptDir))

pythonwExe = projectRoot & "\.venv\Scripts\pythonw.exe"
pythonExe = projectRoot & "\.venv\Scripts\python.exe"

If fso.FileExists(pythonwExe) Then
    targetExe = pythonwExe
ElseIf fso.FileExists(pythonExe) Then
    targetExe = pythonExe
Else
    MsgBox "Sanal ortam (.venv) bulunamadi: " & projectRoot, 16, "Icerik Studyosu"
    WScript.Quit 1
End If

shell.CurrentDirectory = projectRoot
cmd = """" & targetExe & """ -m app.launcher start"
shell.Run cmd, 0, False
