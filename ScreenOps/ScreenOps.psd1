@{
    RootModule        = 'ScreenOps.psm1'
    ModuleVersion     = '1.4.0'
    FileList          = @('ScreenOps.psd1', 'ScreenOps.psm1', 'ScreenOpsNative.cs')
    GUID              = 'b7c1e5a2-4f3d-4a91-9c6e-2d8f0a1b3c4e'
    Author            = '3090568928-hub'
    CompanyName       = 'screenops'
    Copyright         = '(c) 2026 3090568928-hub. MIT License.'
    Description       = 'Windows screen operations for PowerShell 5.1+: coordinate-grid capture, foreground-guarded atomic batch GUI, smooth drag and pinpoint scroll, window/control discovery via UI Automation, pointer and keyboard injection, and built-in OCR. No third-party dependencies.'
    PowerShellVersion = '5.1'
    CompatiblePSEditions = @('Desktop', 'Core')

    FunctionsToExport = @(
        'Get-ScreenShot'
        'Get-ScreenShotGrid'
        'Get-ScreenWindow'
        'Get-ScreenControl'
        'Get-ScreenCursor'
        'Get-ScreenOcr'
        'Wait-ScreenWindow'
        'Wait-ScreenText'
        'Set-ScreenCursor'
        'Invoke-ScreenClick'
        'Invoke-ScreenDrag'
        'Invoke-ScreenScroll'
        'Invoke-ScreenBatch'
        'Send-ScreenText'
        'Send-ScreenKey'
        'Set-ScreenValue'
        'Set-ScreenWindowState'
        'Move-ScreenWindow'
        'Test-ScreenOps'
    )
    CmdletsToExport   = @()
    VariablesToExport = @()
    AliasesToExport   = @()

    PrivateData = @{
        PSData = @{
            Tags       = @('windows', 'automation', 'gui', 'uiautomation', 'ocr', 'rpa', 'screenshot', 'grid', 'batch')
            ProjectUri = 'https://github.com/3090568928-hub/screenops'
            LicenseUri = 'https://github.com/3090568928-hub/screenops/blob/main/LICENSE'
            ReleaseNotes = '1.4.0 - add pure-stdlib Voice Desktop Control v3 toolkit (voice/: loopback bridge_v3_client, extensible 4-rail safety_guard, bilingual instant_match, and non-focusing auto-hide Win32 Fluent voice_hud) plus offline voice unit test suites and token/detox hardening.'
        }
    }
}
