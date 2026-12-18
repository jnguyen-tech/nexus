' Starts the Nexus hub with no window. Its messages go to hub.log.
'
' You don't usually double-click this yourself:
'   - autostart_on.bat makes Windows run it every time you log in
'   - the Windows app runs it when it can't reach the hub
' If the hub is already running, the new copy notices and quits, so running
' this twice is harmless.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = dir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then
  MsgBox "The Nexus hub isn't installed in this folder yet." & vbCrLf & _
         "Double-click install_hub.bat first.", vbExclamation, "Nexus hub"
  WScript.Quit 1
End If
sh.CurrentDirectory = dir
sh.Run """" & pyw & """ """ & dir & "\gipsy_hub.py""", 0, False
