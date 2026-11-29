"""Dependency-free terminal branding with plain output for redirected streams."""
import os
import sys

def green(text, stream=None):
    stream = stream or sys.stdout
    if not stream.isatty() or "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
        return text
    return "\x1b[38;5;42m" + text + "\x1b[0m"

def banner():
    art = r"""
       /\       /\        /\       /\
      /  \  /\ /  \  /\  /  \ /\ /  \
     /____\/__\____\/__\/____\__\____\
          |       |       |       |

           A M A Z O N I A
      Research  /  Genomics  /  HPC
    """
    return green(art)
