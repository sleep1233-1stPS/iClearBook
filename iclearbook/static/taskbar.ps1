# iClearBook: make the taskbar treat our shortcut and its browser window as one button.
# 1) Windows groups a pinned shortcut with a window only when both have the same AppUserModelID.
#    Chrome/Edge give every --app window its own ID, so read it from the open window and write it
#    into our shortcuts (desktop + already pinned).
# 2) When the user pins the open window itself, Windows pins what the window's Relaunch* properties
#    say, or the plain browser if there are none. Write our shortcut's command, icon and name there.
#    These live only as long as the window, so this runs at every start.
# ASCII only, PowerShell 2.0 / Windows 7 OK.
param([string]$Url, [string]$Match, [string]$Need = '', [string]$NotMatch = '', [string]$Log = '', [int]$Wait = 40)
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

    static PKey Key(uint pid) {  // System.AppUserModel.*: 2 RelaunchCommand, 3 RelaunchIcon, 4 RelaunchName, 5 ID
      PKey k = new PKey();
      k.fmt = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
      k.pid = pid;
      return k;
    }

    static string Read(IPropertyStore ps, uint pid) {
      PKey k = Key(pid);
      PVar v;
      ps.GetValue(ref k, out v);
      string s = v.vt == 31 ? Marshal.PtrToStringUni(v.p) : "";
      PropVariantClear(ref v);
      return s == null ? "" : s;
    }

    static void Write(IPropertyStore ps, uint pid, string text) {
      PKey k = Key(pid);
      PVar v = new PVar();
      v.vt = 31;
      v.p = Marshal.StringToCoTaskMemUni(text);
      try { ps.SetValue(ref k, ref v); } finally { PropVariantClear(ref v); }
    }

    static IPropertyStore Store(IntPtr h) {
      Guid iid = typeof(IPropertyStore).GUID;
      IPropertyStore ps;
      return SHGetPropertyStoreForWindow(h, ref iid, out ps) == 0 ? ps : null;
    }

    public static KeyValuePair<IntPtr, string>[] Windows() {
      List<KeyValuePair<IntPtr, string>> found = new List<KeyValuePair<IntPtr, string>>();
      EnumWindows(delegate(IntPtr h, IntPtr l) {
        try {
          StringBuilder c = new StringBuilder(64);
          GetClassName(h, c, 64);
          if (!IsWindowVisible(h) || !c.ToString().StartsWith("Chrome_WidgetWin")) return true;
          IPropertyStore ps = Store(h);
          if (ps == null) return true;
          string s = Read(ps, 5);
          Marshal.ReleaseComObject(ps);
          if (s != "") found.Add(new KeyValuePair<IntPtr, string>(h, s));
        } catch (Exception) { }
        return true;
      }, IntPtr.Zero);
      return found.ToArray();
    }

    // returns the command read back from the window
    public static string SetWindow(IntPtr h, string id, string cmd, string icon, string name) {
      IPropertyStore ps = Store(h);
      if (ps == null) return "";
      try {
        if (Read(ps, 2) != cmd) {
          Write(ps, 2, cmd);
          Write(ps, 4, name);
          if (icon != "") Write(ps, 3, icon);
          Write(ps, 5, id);  // same ID again, last: the taskbar re-reads the rest when the ID is set
          ps.Commit();
        }
        return Read(ps, 2);
      } finally { Marshal.ReleaseComObject(ps); }
    }

    public static void SetLink(string path, string id) {
      object link = new ShellLink();
      try {
        IPersistFile file = (IPersistFile)link;
        file.Load(path, 2);
        IPropertyStore ps = (IPropertyStore)link;
        if (Read(ps, 5) == id) return;
        Write(ps, 5, id);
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
$first = -1
for ($i = 0; $i -lt $Wait; $i++) {
  Start-Sleep -Seconds 1
  # an older window may already be open: keep looking a little longer for the one just started
  if ($first -ge 0 -and $i -gt $first + 10) { break }
  $wins = @([ICB.Taskbar]::Windows() | Where-Object { ($_.Value -replace '[^A-Za-z0-9.]', '') -match $pattern })
  if ($wins.Count -eq 0) { continue }
  $id = $wins[0].Value
  $link = $null
  $failed = $false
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
      if ($a.IndexOf($Match, [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
      if ($Need -and -not $a.Contains($Need)) { continue }
      if ($NotMatch -and $a.Contains($NotMatch)) { continue }
      if (-not $link) { $link = $l; $title = $f.BaseName }
      try { [ICB.Taskbar]::SetLink($f.FullName, $id) } catch {
        $failed = $true
        $note = 'window ' + $id + ': ' + $f.Name + ': ' + $_
      }
    }
  }
  if (-not $link) { $note = 'window ' + $id + ': no matching shortcut'; continue }
  $cmd = '"' + $link.TargetPath + '" ' + $link.Arguments
  $icon = [Environment]::ExpandEnvironmentVariables($link.IconLocation)
  foreach ($w in $wins) {
    if ([ICB.Taskbar]::SetWindow($w.Key, $w.Value, $cmd, $icon, $title) -ne $cmd) {
      $failed = $true
      $note = 'window ' + $id + ': relaunch command not kept'
    }
  }
  if (-not $failed) {
    $note = 'ok ' + $id
    if ($first -lt 0) { $first = $i }
  }
}
} catch {
  $note = [string]$_  # only cosmetic: never disturb the user
}
if ($Log) { try { [IO.File]::WriteAllText($Log, $note) } catch { } }
