"""#286 chat's MessageBox is the shared one of rueckgrat_client (rueckgrat_client.ui.message_box), so the surveillance app uses the same"""
import sys

import rueckgrat_client.ui.message_box as _shared

sys.modules[__name__] = _shared
