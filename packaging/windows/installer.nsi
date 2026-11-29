Unicode true
!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SplaReplay"
Var ExistingDir
Var RepairChoice
Var UninstallChoice
Name "SplaReplay"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\SplaReplay"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64

!define MUI_ICON "${PAYLOAD}\SplaReplay.ico"
!define MUI_UNICON "${PAYLOAD}\SplaReplay.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "立即启动 SplaReplay"
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchSplaReplay
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_TEXT "在桌面创建快捷方式"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION CreateDesktopShortcut
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWelcomeIfInstalled
!insertmacro MUI_PAGE_WELCOME
Page custom MaintenancePage MaintenanceLeave
!define MUI_LICENSEPAGE_TEXT_TOP "请阅读 SplaReplay 的许可及第三方材料说明。"
!define MUI_LICENSEPAGE_TEXT_BOTTOM "阅读后点击「继续」。"
!define MUI_LICENSEPAGE_BUTTON "继续(&N)"
!insertmacro MUI_PAGE_LICENSE "${PAYLOAD}\安装许可说明.txt"
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipDirectoryIfInstalled
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckInstallDirectory
!define MUI_DIRECTORYPAGE_TEXT_TOP "请选择一个空目录来安装 SplaReplay。设置和录像保留在各自的数据目录中。"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "SplaReplay 需要 Windows 10 或更新版本。"
    Abort
  ${EndIf}
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "SplaReplay 需要 64 位 Windows。"
    Abort
  ${EndIf}
  SetShellVarContext current
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 == ""
    ; Early builds registered only the uninstall command at the old default path.
    ReadRegStr $1 HKCU "${UNINSTALL_KEY}" "UninstallString"
    ${If} $1 == '"$LOCALAPPDATA\SplaReplay\Desktop\Uninstall.exe"'
      StrCpy $0 "$LOCALAPPDATA\SplaReplay\Desktop"
    ${EndIf}
  ${EndIf}
  ${If} $0 != ""
  ${AndIf} ${FileExists} "$0\Uninstall.exe"
  ${AndIf} ${FileExists} "$0\bundle.json"
    StrCpy $ExistingDir "$0"
    StrCpy $INSTDIR "$ExistingDir"
  ${EndIf}
FunctionEnd

Function SkipWelcomeIfInstalled
  ${If} $ExistingDir != ""
    Abort
  ${EndIf}
FunctionEnd

Function MaintenancePage
  ${If} $ExistingDir == ""
    Abort
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "SplaReplay 已安装" "请选择要对现有安装执行的操作。"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Quit
  ${EndIf}
  ${NSD_CreateLabel} 0 2u 100% 26u "当前安装位置：$ExistingDir"
  Pop $0
  ${NSD_CreateRadioButton} 0 36u 100% 12u "修复当前安装"
  Pop $RepairChoice
  ${NSD_CreateRadioButton} 0 57u 100% 12u "卸载 SplaReplay"
  Pop $UninstallChoice
  nsDialogs::Show
FunctionEnd

Function MaintenanceLeave
  ${NSD_GetState} $UninstallChoice $0
  ${If} $0 == ${BST_CHECKED}
    ClearErrors
    ExecShell "open" "$ExistingDir\Uninstall.exe"
    ${If} ${Errors}
      MessageBox MB_ICONSTOP "无法启动卸载程序。"
      Abort
    ${EndIf}
    Quit
  ${EndIf}
  ${NSD_GetState} $RepairChoice $0
  ${If} $0 != ${BST_CHECKED}
    MessageBox MB_ICONINFORMATION "请选择修复或卸载。"
    Abort
  ${EndIf}
FunctionEnd

Function SkipDirectoryIfInstalled
  ${If} $ExistingDir != ""
    Abort
  ${EndIf}
FunctionEnd

Function CheckInstallDirectory
  ; Uninstall removes our runtime tree. Never take ownership of another application's directory.
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\*"
  ${If} ${Errors}
    Return
  ${EndIf}
  ${DoWhile} $1 != ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
      FindClose $0
      MessageBox MB_ICONEXCLAMATION "所选目录已有文件。请选择一个新的 SplaReplay 目录。"
      Abort
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0
FunctionEnd

Function LaunchSplaReplay
  ExecShell "open" "$SMPROGRAMS\SplaReplay.lnk"
FunctionEnd

Function CreateDesktopShortcut
  CreateShortcut "$DESKTOP\SplaReplay.lnk" "$INSTDIR\python\pythonw.exe" '-IB "$INSTDIR\launch.py"' "$INSTDIR\SplaReplay.ico"
FunctionEnd

Section
  SetShellVarContext current
  ${If} $ExistingDir == ""
    Call CheckInstallDirectory
  ${EndIf}
  SetOutPath "$INSTDIR"
  ClearErrors
  File /r "${PAYLOAD}\*"
  IfErrors 0 +3
    MessageBox MB_ICONSTOP "安装文件写入失败。请退出所有 SplaReplay 窗口后再试。"
    Abort
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\SplaReplay.lnk" "$INSTDIR\python\pythonw.exe" '-IB "$INSTDIR\launch.py"' "$INSTDIR\SplaReplay.ico"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "SplaReplay"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "九霄不乐"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\SplaReplay.ico"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  ${If} $ExistingDir != ""
    Delete "$LOCALAPPDATA\SplaReplay\Runtime\${APP_SEED}\.seeded"
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$SMPROGRAMS\SplaReplay.lnk"
  Delete "$DESKTOP\SplaReplay.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$LOCALAPPDATA\SplaReplay\Runtime"
  Delete "$INSTDIR\splatreplay-*.whl"
  Delete "$INSTDIR\bundle.json"
  Delete "$INSTDIR\launch.py"
  Delete "$INSTDIR\SplaReplay.ico"
  Delete "$INSTDIR\安装许可说明.txt"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\THIRD-PARTY-NOTICES.md"
  RMDir /r "$INSTDIR\OpenSourceLicenses"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
