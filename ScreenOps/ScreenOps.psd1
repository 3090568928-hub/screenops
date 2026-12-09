@{
    RootModule        = 'ScreenOps.psm1'
    ModuleVersion     = '1.0.0'
    GUID              = 'b7c1e5a2-4f3d-4a91-9c6e-2d8f0a1b3c4e'
    Author            = '3090568928-hub'
    CompanyName       = 'screenops'
    Copyright         = '(c) 2026 3090568928-hub. MIT License.'
    Description       = 'Windows screen operations for PowerShell 5.1+: capture, window/control discovery via UI Automation, pointer and keyboard injection, and built-in OCR. No third-party dependencies.'
    PowerShellVersion = '5.1'
    CompatiblePSEditions = @('Desktop', 'Core')

    FunctionsToExport = @(
        'Get-ScreenShot'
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
            Tags       = @('windows', 'automation', 'gui', 'uiautomation', 'ocr', 'rpa', 'screenshot')
            ProjectUri = 'https://github.com/3090568928-hub/screenops'
            LicenseUri = 'https://github.com/3090568928-hub/screenops/blob/main/LICENSE'
            ReleaseNotes = '1.0.0 - initial release: capture, UIA tree, click/type/key/drag/scroll, WinRT OCR, waits, window control.'
        }
    }
}
