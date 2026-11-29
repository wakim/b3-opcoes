<#
.SYNOPSIS
    Download manual da tabela BDI "Posições em aberto" (OpenPositionsEquities).

.DESCRIPTION
    Script de apoio, executado pelo dono no Windows. Compatível com Windows
    PowerShell 5.1 e PowerShell 7.

    IMPORTANTE: este download manual NAO importa o CSV para o lago/projecto e
    NAO limpa o campo last_error do projecto. Ele apenas grava o arquivo bruto
    em data/bench/ para inspecao/benchmark. A importacao e a limpeza de estado
    continuam sendo feitas pelos comandos oficiais do projecto.
#>

[CmdletBinding()]
param(
    [string]$Date      = "2026-10-27",
    [string]$FinalDate = "2026-11-25",
    [string]$OutputPath = "",
    [int]$TimeoutSec   = 180
)

$ErrorActionPreference = "Stop"

# raiz do repo: backend/scripts -> backend -> raiz
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $fileName = "bdi-open-positions-$FinalDate-manual-01.csv"
    $OutputPath = Join-Path $repoRoot (Join-Path "data" (Join-Path "bench" $fileName))
}

# URL e payload fixos (sem segredos/credenciais)
$url = "https://arquivos.b3.com.br/bdi/table/export/csv"
$payload = @{
    Name      = "OpenPositionsEquities"
    Date      = $Date
    FinalDate = $FinalDate
    ClientId  = ""
    Filters   = $null
} | ConvertTo-Json -Compress

$headers = @{
    "Accept"     = "text/csv, */*"
    "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

# Retorna o primeiro caminho livre, incrementando o sufixo -NN se existir.
# Nunca sobrescreve um arquivo ja presente.
function Get-AvailablePath([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return $path }

    $dir  = Split-Path -Parent $path
    $name = Split-Path -Leaf $path
    $ext  = [System.IO.Path]::GetExtension($name)
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($name)

    $n = 1
    if ($stem -match '^(.*)-(\d+)$') {
        $stem = $Matches[1]
        $n    = [int]$Matches[2]
    }

    for ($i = $n + 1; $i -lt 10000; $i++) {
        $candidate = Join-Path $dir ("{0}-{1:D2}{2}" -f $stem, $i, $ext)
        if (-not (Test-Path -LiteralPath $candidate)) { return $candidate }
    }

    throw "Nao foi possivel encontrar um nome de arquivo livre para: $path"
}

$tempPath = $null
$finalPath = $null
$code = 1
$succeeded = $false
$isNoResult = $false
$hasHeader = $false
$lastError = ""

try {
    $destDir = Split-Path -Parent $OutputPath
    if (-not (Test-Path -LiteralPath $destDir)) {
        New-Item -ItemType Directory -Path $destDir -Force | Out-Null
    }

    $finalPath = Get-AvailablePath $OutputPath

    # arquivo temporario unico no proprio diretorio de destino
    $tempPath = Join-Path $destDir ("bdi-manual-" + [guid]::NewGuid().ToString("N") + ".tmp")

    $delays = @(2, 5)
    $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($payload)

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $lastError = ""
        try {
            if (Test-Path -LiteralPath $tempPath) {
                Remove-Item -LiteralPath $tempPath -Force
            }

            Write-Host "Tentativa $attempt de 3: POST $url (Date=$Date, FinalDate=$FinalDate)"

            Invoke-WebRequest -Uri $url `
                -Method Post `
                -Headers $headers `
                -ContentType "application/json" `
                -Body $bodyBytes `
                -TimeoutSec $TimeoutSec `
                -UseBasicParsing `
                -ErrorAction Stop `
                -OutFile $tempPath

            $content = Get-Content -LiteralPath $tempPath -Raw

            $hasHeader  = ($content -match 'TckrSymb')
            $isNoResult = ($content -match 'Nenhum resultado')

            if (-not $hasHeader -and -not $isNoResult) {
                throw "Conteudo inesperado: ausente o header 'TckrSymb' e o marcador 'Nenhum resultado'."
            }

            $succeeded = $true
            break
        }
        catch {
            $lastError = $_.Exception.Message
            Write-Host "Falha na tentativa ${attempt}: $lastError"

            if ($attempt -le $delays.Count) {
                $wait = $delays[$attempt - 1]
                Write-Host "Aguardando $wait s antes da proxima tentativa..."
                Start-Sleep -Seconds $wait
            }
        }
    }

    if (-not $succeeded) {
        throw "Falha apos 3 tentativas: $lastError"
    }

    # publica somente apos validacao: nunca deixa arquivo final parcial
    Move-Item -LiteralPath $tempPath -Destination $finalPath -ErrorAction Stop
    $tempPath = $null

    $item = Get-Item -LiteralPath $finalPath
    $hash = (Get-FileHash -LiteralPath $finalPath -Algorithm SHA256).Hash

    Write-Host ""
    Write-Host "Caminho final : $finalPath"
    Write-Host ("Tamanho       : {0} bytes" -f $item.Length)
    Write-Host "SHA-256       : $hash"
    Write-Host ("Tem header    : {0}" -f $hasHeader)
    Write-Host ("Nenhum resultado: {0}" -f $isNoResult)

    if ($isNoResult) {
        Write-Warning "A resposta foi preservada em $finalPath, mas indica 'Nenhum resultado' para o periodo pedido."
        Write-Warning "Este download manual NAO importa o CSV e NAO limpa o last_error do projecto."
        $code = 2
    }
    else {
        Write-Host "Download validado (header TckrSymb presente)."
        $code = 0
    }
}
catch {
    Write-Error ("Erro: " + $_.Exception.Message)
    $code = 1
}
finally {
    if ($tempPath -and (Test-Path -LiteralPath $tempPath)) {
        Remove-Item -LiteralPath $tempPath -Force -ErrorAction SilentlyContinue
    }
}

exit $code
