# iClearBook: make the taskbar treat our shortcut and its browser window as one button.
# Windows groups a pinned shortcut with a window only when both have the same AppUserModelID.
# Chrome/Edge give every --app window its own ID, so read it from the open window and write it
# into our shortcuts (desktop + already pinned). ASCII only, PowerShell 2.0 / Windows 7 OK.
param([string]$Url, [string]$Match, [string]$Need = '', [string]$NotMatch = '', [string]$Mark = '', [string]$Key = '', [int]$Wait = 40)
$ErrorActionPreference = 'Stop'
try {
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

namespace ICB {
  [StructLayout(LayoutKind.Sequential, Pack = 4)]
  public struct PKey { public Guid fmt; public uint pid; }

  [StructLayout(LayoutKind.Sequential)]
  public struct PVar { public ushort vt; public ushort r1; public ushort r2; public ushort r3; public IntPtr p; public IntPtr p2; }

  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPropertyStore {
    void GetCount(out uint n);
    void GetAt(uint i, out PKey key);
    void GetValue(ref PKey key, out PVar v);
    void SetValue(ref PKey key, ref PVar v);
    void Commit();
  }

  [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
  public class ShellLink { }

  public static class Taskbar {
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("shell32.dll")] static extern int SHGetPropertyStoreForWindow(IntPtr h, ref Guid iid, [MarshalAs(UnmanagedType.Interface)] out IPropertyStore ps);
    [DllImport("ole32.dll")] static extern int PropVariantClear(ref PVar v);

    static PKey IdKey() {
      PKey k = new PKey();
      k.fmt = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
      k.pid = 5;
      return k;
    }

    static string Read(IPropertyStore ps) {
      PKey k = IdKey();
      PVar v;
      ps.GetValue(ref k, out v);
      string s = v.vt == 31 ? Marshal.PtrToStringUni(v.p) : "";
      PropVariantClear(ref v);
      return s == null ? "" : s;
    }

    public static string[] WindowIds() {
      List<string> ids = new List<string>();
      EnumWindows(delegate(IntPtr h, IntPtr l) {
        try {
          StringBuilder c = new StringBuilder(64);
          GetClassName(h, c, 64);
          if (!IsWindowVisible(h) || !c.ToString().StartsWith("Chrome_WidgetWin")) return true;
          Guid iid = typeof(IPropertyStore).GUID;
          IPropertyStore ps;
          if (SHGetPropertyStoreForWindow(h, ref iid, out ps) != 0) return true;
          string s = Read(ps);
          Marshal.ReleaseComObject(ps);
          if (s != "") ids.Add(s);
        } catch (Exception) { }
        return true;
      }, IntPtr.Zero);
      return ids.ToArray();
    }

    public static void SetLink(string path, string id) {
      object link = new ShellLink();
      try {
        IPersistFile file = (IPersistFile)link;
        file.Load(path, 2);
        IPropertyStore ps = (IPropertyStore)link;
        if (Read(ps) == id) return;
        PKey k = IdKey();
        PVar v = new PVar();
        v.vt = 31;
        v.p = Marshal.StringToCoTaskMemUni(id);
        try { ps.SetValue(ref k, ref v); } finally { PropVariantClear(ref v); }
        ps.Commit();
        file.Save(path, true);
      } finally { Marshal.ReleaseComObject(link); }
    }
  }
}
'@

# Window ID = <browser>.<host>_<path>[.<profile>]; compare letters and digits only
$u = New-Object Uri($Url)
$name = ($u.Host + $u.AbsolutePath) -replace '[^A-Za-z0-9.]', ''
$pattern = '^[A-Za-z0-9]+\.(crx)?' + [regex]::Escape($name) + '(\.|$)'
$sh = New-Object -ComObject WScript.Shell
$dirs = @([Environment]::GetFolderPath('Desktop'),
          (Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned'))
$note = 'window not found: ' + $name
for ($i = 0; $i -lt $Wait; $i++) {
  Start-Sleep -Seconds 1
  $id = @([ICB.Taskbar]::WindowIds() | Where-Object { ($_ -replace '[^A-Za-z0-9.]', '') -match $pattern })[0]
  if (-not $id) { continue }
  $done = 0
  $failed = 0
  $note = 'window ' + $id + ': no matching shortcut'
  foreach ($d in $dirs) {
    if (-not (Test-Path -LiteralPath $d)) { continue }
    $deep = $d -like '*User Pinned'
    foreach ($f in @(Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse:$deep)) {
      if (-not $f) { continue }
      # other programs' shortcuts may be unreadable: skip them
      try {
        $l = $sh.CreateShortcut($f.FullName)
        $a = $l.TargetPath + ' ' + $l.Arguments
      } catch { continue }
      try {
        if ($a.IndexOf($Match, [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
        if ($Need -and -not $a.Contains($Need)) { continue }
        if ($NotMatch -and $a.Contains($NotMatch)) { continue }
        [ICB.Taskbar]::SetLink($f.FullName, $id)
        $done++
      } catch {
        $failed++
        $note = 'window ' + $id + ': ' + $f.Name + ': ' + $_
      }
    }
  }
  if ($done -gt 0 -and $failed -eq 0) {
    if ($Mark) { [IO.File]::WriteAllText($Mark, $Key + "`r`n") }
    $note = ''
    break
  }
}
if ($Mark -and $note) { [IO.File]::WriteAllText($Mark + '.log', $note) }
} catch {
  # only cosmetic: never disturb the user
  if ($Mark) { try { [IO.File]::WriteAllText($Mark + '.log', [string]$_) } catch { } }
}
