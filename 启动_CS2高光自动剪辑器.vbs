Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

appDir = fso.GetParentFolderName(WScript.ScriptFullName)
appDrive = fso.GetDriveName(appDir)
tmpDir = appDir & "\cache\tmp"
If Not fso.FolderExists(appDir & "\cache") Then fso.CreateFolder(appDir & "\cache")
If Not fso.FolderExists(tmpDir) Then fso.CreateFolder(tmpDir)

Set env = shell.Environment("PROCESS")
env("TEMP") = tmpDir
env("TMP") = tmpDir
shell.CurrentDirectory = appDir

pyExe = ""
candidates = Array( _
    appDir & "\.venv\Scripts\pythonw.exe", _
    appDir & "\venv\Scripts\pythonw.exe" _
)
For Each c In candidates
    If fso.FileExists(c) Then
        pyExe = """" & c & """"
        Exit For
    End If
Next

' Auto-discover active Conda environment on the same drive or user profile if no local venv exists
If pyExe = "" Then
    condaPref = shell.ExpandEnvironmentStrings("%CONDA_PREFIX%")
    If condaPref <> "%CONDA_PREFIX%" And fso.FileExists(condaPref & "\pythonw.exe") Then
        pyExe = """" & condaPref & "\pythonw.exe"""
    End If
End If

If pyExe = "" Then
    userProf = shell.ExpandEnvironmentStrings("%USERPROFILE%")
    condaRoots = Array(appDrive & "\conda3\envs", appDrive & "\miniconda3\envs", userProf & "\miniconda3\envs", userProf & "\anaconda3\envs")
    For Each cr In condaRoots
        If fso.FolderExists(cr) Then
            For Each subFld In fso.GetFolder(cr).SubFolders
                If fso.FileExists(subFld.Path & "\Lib\site-packages\customtkinter\__init__.py") And fso.FileExists(subFld.Path & "\pythonw.exe") Then
                    pyExe = """" & subFld.Path & "\pythonw.exe"""
                    Exit For
                End If
            Next
        End If
        If pyExe <> "" Then Exit For
    Next
End If

If pyExe = "" Then pyExe = "pythonw.exe"

On Error Resume Next
shell.Run pyExe & " """ & appDir & "\app.py""", 0, False
If Err.Number <> 0 Then
    MsgBox "未能找到 Python 运行环境 (pythonw.exe)！" & vbCrLf & _
           "请先安装 Python 3.10+ 并执行: pip install -r requirements.txt", _
           vbExclamation, "CS2 高光自动剪辑器启动提示"
End If
