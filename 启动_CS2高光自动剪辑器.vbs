Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
Set env = shell.Environment("PROCESS")
env("TEMP") = "E:\CS2_AutoFragmovie\cache\tmp"
env("TMP") = "E:\CS2_AutoFragmovie\cache\tmp"
shell.CurrentDirectory = "E:\CS2_AutoFragmovie"
shell.Run """E:\conda3\envs\tz\pythonw.exe"" ""E:\CS2_AutoFragmovie\app.py""", 0, False
