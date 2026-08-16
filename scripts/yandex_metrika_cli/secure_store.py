"""OS-protected credentials with no plaintext fallback."""

import base64
import ctypes
import hashlib
import os
import platform
import shutil
import subprocess

from .errors import AdvisorError
from .paths import runtime_paths

SERVICE = "com.anilau.yandex-metrika-advisor"


def safe_key(key):
    if not key or len(key) > 200 or any(ord(char) < 32 for char in key):
        raise AdvisorError("SECRET_KEY_INVALID", "Secret reference is invalid.")
    return key


class WindowsStore:
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    def __init__(self, root):
        self.root = root / "secrets"; self.root.mkdir(parents=True, exist_ok=True)
        self.crypt = ctypes.WinDLL("crypt32", use_last_error=True); self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.crypt.CryptProtectData.argtypes = [ctypes.POINTER(self.Blob), ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(self.Blob)]
        self.crypt.CryptProtectData.restype = ctypes.c_int
        self.crypt.CryptUnprotectData.argtypes = [ctypes.POINTER(self.Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(self.Blob)]
        self.crypt.CryptUnprotectData.restype = ctypes.c_int
        self.kernel.LocalFree.argtypes = [ctypes.c_void_p]

    def path(self, key): return self.root / (hashlib.sha256(safe_key(key).encode()).hexdigest() + ".dpapi")

    def transform(self, value, protect):
        source_buffer = ctypes.create_string_buffer(value, len(value)); source = self.Blob(len(value), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte))); target = self.Blob()
        function = self.crypt.CryptProtectData if protect else self.crypt.CryptUnprotectData
        if protect: ok = function(ctypes.byref(source), "Yandex Metrica Advisor credential", None, None, None, 1, ctypes.byref(target))
        else: ok = function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
        if not ok: raise AdvisorError("SECRET_STORE_UNAVAILABLE", "Windows DPAPI rejected the credential operation.", details={"winError": ctypes.get_last_error()})
        try: return ctypes.string_at(target.data, target.size)
        finally: self.kernel.LocalFree(target.data)

    def put(self, key, value):
        if not value: raise AdvisorError("SECRET_VALUE_INVALID", "An empty token cannot be stored.")
        path = self.path(key); temporary = path.with_suffix(".tmp"); temporary.write_bytes(self.transform(value, True)); os.replace(temporary, path)

    def get(self, key):
        try: return self.transform(self.path(key).read_bytes(), False)
        except FileNotFoundError as exc: raise AdvisorError("SECRET_NOT_FOUND", "Credential is not available.") from exc

    def delete(self, key):
        try: self.path(key).unlink(); return True
        except FileNotFoundError: return False


class MacStore:
    NOT_FOUND = -25300

    def __init__(self):
        try:
            self.security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            self.core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        except OSError as exc: raise AdvisorError("SECRET_STORE_UNAVAILABLE", "macOS Keychain is unavailable.") from exc
        for name in ("SecKeychainAddGenericPassword", "SecKeychainFindGenericPassword", "SecKeychainItemModifyAttributesAndData", "SecKeychainItemDelete", "SecKeychainItemFreeContent"):
            getattr(self.security, name).restype = ctypes.c_int32
        self.core.CFRelease.argtypes = [ctypes.c_void_p]

    def find(self, key):
        service = SERVICE.encode(); account = safe_key(key).encode(); length = ctypes.c_uint32(); data = ctypes.c_void_p(); item = ctypes.c_void_p()
        status = self.security.SecKeychainFindGenericPassword(None, len(service), service, len(account), account, ctypes.byref(length), ctypes.byref(data), ctypes.byref(item))
        if status != 0: return status, None, item
        try: value = ctypes.string_at(data, length.value)
        finally: self.security.SecKeychainItemFreeContent(None, data)
        return status, value, item

    def put(self, key, value):
        status, _, item = self.find(key)
        if status == 0:
            try: result = self.security.SecKeychainItemModifyAttributesAndData(item, None, len(value), value)
            finally: self.core.CFRelease(item)
        elif status == self.NOT_FOUND:
            service = SERVICE.encode(); account = safe_key(key).encode()
            result = self.security.SecKeychainAddGenericPassword(None, len(service), service, len(account), account, len(value), value, None)
        else: result = status
        if result != 0: raise AdvisorError("SECRET_STORE_LOCKED", "macOS Keychain rejected the credential operation.", details={"osStatus": result})

    def get(self, key):
        status, value, item = self.find(key)
        if status == self.NOT_FOUND: raise AdvisorError("SECRET_NOT_FOUND", "Credential is not available.")
        if status != 0: raise AdvisorError("SECRET_STORE_LOCKED", "macOS Keychain could not unlock the credential.")
        if item: self.core.CFRelease(item)
        return value

    def delete(self, key):
        status, _, item = self.find(key)
        if status == self.NOT_FOUND: return False
        if status != 0: raise AdvisorError("SECRET_STORE_LOCKED", "macOS Keychain could not access the credential.")
        try: result = self.security.SecKeychainItemDelete(item)
        finally: self.core.CFRelease(item)
        if result != 0: raise AdvisorError("SECRET_STORE_LOCKED", "macOS Keychain could not delete the credential.")
        return True


class LinuxStore:
    def __init__(self, runner=subprocess.run):
        if shutil.which("secret-tool") is None: raise AdvisorError("SECRET_STORE_UNAVAILABLE", "Linux requires secret-tool and an unlocked Secret Service keyring.")
        self.runner = runner

    def run(self, args, value=None):
        result = self.runner(args, input=value, capture_output=True, check=False)
        if result.returncode != 0: raise AdvisorError("SECRET_STORE_LOCKED", "Linux Secret Service rejected the credential operation.")
        return result

    def put(self, key, value): self.run(["secret-tool", "store", "--label=Yandex Metrica Advisor", "application", SERVICE, "key", safe_key(key)], base64.b64encode(value))
    def get(self, key):
        raw = self.run(["secret-tool", "lookup", "application", SERVICE, "key", safe_key(key)]).stdout.rstrip(b"\r\n")
        if not raw: raise AdvisorError("SECRET_NOT_FOUND", "Credential is not available.")
        try: return base64.b64decode(raw, validate=True)
        except ValueError as exc: raise AdvisorError("SECRET_STORE_CORRUPT", "Stored credential is damaged.") from exc
    def delete(self, key): self.run(["secret-tool", "clear", "application", SERVICE, "key", safe_key(key)]); return True


def secret_store(*, env=None, system=None, linux_runner=subprocess.run):
    os_name = system or platform.system()
    if os_name == "Windows": return WindowsStore(runtime_paths(env=env, system="Windows")["state"])
    if os_name == "Darwin": return MacStore()
    if os_name == "Linux": return LinuxStore(linux_runner)
    raise AdvisorError("SECRET_STORE_UNAVAILABLE", f"Unsupported credential platform: {os_name}")
