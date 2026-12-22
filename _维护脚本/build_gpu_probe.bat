@echo off
rem ============================================================
rem  Build the native launcher helper gpu_probe.exe
rem  Source : _维护脚本\native\gpu_probe.c  (ASCII, MSVC /O2)
rem  Output : _维护脚本\bin\gpu_probe.exe   (default)
rem  Usage  : build_gpu_probe.bat [out-dir]
rem           build_gpu_probe.bat ci       (CI mode: same, selftest may skip GPU)
rem  The helper is loaded dynamically against nvml.dll (driver-supplied),
rem  no NVIDIA SDK is required to build or run it. When the exe is absent
rem  the launcher silently falls back to the nvidia-smi / curl path.
rem ============================================================
setlocal EnableExtensions
set "OUT=%~dp0bin"
if /i "%~1"=="ci" goto :BUILD
if not "%~1"=="" set "OUT=%~1"
:BUILD
if not exist "%OUT%" mkdir "%OUT%"
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" (
  echo [ERROR] vswhere not found. Install Visual Studio 2022 with C++ build tools.
  exit /b 1
)
set "VSPATH="
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSPATH=%%i"
if not defined VSPATH (
  echo [ERROR] No Visual Studio with C++ tools found via vswhere.
  exit /b 1
)
set "VCVARS=%VSPATH%\VC\Auxiliary\Build\vcvars64.bat"
if not exist "%VCVARS%" (
  echo [ERROR] vcvars64.bat not found: "%VCVARS%"
  exit /b 1
)
call "%VCVARS%" >nul 2>nul
set "BLOG=%TEMP%\gpu_probe_build.log"
cl /nologo /O2 /W3 /Fe:"%OUT%\gpu_probe.exe" "%~dp0native\gpu_probe.c" ws2_32.lib >"%BLOG%" 2>&1
if errorlevel 1 (
  echo [ERROR] Compile failed. See "%BLOG%"
  type "%BLOG%"
  exit /b 1
)
echo Built: "%OUT%\gpu_probe.exe"
"%OUT%\gpu_probe.exe" selftest
set "RC=%errorlevel%"
if not "%RC%"=="0" echo [ERROR] selftest failed rc=%RC%
exit /b %RC%
