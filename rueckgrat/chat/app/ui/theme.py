"""#286 chat's theme is the shared one of rueckgrat_client (rueckgrat_client.ui), so the surveillance app uses the same"""
import sys

from rueckgrat_client.ui import theme as _shared

sys.modules[__name__] = _shared
