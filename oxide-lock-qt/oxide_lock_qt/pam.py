"""Password authentication through PAM, loaded at runtime.

PAM is the system's own answer to "is this the right password for this user",
so the lock screen keeps no second copy of anything: it asks the same stack
`login` asks. The library is loaded with ctypes because the runtime library is
installed but the development headers are not, and this app must not need a
compiler to lock the screen.

The conversation callback is where PAM asks its questions. It is handed the
typed password for an echo-off prompt, the user name for an echo-on one, and
nothing for the informational messages, which are collected for the UI.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import pwd

PAM_SUCCESS = 0
PAM_PROMPT_ECHO_OFF = 1
PAM_PROMPT_ECHO_ON = 2
PAM_ERROR_MSG = 3
PAM_TEXT_INFO = 4
PAM_MAXTRIES = 11

# What a failed answer means to the person at the keyboard. Anything not
# listed is a failure all the same: the screen only opens on PAM_SUCCESS.
_MESSAGES = {
    5: "Authentication is unavailable.",  # PAM_SYSTEM_ERR
    6: "Permission denied.",
    7: "Incorrect password.",
    9: "Authentication is unavailable.",  # PAM_SERVICE_ERR
    10: "Authentication is unavailable.",  # PAM_MODULE_UNKNOWN
    11: "Too many attempts. Try again later.",
    12: "Authentication is unavailable.",  # PAM_CONV_ERR
}


class PamMessage(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]


class PamResponse(ctypes.Structure):
    # A char* in PAM's ABI; void* here so the pointer survives the ctypes
    # boundary instead of being converted to bytes.
    _fields_ = [("resp", ctypes.c_void_p), ("resp_retcode", ctypes.c_int)]


_CONVERSATION = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(PamMessage)),
    ctypes.POINTER(ctypes.POINTER(PamResponse)),
    ctypes.c_void_p,
)


class PamConv(ctypes.Structure):
    _fields_ = [("conv", _CONVERSATION), ("appdata_ptr", ctypes.c_void_p)]


_libc = ctypes.CDLL(None)
_libc.strdup.argtypes = [ctypes.c_char_p]
_libc.strdup.restype = ctypes.c_void_p
_libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
_libc.calloc.restype = ctypes.c_void_p
_libc.free.argtypes = [ctypes.c_void_p]
_libc.free.restype = None


def _load() -> ctypes.CDLL:
    name = ctypes.util.find_library("pam") or "libpam.so.0"
    return ctypes.CDLL(name)


_lib: ctypes.CDLL | None = None


def library() -> ctypes.CDLL:
    global _lib
    if _lib is None:
        _lib = _load()
        _lib.pam_start.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.POINTER(PamConv),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        _lib.pam_start.restype = ctypes.c_int
        _lib.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _lib.pam_authenticate.restype = ctypes.c_int
        _lib.pam_acct_mgmt.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _lib.pam_acct_mgmt.restype = ctypes.c_int
        _lib.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _lib.pam_end.restype = ctypes.c_int
    return _lib


def _conversation(password: str, user: str, notes: list[str]):
    """A PAM conversation that answers prompts and records what PAM says."""

    @_CONVERSATION
    def answer(num_msg, messages, responses, _data):
        # PAM frees both the array and every string in it, so they must come
        # from calloc/strdup, not from Python's allocator.
        array = ctypes.cast(
            _libc.calloc(num_msg, ctypes.sizeof(PamResponse)),
            ctypes.POINTER(PamResponse),
        )
        for index in range(num_msg):
            message = messages[index].contents
            style = message.msg_style
            if style == PAM_PROMPT_ECHO_OFF:
                array[index].resp = _libc.strdup(password.encode())
            elif style == PAM_PROMPT_ECHO_ON:
                array[index].resp = _libc.strdup(user.encode())
            else:
                text = message.msg.decode(errors="replace") if message.msg else ""
                if text:
                    notes.append(text)
            array[index].resp_retcode = 0
        responses[0] = array
        return PAM_SUCCESS

    return answer


def user_name() -> str:
    """The account this session belongs to."""
    return os.environ.get("USER") or pwd.getpwuid(os.getuid()).pw_name


class Authenticator:
    """Check a password against the system's PAM stack for one user."""

    def __init__(self, user: str | None = None, service: str = "system-auth") -> None:
        self.user = user or user_name()
        self.service = service
        # What PAM said that was not a prompt (expiry notices, etc.).
        self.notes: list[str] = []

    def authenticate(self, password: str) -> tuple[bool, str]:
        """Whether `password` is this user's. Blocking: call off the UI thread."""
        try:
            lib = library()
        except OSError:
            return False, "Authentication is unavailable."
        if not password:
            return False, "Enter your password."
        self.notes = []
        conversation = _conversation(password, self.user, self.notes)
        conv = PamConv(conversation, None)
        handle = ctypes.c_void_p()
        status = lib.pam_start(
            self.service.encode(), self.user.encode(), ctypes.byref(conv), ctypes.byref(handle)
        )
        if status != PAM_SUCCESS or not handle:
            return False, _MESSAGES.get(status, "Authentication is unavailable.")
        try:
            status = lib.pam_authenticate(handle, 0)
            if status == PAM_SUCCESS:
                # A valid password is not enough: the account may be expired
                # or locked, and PAM's account stack is what knows that.
                status = lib.pam_acct_mgmt(handle, 0)
        finally:
            lib.pam_end(handle, status)
        if status == PAM_SUCCESS:
            return True, ""
        return False, _MESSAGES.get(status, "Incorrect password.")
