# Lists and copies files from a phone (MTP) through Windows' Shell interface.
#
# Started by phone.py. One JSON object per line on stdin and stdout, ASCII only, so a file
# name is always data and never part of a command. Never writes to the phone.
# Keep this file ASCII: Windows PowerShell 5.1 misreads UTF-8 without a BOM.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# Without this, 5.1 can write an array as {"value": [...], "Count": n}.
Remove-TypeData -TypeName System.Array -ErrorAction SilentlyContinue

$shell = New-Object -ComObject Shell.Application
$epoch = New-Object DateTime (1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)
$batchSize = 50
$rootNames = @()
$rootFolder = $null
# Caches, by relative path with "/". Case-sensitive, unlike PowerShell's own @{}.
$folders = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([StringComparer]::Ordinal)
$folderItems = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([StringComparer]::Ordinal)
$children = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([StringComparer]::Ordinal)

function Send($data) {
    $json = ConvertTo-Json -InputObject $data -Compress -Depth 5
    $json = [regex]::Replace($json, '[^\x20-\x7E]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
    [Console]::Out.WriteLine($json)
    [Console]::Out.Flush()
}

function Get-Prop($item, [string]$name) {
    try { return $item.ExtendedProperty($name) } catch { return $null }
}

# System.FileName keeps the extension even when Explorer is set to hide it.
function Get-FileName($item) {
    $name = [string](Get-Prop $item 'System.FileName')
    if ($name) { return $name }
    return [string]$item.Name
}

function Get-FileSize($item) {
    $size = Get-Prop $item 'System.Size'
    if ($null -eq $size -or "$size" -eq '') { return $null }
    try { return [long]$size } catch { return $null }
}

# Modified date in milliseconds since 1970. The Shell gives a phone's dates in UTC.
function Get-Modified($item) {
    $date = Get-Prop $item 'System.DateModified'
    if ($date -isnot [DateTime]) { return $null }
    return [long]([DateTime]::SpecifyKind($date, [DateTimeKind]::Utc) - $epoch).TotalMilliseconds
}

# The Shell can present a .zip file as a folder: a size gives it away.
function Test-Folder($item, [string]$name) {
    if (-not $item.IsFolder) { return $false }
    if ($name -like '*.zip' -and (Get-FileSize $item) -gt 0) { return $false }
    return $true
}

# Walk from "This PC" to the picked folder by name: saved Shell paths to a phone don't reopen.
function Open-Root([string[]]$names) {
    $current = $shell.NameSpace(17)
    foreach ($name in $names) {
        $found = New-Object System.Collections.ArrayList
        foreach ($item in $current.Items()) {
            if ($item.IsFolder -and $item.Name -eq $name) { [void]$found.Add($item) }
        }
        if ($found.Count -eq 0) { throw 'sbc:gone' }
        if ($found.Count -gt 1) { throw 'sbc:ambiguous' }
        $current = $found[0].GetFolder
        if ($null -eq $current) { throw 'sbc:gone' }
    }
    return $current
}

# One item of a folder by name, or $null. Tries the direct way first: going through a big
# folder is slow. $cacheKey ($null: no cache) keeps the folder's items for the next file.
function Find-Child($folder, [string]$name, [bool]$wantFolder, $cacheKey) {
    try {
        $item = $folder.ParseName($name)
        if ($null -ne $item -and (Get-FileName $item) -ceq $name -and (Test-Folder $item $name) -eq $wantFolder) {
            return $item
        }
    } catch { }
    if ($null -ne $cacheKey -and $children.ContainsKey($cacheKey)) {
        $known = $children[$cacheKey]
    } else {
        $known = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([StringComparer]::Ordinal)
        foreach ($item in $folder.Items()) { $known[(Get-FileName $item)] = $item }
        if ($null -ne $cacheKey) { $children[$cacheKey] = $known }
    }
    if (-not $known.ContainsKey($name)) { return $null }
    $item = $known[$name]
    if ((Test-Folder $item $name) -ne $wantFolder) { return $null }
    return $item
}

function Get-Folder([string[]]$parts) {
    $current = $rootFolder
    $path = ''
    foreach ($part in $parts) {
        $parent = $path
        $path = if ($path) { "$path/$part" } else { $part }
        if ($folders.ContainsKey($path)) { $current = $folders[$path]; continue }
        if ($folderItems.ContainsKey($path)) { $item = $folderItems[$path] }
        else { $item = Find-Child $current $part $true $parent }
        if ($null -eq $item) { throw 'sbc:missing' }
        $current = $item.GetFolder
        if ($null -eq $current) { throw 'sbc:missing' }
        $folders[$path] = $current
    }
    return $current
}

function Invoke-Pick([string]$title) {
    # An invisible topmost owner keeps the dialog in front of the browser.
    $owner = $null
    $handle = 0
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $owner = New-Object System.Windows.Forms.Form
        $owner.TopMost = $true
        $owner.ShowInTaskbar = $false
        $owner.Opacity = 0
        $owner.Show()
        $owner.Activate()
        $handle = $owner.Handle.ToInt32()
    } catch { $handle = 0 }
    try {
        # 0x240 = new dialog style, no "New folder" button. 17 = This PC.
        $picked = $shell.BrowseForFolder($handle, $title, 0x240, 17)
    } finally {
        if ($null -ne $owner) { $owner.Dispose() }
    }
    if ($null -eq $picked) { Send @{ cancelled = $true }; return }
    if ($picked.Self.IsFileSystem) { Send @{ folder = [string]$picked.Self.Path }; return }
    $top = $shell.NameSpace(17).Self.Path
    $names = New-Object System.Collections.ArrayList
    $up = $picked
    while ($null -ne $up -and $up.Self.Path -ne $top) {
        if ($names.Count -ge 100) { throw 'sbc:unusable' }
        $names.Insert(0, [string]$up.Self.Name)
        $up = $up.ParentFolder
    }
    if ($null -eq $up -or $names.Count -eq 0) { throw 'sbc:unusable' }
    Send @{ names = $names.ToArray() }
}

function Invoke-List([string[]]$parts) {
    $folder = Get-Folder $parts
    $prefix = $parts -join '/'
    $batch = New-Object System.Collections.ArrayList
    foreach ($item in $folder.Items()) {
        $name = Get-FileName $item
        if (Test-Folder $item $name) {
            $path = if ($prefix) { "$prefix/$name" } else { $name }
            $folderItems[$path] = $item
            [void]$batch.Add(@{ name = $name; dir = $true })
        } else {
            [void]$batch.Add(@{ name = $name; dir = $false; size = (Get-FileSize $item); modified = (Get-Modified $item) })
        }
        if ($batch.Count -ge $batchSize) {
            Send @{ items = $batch.ToArray(); done = $false }
            $batch.Clear()
        }
    }
    Send @{ items = $batch.ToArray(); done = $true }
}

# Is there anything in this folder? Starts again from "This PC", so it notices a lost phone.
function Invoke-Check([string[]]$parts) {
    $folder = Open-Root $rootNames
    foreach ($part in $parts) {
        $item = Find-Child $folder $part $true $null
        if ($null -eq $item) { throw 'sbc:missing' }
        $folder = $item.GetFolder
        if ($null -eq $folder) { throw 'sbc:missing' }
    }
    $any = $false
    foreach ($item in $folder.Items()) { $any = $true; break }
    Send @{ any = $any }
}

function Invoke-Copy([string[]]$parts, [string]$name, [string]$to) {
    $folder = Get-Folder $parts
    $item = Find-Child $folder $name $false ($parts -join '/')
    if ($null -eq $item) { throw 'sbc:missing' }
    $size = Get-FileSize $item
    $modified = Get-Modified $item
    $target = $shell.NameSpace([string]$to)
    if ($null -eq $target) { throw 'sbc:target' }
    # 1556 = no progress window, yes to all, no folder prompt, no error window
    $target.CopyHere($item, 1556)
    Send @{ size = $size; modified = $modified }
}

while ($null -ne ($line = [Console]::In.ReadLine())) {
    if (-not $line) { continue }
    try {
        $request = ConvertFrom-Json -InputObject $line
        $parts = @($request.parts | Where-Object { $null -ne $_ })
        switch ($request.cmd) {
            'pick' { Invoke-Pick $request.title }
            'open' {
                $rootNames = @($request.names)
                $rootFolder = Open-Root $rootNames
                Send @{ ok = $true }
            }
            'list' { Invoke-List $parts }
            'check' { Invoke-Check $parts }
            'copy' { Invoke-Copy $parts $request.name $request.to }
            default { throw 'sbc:unknown' }
        }
    } catch {
        $message = [string]$_.Exception.Message
        if ($message -like 'sbc:*') { Send @{ error = $message.Substring(4) } }
        else { Send @{ error = 'shell'; detail = $message } }
    }
}
