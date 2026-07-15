$ErrorActionPreference = "Stop"

$ProjectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvFile = Join-Path $ProjectDirectory ".env"

function Read-LocalConfiguration {
    $configuration = @{}
    if (-not (Test-Path -LiteralPath $EnvFile)) {
        return $configuration
    }

    foreach ($line in Get-Content -LiteralPath $EnvFile) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#") -or -not $trimmed.Contains("=")) {
            continue
        }
        $parts = $trimmed.Split("=", 2)
        if ($parts[0] -in @("OPENROUTER_API_KEY", "OPENROUTER_MODEL")) {
            $configuration[$parts[0]] = $parts[1].Trim()
        }
    }
    return $configuration
}

function Read-PlainTextSecret([string]$Prompt) {
    $secureValue = Read-Host -Prompt $Prompt -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureValue)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

function Test-OpenRouterConfiguration([string]$ApiKey, [string]$Model) {
    Write-Host "Checking the OpenRouter key and model with a tiny real request..." -ForegroundColor Cyan
    $headers = @{
        Authorization = "Bearer $ApiKey"
        "Content-Type" = "application/json"
    }
    $body = @{
        model = $Model
        messages = @(
            @{ role = "user"; content = "Reply with only OK." }
        )
        max_tokens = 8
        temperature = 0
    } | ConvertTo-Json -Depth 5

    try {
        $response = Invoke-RestMethod `
            -Uri "https://openrouter.ai/api/v1/chat/completions" `
            -Method Post `
            -Headers $headers `
            -Body $body `
            -TimeoutSec 30
        if (-not $response.choices -or -not $response.choices[0].message) {
            throw "OpenRouter returned an unexpected response."
        }
        Write-Host "OpenRouter configuration works." -ForegroundColor Green
        return $true
    }
    catch {
        $status = $null
        if ($_.Exception.Response -and $_.Exception.Response.StatusCode) {
            $status = [int]$_.Exception.Response.StatusCode
        }
        if ($status) {
            Write-Host "OpenRouter validation failed with HTTP $status. Check the key, model, or account." -ForegroundColor Red
        }
        else {
            Write-Host "OpenRouter validation failed: $($_.Exception.Message)" -ForegroundColor Red
        }
        return $false
    }
}

function Save-LocalConfiguration([string]$ApiKey, [string]$Model) {
    if ($ApiKey.Contains("`r") -or $ApiKey.Contains("`n") -or
        $Model.Contains("`r") -or $Model.Contains("`n")) {
        throw "The API key and model must each fit on one line."
    }
    $content = "OPENROUTER_API_KEY=$ApiKey`r`nOPENROUTER_MODEL=$Model`r`n"
    [IO.File]::WriteAllText($EnvFile, $content, [Text.UTF8Encoding]::new($false))
    Write-Host "Saved the working configuration locally in .env (ignored by Git)." -ForegroundColor Green
}

$configuration = Read-LocalConfiguration
$apiKey = $configuration["OPENROUTER_API_KEY"]
$model = $configuration["OPENROUTER_MODEL"]
$isValid = $false

if ($apiKey -and $model) {
    Write-Host "Found a saved local OpenRouter configuration for model '$model'."
    $isValid = Test-OpenRouterConfiguration -ApiKey $apiKey -Model $model
    if (-not $isValid) {
        Write-Host "The previous .env file was left unchanged." -ForegroundColor Yellow
    }
}

while (-not $isValid) {
    Write-Host "Validation may incur a very small OpenRouter charge." -ForegroundColor Yellow
    $candidateKey = Read-PlainTextSecret "OPENROUTER_API_KEY"
    $candidateModel = (Read-Host -Prompt "OPENROUTER_MODEL (exact model ID)").Trim()

    if (-not $candidateKey -or -not $candidateModel) {
        Write-Host "Both values are required. Please try again." -ForegroundColor Red
        continue
    }

    if (Test-OpenRouterConfiguration -ApiKey $candidateKey -Model $candidateModel) {
        Save-LocalConfiguration -ApiKey $candidateKey -Model $candidateModel
        $apiKey = $candidateKey
        $model = $candidateModel
        $isValid = $true
    }
}

$env:OPENROUTER_API_KEY = $apiKey
$env:OPENROUTER_MODEL = $model

Write-Host "Starting the Body Temperature Monitor..." -ForegroundColor Cyan
Push-Location $ProjectDirectory
try {
    python app.py
}
finally {
    Pop-Location
}
