' iClearBook: start without the black console window (desktop shortcut runs this).
' Usage: wscript start_hidden.vbs            -> admin program (run.py)
'        wscript start_hidden.vbs --worklog  -> worklog server (run.py --worklog)
' If the program environment (.venv) is not ready yet, it runs run.bat / run_worklog.bat
' in a normal window so the first-time setup can be seen.
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
d = fs.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = d
arg = ""
If WScript.Arguments.Count > 0 Then arg = WScript.Arguments(0)
pyw = d & "\.venv\Scripts\pythonw.exe"
If fs.FileExists(pyw) Then
  If arg <> "" Then
    sh.Run """" & pyw & """ run.py " & arg, 0, False
  Else
    sh.Run """" & pyw & """ run.py", 0, False
  End If
Else
  bat = "run.bat"
  If arg = "--worklog" Then bat = "run_worklog.bat"
  sh.Run """" & d & "\" & bat & """", 1, False
End If
