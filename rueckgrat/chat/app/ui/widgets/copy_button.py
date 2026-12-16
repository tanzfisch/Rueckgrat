"""#286 chat's CopyButton is the shared one of rueckgrat_client (rueckgrat_client.ui.copy_button), so the surveillance app uses the same"""
import sys

import rueckgrat_client.ui.copy_button as _shared

sys.modules[__name__] = _shared
