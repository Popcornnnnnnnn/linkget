"""Prevent offline tests and their Python subprocesses from opening the real Keychain."""
import os
import sys


def block_security(event, args):
    if event == "subprocess.Popen" and os.path.basename(os.fsdecode(args[0])) == "security":
        raise AssertionError("Real Keychain access in offline test. Inject MemoryKeyProvider or a fake runner.")


sys.addaudithook(block_security)
