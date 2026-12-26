# 32-bit COM bridge for NI Multisim.
#
# MSInterface.dll is a 32-bit in-process COM server, so it cannot be loaded from a 64-bit
# Python. This script runs under the 32-bit Windows PowerShell (SysWOW64) and exposes the
# Multisim automation objects over a newline-delimited JSON protocol on stdin/stdout:
#
#   request : {"id": 1, "op": "<op>", ...}
#   response: {"id": 1, "ok": true, "value": ...}  |  {"id": 1, "ok": false, "error": "..."}
#
# Nothing but JSON lines may be written to stdout.

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding  = $utf8
[Console]::OutputEncoding = $utf8

$script:app      = $null
$script:circuits = @{}
$script:next     = 1

$BF = [System.Reflection.BindingFlags]
$FLAGS = @{
    get  = $BF::GetProperty
    set  = $BF::SetProperty
    call = $BF::InvokeMethod
}

function Convert-Arg($a) {
    if ($null -eq $a) { return [System.Reflection.Missing]::Value }
    if ($a -is [System.Array]) {
        if ($a.Count -gt 0 -and -not ($a | Where-Object { $_ -isnot [string] })) {
            return ,[string[]]$a
        }
        return ,[double[]]$a
    }
    return $a
}

function Convert-Out($v) {
    if ($null -eq $v) { return $null }
    if ($v -is [string] -or $v -is [bool] -or $v -is [ValueType]) {
        if ($v -is [double] -and ([double]::IsNaN($v) -or [double]::IsInfinity($v))) { return "$v" }
        return $v
    }
    if ($v -is [System.Array]) {
        if ($v.Rank -eq 1) {
            $rows = New-Object System.Collections.ArrayList
            foreach ($x in $v) { [void]$rows.Add((Convert-Out $x)) }
            return ,$rows.ToArray()
        }
        if ($v.Rank -eq 2) {
            $r0 = $v.GetLowerBound(0); $r1 = $v.GetUpperBound(0)
            $c0 = $v.GetLowerBound(1); $c1 = $v.GetUpperBound(1)
            $rows = New-Object System.Collections.ArrayList
            for ($r = $r0; $r -le $r1; $r++) {
                $row = New-Object System.Collections.ArrayList
                for ($c = $c0; $c -le $c1; $c++) { [void]$row.Add((Convert-Out $v.GetValue($r, $c))) }
                [void]$rows.Add($row.ToArray())
            }
            return ,$rows.ToArray()
        }
        $flat = New-Object System.Collections.ArrayList
        foreach ($x in $v) { [void]$flat.Add((Convert-Out $x)) }
        return ,$flat.ToArray()
    }
    return "$v"
}

function Get-Target($req) {
    if ($req.target -eq 'app') {
        if ($null -eq $script:app) { throw "Not connected. Call connect first." }
        return $script:app
    }
    $c = $script:circuits["$($req.handle)"]
    if ($null -eq $c) { throw "Unknown circuit handle '$($req.handle)'. Open a circuit first." }
    return $c
}

# Late-bound IDispatch call. `refs` lists argument indexes passed by reference (VARIANT*);
# their updated values are returned in `outs`.
function Invoke-Com($obj, [string]$kind, [string]$name, $rawArgs, $refs) {
    $list = New-Object System.Collections.ArrayList
    foreach ($a in @($rawArgs)) { [void]$list.Add((Convert-Arg $a)) }
    $argv = [object[]]$list.ToArray()
    $refIdx = @($refs | Where-Object { $null -ne $_ })
    try {
        if ($refIdx.Count -gt 0) {
            $mod = New-Object System.Reflection.ParameterModifier($argv.Length)
            foreach ($i in $refIdx) { $mod[[int]$i] = $true }
            $res = $obj.GetType().InvokeMember($name, $FLAGS[$kind], $null, $obj, $argv,
                [System.Reflection.ParameterModifier[]]@($mod), $null, $null)
        } else {
            $res = $obj.GetType().InvokeMember($name, $FLAGS[$kind], $null, $obj, $argv)
        }
    } catch {
        $e = $_.Exception.GetBaseException()
        $hr = ''
        if ($e -is [System.Runtime.InteropServices.COMException]) { $hr = ' (HRESULT 0x{0:X8})' -f $e.ErrorCode }
        throw "$name failed: $($e.Message)$hr"
    }
    $outs = @()
    foreach ($i in $refIdx) { $outs += ,(Convert-Out $argv[[int]$i]) }
    return @{ result = (Convert-Out $res); outs = $outs }
}

function Handle-Request($req) {
    switch ($req.op) {
        'ping' { return @{ value = 'pong' } }

        'connect' {
            if ($null -eq $script:app) {
                $script:app = New-Object -ComObject 'MultisimInterface.MultisimApp'
            }
            if (-not $script:app.IsConnected) { $script:app.Connect() }
            return @{ value = @{
                connected = [bool]$script:app.IsConnected
                version   = $script:app.VersionInfo
                path      = $script:app.Path
            } }
        }

        'disconnect' {
            if ($null -ne $script:app) {
                try { $script:app.Disconnect() } catch { }
            }
            $script:circuits = @{}
            return @{ value = $true }
        }

        'open' {
            if ($null -eq $script:app) { throw "Not connected. Call connect first." }
            $c = $script:app.OpenFile([string]$req.path)
            if ($null -eq $c) { throw "OpenFile returned nothing: $($script:app.LastErrorMessage)" }
            $h = "$($script:next)"; $script:next++
            $script:circuits[$h] = $c
            return @{ value = @{ handle = $h } }
        }

        'new' {
            if ($null -eq $script:app) { throw "Not connected. Call connect first." }
            $c = $script:app.NewFile()
            if ($null -eq $c) { throw "NewFile returned nothing: $($script:app.LastErrorMessage)" }
            $h = "$($script:next)"; $script:next++
            $script:circuits[$h] = $c
            return @{ value = @{ handle = $h } }
        }

        'forget' {
            $script:circuits.Remove("$($req.handle)")
            return @{ value = $true }
        }

        { $_ -in 'get', 'set', 'call' } {
            $obj = Get-Target $req
            $r = Invoke-Com $obj $req.op $req.name $req.args $req.refs
            return @{ value = $r.result; outs = $r.outs }
        }

        default { throw "Unknown op '$($req.op)'" }
    }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ($line.Trim() -eq '') { continue }
    $id = $null
    try {
        $req = $line | ConvertFrom-Json
        $id = $req.id
        $r = Handle-Request $req
        $out = @{ id = $id; ok = $true; value = $r.value; outs = $r.outs }
    } catch {
        $out = @{ id = $id; ok = $false; error = $_.Exception.GetBaseException().Message }
        if ($_.Exception.Message -and $_.Exception.Message -ne $out.error) { $out.error = $_.Exception.Message }
    }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 12 -Compress))
}
