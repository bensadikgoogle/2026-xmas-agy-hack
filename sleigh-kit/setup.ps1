<#
.SYNOPSIS
    Cross-platform automated setup for Operation Sleigh-Save and Operation Sleigh-Forge (PowerShell 7+).

.DESCRIPTION
    Configures gcloud project and required APIs, installs uv and google-agents-cli,
    writes a UTF-8 (no BOM) .env file matching the chosen workshop mode, and runs
    smoke_check.py in sleigh-save mode.

.EXAMPLE
    .\sleigh-kit\setup.ps1 -Project my-gcp-project
    .\setup.ps1 -Mode sleigh-forge -Project my-gcp-project -Region us-central1 -SkipAuth
#>

[CmdletBinding()]
param(
    [ValidateSet("sleigh-save", "sleigh-forge")]
    [string]$Mode = "sleigh-save",

    [string]$Project = "",

    [string]$Region = "us-central1",

    [string]$ModelLocation = "global",

    [string]$FastModel = "gemini-4-hydrogen",

    [string]$FrontierModel = "gemini-4-carbon",

    [string]$ImageModel = "gemini-nano-banana-3",

    [string]$EnvFile = ".env",

    [switch]$SkipAuth,

    [switch]$SkipIam,

    [switch]$SkipSmoke
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Show-Usage {
    Write-Host @"
Usage: setup.ps1 -Project <PROJECT_ID> [options]

Required:
  -Project <PROJECT_ID>         Google Cloud project ID

Options:
  -Mode <sleigh-save|sleigh-forge>
                                Workshop mode (default: sleigh-save)
  -Region <REGION>              Deploy region for Cloud Run / agent runtime (default: us-central1)
  -ModelLocation <LOCATION>     Model endpoint location (default: global)
  -FastModel <MODEL>            Fast default model ID (default: gemini-4-hydrogen)
  -FrontierModel <MODEL>        Frontier / larger reasoning model ID (default: gemini-4-carbon)
  -ImageModel <MODEL>           Image model ID for sleigh-save (default: gemini-nano-banana-3)
  -EnvFile <PATH>               Path to write .env file (default: .env)
  -SkipAuth                     Skip browser gcloud auth login & ADC login (useful on re-runs)
  -SkipIam                      Skip IAM role bindings on the default Compute Engine service account
  -SkipSmoke                    Skip running smoke_check.py
"@
}

function Assert-NoPlaceholder {
    param(
        [Parameter(Mandatory = $true)][string]$FlagName,
        [Parameter(Mandatory = $true)][string]$Value
    )
    if ([string]::IsNullOrWhiteSpace($Value) -or $Value -match '[<>\[\]]') {
        Write-Error "$FlagName value '$Value' is missing or still contains placeholder characters (<, >, [, ])."
        Show-Usage
        exit 2
    }
}

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Command,
        [string[]]$Arguments = @()
    )
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $Command $($Arguments -join ' ')"
    }
}

if ([string]::IsNullOrWhiteSpace($Project)) {
    Write-Error "-Project <PROJECT_ID> is required."
    Show-Usage
    exit 2
}

Assert-NoPlaceholder -FlagName "-Project" -Value $Project
Assert-NoPlaceholder -FlagName "-Region" -Value $Region
Assert-NoPlaceholder -FlagName "-ModelLocation" -Value $ModelLocation
Assert-NoPlaceholder -FlagName "-FastModel" -Value $FastModel
Assert-NoPlaceholder -FlagName "-FrontierModel" -Value $FrontierModel
Assert-NoPlaceholder -FlagName "-ImageModel" -Value $ImageModel

Write-Host "[1/5] Configuring Google Cloud SDK & enabling APIs for project '$Project'..."
if (-not (Get-Command gcloud -ErrorAction SilentlyContinue)) {
    Write-Error "'gcloud' CLI is not installed or not on PATH. Install it first: https://cloud.google.com/sdk/docs/install"
    exit 1
}

if (-not $SkipAuth) {
    Invoke-Checked -Command "gcloud" -Arguments @("auth", "login")
} else {
    Write-Host "Skipping 'gcloud auth login' (-SkipAuth)."
}

if ($SkipAuth) {
    Invoke-Checked -Command "gcloud" -Arguments @("auth", "application-default", "set-quota-project", $Project)
}
Invoke-Checked -Command "gcloud" -Arguments @("config", "set", "project", $Project)
Invoke-Checked -Command "gcloud" -Arguments @(
    "services", "enable",
    "aiplatform.googleapis.com",
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "compute.googleapis.com",
    "--project", $Project
)

if (-not $SkipIam) {
    $projectNumber = (& gcloud projects describe $Project --format="value(projectNumber)" | Out-String).Trim()
    if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($projectNumber)) {
        $computeSa = "${projectNumber}-compute@developer.gserviceaccount.com"
        Write-Host "Granting Cloud Build / Vertex AI roles to $computeSa..."
        $iamRoles = @(
            "roles/cloudbuild.builds.builder",
            "roles/storage.objectViewer",
            "roles/artifactregistry.writer",
            "roles/logging.logWriter",
            "roles/aiplatform.user"
        )
        foreach ($role in $iamRoles) {
            & gcloud projects add-iam-policy-binding $Project `
                "--member=serviceAccount:$computeSa" `
                "--role=$role" `
                "--condition=None" `
                "--quiet" | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "Could not grant $role to $computeSa (likely insufficient IAM permissions, e.g. Editor-only)."
                Write-Warning "If Cloud Run builds fail with a 403 storage.objects.get error on run-sources-*, ask a project admin to grant roles/cloudbuild.builds.builder, roles/storage.objectViewer, roles/artifactregistry.writer, roles/logging.logWriter, and roles/aiplatform.user to $computeSa."
                break
            }
        }
    } else {
        Write-Warning "Could not resolve projectNumber for '$Project'; skipping Compute Engine default service account IAM bindings."
    }
} else {
    Write-Host "Skipping Compute Engine default service account IAM bindings (-SkipIam)."
}

if (-not $SkipAuth) {
    Invoke-Checked -Command "gcloud" -Arguments @("auth", "application-default", "login")
    Invoke-Checked -Command "gcloud" -Arguments @("auth", "application-default", "set-quota-project", $Project)
} else {
    Write-Host "Skipping 'gcloud auth application-default login' (-SkipAuth)."
}

Write-Host "[2/5] Installing uv & google-agents-cli..."
$localBin = Join-Path (Join-Path $HOME ".local") "bin"
$env:Path = "$localBin$([IO.Path]::PathSeparator)$env:Path"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv not found; installing via https://astral.sh/uv/install.ps1 ..."
    Invoke-Checked -Command "powershell" -Arguments @(
        "-ExecutionPolicy", "ByPass",
        "-c", "irm https://astral.sh/uv/install.ps1 | iex"
    )
    $env:Path = "$localBin$([IO.Path]::PathSeparator)$env:Path"
    $cargoBin = Join-Path (Join-Path $HOME ".cargo") "bin"
    if (-not (Get-Command uv -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath $cargoBin -PathType Container)) {
        $env:Path = "$cargoBin$([IO.Path]::PathSeparator)$env:Path"
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Error "'uv' install finished but 'uv' is still not on PATH. Add $localBin to PATH and re-run with -SkipAuth."
        exit 1
    }
}

Invoke-Checked -Command "uv" -Arguments @("tool", "install", "--upgrade", "google-agents-cli")

& uv tool update-shell
if ($LASTEXITCODE -ne 0) {
    Write-Warning "'uv tool update-shell' exited with code $LASTEXITCODE; ensure $localBin is on PATH."
}

Invoke-Checked -Command "agents-cli" -Arguments @("setup", "--skip-auth")
Invoke-Checked -Command "agents-cli" -Arguments @("--version")

Write-Host "[3/5] Writing $EnvFile (mode: $Mode)..."
if ([IO.Path]::IsPathRooted($EnvFile)) {
    $resolvedEnvFile = $EnvFile
} else {
    $resolvedEnvFile = Join-Path $PWD.Path $EnvFile
}

$envDir = Split-Path -Parent $resolvedEnvFile
if (-not [string]::IsNullOrEmpty($envDir) -and -not (Test-Path -LiteralPath $envDir -PathType Container)) {
    New-Item -ItemType Directory -Force -Path $envDir | Out-Null
}

if ($Mode -eq "sleigh-save") {
    $envLines = @(
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE"
        "GOOGLE_CLOUD_PROJECT=$Project"
        "GOOGLE_CLOUD_LOCATION=$ModelLocation"
        "DEPLOY_REGION=$Region"
        "FAST_MODEL=$FastModel"
        "FRONTIER_MODEL=$FrontierModel"
        "PLANNER_MODEL=$FrontierModel"
        "IMAGE_MODEL=$ImageModel"
        "SLEIGH_ARTIFACT_DIR=artifacts"
        "ENABLE_GENMEDIA=false"
        "# Avoid aiplatform.mtls.googleapis.com errors on corp-managed laptops (remove if your org enforces Certificate-Based Access)"
        "GOOGLE_API_USE_MTLS_ENDPOINT=never"
        "GOOGLE_API_USE_CLIENT_CERTIFICATE=false"
    )
} else {
    $envLines = @(
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE"
        "GOOGLE_GENAI_USE_VERTEXAI=TRUE"
        "GOOGLE_CLOUD_PROJECT=$Project"
        "GOOGLE_CLOUD_LOCATION=$ModelLocation"
        "DEPLOY_REGION=$Region"
        "DEFAULT_MODEL=$FastModel"
        "LARGE_MODEL=$FrontierModel"
        "ACTIVE_MODEL=$FastModel"
        "# Avoid aiplatform.mtls.googleapis.com errors on corp-managed laptops (remove if your org enforces Certificate-Based Access)"
        "GOOGLE_API_USE_MTLS_ENDPOINT=never"
        "GOOGLE_API_USE_CLIENT_CERTIFICATE=false"
        "# Optional: only set JUDGE_MODEL if you add a custom LLM judge; pick a neutral model (e.g. gemini-4-neon) rather than a candidate model"
        "# JUDGE_MODEL=gemini-4-neon"
    )
}

$envContent = ($envLines -join "`n") + "`n"
$tmpEnv = Join-Path $envDir (".env.tmp." + [Guid]::NewGuid().ToString("N"))
try {
    [IO.File]::WriteAllText($tmpEnv, $envContent, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmpEnv -Destination $resolvedEnvFile -Force
} finally {
    if (Test-Path -LiteralPath $tmpEnv) {
        Remove-Item -LiteralPath $tmpEnv -Force -ErrorAction SilentlyContinue
    }
}
Write-Host "Wrote $resolvedEnvFile."

if ($Mode -eq "sleigh-save") {
    Write-Host "[4/5] Running Quest 0 smoke gate..."
} else {
    Write-Host "[4/5] Skipping Sleigh-Save smoke gate (-Mode $Mode; run Block 0B model ping next)..."
}
$smokeScript = Join-Path $PSScriptRoot "smoke_check.py"
if ($Mode -eq "sleigh-save" -and -not $SkipSmoke -and (Test-Path -LiteralPath $smokeScript -PathType Leaf)) {
    $env:GOOGLE_API_USE_MTLS_ENDPOINT = "never"
    $env:GOOGLE_API_USE_CLIENT_CERTIFICATE = "false"
    Invoke-Checked -Command "uv" -Arguments @(
        "run", "--with", "google-genai",
        "python", $smokeScript,
        "--env-file", $resolvedEnvFile
    )
} elseif ($SkipSmoke) {
    Write-Host "Skipped smoke_check.py (-SkipSmoke)."
} elseif ($Mode -ne "sleigh-save") {
    Write-Host "Skipped smoke_check.py (mode is '$Mode')."
} else {
    Write-Host "Skipped smoke_check.py ($smokeScript not found)."
}

Write-Host "[5/5] Setup complete!"
Write-Host "============================================================"
Write-Host "  Mode:           $Mode"
Write-Host "  Project:        $Project"
Write-Host "  Deploy region:  $Region"
Write-Host "  Model location: $ModelLocation"
Write-Host "  Env file:       $resolvedEnvFile"
Write-Host "============================================================"
Write-Host "Reminder: ensure `$HOME\.local\bin is on PATH in your current shell:"
Write-Host '  $env:Path = "$HOME\.local\bin;$env:Path"'
Write-Host "(or open a new PowerShell window before running agents-cli)."
