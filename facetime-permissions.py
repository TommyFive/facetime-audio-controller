#!/usr/bin/env python3
"""Read-only preflight in the actual caller process tree; no recording or TCC changes."""
import ctypes
import json
import pathlib
import subprocess
import sys
BASE=pathlib.Path(__file__).resolve().parent
GUI=BASE/"facetime-gui-session.py"
KVM=BASE/"nanokvm-call-ui.py"
def kvm_python_for(base):
    local=base/".venv/bin/python"
    if local.is_file():return local
    return local
KVM_PYTHON=kvm_python_for(BASE)
AX_EXPR='tell application "System Events" to tell process "NotificationCenter" to get count of windows'

def microphone_status():
    """AVCaptureDevice.authorizationStatus(for: .audio), never request access."""
    if sys.platform!="darwin":return "unknown"
    try:
        av=ctypes.CDLL("/System/Library/Frameworks/AVFoundation.framework/AVFoundation")
        objc=ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.argtypes=[ctypes.c_char_p]
        objc.objc_getClass.restype=ctypes.c_void_p
        objc.sel_registerName.argtypes=[ctypes.c_char_p]
        objc.sel_registerName.restype=ctypes.c_void_p
        msg=ctypes.CFUNCTYPE(ctypes.c_long,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p)(("objc_msgSend",objc))
        status=msg(objc.objc_getClass(b"AVCaptureDevice"),objc.sel_registerName(b"authorizationStatusForMediaType:"),ctypes.c_void_p.in_dll(av,"AVMediaTypeAudio"))
        return {0:"not_determined",1:"restricted",2:"denied",3:"authorized"}.get(status,"unknown")
    except (OSError,ValueError,AttributeError):return "unknown"

def full_keyboard_access():
    try:
        p=subprocess.run(["/usr/bin/defaults","read","com.apple.Accessibility","FullKeyboardAccessEnabled"],capture_output=True,text=True,timeout=3)
        return {"1":True,"0":False}.get(p.stdout.strip()) if p.returncode==0 else None
    except (OSError,subprocess.TimeoutExpired):return None

def kvm_configured():
    try:
        import facetime_runtime as runtime
        return bool(runtime.nanokvm_endpoint())
    except ModuleNotFoundError:
        return False


def probe(run=None):
    if run is None:run=subprocess.run
    mic=microphone_status()
    fka=full_keyboard_access()
    try:configured=kvm_configured()
    except (RuntimeError,OSError,ValueError):configured=False
    mode="unknown"
    ax_code=None
    def answer(ok,code,message,backend=None):
        return dict(ok=ok,code=code,message=message,mode=mode,backend=backend,
                    microphone_status=mic,audio_permissions_verified=mic=="authorized",
                    full_keyboard_access=fka,kvm_configured=configured,ax_code=ax_code,
                    ui_permissions_ok=backend is not None)
    try:
        gui=run(["/usr/bin/python3",str(GUI)],capture_output=True,text=True,timeout=8)
        mode=gui.stdout.strip()
        if gui.returncode or mode not in ("GUI_LOCKED","GUI_UNLOCKED"):
            return answer(False,"GUI_STATE_UNKNOWN","Cannot determine current console lock state.")
        if mic!="authorized":
            return answer(False,"MICROPHONE_PERMISSION_"+mic.upper(),
                "Microphone authorization is not verified for this invoking process tree. Grant the responsible application in System Settings > Privacy & Security > Microphone; rerun health before dialing.")
        if mode=="GUI_UNLOCKED" and (fka is not False or not configured):
            try:
                ax=run(["/usr/bin/osascript","-e",AX_EXPR],capture_output=True,text=True,timeout=12)
                if ax.returncode==0:
                    ax_code="PERMISSIONS_OK"
                    return answer(True,"PERMISSIONS_OK","System Events accessible; microphone authorized. Full Keyboard Access may be required for FaceTime card contents.", "ax")
                details=ax.stderr+"\n"+ax.stdout
                ax_code="ACCESSIBILITY_PERMISSION_DENIED" if "-25211" in details or "-1743" in details or "keine Berechtigung" in details or "not allowed assistive access" in details.lower() else "ACCESSIBILITY_CHECK_FAILED"
            except subprocess.TimeoutExpired:ax_code="PERMISSION_CHECK_TIMEOUT"
            if not configured:
                return answer(False,ax_code,"System Events access failed. Check Automation and Accessibility in System Settings; no configured NanoKVM fallback.")
        elif mode=="GUI_UNLOCKED":
            ax_code="FULL_KEYBOARD_ACCESS_DISABLED"
        if not KVM_PYTHON.is_file() or not KVM.is_file():
            return answer(False,"NANOKVM_UNAVAILABLE","NanoKVM client or Python runtime missing.")
        kvm=run([str(KVM_PYTHON),str(KVM),"inspect"],capture_output=True,text=True,timeout=25)
        if kvm.returncode or "KVM_UI_RESULT " not in kvm.stdout:
            return answer(False,"NANOKVM_ACCESS_DENIED","Cannot inspect NanoKVM screen.")
        return answer(True,"PERMISSIONS_OK","NanoKVM screen inspection reachable; microphone authorized for caller. AX card visibility is not implied.", "kvm")
    except subprocess.TimeoutExpired:
        return answer(False,"PERMISSION_CHECK_TIMEOUT","FaceTime automation permission check timed out.")
    except (OSError,ValueError):
        return answer(False,"PERMISSION_CHECK_UNAVAILABLE","Cannot execute macOS permission check.")

if __name__=="__main__":
    result=probe()
    print(json.dumps(result,sort_keys=True),flush=True)
    if not result["ok"]:print(f'{result["code"]}: {result["message"]}',file=sys.stderr,flush=True)
    sys.exit(0 if result["ok"] else 75)
