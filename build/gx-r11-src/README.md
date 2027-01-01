# GSMXAR Tool 1.1 — Windows x64

This archive contains the selected desktop source used to make the executable.
There are no private signing identities, customer data or server implementations.
Only the public protocol and verification keys needed by the client are included.

1. Extract to a clean directory. Use Python 3.13 x64 and a virtual environment.
2. Run python -m pip install -r build-versions.txt
3. Use Visual Studio 2022 with the C++ desktop workload and Git. Run
   powershell -File native/sprd/build.ps1
   The script checks out the pinned Apache-2.0 UniFlash-Core revision and compiles
   sprd-stock.exe and pac-check.dll. Its CMake project generates the Windows SDK
   compatibility edit without changing the dependency checkout.
4. Run python -B -m unittest discover -s tests -p test_gx_adb.py
   All Android responses in this test suite are simulated.
5. Run python -B mtk_pro_tool.py --verify-installation
6. Run python -B -m PyInstaller --distpath dist/GSMXAR-1.1 GSMXARTool.spec

The profile list is a signed snapshot. The product version is 1.1.0.
The compatible OTA release number is 4.1.0.
Rebuilt files have different hashes and are not authorized for the official
update channel. See LICENSE and THIRD_PARTY-GSMXAR.txt. USB drivers in the build
folder are pinned vendor packages. They are never installed by these steps.
